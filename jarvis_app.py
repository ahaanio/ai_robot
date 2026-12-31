

import base64
import io
import json
import os
import re
import secrets
import socket
import threading
import time
import urllib.request
import uuid
import wave
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import numpy as np
import torch

from jarvis_explore import Explorer

MODEL_NAME = "Qwen/Qwen2.5-1.5B-Instruct"
ADAPTER_FOLDER = "jarvis_lora"
# Keep this the same as in finetune.py, so Jarvis sees the setup he was trained with.
SYSTEM_MESSAGE = ("You are a friendly, helpful assistant. Keep your answers short and clear. "
                  "Your name is Jarvis. Ahaan Narayan created you.")

JARVIS_VOICE = "bm_george" 
VOICE_EFFECT = 0.5
VOICE_SPEED = 1.0

ROBOT_ADDRESS = "jarvis-robot.local"  
PI_ADDRESS = "raspberrypi.local:8080"  
ESP32_FACES_BACK = True     
PORT = 8000                  
REMEMBER = 12                

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_FILE = os.path.join(HERE, "jarvis_page.html")
DATA_FOLDER = os.path.join(HERE, "jarvis_app_data")   # the code and everyone's chats
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

# The only commands the driving buttons may send
DRIVE_COMMANDS = {"FORWARD 0.5", "BACK 0.5", "LEFT 130", "RIGHT 130", "STOP",
                  "SPEED 1", "SPEED 2", "SPEED 3", "SPEED 4",
                  "SOUND beep", "SOUND happy", "SOUND tune"}
BEHIND = re.compile(r"\b(behind|in back of) (you|jarvis)\b|\blook (behind|back)\b", re.IGNORECASE)
STOP_WORDS = ("stop", "halt", "freeze", "stop stop", "jarvis stop", "jarvis, stop")

class Body:
    def __init__(self, address):
        self.address = address
        self.robot = None
        self.last_heard = 0
        self.phone_time = 0
        self.reverse_ends = 0     # when the robot will finish reversing
        self.connecting = threading.Lock()
        self.moving = threading.Lock()
        self.stops = 0            # goes up by 1 every time someone presses STOP
        self.takeovers = 0        # goes up by 1 when a person drives, so he stops exploring
        if address:
            threading.Thread(target=self._keep_connected, daemon=True).start()

    @property
    def ready(self):
        robot = self.robot
        return bool(robot and robot.connected and time.time() - self.last_heard < 16)

    @property
    def reversing(self):
        return time.time() < self.reverse_ends

    def _heard(self, message):
        self.last_heard = time.time()
        words = message.split()      
        if message == "PHONE":       
            self.phone_time = time.time()
        elif (words[:1] == ["OK"] and words[1:2] and time.time() - self.phone_time < 0.6 and
              words[1] in ("FORWARD", "BACK", "LEFT", "RIGHT", "STOP")):
            self.takeovers += 1      # somebody's driving (a horn or a hello doesn't count)
        if words[:2] == ["OK", "BACK"] and len(words) == 3:
            try:
                self.reverse_ends = time.time() + min(float(words[2]), 5)
            except ValueError:
                pass
        elif words[:1] == ["DONE"] or words[:2] in (["OK", "STOP"], ["OK", "FORWARD"],
                                                    ["OK", "LEFT"], ["OK", "RIGHT"]):
            self.reverse_ends = 0
        if message.startswith("ERROR"):
            print(f"  (robot: {message})")

    def connect(self):
        from robot_link import Robot
        with self.connecting:
            if self.robot and self.robot.connected:
                return True
            self._drop()
            try:
                self.last_heard = time.time()
                self.robot = Robot(on_message=self._heard, host=self.address)
                self.robot.send("PING")
                return True
            except Exception:
                return False

    def _drop(self):
        if self.robot:
            self.robot.running = False
            try:
                self.robot.serial.close()
            except Exception:
                pass
            self.robot = None

    def _keep_connected(self):
        while True:
            robot = self.robot
            if robot and robot.connected:
                robot.send("PING")
                if time.time() - self.last_heard > 25:
                    robot.connected = False
            else:
                self.connect()
            time.sleep(5)

    def run(self, commands, stops_before):
        """Do Jarvis's commands, unless someone pressed STOP while he was thinking."""
        if not self.address or not self.connect():
            return "offline"
        with self.moving:
            if self.stops != stops_before:
                return "stopped"
            self.robot.run(commands)
        return "sent"

    def drive(self, command):
        """A driving button. It takes over from whatever Jarvis was doing."""
        if command == "STOP":
            return self.stop()
        if not self.ready:
            return False
        with self.moving:
            self.takeovers += 1
            self.robot.job += 1
            self.robot.send(command)
        return self.robot is not None and self.robot.connected

    def stop(self):
        with self.moving:
            self.stops += 1
            robot = self.robot
            if robot:
                robot.stop()
                if robot.connected and time.time() - self.last_heard < 16:
                    return True
        # Plan B: the robot's own web page has a separate way in
        try:
            with urllib.request.urlopen(f"http://{self.address}/cmd?c=STOP", timeout=3) as answer:
                return answer.status == 200
        except Exception:
            return False


