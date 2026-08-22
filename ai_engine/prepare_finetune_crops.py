"""Prepare a fresh batch of plate crops for manual labeling / fine-tuning data.

Samples new images from the full dataset (train+valid+test), excluding any
filename already present in outputs/ocr_eval/crops/ (the 80-image sample used
for the V1/V2/V3 OCR evaluation), detects the plate with the trained YOLO
model, and saves the highest-confidence crop to outputs/ocr_eval/crops_batch2/
for labeling with ai_engine/labeling_tool.py.

Usage:
    python ai_engine/prepare_finetune_crops.py --n 280
"""
import argparse
import random
from pathlib import Path

import cv2
from ultralytics import YOLO

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default=str(ROOT / "datasets" / "plates"))
    parser.add_argument("--model", default=str(ROOT / "runs" / "detect" / "runs" / "train" / "plates_yolov8n_gpu" / "weights" / "best.pt"))
    parser.add_argument("--existing-crops-dir", default=str(ROOT / "outputs" / "ocr_eval" / "crops"))
    parser.add_argument("--out-dir", default=str(ROOT / "outputs" / "ocr_eval" / "crops_batch2"))
    parser.add_argument("--n", type=int, default=280)
    parser.add_argument("--device", default="0")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--seed", type=int, default=123)
    args = parser.parse_args()

    random.seed(args.seed)
    dataset_dir = Path(args.dataset_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    used_names = {p.name for p in Path(args.existing_crops_dir).glob("*.jpg")}
    print(f"excluding {len(used_names)} already-used filenames")

    all_images = []
    for split in ("train", "valid", "test"):
        all_images.extend((dataset_dir / split / "images").glob("*.jpg"))

    candidates = [p for p in all_images if p.name not in used_names]
    print(f"candidate pool: {len(candidates)} images (from {len(all_images)} total)")

    sample = random.sample(candidates, min(args.n, len(candidates)))

    model = YOLO(args.model)

    n_saved = 0
    n_no_detection = 0
    for img_path in sample:
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        det = model.predict(source=str(img_path), device=args.device, verbose=False, conf=args.conf)[0]
        if len(det.boxes) == 0:
            n_no_detection += 1
            continue

        confs = det.boxes.conf.cpu().numpy()
        best_idx = confs.argmax()
        x1, y1, x2, y2 = det.boxes.xyxy.cpu().numpy()[best_idx].astype(int)
        h, w = img.shape[:2]
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
        crop = img[y1:y2, x1:x2]
        if crop.size == 0:
            continue

        cv2.imwrite(str(out_dir / img_path.name), crop)
        n_saved += 1

    print(f"saved {n_saved} crops to {out_dir}")
    print(f"no detection: {n_no_detection}")


if __name__ == "__main__":
    main()
