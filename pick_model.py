"""
pick_model.py - finds out whether the slowness is your INTERNET or the Gemini MODELS,
then picks the fastest models for you.
Takes 1-2 minutes and uses a handful of tiny requests.
"""

import socket
import ssl
import time

from google import genai
from google.genai import types

import brain

HOST = "generativelanguage.googleapis.com"
SKIP_WORDS = ("image", "tts", "live", "audio", "embedding", "robotics", "computer",
              "vision", "thinking", "learnlm", "veo")


def connection_test():
    """How quickly can this computer open a secure connection to Google?"""
    print("\n1. Your connection to Google (no AI involved)")
    try:
        t = time.perf_counter()
        infos = socket.getaddrinfo(HOST, 443, proto=socket.IPPROTO_TCP)
        print(f"   DNS lookup : {time.perf_counter() - t:.2f}s")
    except Exception as error:
        print(f"   DNS lookup FAILED ({str(error)[:80]}). Your internet may be down.")
        return {}

    times = {}
    for family, label in ((socket.AF_INET, "IPv4"), (socket.AF_INET6, "IPv6")):
        addrs = [i for i in infos if i[0] == family]
        if not addrs:
            print(f"   {label}       : not available on this network")
            continue
        ip = addrs[0][4][0]
        try:
            t = time.perf_counter()
            raw = socket.create_connection((ip, 443), timeout=8)
            tcp = time.perf_counter() - t
            t = time.perf_counter()
            secure = ssl.create_default_context().wrap_socket(raw, server_hostname=HOST)
            handshake = time.perf_counter() - t
            secure.close()
            print(f"   {label}       : connect {tcp:.2f}s, secure handshake {handshake:.2f}s")
            times[label] = tcp + handshake
        except Exception as error:
            print(f"   {label}       : FAILED ({str(error)[:60]})")
            times[label] = None
    return times


def api_roundtrip(client):
    """A tiny authenticated request that involves no AI thinking at all."""
    print("\n2. A tiny request to the Gemini API (lists models, no AI involved)")
    results = []
    for run in (1, 2):
        t = time.perf_counter()
        try:
            next(iter(client.models.list()))
            took = time.perf_counter() - t
            print(f"   run {run}: {took:.2f}s")
            results.append(took)
        except Exception as error:
            print(f"   run {run}: FAILED ({str(error)[:80]})")
            results.append(None)
    return results


def candidate_models(client):
    names = []
    try:
        for m in client.models.list():
            name = m.name.replace("models/", "")
            low = name.lower()
            actions = getattr(m, "supported_actions", None) or []
            if "generateContent" in actions and "flash" in low \
                    and not any(word in low for word in SKIP_WORDS):
                names.append(name)
    except Exception as error:
        print(f"   (couldn't list models: {str(error)[:80]})")
    names = sorted(set(names), reverse=True)[:8]
    for configured in brain.MODELS:          # always test what you currently use
        if configured not in names:
            names.append(configured)
    return names


def time_model(client, model):
    """Time to first words for one short question."""
    for fast in (True, False):
        start = time.perf_counter()
        first, thoughts = None, None
        try:
            stream = client.models.generate_content_stream(
                model=model, contents="What is the capital of France?",
                config=brain.make_config(model, fast, system="Answer in one short sentence."))
            for chunk in stream:
                if first is None and (chunk.text or ""):
                    first = time.perf_counter() - start
                usage = getattr(chunk, "usage_metadata", None)
                if usage is not None and getattr(usage, "thoughts_token_count", None):
                    thoughts = usage.thoughts_token_count
            total = time.perf_counter() - start
            return {"model": model, "ok": True, "first": first if first is not None else total,
                    "total": total, "thoughts": thoughts or 0}
        except Exception as error:
            if fast and "thinking" in str(error).lower():
                continue
            return {"model": model, "ok": False, "first": time.perf_counter() - start,
                    "error": str(error)[:70]}
    return {"model": model, "ok": False, "first": 0, "error": "unknown"}


def main():
    print("=" * 64)
    print("  JARVIS MODEL & CONNECTION CHECK")
    print("=" * 64)

    conn = connection_test()
    client = genai.Client(api_key=brain.API_KEY, http_options=types.HttpOptions(timeout=15000))
    api = api_roundtrip(client)

    print("\n3. How fast does each Gemini model start answering?")
    results = []
    for model in candidate_models(client):
        r = time_model(client, model)
        results.append(r)
        if r["ok"]:
            note = f"   (still used {r['thoughts']} thinking tokens)" if r["thoughts"] else ""
            print(f"   {model:34} first words in {r['first']:5.1f}s{note}")
        else:
            print(f"   {model:34} FAILED after {r['first']:4.1f}s  {r['error']}")
        time.sleep(1.5)       # stay under free-tier per-minute limits

    print("\n" + "=" * 64)
    print("  WHAT THIS MEANS")
    print("=" * 64)

    slow_net = api[-1] is None or api[-1] > 1.5
    if slow_net:
        print("  * Your CONNECTION to Google is slow or unreliable, so even a request with")
        print("    no AI involved is slow. Picking a faster model can only help so much.")
        print("    Try: a phone hotspot, turning off any VPN, pausing antivirus web protection,")
        print("    restarting your router, or sitting closer to it / using 5GHz Wi-Fi.")
    else:
        print("  * Your connection to Google looks fine.")

    v4, v6 = conn.get("IPv4"), conn.get("IPv6")
    if v4 is not None and "IPv6" in conn and (v6 is None or v6 > max(0.6, v4 * 3)):
        print("  * IPv6 is much slower than IPv4 (or failing) on your network. That can make")
        print("    Python programs hang. Fix: add this line to your .env file:")
        print("        JARVIS_FORCE_IPV4=1")

    ok = sorted([r for r in results if r["ok"]], key=lambda r: r["first"])
    if not ok:
        print("  * No model answered. Check your API key and internet, then run this again.")
    else:
        best = ok[0]
        if best["first"] > 3 and not slow_net:
            print(f"  * Even the fastest model took {best['first']:.1f}s while your connection is")
            print("    fine, so the delay is on Google's side (busy servers or free-tier limits).")
            print("    Trying again at a different time of day can differ a lot.")
        if any(r["thoughts"] for r in ok):
            print("  * Some models still 'think' even on the minimal setting; those lose time.")
        line = ",".join(r["model"] for r in ok[:3])
        print("\n  Put this in your .env file (replace any old JARVIS_MODELS line):")
        print(f"      JARVIS_MODELS={line}")
        print("  Fastest first, the next two as backups. If a more capable model answers in under")
        print("  about 2.5 seconds, you may prefer to put it first for better answers.")
    print("=" * 64)


if __name__ == "__main__":
    main()