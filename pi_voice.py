import json
import os
import re
import socket
import subprocess
import threading
import time
from collections import deque

FOLDER = os.path.dirname(os.path.abspath(__file__))
MODEL = os.path.join(FOLDER, "vosk-model-small-en-us-0.15")
DOOR = ("127.0.0.1", 8091)
RATE = 16000
SURE = 0.55

COMMANDS = [
    ("stop recording", "RECORD_stop"),
    ("start recording", "RECORD_start"),
    ("stop following", "STOP"),
    ("stop", "STOP"),
    ("follow me", "FOLLOW"),
    ("turn around", "DO RIGHT_180"),
    ("turn left", "DO LEFT_90"),
    ("turn right", "DO RIGHT_90"),
    ("go left", "DO LEFT_90"),
    ("go right", "DO RIGHT_90"),
    ("go forward", "DO FORWARD_1.0"),
    ("go backward", "DO BACK_1.0"),
    ("go back", "DO BACK_1.0"),
    ("back up", "DO BACK_1.0"),
    ("go faster", "SPEED_UP"),
    ("faster", "SPEED_UP"),
    ("speed up", "SPEED_UP"),
    ("go slower", "SPEED_DOWN"),
    ("slower", "SPEED_DOWN"),
    ("slow down", "SPEED_DOWN"),
    ("beep", "SOUND_beep"),
    ("horn", "SOUND_beep"),
]
OTHER_WORDS = ("the a and i you we he she it is was to of in on for my your that this what where "
               "when how are do can have with at not but so just like yes no okay hey now time "
               "good really went get see want one two moved service driver harvest tomorrow").split()


def understand(words):
    names = [i for i, (word, _) in enumerate(words) if word == "jarvis"]
    if not names:
        return None
    after = words[names[-1]:][:5]
    text = " ".join(word for word, _ in after[1:])
    for phrase, command in COMMANDS:
        if text == phrase or text.startswith(phrase + " "):
            used = after[:1 + len(phrase.split())]
            return command if min(sure for _, sure in used) >= SURE else None
    return None


class Listener:
    def __init__(self, send):
        import vosk
        vosk.SetLogLevel(-1)
        if not os.path.isdir(MODEL):
            raise FileNotFoundError("the English model is missing. Run:  bash pi_extras.sh")
        phrases = ["jarvis " + phrase for phrase, _ in COMMANDS] + ["stop"] + OTHER_WORDS + ["[unk]"]
        self.ears = vosk.KaldiRecognizer(vosk.Model(MODEL), RATE, json.dumps(phrases))
        self.ears.SetWords(True)
        self.send = send
        self.stopped = False

    def hear(self, sound):
        if self.ears.AcceptWaveform(sound):
            result = json.loads(self.ears.Result())
            words = [(w["word"], w["conf"]) for w in result.get("result", [])]
            command = understand(words)
            if command and not (command == "STOP" and self.stopped):
                print("Heard:", result["text"])
                self.send(command)
            elif not command and any(word == "jarvis" for word, _ in words):
                print("Not sure:", " ".join(f"{word}({sure:.0%})" for word, sure in words))
            self.stopped = False
        elif not self.stopped:
            words = json.loads(self.ears.PartialResult()).get("partial", "").split()
            if "stop" in words:
                self.stopped = True
                print("Heard: stop")
                self.send("STOP")


def find_microphone():
    with open("/proc/asound/cards") as f:
        cards = re.findall(r"^\s*(\d+) \[.*USB-Audio", f.read(), re.M)
    for card in cards:
        if any(name.endswith("c") for name in os.listdir(f"/proc/asound/card{card}")
               if name.startswith("pcm")):
            return card
    return None


def microphone(card):
    return subprocess.Popen(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "alsa",
         "-ar", str(RATE), "-ac", "4", "-i", f"plughw:{card},0",
         "-af", "pan=mono|c0=0.25*c0+0.25*c1+0.25*c2+0.25*c3", "-f", "s16le", "-"],
        stdout=subprocess.PIPE)


class Sound:

    def __init__(self, film):
        self.film, self.waiting, self.ended = film, deque(), False
        self.ready = threading.Event()
        threading.Thread(target=self._collect, daemon=True).start()

    def _collect(self):
        while True:
            sound = self.film.stdout.read(3200)
            if not sound:
                break
            self.waiting.append(sound)
            self.ready.set()
        self.ended = True
        self.ready.set()

    def next(self):
        while not self.waiting:
            if self.ended:
                return None
            self.ready.wait(1)
            self.ready.clear()
        if len(self.waiting) > 40:
            print("(The Pi is too busy to keep up, so I missed a few words.)")
            while len(self.waiting) > 5:
                self.waiting.popleft()
        return self.waiting.popleft()


def main():
    door = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    listener, said = None, None
    while True:
        problem = None
        try:
            card = find_microphone()
            if card is None:
                raise OSError("no microphone. Is the PS3 Eye plugged in?")
            listener = listener or Listener(lambda command: door.sendto(command.encode(), DOOR))
            film = microphone(card)
            try:
                source = Sound(film)
                sound = source.next()
                if sound:
                    print("Listening. Say: Jarvis, go forward")
                    said = None
                while sound:
                    listener.hear(sound)
                    sound = source.next()
            finally:
                film.kill()
                film.wait()
            problem = "the microphone stopped"
        except ImportError:
            problem = "Vosk is missing. Run:  bash pi_extras.sh"
        except OSError as error:
            problem = str(error)
        if problem != said:
            print("Can't listen:", problem)
        said = problem
        time.sleep(10)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
