"""Train the CRNN English (Western-digit) recognition head.

First step of the agreed CRNN build order (docs/decisions.md): English head
alone first, Arabic head added later, then dual cross-verification on top.

Ground truth: outputs/labeling_1000/labels.json entries with status=="labeled"
give (governorate, plate_number) as Western-digit strings already (the
labeling tool only accepts/stores 0-9). Training target = governorate +
plate_number concatenated with no separator - the crop shows the whole plate
(both numeral systems, no literal hyphen glyph), matching the same
"no invented separator" decision made for the earlier PaddleX data prep.

Validation set is picked ONCE and persisted to
outputs/crnn_english/val_split.json. Every future training round (as new
labeled batches arrive from ongoing labeling sessions) reads this file first:
any filename already listed stays in val forever; every new filename goes to
train. This keeps val fixed across rounds so accuracy is comparable over
time, per the user's explicit requirement - never re-drawn at random.

Usage:
    python ai_engine/train_crnn_english.py --epochs 100
"""
import argparse
import json
import random
from datetime import datetime, timezone
from pathlib import Path

import albumentations as A
import cv2
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader

from crnn_model import CRNN, encode_label, decode_greedy, IMG_HEIGHT, IMG_WIDTH, BLANK_IDX

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
LABELS_PATH = ROOT / "outputs" / "labeling_1000" / "labels.json"
CROP_DIRS = [
    ROOT / "outputs" / "ocr_eval" / "crops",
    ROOT / "outputs" / "ocr_eval" / "crops_batch2",
    ROOT / "outputs" / "labeling_1000" / "crops_new",
    ROOT / "outputs" / "labeling_1000" / "crops_new_colleague",
    ROOT / "outputs" / "pilot_labeling" / "crops",
]
OUT_DIR = ROOT / "outputs" / "crnn_english"
VAL_SPLIT_PATH = OUT_DIR / "val_split.json"
VAL_RATIO = 0.15
SEED = 42


def find_crop(filename):
    for d in CROP_DIRS:
        p = d / filename
        if p.exists():
            return p
    return None


def load_dataset_index():
    with open(LABELS_PATH, encoding="utf-8") as f:
        labels = json.load(f)
    items = []
    for fn, rec in labels.items():
        if rec.get("status") != "labeled":
            continue
        gov = rec.get("governorate") or ""
        plate = rec.get("plate_number") or ""
        target = gov + plate
        if not target or not target.isdigit():
            continue
        crop_path = find_crop(fn)
        if crop_path is None:
            continue
        items.append((fn, str(crop_path), target))
    return items


def get_or_create_val_split(all_filenames):
    """Fixed validation set, persisted across training rounds."""
    if VAL_SPLIT_PATH.exists():
        with open(VAL_SPLIT_PATH, encoding="utf-8") as f:
            val_data = json.load(f)
        val_names = set(val_data["val_filenames"])
        new_names = [f for f in all_filenames if f not in val_names]
        print(f"reusing existing val split ({len(val_names)} images, created {val_data['created']})")
        if new_names:
            print(f"{len(new_names)} new images since last split - all go to train, val stays fixed")
        return val_names

    random.seed(SEED)
    shuffled = list(all_filenames)
    random.shuffle(shuffled)
    n_val = max(1, int(len(shuffled) * VAL_RATIO))
    val_names = set(shuffled[:n_val])

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(VAL_SPLIT_PATH, "w", encoding="utf-8") as f:
        json.dump({
            "val_filenames": sorted(val_names),
            "created": datetime.now(timezone.utc).isoformat(),
            "seed": SEED,
            "val_ratio": VAL_RATIO,
            "note": "Fixed validation set - do not regenerate. New training rounds add only to train.",
        }, f, ensure_ascii=False, indent=2)
    print(f"created NEW val split ({len(val_names)} images) -> {VAL_SPLIT_PATH}")
    return val_names


def build_augmenter():
    return A.Compose([
        A.Rotate(limit=5, border_mode=cv2.BORDER_REPLICATE, p=0.7),
        A.RandomBrightnessContrast(brightness_limit=0.25, contrast_limit=0.25, p=0.8),
        A.GaussianBlur(blur_limit=(3, 5), p=0.3),
    ])


def preprocess(img_bgr):
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    scale = IMG_HEIGHT / h
    new_w = min(IMG_WIDTH, max(1, int(w * scale)))
    resized = cv2.resize(gray, (new_w, IMG_HEIGHT))
    canvas = np.zeros((IMG_HEIGHT, IMG_WIDTH), dtype=np.uint8)
    canvas[:, :new_w] = resized
    return canvas.astype(np.float32) / 255.0


