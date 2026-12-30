"""
memory.py - Jarvis's long-term memory.

Everything is stored on YOUR computer, in the 'memory' folder next to this file:
  memory/jarvis.db   - a small database (messages, memories, suggestions)
  memory/profile.md  - a text file about you that YOU can edit; Jarvis always reads it

How it works:
  1. Every conversation turn is saved as it happens (the 'messages' table).
  2. After a conversation, Gemini reads it and pulls out facts worth keeping
     (the 'memories' table). This is called "consolidation".
  3. When you ask something, Jarvis searches the memories for relevant ones and
     adds them to the question. This is how he "remembers".
  4. Every so often Jarvis reviews recent conversations and PROPOSES changes
     ("You usually want bullet points - shall I default to that?").
     Nothing changes until you approve it. This is called "reflection".
"""

import datetime
import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

BASE_DIR = Path(__file__).parent
MEM_DIR = BASE_DIR / "memory"
MEM_DIR.mkdir(exist_ok=True)
DB_PATH = MEM_DIR / "jarvis.db"
PROFILE_PATH = MEM_DIR / "profile.md"

SESSION_ID = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")   # one id per run

incognito = False            # when True, nothing new is saved
_llm = None                  # brain.py gives us a function to ask Gemini one-off questions
_write_lock = threading.RLock()

PROFILE_TEMPLATE = """# About me
- Name: (edit me)
- What I do: (edit me)
- Things I'm working on: (edit me)

# How I like Jarvis to behave
- (edit me - for example: "Keep answers short." "Explain things simply.")

# Learned preferences
"""

CATEGORIES = {"fact", "preference", "project", "task", "event"}


def set_llm(function):
    """brain.py calls this so memory can ask Gemini questions."""
    global _llm
    _llm = function


# ======================================================================
# Database basics
# ======================================================================

def _now():
    return datetime.datetime.now().isoformat(timespec="seconds")


@contextmanager
def db():
    """Open the database, save changes when done, always close it."""
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init():
    with _write_lock, db() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session TEXT, role TEXT, text TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT, keywords TEXT, category TEXT,
                importance INTEGER, created TEXT, source TEXT);
            CREATE TABLE IF NOT EXISTS proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT, text TEXT, reason TEXT, status TEXT, created TEXT);
            CREATE TABLE IF NOT EXISTS processed (session TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
        """)
    if not PROFILE_PATH.exists():
        PROFILE_PATH.write_text(PROFILE_TEMPLATE, encoding="utf-8")


init()


def get_meta(key, default=None):
    with db() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(key, value):
    with _write_lock, db() as conn:
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


# ======================================================================
# Text helpers
# ======================================================================

_STOP = set("""
a an the and or but if then so of to in on at for from by with about as is are was were be
been am do does did done doing i me my mine you your yours it its this that these those what
when where who whom how why can could would should will shall just please jarvis hey tell give
show let get got have has had not no yes some any more most very really also too than there
their they them he she his her we us our out up down over into again still now today tomorrow
""".split())


def _stem(word):
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _tokens(text):
    """Turn text into a set of simple word-stems, ignoring filler words."""
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {_stem(w) for w in words if w not in _STOP and len(w) > 1}


def _similar(a, b, limit=0.6):
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= limit


_SENSITIVE = re.compile(
    r"password|passcode|passphrase|api[ _-]?key|secret key|private key|\btoken\b|\bssn\b|"
    r"social security|credit card|debit card|card number|\bcvv\b|\bpin\b|routing number|"
    r"account number|\b\d{13,19}\b|\b\d{3}-\d{2}-\d{4}\b|\b[A-Za-z0-9_\-]{32,}\b",
    re.IGNORECASE)


def looks_sensitive(text):
    """True if text looks like a password, key, card number, etc. We never store those."""
    return bool(_SENSITIVE.search(text or ""))


def _parse_json(text):
    """Be forgiving about how the AI formats its JSON answer."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        found = re.search(r"\{.*\}", text, re.S)
        if found:
            try:
                return json.loads(found.group(0))
            except Exception:
                return None
    return None


# ======================================================================
# Messages (the raw conversation record)
# ======================================================================

def add_message(role, text, session=None):
    if incognito or not text:
        return
    with _write_lock, db() as conn:
        conn.execute(
            "INSERT INTO messages (session, role, text, created) VALUES (?, ?, ?, ?)",
            (session or SESSION_ID, role, text, _now()))


def current_session_turns():
    with db() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE session=? AND role='user'",
            (SESSION_ID,)).fetchone()
    return row["n"]


