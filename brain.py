"""
brain.py - the thinking part of Jarvis.
Sends your conversation to Gemini, adds what Jarvis remembers about you,
streams the reply back sentence by sentence, and keeps the activity log.

Settings now live in your .env file, so replacing this file never resets them:
    JARVIS_ADDRESS=sir          (what Jarvis calls you)
    JARVIS_MODELS=name1,name2   (Gemini models to try, in order)
"""

import os
import re
import sys
import json
import time
import datetime
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import types

import memory

# ---------- SETUP ----------

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

HOW_TO_ADDRESS_ME = os.getenv("JARVIS_ADDRESS", "sir")
DEFAULT_MODELS = "gemini-3.5-flash-lite,gemini-3.5-flash,gemini-2.5-flash"
MAX_HISTORY_MESSAGES = 30   # how much recent chat it remembers within one conversation

API_KEY = os.getenv("GEMINI_API_KEY")
if not API_KEY:
    print("No API key found. Check that your .env file exists in this folder")
    print("and contains a line:  GEMINI_API_KEY=your_key")
    input("Press Enter to close...")
    sys.exit(1)

MODELS = [m.strip() for m in os.getenv("JARVIS_MODELS", DEFAULT_MODELS).split(",")]

if os.getenv("JARVIS_FORCE_IPV4") == "1":
    # Some networks are slow or broken over IPv6. This makes Jarvis use IPv4 only.
    import socket
    _real_getaddrinfo = socket.getaddrinfo

    def _ipv4_only(host, port, family=0, type=0, proto=0, flags=0):
        return _real_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = _ipv4_only


def _make_client(timeout_ms):
    try:
        return genai.Client(api_key=API_KEY, http_options=types.HttpOptions(timeout=timeout_ms))
    except Exception:
        return genai.Client(api_key=API_KEY)   # older library version: no timeout option


# Chat gives up quickly on a model that isn't answering, so the next one can take over.
client = _make_client(int(os.getenv("JARVIS_TIMEOUT_MS", "12000")))
# Memory reviews are not urgent, so they are allowed to take longer.
slow_client = _make_client(40000)

# A model that fails is skipped for a while, so you only pay the delay once, not every question.
_cooldown = {}


def _usable_models():
    now = time.time()
    ready = [m for m in MODELS if _cooldown.get(m, 0) <= now]
    return ready or MODELS            # if every model is resting, try them all


def _bench(model, error):
    """Rest a failing model: 1 minute for rate limits, 10 minutes for anything else."""
    text = str(error)
    rate_limited = "429" in text or "RESOURCE_EXHAUSTED" in text or "quota" in text.lower()
    seconds = 60 if rate_limited else 600
    _cooldown[model] = time.time() + seconds
    print(f"  [note] skipping {model} for the next {seconds // 60} minute(s)")

LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

history = []   # short-term memory of this conversation


def build_system_prompt(user_text=""):
    """Personality + rules + what Jarvis remembers. Rebuilt for every question."""
    now = datetime.datetime.now().strftime("%A, %d %B %Y, %I:%M %p")
    base = f"""You are JARVIS, a personal AI assistant with the polished, dry-witted manner
of a British butler. Address the user as "{HOW_TO_ADDRESS_ME}".
The current date and time is {now}.

Your answers are SPOKEN ALOUD, and can also appear in a second window (the output screen).

Rules for the spoken part (always required):
- 1-3 short, conversational sentences. Plain text only: no markdown, bullets,
  asterisks or emojis. Get to the answer in the FIRST sentence.
- If asked to explain something, explain simply, as to a curious beginner.
- If you don't know something or can't do something yet, say so plainly.
- The user speaks through a microphone, so a word may occasionally be misheard.
  If a request seems garbled, politely ask them to repeat it.

Optional on-screen part:
- When the answer is better shown than spoken (lists, steps, comparisons, tables,
  code, or longer explanations), write your short spoken part first, then a line
  containing exactly ---SCREEN--- and then the details in markdown. Headings,
  bullet lists, **bold**, and tables are supported.
- Briefly mention in the spoken part that details are on the screen. Never read the
  on-screen part aloud.
- For simple questions, do NOT include a screen part.

About memory and abilities:
- You have a long-term memory. Important things the user tells you are filed away
  automatically after each conversation, so you may say you'll make a note of something.
- You cannot yet set reminders, open files, or control the computer. Never pretend you can.
"""
    try:
        extra = memory.context_for(user_text)
    except Exception as error:
        print(f"  [note] memory lookup failed ({error})")
        extra = ""
    return base + extra


def make_config(model, fast=True, user_text="", system=None, json_mode=False):
    """Request settings. fast=True asks the model to think as little as possible."""
    kwargs = {"system_instruction": system if system is not None else build_system_prompt(user_text)}
    if json_mode:
        kwargs["response_mime_type"] = "application/json"
    if fast:
        try:
            if model.startswith("gemini-3"):
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="minimal")
            elif model.startswith("gemini-2.5") and "pro" not in model:
                kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        except Exception:
            pass   # this library version doesn't support the option; carry on without it
    return types.GenerateContentConfig(**kwargs)


