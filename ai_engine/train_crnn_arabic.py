"""Train the Arabic-Indic CRNN head.

AD-3.9 (non-negotiable, confirmed before writing this file): trains on the
EXACT SAME 2423 labeled plates and the EXACT SAME fixed 151-image
val_split.json as the English head's most recent run
(train_crnn_english_v2_full_data.py) - same CROP_DIRS, same LABELS_PATH,
same train/val partition. The only two differences from that script are:
  1. the target string is the Arabic-Indic conversion of the SAME
     governorate+plate_number label (straight digit-for-digit mapping,
     0->0 1->1 ... - no new data, no separate labeling round), and
  2. the model is CRNNArabic (crnn_model_arabic.py) - a separate model
     with its own trunk, not shared weights with the English head, so its
     reading stays genuinely independent (AD-3.2) for real cross-
     verification later.
Everything else (batch size, LR, cosine schedule, augmentation, epoch
count, evaluation) is identical to the English full-data run, so the
comparison between the two heads' accuracy on this run isolates the
SCRIPT's own visual difficulty, not a recipe difference.

Usage:
    python ai_engine/train_crnn_arabic.py --epochs 200
"""
import argparse
import json
from pathlib import Path

import albumentations as A
import cv2
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import Dataset, DataLoader

from crnn_model_arabic import CRNNArabic, encode_label, decode_greedy, IMG_HEIGHT, IMG_WIDTH, BLANK_IDX

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
LABELS_PATH = ROOT / "outputs" / "labeling_1000" / "labels.json"
# identical to train_crnn_english_v2_full_data.py - AD-3.9
CROP_DIRS = [
    ROOT / "outputs" / "ocr_eval" / "crops",
    ROOT / "outputs" / "ocr_eval" / "crops_batch2",
    ROOT / "outputs" / "labeling_1000" / "crops_new",
    ROOT / "outputs" / "labeling_1000" / "crops_new_colleague",
    ROOT / "outputs" / "pilot_labeling" / "crops",
    ROOT / "outputs" / "labeling_1000" / "crops_bulk_2500",
    ROOT / "outputs" / "labeling_1000" / "duplicates_removed_bulk_2500",
]
V1_VAL_SPLIT_PATH = ROOT / "outputs" / "crnn_english" / "val_split.json"
OUT_DIR = ROOT / "outputs" / "crnn_arabic"

WESTERN_TO_ARABIC_INDIC = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")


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
    skipped_unresolved = 0
    for fn, rec in labels.items():
        if rec.get("status") != "labeled":
            continue
        gov = rec.get("governorate") or ""
        plate = rec.get("plate_number") or ""
        western_target = gov + plate
        if not western_target or not western_target.isdigit():
            continue
        crop_path = find_crop(fn)
        if crop_path is None:
            skipped_unresolved += 1
            continue
        # AD-3.9: same ground truth as the English head, just re-expressed
        # in Arabic-Indic digits - not a new/independent label source.
        arabic_target = western_target.translate(WESTERN_TO_ARABIC_INDIC)
        items.append((fn, str(crop_path), arabic_target))
    if skipped_unresolved:
        print(f"WARNING: {skipped_unresolved} labeled items had no resolvable crop file and were skipped")
    return items


def load_fixed_val_split():
    if not V1_VAL_SPLIT_PATH.exists():
        raise FileNotFoundError(f"{V1_VAL_SPLIT_PATH} not found")
    with open(V1_VAL_SPLIT_PATH, encoding="utf-8") as f:
        data = json.load(f)
    print(f"reusing the SAME fixed val split as the English head ({len(data['val_filenames'])} images, created {data['created']})")
    return set(data["val_filenames"])


