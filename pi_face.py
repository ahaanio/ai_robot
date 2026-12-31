import hashlib
import json
import os
import socket
import sys
import time
import urllib.request

FOLDER = os.path.dirname(os.path.abspath(__file__))
FACES = os.path.join(FOLDER, "faces.json")
CAMERA = "http://127.0.0.1:8080/photo"
SOUND_DOOR = ("127.0.0.1", 8091)
SAME_PERSON = 0.42
GREET_AGAIN = 60
SAMPLES = 10
PAUSE = 1.5

ZOO = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/"
MODELS = {
    "yunet.onnx": (ZOO + "face_detection_yunet/face_detection_yunet_2023mar.onnx",
                   "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    "sface.onnx": (ZOO + "face_recognition_sface/face_recognition_sface_2021dec.onnx",
                   "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def setup():
    for name, (address, fingerprint) in MODELS.items():
        print("Downloading", name)
        with urllib.request.urlopen(address, timeout=60) as answer:
            data = answer.read()
        if hashlib.sha256(data).hexdigest() != fingerprint:
            sys.exit(f"*** {name} didn't download correctly. Try again.")
        with open(os.path.join(FOLDER, name), "wb") as f:
            f.write(data)
    print("Done! Now teach him a face:  python3 pi_face.py teach YourName")


def load_faces():
    try:
        with open(FACES) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_faces(faces):
    with open(FACES + ".new", "w") as f:
        json.dump(faces, f)
    os.chmod(FACES + ".new", 0o600)
    os.replace(FACES + ".new", FACES)


class Eyes:
    def __init__(self):
        import cv2
        import numpy
        self.cv2, self.np = cv2, numpy
        cv2.setNumThreads(1)
        self.finder = cv2.FaceDetectorYN.create(os.path.join(FOLDER, "yunet.onnx"), "",
                                                (320, 240), 0.8)
        self.reader = cv2.FaceRecognizerSF.create(os.path.join(FOLDER, "sface.onnx"), "")

    def look(self):
        with urllib.request.urlopen(CAMERA, timeout=10) as answer:
            data = self.np.frombuffer(answer.read(), self.np.uint8)
        photo = self.cv2.imdecode(data, self.cv2.IMREAD_COLOR)
        if photo is None:
            return []
        height, width = photo.shape[:2]
        _, found = self.finder.detect(self.cv2.resize(photo, (320, 240)))
        if found is None:
            return []
        faces = []
        for face in sorted(found, key=lambda f: -f[2] * f[3])[:3]:
            face = face.copy()
            face[0:14:2] *= width / 320
            face[1:14:2] *= height / 240
            numbers = self.reader.feature(self.reader.alignCrop(photo, face)).flatten()
            length = float(self.np.linalg.norm(numbers))
            if length > 0:
                faces.append([float(n) / length for n in numbers])
        return faces


def who_is(face, known):
    best, best_score = None, 0
    for name, samples in known.items():
        scores = sorted((sum(a * b for a, b in zip(face, s)) for s in samples), reverse=True)[:3]
        score = sum(scores) / len(scores) if scores else 0
        if score > best_score:
            best, best_score = name, score
    return (best if best_score >= SAME_PERSON else None), best_score


class Greeter:

    def __init__(self):
        self.last_seen = {}
        self.just_now = set()

    def saw(self, names, now):
        greet = []
        for name in names & self.just_now:
            if now - self.last_seen.get(name, -GREET_AGAIN) >= GREET_AGAIN:
                greet.append(name)
            self.last_seen[name] = now
        self.just_now = names
        return greet


def teach(name):
    known = load_faces()
    who_is_there = Eyes()
    print(f"Hello {name}! Look at the camera, about an arm's length away.")
    print("Slowly turn your head a little left, right, up and down.")
    samples, ends = [], time.time() + 60
    while len(samples) < SAMPLES and time.time() < ends:
        faces = who_is_there.look()
        if len(faces) == 1:
            samples.append(faces[0])
            print(f"  got look {len(samples)} of {SAMPLES}")
        else:
            print("  I can't see a face" if not faces else "  only one person at a time, please")
        time.sleep(0.4)
    if len(samples) < SAMPLES:
        sys.exit("*** I didn't get enough good looks. Try more light, and move closer.")
    known[name] = samples
    save_faces(known)
    print(f"Done! I'll remember you, {name}.")


def say_hello():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as door:
        door.sendto(b"SOUND_happy", SOUND_DOOR)


def recognize():
    eyes, greeter, known, changed, waiting = None, Greeter(), {}, None, None
    while True:
        try:
            problem = None
            if not os.path.exists(FACES):
                problem = "I don't know anybody yet. Use:  python3 pi_face.py teach YourName"
                known, changed = {}, None
            elif os.path.getmtime(FACES) != changed:
                changed = os.path.getmtime(FACES)
                known = load_faces()
                print("I know:", ", ".join(known) or "nobody")
            if not problem and known:
                eyes = eyes or Eyes()
                names = {who_is(face, known)[0] for face in eyes.look()} - {None}
                for name in greeter.saw(names, time.time()):
                    print("Hello,", name)
                    say_hello()
        except ImportError:
            problem = "OpenCV is missing. See the top of pi_face.py"
        except Exception as error:
            problem = f"Can't look for faces right now ({str(error).strip()[:120]})"
        if problem and problem != waiting:
            print(problem)
        waiting = problem
        time.sleep(10 if problem or not known else PAUSE)


def main():
    command, name = (sys.argv[1:] + ["", ""])[:2]
    if command == "":
        recognize()
    elif command == "setup":
        setup()
    elif command == "teach" and name:
        teach(name)
    elif command == "list":
        print("I know:", ", ".join(load_faces()) or "nobody")
    elif command == "forget" and name:
        known = load_faces()
        print(f"Forgot {name}." if known.pop(name, None) else f"I don't know {name}.")
        save_faces(known)
    else:
        print(__doc__)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
