import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CAMERA = "/dev/video0"
SIZE = "640x480"
SPEED = 15
QUALITY = 6
PORT = 8080
CLIPS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clips")
CLIP_SPEED = 10
CLIP_MINUTES = 10
KEEP_FREE_GB = 2

COMMAND = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
           "-f", "v4l2", "-framerate", str(SPEED), "-video_size", SIZE, "-i", CAMERA,
           "-vf", "format=yuvj422p", "-c:v", "mjpeg", "-strict", "unofficial",
           "-q:v", str(QUALITY), "-f", "image2pipe", "-"]


class Camera:
    def __init__(self):
        self.photo = None
        self.number = 0
        self.last_wanted = 0
        self.running = False
        self.new_photo = threading.Condition()

    def next(self, number=None):
        with self.new_photo:
            self.last_wanted = time.time()
            if not self.running:
                self.running = True
                threading.Thread(target=self._film, daemon=True).start()
            if number is None:
                number = self.number
            if not self.new_photo.wait_for(lambda: self.number > number, 5):
                raise TimeoutError("no picture from the camera")
            return self.photo, self.number

    def _film(self):
        print("Camera on")
        film = None
        try:
            film = subprocess.Popen(COMMAND, stdout=subprocess.PIPE)
            data, skip = b"", 5
            while time.time() - self.last_wanted < 5:
                piece = film.stdout.read1(65536)
                if not piece:
                    print("*** The camera stopped. Is it plugged in, and is ffplay closed?")
                    break
                data += piece
                while True:
                    start = data.find(b"\xff\xd8")
                    end = data.find(b"\xff\xd9", start + 2)
                    if start < 0 or end < 0:
                        break
                    picture, data = data[start:end + 2], data[end + 2:]
                    if skip:
                        skip -= 1
                        continue
                    with self.new_photo:
                        self.photo = picture
                        self.number += 1
                        self.new_photo.notify_all()
        except FileNotFoundError:
            print("*** ffmpeg is missing. Install it with:  sudo apt install ffmpeg")
        finally:
            if film:
                film.kill()
                film.wait()
            print("Camera off")
            with self.new_photo:
                self.running = False


class DashCam:
    def __init__(self):
        self.recording = False
        self.lock = threading.Lock()

    def toggle(self, wanted=None):
        with self.lock:
            if wanted == "start" and self.recording:
                return "recording"
            if self.recording or wanted == "stop":
                self.recording = False
                return "stopped"
            os.makedirs(CLIPS, exist_ok=True)
            if self._full():
                return "full"
            self.recording = True
            threading.Thread(target=self._record, daemon=True).start()
            return "recording"

    def _full(self):
        return shutil.disk_usage(CLIPS).free < KEEP_FREE_GB * 1e9

    def _command(self, name):
        return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-c:v", "mjpeg",
                "-framerate", str(CLIP_SPEED), "-i", "-", "-c", "copy", name]

    def _record(self):
        name = os.path.join(CLIPS, time.strftime("%Y-%m-%d_%H-%M-%S.avi"))
        writer = None
        try:
            photo, _ = camera.next()
            writer = subprocess.Popen(self._command(name), stdin=subprocess.PIPE,
                                      start_new_session=True)
            print("Recording", name)
            begin, count = time.monotonic(), 0
            while self.recording and count < CLIP_MINUTES * 60 * CLIP_SPEED:
                time.sleep(max(0, begin + count / CLIP_SPEED - time.monotonic()))
                photo, _ = camera.next(-1)
                writer.stdin.write(photo)
                count += 1
                if count % 100 == 0 and self._full():
                    print("*** The drive is nearly full, so I stopped recording.")
                    break
            print(f"Saved {count / CLIP_SPEED:.0f} seconds of video")
        except (OSError, TimeoutError) as error:
            print("*** Recording stopped:", error)
        finally:
            if writer:
                try:
                    writer.stdin.close()
                    writer.wait(timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    writer.kill()
            self.recording = False


camera = Camera()
dash_cam = DashCam()


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def reply(self, status, kind, data):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        try:
            if self.path == "/":
                self.reply(200, "text/html", b"<title>Jarvis's eyes</title><body style='margin:0;"
                           b"background:#12171c'><img src='/stream' style='width:100%;"
                           b"max-height:100vh;object-fit:contain'>")
            elif self.path == "/photo":
                self.reply(200, "image/jpeg", camera.next()[0])
            elif self.path in ("/record", "/record/start", "/record/stop") and self.client_address[0] == "127.0.0.1":
                wanted = self.path[8:] or None
                self.reply(200, "text/plain", dash_cam.toggle(wanted).encode())
            elif self.path == "/stream":
                photo, number = camera.next()
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=frame")
                self.end_headers()
                while True:
                    self.wfile.write(b"\r\n--frame\r\nContent-Type: image/jpeg\r\n"
                                     b"Content-Length: %d\r\n\r\n" % len(photo) + photo)
                    photo, number = camera.next(number)
            else:
                self.reply(404, "text/plain", b"not found")
        except TimeoutError:
            try:
                self.reply(503, "text/plain", b"no picture")
            except OSError:
                pass
            self.close_connection = True
        except OSError:
            pass

    def log_message(self, *args):
        pass


def main():
    server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    print("JARVIS'S HEAD IS READY")
    print(f"  See the video:  http://{socket.gethostname()}.local:{PORT}")
    print("  Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nGoodnight, sir.")


if __name__ == "__main__":
    main()
