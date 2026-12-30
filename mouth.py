"""
mouth.py - speaks text aloud.

Sentences go into a queue. One background thread turns each sentence into speech
while another plays the finished audio, so Jarvis can start talking on the first
sentence while the rest is still being written and prepared.

First choice: Piper (natural British voice, offline).
Backup: Windows' built-in voice, so Jarvis never goes silent.
"""

import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

VOICE_NAME = os.getenv("JARVIS_VOICE", "en_GB-alan-medium")
VOICE_PATH = BASE_DIR / "voices" / f"{VOICE_NAME}.onnx"

_spk = os.getenv("JARVIS_SPEAKER", "")
SPEAKER_DEVICE = int(_spk) if _spk.isdigit() else None   # None = Windows default

_piper_voice = None
_piper_failed = False

_text_q = queue.Queue()      # sentences waiting to be turned into speech
_audio_q = queue.Queue()     # finished audio waiting to be played
_cond = threading.Condition()
_pending = 0                 # sentences not yet fully spoken
_threads_started = False
_start_lock = threading.Lock()


def clean_for_speech(text):
    """Remove symbols that sound strange when read aloud."""
    text = re.sub(r"[*_`#>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def load_voice():
    """Load the Piper voice once. Returns None if unavailable."""
    global _piper_voice, _piper_failed
    if _piper_voice is not None or _piper_failed:
        return _piper_voice
    try:
        from piper import PiperVoice
        if not VOICE_PATH.exists():
            raise FileNotFoundError(f"voice file not found: {VOICE_PATH}")
        _piper_voice = PiperVoice.load(str(VOICE_PATH))
    except Exception as error:
        _piper_failed = True
        print(f"  [note] Piper voice unavailable, using Windows voice instead ({error})")
    return _piper_voice


def _synthesize(text):
    """Turn text into audio. Returns (int16 array, sample rate), or (None, None) on failure."""
    voice = load_voice()
    if voice is None:
        return None, None
    try:
        t0 = time.perf_counter()
        if hasattr(voice, "synthesize_stream_raw"):      # older Piper versions
            raw = b"".join(voice.synthesize_stream_raw(text))
            audio = np.frombuffer(raw, dtype=np.int16)
            rate = voice.config.sample_rate
        else:                                            # newer Piper versions
            chunks = list(voice.synthesize(text))
            audio = np.concatenate([c.audio_int16_array for c in chunks])
            rate = chunks[0].sample_rate
        print(f"  [timing] voice made {len(audio) / rate:.1f}s of speech in "
              f"{time.perf_counter() - t0:.1f}s")
        return audio, rate
    except Exception as error:
        print(f"  [note] Piper failed while preparing speech ({error})")
        return None, None


def _speak_windows(text):
    """Backup voice built into Windows."""
    try:
        try:
            import pythoncom          # needed when running in a background thread
            pythoncom.CoInitialize()
        except Exception:
            pass
        import pyttsx3
        engine = pyttsx3.init()       # fresh each time avoids a known hanging bug
        engine.say(text)
        engine.runAndWait()
    except Exception as error:
        print(f"  [note] Windows voice failed too ({error})")


def _finish_one():
    global _pending
    with _cond:
        _pending -= 1
        _cond.notify_all()


def _synth_loop():
    while True:
        text = _text_q.get()
        audio, rate = _synthesize(text)
        _audio_q.put((text, audio, rate))


def _play_loop():
    while True:
        text, audio, rate = _audio_q.get()
        try:
            if audio is not None:
                sd.play(audio, rate, device=SPEAKER_DEVICE)
                sd.wait()                                # wait until this sentence finishes
            else:
                _speak_windows(text)
        except Exception as error:
            print(f"  [note] playback failed ({error})")
        finally:
            _finish_one()


def _ensure_threads():
    global _threads_started
    with _start_lock:
        if not _threads_started:
            threading.Thread(target=_synth_loop, daemon=True).start()
            threading.Thread(target=_play_loop, daemon=True).start()
            _threads_started = True


def enqueue(text):
    """Add a sentence to be spoken. Returns immediately; speech happens in the background."""
    global _pending
    text = clean_for_speech(text)
    if not text:
        return
    _ensure_threads()
    with _cond:
        _pending += 1
    _text_q.put(text)


def wait_until_done(timeout=120):
    """Block until everything queued has been spoken."""
    with _cond:
        _cond.wait_for(lambda: _pending <= 0, timeout=timeout)


def speak(text):
    """Speak text aloud and wait until finished."""
    enqueue(text)
    wait_until_done()


def warm_up():
    """Make one throwaway sentence at startup so the first real reply isn't slower."""
    try:
        _synthesize("Ready.")
    except Exception:
        pass