def maintenance(keep_days=60):
    """Delete old raw messages that were already turned into memories."""
    cutoff = (datetime.datetime.now() - datetime.timedelta(days=keep_days)).isoformat(timespec="seconds")
    with _write_lock, db() as conn:
        conn.execute(
            "DELETE FROM messages WHERE created < ? AND session IN (SELECT session FROM processed)",
            (cutoff,))


# ======================================================================
# Long-term memories
# ======================================================================

def add_memory(text, keywords="", category="fact", importance=3, source="auto"):
    """Save one memory. Returns (id or None, 'saved' / 'duplicate' / 'sensitive' / 'too short')."""
    text = " ".join(str(text or "").split()).strip()
    if len(text) < 8:
        return None, "too short"
    if looks_sensitive(text):
        return None, "sensitive"
    if incognito:
        return None, "incognito"
    if isinstance(keywords, (list, tuple)):
        keywords = " ".join(str(k) for k in keywords)
    keywords = " ".join(str(keywords or "").split())[:200]
    category = category if category in CATEGORIES else "fact"
    try:
        importance = max(1, min(5, int(importance)))
    except (TypeError, ValueError):
        importance = 3

    with _write_lock, db() as conn:
        for row in conn.execute("SELECT text FROM memories"):
            if _similar(text, row["text"]):
                return None, "duplicate"
        cur = conn.execute(
            "INSERT INTO memories (text, keywords, category, importance, created, source) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (text, keywords, category, importance, _now(), source))
        return cur.lastrowid, "saved"


def list_memories(limit=None):
    sql = "SELECT * FROM memories ORDER BY id DESC"
    if limit:
        sql += f" LIMIT {int(limit)}"
    with db() as conn:
        return conn.execute(sql).fetchall()


def count_memories():
    with db() as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM memories").fetchone()["n"]


def delete_memory(memory_id):
    with _write_lock, db() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
        return cur.rowcount > 0


def relevant_memories(user_text, limit=5, always=3):
    """Find memories that match the question, plus the user's most important ones."""
    query = _tokens(user_text)
    with db() as conn:
        rows = conn.execute("SELECT * FROM memories").fetchall()
    today = datetime.date.today()
    scored = []
    for r in rows:
        overlap = len(query & _tokens(r["text"] + " " + (r["keywords"] or "")))
        try:
            age = (today - datetime.date.fromisoformat(r["created"][:10])).days
        except ValueError:
            age = 365
        recency = max(0.0, 1 - age / 90)
        scored.append((overlap * 3 + r["importance"] * 0.5 + recency, overlap, r))

    chosen, seen = [], set()
    for score, overlap, r in sorted(scored, key=lambda s: s[0], reverse=True):
        if overlap >= 1 and len(chosen) < limit:
            chosen.append(r)
            seen.add(r["id"])
    important = sorted((s for s in scored if s[2]["importance"] >= 4),
                       key=lambda s: (s[2]["importance"], s[0]), reverse=True)
    for _, _, r in important[:always]:
        if r["id"] not in seen:
            chosen.append(r)
            seen.add(r["id"])
    return chosen


# ======================================================================
# Profile (the file you can edit)
# ======================================================================

def profile_text():
    if not PROFILE_PATH.exists():
        PROFILE_PATH.write_text(PROFILE_TEMPLATE, encoding="utf-8")
    return PROFILE_PATH.read_text(encoding="utf-8")[:6000]


def append_learned_preference(text):
    profile_text()   # makes sure the file exists
    content = PROFILE_PATH.read_text(encoding="utf-8")
    if "# Learned preferences" not in content:
        content = content.rstrip() + "\n\n# Learned preferences\n"
    content = content.rstrip("\n") + f"\n- {text.strip()}  (learned {datetime.date.today()})\n"
    PROFILE_PATH.write_text(content, encoding="utf-8")


def context_for(user_text):
    """The block of text added to Jarvis's instructions: profile + relevant memories."""
    parts = []
    profile = "\n".join(l for l in profile_text().splitlines() if "(edit me" not in l).strip()
    if profile:
        parts.append("PROFILE (written by the user, always trust it):\n" + profile)
    mems = relevant_memories(user_text)
    if mems:
        lines = [f"- ({m['created'][:10]}) {m['text']}" for m in mems]
        parts.append("LONG-TERM MEMORIES (may be outdated):\n" + "\n".join(lines))
    if not parts:
        return ""
    return ("\n\nWHAT YOU KNOW ABOUT THE USER:\n" + "\n\n".join(parts) +
            "\n\nUse this naturally to personalise your answers; don't recite it unless asked. "
            "If the user contradicts a memory, trust the user. Follow the profile's "
            "behaviour preferences.")


# ======================================================================
# Consolidation: turning finished conversations into memories
# ======================================================================

EXTRACT_SYSTEM = "You maintain the long-term memory of a personal AI assistant. You output only JSON."

EXTRACT_PROMPT = """Today's date is {today}.
Below is a conversation between the USER and their assistant JARVIS.
Extract the things worth remembering LONG-TERM about the USER:
- stable facts (name, family, pets, job, projects, tools, where they live)
- preferences (how they like things done)
- decisions they made, ongoing tasks or commitments
- important events or dates (convert relative dates like "next Friday" to real dates)

Do NOT save: small talk, general-knowledge questions and answers, anything JARVIS said,
one-off trivia, or anything sensitive (passwords, keys, card or ID numbers, health or
financial details) unless the user clearly asked to remember it.

Write each memory as one self-contained sentence about the user, for example
"The user has a cat named Pixel." Add 3-8 search keywords, including synonyms
(for a cat, also "pet" and "animal"). Importance is 1-5 (5 = core fact about the user).

Memories already stored (do not repeat these):
{existing}

CONVERSATION:
{transcript}

Reply with JSON only, in this shape:
{{"memories": [{{"text": "...", "keywords": "word1 word2", "category": "fact|preference|project|task|event", "importance": 3}}]}}
If nothing is worth saving, reply {{"memories": []}}."""


def _mark_processed(session):
    with _write_lock, db() as conn:
        conn.execute("INSERT OR IGNORE INTO processed (session) VALUES (?)", (session,))


def consolidate(session):
    """Turn one conversation into memories. Returns how many were saved, or None if it failed."""
    if _llm is None:
        return None
    with db() as conn:
        rows = conn.execute(
            "SELECT role, text FROM messages WHERE session=? ORDER BY id", (session,)).fetchall()
    rows = rows[-60:]
    if not any(r["role"] == "user" for r in rows):
        _mark_processed(session)
        return 0

    transcript = "\n".join(
        f"{'USER' if r['role'] == 'user' else 'JARVIS'}: {r['text'][:600]}" for r in rows)
    existing = "\n".join("- " + m["text"] for m in list_memories(limit=40)) or "(none yet)"
    prompt = EXTRACT_PROMPT.format(today=datetime.date.today(), existing=existing,
                                   transcript=transcript)
    try:
        data = _parse_json(_llm(prompt, system=EXTRACT_SYSTEM, json_mode=True))
    except Exception as error:
        print(f"  [memory] could not review a conversation yet ({str(error)[:100]}). Will retry later.")
        return None
    if not isinstance(data, dict):
        print("  [memory] the review came back unreadable. Will retry later.")
        return None

    saved = 0
    for item in (data.get("memories") or [])[:12]:
        if not isinstance(item, dict):
            continue
        memory_id, why = add_memory(
            item.get("text", ""), item.get("keywords", ""), item.get("category", "fact"),
            item.get("importance", 3), source=f"session {session}")
        if memory_id:
            saved += 1
            print(f"  [memory] + {' '.join(str(item.get('text')).split())}")
    _mark_processed(session)
    return saved


def consolidate_pending(include_current=False):
    """Process conversations that haven't been turned into memories yet (oldest first)."""
    with db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT session FROM messages "
            "WHERE session NOT IN (SELECT session FROM processed) ORDER BY session").fetchall()
    sessions = [r["session"] for r in rows if include_current or r["session"] != SESSION_ID]
    total = 0
    for session in sessions[:5]:
        result = consolidate(session)
        if result is None:
            break               # something failed (probably the internet); try again next time
        total += result
    return total


