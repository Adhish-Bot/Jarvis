"""
Tests Jarvis's memory without the voice parts.
It uses made-up example data and cleans up after itself.
"""
import memory
import brain   # also connects memory to Gemini

created_ids = []

print("=== Test 1: saving and de-duplicating (no internet needed) ===")
samples = [
    ("The user has a cat named Pixel.", "cat pet animal Pixel", "fact", 4),
    ("The user is building a portfolio website.", "website portfolio project web", "project", 3),
    ("The user prefers short, bullet-point answers.", "short bullets concise style", "preference", 5),
]
for text, keywords, category, importance in samples:
    memory_id, why = memory.add_memory(text, keywords, category, importance, source="test")
    print(f"  {why:9} {text}")
    if memory_id:
        created_ids.append(memory_id)

print("  Trying a near-duplicate (should be 'duplicate'):")
print("   ", memory.add_memory("The user has a cat called Pixel.", source="test")[1])
print("  Trying something sensitive (should be 'sensitive'):")
print("   ", memory.add_memory("My password is hunter2hunter2", source="test")[1])

print("\n=== Test 2: finding relevant memories ===")
for question in ["How is my website coming along?", "What should I feed my pet?"]:
    found = memory.relevant_memories(question)
    print(f"  Q: {question}")
    for m in found:
        print(f"     -> {m['text']}")

print("\n=== Test 3: Gemini turns a fake conversation into memories (needs internet) ===")
session = "TEST-SESSION"
fake_chat = [
    ("user", "Hi Jarvis. I'm learning guitar and I practise every evening."),
    ("jarvis", "Splendid, sir. Do you have a favourite style?"),
    ("user", "Blues mostly. Also, I work night shifts as a nurse so mornings are my sleep time."),
    ("jarvis", "Noted. I shall avoid early morning interruptions."),
    ("user", "What's the capital of Australia?"),
    ("jarvis", "Canberra, sir."),
    ("user", "Keep your answers shorter please, I find them too long."),
    ("jarvis", "Very good, sir."),
]
for role, text in fake_chat:
    memory.add_message(role, text, session=session)

result = memory.consolidate(session)
if result is None:
    print("  Could not reach Gemini. Check your internet / API key and try again.")
else:
    print(f"  Gemini saved {result} memories from the fake conversation.")

print("\n=== Cleaning up the test data ===")
with memory.db() as conn:
    conn.execute("DELETE FROM memories WHERE source LIKE 'test%' OR source LIKE 'session TEST-SESSION%'")
    conn.execute("DELETE FROM messages WHERE session='TEST-SESSION'")
    conn.execute("DELETE FROM processed WHERE session='TEST-SESSION'")
print("  Done. Your real memories were not touched.")