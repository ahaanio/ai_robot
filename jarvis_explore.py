
import difflib
import random
import re
import time

SPEED = 2              
FORWARD_SECONDS = 0.6  
MINUTES = 5          
LIVING = ("person", "cat", "dog", "bird")   

CHARACTER = ("You are Jarvis, a small curious robot butler with wheels, exploring a home. You are "
             "witty, warm and fascinated by everyday things. You think out loud in one short "
             "sentence. Only mention things you can really see.")

EXAMPLES = [
    ("You see: a cup straight ahead. You are rolling forward.",
     "A cup, standing all alone. I wonder who abandoned it, and whether the tea was any good."),
    ("You see: a chair on the left. You are turning left.",
     "From down here that chair looks like a cathedral. I must have a closer look."),
    ("You see: nothing you recognise. You are turning right.",
     "Nothing but open floor. Explorers have gone mad from less, so let's try the other way."),
]
IDEAS = ["Wonder about who uses it.", "Make a tiny joke.", "Compare it to something surprising.",
         "Guess what happened here earlier.", "Say how it looks from down on the floor.", "", ""]


def small(photo):
    """A tiny grey copy of the photo, as a list of numbers from 0 (black) to 255 (white)."""
    return list(photo.convert("L").resize((32, 24)).tobytes())


def choose_move(things, photo, last_move=None, last_photo=None, pick=random):
    """Returns (command or None, what he's doing, True if something is in his way)."""
    width, height = photo.size
    dots = small(photo)
    middle = [dots[y * 32 + x] for y in range(6, 24) for x in range(8, 24)]
    average = sum(middle) / len(middle)
    if sum(dots) / len(dots) < 18:
        return None, "too dark", True

    def turn(side, low, high):
        return f"{side} {pick.randrange(low, high, 5)}", f"turning {side.lower()}", True

    in_the_way = []
    for name, left, top, right, bottom in things:
        ahead = right > width * 0.25 and left < width * 0.75
        tall, low_down = (bottom - top) / height, bottom / height
        close = tall > 0.7 or (low_down > 0.88 and tall > 0.2)
        if ahead and (close or name in LIVING):
            in_the_way.append((name, left, right))
    if in_the_way:
        name, left, right = in_the_way[0]
        side = "RIGHT" if (left + right) / 2 < width / 2 else "LEFT"
        return turn(side, 50, 100)

   
    blank = (sum((dot - average) ** 2 for dot in middle) / len(middle)) ** 0.5 < 7
    # He rolled forward but the picture is the same, so he's probably stuck
    stuck = bool(last_photo and last_move and last_move.startswith("FORWARD")
                 and sum(abs(a - b) for a, b in zip(dots, last_photo)) / len(dots) < 2.5)
    if blank or stuck:
        return turn(pick.choice(["LEFT", "RIGHT"]), 70, 130)

    for name, left, top, right, bottom in things:
        center = (left + right) / 2 / width
        if name not in LIVING and pick.random() < 0.5 and (center < 0.3 or center > 0.7):
            side = "LEFT" if center < 0.3 else "RIGHT"
            return f"{side} 25", f"turning {side.lower()}", False
    if pick.random() < 0.2:
        side = pick.choice(["LEFT", "RIGHT"])
        return f"{side} {pick.randrange(30, 65, 5)}", f"turning {side.lower()}", False
    return f"FORWARD {FORWARD_SECONDS}", "rolling forward", False


def tidy(remark, before):

    remark = re.sub(r"\[[^\]]*(\]|$)|\([^)]*(\)|$)", "", remark)
    sentences = re.findall(r"[^.!?]+[.!?]+", " ".join(remark.split()))   # drops an unfinished end
    remark = "".join(sentences[:2]).strip()
    same = any(difflib.SequenceMatcher(None, remark.lower(), old.lower()).ratio() > 0.6
               for old in before)
    return "" if same or len(remark) < 8 else remark


class Explorer:
    def __init__(self, jarvis):
        self.jarvis = jarvis
        self.owner = None       
        self.last_step = 0

    def start(self, owner):
        if self.owner not in (None, owner) and time.time() - self.last_step < 20:
            return False
        body = self.jarvis.body
        self.owner, self.last_step = owner, time.time()
        self.stops, self.takeovers = body.stops, body.takeovers
        self.ends = time.time() + MINUTES * 60
        self.moving_until = 0
        self.last_move = self.last_photo = None
        self.said, self.mentioned, self.quiet = [], [], 99
        body.run([f"SPEED {SPEED}"], self.stops)
        return True

    def why_stop(self):
        body = self.jarvis.body
        if body.stops != self.stops:
            return "stopped"
        if body.takeovers != self.takeovers:
            return "takeover"
        if time.time() > self.ends:
            return "rest"
        return None

    def step(self):
        """Look, move, think. Returns {end, photo, note, move, remark}."""
        from vision import describe
        time.sleep(max(0, min(4, self.moving_until - time.time())))   # let the last move finish
        self.last_step = time.time()
        end = self.why_stop()
        if end:
            return {"end": end}
        eyes = self.jarvis.eyes
        try:
            photo = self.jarvis.take_photo("front")
            things = eyes.find_things(photo)
        except Exception as error:
            print(f"  (exploring: couldn't look: {error})")
            return {"end": "blind"}      # never drive without eyes
        seen = describe(things, photo.width)
        move, doing, blocked = choose_move(things, photo, self.last_move, self.last_photo)
        if not move:
            return {"end": "dark"}
        end = self.why_stop()
        if end:
            return {"end": end}
        
        result = self.jarvis.body.run([move], self.stops)
        if result != "sent":
            return {"end": result}
        kind, amount = move.split()
        self.moving_until = time.time() + (float(amount) if kind == "FORWARD"
                                           else float(amount) / 90) + 0.6
        self.last_move, self.last_photo = move, small(photo)

        names = {thing[0] for thing in things}
        new = names - {name for old in self.mentioned[-5:] for name in old}
        self.mentioned.append(names)
        self.quiet += 1
        remark = ""
        if new or self.quiet >= 3:       # nothing new? Then he's allowed to be quiet for a bit
            remark = self.think(things, seen, doing)
            if remark:
                self.said.append(remark)
                self.quiet = 0
        return {"end": self.why_stop(), "photo": photo, "note": f"(Camera: {seen})",
                "move": move, "remark": remark}

    def think(self, things, seen, doing):
        seen = seen if things else "nothing you recognise"
        messages = [{"role": "system", "content": CHARACTER}]
        for scene, remark in EXAMPLES:
            messages += [{"role": "user", "content": scene}, {"role": "assistant", "content": remark}]
        for _ in range(2):               # a second try if he repeats himself
            scene = f"You see: {seen}. You are {doing}. {random.choice(IDEAS)}".strip()
            remark = tidy(self.jarvis.short_thought(
                messages + [{"role": "user", "content": scene}]), self.said[-8:])
            if remark:
                return remark
        return ""
