import os
import socket
import threading
import time
import urllib.request

DOOR = ("127.0.0.1", 8091)
MY_DOOR = ("127.0.0.1", 8092)
CAMERA = "http://127.0.0.1:8080/stream"
TAG = 0
TAG_CM = 10
STOP_CM = 60
LENS = 480
MIDDLE = 0.22
GIVE_UP = 15


class Follower:

    def __init__(self, send):
        self.send = send
        self.on = False
        self.last_seen = 0
        self.wait_until = 0
        self.driving = False

    def start(self, now):
        if not self.on:
            self.on, self.last_seen, self.wait_until, self.driving = True, now, now + 0.3, False
            self.send("FOLLOWING")

    def stop(self):
        if self.on:
            self.on = False
            self.send("NOT FOLLOWING")

    def saw(self, tag, now):
        if not self.on:
            return
        if tag is None:
            if now - self.last_seen > GIVE_UP:
                self.stop()
                self.send("SOUND_sad")
            return
        self.last_seen = now
        if now < self.wait_until:
            return
        sideways, distance = tag
        if abs(sideways) > MIDDLE:
            degrees = max(8, min(30, round(abs(sideways) * 28)))
            self.send(f"TURN {'LEFT' if sideways < 0 else 'RIGHT'}_{degrees}")
            self.wait_until = now + degrees / 200 + 0.35
            self.driving = False
        elif distance > STOP_CM + (0 if self.driving else 15):
            self.driving = True
            self.send("KEEP FORWARD")
        else:
            self.driving = False


class Eyes:
    def __init__(self):
        import cv2
        import numpy
        self.cv2, self.np = cv2, numpy
        cv2.setNumThreads(2)
        self.finder = cv2.aruco.ArucoDetector(
            cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11))

    def find(self, jpeg):
        photo = self.cv2.imdecode(self.np.frombuffer(jpeg, self.np.uint8), self.cv2.IMREAD_GRAYSCALE)
        if photo is None:
            return None
        corners, numbers, _ = self.finder.detectMarkers(photo)
        if numbers is None:
            return None
        for corner, number in zip(corners, numbers.flatten()):
            if number == TAG:
                c = corner.reshape(4, 2)
                tall = (self.np.linalg.norm(c[0] - c[3]) + self.np.linalg.norm(c[1] - c[2])) / 2
                half = photo.shape[1] / 2
                return (float(c[:, 0].mean()) - half) / half, TAG_CM * LENS / float(tall)
        return None


def pictures(stream):
    while True:
        line = stream.readline()
        if not line:
            return
        if line.lower().startswith(b"content-length:"):
            size = int(line.split(b":")[1])
            stream.readline()
            yield stream.read(size)


def main():
    out = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    follower = Follower(lambda message: out.sendto(message.encode(), DOOR))
    wake = threading.Event()

    def listen():
        door = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        door.bind(MY_DOOR)
        while True:
            message = door.recvfrom(64)[0].decode("ascii", "ignore")
            if message == "stop" or (message == "toggle" and follower.on):
                follower.stop()
            elif message in ("start", "toggle"):
                follower.start(time.monotonic())
                wake.set()

    threading.Thread(target=listen, daemon=True).start()
    eyes = None
    print("Ready to follow. Press Plus (+), or say: Jarvis, follow me")
    while True:
        wake.wait()
        wake.clear()
        try:
            eyes = eyes or Eyes()
            print("Following")
            with urllib.request.urlopen(CAMERA, timeout=10) as stream:
                for photo in pictures(stream):
                    if not follower.on:
                        break
                    follower.saw(eyes.find(photo), time.monotonic())
        except ImportError:
            print("Can't follow: OpenCV is missing. Run:  bash pi_extras.sh")
        except OSError as error:
            print("Can't follow:", error)
        if follower.on:
            follower.stop()
            follower.send("SOUND_sad")
        print("Stopped following")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
