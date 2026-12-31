import os
import subprocess
import sys
import time

PARTS = ["pi_head.py", "pi_drive.py", "pi_face.py", "pi_voice.py", "pi_follow.py"]
WAIT = 5
FOLDER = os.path.dirname(os.path.abspath(__file__))
PARTS = [part for part in PARTS if os.path.exists(os.path.join(FOLDER, part))]
PYTHON = os.path.join(FOLDER, "jarvis_env", "bin", "python")
if not os.path.exists(PYTHON):
    PYTHON = sys.executable


def start(part):
    print(f"Starting {part}", flush=True)
    return subprocess.Popen([PYTHON, "-u", os.path.join(FOLDER, part)])


def main():
    running = {part: start(part) for part in PARTS}
    restart_at = {}
    try:
        while True:
            time.sleep(0.5)
            for part, program in running.items():
                if program.poll() is None:
                    continue
                if part not in restart_at:
                    print(f"*** {part} stopped. Starting it again in {WAIT} seconds.", flush=True)
                    restart_at[part] = time.monotonic() + WAIT
                elif time.monotonic() >= restart_at[part]:
                    del restart_at[part]
                    running[part] = start(part)
    except KeyboardInterrupt:
        pass
    finally:
        for program in running.values():
            try:
                program.wait(timeout=3)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                program.terminate()


if __name__ == "__main__":
    main()
