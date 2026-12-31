

import time

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer, TextStreamer

# You can swap this for other small "Instruct" models from huggingface.co later.
MODEL_NAME = "Qwen/Qwen2.5-1.5B-Instruct"

# The system message tells the model who it is and how to behave. Try changing it!
# (Keep it the same as in finetune.py, so Jarvis sees the setup he was trained with.)
SYSTEM_MESSAGE = "You are a friendly, helpful assistant. Keep your answers short and clear."

# Your fine-tuned Jarvis adapters. Set USE_JARVIS = False to chat with the normal model
# instead, and compare the two!
USE_JARVIS = True
ADAPTER_FOLDER = "jarvis_lora"

# Voice (needs voice.py):  LISTEN = talk to him with your microphone,  SPEAK = he talks back
USE_VOICE_LISTEN = True
USE_VOICE_SPEAK = True

# How you talk to him (when USE_VOICE_LISTEN is on):
#   "wake_word"    = hands-free: always listening, only responds when you start with "Jarvis..."
#   "push_to_talk" = press Enter, talk, press Enter (you can also type instead)
LISTEN_MODE = "push_to_talk"

# Jarvis's voice. Run voice_samples.py to hear the options, then put your favourites here.
JARVIS_VOICE = "bm_george"   # bm_george, bm_lewis, bm_daniel or bm_fable
VOICE_EFFECT = 0.5           # "AI system" sound: 0 = none, 0.5 = subtle, 1 = strong
VOICE_SPEED = 1.0            # 0.9 = calmer, 1.1 = brisker

# Robot body (needs robot_link.py, and the robot switched on, on the same WiFi as this laptop).
# Jarvis drives it by putting commands like [FORWARD 2] in his replies.
USE_ROBOT = True
ROBOT_ADDRESS = "jarvis-robot.local"   # WiFi, through the ESP32 (or its number, like "192.168.x.x").  "" = USB cable

# Eyes (needs vision.py and the robot on WiFi). He takes a photo when you ask what he can see.
USE_EYES = True

device = "cuda" if torch.cuda.is_available() else "cpu"

# ---------------------------------------------------------------------------
# 1. LOAD THE TOKENIZER AND THE MODEL
#    The tokenizer is the "encode/decode" from your tiny GPT, but instead of single
#    characters it uses ~150,000 word pieces ("tokens"), e.g. "Hello there" -> ["Hello", " there"].
#    The model is a Transformer like your TinyGPT: 28 blocks instead of 6, 1.5B weights instead of 2.7M.
# ---------------------------------------------------------------------------
print(f"Loading {MODEL_NAME} onto {torch.cuda.get_device_name(0) if device == 'cuda' else 'CPU'}...")
tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
model = AutoModelForCausalLM.from_pretrained(
    MODEL_NAME,
    dtype=torch.bfloat16,   # store each weight in 2 bytes instead of 4: half the memory (~3 GB of VRAM)
).to(device)

if USE_JARVIS:
    # Attach YOUR trained LoRA adapters on top of the frozen original weights.
    from peft import PeftModel
    model = PeftModel.from_pretrained(model, ADAPTER_FOLDER)
    BOT_NAME = "Jarvis"
    print(f"Fine-tuned adapters loaded from '{ADAPTER_FOLDER}'.")
else:
    BOT_NAME = "Bot"

# (No model.eval() here: on Windows, newer transformers versions can crash on train()/eval()
#  because of missing "triton". The model loads ready for use anyway.)

n_weights = sum(p.numel() for p in model.parameters())
print(f"Loaded! The model has {n_weights:,} weights.\n")

ears = mouth = None
if USE_VOICE_SPEAK:
    try:
        from voice import Mouth
        mouth = Mouth(voice=JARVIS_VOICE, speed=VOICE_SPEED, effect=VOICE_EFFECT)
    except Exception as error:   # carry on without his voice
        print(f"\n*** JARVIS CAN'T SPEAK: {error}\n")
if USE_VOICE_LISTEN:
    try:
        from voice import Ears, split_wake_word
        ears = Ears()
    except Exception as error:   # missing library? Carry on typing instead.
        print(f"\n*** JARVIS CAN'T LISTEN, so type instead: {error}\n")

from robot_link import Robot, make_words_match, split_commands


def robot_says(message):
    """Only show problems from the robot (it also sends lots of OKs)."""
    if message.startswith("ERROR"):
        print(f"\n  (robot: {message})")


robot = None
if USE_ROBOT:
    try:
        robot = Robot(on_message=robot_says, host=ROBOT_ADDRESS)
    except Exception as error:   # not plugged in? Carry on without the body.
        print(f"(Robot not connected, continuing without it: {error})")

eyes = None
needs_eyes = lambda question: False
if USE_EYES and ROBOT_ADDRESS:
    try:
        from vision import Eyes, needs_eyes
        eyes = Eyes(ROBOT_ADDRESS)
    except Exception as error:   # carry on without seeing
        print(f"\n*** JARVIS CAN'T SEE: {error}\n")

# The streamer prints each new token the moment it's generated, so you watch it "type".
streamer = TextStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True)

# ---------------------------------------------------------------------------
# 2. THE CONVERSATION
#    The whole chat is kept as a list of messages. Every turn, the ENTIRE conversation is
#    turned into one long piece of text and given to the model. That's how it "remembers":
#    it re-reads everything each time. It has no memory of its own between turns.
# ---------------------------------------------------------------------------
messages = [{"role": "system", "content": SYSTEM_MESSAGE}]

