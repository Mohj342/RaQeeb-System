"""Plate OCR evaluation - V1: PaddleOCR recognition model only (rec-only).

Detects plates with the trained YOLO model, crops the best box per image,
and feeds the crop directly to the arabic_PP-OCRv5_mobile_rec recognition
model (no text-detection stage, assumes the crop is a single text line).

Result: ~20% success rate on Yemeni plates, because plates often contain more
than one visual text line (province name, digits written twice in
Arabic-Indic and Western numerals, etc). Kept for reference / comparison
against ocr_eval_det_rec.py, which performs significantly better.
"""
import argparse
import json
import random
import re
from pathlib import Path

import cv2
from ultralytics import YOLO
from paddleocr import TextRecognition

ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"
WESTERN = "0123456789"
AR2EN = str.maketrans(ARABIC_INDIC, WESTERN)


def digits_only(text: str) -> str:
    return re.sub(r"[^0-9]", "", text.translate(AR2EN))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--images-dir", default="datasets/plates/test/images")
    parser.add_argument("--model", default="runs/train/plates_yolov8n_gpu/weights/best.pt")
    parser.add_argument("--out-dir", default="outputs/ocr_eval")
    parser.add_argument("--n-samples", type=int, default=80)
    parser.add_argument("--device", default="0")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    random.seed(args.seed)
    out_dir = Path(args.out_dir)
    crops_dir = out_dir / "crops"
    crops_dir.mkdir(parents=True, exist_ok=True)

    images_dir = Path(args.images_dir)
    all_images = sorted(images_dir.glob("*.jpg"))
    sample = random.sample(all_images, min(args.n_samples, len(all_images)))

    model = YOLO(args.model)
    rec = TextRecognition(model_name="arabic_PP-OCRv5_mobile_rec")

    results = []
    for img_path in sample:
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        det = model.predict(source=str(img_path), device=args.device, verbose=False, conf=0.25)[0]
        if len(det.boxes) == 0:
            results.append({"image": img_path.name, "detected": False})
            continue

        confs = det.boxes.conf.cpu().numpy()
        best_idx = confs.argmax()
        x1, y1, x2, y2 = det.boxes.xyxy.cpu().numpy()[best_idx].astype(int)
        h, w = img.shape[:2]
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
        crop = img[y1:y2, x1:x2]
        if crop.size == 0:
            continue

        crop_path = crops_dir / img_path.name
        cv2.imwrite(str(crop_path), crop)

        ocr_out = rec.predict(str(crop_path))
        text = ocr_out[0].get("rec_text", "") if ocr_out else ""
        score = float(ocr_out[0].get("rec_score", 0.0)) if ocr_out else 0.0

        results.append({
            "image": img_path.name,
            "detected": True,
            "crop": str(crop_path),
            "ocr_text": text,
            "digits": digits_only(text),
            "ocr_conf": score,
            "det_conf": float(confs[best_idx]),
        })

    with open(out_dir / "results.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    detected = [r for r in results if r["detected"]]
    n_ok = sum(1 for r in detected if r["digits"])
    print(f"detected: {len(detected)}/{len(results)}, digits read: {n_ok}/{len(detected)}")


if __name__ == "__main__":
    main()