_SCREEN_MARK = re.compile(r"\n?\s*-{2,}\s*SCREEN\s*-{2,}\s*", re.IGNORECASE)
_SENTENCE_END = re.compile(r"[.!?]+[\"')\]]*\s+")


def split_reply(text):
    """Split a reply into (what to say aloud, what to show on screen)."""
    parts = _SCREEN_MARK.split(text, maxsplit=1)
    if len(parts) == 2:
        speech, screen = parts[0].strip(), parts[1].strip()
        return (speech or "The details are on your screen."), screen
    return text.strip(), ""


def _emit_ready(full, cursor, on_sentence, final=False):
    """Hand every finished spoken sentence to on_sentence().
    Returns (new cursor, whether the on-screen part has started)."""
    remainder = full[cursor:]
    mark = _SCREEN_MARK.search(remainder)
    if mark:
        zone, in_screen, flush = remainder[:mark.start()], True, True
    else:
        zone, in_screen, flush = remainder, False, final

    pos = 0
    for m in _SENTENCE_END.finditer(zone):
        sentence = zone[pos:m.end()].strip()
        pos = m.end()
        if sentence:
            on_sentence(sentence)
    if flush:
        tail = zone[pos:].strip()
        if tail:
            on_sentence(tail)
        pos = len(zone)
    return cursor + pos, in_screen


def log_event(role, text):
    """Append one line to today's log file (one JSON object per line)."""
    log_file = LOG_DIR / f"{datetime.date.today()}.jsonl"
    entry = {"time": datetime.datetime.now().isoformat(timespec="seconds"),
             "role": role, "text": text}
    with open(log_file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def clear_history():
    history.clear()


def _recent_messages():
    recent = history[-MAX_HISTORY_MESSAGES:]
    while recent and recent[0].role != "user":
        recent = recent[1:]
    return recent


def _finish_reply(user_text, reply):
    history.append(types.Content(role="model", parts=[types.Part(text=reply)]))
    memory.add_message("user", user_text)      # saved so it can become long-term memory later
    memory.add_message("jarvis", reply)


def stream_jarvis(user_text, on_sentence=None):
    """Ask Gemini and call on_sentence(text) for each spoken sentence the moment it is
    ready, so Jarvis can start talking before the whole reply has arrived.
    Returns the complete reply text."""
    history.append(types.Content(role="user", parts=[types.Part(text=user_text)]))
    recent = _recent_messages()

    spoken = [0]

    def emit(sentence):
        spoken[0] += 1
        if on_sentence:
            on_sentence(sentence)

    last_error = None
    for model in _usable_models():
        for fast in (True, False):
            started = time.perf_counter()
            full, cursor, in_screen, first = "", 0, False, None
            try:
                stream = client.models.generate_content_stream(
                    model=model, contents=recent,
                    config=make_config(model, fast, user_text=user_text))
                for chunk in stream:
                    piece = chunk.text or ""
                    if not piece:
                        continue
                    if first is None:
                        first = time.perf_counter() - started
                    full += piece
                    if not in_screen:
                        cursor, in_screen = _emit_ready(full, cursor, emit)
                if not in_screen:
                    _emit_ready(full, cursor, emit, final=True)

                reply = full.strip()
                if not reply:
                    reply = "I'm afraid I have nothing to say to that."
                    emit(reply)
                total = time.perf_counter() - started
                print(f"  [timing] {model}: first words after "
                      f"{first if first is not None else total:.1f}s, complete after {total:.1f}s")
                _finish_reply(user_text, reply)
                return reply

            except Exception as error:
                took = time.perf_counter() - started
                if spoken[0] > 0 and full.strip():
                    # Already talking: keep what we have rather than starting over
                    print(f"  [note] {model} stopped early after {took:.1f}s ({str(error)[:100]})")
                    reply = full.strip()
                    _finish_reply(user_text, reply)
                    return reply
                print(f"  [note] {model} failed after {took:.1f}s ({str(error)[:120]})")
                if fast and "thinking" in str(error).lower():
                    continue          # retry this same model without the thinking tweak
                _bench(model, error)
                last_error = error
                break                 # move on to the next model

    history.pop()
    raise last_error


def ask_jarvis(user_text):
    """Ask Gemini and return the whole reply at once (no streaming callback)."""
    return stream_jarvis(user_text, on_sentence=None)


def ask_once(prompt, system="", json_mode=False):
    """A one-off question to Gemini with no conversation history. Returns the reply text.
    Used by the memory system to review conversations."""
    contents = [types.Content(role="user", parts=[types.Part(text=prompt)])]
    system = system or "You are a careful, precise assistant."
    last_error = None
    for model in _usable_models():
        for fast in (True, False):
            try:
                response = slow_client.models.generate_content(
                    model=model, contents=contents,
                    config=make_config(model, fast, system=system, json_mode=json_mode))
                return response.text or ""
            except Exception as error:
                last_error = error
                if fast and "thinking" in str(error).lower():
                    continue
                _bench(model, error)
                break
    raise last_error


# Let the memory system ask Gemini questions
memory.set_llm(ask_once)