#!/bin/bash
MODEL="vosk-model-small-en-us-0.15"
MODEL_CHECK="30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"

set -e
trap 'echo; echo "*** Stopped before it finished. Show Claude the lines above."' ERR
if [ "$(id -u)" = 0 ]; then echo "Run this without sudo."; exit 1; fi
cd "$HOME"
for file in jarvis_pi.py pi_head.py pi_drive.py pi_face.py pi_voice.py pi_follow.py; do
    if [ ! -f "$file" ]; then echo "*** $file is missing. Send it from your laptop first."; exit 1; fi
done
power=$(vcgencmd get_throttled | cut -d= -f2)
if (( power & 1 )); then
    echo "*** The Pi is low on power right now ($power). Unplug everything from it, or use a"
    echo "    stronger charger, then run this again."
    exit 1
fi
free=$(df --output=avail -m "$HOME" | tail -1)
if (( free < 1500 )); then echo "*** Only $free MB is free, and this needs 1500."; exit 1; fi

echo "== 1 of 4: OpenCV (this one is slow)"
sudo apt-get update
sudo apt-get install -y --no-install-recommends python3-opencv python3-venv unzip libatomic1

echo "== 2 of 4: Vosk, in its own venv"
sudo usermod -aG audio "$USER"
[ -x jarvis_env/bin/python ] || python3 -m venv --system-site-packages jarvis_env
jarvis_env/bin/pip install --no-cache-dir vosk==0.3.45

echo "== 3 of 4: the AI models"
if [ ! -d "$MODEL" ]; then
    curl -L --fail -o model.zip "https://alphacephei.com/vosk/models/$MODEL.zip"
    echo "$MODEL_CHECK  model.zip" | sha256sum -c -
    unzip -q model.zip
    rm model.zip
fi
[ -f sface.onnx ] && [ -f yunet.onnx ] || python3 pi_face.py setup

echo "== 4 of 4: checking"
jarvis_env/bin/python - <<'EOF'
import cv2, vosk
vosk.SetLogLevel(-1)
vosk.Model("vosk-model-small-en-us-0.15")
cv2.aruco.ArucoDetector(cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_APRILTAG_36h11))
cv2.FaceDetectorYN.create("yunet.onnx", "", (320, 240))
cv2.FaceRecognizerSF.create("sface.onnx", "")
print("Faces, voice and Follow me all load correctly.")
EOF
echo "Power: $(vcgencmd get_throttled)     (0x0 is perfect)"
sync
echo
echo "ALL DONE! Now restart it with:  sudo reboot"
