"""
privacy.py - removes sensitive-looking details from text BEFORE it is sent to the cloud AI.

Your screen still shows the original text. Only the copy that goes to Gemini is cleaned:
  - web links are shortened to just the website name (links often contain secret tokens)
  - passwords, verification codes, card numbers, ID numbers and account numbers are blanked
  - very long random-looking strings (keys, tokens) are blanked
This is a safety net, not a guarantee. It can't catch everything.
"""

import re
from urllib.parse import urlparse

_URL = re.compile(r"https?://[^\s<>\")\]]+", re.IGNORECASE)
_PASSWORD = re.compile(r"(?i)\b(password|passcode|passphrase|pwd)\b(\s*(?:is|:|=)\s*)?\S+")
_CODE = re.compile(
    r"(?i)\b(code|otp|pin|verification|security code|one[- ]time)\b([^0-9\n]{0,25})(\d{4,8})\b")
_ACCOUNT = re.compile(r"(?i)\b(account|acct|routing|iban|swift)\b([^0-9\n]{0,15})(\d{6,})")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")


def _shorten_link(match):
    host = urlparse(match.group(0)).netloc or "link"
    return f"[link: {host}]"


def redact(text):
    """Return a cleaned copy of text that is safer to send to a cloud AI."""
    if not text:
        return ""
    text = _URL.sub(_shorten_link, text)
    text = _PASSWORD.sub(lambda m: f"{m.group(1)} [redacted]", text)
    text = _CODE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)
    text = _ACCOUNT.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", text)
    text = _SSN.sub("[redacted]", text)
    text = _CARD.sub("[redacted number]", text)
    text = _LONG_TOKEN.sub("[redacted]", text)
    return text