# ---------------------------------------------------------------------------
# THE CAMERA: watches the robot's live video, and shares the newest picture with everyone.
# The robot can only send its video to one viewer, so this is the one viewer.
# ---------------------------------------------------------------------------
def open_page(address, timeout):
    """Opens a web address on the robot. Looks up its number first, because Windows wastes
    seconds trying another kind of number (IPv6) that the robot doesn't use."""
    name = urlparse(address).hostname
    number = socket.getaddrinfo(name, None, socket.AF_INET)[0][4][0]
    return urllib.request.urlopen(address.replace(name, number, 1), timeout=timeout)


class Camera:
    """One view, like "front". `sources` are the places to get it from, best one first:
    [(name, live video address, single photo address), ...]"""
    CHECK_EVERY = 20     # seconds between checks for the best camera, when using the spare

    def __init__(self, sources):
        self.sources = sources
        self.came_from = None        # which source the newest picture came from
        self.broken = {}             # source name -> when it last failed
        self.photo = None
        self.number = 0              # goes up by 1 with every new picture
        self.last_wanted = 0         # when somebody last asked for a picture
        self.watching = False
        self.new_photo = threading.Condition()

    def _in_order(self):
        """Sources that failed in the last 30 seconds go to the back of the line."""
        return sorted(self.sources, key=lambda s: time.time() - self.broken.get(s[0], 0) < 30)

    def fresh_photo(self):
        """One brand-new photo, for his eyes."""
        problem = RuntimeError("there's no camera facing that way")
        for name, _, photo_address in self._in_order():
            try:
                with open_page(photo_address, timeout=6) as answer:
                    data = answer.read()
                self.broken.pop(name, None)
                return data
            except Exception as error:
                self.broken[name] = time.time()
                problem = error
        raise problem

    def newer_than(self, number):
        """Waits for a picture newer than `number`. Returns (picture, its number)."""
        with self.new_photo:
            self.keep_ready()
            if not self.new_photo.wait_for(lambda: self.photo and self.number != number, 9):
                raise TimeoutError("no picture")
            return self.photo, self.number

    def keep_ready(self):
        """Keeps the video running, so it can be shown straight away."""
        with self.new_photo:
            self.last_wanted = time.time()
            if not self.watching:
                self.watching = True
                self.photo = None    # don't show an old picture from earlier
                threading.Thread(target=self._watch, daemon=True).start()

    def _wanted(self):
        return time.time() - self.last_wanted < 4

    def _share(self, photo, name):
        self.broken.pop(name, None)
        with self.new_photo:
            self.photo, self.came_from = photo, name
            self.number += 1
            self.new_photo.notify_all()

    def _watch(self):
        """Runs only while somebody has the robot panel open."""
        while True:
            for name, video_address, photo_address in self._in_order():
                try:
                    self._live_video(name, video_address)
                    break
                except Exception as error:
                    if isinstance(getattr(error, "reason", error), (socket.gaierror, ConnectionError)):
                        self.broken[name] = time.time()      # it's switched off, so try the next one
                        continue
                    try:     # somebody else has the live video, so use single photos for a bit
                        until = time.time() + 10
                        while self._wanted() and time.time() < until:
                            with open_page(photo_address, timeout=4) as answer:
                                self._share(answer.read(), name)
                        break
                    except Exception:
                        self.broken[name] = time.time()
            else:
                time.sleep(1)
            with self.new_photo:
                if not self._wanted():
                    self.watching = False
                    return

    def _check_best(self):
        """Is the best camera working again? (Done on the side, so the video doesn't freeze.)"""
        name, _, photo_address = self.sources[0]
        try:
            with open_page(photo_address, timeout=6) as answer:
                answer.read()
            self.broken.pop(name, None)
        except Exception:
            self.broken[name] = time.time()

    def _live_video(self, name, address):
        with open_page(address, timeout=5) as video:
            size, checked = 0, time.time()
            while self._wanted():
                if name != self.sources[0][0]:       # this is the spare camera
                    if self.sources[0][0] not in self.broken:
                        return                       # the best one is back, so switch to it
                    if time.time() - checked > self.CHECK_EVERY:
                        checked = time.time()
                        threading.Thread(target=self._check_best, daemon=True).start()
                line = video.readline()
                if not line:
                    raise EOFError("the video stopped")
                if line.lower().startswith(b"content-length:"):
                    size = int(line.split(b":")[1])
                elif not line.strip() and size:      # the blank line just before a picture
                    if size > 1_000_000:
                        raise ValueError("bad picture size")
                    photo = video.read(size)
                    if len(photo) == size:
                        self._share(photo, name)
                    size = 0