def build_augmenter():
    return A.Compose([
        A.Rotate(limit=7, border_mode=cv2.BORDER_REPLICATE, p=0.75),
        A.Affine(translate_percent=0.04, scale=(0.92, 1.08), rotate=0, p=0.5),
        A.RandomBrightnessContrast(brightness_limit=0.3, contrast_limit=0.3, p=0.8),
        A.GaussianBlur(blur_limit=(3, 5), p=0.35),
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
        img_t = torch.from_numpy(img).unsqueeze(0)
        label = torch.tensor(encode_label(target), dtype=torch.long)
        return img_t, label, target


def collate_fn(batch):
    imgs = torch.stack([b[0] for b in batch])
    labels = [b[1] for b in batch]
    targets_text = [b[2] for b in batch]
    label_lengths = torch.tensor([len(l) for l in labels], dtype=torch.long)
    labels_concat = torch.cat(labels)
    return imgs, labels_concat, label_lengths, targets_text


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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--epochs", type=int, default=200)
    parser.add_argument("--batch-size", type=int, default=32)
    parser.add_argument("--lr", type=float, default=1e-3)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    items = load_dataset_index()
    print(f"total labeled+resolvable items: {len(items)}")

    val_names = load_fixed_val_split()
    train_items = [it for it in items if it[0] not in val_names]
    val_items = [it for it in items if it[0] in val_names]
    print(f"train: {len(train_items)}, val: {len(val_items)}")

    train_ds = PlateDataset(train_items, augment=True)
    val_ds = PlateDataset(val_items, augment=False)
    train_loader = DataLoader(train_ds, batch_size=args.batch_size, shuffle=True, collate_fn=collate_fn)
    val_loader = DataLoader(val_ds, batch_size=args.batch_size, shuffle=False, collate_fn=collate_fn)

    device = torch.device(args.device)
    model = CRNNArabic().to(device)
    optimizer = torch.optim.Adam(model.parameters(), lr=args.lr)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=args.epochs)
    ctc_loss = nn.CTCLoss(blank=BLANK_IDX, zero_infinity=True)

    log_rows = ["epoch,train_loss,lr,val_exact_match,val_levenshtein"]
    best_exact = -1.0
    best_epoch = -1

    for epoch in range(1, args.epochs + 1):
        model.train()
        total_loss = 0.0
        for imgs, labels_concat, label_lengths, _ in train_loader:
            imgs = imgs.to(device)
            labels_concat = labels_concat.to(device)
            optimizer.zero_grad()
            logits = model(imgs)
            log_probs = logits.log_softmax(2).permute(1, 0, 2)
            T = log_probs.size(0)
            input_lengths = torch.full((imgs.size(0),), T, dtype=torch.long)
            loss = ctc_loss(log_probs, labels_concat, input_lengths, label_lengths)
            loss.backward()
            optimizer.step()
            total_loss += loss.item() * imgs.size(0)

        scheduler.step()
        avg_loss = total_loss / max(len(train_ds), 1)
        current_lr = optimizer.param_groups[0]["lr"]
        val_exact, val_lev = evaluate(model, val_loader, device)
        log_rows.append(f"{epoch},{avg_loss:.4f},{current_lr:.6f},{val_exact:.4f},{val_lev:.4f}")
        print(f"epoch {epoch}/{args.epochs}  train_loss={avg_loss:.4f}  lr={current_lr:.6f}  val_exact={val_exact:.3f}  val_lev={val_lev:.3f}")

        if val_exact > best_exact:
            best_exact = val_exact
            best_epoch = epoch
            torch.save(model.state_dict(), OUT_DIR / "best_model.pt")

    torch.save(model.state_dict(), OUT_DIR / "last_model.pt")
    (OUT_DIR / "training_log.csv").write_text("\n".join(log_rows), encoding="utf-8")
    print(f"\nbest val exact-match accuracy (Arabic head): {best_exact:.3f} (epoch {best_epoch})")
    print(f"English head (same data, same recipe): 0.570 (see outputs/crnn_english_v2_full_data/training_log.csv)")
    print(f"saved: {OUT_DIR / 'best_model.pt'}, {OUT_DIR / 'last_model.pt'}, {OUT_DIR / 'training_log.csv'}")


if __name__ == "__main__":
    main()