# ======================================================================
# Reflection: Jarvis proposes changes, you approve or reject
# ======================================================================

REFLECT_SYSTEM = "You help a personal AI assistant adapt to its user. You output only JSON."

REFLECT_PROMPT = """Below are recent conversations between the USER and their assistant JARVIS,
the user's current profile, and suggestions already made.

Look for evidence of how JARVIS could serve this user better:
- corrections or complaints ("too long", "don't call me that", "stop doing X")
- repeated requests that suggest a default (always wants bullet points, always wants a summary first)
- formats, tone or detail level the user responds well to
- recurring topics, projects or routines worth remembering

Propose AT MOST 5 changes. Rules:
- Every proposal needs real evidence: an explicit instruction, or a pattern seen at least twice.
- Do not propose anything already in the profile or in the list of earlier suggestions.
- Nothing sensitive (passwords, keys, card or ID numbers).
- kind "preference" = an instruction for how JARVIS should behave, written as an instruction
  ("Default to bullet-point summaries.").
- kind "fact" = something about the user worth remembering, written about the user.
- "reason" = one short sentence citing the evidence.

CURRENT PROFILE:
{profile}

EARLIER SUGGESTIONS (already decided or waiting, do not repeat):
{earlier}

RECENT CONVERSATIONS:
{transcript}

Reply with JSON only:
{{"proposals": [{{"kind": "preference|fact", "text": "...", "reason": "..."}}]}}
If there is no good evidence, reply {{"proposals": []}}."""


