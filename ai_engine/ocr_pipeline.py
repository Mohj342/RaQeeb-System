"""
معالجة مسبقة لصور اللوحات + قراءة النص عبر EasyOCR.

الاستخدام السريع:
    python -m ai_engine.ocr_pipeline outputs/plate.jpg
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

# الحد الأدنى لعرض صورة اللوحة قبل التكبير (EasyOCR يضعف مع الصور الصغيرة)
MIN_PLATE_WIDTH = 300
MAX_UPSCALE = 4.0

# نُنشئ قارئ EasyOCR مرة واحدة فقط لأن تحميل الموديل بطيء
_reader = None


def get_reader(languages: list[str] | None = None, gpu: bool = False):
    """يرجّع قارئ EasyOCR (يُحمّل مرة واحدة ويُعاد استخدامه)."""
    global _reader
    if _reader is None:
        import easyocr  # استيراد مؤجّل حتى لا يبطئ استيراد الملف

        _reader = easyocr.Reader(languages or ["ar", "en"], gpu=gpu)
    return _reader


def to_grayscale(image: np.ndarray) -> np.ndarray:
    if image.ndim == 3:
        return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return image


def enhance_contrast(gray: np.ndarray, clip_limit: float = 2.0) -> np.ndarray:
    """تحسين التباين محليًا بـ CLAHE — يفيد مع الإضاءة غير المتساوية والظلال."""
    clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(8, 8))
    return clahe.apply(gray)


def upscale_if_small(gray: np.ndarray, min_width: int = MIN_PLATE_WIDTH) -> np.ndarray:
    """تكبير الصورة إذا كانت أصغر من الحد الأدنى، بحد أقصى MAX_UPSCALE."""
    height, width = gray.shape[:2]
    if width >= min_width:
        return gray

    scale = min(min_width / width, MAX_UPSCALE)
    new_size = (int(width * scale), int(height * scale))
    # INTER_CUBIC أفضل من INTER_LINEAR عند التكبير للحفاظ على حواف الحروف
    return cv2.resize(gray, new_size, interpolation=cv2.INTER_CUBIC)


def denoise(gray: np.ndarray, kernel: int = 3) -> np.ndarray:
    """إزالة تشويش خفيف — نواة صغيرة حتى لا تُطمس الحروف الرفيعة."""
    return cv2.GaussianBlur(gray, (kernel, kernel), 0)


def binarize(gray: np.ndarray) -> np.ndarray:
    """
    Otsu thresholding لفصل الحروف عن الخلفية.
    نقلب الصورة إذا طلع النص أبيض على خلفية سوداء حتى يبقى الخرج موحّدًا
    (حروف سوداء / خلفية بيضاء) وهو الشكل الذي يقرأه EasyOCR بشكل أفضل.
    """
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if np.mean(binary) < 127:
        binary = cv2.bitwise_not(binary)
    return binary


def preprocess_plate(image: np.ndarray, apply_threshold: bool = True) -> np.ndarray:
    """
    السلسلة الكاملة للمعالجة المسبقة:
    رمادي -> CLAHE -> تكبير -> Gaussian Blur -> thresholding.

    apply_threshold=False يرجّع الصورة الرمادية المحسّنة فقط، وهي أحيانًا
    أفضل للوحات ذات الخلفيات الملوّنة أو المتدرّجة.
    """
    gray = to_grayscale(image)
    gray = enhance_contrast(gray)
    gray = upscale_if_small(gray)
    gray = denoise(gray)
    return binarize(gray) if apply_threshold else gray


def read_plate(
    image_path: str | Path,
    languages: list[str] | None = None,
    gpu: bool = False,
    min_confidence: float = 0.3,
) -> dict:
    """
    دالة تجريبية: تأخذ مسار صورة لوحة وترجع النص المقروء.

    ترجّع dict فيه:
        text        : النص المدمج من كل الأجزاء المقبولة
        parts       : [{"text": ..., "confidence": ...}, ...]
        confidence  : متوسط الثقة (0.0 إذا لم يُقرأ شيء)
    """
    path = Path(image_path)
    image = cv2.imread(str(path))
    if image is None:
        raise FileNotFoundError(f"تعذّر قراءة الصورة: {path}")

    processed = preprocess_plate(image)

    reader = get_reader(languages, gpu)
    results = reader.readtext(processed, detail=1)

    parts = [
        {"text": text.strip(), "confidence": float(conf)}
        for _box, text, conf in results
        if conf >= min_confidence and text.strip()
    ]

    return {
        "text": " ".join(p["text"] for p in parts),
        "parts": parts,
        "confidence": (
            sum(p["confidence"] for p in parts) / len(parts) if parts else 0.0
        ),
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("الاستخدام: python -m ai_engine.ocr_pipeline <مسار_صورة_اللوحة>")
        raise SystemExit(1)

    result = read_plate(sys.argv[1])
    print(f"النص    : {result['text'] or '(لم يُقرأ شيء)'}")
    print(f"الثقة   : {result['confidence']:.2f}")
    for part in result["parts"]:
        print(f"  - {part['text']}  ({part['confidence']:.2f})")
