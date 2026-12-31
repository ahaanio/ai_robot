

from voice import Ears, Mouth

mouth = Mouth()
mouth.speak("Voice test. Good day, sir.")

ears = Ears()
print("\nPress Enter to start talking (or type 'quit' to exit).")

while True:
    if input("\n> ").strip().lower() == "quit":
        break
    heard = ears.listen()
    if not heard:
        print("  (Didn't catch anything. Check the microphone.)")
        continue
    print(f"  I heard: {heard}")
    if heard.lower().strip(" .!?") == "quit":
        break
    mouth.speak(f"You said: {heard}")
