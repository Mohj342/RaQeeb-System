"""Prepare a large new batch of plate crops for the 3-person bulk labeling
session (target: 2025 new crops on top of the 475 pending from the paused
colleague round, for a total pending pool of 2500).

Exclusion set = union of EVERY prior round's crop directory (including the
477-crop colleague round, which did not exist yet when that round's own
script built its exclusion set) + every key in the consolidated
outputs/labeling_1000/labels.json. Verified with an explicit zero-overlap
check at the end, same method as the 477-crop round.

Unlike earlier batch scripts (which sampled a fixed N and reported whatever
passed), this one processes candidates in shuffled order and STOPS once
--target new crops have passed the quality filter, so the output count is
the actual target rather than an estimate - avoids wasting GPU time on
candidates beyond what's needed.

Usage:
    python ai_engine/prepare_bulk_batch_crops.py --target 2025
"""
import argparse
import json
import random
from pathlib import Path

import cv2
from ultralytics import YOLO

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")

ALL_PRIOR_CROP_DIRS = [
    ROOT / "outputs" / "ocr_eval" / "crops",
    ROOT / "outputs" / "ocr_eval" / "crops_batch2",
    ROOT / "outputs" / "labeling_1000" / "crops_new",
    ROOT / "outputs" / "labeling_1000" / "crops_new_colleague",
    ROOT / "outputs" / "pilot_labeling" / "crops",
]


def sharpness(gray_img):
    return cv2.Laplacian(gray_img, cv2.CV_64F).var()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default=str(ROOT / "datasets" / "plates"))
    parser.add_argument("--model", default=str(ROOT / "runs" / "detect" / "runs" / "train" / "plates_yolov8n_gpu" / "weights" / "best.pt"))
    parser.add_argument("--labels-json", default=str(ROOT / "outputs" / "labeling_1000" / "labels.json"))
    parser.add_argument("--out-dir", default=str(ROOT / "outputs" / "labeling_1000" / "crops_bulk_2500"))
    parser.add_argument("--target", type=int, default=2025, help="stop once this many crops pass the quality filter")
    parser.add_argument("--device", default="0")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--min-sharpness", type=float, default=40.0)
    parser.add_argument("--min-width", type=int, default=40)
    parser.add_argument("--min-height", type=int, default=15)
    parser.add_argument("--seed", type=int, default=2025)
    args = parser.parse_args()

    random.seed(args.seed)
    dataset_dir = Path(args.dataset_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    print("=== Building exclusion set from ALL prior rounds ===")
    excluded_names = set()
    for d in ALL_PRIOR_CROP_DIRS:
        names = {p.name for p in d.glob("*.jpg")}
        print(f"  {d}: {len(names)} filenames")
        excluded_names |= names

    with open(args.labels_json, encoding="utf-8") as f:
        label_keys = set(json.load(f).keys())
    print(f"  {args.labels_json}: {len(label_keys)} keys")
    excluded_names |= label_keys

    print(f"TOTAL exclusion set (union, deduped): {len(excluded_names)} unique filenames")

    all_images = []
    for split in ("train", "valid", "test"):
        all_images.extend((dataset_dir / split / "images").glob("*.jpg"))
    print(f"full dataset pool: {len(all_images)} images")

    candidates = [p for p in all_images if p.name not in excluded_names]
    random.shuffle(candidates)
    print(f"candidate pool after exclusion: {len(candidates)} images (shuffled)")

    if len(candidates) < args.target:
        print(f"WARNING: candidate pool ({len(candidates)}) is smaller than target ({args.target})")

    model = YOLO(args.model)

    n_saved = 0
    n_no_detection = 0
    n_rejected_blur = 0
    n_rejected_size = 0
    n_processed = 0

    for img_path in candidates:
        if n_saved >= args.target:
            break
        n_processed += 1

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

        if n_saved % 200 == 0:
            print(f"  progress: {n_saved}/{args.target} saved (processed {n_processed} candidates so far)")

    print()
    print(f"=== GENERATION SUMMARY ===")
    print(f"candidates processed: {n_processed}")
    print(f"saved (passed filter): {n_saved}")
    print(f"no detection: {n_no_detection}")
    print(f"rejected (too small): {n_rejected_size}")
    print(f"rejected (too blurry): {n_rejected_blur}")
    print(f"target reached: {n_saved >= args.target}")

    # ---- explicit zero-overlap verification (same method as the 477-crop round) ----
    print()
    print("=== ZERO-OVERLAP VERIFICATION ===")
    new_names = {p.name for p in out_dir.glob("*.jpg")}
    print(f"new batch file count: {len(new_names)}")
    overlap = new_names & excluded_names
    print(f"overlap with ALL prior rounds + labels.json: {len(overlap)} (must be 0)")
    if overlap:
        print("OVERLAP FOUND (first 10):", list(overlap)[:10])
        raise SystemExit("FAIL: zero-overlap requirement violated")
    else:
        print("PASS: confirmed zero overlap")

    # cross-check against each prior directory individually too, for a granular report
    for d in ALL_PRIOR_CROP_DIRS:
        names = {p.name for p in d.glob("*.jpg")}
        specific_overlap = new_names & names
        print(f"  overlap vs {d.name}: {len(specific_overlap)}")


if __name__ == "__main__":
    main()
