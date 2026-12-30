"""Say 'Hey Jarvis' and watch the score. Press Ctrl+C to stop."""
import sounddevice as sd
import wakeword

model = wakeword.load_model()
print(f"Say 'Hey Jarvis'. Wake threshold is {wakeword.THRESHOLD}. Scores above 0.10 are shown.")
print("Press Ctrl+C to stop.\n")

with sd.InputStream(samplerate=wakeword.SAMPLE_RATE, channels=1, dtype="int16",
                    device=wakeword.MIC_DEVICE, blocksize=wakeword.FRAME) as stream:
    try:
        while True:
            data, _ = stream.read(wakeword.FRAME)
            scores = model.predict(data.flatten())
            best = max(scores.values()) if scores else 0
            if best > 0.10:
                flag = "   <-- WAKE!" if best >= wakeword.THRESHOLD else ""
                print(f"score {best:.2f}{flag}")
    except KeyboardInterrupt:
        print("\nStopped.")