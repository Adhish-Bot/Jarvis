"""
jarvis.py - Phase 4.5: long-term memory, a profile, and reflection (with your approval).
Say "Hey Jarvis", type, or press Enter to talk.
"""

import queue
import re
import subprocess
import threading
import time

import brain
import display
import ears
import fastpath
import memory
import mouth
import wakeword

try:
    import winsound   # Windows-only: plays the small "I'm listening" beep
except ImportError:
    winsound = None

EXIT_WORDS = {"exit", "quit", "goodbye", "goodbye jarvis", "shut down", "shutdown"}
FOLLOW_UP_SECONDS = 6
SHOW_MEMORY_PHRASES = {"/memories", "show my memories", "show memories",
                       "what do you remember", "what do you remember about me",
                       "what do you know about me"}
REVIEW_PHRASES = {"/proposals", "review suggestions", "review my suggestions",
                  "show suggestions", "show me your suggestions", "any suggestions"}

voice_on = True
typed_lines = queue.Queue()   # lines you type while he listens for the wake word
notices = queue.Queue()       # things Jarvis wants to tell you between conversations
review_queue = []             # suggestions waiting for your yes / no


def read_keyboard():
    """Runs in the background so typing works while he listens for the wake word."""
    while True:
        try:
            line = input()
        except EOFError:
            return
        typed_lines.put(line.strip())


def say(text, screen=""):
    """Show the reply on the panel, print it, and speak it."""
    print("Jarvis:", text)
    if screen:
        print("  [details are on the output panel]")
    display.show_jarvis(text, screen)
    if voice_on:
        display.set_state("speaking")
        mouth.speak(text)
    display.set_state("idle")


def beep():
    if winsound:
        try:
            winsound.Beep(900, 120)
        except Exception:
            pass


def plural(n, word):
    if n == 1:
        return f"{n} {word}"
    if word.endswith("y"):
        return f"{n} {word[:-1]}ies"
    return f"{n} {word}s"


# ======================================================================
# Reviewing Jarvis's suggestions (approve / reject)
# ======================================================================

def classify_answer(cleaned):
    """Understand a yes / no / skip / stop, spoken or typed."""
    words = re.findall(r"[a-z']+", cleaned)      # ignores commas, full stops, etc.
    if not words:
        return None
    first = words[0]
    cleaned = " ".join(words)
    if first in {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "approve",
                 "y", "correct", "absolutely", "definitely"} \
            or cleaned in {"go ahead", "do it", "please do", "remember it"}:
        return "yes"
    if first in {"no", "nope", "nah", "reject", "n", "never"} \
            or cleaned.startswith(("don't", "do not", "never mind")):
        return "no"
    if first in {"skip", "later", "next", "pass", "s"} or cleaned in {"not now", "maybe later"}:
        return "skip"
    if first in {"stop", "cancel", "enough"} or cleaned == "that's enough":
        return "stop"
    return None


def ask_next_suggestion():
    p = review_queue[0]
    kind = "a preference" if p["kind"] == "preference" else "something to remember"
    reason = p["reason"].rstrip(".")
    say(f"Suggestion: {p['text']} The reason: {reason}. Shall I remember that?",
        screen=f"**Suggestion** ({kind}): {p['text']}\n\n*Why:* {p['reason']}\n\n"
               f"Say **yes**, **no**, **skip** or **stop**.")


def start_review():
    global review_queue
    review_queue = list(memory.pending_proposals())
    if not review_queue:
        say(f"I have no suggestions waiting, {brain.HOW_TO_ADDRESS_ME}.")
        return
    say(f"I have {plural(len(review_queue), 'suggestion')}. Please answer yes, no, skip, or stop.")
    ask_next_suggestion()


def answer_review(kind):
    global review_queue
    proposal = review_queue[0]
    if kind in ("yes", "no"):
        memory.resolve_proposal(proposal["id"], kind == "yes")
        review_queue.pop(0)
        say("Understood. I'll remember that." if kind == "yes" else "Very well. I'll leave it.")
    elif kind == "skip":
        review_queue.pop(0)
        say("Skipped for now.")
    elif kind == "stop":
        review_queue = []
        say("Very well. We can continue another time.")
        return
    if review_queue:
        ask_next_suggestion()
    else:
        say("That was the last one. Thank you.")


def run_reflection():
    say("Let me review our recent conversations.")
    display.set_state("thinking")
    result = memory.reflect()
    display.set_state("idle")
    if result is None:
        say("I couldn't complete the review just now. Please try again shortly.")
        return
    count, note = result
    if count == 0:
        say(note)
    else:
        start_review()


# ======================================================================
# Memory commands
# ======================================================================

