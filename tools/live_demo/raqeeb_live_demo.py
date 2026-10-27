"""
RaQeeb - live demo (READ-ONLY on project data).

Simulates a surveillance camera connected to the system: reads a video file
(or a webcam index / RTSP URL) frame by frame at the source's real speed,
and for each processed frame runs:

    YOLO plate detector (best.pt)  ->  crop  ->  CRNN English head
                                             ->  CRNN Arabic-Indic head
                                             ->  agreement check (both heads)

What this script does NOT do (on purpose):
  - It does not modify, move or delete ANY existing file.
  - It does not train anything and does not touch datasets/, labels.json,
    val_split.json or any model weights (weights are only read).
  - It writes ONLY inside a brand-new run folder:
        outputs/live_demo/run_YYYYMMDD_HHMMSS/
    and refuses to run if that folder already exists.
  - It does not talk to the backend / database (that link does not exist yet).

Usage (from the project root, with the main venv active):
    python tools\\live_demo\\raqeeb_live_demo.py --source outputs\\live_demo\\anpr-demo-video.mp4

Options:
    --source   video path, webcam index (e.g. 0) or RTSP/HTTP stream URL
    --every    run the AI on every Nth frame (default 2) - lighter on the CPU/GPU
    --conf     YOLO confidence threshold (default 0.25, same as the crop scripts)
    --device   cuda / cpu (default: cuda if available)
    --no-window   do not open a preview window (still saves all outputs)
    --fast        do not wait to match the source FPS (process as fast as possible)
    --cam-name    camera label shown in the window/overlay and added to the run folder name
    --win-x/--win-y/--view-w   preview window position and width (for multi-camera layouts)

Press  q  in the preview window to stop early.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[2]  # .../RaQeeb-System
sys.path.insert(0, str(ROOT / "ai_engine"))

from crnn_model_v2 import CRNNv2, decode_greedy as decode_en, IMG_HEIGHT, IMG_WIDTH  # noqa: E402
from crnn_model_arabic import CRNNArabic, decode_greedy as decode_ar  # noqa: E402

YOLO_WEIGHTS = ROOT / "runs" / "detect" / "runs" / "train" / "plates_yolov8n_gpu" / "weights" / "best.pt"
EN_WEIGHTS = ROOT / "outputs" / "crnn_english_v2_full_data" / "best_model.pt"
AR_WEIGHTS = ROOT / "outputs" / "crnn_arabic" / "best_model.pt"
OUT_BASE = ROOT / "outputs" / "live_demo"

ARABIC_TO_WESTERN = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


# --------------------------------------------------------------------------
# Preprocessing - copied EXACTLY from train_crnn_arabic.py / _english_v2_full_data.py
# (same grayscale, same height-32 resize, same left-aligned zero padding to 160)
# --------------------------------------------------------------------------
def preprocess(img_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape
    scale = IMG_HEIGHT / h
    new_w = min(IMG_WIDTH, max(1, int(w * scale)))
    resized = cv2.resize(gray, (new_w, IMG_HEIGHT))
    canvas = np.zeros((IMG_HEIGHT, IMG_WIDTH), dtype=np.uint8)
    canvas[:, :new_w] = resized
    return canvas.astype(np.float32) / 255.0


def sequence_confidence(logits: torch.Tensor) -> float:
    """Mean of the max softmax probability over the non-blank timesteps.
    A simple, documented confidence proxy (NOT a calibrated probability)."""
    probs = logits.softmax(-1)[0]          # (T, C)
    maxp, idx = probs.max(-1)              # (T,)
    keep = idx != 0                        # 0 = CTC blank
    if keep.sum() == 0:
        return 0.0
    return float(maxp[keep].mean())


def load_crnn(cls, weights: Path, device: str):
    model = cls().to(device)
    state = torch.load(str(weights), map_location=device)
    model.load_state_dict(state)
    model.eval()
    return model


def read_plate(crop_bgr, en_model, ar_model, device):
    x = torch.from_numpy(preprocess(crop_bgr)).unsqueeze(0).unsqueeze(0).to(device)
    with torch.no_grad():
        en_logits = en_model(x)
        ar_logits = ar_model(x)
    en_text = decode_en(en_logits)[0]
    ar_text = decode_ar(ar_logits)[0]
    return en_text, sequence_confidence(en_logits), ar_text, sequence_confidence(ar_logits)


def check_inputs():
    missing = [p for p in (YOLO_WEIGHTS, EN_WEIGHTS, AR_WEIGHTS) if not p.exists()]
    if missing:
        for p in missing:
            print(f"ERROR: missing file: {p}")
        sys.exit(1)


def make_run_dir(cam: str = "") -> Path:
    suffix = f"_{cam}" if cam else ""
    run_dir = OUT_BASE / (datetime.now().strftime("run_%Y%m%d_%H%M%S") + suffix)
    if run_dir.exists():
        print(f"ERROR: {run_dir} already exists - refusing to overwrite anything.")
        sys.exit(1)
    (run_dir / "crops").mkdir(parents=True)
    return run_dir


def open_source(src: str):
    cap = cv2.VideoCapture(int(src)) if src.isdigit() else cv2.VideoCapture(src)
    if not cap.isOpened():
        print(f"ERROR: cannot open source: {src}")
        sys.exit(1)
    return cap


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", required=True)
    ap.add_argument("--every", type=int, default=2)
    ap.add_argument("--conf", type=float, default=0.25)
    ap.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    ap.add_argument("--no-window", action="store_true")
    ap.add_argument("--fast", action="store_true")
    ap.add_argument("--cam-name", default="")
    ap.add_argument("--win-x", type=int, default=-1)
    ap.add_argument("--win-y", type=int, default=-1)
    ap.add_argument("--view-w", type=int, default=0)
    args = ap.parse_args()

    check_inputs()
    from ultralytics import YOLO  # imported late so --help works without loading it

    print(f"device = {args.device}")
    detector = YOLO(str(YOLO_WEIGHTS))
    en_model = load_crnn(CRNNv2, EN_WEIGHTS, args.device)
    ar_model = load_crnn(CRNNArabic, AR_WEIGHTS, args.device)

    cap = open_source(args.source)
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    run_dir = make_run_dir(args.cam_name)
    cam_label = args.cam_name or "LIVE DEMO"
    win_title = f"RaQeeb {cam_label} (q = quit)"
    window_placed = False
    print(f"source: {args.source}  ({width}x{height} @ {src_fps:.2f} fps)")
    print(f"outputs -> {run_dir}")

    writer = cv2.VideoWriter(str(run_dir / "annotated.mp4"), cv2.VideoWriter_fourcc(*"mp4v"),
                             src_fps, (width, height))
    csv_f = open(run_dir / "detections.csv", "w", newline="", encoding="utf-8-sig")
    rows = csv.writer(csv_f)
    rows.writerow(["frame", "time_s", "x1", "y1", "x2", "y2", "det_conf",
                   "english_read", "english_conf", "arabic_read", "arabic_as_western",
                   "arabic_conf", "heads_agree", "crop_file"])

    frame_period = 1.0 / src_fps
    t_detect, t_read, t_total = [], [], []
    n_frames = n_processed = n_plates = n_agree = 0
    last_overlays = []
    crops_for_report = []
    wall_start = time.perf_counter()

    while True:
        loop_start = time.perf_counter()
        ok, frame = cap.read()
        if not ok:
            break
        n_frames += 1
        frame_idx = n_frames - 1

        if frame_idx % args.every == 0:
            n_processed += 1
            t0 = time.perf_counter()
            det = detector.predict(frame, conf=args.conf, device=args.device, verbose=False)[0]
            t1 = time.perf_counter()
            last_overlays = []
            boxes = det.boxes
            for i in range(len(boxes)):
                x1, y1, x2, y2 = boxes.xyxy[i].cpu().numpy().astype(int)
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(width, x2), min(height, y2)
                crop = frame[y1:y2, x1:x2]
                if crop.size == 0:
                    continue
                en, en_c, ar, ar_c = read_plate(crop, en_model, ar_model, args.device)
                ar_w = ar.translate(ARABIC_TO_WESTERN)
                agree = bool(en) and en == ar_w
                n_plates += 1
                n_agree += int(agree)
                crop_name = f"f{frame_idx:05d}_{i}.jpg"
                cv2.imwrite(str(run_dir / "crops" / crop_name), crop)
                rows.writerow([frame_idx, round(frame_idx / src_fps, 3), x1, y1, x2, y2,
                               round(float(boxes.conf[i]), 3), en, round(en_c, 3), ar, ar_w,
                               round(ar_c, 3), agree, crop_name])
                crops_for_report.append((crop_name, frame_idx, en, en_c, ar, ar_w, ar_c, agree,
                                         float(boxes.conf[i])))
                last_overlays.append((x1, y1, x2, y2, en, ar_w, agree))
            t2 = time.perf_counter()
            t_detect.append((t1 - t0) * 1000)
            t_read.append((t2 - t1) * 1000)
            t_total.append((t2 - t0) * 1000)

        # draw the latest results (kept between processed frames, like a live overlay)
        for (x1, y1, x2, y2, en, ar_w, agree) in last_overlays:
            color = (0, 200, 0) if agree else (0, 165, 255)
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, 3)
            label = f"EN:{en or '-'}  AR:{ar_w or '-'}  {'MATCH' if agree else 'DIFF'}"
            cv2.putText(frame, label, (x1, max(30, y1 - 12)), cv2.FONT_HERSHEY_SIMPLEX,
                        1.0, color, 3, cv2.LINE_AA)
        live_fps = n_frames / max(1e-6, time.perf_counter() - wall_start)
        cv2.putText(frame, f"RaQeeb {cam_label}  frame {frame_idx}  {live_fps:.1f} fps",
                    (20, 50), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (255, 255, 255), 3, cv2.LINE_AA)
        writer.write(frame)

        if not args.no_window:
            scale = min(1.0, 900 / height)
            if args.view_w > 0:
                scale = min(scale, args.view_w / width)
            view = cv2.resize(frame, (int(width * scale), int(height * scale))) if scale < 1 else frame
            cv2.imshow(win_title, view)
            if not window_placed and args.win_x >= 0 and args.win_y >= 0:
                cv2.moveWindow(win_title, args.win_x, args.win_y)
                window_placed = True
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break

        if not args.fast:  # pace like a real camera
            spare = frame_period - (time.perf_counter() - loop_start)
            if spare > 0:
                time.sleep(spare)

    wall = time.perf_counter() - wall_start
    cap.release()
    writer.release()
    csv_f.close()
    if not args.no_window:
        cv2.destroyAllWindows()

    def stats(v):
        if not v:
            return None
        a = np.array(v)
        return {"mean_ms": round(float(a.mean()), 1), "median_ms": round(float(np.median(a)), 1),
                "p95_ms": round(float(np.percentile(a, 95)), 1), "max_ms": round(float(a.max()), 1)}

    summary = {
        "camera": cam_label, "source": args.source, "device": args.device, "resolution": f"{width}x{height}",
        "source_fps": round(src_fps, 2), "every_nth_frame": args.every, "yolo_conf": args.conf,
        "frames_read": n_frames, "frames_processed": n_processed,
        "plates_detected": n_plates, "both_heads_agree": n_agree,
        "wall_time_s": round(wall, 2),
        "timing_detect": stats(t_detect),
        "timing_read_both_heads": stats(t_read),
        "timing_detect_plus_read": stats(t_total),
        "note": ("Timings measured on this machine for detect+crop+2 CRNN heads only. "
                 "No backend/DB/alert step exists yet, so this is NOT a full end-to-end latency. "
                 "Confidence = mean max-softmax over non-blank steps (uncalibrated)."),
        "weights": {"yolo": str(YOLO_WEIGHTS), "english": str(EN_WEIGHTS), "arabic": str(AR_WEIGHTS)},
    }
    with open(run_dir / "summary.json", "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    # ---------------- simple HTML report ----------------
    rows_html = []
    for (crop_name, fi, en, en_c, ar, ar_w, ar_c, agree, dc) in crops_for_report:
        rows_html.append(
            f"<tr class='{'ok' if agree else 'diff'}'><td>{fi}</td>"
            f"<td><img src='crops/{html.escape(crop_name)}'></td><td>{dc:.2f}</td>"
            f"<td>{html.escape(en or '-')}<br><small>{en_c:.2f}</small></td>"
            f"<td dir='rtl'>{html.escape(ar or '-')}<br><small>{html.escape(ar_w or '-')} · {ar_c:.2f}</small></td>"
            f"<td>{'MATCH' if agree else 'DIFF'}</td></tr>")
    report = f"""<!doctype html><html lang="ar" dir="rtl"><head><meta charset="utf-8">
