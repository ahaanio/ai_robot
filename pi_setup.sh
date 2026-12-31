#!/bin/bash
CONTROLLER="48:31:77:78:F5:A2"

if [ "$1" = "pair" ]; then
    echo "Hold the small sync button on the controller until its lights run back and forth..."
    bluetoothctl remove "$CONTROLLER" > /dev/null 2>&1
    (echo "power on"; echo "agent NoInputNoOutput"; echo "default-agent"; echo "scan on"; sleep 15
     echo "pair $CONTROLLER"; sleep 8; echo "trust $CONTROLLER"; sleep 1
     echo "connect $CONTROLLER"; sleep 5; echo "scan off"; echo "quit") | bluetoothctl > /tmp/pairing.txt 2>&1
    if bluetoothctl info "$CONTROLLER" | grep -q "Bonded: yes"; then
        echo "PAIRED! From now on, just press A to wake it."
    else
        echo "*** It didn't pair. Hold sync again and run this once more."
    fi
    exit
fi

set -e
trap 'echo; echo "*** Setup stopped before it finished. Show Claude the lines above."' ERR
if [ "$(id -u)" = 0 ]; then echo "Run this without sudo."; exit 1; fi
for file in jarvis_pi.py pi_head.py pi_drive.py pi_face.py; do
    if [ ! -f "$HOME/$file" ]; then echo "*** $file is missing. Send it from your laptop first."; exit 1; fi
done
power=$(vcgencmd get_throttled | cut -d= -f2)
if (( power & 1 )); then
    echo "*** The Pi is low on power right now ($power), and installing could damage the drive."
    echo "    Unplug everything from it, or use a stronger charger, then run this again."
    exit 1
fi

echo "== 1 of 4: installing the video tools"
sudo apt-get update
sudo apt-get install -y --no-install-recommends ffmpeg

echo "== 2 of 4: letting Jarvis use the camera, controller and wires"
sudo usermod -aG video,input,dialout "$USER"
sudo raspi-config nonint do_serial_hw 0
sudo raspi-config nonint do_serial_cons 1

echo "== 3 of 4: starting everything at boot"
sudo tee /etc/systemd/system/jarvis-head.service > /dev/null <<EOF
[Unit]
Description=Jarvis's head
After=network.target

[Service]
User=$USER
WorkingDirectory=$HOME
ExecStart=/usr/bin/python3 -u $HOME/jarvis_pi.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo tee /etc/systemd/system/jarvis-bluetooth.service > /dev/null <<'EOF'
[Unit]
Description=Turn on Bluetooth for the controller
After=bluetooth.service
Wants=bluetooth.service

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for i in 1 2 3 4 5 6 7 8 9 10; do rfkill unblock bluetooth; sleep 1; bluetoothctl power on; bluetoothctl show | grep -q "Powered: yes" && exit 0; sleep 2; done; exit 1'

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable jarvis-head jarvis-bluetooth

echo "== 4 of 4: checking"
ffmpeg -version | head -1
python3 -m py_compile jarvis_pi.py pi_head.py pi_drive.py pi_face.py
echo "Power: $(vcgencmd get_throttled)     (0x0 is perfect)"
sync
echo
echo "ALL DONE! Now restart it with:  sudo reboot"
