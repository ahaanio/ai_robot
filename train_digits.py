"""
Your first AI: a neural network that learns to read handwritten digits (0-9).

The dataset (MNIST) is 60,000 small 28x28-pixel pictures of handwritten digits,
each labelled with the right answer. We show them to the network, it guesses,
we measure how wrong it was, and nudge its weights to be less wrong. Repeat.

Run it with:   python train_digits.py
"""

import torch
from torch import nn
from torchvision import datasets, transforms
torch.manual_seed(2)

# ---------------------------------------------------------------------------
# 1. Pick the device: your RTX 5060 GPU if PyTorch can see it, else the CPU.
# ---------------------------------------------------------------------------
device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Training on: {torch.cuda.get_device_name(0) if device == 'cuda' else 'CPU'}")

# ---------------------------------------------------------------------------
# 2. Load the data. torchvision downloads MNIST (~12 MB) into ./data the first time.
#    ToTensor turns each picture into a grid of numbers between 0 (black) and 1 (white).
# ---------------------------------------------------------------------------
to_numbers = transforms.ToTensor()
train_data = datasets.MNIST("data", train=True, download=True, transform=to_numbers)
test_data = datasets.MNIST("data", train=False, download=True, transform=to_numbers)

# A DataLoader hands the pictures over in "batches" of 64 at a time, shuffled.
train_loader = torch.utils.data.DataLoader(train_data, batch_size=64, shuffle=True)
test_loader = torch.utils.data.DataLoader(test_data, batch_size=1000)

# ---------------------------------------------------------------------------
# 3. Build the model. Each picture is 28*28 = 784 numbers in, 10 scores out
#    (one score per digit; the highest score is the network's guess).
#    nn.Linear = a layer of weights.  nn.ReLU = a simple "bend" that lets the
#    network learn curvy, non-straight-line patterns.
# ---------------------------------------------------------------------------
model = nn.Sequential(
    nn.Conv2d(1, 32, kernel_size=3, padding=1),
    nn.ReLU(),
    nn.MaxPool2d(2),
    nn.Conv2d(32, 64, kernel_size=3, padding=1),
    nn.ReLU(),
    nn.MaxPool2d(2),
    nn.Flatten(),
    nn.Linear(64 * 7 * 7, 128),
    nn.ReLU(),
    nn.Linear(128, 10),
).to(device)

n_weights = sum(p.numel() for p in model.parameters())
print(f"The model has {n_weights:,} weights to learn.\n")

# ---------------------------------------------------------------------------
# 4. The loss function measures "how wrong" a guess is.
#    The optimizer is the thing that nudges the weights to reduce the loss.
#    lr (learning rate) = how big each nudge is.
# ---------------------------------------------------------------------------
loss_fn = nn.CrossEntropyLoss()
optimizer = torch.optim.Adam(model.parameters(), lr=0.001)


def test_accuracy():
    """Score the model on 10,000 pictures it has NEVER seen during training."""
    model.eval()
    correct = 0
    with torch.no_grad():  # no learning here, just checking
        for images, labels in test_loader:
            images, labels = images.to(device), labels.to(device)
            guesses = model(images).argmax(dim=1)
            correct += (guesses == labels).sum().item()
    model.train()
    return 100 * correct / len(test_data)


print(f"Accuracy BEFORE training: {test_accuracy():.1f}%  (random guessing = ~10%)\n")

# ---------------------------------------------------------------------------
# 5. THE TRAINING LOOP: this is what "training an AI" means.
#    One "epoch" = one pass through all 60,000 training pictures.
# ---------------------------------------------------------------------------
for epoch in range(1, 4):
    for step, (images, labels) in enumerate(train_loader):
        images, labels = images.to(device), labels.to(device)

        guesses = model(images)            # a) the model makes its guesses
        loss = loss_fn(guesses, labels)    # b) measure how wrong they were

        optimizer.zero_grad()              # c) clear old nudge directions
        loss.backward()                    # d) backpropagation: work out which way
                                           #    to nudge every weight
        optimizer.step()                   # e) nudge the weights

        if step % 300 == 0:
            print(f"  epoch {epoch}  step {step:4d}  loss {loss.item():.3f}")

    print(f"Epoch {epoch} done -> test accuracy: {test_accuracy():.1f}%\n")

# ---------------------------------------------------------------------------
# 6. Try it out on a few test pictures, and save the trained weights.
# ---------------------------------------------------------------------------
images, labels = next(iter(test_loader))
guesses = model(images[:10].to(device)).argmax(dim=1).cpu()
print("Real digits:   ", labels[:10].tolist())
print("Model guessed: ", guesses.tolist())

torch.save(model.state_dict(), "digits_model.pt")
print("\nSaved the trained model to digits_model.pt")
