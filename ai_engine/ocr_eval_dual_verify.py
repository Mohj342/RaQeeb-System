# -*- coding: utf-8 -*-
"""Plate OCR evaluation - V3: dual Arabic/Western digit cross-verification.

Yemeni plates print every number twice - once in Arabic-Indic numerals and
once in Western (Latin) numerals - split across two regions: a short
"governorate code" and the longer main plate number. This script:

  1. Runs the full PaddleOCR det+rec pipeline (same as ocr_eval_det_rec.py)
     and keeps each detected text box's position (rec_boxes).
  2. Classifies every recognized fragment as "ar" (Arabic-Indic digits) or
     "en" (Western digits) based on the raw characters, and orders fragments
     within each script left-to-right by box x1 (governorate code is smaller
     and comes first).
  3. Concatenates each script's fragments into ar_digits / en_digits. If both
     are non-empty: they SHOULD represent the same number in two numeral
     systems, so an exact match after normalization is treated as a
     self-verified, high-confidence read. A mismatch is flagged as a
     conflict instead of guessing.
  4. Scores every image against the ground truth in labels.json (format
     "governorate-platenumber", produced by ai_engine/labeling_tool.py),
     computing exact-match rate and average Levenshtein similarity - and
     recomputes the same metrics for the V1 (rec-only) and V2 (det+rec)
     results so all three are compared on the same ground truth instead of
     the old "produced any digits" proxy metric.
  5. Anything below --conf-threshold (default 0.90) confidence or with an
     ar/en conflict is written to outputs/ocr_eval/needs_review.json instead
     of being trusted blindly.

Note on character whitelisting: the installed paddleocr/paddlex version does
not expose a runtime charset whitelist for the recognition model's decoder -
only post-hoc filtering of the decoded text is available, which is exactly
what digits_only() below already does for V1/V2/V3. So there is no separate
"whitelisted" variant to compare against; this is documented rather than
faked.
"""
import argparse
import json
import re
from pathlib import Path

import Levenshtein
from paddleocr import PaddleOCR

ROOT = Path(r"C:\Users\Ghost\Desktop\RaQeeb-System")
OUT_DIR = ROOT / "outputs" / "ocr_eval"

ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"
WESTERN = "0123456789"
AR2EN = str.maketrans(ARABIC_INDIC, WESTERN)


def digits_only(text: str) -> str:
    return re.sub(r"[^0-9]", "", text.translate(AR2EN))


def classify_script(text: str) -> str | None:
    has_ar = any(c in ARABIC_INDIC for c in text)
    has_en = any(c in WESTERN for c in text)
    if has_ar and not has_en:
        return "ar"
    if has_en and not has_ar:
        return "en"
    if has_ar and has_en:
        return "mixed"
    return None


def normalize_gt(label: str) -> str:
    """ground truth 'gov-platenum' -> pure digit string for comparison."""
    return re.sub(r"[^0-9]", "", label.translate(AR2EN))


def run_dual_ocr(ocr, crop_path):
    out = ocr.predict(crop_path)
    if not out:
        return [], [], []
    page = out[0]
    texts = list(page.get("rec_texts", []) or [])
    scores = list(page.get("rec_scores", []) or [])
    boxes = page.get("rec_boxes")
    boxes = boxes.tolist() if boxes is not None else [[0, 0, 0, 0]] * len(texts)
    return texts, scores, boxes


def build_dual_reading(texts, scores, boxes):
    ar_items, en_items = [], []
    for t, s, b in zip(texts, scores, boxes):
        d = digits_only(t)
        if not d:
            continue
        script = classify_script(t)
        x1 = b[0]
        if script == "ar":
            ar_items.append((x1, d, s))
        elif script in ("en", "mixed"):
            en_items.append((x1, d, s))

    ar_items.sort(key=lambda it: it[0])
    en_items.sort(key=lambda it: it[0])
    ar_digits = "".join(d for _, d, _ in ar_items)
    en_digits = "".join(d for _, d, _ in en_items)
    ar_score = sum(s for _, _, s in ar_items) / len(ar_items) if ar_items else 0.0
    en_score = sum(s for _, _, s in en_items) / len(en_items) if en_items else 0.0
    return ar_digits, ar_score, en_digits, en_score


