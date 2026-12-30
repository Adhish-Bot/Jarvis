"""Opens both windows and plays a demo. Press Ctrl+C to stop."""
import time
import display

display.start()
display.ensure_windows()
print("Windows open. Demo running... (Ctrl+C to stop)")

try:
    for state in ["idle", "listening", "thinking", "speaking", "idle"]:
        print("state:", state)
        display.set_state(state)
        time.sleep(3)

    display.show_user("What's the weather?")
    display.show_jarvis("It is a sunny sixty-eight degrees, sir.")
    display.show_card("weather", location="Sample City", temp=68, unit="F",
                      condition="Sunny", icon="\u2600\ufe0f", high=72, low=58,
                      humidity="55%", wind="6 mph")   # demo data only

    display.show_card("table", title="Demo table",
                      columns=["Phase", "What it adds"],
                      rows=[["1", "Text chat"], ["2", "Voice"], ["3", "Wake word"],
                            ["4", "Two displays"]])
    display.show_card("info", title="Markdown demo",
                      body="Here is a **bold** idea:\n\n- first point\n- second point\n\n1. step one\n2. step two")
    while True:
        time.sleep(1)
except KeyboardInterrupt:
    print("Stopped.")