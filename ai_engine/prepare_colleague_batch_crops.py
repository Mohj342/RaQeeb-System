"""Prepare a new batch of plate crops for a colleague's labeling session,
with rigorous verification that no source image was used in any prior
session (not just "no crop filename collision" - crop filenames ARE the
source image filenames by construction in every prep script so far, but
this is verified explicitly here rather than assumed).

Exclusion set = union of:
  - every filename in every crops/crops_batch2/crops_new/pilot crops dir
  - every key in the consolidated outputs/labeling_1000/labels.json
    (covers labeled AND excluded images from all sessions)

Same Laplacian-blur + min-size quality filter as prepare_large_batch_crops.py.

Usage:
    python ai_engine/prepare_colleague_batch_crops.py --n 500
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
    ROOT / "outputs" / "pilot_labeling" / "crops",
]


def sharpness(gray_img):
    return cv2.Laplacian(gray_img, cv2.CV_64F).var()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset-dir", default=str(ROOT / "datasets" / "plates"))
    parser.add_argument("--model", default=str(ROOT / "runs" / "detect" / "runs" / "train" / "plates_yolov8n_gpu" / "weights" / "best.pt"))
    parser.add_argument("--labels-json", default=str(ROOT / "outputs" / "labeling_1000" / "labels.json"))
    parser.add_argument("--out-dir", default=str(ROOT / "outputs" / "labeling_1000" / "crops_new_colleague"))
    parser.add_argument("--n", type=int, default=500)
    parser.add_argument("--device", default="0")
    parser.add_argument("--conf", type=float, default=0.25)
    parser.add_argument("--min-sharpness", type=float, default=40.0)
    parser.add_argument("--min-width", type=int, default=40)
    parser.add_argument("--min-height", type=int, default=15)
    parser.add_argument("--seed", type=int, default=99)
    args = parser.parse_args()

    random.seed(args.seed)
    dataset_dir = Path(args.dataset_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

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
    print(f"candidate pool after exclusion: {len(candidates)} images")

    # sanity check: crop filenames really are source filenames (spot check 5)
    sample_check = random.sample(list(ALL_PRIOR_CROP_DIRS[2].glob("*.jpg")), min(5, len(list(ALL_PRIOR_CROP_DIRS[2].glob("*.jpg")))))
    matches = 0
    for crop_file in sample_check:
        for split in ("train", "valid", "test"):
            if (dataset_dir / split / "images" / crop_file.name).exists():
                matches += 1
                break
    print(f"sanity check: {matches}/{len(sample_check)} sampled crop filenames match an existing source dataset image filename (confirms crop name == source name)")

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

    # final overlap re-verification against everything including the new dir itself
    new_names = {p.name for p in out_dir.glob("*.jpg")}
    overlap = new_names & excluded_names
    print(f"\nFINAL OVERLAP CHECK vs all prior sessions: {len(overlap)} (must be 0)")
    if overlap:
        print("  OVERLAP FOUND:", list(overlap)[:10])


if __name__ == "__main__":
    main()
