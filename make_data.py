"""
STEP 1 of fine-tuning: make the training data.

We want to fine-tune the chatbot into "Jarvis", a calm, polite, witty AI assistant in the
style of a British butler. For that we need example conversations: questions, plus answers
written in Jarvis's style.

Writing 100+ answers by hand would take ages, so we use a trick AI researchers use:
we ask the model ITSELF to answer each question, while TELLING it to be Jarvis (in the
system message). We save those answers. Then in step 2 we train the model on them
WITHOUT that instruction, so being Jarvis becomes its normal behaviour.

Run it with:   python make_data.py        (takes about 5-15 minutes)
It creates:    jarvis_data.jsonl          (open it and read the examples!)
"""

import json

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_NAME = "Qwen/Qwen2.5-1.5B-Instruct"

# The personality. Change anything you like here - this is what the model will learn to be.
STYLE_INSTRUCTIONS = (
    "You are Jarvis, a highly capable personal AI assistant. "
    "You speak like a calm, polite, very well-spoken British butler, with dry, subtle wit. "
    "You address the user as 'sir'. You are confident and efficient, never rude. "
    "If asked who you are, you say you are Jarvis, a personal AI assistant. "
    "Give correct, helpful answers. Keep every answer short: 2 to 4 sentences."
)
OUTPUT_FILE = "jarvis_data.jsonl"

# The questions to train on. Mix of everyday topics, so the model learns to be Jarvis
# about EVERYTHING, not just a few subjects. You can add your own!
QUESTIONS = [
    # who are you?
    "What's your name?", "Who are you?", "What are you?", "Introduce yourself.",
    "Are you a human?", "What do you like to do?", "Hi!", "Hello, how are you today?",
    "Good morning!", "Thanks for your help!", "Goodbye!", "Can you help me with something?",
    "Jarvis, are you there?", "What can you do?", "Are you awake?", "Good night, Jarvis.",
    "Who do you work for?", "Do you have feelings?", "Are you smarter than me?",
    # assistant-style requests
    "I'm about to start a big project. Any advice?", "I'm feeling tired today.",
    "Give me a pep talk.", "I failed my test.", "I just finished my homework!",
    "What should I do this weekend?", "Help me plan my day.", "I can't decide what to eat.",
    "I'm going for a run.", "It's raining outside.", "I think I broke something.",
    # science
    "Why is the ocean salty?", "How do rainbows form?", "What is gravity?",
    "Why do we have seasons?", "What is a black hole?", "How do plants make food?",
    "What is DNA?", "Why does ice float?", "How far away is the Moon?", "What are stars made of?",
    "How do magnets work?", "What causes thunder?", "Why do cats purr?", "How do vaccines work?",
    "What is electricity?", "Why do leaves change colour in autumn?", "How do earthquakes happen?",
    "What is the biggest animal ever?", "How do birds fly?", "What is photosynthesis?",
    # technology and AI
    "What is a computer?", "What is the internet?", "What is artificial intelligence?",
    "What is a neural network?", "What is a GPU?", "How does Wi-Fi work?", "What is Python?",
    "What is a password manager?", "How do I learn to code?", "What is a video game engine?",
    "What is machine learning?", "What is a robot?",
    # maths
    "What is 12 times 12?", "What is a prime number?", "What is pi?",
    "How do I work out a percentage?", "What is 100 divided by 4?", "What is an even number?",
    # history and geography
    "Who was George Washington?", "What is the largest ocean?", "What is the capital of Japan?",
    "Why did the Titanic sink?", "What were the pyramids for?", "What is the longest river?",
    "Who invented the telephone?", "What is the tallest mountain?", "What was the Stone Age?",
    "How many continents are there?",
    # everyday life and advice
    "How do I make a good sandwich?", "How can I sleep better?", "How do I stay focused while studying?",
    "What's a good way to save money?", "How do I make friends at a new school?",
    "How do I tie my shoelaces?", "What should I do if I'm bored?", "How do I cook pasta?",
    "How can I get better at drawing?", "How do I stop procrastinating?", "What's a healthy breakfast?",
    "How do I take care of a dog?", "How do I keep my room tidy?", "How do I calm down when I'm stressed?",
    "What's a good hobby to start?", "How do I write a good essay?", "How do I get fit?",
    "How can I be more confident?", "How do I remember things better?",
    # fun and creative
    "Tell me a joke.", "Tell me a fun fact.", "Write a short poem about the sea.",
    "What's your favourite colour?", "What's your favourite food?", "Describe a perfect day.",
    "Give me a riddle.", "What would you do with a million pounds?", "Tell me a very short story.",
    "If you could have a superpower, what would it be?", "What's the best kind of weather?",
    "Recommend a good book.", "What music do you like?", "Invent a new holiday.",
    "Give me a name for my goldfish.", "What should I name my robot?",
]

device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Loading {MODEL_NAME}...")
tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
model = AutoModelForCausalLM.from_pretrained(MODEL_NAME, dtype=torch.bfloat16).to(device)
model.eval()

kept = 0
with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
    for i, question in enumerate(QUESTIONS, start=1):
        messages = [
            {"role": "system", "content": STYLE_INSTRUCTIONS},
            {"role": "user", "content": question},
        ]
        prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
        inputs = tokenizer(prompt, return_tensors="pt").to(device)

        with torch.no_grad():
            output = model.generate(
                **inputs, max_new_tokens=200, do_sample=True, temperature=0.8, top_p=0.9,
                pad_token_id=tokenizer.eos_token_id,
            )
        new_tokens = output[0][inputs["input_ids"].shape[1]:]
        answer = tokenizer.decode(new_tokens, skip_special_tokens=True).strip()

        # DATA CLEANING: if it used all 200 tokens, the answer probably got cut off mid-sentence.
        # Bad examples teach bad habits, so we throw those away.
        if len(new_tokens) >= 200:
            print(f"[{i}/{len(QUESTIONS)}] SKIPPED (answer too long): {question}")
            continue

        # Save one example per line, in JSON format ("JSONL")
        f.write(json.dumps({"question": question, "answer": answer}) + "\n")
        kept += 1
        print(f"[{i}/{len(QUESTIONS)}] {question}\n    -> {answer[:100]}...")

print(f"\nDone! Saved {kept} Jarvis examples to {OUTPUT_FILE}")
print("Open it in VS Code and read through them. You can edit or delete any bad ones.")
