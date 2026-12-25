"""
RUNS ON THE ROBOT PICO (MicroPython). Save it on the Pico as main.py using Thonny.

It drives the motors and plays sounds. Commands come from your phone or Jarvis over WiFi
(through the ESP32), or from the laptop over the USB cable.

Wires to the ESP32:   GP0 (pin 1) -> ESP32 GPIO21
                      GP1 (pin 2) <- ESP32 GPIO47
                      GND         -- ESP32 GND

Commands (one per line):
    FORWARD 2      drive forward for 2 seconds  (max 5)
    BACK 1         drive backward for 1 second  (max 5, with your reversing beeps)
    LEFT 90        turn left 90 degrees         (max 360)
    RIGHT 45       turn right 45 degrees        (max 360)
    STOP           stop right now
    SPEED 3        speed level 1 to 4
    SOUND happy    play a sound: startup, happy, sad, alert, beep, tune
    PING           the Pico answers PONG (to check it's alive)

The Pico answers each command with a line like "OK FORWARD 2.0", and says "DONE"
when a move finishes.

SAFETY: every move stops on its own when its time is up.
"""

import sys
import time
import select
from machine import Pin, PWM, UART

# --- Pins (unchanged from your code) -------------------------------------
# in1/in2 + ena = right side motor,  in3/in4 + enb = left side motor
in1 = Pin(15, Pin.OUT)
in2 = Pin(16, Pin.OUT)
in3 = Pin(18, Pin.OUT)
in4 = Pin(19, Pin.OUT)

ena = PWM(Pin(14))
enb = PWM(Pin(13))

ena.freq(1000)
enb.freq(1000)

buzzer = PWM(Pin(21))

TUNE_NOTES = [
    (659, 120), (0, 30), (659, 120), (0, 120), (659, 120), (0, 120),
    (523, 120), (0, 30), (659, 120), (0, 120), (784, 200), (0, 220),
    (392, 200), (0, 220),
    (523, 180), (0, 120), (392, 180), (0, 120), (330, 180), (0, 120),
    (440, 140), (0, 40), (494, 140), (0, 40), (466, 100), (440, 140), (0, 40),
    (392, 130), (659, 130), (784, 130), (880, 160), (0, 40),
    (698, 120), (784, 120), (0, 40), (659, 140), (0, 40),
    (523, 110), (587, 110), (494, 160), (0, 250)
]

time_90_deg   = 350
current_speed = 65535
turn_speed    = 46000

SPEED_LEVELS = {1: 25000, 2: 38000, 3: 52000, 4: 65535}
SPEED_BEEPS  = {1: 400, 2: 550, 3: 700, 4: 900}

# --- NEW: limits for laptop commands --------------------------------------
MAX_MOVE_SECONDS = 5.0
MAX_TURN_DEGREES = 360
MS_PER_DEGREE = time_90_deg / 90   # uses your own 90-degree timing

tune_playing = False
note_index = 0
note_start_time  = time.ticks_ms()
last_beep_time   = time.ticks_ms()
moving = False
reversing = False
beep_on = False
usb_stop_at = None   # NEW: when the current laptop move should end (None = no laptop move)

def beep(freq, ms):
    buzzer.freq(freq)
    buzzer.duty_u16(30000)
    time.sleep_ms(ms)
    buzzer.duty_u16(0)

def startup_chime():
    beep(659, 100)  # E5
    time.sleep_ms(30)
    beep(659, 100)  # E5
    time.sleep_ms(110)
    beep(659, 100)  # E5
    time.sleep_ms(110)
    beep(523, 100)  # C5
    time.sleep_ms(30)
    beep(659, 100)  # E5
    time.sleep_ms(110)
    beep(784, 150)  # G5
    time.sleep_ms(220)
    beep(392, 180)  # G4

# NEW: short sounds Jarvis can play. Each is a list of (frequency, ms); 0 = silence.
SOUNDS = {
    "happy": [(784, 100), (988, 100), (1175, 150)],
    "sad":   [(440, 200), (392, 200), (330, 400)],
    "alert": [(1000, 100), (0, 50), (1000, 100), (0, 50), (1000, 100)],
    "beep":  [(880, 120)],
}

def play(notes):
    for freq, ms in notes:
        if freq == 0:
            buzzer.duty_u16(0)
            time.sleep_ms(ms)
        else:
            beep(freq, ms)
    buzzer.duty_u16(0)

def apply_speed():
    ena.duty_u16(current_speed)
    enb.duty_u16(current_speed)

def move_forward():
    global moving, reversing
    moving = True
    reversing = False
    apply_speed()
    in1.value(1)
    in2.value(0)
    in3.value(1)
    in4.value(0)

def move_backward():
    global moving, reversing
    moving = True
    reversing = True
    apply_speed()
    in1.value(0)
    in2.value(1)
    in3.value(0)
    in4.value(1)

def stop_car():
    global moving, reversing, beep_on, usb_stop_at
    moving = False
    reversing = False
    beep_on = False
    usb_stop_at = None
    if not tune_playing:
        buzzer.duty_u16(0)
    ena.duty_u16(0)
    enb.duty_u16(0)
    in1.value(0)
    in2.value(0)
    in3.value(0)
    in4.value(0)

