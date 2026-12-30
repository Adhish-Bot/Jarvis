"""
speed_check.py - measures each stage of Jarvis on YOUR computer, so we know
exactly what is slow: the internet/AI, the voice, or the listening.
No microphone needed. Takes about a minute.
"""

import ctypes
import time

import numpy as np

import brain
import ears
import mouth

SENTENCE = "Good day, sir. I am ready to assist you with whatever you need today."


def verdict(seconds, good, okay):
    return "good" if seconds <= good else "okay" if seconds <= okay else "SLOW"


def ram_status():
    """Windows only: how full is your memory?"""
    try:
        class MemStatus(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
        status = MemStatus()
        status.dwLength = ctypes.sizeof(MemStatus)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.dwMemoryLoad, status.ullTotalPhys / 1024 ** 3
    except Exception:
        return None


def test_gemini():
    """Time to first words and to the full answer, for the first model that works."""
    for model in brain.MODELS:
        results = []
        try:
            for run in (1, 2):   # the first run includes opening the connection
                start = time.perf_counter()
                first = None
                for chunk in brain.client.models.generate_content_stream(
                        model=model, contents="Say hello in one short sentence.",
                        config=brain.make_config(model, True, system="Answer in one short sentence.")):
                    if first is None and (chunk.text or ""):
                        first = time.perf_counter() - start
                total = time.perf_counter() - start
                results.append((first if first is not None else total, total))
                print(f"   run {run}: first words after {results[-1][0]:.1f}s, "
                      f"complete after {total:.1f}s")
            return model, results[-1][0]
        except Exception as error:
            print(f"   {model} failed ({str(error)[:100]}), trying the next model...")
    return None, None


def test_voice():
    mouth.load_voice()
    mouth.warm_up()
    best = None
    for run in (1, 2):
        start = time.perf_counter()
        audio, rate = mouth._synthesize(SENTENCE)
        took = time.perf_counter() - start
        if audio is None:
            return None, None, None, None
        best = (took, audio, rate)
    return best[0], len(best[1]) / best[2], best[1], best[2]


def test_hearing(audio, rate):
    start = time.perf_counter()
    ears.load_model()
    print(f"   model loaded in {time.perf_counter() - start:.1f}s (happens once at startup)")
    wave = audio.astype(np.float32) / 32768.0
    target = int(len(wave) * 16000 / rate)                       # resample to 16,000 Hz
    wave = np.interp(np.linspace(0, len(wave) - 1, target), np.arange(len(wave)), wave)
    wave = wave.astype(np.float32)
    took, text = None, ""
    for run in (1, 2):
        start = time.perf_counter()
        text = ears.transcribe(wave)
        took = time.perf_counter() - start
        print(f"   run {run}: transcribing {len(wave) / 16000:.1f}s of speech took {took:.1f}s")
    return took, text


def main():
    print("=" * 60)
    print("  JARVIS SPEED CHECK")
    print("=" * 60)

    ram = ram_status()
    if ram:
        print(f"\n1. Memory: {ram[0]}% of your {ram[1]:.1f}GB RAM is in use right now.")
        if ram[0] > 85:
            print("   -> Nearly full. Close browser tabs and other apps, then run this again.")
    else:
        print("\n1. Memory: (couldn't read it on this system)")

    print("\n2. Internet + Gemini (the AI brain):")
    model, gem_first = test_gemini()

    print("\n3. Voice (turning text into speech):")
    synth, seconds_of_speech, audio, rate = test_voice()
    if synth is None:
        print("   Piper isn't available, so the Windows backup voice is in use.")
    else:
        print(f"   made {seconds_of_speech:.1f}s of speech in {synth:.1f}s")

    print("\n4. Hearing (turning speech into text):")
    hear, heard = (None, "")
    if audio is not None:
        hear, heard = test_hearing(audio, rate)
        print(f"   it heard: \"{heard}\"")
    else:
        print("   skipped (needs the voice test to work first)")

    print("\n" + "=" * 60)
    print("  RESULTS")
    print("=" * 60)
    parts = []
    if gem_first is not None:
        print(f"  AI / internet : first words in {gem_first:.1f}s   [{verdict(gem_first, 1.5, 3)}]   ({model})")
        parts.append(gem_first)
    else:
        print("  AI / internet : could not get an answer from any model   [SLOW]")
    if synth is not None:
        print(f"  Voice         : {synth:.1f}s per sentence       [{verdict(synth, 1.0, 2)}]")
        parts.append(synth)
    if hear is not None:
        print(f"  Hearing       : {hear:.1f}s to transcribe       [{verdict(hear, 1.5, 3)}]")
        parts.append(hear + ears.SILENCE_TO_STOP)
    if len(parts) == 3:
        print(f"\n  Estimated wait from the end of your sentence to his first word: "
              f"about {sum(parts):.1f}s")

    print("\n  What to do about anything marked SLOW:")
    print("   AI / internet -> try a phone hotspot, turn off any VPN, and pause antivirus web")
    print("                    protection. Or put a lighter model first in .env (JARVIS_MODELS).")
    print("   Voice/Hearing -> your processor is busy. Close other apps (browser tabs especially).")
    print("=" * 60)


if __name__ == "__main__":
    main()