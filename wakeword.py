"""
wakeword.py - listens quietly for "Hey Jarvis".
Runs entirely on your computer. Nothing is recorded or sent anywhere.
"""

import os
from pathlib import Path

import numpy as np
import sounddevice as sd
from dotenv import load_dotenv

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

SAMPLE_RATE = 16000
FRAME = 1280   # 80 milliseconds of audio - the size openWakeWord likes best

# How sure it must be (0 to 1) before waking up.
# Lower = more sensitive (but more false alarms). Higher = stricter.
THRESHOLD = float(os.getenv("JARVIS_WAKE_THRESHOLD", "0.5"))

_mic = os.getenv("JARVIS_MIC", "")
MIC_DEVICE = int(_mic) if _mic.isdigit() else None

LOCAL_DIR = BASE_DIR / "models" / "wakeword"   # used if you downloaded files by hand

_model = None


def load_model():
    """Load the wake word model once."""
    global _model
    if _model is not None:
        return _model

    from openwakeword.model import Model

    wake = LOCAL_DIR / "hey_jarvis_v0.1.onnx"
    mel = LOCAL_DIR / "melspectrogram.onnx"
    emb = LOCAL_DIR / "embedding_model.onnx"

    if wake.exists() and mel.exists() and emb.exists():
        try:
            _model = Model(wakeword_models=[str(wake)], inference_framework="onnx",
                           melspec_model_path=str(mel), embedding_model_path=str(emb))
            return _model
        except TypeError:
            pass   # this version doesn't accept those options; use the default loader

    _model = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
    return _model


def reset():
    """Clear the model's short audio memory so it can't re-trigger on old sound."""
    model = load_model()
    if hasattr(model, "reset"):
        model.reset()
    for _ in range(15):   # feed ~1 second of silence
        model.predict(np.zeros(FRAME, dtype=np.int16))


def wait_for_wake(interrupt=None):
    """
    Listen until 'Hey Jarvis' is heard.
    Returns True when the wake word is heard.
    Returns False if interrupt() becomes True first (for example, you typed something).
    """
    model = load_model()
    reset()
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                        device=MIC_DEVICE, blocksize=FRAME) as stream:
        while True:
            if interrupt and interrupt():
                return False
            data, _ = stream.read(FRAME)
            scores = model.predict(data.flatten())
            if scores and max(scores.values()) >= THRESHOLD:
                return True