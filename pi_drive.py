import http.client
import os
import re
import select
import socket
import struct
import threading
import time
import urllib.request

ROBOT = "jarvis-robot.local"
PORT = 80
WIRE = "/dev/serial0"
START_SPEED = 3
DEAD_ZONE = 0.4
QUIET_LIMIT = 0.5

B, A, X, Y, L, R, ZR = 0x130, 0x131, 0x133, 0x134, 0x136, 0x137, 0x139
CAPTURE = 0x135
PLUS = 0x13b
KEY, STICK = 1, 3
STICK_X, STICK_Y = 0, 1
SOUNDS = {A: "SOUND_beep", X: "SOUND_happy", Y: "SOUND_tune"}
SOUND_DOOR = ("127.0.0.1", 8091)
FOLLOW_DOOR = ("127.0.0.1", 8092)
EVENT = struct.Struct("llHHi")


class Wire:

    def __init__(self):
        self.file = None
        self.last_heard = -10
        threading.Thread(target=self._run, daemon=True).start()

    @property
    def working(self):
        return self.file is not None and time.monotonic() - self.last_heard < 2.5

    def send(self, command):
        try:
            os.write(self.file, (command.replace("_", " ") + "\n").encode())
            return True
        except (OSError, TypeError):
            return False

    def _open(self):
        import termios
        import tty
        file = os.open(WIRE, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(file)
        settings = termios.tcgetattr(file)
        settings[2] |= termios.CLOCAL | termios.CREAD
        settings[4] = settings[5] = termios.B115200
        termios.tcsetattr(file, termios.TCSANOW, settings)
        return file

    def _run(self):
        while True:
            try:
                self.file = self._open()
                heard, next_ping = b"", 0
                while True:
                    if time.monotonic() >= next_ping:
                        next_ping = time.monotonic() + 1
                        self.send("PING")
                    if select.select([self.file], [], [], 0.2)[0]:
                        heard = (heard + os.read(self.file, 256))[-512:]
                        *lines, heard = heard.split(b"\n")
                        if any(line.strip() in (b"PONG", b"DONE") or line.startswith(b"OK ")
                               for line in lines):
                            self.last_heard = time.monotonic()
            except (OSError, ImportError):
                file, self.file = self.file, None
                if file is not None:
                    os.close(file)
                time.sleep(5)


class Robot:

    def __init__(self, wire=None):
        self.wire = wire
        self.move = None
        self.hand_drives = False
        self.auto_until = 0
        self.no_auto_until = 0
        self.speed, self.follow_speed = START_SPEED, False
        self.taps = []
        self.must_stop = False
        self.link = None
        self.working, self.reported = None, False
        self.last_drive = -10
        self.changed = threading.Condition()
        threading.Thread(target=self._run, daemon=True).start()
        threading.Thread(target=self._watch_auto, daemon=True).start()

    def drive(self, move):
        if move is None and not self.hand_drives:
            return
        if move and not self.hand_drives:
            tell_follow("stop")
            self.normal_speed()
        self.hand_drives = move is not None
        self._set_move(move)

    def auto_drive(self, move, seconds=0.4):
        if self.hand_drives or time.monotonic() < self.no_auto_until:
            return
        self.auto_until = time.monotonic() + seconds
        self._set_move(move)

    def auto_once(self, move):
        if self.hand_drives or time.monotonic() < self.no_auto_until:
            return
        self._set_move(None)
        amount = float(move.split("_")[1])
        with self.changed:
            self.last_drive = time.monotonic() + (amount if move[0] in "FB" else amount / 200)
        self.tap(move)

    def _watch_auto(self):
        while True:
            time.sleep(0.05)
            if self.move and not self.hand_drives and time.monotonic() > self.auto_until:
                self._set_move(None)

    def change_speed(self, change):
        self.speed, self.follow_speed = max(1, min(4, self.speed + change)), False
        self.tap(f"SPEED_{self.speed}")

    def normal_speed(self):
        if self.follow_speed:
            self.follow_speed = False
            self.tap(f"SPEED_{self.speed}")

    def _set_move(self, move):
        with self.changed:
            if move or self.move:
                self.last_drive = time.monotonic()
            if move != self.move:
                if move is None:
                    self.must_stop = True
                self.move = move
                self.changed.notify()

    def stop(self):
        self.hand_drives, self.no_auto_until = False, time.monotonic() + 0.5
        with self.changed:
            self.move, self.taps, self.must_stop = None, [], True
            self.changed.notify()

    def tap(self, command):
        with self.changed:
            if len(self.taps) < 3:
                self.taps.append(command)
                self.changed.notify()

    def _run(self):
        while True:
            with self.changed:
                while not (self.must_stop or self.taps or self.move):
                    self.changed.wait()
                if self.must_stop:
                    command, self.must_stop = "STOP", False
                elif self.taps:
                    command = self.taps.pop(0)
                else:
                    command = self.move
            worked = self._send(command)
            with self.changed:
                if not worked and command == "STOP":
                    self.must_stop = True
                    self.changed.wait(0.1)
                elif not worked:
                    self.changed.wait(0.5)
                elif command == self.move and not self.must_stop and not self.taps:
                    self.changed.wait(0.2)

    def _send(self, command):
        if self.wire and self.wire.working and self.wire.send(command):
            self._report("by wire")
            return True
        return self._send_wifi(command)

    def _send_wifi(self, command):
        for _ in range(2):
            fresh = self.link is None
            try:
                if fresh:
                    number = socket.getaddrinfo(ROBOT, None, socket.AF_INET)[0][4][0]
                    self.link = http.client.HTTPConnection(number, PORT, timeout=1)
                self.link.request("GET", "/cmd?c=" + command)
                answer = self.link.getresponse()
                answer.read()
                self._report("over WiFi" if answer.status == 200 else None)
                return answer.status == 200
            except (OSError, http.client.HTTPException):
                if self.link:
                    self.link.close()
                self.link = None
                if fresh:
                    break
        self._report(None)
        return False

    def _report(self, working):
        if working != self.working or not self.reported:
            print(f"Robot connected {working}" if working else
                  "*** Can't reach the robot. Is it switched on?")
            self.reported = True
            self.working = working


def tell_follow(message):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as out:
        try:
            out.sendto(message.encode(), FOLLOW_DOOR)
        except OSError:
            pass


def ask(robot, request):
    if request == "STOP":
        tell_follow("stop")
        robot.stop()
        robot.normal_speed()
    elif request in SOUNDS.values():
        if not robot.move and time.monotonic() - robot.last_drive > 2:
            robot.tap(request)
    elif re.fullmatch(r"DO (FORWARD|BACK|LEFT|RIGHT)_\d{1,3}(\.\d)?", request):
        tell_follow("stop")
        robot.normal_speed()
        robot.auto_once(request[3:])
    elif re.fullmatch(r"TURN (LEFT|RIGHT)_\d{1,2}", request):
        robot.auto_once(request[5:])
    elif request == "KEEP FORWARD":
        robot.auto_drive("FORWARD_0.5")
    elif request == "FOLLOWING":
        robot.follow_speed = True
        robot.tap("SPEED_2")
    elif request == "NOT FOLLOWING":
        robot.auto_drive(None)
        robot.normal_speed()
    elif request == "FOLLOW":
        tell_follow("start")
    elif request in ("SPEED_UP", "SPEED_DOWN"):
        robot.change_speed(1 if request == "SPEED_UP" else -1)
    elif request in ("RECORD_start", "RECORD_stop"):
        threading.Thread(target=dash_cam, args=(robot, "/" + request[7:]), daemon=True).start()


def listen_for_sounds(robot):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as door:
        door.bind(SOUND_DOOR)
        while True:
            ask(robot, door.recvfrom(64)[0].decode("ascii", "ignore"))


def dash_cam(robot, wanted=""):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8080/record" + wanted, timeout=5) as answer:
            result = answer.read().decode()
    except OSError:
        result = "not working"
    print("Dash cam:", result)
    beeps = {"recording": 1, "stopped": 2}.get(result, 0)
    for _ in range(beeps):
        robot.tap("SOUND_beep")
    if not beeps:
        robot.tap("SOUND_sad")


def find_controller():
    with open("/proc/bus/input/devices") as f:
        devices = f.read().split("\n\n")
    found = {}
    for device in devices:
        event = re.search(r"Handlers=.*?(event\d+)", device)
        if "Pro Controller" in device and event:
            found["motion" if "IMU" in device else "buttons"] = "/dev/input/" + event.group(1)
    return (found["buttons"], found.get("motion")) if "buttons" in found else None


def choose_move(x, y):
    x, y = x / 32767, y / 32767
    if max(abs(x), abs(y)) < DEAD_ZONE:
        return None
    if abs(y) >= abs(x):
        return "FORWARD_0.5" if y < 0 else "BACK_0.5"
    return "LEFT_130" if x < 0 else "RIGHT_130"


class Controls:

    def __init__(self, robot):
        self.robot = robot
        self.x = self.y = 0
        self.holding = False
        robot.change_speed(0)

    def event(self, kind, code, value):
        if kind == 0 and code == 3:
            self.let_go()
        elif kind == STICK and code == STICK_X:
            self.x = value
        elif kind == STICK and code == STICK_Y:
            self.y = value
        elif kind == KEY and code == ZR:
            self.holding = value != 0
        elif kind == KEY and value == 1:
            if code == PLUS:
                tell_follow("toggle")
            elif code == B:
                tell_follow("stop")
                self.holding = False
                self.robot.stop()
                self.robot.normal_speed()
            elif code in SOUNDS:
                self.robot.tap(SOUNDS[code])
            elif code == CAPTURE:
                threading.Thread(target=dash_cam, args=(self.robot,), daemon=True).start()
            elif code in (L, R):
                self.robot.change_speed(1 if code == R else -1)
        self.robot.drive(choose_move(self.x, self.y) if self.holding else None)

    def let_go(self):
        self.x = self.y = 0
        self.holding = False
        self.robot.stop()


def play(robot, buttons, motion):
    files = [os.open(name, os.O_RDONLY | os.O_NONBLOCK) for name in (buttons, motion) if name]
    print("Controller connected. Hold ZR and push the left stick to drive.")
    if not motion:
        print("(No motion sensor found, so hold the stick for up to 3 seconds at a time.)")
    controls = Controls(robot)
    limit = QUIET_LIMIT if motion else 3
    last_heard = time.monotonic()
    try:
        while True:
            for file in select.select(files, [], [], 0.05)[0]:
                data = os.read(file, EVENT.size * 64)
                if not data:
                    raise OSError("controller gone")
                last_heard = time.monotonic()
                if file == files[0]:
                    for _, _, kind, code, value in EVENT.iter_unpack(data):
                        controls.event(kind, code, value)
            if controls.holding and time.monotonic() - last_heard > limit:
                print("*** The controller went quiet, so I stopped him. Press ZR again to drive.")
                controls.let_go()
    except OSError:
        print("Controller disconnected")
    finally:
        robot.stop()
        for file in files:
            os.close(file)


def main():
    robot = Robot(Wire())
    threading.Thread(target=listen_for_sounds, args=(robot,), daemon=True).start()
    print("Waiting for the Pro Controller. Press A on it to wake it up.")
    try:
        while True:
            found = find_controller()
            if found:
                time.sleep(1)
                try:
                    play(robot, *(find_controller() or found))
                except OSError as error:
                    print("*** Couldn't open the controller:", error)
            time.sleep(1)
    except KeyboardInterrupt:
        robot.stop()
        time.sleep(0.5)
        print("\nGoodnight, sir.")


if __name__ == "__main__":
    main()
