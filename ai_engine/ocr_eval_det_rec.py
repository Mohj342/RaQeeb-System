"""Plate OCR evaluation - V2: full PaddleOCR pipeline (text detection + recognition).

Unlike ocr_eval_rec_only.py, this lets PaddleOCR's own text-detection stage
split the plate crop into individual text lines/regions before recognition,
instead of assuming the whole crop is a single line. Recognition still uses
the arabic_PP-OCRv5_mobile_rec model.

Digit fragments from all detected lines are combined; fragments that are
exact duplicates after Arabic-Indic -> Western digit normalization (plates
that print the same number twice, once in each numeral system) are
deduplicated rather than concatenated.

Result on a random 80-image sample from datasets/plates/test: 43.8% success
rate vs 20.0% for the rec-only approach, with average confidence 0.82 vs 0.47
on successful reads. Still short of the >95% accuracy target - next step is
fine-tuning the recognition model on a hand-labeled sample of real plates.

Note: enable_mkldnn=False works around a PaddlePaddle CPU oneDNN/PIR executor
bug (NotImplementedError: ConvertPirAttribute2RuntimeAttribute) hit with the
default PP-OCRv6_medium_det detection model on this environment.
"""
import argparse
import json
import re
from pathlib import Path

from paddleocr import PaddleOCR

ARABIC_INDIC = "٠١٢٣٤٥٦٧٨٩"
WESTERN = "0123456789"
AR2EN = str.maketrans(ARABIC_INDIC, WESTERN)


def digits_only(text: str) -> str:
    return re.sub(r"[^0-9]", "", text.translate(AR2EN))


def dedupe_fragments(texts, scores):
    """Keep first occurrence of each normalized digit fragment (drops
    exact repeats, e.g. the same number in Arabic-Indic and Western digits)."""
    seen = set()
    frags, frag_scores = [], []
    for t, s in zip(texts, scores):
        d = digits_only(t)
        if d and d not in seen:
            seen.add(d)
            frags.append(d)
            frag_scores.append(s)
    return frags, frag_scores


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-json", default="outputs/ocr_eval/results.json",
                         help="V1 results.json to reuse crops from (must exist, run ocr_eval_rec_only.py first)")
    parser.add_argument("--out-dir", default="outputs/ocr_eval")
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    with open(args.results_json, encoding="utf-8") as f:
        v1_results = json.load(f)
    detected = [r for r in v1_results if r["detected"]]

    ocr = PaddleOCR(
        text_recognition_model_name="arabic_PP-OCRv5_mobile_rec",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,
    )

    results = []
    for r in detected:
        out = ocr.predict(r["crop"])
        texts, scores = [], []
        if out:
            page = out[0]
            texts = list(page.get("rec_texts", []) or [])
            scores = list(page.get("rec_scores", []) or [])

        frags, frag_scores = dedupe_fragments(texts, scores)
        digits = "".join(frags)
        avg_score = sum(frag_scores) / len(frag_scores) if frag_scores else 0.0

        results.append({
            "image": r["image"],
            "crop": r["crop"],
            "raw_texts": texts,
            "raw_scores": scores,
            "digits": digits,
            "ocr_conf": avg_score,
            "det_conf": r["det_conf"],
        })

    with open(out_dir / "results_v2.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    n_ok = sum(1 for r in results if r["digits"])
    avg_conf = sum(r["ocr_conf"] for r in results if r["digits"]) / max(n_ok, 1)
    print(f"digits read: {n_ok}/{len(results)} ({100 * n_ok / len(results):.1f}%), avg_conf={avg_conf:.3f}")


if __name__ == "__main__":
    main()