def resolve_final(ar_digits, ar_score, en_digits, en_score):
    if ar_digits and en_digits:
        if ar_digits == en_digits:
            return en_digits, min(0.99, (ar_score + en_score) / 2 + 0.05), True, False
        # conflict - prefer the higher-confidence script but flag it
        if en_score >= ar_score:
            return en_digits, en_score, False, True
        return ar_digits, ar_score, False, True
    if en_digits:
        return en_digits, en_score, False, False
    if ar_digits:
        return ar_digits, ar_score, False, False
    return "", 0.0, False, False


def accuracy_against_gt(pred_by_image, gt_by_image):
    exacts, ratios = [], []
    for img, gt in gt_by_image.items():
        if not gt:
            continue  # skip "no visible plate" ground-truth entries
        gt_digits = normalize_gt(gt)
        pred = pred_by_image.get(img, "")
        exacts.append(1 if pred == gt_digits else 0)
        ratios.append(Levenshtein.ratio(pred, gt_digits))
    n = len(exacts)
    return {
        "n": n,
        "exact_match_rate": sum(exacts) / n if n else 0.0,
        "avg_levenshtein_ratio": sum(ratios) / n if n else 0.0,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--labels", default=str(OUT_DIR / "labels.json"))
    parser.add_argument("--v1-results", default=str(OUT_DIR / "results.json"))
    parser.add_argument("--v2-results", default=str(OUT_DIR / "results_v2.json"))
    parser.add_argument("--conf-threshold", type=float, default=0.90)
    args = parser.parse_args()

    with open(args.labels, encoding="utf-8") as f:
        labels = json.load(f)

    with open(args.v1_results, encoding="utf-8") as f:
        v1_results = json.load(f)
    with open(args.v2_results, encoding="utf-8") as f:
        v2_results = json.load(f)

    v1_pred = {r["image"]: digits_only(r.get("ocr_text", "") or "") for r in v1_results}
    v2_pred = {r["image"]: r.get("digits", "") for r in v2_results}
    crop_by_image = {r["image"]: r["crop"] for r in v2_results}

    ocr = PaddleOCR(
        text_recognition_model_name="arabic_PP-OCRv5_mobile_rec",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,
    )

    v3_results = []
    needs_review = []
    for img, gt in labels.items():
        crop_path = crop_by_image.get(img)
        if crop_path is None:
            continue
        texts, scores, boxes = run_dual_ocr(ocr, crop_path)
        ar_digits, ar_score, en_digits, en_score = build_dual_reading(texts, scores, boxes)
        final_digits, conf, verified, conflict = resolve_final(ar_digits, ar_score, en_digits, en_score)

        record = {
            "image": img,
            "crop": crop_path,
            "ground_truth": gt,
            "raw_texts": texts,
            "ar_digits": ar_digits,
            "en_digits": en_digits,
            "final_digits": final_digits,
            "confidence": conf,
            "verified_by_dual_match": verified,
            "conflict": conflict,
        }
        v3_results.append(record)

        if conflict or conf < args.conf_threshold:
            needs_review.append(record)

    with open(OUT_DIR / "results_v3.json", "w", encoding="utf-8") as f:
        json.dump(v3_results, f, ensure_ascii=False, indent=2)
    with open(OUT_DIR / "needs_review.json", "w", encoding="utf-8") as f:
        json.dump(needs_review, f, ensure_ascii=False, indent=2)

    v3_pred = {r["image"]: r["final_digits"] for r in v3_results}

    stats = {
        "v1": accuracy_against_gt(v1_pred, labels),
        "v2": accuracy_against_gt(v2_pred, labels),
        "v3": accuracy_against_gt(v3_pred, labels),
    }
    with open(OUT_DIR / "accuracy_summary.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)

    n_verified = sum(1 for r in v3_results if r["verified_by_dual_match"])
    n_conflict = sum(1 for r in v3_results if r["conflict"])
    print(f"V1: exact={stats['v1']['exact_match_rate']:.3f} lev={stats['v1']['avg_levenshtein_ratio']:.3f} (n={stats['v1']['n']})")
    print(f"V2: exact={stats['v2']['exact_match_rate']:.3f} lev={stats['v2']['avg_levenshtein_ratio']:.3f} (n={stats['v2']['n']})")
    print(f"V3: exact={stats['v3']['exact_match_rate']:.3f} lev={stats['v3']['avg_levenshtein_ratio']:.3f} (n={stats['v3']['n']})")
    print(f"V3 dual-verified (ar==en match): {n_verified}/{len(v3_results)}")
    print(f"V3 conflicts (ar!=en): {n_conflict}/{len(v3_results)}")
    print(f"needs_review.json entries: {len(needs_review)}")


if __name__ == "__main__":
    main()