def show_memories():
    rows = memory.list_memories(limit=40)
    if not rows:
        say(f"I haven't stored any memories yet, {brain.HOW_TO_ADDRESS_ME}. They build up as we talk.")
        return
    total = memory.count_memories()
    display.show_card(
        "table", title=f"What I remember about you ({total} memories)",
        columns=["#", "Memory", "Type", "Saved"],
        rows=[[str(r["id"]), r["text"], r["category"], r["created"][:10]] for r in rows])
    say(f"I hold {plural(total, 'memory')} about you, and the most recent are on your screen. "
        f"To delete one, type forget followed by its number.")


def memory_command(text):
    """Handle memory-related requests. Returns True if the text was one of them."""
    stripped = text.strip()
    cleaned = stripped.lower().strip(" .!?")
    cmd, _, arg = stripped.partition(" ")
    cmd, arg = cmd.lower(), arg.strip()

    # "Remember that ..." / "Remember to ..." / "/remember ..."
    m = re.match(r"^(?:please\s+)?(?:jarvis[, ]+)?(?:remember|don'?t forget|do not forget)"
                 r"\s+(that|to)\s+(.+)$", stripped, re.IGNORECASE)
    if m or cmd == "/remember":
        if m:
            wants_to = m.group(1).lower() == "to"
            note = ("The user wants to remember to " if wants_to else "The user says: ") + m.group(2).strip()
        else:
            wants_to = False
            note = ("The user says: " + arg) if arg else ""
        if not note:
            say("What shall I remember?")
            return True
        memory_id, why = memory.add_memory(note, category="fact", importance=4, source="you asked")
        if memory_id:
            say("Noted. I can't set timed reminders yet, but I'll keep it in mind." if wants_to
                else "Noted. I'll remember that.")
        elif why == "duplicate":
            say("I already have that noted.")
        elif why == "sensitive":
            say("That looks sensitive, like a password or a number, so I won't store it.")
        elif why == "incognito":
            say("Incognito mode is on, so I'm not saving anything right now.")
        else:
            say("I couldn't save that one.")
        return True

    if cmd == "/memories" or cleaned in SHOW_MEMORY_PHRASES \
            or cleaned.startswith(("what do you remember", "what do you know about me")):
        show_memories()
        return True

    if cmd == "/forget":
        if arg.isdigit() and memory.delete_memory(int(arg)):
            say(f"Memory number {arg} has been forgotten.")
        else:
            say("Please give me the number of a memory, as shown in the memories list.")
        return True

    if cmd == "/profile":
        display.show_card("info", title="Your profile", body=memory.profile_text())
        say("Your profile is on screen. Type editprofile with a slash to change it.")
        return True

    if cmd == "/editprofile":
        subprocess.Popen(["notepad.exe", str(memory.PROFILE_PATH)])
        say("Opening your profile in Notepad. Save and close it when you're done.")
        return True

    if cmd == "/incognito":
        memory.incognito = not memory.incognito
        say("Incognito mode is on. I won't save anything new." if memory.incognito
            else "Incognito mode is off. I'm saving memories again.")
        return True

    if cmd == "/reflect":
        run_reflection()
        return True

    if cleaned in REVIEW_PHRASES:
        start_review()
        return True

    if cmd in ("/approve", "/reject"):
        if arg.isdigit():
            result = memory.resolve_proposal(int(arg), cmd == "/approve")
            if result:
                say("Done." if cmd == "/approve" else "Understood, I've discarded it.")
                return True
        say("I couldn't find a waiting suggestion with that number.")
        return True

    return False


# ======================================================================
# The main request handler
# ======================================================================

def handle(text):
    """Deal with one request. Returns False if Jarvis should shut down."""
    global voice_on
    cleaned = text.lower().strip(" .!?")

    if cleaned in EXIT_WORDS:
        return False

    # While reviewing suggestions, treat yes/no/skip/stop as answers
    if review_queue:
        kind = classify_answer(cleaned)
        if kind:
            answer_review(kind)
            return True
        if not cleaned.startswith("/") and not cleaned.startswith("what do you"):
            say("Please answer yes, no, skip, or stop.")
            return True

    if cleaned == "/clear":
        brain.clear_history()
        display.clear()
        say("Memory of this conversation cleared. Long-term memories are untouched.")
        return True
    if cleaned == "/mute":
        voice_on = False
        print("  [voice muted]")
        return True
    if cleaned == "/unmute":
        voice_on = True
        say("Voice restored.")
        return True

    if memory_command(text):
        return True

    if cleaned.startswith("/"):
        print("  [unknown command]")
        return True

    # Instant local answers (time, date, thanks, hello): no internet needed
    local = fastpath.answer(text, brain.HOW_TO_ADDRESS_ME)
    if local:
        brain.log_event("user", text)
        brain.log_event("jarvis", local)
        display.show_user(text)
        say(local)
        return True

    brain.log_event("user", text)
    display.show_user(text)
    display.set_state("thinking")
    t0 = time.perf_counter()
    first_word = []

    def on_sentence(sentence):
        """Called the moment each sentence is ready, so he starts speaking right away."""
        if not first_word:
            first_word.append(time.perf_counter() - t0)
            display.set_state("speaking")
        print("Jarvis:", sentence)
        if voice_on:
            mouth.enqueue(sentence)

    try:
        reply = brain.stream_jarvis(text, on_sentence=on_sentence)
    except Exception as error:
        reply = "I'm having trouble reaching my brain. " + str(error)[:200]
        on_sentence(reply)
    brain.log_event("jarvis", reply)
    speech, screen = brain.split_reply(reply)
    display.show_jarvis(speech, screen)
    if screen:
        print("  [details are on the output panel]")
    if voice_on:
        mouth.wait_until_done()
    display.set_state("idle")
    if first_word:
        print(f"  [timing] first word {first_word[0]:.1f}s after your request, "
              f"finished after {time.perf_counter() - t0:.1f}s")
    return True


