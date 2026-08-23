"""Prepare a large batch of plate crops for the ~1000-plate labeling
campaign, with an automatic quality pre-filter so annotators spend less time
on obviously-unreadable images.

Excludes every filename already present in outputs/labeling_1000/labels.json
(the consolidated store - covers all 333 previously-labeled images across
both legacy batches and the pilot test) so nothing gets shown twice.

Quality filter (applied per crop, before saving):
  - Laplacian variance (blur measure) >= --min-sharpness
  - crop width >= --min-width and height >= --min-height

Historically ~42% of raw crops turned out unreadable to a human labeler
(outputs/ocr_eval/labels.json: 333 total, 192 usable). This filter only
catches the OBVIOUS cases (blurry / tiny) automatically - it will not match
that 42% exactly, since a sharp, large crop can still be unreadable to a
human for other reasons (bad angle, occlusion, glare). So --n is set well
above 1000 to leave enough margin after both this automatic filter and the
usual human "exclude" attrition during labeling.

Usage:
    python ai_engine/prepare_large_batch_crops.py --n 1800
"""
import argparse
import json
import random
from pathlib import Path

import cv2
from ultralytics import YOLO

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")


def sharpness(gray_img):
    return cv2.Laplacian(gray_img, cv2.CV_64F).var()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default=str(ROOT / "datasets" / "plates"))
    parser.add_argument("--model", default=str(ROOT / "runs" / "detect" / "runs" / "train" / "plates_yolov8n_gpu" / "weights" / "best.pt"))
    parser.add_argument("--labels-json", default=str(ROOT / "outputs" / "labeling_1000" / "labels.json"))
    parser.add_argument("--exclude-dirs", nargs="*", default=[
        str(ROOT / "outputs" / "ocr_eval" / "crops"),
        str(ROOT / "outputs" / "ocr_eval" / "crops_batch2"),
    ])
    parser.add_argument("--out-dir", default=str(ROOT / "outputs" / "labeling_1000" / "crops_new"))
    parser.add_argument("--n", type=int, default=1800)
    parser.add_argument("--device", default="0")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--min-sharpness", type=float, default=40.0)
    parser.add_argument("--min-width", type=int, default=40)
    parser.add_argument("--min-height", type=int, default=15)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()

    random.seed(args.seed)
    dataset_dir = Path(args.dataset_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    excluded_names = set()
    for d in args.exclude_dirs:
        excluded_names |= {p.name for p in Path(d).glob("*.jpg")}
    if Path(args.labels_json).exists():
        with open(args.labels_json, encoding="utf-8") as f:
            excluded_names |= set(json.load(f).keys())
    print(f"excluding {len(excluded_names)} already-used/labeled filenames")

    all_images = []
    for split in ("train", "valid", "test"):
        all_images.extend((dataset_dir / split / "images").glob("*.jpg"))
    candidates = [p for p in all_images if p.name not in excluded_names]
    print(f"candidate pool: {len(candidates)} images (from {len(all_images)} total)")

    sample = random.sample(candidates, min(args.n, len(candidates)))
    model = YOLO(args.model)

    n_saved = 0
    n_no_detection = 0
    n_rejected_blur = 0
    n_rejected_size = 0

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

        ch, cw = crop.shape[:2]
        if cw < args.min_width or ch < args.min_height:
            n_rejected_size += 1
            continue

        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        if sharpness(gray) < args.min_sharpness:
            n_rejected_blur += 1
            continue

        cv2.imwrite(str(out_dir / img_path.name), crop)
        n_saved += 1

    print(f"\nsaved {n_saved} crops to {out_dir}")
    print(f"no detection: {n_no_detection}")
    print(f"rejected (too small): {n_rejected_size}")
    print(f"rejected (too blurry): {n_rejected_blur}")


if __name__ == "__main__":
    main()
