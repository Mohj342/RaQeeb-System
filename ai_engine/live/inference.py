"""Detection + dual-head reading for the live pipeline.

Preprocessing and decoding are IDENTICAL to training
(train_crnn_english_v2_full_data.py / train_crnn_arabic.py) and to the
measured live demo (tools/live_demo/raqeeb_live_demo.py): grayscale,
height-32 resize, left-aligned zero padding to 160, greedy CTC.

Confidence = mean max-softmax over non-blank time steps - the same
uncalibrated proxy the live demo used, so numbers stay comparable. It is
NOT a probability; the thresholds that use it must be set by measurement.
"""
from __future__ import annotations

import hashlib
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
import torch

AI_ENGINE = Path(__file__).resolve().parents[1]
ROOT = AI_ENGINE.parent
if str(AI_ENGINE) not in sys.path:
    sys.path.insert(0, str(AI_ENGINE))

from crnn_model_v2 import CRNNv2, IMG_HEIGHT, IMG_WIDTH  # noqa: E402
from crnn_model_v2 import IDX_TO_CHAR as EN_IDX  # noqa: E402
from crnn_model_arabic import CRNNArabic  # noqa: E402
from crnn_model_arabic import IDX_TO_CHAR as AR_IDX  # noqa: E402

BLANK = 0

DEFAULT_YOLO = ROOT / "runs" / "detect" / "runs" / "train" / "plates_yolov8n_gpu" / "weights" / "best.pt"
DEFAULT_EN = ROOT / "outputs" / "crnn_english_v2_full_data" / "best_model.pt"
DEFAULT_AR = ROOT / "outputs" / "crnn_arabic" / "best_model.pt"


def preprocess(img_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    scale = IMG_HEIGHT / h
    new_w = min(IMG_WIDTH, max(1, int(w * scale)))
    resized = cv2.resize(gray, (new_w, IMG_HEIGHT))
    canvas = np.zeros((IMG_HEIGHT, IMG_WIDTH), dtype=np.uint8)
    canvas[:, :new_w] = resized
    return canvas.astype(np.float32) / 255.0


@dataclass
class HeadOut:
    text: str
    confidence: float
    char_steps: list[int]   # CTC time step (0..39) where each emitted digit starts


def decode_with_confidence(logits: torch.Tensor, idx_to_char: dict) -> list[HeadOut]:
    """Greedy CTC decode for a batch (B, T, C), plus confidence and the time
    step of each emitted character (evidence for the open governorate/plate
    split question - stored with every read so it can be measured later)."""
    probs = logits.softmax(-1)
    maxp, idx = probs.max(-1)                     # (B, T)
    out = []
    for b in range(idx.shape[0]):
        seq = idx[b].tolist()
        chars, steps = [], []
        prev = None
        for t, k in enumerate(seq):
            if k != prev and k != BLANK:
                chars.append(idx_to_char[k])
                steps.append(t)
            prev = k
        keep = idx[b] != BLANK
        conf = float(maxp[b][keep].mean()) if bool(keep.any()) else 0.0
        out.append(HeadOut("".join(chars), round(conf, 4), steps))
    return out


def file_tag(path: Path) -> str:
    """Model version tag (AD-8.4): run folder name + first 8 hex of SHA-256."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    name = path.parent.parent.name if path.parent.name == "weights" else path.parent.name
    return f"{name}:{h.hexdigest()[:8]}"


class PlateDetector:
    def __init__(self, weights: Path, device: str, conf: float = 0.25, imgsz: int = 640):
        from ultralytics import YOLO  # late import: --help works without it
        self.model = YOLO(str(weights))
        self.device, self.conf, self.imgsz = device, conf, imgsz
        self.tag = file_tag(weights)

    def detect(self, frame: np.ndarray) -> list[tuple[int, int, int, int, float]]:
        r = self.model.predict(frame, conf=self.conf, imgsz=self.imgsz, device=self.device, verbose=False)[0]
        h, w = frame.shape[:2]
        out = []
        for i in range(len(r.boxes)):
            x1, y1, x2, y2 = r.boxes.xyxy[i].cpu().numpy().astype(int)
            x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
            if x2 > x1 and y2 > y1:
                out.append((int(x1), int(y1), int(x2), int(y2), float(r.boxes.conf[i])))
        return out


class DualReader:
    """Two FULLY independent CRNNs (AD-3.2) - separate weights, separate trunks."""

    def __init__(self, en_weights: Path, ar_weights: Path, device: str):
        self.device = device
        self.en = self._load(CRNNv2, en_weights)
        self.ar = self._load(CRNNArabic, ar_weights)
        self.en_tag = file_tag(en_weights)
        self.ar_tag = file_tag(ar_weights)

    def _load(self, cls, weights: Path):
        m = cls().to(self.device)
        m.load_state_dict(torch.load(str(weights), map_location=self.device))
        m.eval()
        return m

    @torch.no_grad()
    def read(self, crops: list[np.ndarray]) -> list[tuple[HeadOut, HeadOut]]:
        if not crops:
            return []
        x = torch.from_numpy(np.stack([preprocess(c) for c in crops])).unsqueeze(1).to(self.device)
        en = decode_with_confidence(self.en(x), EN_IDX)
        ar = decode_with_confidence(self.ar(x), AR_IDX)
        return list(zip(en, ar))


def check_weights(*paths: Path) -> list[Path]:
    return [p for p in paths if not Path(p).exists()]