def voice_conversation():
    """Listen, answer, and keep listening briefly for follow-ups.
    Returns False if Jarvis should shut down."""
    wait = 8.0
    while True:
        beep()
        display.set_state("listening")
        print("  [listening...]")
        heard = ears.listen(max_wait=wait)
        if not heard:
            print("  [heard nothing - back to waiting]")
            display.set_state("idle")
            return True
        print("You (voice):", heard)
        if not handle(heard):
            return False
        wait = FOLLOW_UP_SECONDS if not review_queue else 10.0


def background_memory_work():
    """Runs shortly after startup: files away old conversations and reflects if due."""
    time.sleep(10)
    try:
        saved = memory.consolidate_pending(include_current=False)
        if saved:
            print(f"  [memory] filed {plural(saved, 'new memory')} from earlier conversations")
        if memory.should_reflect():
            memory.reflect()
        waiting = len(memory.pending_proposals())
        if waiting:
            notices.put(f"I have {plural(waiting, 'suggestion')} for you to review, "
                        f"{brain.HOW_TO_ADDRESS_ME}. Say 'review suggestions' whenever you like.")
    except Exception as error:
        print(f"  [memory] background work failed ({error})")


def main():
    print("=" * 62)
    print("  JARVIS online.")
    print("  Say 'Hey Jarvis' | or type a message | or press Enter to speak")
    print("  Memory: /memories /forget N /profile /editprofile /remember")
    print("          /reflect /incognito      Other: /mute /unmute /clear exit")
    print("=" * 62)

    display_ok = display.start()

    print("  [warming up hearing, voice and wake word...]")
    ears.load_model()
    mouth.load_voice()
    mouth.warm_up()

    wake_ok = True
    try:
        wakeword.load_model()
    except Exception as error:
        wake_ok = False
        print(f"  [note] Wake word unavailable ({error})")
        print("  [note] Falling back to typing / Enter-to-speak only.")

    memory.maintenance()
    if display_ok:
        display.ensure_windows()
        display.set_state("idle")
        display.show_card(
            "info", title="JARVIS online",
            body="Say **Hey Jarvis**, type in the terminal, or press Enter to talk.\n\n"
                 f"I hold **{memory.count_memories()}** memories about you.\n\n"
                 "Try: *remember that ...*, *what do you remember about me*, "
                 "*review suggestions*")

    threading.Thread(target=read_keyboard, daemon=True).start()
    threading.Thread(target=background_memory_work, daemon=True).start()

    brain.log_event("system", "session started")
    say(f"Good day, {brain.HOW_TO_ADDRESS_ME}. Jarvis is online.")

    keep_running = True
    while keep_running:
        while not notices.empty():
            say(notices.get())

        print("\n  Waiting... say 'Hey Jarvis', or type, or press Enter.")
        display.set_state("idle")

        woke = False
        if wake_ok:
            woke = wakeword.wait_for_wake(interrupt=lambda: not typed_lines.empty())

        if woke:
            print("  [wake word heard]")
            keep_running = voice_conversation()
        else:
            line = typed_lines.get()
            if line == "":
                keep_running = voice_conversation()
            else:
                keep_running = handle(line)

    brain.log_event("system", "session ended")
    if memory.current_session_turns() > 0:
        say("One moment while I file away what we discussed.")
        display.set_state("thinking")
        try:
            saved = memory.consolidate_pending(include_current=True)
            if saved:
                print(f"  [memory] filed {plural(saved, 'new memory')}")
        except Exception as error:
            print(f"  [memory] could not file memories now ({error}). I'll try again next time.")
    say("Shutting down. Good day.")
    display.set_state("offline")


if __name__ == "__main__":
    main()