wake_mode = ears is not None and LISTEN_MODE == "wake_word"

if wake_mode:
    ears.calibrate()
    print("\nJarvis is listening. Start with his name, e.g. 'Jarvis, what time is it?'")
    print("Say 'Jarvis, reset' to start over, 'Jarvis, quit' to exit (or press Ctrl+C).")
    if mouth:
        mouth.speak("Online and listening, sir.")
elif ears:
    print("Chatbot ready! Press Enter to TALK, or type a message. ('reset' to start over, 'quit' to exit)")
else:
    print("Chatbot ready! Type a message and press Enter. ('reset' to start over, 'quit' to exit)")
print("-" * 60)

while True:
    if wake_mode:
        # Hands-free: wait for someone to talk, and ignore it unless it starts with "Jarvis"
        try:
            heard = ears.wait_for_speech()
        except KeyboardInterrupt:
            print("\nBye!")
            break
        if not heard:
            continue
        woke, user_text = split_wake_word(heard)
        if not woke:
            print(f"  (heard, no wake word, ignoring: {heard})")
            continue
        if not user_text:
            # Just "Jarvis" on its own: answer, then listen for the actual question
            print("You: Jarvis")
            print("Jarvis: Yes, sir?")
            if mouth:
                mouth.speak("Yes, sir?")
            user_text = ears.wait_for_speech(start_timeout=6)
            if not user_text:
                print("  (no question heard, back to waiting for 'Jarvis')")
                continue
        print(f"\nYou said: {user_text}")
    elif ears:
        user_text = input("\nYou (Enter = talk, or type): ").strip()
        if not user_text:                    # just pressed Enter: listen to the microphone
            user_text = ears.listen()
            if not user_text:
                print("  (I didn't catch that.)")
                continue
            print(f"You said: {user_text}")
    else:
        user_text = input("\nYou: ").strip()

    command = user_text.lower().strip(" .!?")   # so a spoken "Quit." works too
    if command in ("quit", "exit"):
        print("Bye!")
        if robot:
            robot.close()   # stops the motors
        if mouth:
            mouth.speak("Goodbye, sir.")
        break
    if robot and command in ("stop", "halt", "freeze", "stop stop"):
        # Emergency stop: skip the AI completely, so the robot stops instantly
        robot.stop()
        print("Jarvis: Stopping, sir. [STOP]")
        if mouth:
            mouth.speak("Stopping, sir.")
        continue
    if command == "reset":
        messages = [{"role": "system", "content": SYSTEM_MESSAGE}]
        print("(Conversation forgotten.)")
        continue
    if not user_text:
        continue

    question = user_text
    if needs_eyes(user_text):
        # Take a photo and add a note about what's in it, so he can answer from that
        note = eyes.look() if eyes else "(Camera: not working)"
        print(f"   {note}")
        question = f"{user_text}\n{note}"
    messages.append({"role": "user", "content": question})

    # The "chat template" turns the list of messages into the exact text format the model
    # was trained on, with special markers for who is speaking. Something like:
    #   <|im_start|>system\nYou are a friendly...<|im_end|>
    #   <|im_start|>user\nHi!<|im_end|>
    #   <|im_start|>assistant\n          <- the model continues from here
    prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(prompt, return_tensors="pt").to(device)

    print(f"{BOT_NAME}: ", end="", flush=True)
    start = time.time()
    with torch.no_grad():
        output = model.generate(
            **inputs,
            max_new_tokens=512,    # the longest answer allowed (in tokens)
            do_sample=True,        # pick randomly by probability, like your tiny GPT did
            temperature=0.3,       # low, so he follows commands reliably. Lower = safer, more predictable; higher = more creative
            top_p=0.9,             # ignore the least likely 10% of tokens (avoids nonsense)
            streamer=streamer,
            pad_token_id=tokenizer.eos_token_id,
        )
    seconds = time.time() - start

    # Keep only the NEW tokens (the answer), turn them back into text, and remember them.
    new_tokens = output[0][inputs["input_ids"].shape[1]:]
    reply = tokenizer.decode(new_tokens, skip_special_tokens=True)

    print(f"   [{len(new_tokens)} tokens in {seconds:.1f}s = {len(new_tokens) / seconds:.0f} tokens/sec]")

    # Pull out robot commands like [FORWARD 2]: the robot does them, the mouth skips them.
    first_words, first_commands = split_commands(reply)
    spoken, robot_commands = make_words_match(user_text, first_words, first_commands)
    if (spoken, robot_commands) != (first_words, first_commands):
        # He said he couldn't do it but added commands anyway, so we fixed the reply.
        reply = " ".join([spoken] + [f"[{c}]" for c in robot_commands])
        print(f"   (corrected: {reply})")
    messages.append({"role": "assistant", "content": reply})   # remember it for next time
    if robot_commands:
        if robot:
            print(f"   [robot: {' -> '.join(robot_commands)}]")
            robot.run(robot_commands)   # runs in the background, so he talks WHILE moving
        else:
            print("   (robot not connected, so the commands were skipped)")

    if mouth and spoken:
        mouth.speak(spoken)   # say the answer out loud