def make_cameras():
    """Works out which camera is his front view and which is his back view."""
    pi = ("Raspberry Pi", f"http://{PI_ADDRESS}/stream", f"http://{PI_ADDRESS}/photo")
    esp32 = ("ESP32", f"http://{ROBOT_ADDRESS}:81/stream", f"http://{ROBOT_ADDRESS}/photo")
    front = [pi] if PI_ADDRESS else []
    if ESP32_FACES_BACK:
        return {"front": Camera(front), "back": Camera([esp32])}
    return {"front": Camera(front + [esp32])}     # the ESP32 is the spare front camera


# ---------------------------------------------------------------------------
# JARVIS: the same brain, eyes and voice as chatbot.py
# ---------------------------------------------------------------------------
class Jarvis:
    def __init__(self):
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer
        print("Loading Jarvis's brain...")
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
        model = AutoModelForCausalLM.from_pretrained(MODEL_NAME, dtype=torch.bfloat16).to(DEVICE)
        self.model = PeftModel.from_pretrained(model, os.path.join(HERE, ADAPTER_FOLDER))

        self.mouth = self._try("speak", self._load_mouth)
        self.ears = self._try("listen", self._load_ears)
        self.eyes = self._try("see", self._load_eyes) if ROBOT_ADDRESS else None
        self.body = Body(ROBOT_ADDRESS)
        self.cameras = make_cameras()
        self.explorer = Explorer(self)

        self.thinking = threading.Lock()    # he can only answer one person at a time
        self.talking = threading.Lock()
        self.listening = threading.Lock()

    @staticmethod
    def _try(what, load):
        try:
            return load()
        except Exception as error:
            print(f"\n*** JARVIS CAN'T {what.upper()}: {error}\n")
            return None

    @staticmethod
    def _load_mouth():
        from voice import Mouth
        return Mouth(voice=JARVIS_VOICE, speed=VOICE_SPEED, effect=VOICE_EFFECT)

    @staticmethod
    def _load_ears():
        from voice import Ears
        return Ears()

    @staticmethod
    def _load_eyes():
        from vision import Eyes
        return Eyes(ROBOT_ADDRESS)

    def take_photo(self, view="front"):
        """A fresh photo from his front or back camera."""
        from PIL import Image
        if view not in self.cameras:
            raise RuntimeError("the ESP32's camera isn't set to face the back yet")
        return Image.open(io.BytesIO(self.cameras[view].fresh_photo())).convert("RGB")

    def look(self, view="front"):
        """Returns (note for Jarvis, the photo for the chat or None)."""
        from vision import describe
        if not self.eyes:
            return "(Camera: not working)", None
        try:
            photo = self.take_photo(view)
            things = self.eyes.find_things(photo)
            if view == "back":       # left and right are swapped behind him, so just say "behind"
                things = [(name, 0, top, photo.width, bottom) for name, _, top, _, bottom in things]
            note = f"(Camera: {describe(things, photo.width)})"
            if view == "back":
                note = note.replace(" ahead", " behind")
            file = io.BytesIO()
            photo.save(file, "JPEG", quality=85)
            return note, "data:image/jpeg;base64," + base64.b64encode(file.getvalue()).decode()
        except Exception as error:
            print(f"  (couldn't look: {error})")
            return "(Camera: not working)", None

    def answer(self, history, question, send, cancelled, stops_before):
        """Answers one question. `send` passes bits of the answer to the page as they're ready.
        Returns the finished message, ready to save."""
        from robot_link import make_words_match, split_commands
        from transformers import StoppingCriteria, TextIteratorStreamer
        try:
            from vision import needs_eyes
        except Exception:
            def needs_eyes(_):
                return False

        note = None
        behind = bool(BEHIND.search(question))
        if ROBOT_ADDRESS and (behind or needs_eyes(question)):
            send({"type": "status", "text": "Looking"})
            note, photo = self.look("back" if behind else "front")
            send({"type": "look", "note": note, "photo": photo})

        messages = [{"role": "system", "content": SYSTEM_MESSAGE}]
        for old in history[-REMEMBER:]:
            messages.append({"role": old["role"], "content": as_jarvis_reads_it(old)})
        messages.append({"role": "user", "content": f"{question}\n{note}" if note else question})

        class StopIfCancelled(StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):
                return torch.full((input_ids.shape[0],), cancelled.is_set(),
                                  dtype=torch.bool, device=input_ids.device)

        prompt = self.tokenizer.apply_chat_template(messages, tokenize=False,
                                                    add_generation_prompt=True)
        inputs = self.tokenizer(prompt, return_tensors="pt").to(DEVICE)
        streamer = TextIteratorStreamer(self.tokenizer, skip_prompt=True,
                                        skip_special_tokens=True, timeout=120)
        problems = []

        def generate():
            try:
                with torch.no_grad():
                    self.model.generate(**inputs, max_new_tokens=512, do_sample=True,
                                        temperature=0.3, top_p=0.9, streamer=streamer,
                                        stopping_criteria=[StopIfCancelled()],
                                        pad_token_id=self.tokenizer.eos_token_id)
            except Exception as error:
                problems.append(error)
                streamer.end()

        worker = threading.Thread(target=generate, daemon=True)
        worker.start()
        reply = ""
        for piece in streamer:
            reply += piece
            send({"type": "text", "text": piece})
        worker.join()
        if problems:
            raise problems[0]

        spoken, commands = make_words_match(question, *split_commands(reply))
        robot = None
        if cancelled.is_set():
            robot, commands = ("stopped" if commands else None), []
            spoken = spoken or "Stopped."
        elif commands:
            self.body.takeovers += 1
            robot = self.body.run(commands, stops_before)
        return {"role": "assistant", "text": spoken, "commands": commands, "robot": robot,
                "note": note, "time": time.time()}

    def short_thought(self, messages):
        """One quick remark, for when he's exploring."""
        prompt = self.tokenizer.apply_chat_template(messages, tokenize=False,
                                                    add_generation_prompt=True)
        with self.thinking, torch.no_grad():
            inputs = self.tokenizer(prompt, return_tensors="pt").to(DEVICE)
            output = self.model.generate(**inputs, max_new_tokens=45, do_sample=True,
                                         temperature=0.8, top_p=0.9, repetition_penalty=1.05,
                                         pad_token_id=self.tokenizer.eos_token_id)
        return self.tokenizer.decode(output[0][inputs["input_ids"].shape[1]:],
                                     skip_special_tokens=True)

    def speak(self, text):
        """Returns his voice as a WAV file."""
        from voice import SPEECH_RATE
        with self.talking:
            audio = self.mouth.make_audio(text)
        file = io.BytesIO()
        with wave.open(file, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SPEECH_RATE)
            wav.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        return file.getvalue()

    def listen(self, sound):
        """Turns a recording (16,000 samples a second) into text."""
        audio = np.frombuffer(sound[:len(sound) // 2 * 2], dtype="<i2").astype(np.float32) / 32768
        if len(audio) < 16000 * 0.3:
            return ""
        with self.listening:
            return self.ears.transcribe(audio)


def as_jarvis_reads_it(message):
    """Turns a saved message back into the format he was trained on."""
    if message["role"] == "assistant":
        return " ".join([message["text"]] + [f"[{c}]" for c in message.get("commands") or []])
    return f"{message['text']}\n{message['note']}" if message.get("note") else message["text"]


# ---------------------------------------------------------------------------
# SAVED CHATS AND THE CODE: kept in the jarvis_app_data folder, on this laptop only
# ---------------------------------------------------------------------------
class Store:
    def __init__(self, folder):
        self.lock = threading.RLock()
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, ".gitignore"), "w") as f:
            f.write("*\n")   # private chats never go into git
        self.file = os.path.join(folder, "chats.json")
        self.data = {"code": f"{secrets.randbelow(10**6):06d}", "devices": {}}
        if os.path.isfile(self.file):
            with open(self.file, encoding="utf-8") as f:
                self.data = json.load(f)
        self.wrong_codes = 0
        self.locked_until = 0
        self.save()

    def save(self):
        with self.lock:
            with open(self.file + ".new", "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False)
            os.replace(self.file + ".new", self.file)   # never leaves a half-written file

    def log_in(self, code):
        """Returns a secret pass for this device, or None. Five wrong tries = wait a minute."""
        with self.lock:
            if time.time() < self.locked_until:
                return None
            if not secrets.compare_digest(str(code).encode(), self.data["code"].encode()):
                self.wrong_codes += 1
                if self.wrong_codes >= 5:
                    self.wrong_codes, self.locked_until = 0, time.time() + 60
                return None
            self.wrong_codes = 0
            token = secrets.token_urlsafe(32)
            self.data["devices"][token] = {"chats": {}}
            self.save()
            return token

    def chats(self, token):
        return self.data["devices"][token]["chats"]


# ---------------------------------------------------------------------------
# THE WEB SERVER: what each address does
# ---------------------------------------------------------------------------
jarvis = None
store = None
exploring = threading.Lock()   # one step at a time
answering = {}   # device -> the switch that stops its current answer


class Handler(BaseHTTPRequestHandler):
    server_version = "Jarvis"
    sys_version = ""

    def log_message(self, *args):
        pass   # don't fill the terminal

    # --- helpers ---
    def reply(self, body, kind="application/json", status=200, headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def device(self):
        """This device's pass, or None if it hasn't typed in the code."""
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", "")).get("jarvis")
        except Exception:
            return None
        return cookie.value if cookie and cookie.value in store.data["devices"] else None

    def body(self, most=20_000):
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 <= size <= most:
            raise ValueError("too big")
        return self.rfile.read(size)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError):
            self.close_connection = True   # the browser went away

    # --- pages and pictures ---
    def do_GET(self):
        url = urlparse(self.path)
        if url.path == "/":
            with open(PAGE_FILE, "rb") as f:
                return self.reply(f.read(), "text/html; charset=utf-8")
        if url.path == "/icon.png":
            return self.reply(ICON, "image/png")
        if url.path == "/manifest.json":
            return self.reply({"name": "Jarvis", "short_name": "Jarvis", "start_url": "/",
                               "display": "standalone", "background_color": "#12171c",
                               "theme_color": "#12171c",
                               "icons": [{"src": "/icon.png", "sizes": "512x512",
                                          "type": "image/png"}]}, "application/manifest+json")
        token = self.device()
        if not token:
            return self.reply({"error": "code needed"}, status=401)

        if url.path == "/api/state":
            with store.lock:
                chats = [{"id": i, "title": c["title"], "time": c["time"]}
                         for i, c in store.chats(token).items()]
            chats.sort(key=lambda c: -c["time"])
            return self.reply({"chats": chats, "robot": jarvis.body.ready,
                               "voice": bool(jarvis.mouth), "mic": bool(jarvis.ears),
                               "views": list(jarvis.cameras)})
        if url.path == "/api/chat":
            chat = store.chats(token).get(parse_qs(url.query).get("id", [""])[0])
            return self.reply(chat or {"error": "not found"}, status=200 if chat else 404)
        if url.path == "/api/camera.jpg":
            try:
                query = parse_qs(url.query)
                after = query.get("after", ["0"])[0]
                camera = jarvis.cameras.get(query.get("view", ["front"])[0])
                if not camera or not camera.sources:
                    raise TimeoutError
                if "back" in jarvis.cameras:       # so it's ready the moment he reverses
                    jarvis.cameras["back"].keep_ready()
                photo, number = camera.newer_than(int(after) if after.isdigit() else 0)
            except TimeoutError:
                return self.reply({"error": "no camera"}, status=503)
            return self.reply(photo, "image/jpeg", headers=[
                ("X-Number", str(number)), ("X-From", camera.came_from or ""),
                ("X-Reversing", "1" if jarvis.body.reversing else "0")])
        self.reply({"error": "not found"}, status=404)

    # --- actions ---
    def do_POST(self):
        path = urlparse(self.path).path
        try:
            if path == "/api/listen":
                raw = self.body(16000 * 2 * 60)      # up to a minute of sound
                data = {}
            else:
                data = json.loads(self.body() or b"{}")
                assert isinstance(data, dict)
        except (ValueError, AssertionError):
            return self.reply({"error": "bad request"}, status=400)

        if path == "/api/login":
            token = store.log_in(data.get("code", ""))
            if not token:
                wait = store.locked_until > time.time()
                return self.reply({"error": "wait" if wait else "wrong"}, status=403)
            return self.reply({"ok": True}, headers=[(
                "Set-Cookie",
                f"jarvis={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000")])

        token = self.device()
        if not token:
            return self.reply({"error": "code needed"}, status=401)

        if path == "/api/stop":            # the red button
            if token in answering:
                answering[token].set()
            return self.reply({"ok": jarvis.body.stop()})
        if path == "/api/cancel":          # just stop answering
            if token in answering:
                answering[token].set()
            return self.reply({"ok": True})
        if path == "/api/drive":
            command = str(data.get("c", ""))
            if command not in DRIVE_COMMANDS:
                return self.reply({"error": "bad command"}, status=400)
            return self.reply({"ok": jarvis.body.drive(command)})
        if path == "/api/delete":
            with store.lock:
                store.chats(token).pop(str(data.get("id")), None)
                store.save()
            return self.reply({"ok": True})
        if path == "/api/speak":
            text = str(data.get("text", ""))[:1500]
            if not jarvis.mouth or not text.strip():
                return self.reply({"error": "no voice"}, status=503)
            return self.reply(jarvis.speak(text), "audio/wav")
        if path == "/api/listen":
            if not jarvis.ears:
                return self.reply({"error": "no ears"}, status=503)
            return self.reply({"text": jarvis.listen(raw)})
        if path == "/api/chat":
            return self.chat(token, data)
        if path == "/api/explore":
            return self.explore(token, data)
        self.reply({"error": "not found"}, status=404)

    def explore(self, token, data):
        """One step of exploring: look, move, think. The page asks again for the next step,
        so if the page closes, he stops."""
        explorer = jarvis.explorer
        if not jarvis.eyes or not jarvis.body.ready:
            return self.reply({"end": "blind" if jarvis.body.ready else "offline"})
        with exploring:
            if data.get("first"):
                if not explorer.start(token):
                    return self.reply({"end": "busy"})
            elif explorer.owner != token:
                return self.reply({"end": "busy"})
            step = explorer.step()
            if step["end"]:
                explorer.owner = None
        photo, message = step.pop("photo", None), None
        if step.get("remark"):
            file = io.BytesIO()
            photo.save(file, "JPEG", quality=85)
            step["photo"] = "data:image/jpeg;base64," + base64.b64encode(file.getvalue()).decode()
            message = {"role": "assistant", "text": step["remark"], "commands": [step["move"]],
                       "robot": "sent", "note": step["note"], "time": time.time()}
            with store.lock:
                chats = store.chats(token)
                chat_id = str(data.get("id"))
                if chat_id not in chats:
                    chat_id = uuid.uuid4().hex[:12]
                chat = chats.setdefault(chat_id, {"title": "Exploring", "time": 0, "messages": []})
                chat["messages"].append(message)
                chat["time"] = time.time()
                store.save()
            step.update(id=chat_id, title=chat["title"])
        step["message"] = message
        self.reply(step)

    def chat(self, token, data):
        """Answers a message, sending each word as soon as he thinks of it."""
        question = str(data.get("text", "")).strip()[:2000]
        if not question:
            return self.reply({"error": "empty"}, status=400)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        cancelled = threading.Event()
        stops_before = jarvis.body.stops   # a STOP from now on cancels this request

        def send(event):
            try:
                self.wfile.write(json.dumps(event, ensure_ascii=False).encode() + b"\n")
                self.wfile.flush()
            except OSError:
                cancelled.set()   # they closed the page, so don't start driving

        with store.lock:
            chats = store.chats(token)
            chat_id = str(data.get("id"))
            if chat_id not in chats:
                chat_id = uuid.uuid4().hex[:12]
            chat = chats.setdefault(chat_id, {"title": question[:48], "time": 0, "messages": []})
            history = list(chat["messages"])
            mine = {"role": "user", "text": question, "time": time.time()}
            chat["messages"].append(mine)
            chat["time"] = time.time()
        send({"type": "start", "id": chat_id, "title": chat["title"]})
        send({"type": "pad", "text": " " * 1024})   # some phones wait for 1 KB before showing any

        if re.sub(r"[.!?]+$", "", question.lower()).strip() in STOP_WORDS:
            # Emergency stop: skip the AI completely
            worked = jarvis.body.stop()
            message = {"role": "assistant", "commands": ["STOP"] if worked else [],
                       "text": "Stopping, sir." if worked else "I can't reach the robot, sir. "
                               "If it's moving, switch off its battery box.",
                       "robot": "sent" if worked else "offline", "time": time.time()}
        else:
            answering[token] = cancelled
            if jarvis.thinking.locked():
                send({"type": "status", "text": "Finishing another answer first"})
            try:
                with jarvis.thinking:
                    send({"type": "status", "text": "Thinking"})
                    message = jarvis.answer(history, question, send, cancelled,
                                            stops_before)
            except Exception as error:
                print(f"  (problem while answering: {error!r})")
                message = {"role": "assistant", "commands": [], "time": time.time(),
                           "text": "Something went wrong while I was thinking, sir. "
                                   "The laptop's terminal has the details."}
            finally:
                if answering.get(token) is cancelled:
                    del answering[token]
        with store.lock:
            if message.get("note"):
                mine["note"] = message["note"]
            chat["messages"].append(message)
            store.save()
        send({"type": "done", "message": message})


def make_icon():
    """Draws the app's icon: the orb, like the one on the page."""
    from PIL import Image, ImageDraw
    picture = Image.new("RGB", (512, 512), "#12171c")
    pen = ImageDraw.Draw(picture)
    def ring(size, width, color, pieces):
        for start, end in pieces:
            pen.arc((256 - size, 256 - size, 256 + size, 256 + size), start, end, fill=color, width=width)
    ring(196, 26, "#f0a742", [(0, 86), (100, 129), (143, 269), (286, 338)])
    ring(150, 9, "#a87734", [(17, 155), (178, 198), (212, 338)])
    ring(122, 20, "#f0a742", [(a, a + 4) for a in range(0, 360, 15)])
    pen.ellipse((206, 206, 306, 306), fill="#f0a742")
    file = io.BytesIO()
    picture.save(file, "PNG")
    return file.getvalue()


def my_address():
    """This laptop's number on the WiFi. (Nothing is actually sent.)"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "localhost"


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False   # on Windows, True would let two copies run at once


def main(host="0.0.0.0"):
    global jarvis, store, ICON
    store = Store(DATA_FOLDER)
    ICON = make_icon()
    try:
        server = Server((host, PORT), Handler)   # first, so a second copy stops right away
    except OSError:
        raise SystemExit(f"Port {PORT} is busy. Is the Jarvis app already running?")
    jarvis = Jarvis()
    code = store.data["code"]
    print("\n" + "=" * 60)
    print("JARVIS IS READY")
    print(f"  On this laptop:             http://localhost:{PORT}")
    print(f"  On any device on the WiFi:  http://{my_address()}:{PORT}")
    print(f"  Code:                       {code[:3]} {code[3:]}")
    print("Press Ctrl+C to stop.")
    print("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nGoodbye, sir.")
    finally:
        jarvis.body.stop()


if __name__ == "__main__":
    main()
