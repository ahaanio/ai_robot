
import json
import random
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_NAME = "Qwen/Qwen2.5-1.5B-Instruct"
DATA_FILE = "jarvis_data.jsonl"
SAVE_FOLDER = "jarvis_lora"

SYSTEM_MESSAGE = "You are a friendly, helpful assistant. Keep your answers short and clear."

TEST_QUESTIONS = ["Tell me about yourself.", "How do volcanoes work?", "I'm hungry, any ideas?",
                  "Turn around and come back.", "Go left.", "Beep the horn please.",
                  "What can you see right now?\n(Camera: person on the right, 2 cups ahead)"]

epochs = 3
batch_size = 4         
learning_rate = 2e-4   
validation_share = 0.1  

random.seed(1)
torch.manual_seed(1)
device = "cuda" if torch.cuda.is_available() else "cpu"

print(f"Loading {MODEL_NAME}...")
tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
model = AutoModelForCausalLM.from_pretrained(MODEL_NAME, dtype=torch.bfloat16).to(device)


def ask(question):
    """Ask the model one question and return its answer (used for before/after comparison)."""
    messages = [
        {"role": "system", "content": SYSTEM_MESSAGE},
        {"role": "user", "content": question},
    ]
    prompt = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    inputs = tokenizer(prompt, return_tensors="pt").to(device)
    with torch.no_grad():
        # do_sample=False: always pick the most likely token, so before/after is a fair comparison
        output = model.generate(**inputs, max_new_tokens=120, do_sample=False,
                                pad_token_id=tokenizer.eos_token_id)
    return tokenizer.decode(output[0][inputs["input_ids"].shape[1]:], skip_special_tokens=True).strip()


print("\n" + "=" * 60)
print("BEFORE FINE-TUNING")
print("=" * 60)
for q in TEST_QUESTIONS:
    print(f"Q: {q}\nA: {ask(q)}\n")


examples = []
with open(DATA_FILE, encoding="utf-8") as f:
    for line in f:
        item = json.loads(line)
        messages = [
            {"role": "system", "content": SYSTEM_MESSAGE},
            {"role": "user", "content": item["question"]},
            {"role": "assistant", "content": item["answer"]},
        ]
        prompt_text = tokenizer.apply_chat_template(messages[:2], tokenize=False, add_generation_prompt=True)
        full_text = tokenizer.apply_chat_template(messages, tokenize=False)

        prompt_ids = tokenizer(prompt_text)["input_ids"]
        full_ids = tokenizer(full_text)["input_ids"]
        labels = [-100] * len(prompt_ids) + full_ids[len(prompt_ids):]

        examples.append((torch.tensor([full_ids]), torch.tensor([labels])))

print(f"Loaded {len(examples)} training examples from {DATA_FILE}")


random.shuffle(examples)
n_val = max(5, int(len(examples) * validation_share))
val_examples = examples[:n_val]
train_examples = examples[n_val:]
print(f"Training on {len(train_examples)}, keeping {len(val_examples)} aside to check for memorizing")


def validation_loss():
    """Average loss on the examples the model never trains on."""
    total = 0.0
    with torch.no_grad():
        for input_ids, labels in val_examples:
            total += model(input_ids=input_ids.to(device), labels=labels.to(device)).loss.item()
    return total / len(val_examples)

lora_config = LoraConfig(
    r=16,
    lora_alpha=32,          
    lora_dropout=0.0,       
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    task_type="CAUSAL_LM",
)
model = get_peft_model(model, lora_config)   # freezes the original weights, adds adapters

trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
total = sum(p.numel() for p in model.parameters())
print(f"Total weights: {total:,}")
print(f"Weights we will train: {trainable:,}  ({100 * trainable / total:.2f}% of the model)\n")

optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=learning_rate)

start_time = time.time()
step = 0
total_steps = epochs * len(train_examples)


scheduler = torch.optim.lr_scheduler.LambdaLR(
    optimizer, lambda n: max(0.0, 1 - n * batch_size / total_steps))

print(f"Before training: unseen-data loss {validation_loss():.3f}\n")

for epoch in range(1, epochs + 1):
    random.shuffle(train_examples)
    epoch_loss = 0.0
    for input_ids, labels in train_examples:
        input_ids, labels = input_ids.to(device), labels.to(device)

        loss = model(input_ids=input_ids, labels=labels).loss
        (loss / batch_size).backward()   # d) backpropagation (only adapters get gradients)
        epoch_loss += loss.item()
        step += 1
        if step % batch_size == 0 or step == total_steps:
            optimizer.step()        # e) nudge the adapter weights
            scheduler.step()        #    and make the next nudge slightly smaller
            optimizer.zero_grad()   # c) clear old nudges
        if step % 25 == 0:
            print(f"  epoch {epoch}  step {step:4d}  loss {loss.item():.3f}")

    minutes = (time.time() - start_time) / 60
    val = validation_loss()
    print(f"Epoch {epoch} done -> training loss {epoch_loss / len(train_examples):.3f} | "
          f"unseen-data loss {val:.3f}  ({minutes:.1f} min)")

print()

print("=" * 60)
print("AFTER FINE-TUNING  (same questions, same plain system message)")
print("=" * 60)
for q in TEST_QUESTIONS:
    print(f"Q: {q}\nA: {ask(q)}\n")

model.save_pretrained(SAVE_FOLDER)   # saves ONLY the small adapter weights
print(f"Saved your LoRA adapters to the folder: {SAVE_FOLDER}")
