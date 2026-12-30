"""Run this first to check your microphone, speakers and voice."""
import sounddevice as sd
import mouth
import ears

print("Your audio devices (number, name):")
print(sd.query_devices())
print("\nDefault input/output:", sd.default.device)

print("\nTest 1: you should HEAR a British voice...")
mouth.speak("Good day. If you can hear this, my voice is working perfectly.")

print("\nTest 2: after the beep-less pause, SAY something, like: testing one two three")
text = ears.listen()
print("I heard:", repr(text))
if text:
    mouth.speak("I heard you say: " + text)
else:
    print("Heard nothing. Check microphone settings.")