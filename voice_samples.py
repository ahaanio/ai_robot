"""
PICK JARVIS'S VOICE. Plays every British male Kokoro voice, then the "AI system" effect
at different strengths. Write down your favourites, then set them at the top of chatbot.py.

Run it with:   python voice_samples.py
"""

from voice import BRITISH_MALE_VOICES, Mouth

LINE = "Good evening, sir. All systems are online. How may I be of assistance?"

mouth = Mouth()

print("\n=== PART 1: the voices (with a subtle AI effect) ===")
for voice in BRITISH_MALE_VOICES:
    input(f"\nPress Enter to hear '{voice}'...")
    mouth.voice = voice
    mouth.effect = 0.5
    mouth.speak(LINE)

favourite = input("\nWhich voice did you like best? (e.g. bm_george): ").strip() or "bm_george"
mouth.voice = favourite

print("\n=== PART 2: the AI effect strength ===")
for strength in [0.0, 0.5, 1.0]:
    input(f"\nPress Enter to hear effect = {strength}  (0 = none, 0.5 = subtle, 1 = strong)...")
    mouth.effect = strength
    mouth.speak(LINE)

print("\n=== PART 3: speed ===")
for speed in [0.9, 1.0, 1.1]:
    input(f"\nPress Enter to hear speed = {speed}...")
    mouth.effect = 0.5
    mouth.speed = speed
    mouth.speak(LINE)

print("\nDone! Put your favourites at the top of chatbot.py:")
print(f'  JARVIS_VOICE = "{favourite}"')
print("  VOICE_EFFECT = 0.5   (or whatever you liked)")
print("  VOICE_SPEED = 1.0    (or whatever you liked)")
