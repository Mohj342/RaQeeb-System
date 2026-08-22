"""Prepare a PaddleX-format text-recognition dataset for fine-tuning
arabic_PP-OCRv5_mobile_rec on real Yemeni plate crops.

Reads outputs/ocr_eval/labels.json (produced by labeling_tool.py across both
batches), drops empty ("no visible plate") entries, and builds:

    outputs/finetune_ocr/
        images/            per-box train crops + whole-plate val crops
        train.txt          one line per detected text BOX (governorate code
                            or main plate number), each cropped to just that
                            box and labeled with only that number - no
                            invented separator character
        val.txt             whole-plate crops (not split), labeled with the
                            concatenated digits as they visually appear -
                            kept at the full-plate level on purpose so the
                            reported validation accuracy reflects the real
                            end task ("did we get the whole plate right"),
                            not an easier per-fragment task
        dict.txt            character dictionary copied verbatim from the
                            pretrained model's inference.yml

Per-box splitting logic (train only): for each labeled plate crop, PaddleOCR
text DETECTION (not recognition - box position doesn't depend on whether the
recognizer reads it correctly) is run to find text boxes. Governorate codes
are always 1-2 digits and thus physically narrower than the 5-6 digit plate
number, so:
  - exactly 2 boxes detected -> narrower box = governorate label, wider box
    = plate-number label (assigned from the trusted ground truth, not from
    the recognizer's own possibly-wrong output)
  - 0, 1, or 3+ boxes detected -> falls back to a single whole-crop training
    line labeled with the concatenated digits (same as the old approach),
    since the box geometry wasn't clean enough to split confidently

Augmentation (train split only, via albumentations): mild rotation,
brightness/contrast jitter, blur, ISO noise - 2 extra copies per training
line, matching real phone-photo quality.

Usage:
    python ai_engine/prepare_ocr_finetune_data.py
"""
import json
import random
import re
import shutil
from pathlib import Path

import albumentations as A
import cv2
import yaml
from paddleocr import TextDetection

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
LABELS_PATH = ROOT / "outputs" / "ocr_eval" / "labels.json"
CROPS_DIRS = [
    ROOT / "outputs" / "ocr_eval" / "crops",
    ROOT / "outputs" / "ocr_eval" / "crops_batch2",
]
PADDLEX_MODEL_YML = Path.home() / ".paddlex" / "official_models" / "arabic_PP-OCRv5_mobile_rec" / "inference.yml"

OUT_DIR = ROOT / "outputs" / "finetune_ocr"
IMAGES_DIR = OUT_DIR / "images"

VAL_RATIO = 0.15
N_AUGS_PER_IMAGE = 2
SEED = 42

ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"
WESTERN = "0123456789"
AR2EN = str.maketrans(ARABIC_INDIC, WESTERN)


def digits_only(text):
    return re.sub(r"[^0-9]", "", text.translate(AR2EN))


def find_crop(filename):
    for d in CROPS_DIRS:
        p = d / filename
        if p.exists():
            return p
    return None


def build_augmenter():
    return A.Compose([
        A.Rotate(limit=5, border_mode=cv2.BORDER_REPLICATE, p=0.7),
        A.RandomBrightnessContrast(brightness_limit=0.25, contrast_limit=0.25, p=0.8),
        A.GaussianBlur(blur_limit=(3, 5), p=0.35),
        A.ISONoise(p=0.2),
    ])


def add_lines_with_augs(lines, augmenter, filename, img, label):
    dst = IMAGES_DIR / filename
    cv2.imwrite(str(dst), img)
    lines.append(f"images/{filename}\t{label}")
    for i in range(N_AUGS_PER_IMAGE):
        aug = augmenter(image=img)["image"]
        aug_name = f"{Path(filename).stem}_aug{i}{Path(filename).suffix}"
        cv2.imwrite(str(IMAGES_DIR / aug_name), aug)
        lines.append(f"images/{aug_name}\t{label}")


def main():
    random.seed(SEED)
    IMAGES_DIR.mkdir(parents=True, exist_ok=True)

    with open(LABELS_PATH, encoding="utf-8") as f:
        labels = json.load(f)

    usable = {k: v for k, v in labels.items() if v and "-" in v}
    print(f"total labeled: {len(labels)}, usable (non-empty, gov-plate format): {len(usable)}")

    items = list(usable.items())
    random.shuffle(items)
    n_val = max(1, int(len(items) * VAL_RATIO))
    val_items = items[:n_val]
    train_items = items[n_val:]
    print(f"train plates: {len(train_items)}, val plates: {len(val_items)}")

    detector = TextDetection(model_name="PP-OCRv6_medium_det", enable_mkldnn=False)
    augmenter = build_augmenter()

    train_lines = []
    n_two_box = 0
    n_fallback = 0
    missing = 0

    for filename, gt in train_items:
        src = find_crop(filename)
        if src is None:
            missing += 1
            continue
        gov, plate = gt.split("-", 1)
        gov_d = digits_only(gov)
        plate_d = digits_only(plate)
        img = cv2.imread(str(src))
        if img is None:
            continue

        det_out = detector.predict(str(src))
        boxes = []
        if det_out:
            polys = det_out[0].get("dt_polys", [])
            for poly in polys:
                xs = [p[0] for p in poly]
                ys = [p[1] for p in poly]
                boxes.append((min(xs), min(ys), max(xs), max(ys)))

        if len(boxes) == 2:
            n_two_box += 1
            boxes.sort(key=lambda b: (b[2] - b[0]))  # sort by width ascending
            narrow, wide = boxes[0], boxes[1]
            h, w = img.shape[:2]
            for box, label in ((narrow, gov_d), (wide, plate_d)):
                x1, y1, x2, y2 = [int(v) for v in box]
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(w, x2), min(h, y2)
                crop = img[y1:y2, x1:x2]
                if crop.size == 0:
                    continue
                tag = "gov" if label == gov_d else "plate"
                out_name = f"{Path(filename).stem}_{tag}{Path(filename).suffix}"
                add_lines_with_augs(train_lines, augmenter, out_name, crop, label)
        else:
            n_fallback += 1
            add_lines_with_augs(train_lines, augmenter, filename, img, gov_d + plate_d)

    val_lines = []
    for filename, gt in val_items:
        src = find_crop(filename)
        if src is None:
            missing += 1
            continue
        gov, plate = gt.split("-", 1)
        label = digits_only(gov) + digits_only(plate)
        dst = IMAGES_DIR / filename
        shutil.copy(src, dst)
        val_lines.append(f"images/{filename}\t{label}")

    (OUT_DIR / "train.txt").write_text("\n".join(train_lines), encoding="utf-8")
    (OUT_DIR / "val.txt").write_text("\n".join(val_lines), encoding="utf-8")

    with open(PADDLEX_MODEL_YML, encoding="utf-8") as f:
        model_cfg = yaml.safe_load(f)
    chars = model_cfg["PostProcess"]["character_dict"]
    with open(OUT_DIR / "dict.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(str(c) for c in chars))

    print(f"clean 2-box plates (split into gov+plate): {n_two_box}")
    print(f"fallback whole-crop plates (0/1/3+ boxes): {n_fallback}")
    print(f"missing crop files: {missing}")
    print(f"train.txt lines (incl. augmented): {len(train_lines)}")
    print(f"val.txt lines (whole-plate, no augmentation): {len(val_lines)}")
    print(f"dict.txt chars: {len(chars)}")
    print(f"dataset written to: {OUT_DIR}")


if __name__ == "__main__":
    main()