<title>RaQeeb live demo report</title><style>
body{{font-family:Segoe UI,Tahoma,sans-serif;margin:24px;background:#fafafa}}
table{{border-collapse:collapse;background:#fff}} td,th{{border:1px solid #ccc;padding:6px;text-align:center}}
img{{max-height:60px}} tr.ok{{background:#e8f6e8}} tr.diff{{background:#fff3e0}}
pre{{background:#fff;border:1px solid #ccc;padding:10px;direction:ltr;text-align:left}}
</style></head><body>
<h2>تقرير التشغيل التجريبي — رقيب</h2>
<p>المصدر: {html.escape(args.source)} · إطارات مقروءة: {n_frames} · إطارات معالجة: {n_processed} ·
لوحات مكتشفة: {n_plates} · اتفاق الرأسين: {n_agree}</p>
<pre>{html.escape(json.dumps(summary, ensure_ascii=False, indent=2))}</pre>
<table><tr><th>الإطار</th><th>القصّة</th><th>ثقة الكشف</th><th>الرأس الإنجليزي</th>
<th>الرأس العربي</th><th>النتيجة</th></tr>{''.join(rows_html)}</table></body></html>"""
    with open(run_dir / "report.html", "w", encoding="utf-8") as f:
        f.write(report)

    print("\n=== summary ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\nopen: {run_dir / 'report.html'}")


if __name__ == "__main__":
    main()
