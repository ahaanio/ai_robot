

import io
import os
import re
import sys
import urllib.error
import urllib.request

import torch
from PIL import Image, ImageDraw

MODEL_NAME = "PekingU/rtdetr_r50vd_coco_o365"   # the bigger, more accurate version
MODEL_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vision_model_big")
MIN_CONFIDENCE = 0.45    
MAX_THINGS = 6          
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"

NAMES = {"tvmonitor": "screen", "tv": "screen", "sofa": "couch", "diningtable": "table",
         "dining table": "table", "pottedplant": "plant", "potted plant": "plant",
         "motorbike": "motorcycle", "aeroplane": "airplane", "cell phone": "phone"}
PLURALS = {"person": "people", "mouse": "mice", "sheep": "sheep", "knife": "knives",
           "bus": "buses", "couch": "couches", "toothbrush": "toothbrushes",
           "sandwich": "sandwiches", "wine glass": "wine glasses", "scissors": "scissors",
           "skis": "skis", "bench": "benches"}

LOOK = re.compile(
    r"\b(you|u) (still |even |actually )?see\b|\byou looking at\b|\blook (around|ahead|at)\b|"
    r"\b(in front of|ahead of|near|next to|around) you\b|\byour (camera|eyes|view)\b|"
    r"\b(is|are) (there )?(anyone|anybody|someone|somebody|anything|something)\b|"
    r"\bam i (holding|in front|in view|visible)\b|\bwhere am i\b|\bfind my\b|"
    r"\bdescribe (the|this|your) (room|view|scene|surroundings)\b|"
    r"\bwhat('s| is| do you) (in front|ahead|notice|spot)\b|"
    r"\bhow many (people|things|chairs|cups|bottles|cats|dogs)\b.*\b(there|here|see|room)\b",
    re.IGNORECASE)


def needs_eyes(question):
    return bool(LOOK.search(question.replace("\u2019", "'")))


def describe(things, width):
    """[(name, left, top, right, bottom), ...]  ->  "person on the left, 2 chairs ahead" """
    biggest_first = sorted(things, key=lambda t: (t[3] - t[1]) * (t[4] - t[2]), reverse=True)
    groups = {}
    for name, left, _, right, _ in biggest_first:
        middle = (left + right) / 2 / width
        side = "on the left" if middle < 1 / 3 else "on the right" if middle > 2 / 3 else "ahead"
        groups[name, side] = groups.get((name, side), 0) + 1
    parts = []
    for (name, side), count in list(groups.items())[:MAX_THINGS]:
        parts.append(f"{name} {side}" if count == 1
                     else f"{count} {PLURALS.get(name, name + 's')} {side}")
    return ", ".join(parts) or "nothing recognised"


def download_model():
    """Puts the model in the vision_model_big folder, if it isn't there already."""
    if os.path.isfile(os.path.join(MODEL_FOLDER, "model.safetensors")):
        return
    from huggingface_hub import snapshot_download
    print("Downloading the vision model (about 170 MB, only once)...")
    os.makedirs(MODEL_FOLDER, exist_ok=True)
    with open(os.path.join(MODEL_FOLDER, ".gitignore"), "w") as f:
        f.write("*\n")  
    snapshot_download(MODEL_NAME, local_dir=MODEL_FOLDER,
                      cache_dir=os.path.join(MODEL_FOLDER, ".cache"),  
                      allow_patterns=["config.json", "preprocessor_config.json", "model.safetensors"])


def same_thing(a, b):
    """True if one box is mostly inside the other, so they're probably the same object."""
    wide = min(a[2], b[2]) - max(a[0], b[0])
    tall = min(a[3], b[3]) - max(a[1], b[1])
    if wide <= 0 or tall <= 0:
        return False
    smaller = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return wide * tall > 0.8 * smaller


class Eyes:
    def __init__(self, address):
        """address: the robot's name or number, like jarvis-robot.local"""
        from transformers import AutoImageProcessor, AutoModelForObjectDetection
        print("Loading RT-DETR so he can see...")
        self.address = address
        download_model()
        self.processor = AutoImageProcessor.from_pretrained(MODEL_FOLDER)
        self.model = AutoModelForObjectDetection.from_pretrained(MODEL_FOLDER).to(DEVICE)

    def take_photo(self):
        """Ask the robot for one fresh photo."""
        try:
            with urllib.request.urlopen(f"http://{self.address}/photo", timeout=6) as answer:
                data = answer.read()
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            raise RuntimeError("the robot has no /photo page. Upload the new esp32_robot.ino, and "
                               "check the camera is working") from None
        return Image.open(io.BytesIO(data)).convert("RGB")

    def find_things(self, photo):
        """Returns [(name, left, top, right, bottom), ...]"""
        inputs = self.processor(images=photo, return_tensors="pt").to(DEVICE)
        with torch.no_grad():
            outputs = self.model(**inputs)
        found = self.processor.post_process_object_detection(
            outputs, target_sizes=[(photo.height, photo.width)], threshold=MIN_CONFIDENCE)[0]
        guesses = sorted(zip(found["scores"].tolist(), found["labels"].tolist(),
                             found["boxes"].tolist()), reverse=True)   # surest first
        things = []
        for _, label, box in guesses:
            name = self.model.config.id2label[label]
            name = NAMES.get(name, name)
            
            if not any(name == other[0] and same_thing(box, other[1:]) for other in things):
                things.append((name, *box))
        return things

    def look(self):
        """Take a photo and return the note for Jarvis."""
        try:
            photo = self.take_photo()
            return f"(Camera: {describe(self.find_things(photo), photo.width)})"
        except Exception as error:   # robot off, WiFi lost...
            print(f"   (couldn't look: {error})")
            return "(Camera: not working)"


if __name__ == "__main__":
    source = sys.argv[1] if len(sys.argv) > 1 else "jarvis-robot.local"
    eyes = Eyes(source)
    picture = Image.open(source).convert("RGB") if os.path.isfile(source) else eyes.take_photo()
    picture.save("what_jarvis_sees_plain.jpg", quality=95)
    seen = eyes.find_things(picture)
    pen = ImageDraw.Draw(picture)
    for name, *box in seen:
        pen.rectangle(box, outline="lime", width=3)
        pen.text((box[0] + 5, box[1] + 5), name, fill="lime")
    picture.save("what_jarvis_sees.jpg")
    print("I see:", describe(seen, picture.width))
    print("Saved what_jarvis_sees.jpg")