def add_proposal(kind, text, reason):
    kind = kind if kind in ("preference", "fact") else "preference"
    text = " ".join(str(text or "").split())
    reason = " ".join(str(reason or "").split())
    if len(text) < 8 or looks_sensitive(text):
        return None
    with _write_lock, db() as conn:
        for row in conn.execute("SELECT text FROM proposals"):
            if _similar(text, row["text"], limit=0.6):
                return None
        cur = conn.execute(
            "INSERT INTO proposals (kind, text, reason, status, created) VALUES (?, ?, ?, 'pending', ?)",
            (kind, text, reason, _now()))
        return cur.lastrowid


def pending_proposals():
    with db() as conn:
        return conn.execute(
            "SELECT * FROM proposals WHERE status='pending' ORDER BY id").fetchall()


def resolve_proposal(proposal_id, approve):
    """Approve or reject a suggestion. Returns its text, or None if it wasn't found/pending."""
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM proposals WHERE id=? AND status='pending'", (proposal_id,)).fetchone()
    if row is None:
        return None
    if approve:
        if row["kind"] == "preference":
            append_learned_preference(row["text"])
        else:
            add_memory(row["text"], category="fact", importance=4, source="approved suggestion")
    with _write_lock, db() as conn:
        conn.execute("UPDATE proposals SET status=? WHERE id=?",
                     ("approved" if approve else "rejected", proposal_id))
    return row["text"]


def should_reflect():
    """Automatic reflection: at most weekly, and only with enough new conversation."""
    last = get_meta("last_reflection")
    if last:
        try:
            age = datetime.datetime.now() - datetime.datetime.fromisoformat(last)
            if age < datetime.timedelta(days=7):
                return False
        except ValueError:
            pass
    with db() as conn:
        if last:
            n = conn.execute("SELECT COUNT(*) AS n FROM messages WHERE role='user' AND created > ?",
                             (last,)).fetchone()["n"]
        else:
            n = conn.execute("SELECT COUNT(*) AS n FROM messages WHERE role='user'").fetchone()["n"]
    return n >= 30


def reflect():
    """Look at recent conversations and propose changes.
    Returns (number_of_new_proposals, message), or None if it couldn't run."""
    if _llm is None:
        return None
    since = (datetime.datetime.now() - datetime.timedelta(days=14)).isoformat(timespec="seconds")
    with db() as conn:
        rows = conn.execute(
            "SELECT role, text FROM messages WHERE created >= ? ORDER BY id DESC LIMIT 200",
            (since,)).fetchall()
    rows = list(reversed(rows))
    if sum(1 for r in rows if r["role"] == "user") < 6:
        return 0, "I haven't seen enough of our conversations yet to spot patterns, sir."

    transcript = "\n".join(
        f"{'USER' if r['role'] == 'user' else 'JARVIS'}: {r['text'][:300]}" for r in rows)[-12000:]
    with db() as conn:
        earlier_rows = conn.execute(
            "SELECT text, status FROM proposals ORDER BY id DESC LIMIT 40").fetchall()
    earlier = "\n".join(f"- ({r['status']}) {r['text']}" for r in earlier_rows) or "(none)"
    profile = "\n".join(l for l in profile_text().splitlines() if "(edit me" not in l)

    prompt = REFLECT_PROMPT.format(profile=profile, earlier=earlier, transcript=transcript)
    try:
        data = _parse_json(_llm(prompt, system=REFLECT_SYSTEM, json_mode=True))
    except Exception as error:
        print(f"  [memory] reflection failed ({str(error)[:100]})")
        return None
    if not isinstance(data, dict):
        return None

    new = 0
    for item in (data.get("proposals") or [])[:5]:
        if isinstance(item, dict) and add_proposal(
                item.get("kind"), item.get("text"), item.get("reason")):
            new += 1
    set_meta("last_reflection", _now())
    if new == 0:
        return 0, "I reviewed our recent conversations and have nothing new to suggest just yet."
    return new, f"I have {new} new suggestion{'s' if new != 1 else ''}."