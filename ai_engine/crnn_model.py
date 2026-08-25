"""Small CRNN for digit-string recognition (CTC).

CNN backbone reduces the crop's height to 1 while keeping width as a time
sequence, a BiLSTM refines that sequence, and a linear layer produces
per-timestep logits over the vocabulary (digits 0-9 + CTC blank).

Kept intentionally small: the task is 10 classes and short sequences
(1-6 digits), not general-purpose text recognition.
"""
import torch
import torch.nn as nn

# CTC vocabulary: index 0 is the blank symbol required by CTCLoss.
BLANK_IDX = 0
DIGITS = "0123456789"
CHAR_TO_IDX = {c: i + 1 for i, c in enumerate(DIGITS)}  # 1..10
IDX_TO_CHAR = {i + 1: c for i, c in enumerate(DIGITS)}
NUM_CLASSES = len(DIGITS) + 1  # + blank

IMG_HEIGHT = 32
IMG_WIDTH = 160


class CRNN(nn.Module):
    def __init__(self, num_classes=NUM_CLASSES, rnn_hidden=128):
        super().__init__()
        self.cnn = nn.Sequential(
            nn.Conv2d(1, 32, 3, padding=1), nn.BatchNorm2d(32), nn.ReLU(),
            nn.MaxPool2d(2, 2),  # H/2, W/2

            nn.Conv2d(32, 64, 3, padding=1), nn.BatchNorm2d(64), nn.ReLU(),
            nn.MaxPool2d(2, 2),  # H/4, W/4

            nn.Conv2d(64, 128, 3, padding=1), nn.BatchNorm2d(128), nn.ReLU(),
            nn.Conv2d(128, 128, 3, padding=1), nn.BatchNorm2d(128), nn.ReLU(),
            nn.MaxPool2d((2, 1), (2, 1)),  # H/8, W/4

            nn.Conv2d(128, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(),
            nn.MaxPool2d((2, 1), (2, 1)),  # H/16 -> 2, W/4

            nn.Conv2d(256, 256, (2, 3), padding=(0, 1)), nn.BatchNorm2d(256), nn.ReLU(),
            # H -> 1, W/4
        )
        self.rnn = nn.LSTM(256, rnn_hidden, bidirectional=True, batch_first=True)
        self.fc = nn.Linear(rnn_hidden * 2, num_classes)

    def forward(self, x):
        # x: (B, 1, IMG_HEIGHT, IMG_WIDTH)
        feats = self.cnn(x)  # (B, C, 1, W')
        feats = feats.squeeze(2)  # (B, C, W')
        feats = feats.permute(0, 2, 1)  # (B, W', C) - time-major sequence
        rnn_out, _ = self.rnn(feats)  # (B, W', 2*hidden)
        logits = self.fc(rnn_out)  # (B, W', num_classes)
        return logits  # raw logits; caller applies log_softmax for CTC


def encode_label(text: str) -> list[int]:
    return [CHAR_TO_IDX[c] for c in text]


def decode_greedy(logits: torch.Tensor) -> list[str]:
    """CTC greedy decode. logits: (B, T, num_classes) -> list of predicted strings."""
    pred_idx = logits.argmax(dim=2)  # (B, T)
    results = []
    for seq in pred_idx.tolist():
        chars = []
        prev = None
        for idx in seq:
            if idx != prev and idx != BLANK_IDX:
                chars.append(IDX_TO_CHAR[idx])
            prev = idx
        results.append("".join(chars))
    return results
