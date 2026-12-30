"""
fastpath.py - answers simple questions instantly, on your own computer.
No internet, no waiting for Gemini. Anything not recognised returns None
and goes to the normal brain.
"""

import datetime
import re


def _norm(text):
    """Lowercase, strip punctuation and filler words so phrasing differences don't matter."""
    t = text.lower().replace("'", "").replace("\u2019", "")
    t = re.sub(r"[^a-z0-9 ]", " ", t)
    t = re.sub(r"\b(jarvis|hey|please|right now|now|tell me|can you|could you|do you know)\b", " ", t)
    return " ".join(t.split())


_TIME = re.compile(r"^(what is |whats |what )?(the )?(current )?time( is it)?$")
_DATE = re.compile(
    r"^((what is |whats |what )?(the |todays )?(current )?date( today)?"
    r"|what day is it( today)?|what day is today|whats today|what is today)$")
_THANKS = re.compile(
    r"^(thanks|thank you|thank you very much|thank you so much|thanks a lot|many thanks|cheers)$")
_HELLO = re.compile(r"^(hello|hi|hello there|hi there|good morning|good afternoon|good evening)$")


def answer(text, address="sir"):
    """Return an instant reply, or None if this needs the full brain."""
    n = _norm(text)
    if not n:
        return None
    now = datetime.datetime.now()

    if _TIME.match(n):
        return f"It is {now.strftime('%I:%M %p').lstrip('0')}, {address}."
    if _DATE.match(n):
        return f"Today is {now.strftime('%A, %B')} {now.day}, {now.year}, {address}."
    if _THANKS.match(n):
        return f"You are most welcome, {address}."
    if _HELLO.match(n):
        greeting = ("Good morning" if now.hour < 12
                    else "Good afternoon" if now.hour < 18 else "Good evening")
        return f"{greeting}, {address}. How may I help?"
    return None