def turn_right():
    global moving, reversing
    reversing = False
    moving = True
    ena.duty_u16(turn_speed)
    enb.duty_u16(turn_speed)
    in1.value(0)
    in2.value(1)
    in3.value(1)
    in4.value(0)

def turn_left():
    global moving, reversing
    moving = True
    reversing = False
    ena.duty_u16(turn_speed)
    enb.duty_u16(turn_speed)
    in1.value(1)
    in2.value(0)
    in3.value(0)
    in4.value(1)

def toggle_tune():
    global tune_playing, note_index, note_start_time
    tune_playing = not tune_playing
    if tune_playing:
        note_index = 0
        note_start_time = time.ticks_ms()
        freq, _ = TUNE_NOTES[0]
        if freq > 0:
            buzzer.freq(freq)
            buzzer.duty_u16(12000)
        else:
            buzzer.duty_u16(0)
    else:
        buzzer.duty_u16(0)

def set_speed_level(level):
    global current_speed
    current_speed = SPEED_LEVELS[level]
    if moving: apply_speed()
    if not tune_playing: beep(SPEED_BEEPS[level], 50)

# --- NEW: commands from the laptop ----------------------------------------
# The two wires to the ESP32. (The pull-up keeps the pin quiet if no ESP32 is attached.)
esp32 = UART(0, baudrate=115200, tx=Pin(0), rx=Pin(1, Pin.IN, Pin.PULL_UP))

def say(*words):
    """Send an answer to the laptop, over both the USB cable and WiFi."""
    line = " ".join(str(w) for w in words)
    print(line)
    esp32.write(line + "\n")

def start_usb_move(action, ms):
    global usb_stop_at
    action()
    usb_stop_at = time.ticks_add(time.ticks_ms(), int(ms))

def handle_usb(line):
    parts = line.strip().upper().split()
    if not parts:
        return
    cmd = parts[0]
    arg = parts[1] if len(parts) > 1 else None
    try:
        if cmd in ("FORWARD", "BACK"):
            seconds = max(0.1, min(float(arg) if arg else 1.0, MAX_MOVE_SECONDS))
            start_usb_move(move_forward if cmd == "FORWARD" else move_backward,
                           seconds * 1000)
            say("OK", cmd, seconds)
        elif cmd in ("LEFT", "RIGHT"):
            degrees = max(5, min(float(arg) if arg else 90, MAX_TURN_DEGREES))
            start_usb_move(turn_left if cmd == "LEFT" else turn_right,
                           degrees * MS_PER_DEGREE)
            say("OK", cmd, degrees)
        elif cmd == "STOP":
            stop_car()
            if tune_playing:
                toggle_tune()
            say("OK STOP")
        elif cmd == "SPEED" and arg:
            level = max(1, min(int(float(arg)), 4))
            set_speed_level(level)
            say("OK SPEED", level)
        elif cmd == "SOUND":
            name = (arg or "BEEP").lower()
            if name == "startup":
                startup_chime()
            elif name == "tune":
                toggle_tune()
            elif name in SOUNDS:
                play(SOUNDS[name])
            else:
                say("ERROR unknown sound", name)
                return
            say("OK SOUND", name)
        elif cmd == "PING":
            say("PONG")
        else:
            say("ERROR unknown command", line.strip())
    except ValueError:
        say("ERROR bad number in", line.strip())

usb_poll = select.poll()
usb_poll.register(sys.stdin, select.POLLIN)
usb_buffer = ""
esp32_buffer = ""

def add_letter(buffer, ch):
    """Collect letters until the line is finished, then do the command."""
    if ch in ("\n", "\r"):
        if buffer:
            handle_usb(buffer)
        return ""
    if not " " <= ch <= "~":   # ignore electrical noise
        return buffer
    buffer += ch
    return buffer if len(buffer) <= 64 else ""   # junk protection

startup_chime()
say("READY")

try:
    while True:
        now = time.ticks_ms()

        # NEW: read any letters the laptop has sent (without waiting if there are none)
        while usb_poll.poll(0):
            usb_buffer = add_letter(usb_buffer, sys.stdin.read(1))
        while esp32.any():
            esp32_buffer = add_letter(esp32_buffer, chr(esp32.read(1)[0]))

        # NEW: end a laptop move when its time is up
        if usb_stop_at is not None and time.ticks_diff(usb_stop_at, now) <= 0:
            stop_car()
            say("DONE")

        if reversing:
            if not tune_playing:
                if time.ticks_diff(now, last_beep_time) > 250:
                    last_beep_time = now
                    beep_on = not beep_on
                    if beep_on:
                        buzzer.freq(900)
                        buzzer.duty_u16(2000)
                    else:
                        buzzer.duty_u16(0)
        else:
            if beep_on and not tune_playing:
                buzzer.duty_u16(0)
                beep_on = False

        if tune_playing:
            freq, duration = TUNE_NOTES[note_index]
            if time.ticks_diff(now, note_start_time) >= duration:
                note_index = (note_index + 1) % len(TUNE_NOTES)
                note_start_time = now
                next_freq, _ = TUNE_NOTES[note_index]
                if next_freq > 0:
                    buzzer.freq(next_freq)
                    buzzer.duty_u16(12000)
                else:
                    buzzer.duty_u16(0)

        time.sleep_ms(10)
finally:
    stop_car()              # whatever happens (error, Ctrl+C in Thonny), the motors stop
    buzzer.duty_u16(0)
