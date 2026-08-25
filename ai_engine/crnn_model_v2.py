"""CRNN v2 - architectural tweaks over crnn_model.py to try to improve on
the weak baseline (7.3% exact-match after 100 epochs on the same 1011-image
dataset). Kept as a separate module (not editing crnn_model.py in place) so
the original baseline stays reproducible for comparison.

Changes vs v1:
  - 2-layer BiLSTM instead of 1 (more sequence modeling capacity)
  - larger hidden size (192 vs 128)
  - dropout inside the LSTM stack + a Dropout2d after the CNN, since the
    v1 loss was still falling at epoch 100 (not clearly overfitting yet),
    but a small 860-image train set benefits from some regularization
    once capacity increases
"""
import torch
import torch.nn as nn

BLANK_IDX = 0
DIGITS = "0123456789"
CHAR_TO_IDX = {c: i + 1 for i, c in enumerate(DIGITS)}
IDX_TO_CHAR = {i + 1: c for i, c in enumerate(DIGITS)}
NUM_CLASSES = len(DIGITS) + 1

IMG_HEIGHT = 32
IMG_WIDTH = 160


class CRNNv2(nn.Module):
    def __init__(self, num_classes=NUM_CLASSES, rnn_hidden=192, rnn_layers=2, dropout=0.2):
        super().__init__()
        self.cnn = nn.Sequential(
            nn.Conv2d(1, 32, 3, padding=1), nn.BatchNorm2d(32), nn.ReLU(),
            nn.MaxPool2d(2, 2),

            nn.Conv2d(32, 64, 3, padding=1), nn.BatchNorm2d(64), nn.ReLU(),
            nn.MaxPool2d(2, 2),

            nn.Conv2d(64, 128, 3, padding=1), nn.BatchNorm2d(128), nn.ReLU(),
            nn.Conv2d(128, 128, 3, padding=1), nn.BatchNorm2d(128), nn.ReLU(),
            nn.MaxPool2d((2, 1), (2, 1)),

            nn.Conv2d(128, 256, 3, padding=1), nn.BatchNorm2d(256), nn.ReLU(),
            nn.MaxPool2d((2, 1), (2, 1)),

            nn.Conv2d(256, 256, (2, 3), padding=(0, 1)), nn.BatchNorm2d(256), nn.ReLU(),
            nn.Dropout2d(0.2),
        )
        self.rnn = nn.LSTM(
            256, rnn_hidden, num_layers=rnn_layers, bidirectional=True,
            batch_first=True, dropout=dropout if rnn_layers > 1 else 0.0,
        )
        self.fc = nn.Linear(rnn_hidden * 2, num_classes)

    def forward(self, x):
        feats = self.cnn(x)
        feats = feats.squeeze(2)
        feats = feats.permute(0, 2, 1)
        rnn_out, _ = self.rnn(feats)
        logits = self.fc(rnn_out)
        return logits


def encode_label(text: str) -> list[int]:
    return [CHAR_TO_IDX[c] for c in text]


def decode_greedy(logits: torch.Tensor) -> list[str]:
    pred_idx = logits.argmax(dim=2)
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
