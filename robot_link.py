"""
RUNS ON YOUR LAPTOP. Talks to the robot over the USB cable, or over WiFi through the ESP32.
    Robot()                             USB cable, straight to the Pico
    Robot(host="jarvis-robot.local")    WiFi, through the ESP32
Used by robot_test.py and chatbot.py.

Setup (once):   pip install pyserial   (you already did this for the LCD)
"""

import re
import socket
import threading
import time

import serial
import serial.tools.list_ports

PICO_USB_ID = 0x2E8A   # the "vendor ID" every Pico running MicroPython reports

MOVES = ("FORWARD", "BACK", "LEFT", "RIGHT")
SOUND_NAMES = ("startup", "happy", "sad", "alert", "beep", "tune")


def find_pico_port():
    """Look through the USB devices for a Pico and return its port name (like COM5)."""
    for port in serial.tools.list_ports.comports():
        if port.vid == PICO_USB_ID:
            return port.device
    return None


class WifiConnection:
    """Makes the ESP32's WiFi connection work just like a USB serial port."""

    def __init__(self, host, port=3333):
        self.socket = socket.create_connection((host, port), timeout=5)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)   # no waiting
        self.buffer = b""

    def write(self, data):
        self.socket.sendall(data)

    def readline(self):
        """Returns one whole line, or b"" if there isn't one yet."""
        if b"\n" not in self.buffer:
            self.socket.settimeout(0.1)
            try:
                data = self.socket.recv(1024)
            except TimeoutError:
                return b""
            finally:
                self.socket.settimeout(5)
            if not data:
                raise ConnectionError("the robot closed the connection")
            self.buffer += data
        line, found, rest = self.buffer.partition(b"\n")
        if not found:
            return b""
        self.buffer = rest
        return line

    def close(self):
        self.socket.close()


class Robot:
    def __init__(self, port=None, on_message=None, host=None):
        """on_message: optional function called with each line the Pico sends back."""
        if host:
            try:
                self.serial = WifiConnection(host)
            except OSError as error:
                raise RuntimeError(f"Couldn't reach the robot at {host}. Is it on, and is it on "
                                   f"the same WiFi as this laptop? ({error})")
        else:
            port = port or find_pico_port()
            if port is None:
                raise RuntimeError("Couldn't find the robot Pico. Is it plugged in by USB, "
                                   "and is Thonny closed? (Thonny keeps the port to itself.)")
            self.serial = serial.Serial(port, 115200, timeout=0.1)
        self.on_message = on_message
        self.running = True
        self.write_lock = threading.Lock()
        self.finished = threading.Event()   # set when the Pico says a move/sound is done
        self.job = 0                        # goes up by 1 every time a new plan starts
        # A helper thread keeps reading what the Pico says in the background.
        threading.Thread(target=self._read_loop, daemon=True).start()
        print(f"Connected to the robot on {host or port}.")

    def send(self, command):
        """Send one command right now, like "FORWARD 2", "LEFT 90" or "SOUND happy"."""
        try:
            with self.write_lock:
                self.serial.write((command.strip() + "\n").encode("ascii", "ignore"))
        except OSError as error:   # cable unplugged or WiFi lost
            self.job += 1          # give up on the rest of the plan
            print(f"\n  (Lost the robot, so it didn't get '{command}': {error})")

    def run(self, commands):
        """Do a list of commands ONE AFTER ANOTHER, in the background, so Jarvis can talk
        at the same time. Starting a new list cancels whatever was still going."""
        self.job += 1
        threading.Thread(target=self._run_job, args=(self.job, list(commands)),
                         daemon=True).start()

    def stop(self):
        self.job += 1   # cancel any plan that's still running
        self.send("STOP")

    def close(self):
        try:
            self.stop()
            time.sleep(0.1)
        finally:
            self.running = False
            self.serial.close()

    def _run_job(self, job, commands):
        for command in commands:
            if job != self.job:
                return   # a newer plan (or STOP) took over
            name = command.split()[0]
            self.finished.clear()
            self.send(command)
            if name in MOVES:
                self.finished.wait(timeout=7)   # the Pico says DONE when the move ends
                time.sleep(0.2)                 # tiny pause between moves
            elif name == "SOUND":
                self.finished.wait(timeout=3)   # the Pico says OK when the sound ends

    def _read_loop(self):
        while self.running:
            try:
                line = self.serial.readline().decode("ascii", "ignore").strip()
            except (OSError, TypeError, AttributeError):
                break   # cable unplugged, WiFi lost or connection closed
            if not line:
                continue
            if line == "DONE" or line.startswith("OK SOUND") or line.startswith("ERROR"):
                self.finished.set()
            if line == "PHONE":       # someone is driving from the control page:
                self.job += 1         # they're in charge, so drop Jarvis's plan
                self.finished.set()
                continue
            if self.on_message:
                self.on_message(line)


# ---------------------------------------------------------------------------
# For Jarvis: find commands like [FORWARD 2] or [SOUND happy] in his reply.
# ---------------------------------------------------------------------------
TAG = re.compile(r"\[\s*(FORWARD|BACK|LEFT|RIGHT|STOP|SPEED|SOUND)\s*([\w.]*)\s*\]",
                 re.IGNORECASE)


def split_commands(reply):
    """Returns (text_to_speak, list_of_commands).
    "On my way, sir. [FORWARD 2]"  ->  ("On my way, sir.", ["FORWARD 2"])"""
    commands = []
    for name, arg in TAG.findall(reply):
        name = name.upper()
        if name == "SOUND":
            arg = arg.lower() if arg.lower() in SOUND_NAMES else "beep"
        commands.append(f"{name} {arg}".strip())
    text = " ".join(TAG.sub("", reply).split())
    return text, commands
