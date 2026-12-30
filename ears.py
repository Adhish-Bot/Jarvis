"""
ears.py - records your voice from the microphone and turns it into text.
Uses faster-whisper, which runs entirely on your own computer.
"""

import os
import time
from collections import deque
from pathlib import Path

import numpy as np
import sounddevice as sd
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

SAMPLE_RATE = 16000        # Whisper expects 16,000 samples per second
BLOCK_SECONDS = 0.1        # we check the volume every 0.1 seconds

# Settings you can change in .env:
MODEL_SIZE = os.getenv("JARVIS_WHISPER", "base.en")            # model name or folder path
SILENCE_TO_STOP = float(os.getenv("JARVIS_SILENCE", "0.8"))    # quiet seconds that end your sentence
CPU_THREADS = int(os.getenv("JARVIS_THREADS", "6"))            # your Ryzen 5 3500 has 6 cores

_mic = os.getenv("JARVIS_MIC", "")
MIC_DEVICE = int(_mic) if _mic.isdigit() else None    # None = Windows default mic

_model = None


def load_model():
    """Load the speech recognition model and warm it up so the first request isn't slow."""
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        print("  [loading speech recognition...]")
        try:
            _model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8",
                                  cpu_threads=CPU_THREADS)
        except TypeError:   # older version without that option
            _model = WhisperModel(MODEL_SIZE, device="cpu", compute_type="int8")
        try:
            segments, _ = _model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32),
                                            language="en", beam_size=1)
            list(segments)
        except Exception:
            pass
    return _model


def _volume(block):
    """How loud is this slice of audio? (root-mean-square level)"""
    return float(np.sqrt(np.mean(np.square(block))))


def record_until_silence(max_wait=8.0, max_length=30.0, silence_to_stop=None):
    """
    Wait for you to start talking, record, and stop after a pause.
    Returns audio as a numpy array, or None if you never spoke.
    """
    if silence_to_stop is None:
        silence_to_stop = SILENCE_TO_STOP
    block_size = int(SAMPLE_RATE * BLOCK_SECONDS)
    frames = []
    preroll = deque(maxlen=3)   # keeps the last 0.3s so the first word isn't clipped

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                        device=MIC_DEVICE, blocksize=block_size) as stream:
        # Measure background noise for 0.3 seconds to set a talking threshold
        ambient = [_volume(stream.read(block_size)[0]) for _ in range(3)]
        threshold = min(max(float(np.median(ambient)) * 3, 0.01), 0.05)

        started = False
        silent_blocks = 0
        t0 = time.time()

        while True:
            data, _ = stream.read(block_size)
            level = _volume(data)

            if not started:
                if level > threshold:
                    started = True
                    frames.extend(preroll)
                    frames.append(data)
                else:
                    preroll.append(data)
                    if time.time() - t0 > max_wait:
                        return None
            else:
                frames.append(data)
                silent_blocks = silent_blocks + 1 if level < threshold else 0
                if silent_blocks * BLOCK_SECONDS >= silence_to_stop:
                    break
                if len(frames) * BLOCK_SECONDS > max_length:
                    break

    return np.concatenate(frames).flatten()


def transcribe(audio):
    """Turn a numpy audio array (16 kHz, float32) into text."""
    model = load_model()
    segments, _ = model.transcribe(
        audio, language="en", beam_size=1, temperature=0.0,
        without_timestamps=True, condition_on_previous_text=False, vad_filter=True)
    return " ".join(s.text.strip() for s in segments).strip()   # the real work happens here


def listen(max_wait=8.0):
    """Record one spoken phrase and return it as text ('' if nothing was heard)."""
    audio = record_until_silence(max_wait=max_wait)
    if audio is None:
        return ""
    t1 = time.perf_counter()
    text = transcribe(audio)
    print(f"  [timing] recorded {len(audio) / SAMPLE_RATE:.1f}s of audio, "
          f"transcribing took {time.perf_counter() - t1:.1f}s")
    return text