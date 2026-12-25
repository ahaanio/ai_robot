"""
STEP 2 of fine-tuning: train the ready-made chatbot model to become Jarvis.

We use LoRA: the model's 1.5 billion original weights are FROZEN (never change), and we add
small extra "adapter" weights (about 1% as many) that we DO train. That fits in 8 GB of VRAM.

The training loop is the SAME 5 steps as your digit model and tiny GPT:
    guess -> measure loss -> zero_grad -> backward -> step

Setup (once):  pip install peft
Run it with:   python finetune.py        (needs jarvis_data.jsonl from make_data.py)
It creates:    a folder called jarvis_lora  (your trained adapters, only a few tens of MB)
"""

import json
import random
import time

import torch
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer

MODEL_NAME = "Qwen/Qwen2.5-1.5B-Instruct"
DATA_FILE = "jarvis_data.jsonl"
SAVE_FOLDER = "jarvis_lora"

# IMPORTANT: this is the SAME plain system message chatbot.py uses. There is no "be Jarvis"
# instruction here. So after training, any Jarvis behaviour comes from the weights, not the prompt.
SYSTEM_MESSAGE = "You are a friendly, helpful assistant. Keep your answers short and clear."

# Questions that are NOT in the training data. If the model answers these like Jarvis
# too, it has truly learned the style (not just memorized the training answers).
TEST_QUESTIONS = ["Tell me about yourself.", "How do volcanoes work?", "I'm hungry, any ideas?",
                  "Turn around and come back."]

epochs = 4             # the MAXIMUM; the script keeps whichever epoch scores best on unseen data
learning_rate = 2e-4
validation_share = 0.1  # keep 10% of the examples aside as an "exam" the model never trains on

random.seed(1)
torch.manual_seed(1)
device = "cuda" if torch.cuda.is_available() else "cpu"

# ---------------------------------------------------------------------------
# 1. LOAD THE READY-MADE MODEL (exactly like chatbot.py)
# ---------------------------------------------------------------------------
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

# ---------------------------------------------------------------------------
# 2. PREPARE THE DATA
#    Each example becomes: [system message + question + answer] as one list of token IDs.
#    The "labels" are the correct next tokens, like y in your tiny GPT. But we only want
#    the model to learn to write the ANSWER, not the question. So the question part of
#    the labels is set to -100, which means "ignore this position when measuring loss".
# ---------------------------------------------------------------------------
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

# Split off a VALIDATION set, just like the MNIST test set and the tiny GPT's "unseen text".
# If the loss on these keeps falling, the model is learning the style. If it starts RISING
# while the training loss keeps falling, the model has started memorizing.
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

# ---------------------------------------------------------------------------
# 3. ADD LoRA ADAPTERS
#    target_modules = which layers inside each of the 28 Transformer blocks get an adapter.
#    q/k/v/o_proj are the ATTENTION layers (Query, Key, Value, Output - like your tiny GPT!).
#    gate/up/down_proj are the "think" (feed-forward) layers.
#    r = how big each adapter is (bigger = can learn more, but uses more memory).
# ---------------------------------------------------------------------------
lora_config = LoraConfig(
    r=16,
    lora_alpha=32,          # how strongly the adapters affect the output
    lora_dropout=0.0,       # no dropout, so we never need model.train() (see the note above the loop)
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
    task_type="CAUSAL_LM",
)
model = get_peft_model(model, lora_config)   # freezes the original weights, adds adapters

trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
total = sum(p.numel() for p in model.parameters())
print(f"Total weights: {total:,}")
print(f"Weights we will train: {trainable:,}  ({100 * trainable / total:.2f}% of the model)\n")

# The optimizer only gets the adapter weights, so only they will change.
optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=learning_rate)

# ---------------------------------------------------------------------------
# 4. TRAINING LOOP: the same 5 steps you already know!
# ---------------------------------------------------------------------------
# NOTE: there's no model.train() here, unlike the digit model. On Windows, newer versions of
# transformers make model.train() load optional speed-up code that needs "triton", which
# doesn't support Windows, so it crashes. We don't need it anyway: train()/eval() only switch
# Dropout on/off, and this model uses no Dropout. Gradients and backward() work the same.
start_time = time.time()
step = 0

best_val = validation_loss()
best_epoch = 0
best_weights = None
print(f"Before training: unseen-data loss {best_val:.3f}\n")

for epoch in range(1, epochs + 1):
    random.shuffle(train_examples)
    epoch_loss = 0.0
    for input_ids, labels in train_examples:
        input_ids, labels = input_ids.to(device), labels.to(device)

        # a) + b) guess and measure loss. Passing labels makes the model calculate the
        #    next-token loss itself (it shifts them by one, exactly like x and y in your tiny GPT).
        loss = model(input_ids=input_ids, labels=labels).loss
        optimizer.zero_grad()   # c) clear old nudges
        loss.backward()         # d) backpropagation (only adapters get gradients)
        optimizer.step()        # e) nudge the adapter weights

        epoch_loss += loss.item()
        step += 1
        if step % 25 == 0:
            print(f"  epoch {epoch}  step {step:4d}  loss {loss.item():.3f}")

    minutes = (time.time() - start_time) / 60
    val = validation_loss()
    print(f"Epoch {epoch} done -> training loss {epoch_loss / len(train_examples):.3f} | "
          f"unseen-data loss {val:.3f}  ({minutes:.1f} min)")

    if val < best_val:
        # Best so far on unseen data: remember a copy of the adapter weights.
        best_val, best_epoch = val, epoch
        best_weights = {n: p.detach().clone() for n, p in model.named_parameters() if p.requires_grad}
        print("   -> best so far, keeping this version\n")
    else:
        print("   -> worse on unseen data: the model is starting to MEMORIZE. Stopping here.\n")
        break

# Put back the best version's weights (if a later epoch was worse)
if best_weights is not None:
    for n, p in model.named_parameters():
        if n in best_weights:
            p.data.copy_(best_weights[n])
    print(f"Using the version from epoch {best_epoch} (unseen-data loss {best_val:.3f})\n")

# ---------------------------------------------------------------------------
# 5. COMPARE AND SAVE
# ---------------------------------------------------------------------------
print("=" * 60)
print("AFTER FINE-TUNING  (same questions, same plain system message)")
print("=" * 60)
for q in TEST_QUESTIONS:
    print(f"Q: {q}\nA: {ask(q)}\n")

model.save_pretrained(SAVE_FOLDER)   # saves ONLY the small adapter weights
print(f"Saved your LoRA adapters to the folder: {SAVE_FOLDER}")
