

import re
import socket
import threading
import time

import serial
import serial.tools.list_ports

PICO_USB_ID = 0x2E8A   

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
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1) 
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
        self.connected = True             
        self.write_lock = threading.Lock()
        self.finished = threading.Event()   
        self.job = 0                  
        
        threading.Thread(target=self._read_loop, daemon=True).start()
        print(f"Connected to the robot on {host or port}.")

    def send(self, command, job=None):
        """Send one command right now, like "FORWARD 2", "LEFT 90" or "SOUND happy".
        If it's part of a plan (job), it's dropped when that plan has been cancelled."""
        try:
            with self.write_lock:
                if job is not None and job != self.job:
                    return   # STOP got here first
                self.serial.write((command.strip() + "\n").encode("ascii", "ignore"))
        except OSError as error:   
            self.job += 1          
            self.connected = False
            print(f"\n  (Lost the robot, so it didn't get '{command}': {error})")

    def run(self, commands):
        """Do a list of commands ONE AFTER ANOTHER, in the background, so Jarvis can talk
        at the same time. Starting a new list cancels whatever was still going."""
        self.job += 1
        threading.Thread(target=self._run_job, args=(self.job, list(commands)),
                         daemon=True).start()

    def stop(self):
        self.job += 1  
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
                return   
            name = command.split()[0]
            self.finished.clear()
            self.send(command, job)
            if name in MOVES:
                self.finished.wait(timeout=7)  
                time.sleep(0.2)                
            elif name == "SOUND":
                self.finished.wait(timeout=3)   

    def _read_loop(self):
        while self.running:
            try:
                line = self.serial.readline().decode("ascii", "ignore").strip()
            except (OSError, TypeError, AttributeError):
                self.connected = False
                self.job += 1
                self.finished.set()
                break   
            if not line:
                continue
            if line == "DONE" or line.startswith("OK SOUND") or line.startswith("ERROR"):
                self.finished.set()
            if line == "PHONE":       
                self.job += 1        
                self.finished.set()
            if self.on_message:
                self.on_message(line)

TAG = re.compile(r"\[\s*(FORWARD|BACK|LEFT|RIGHT|STOP|SPEED|SOUND)\s*([\w.]*)\s*\]",
                 re.IGNORECASE)


REFUSAL = re.compile(r"\b(can'?t|cannot|can not|won'?t|unable|not able|afraid|don'?t know (how|where))\b",
                     re.IGNORECASE)

CAN_DO = re.compile(r"\b(forwards?|ahead|straight|back|backwards?|reverse|left|right|turn|spin|"
                    r"rotate|stop|halt|speed|faster|slower|slow|honk|horn|beep|tune|song|music|"
                    r"sounds?|noise|dance|square|triangle|circle|drive|move)\b", re.IGNORECASE)
GOES_TO_PLACE = re.compile(r"\b(go|drive|head|move|get|come|take me) (over |back )?(to|into) (the|my|your|his|her|our) (?!left|right|side|front|back|\w* ?speed)",
                           re.IGNORECASE)


MAX_PLAN = 12   


def make_words_match(user_text, spoken, commands):
    """Stops him saying "I can't do that" while doing it.
    Something he can do  -> do it, and say so.    Something he can't -> don't move."""
    moves = [c for c in commands if c != "STOP"]
    if moves and GOES_TO_PLACE.search(user_text):
        return ("I can't find my own way there yet, sir. Give me directions, "
                "like forward or turn left."), []
    if len(commands) > MAX_PLAN:
        return "I got rather carried away there, sir. Could you ask me again?", []
    if not moves or not REFUSAL.search(spoken.replace("\u2019", "'")):
        return spoken, commands
    if CAN_DO.search(user_text):
        return "Right away, sir.", commands
    return spoken, [c for c in commands if c == "STOP"]


def split_commands(reply):
    """Returns (text_to_speak, list_of_commands).
    "On my way, sir. [FORWARD 2]"  ->  ("On my way, sir.", ["FORWARD 2"])"""
    commands = []
    for name, arg in TAG.findall(reply):
        name = name.upper()
        if name == "SOUND":
            arg = arg.lower() if arg.lower() in SOUND_NAMES else "beep"
        commands.append(f"{name} {arg}".strip())
    text = TAG.sub("", reply)
    text = re.sub(r"\[[A-Z]+[^\]]*\]", "", text)   # drop made-up commands like [JUMP]
    text = " ".join(text.split())
    return text, commands