class PlateDataset(Dataset):
    def __init__(self, items, augment=False):
        self.items = items
        self.augment = augment
        self.augmenter = build_augmenter() if augment else None

    def __len__(self):
        return len(self.items)

    def __getitem__(self, idx):
        fn, crop_path, target = self.items[idx]
        img = cv2.imread(crop_path)
        if self.augment:
            img = self.augmenter(image=img)["image"]
        img = preprocess(img)
        img_t = torch.from_numpy(img).unsqueeze(0)  # (1, H, W)
        label = torch.tensor(encode_label(target), dtype=torch.long)
        return img_t, label, target


def collate_fn(batch):
    imgs = torch.stack([b[0] for b in batch])
    labels = [b[1] for b in batch]
    targets_text = [b[2] for b in batch]
    label_lengths = torch.tensor([len(l) for l in labels], dtype=torch.long)
    labels_concat = torch.cat(labels)
    return imgs, labels_concat, label_lengths, targets_text


def evaluate(model, loader, device):
    model.eval()
    n_exact = 0
    n_total = 0
    total_edit_ratio = 0.0
    with torch.no_grad():
        for imgs, _, _, targets_text in loader:
            imgs = imgs.to(device)
            logits = model(imgs)
            preds = decode_greedy(logits.cpu())
            for pred, gt in zip(preds, targets_text):
                n_total += 1
                if pred == gt:
                    n_exact += 1
                total_edit_ratio += levenshtein_ratio(pred, gt)
    return n_exact / max(n_total, 1), total_edit_ratio / max(n_total, 1)


def levenshtein_ratio(a, b):
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if la == 0 or lb == 0:
        return 0.0
    dp = list(range(lb + 1))
    for i in range(1, la + 1):
        prev = dp[0]
        dp[0] = i
        for j in range(1, lb + 1):
            tmp = dp[j]
            dp[j] = prev if a[i - 1] == b[j - 1] else 1 + min(prev, dp[j], dp[j - 1])
            prev = tmp
    dist = dp[lb]
    return 1 - dist / max(la, lb)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=100)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    items = load_dataset_index()
    print(f"total labeled+resolvable items: {len(items)}")

    all_filenames = [it[0] for it in items]
    val_names = get_or_create_val_split(all_filenames)

    train_items = [it for it in items if it[0] not in val_names]
    val_items = [it for it in items if it[0] in val_names]
    print(f"train: {len(train_items)}, val: {len(val_items)}")

    train_ds = PlateDataset(train_items, augment=True)
    val_ds = PlateDataset(val_items, augment=False)
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, collate_fn=collate_fn)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, collate_fn=collate_fn)

    device = torch.device(args.device)
    model = CRNN().to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    ctc_loss = nn.CTCLoss(blank=BLANK_IDX, zero_infinity=True)

    log_rows = ["epoch,train_loss,val_exact_match,val_levenshtein"]
    best_exact = -1.0

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        for imgs, labels_concat, label_lengths, _ in train_loader:
            imgs = imgs.to(device)
            labels_concat = labels_concat.to(device)
            optimizer.zero_grad()
            logits = model(imgs)  # (B, T, C)
            log_probs = logits.log_softmax(2).permute(1, 0, 2)  # (T, B, C) for CTCLoss
            T = log_probs.size(0)
            input_lengths = torch.full((imgs.size(0),), T, dtype=torch.long)
            loss = ctc_loss(log_probs, labels_concat, input_lengths, label_lengths)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * imgs.size(0)

        avg_loss = total_loss / max(len(train_ds), 1)
        val_exact, val_lev = evaluate(model, val_loader, device)
        log_rows.append(f"{epoch},{avg_loss:.4f},{val_exact:.4f},{val_lev:.4f}")
        print(f"epoch {epoch}/{args.epochs}  train_loss={avg_loss:.4f}  val_exact={val_exact:.3f}  val_lev={val_lev:.3f}")

        if val_exact > best_exact:
            best_exact = val_exact
            torch.save(model.state_dict(), OUT_DIR / "best_model.pt")

    torch.save(model.state_dict(), OUT_DIR / "last_model.pt")
    (OUT_DIR / "training_log.csv").write_text("\n".join(log_rows), encoding="utf-8")
    print(f"\nbest val exact-match accuracy: {best_exact:.3f}")
    print(f"saved: {OUT_DIR / 'best_model.pt'}, {OUT_DIR / 'last_model.pt'}, {OUT_DIR / 'training_log.csv'}")


if __name__ == "__main__":
    main()
