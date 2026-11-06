"""RaQeeb live pipeline (edge node) - camera to dashboard.

    camera (IP Webcam / RTSP / USB / file)
      -> YOLOv8n plate detection
      -> crop -> English CRNN + Arabic-Indic CRNN  (independent, AD-3.2)
      -> track + vote across frames
      -> POST to server: decision, composite-key blacklist match, review
         panel, audit, real-time alert  (backend/app/domains/plate_reads)
      -> annotated live view: local window + MJPEG for the dashboard

One process loads the models ONCE and serves every camera (live demo
27-10 measured: 3 separate processes could not keep up with the stream).

Usage (project root, main venv):
    venv\\Scripts\\python ai_engine\\live\\run_live.py --config tools\\live_system\\live_config.json
    venv\\Scripts\\python ai_engine\\live\\run_live.py --camera 1=192.168.1.5:8080
    venv\\Scripts\\python ai_engine\\live\\run_live.py --camera 1=outputs\\live_demo\\cctv_cam01.mp4 --no-backend

Press q in the window (or Ctrl+C) to stop. Every run writes to a NEW folder
outputs/live_runs/run_<time>/ (evidence frames, crops, events.csv,
summary.json); nothing existing is modified.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import signal
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from camera import CameraStream  # noqa: E402
from inference import (DEFAULT_AR, DEFAULT_EN, DEFAULT_YOLO, ROOT, DualReader,  # noqa: E402
                       PlateDetector, check_weights)
from stream_server import FrameHub, make_server  # noqa: E402
from tracker import PlateTracker  # noqa: E402
from uplink import Uplink  # noqa: E402

AR2W = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
COL_OK, COL_REVIEW, COL_ALERT, COL_WAIT = (0, 200, 0), (0, 165, 255), (0, 0, 255), (200, 200, 200)


def read_env_key(path: Path) -> str:
    if not path.exists():
        return ""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("EDGE_API_KEY="):
            return line.split("=", 1)[1].strip()
    return ""


def parse_args():
    ap = argparse.ArgumentParser(description="RaQeeb live pipeline")
    ap.add_argument("--config", help="JSON config (tools/live_system/live_config.json)")
    ap.add_argument("--camera", action="append", default=[],
                    help="ID=SOURCE, e.g. 1=192.168.1.5:8080 or 1=rtsp://... or 1=0 (repeatable)")
    ap.add_argument("--api", default=None, help="server base URL (default http://127.0.0.1:8000)")
    ap.add_argument("--edge-key", default=None, help="default: EDGE_API_KEY env or backend/.env")
    ap.add_argument("--no-backend", action="store_true", help="run detection/reading only, no server")
    ap.add_argument("--conf", type=float, default=None, help="YOLO confidence (default 0.25)")
    ap.add_argument("--imgsz", type=int, default=None, help="YOLO input size (default 640)")
    ap.add_argument("--device", default=None)
    ap.add_argument("--yolo", type=Path, default=None)
    ap.add_argument("--en", type=Path, default=None)
    ap.add_argument("--ar", type=Path, default=None)
    ap.add_argument("--stream-host", default="127.0.0.1")
    ap.add_argument("--stream-port", type=int, default=None)
    ap.add_argument("--no-window", action="store_true")
    ap.add_argument("--loop", action="store_true", help="loop video files (demo)")
    ap.add_argument("--max-seconds", type=float, default=0, help="stop after N seconds (tests)")
    a = ap.parse_args()

    cfg = {}
    if a.config:
        cfg = json.loads(Path(a.config).read_text(encoding="utf-8"))
    cams = [(int(c["id"]), str(c["source"]), c.get("name")) for c in cfg.get("cameras", [])]
    for spec in a.camera:
        cid, src = spec.split("=", 1)
        cams = [c for c in cams if c[0] != int(cid)] + [(int(cid), src, None)]
    if not cams:
        ap.error("no camera given: use --camera ID=SOURCE or --config")
    a.cameras = cams
    a.api = a.api or cfg.get("api", "http://127.0.0.1:8000")
    a.conf = a.conf if a.conf is not None else cfg.get("conf", 0.25)
    a.imgsz = a.imgsz or cfg.get("imgsz", 640)
    a.stream_port = a.stream_port or cfg.get("stream_port", 8090)
    a.yolo = a.yolo or Path(cfg.get("yolo_weights", DEFAULT_YOLO))
    a.en = a.en or Path(cfg.get("en_weights", DEFAULT_EN))
    a.ar = a.ar or Path(cfg.get("ar_weights", DEFAULT_AR))
    a.loop = a.loop or bool(cfg.get("loop_files", False))
    if a.device is None:
        import torch
        a.device = "cuda" if torch.cuda.is_available() else "cpu"
    a.edge_key = a.edge_key or os.environ.get("EDGE_API_KEY") or read_env_key(ROOT / "backend" / ".env")
    return a


def put_label(img, text, org, color, scale=0.6, thick=2):
    (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
    x, y = org
    x = max(0, min(x, img.shape[1] - w - 8))  # keep the label inside the frame
    cv2.rectangle(img, (x, y - h - 6), (x + w + 6, y + 4), (0, 0, 0), -1)
    cv2.putText(img, text, (x + 3, y), cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def track_style(t):
    r = t.server_result
    if r is None:
        return COL_WAIT, "..."
    if r.get("error"):
        return COL_REVIEW, "LOCAL ONLY"
    if r.get("matches"):
        kinds = {m["match_type"] for m in r["matches"]}
        return COL_ALERT, "BLACKLIST CONFIRMED" if "confirmed_full" in kinds else "BLACKLIST SUSPECTED"
    if r.get("decision_path") == "auto_pass":
        return COL_OK, f"OK gov {r['governorate_code']} / {r['plate_number']}"
    return COL_REVIEW, "TO REVIEW" + (f" (panel #{r['panel_id']})" if r.get("panel_id") else "")


def main():
    args = parse_args()
    missing = check_weights(args.yolo, args.en, args.ar)
    if missing:
        for p in missing:
            print(f"ERROR: missing weights file: {p}")
        sys.exit(1)
    if not args.no_backend and not args.edge_key:
        print("ERROR: no EDGE_API_KEY (run tools\\live_system\\setup_live.py once, or use --no-backend)")
        sys.exit(1)

    run_dir = ROOT / "outputs" / "live_runs" / datetime.now().strftime("run_%Y%m%d_%H%M%S")
    (run_dir / "evidence").mkdir(parents=True, exist_ok=False)
    print(f"device={args.device}  outputs -> {run_dir}")

    detector = PlateDetector(args.yolo, args.device, args.conf, args.imgsz)
    reader = DualReader(args.en, args.ar, args.device)
    models = {"yolo": detector.tag, "crnn_western": reader.en_tag, "crnn_arabic": reader.ar_tag}
    print("models:", models)

    cams = {cid: CameraStream(cid, src, name, loop_file=args.loop).start() for cid, src, name in args.cameras}
    for c in cams.values():
        print(f"  {c.name}: {c.source}")

    hub = FrameHub()
    make_server(hub, args.stream_host, args.stream_port)
    print(f"live view (local): http://{args.stream_host}:{args.stream_port}/cameras/<id>/stream.mjpg")

    tracker = PlateTracker()
    events_f = open(run_dir / "events.csv", "w", newline="", encoding="utf-8-sig")
    events = csv.writer(events_f)
    events.writerow(["time", "camera_id", "track_id", "frames_voted", "western", "western_conf",
                     "arabic", "arabic_as_western", "arabic_conf", "server_status", "decision_path",
                     "read_status", "governorate", "plate", "matches", "panel_id", "ingest_rtt_ms",
                     "e2e_ms", "frame_ref"])
    ev_lock = threading.Lock()
    pending_tracks: dict[str, object] = {}
    timing = {"detect": [], "read": [], "rtt": [], "e2e": []}

    def log_event(payload, status, res=None, rtt=None):
        t = pending_tracks.pop(payload["frame_ref"], None)
        e2e = None
        if t is not None and status == "ok":
            e2e = (time.time() - t.last_frame_ts) * 1000
            timing["e2e"].append(e2e)
        if rtt is not None:
            timing["rtt"].append(rtt)
        res = res or {}
        with ev_lock:
            events.writerow([
                datetime.now().isoformat(timespec="seconds"), payload["camera_id"], payload.get("_track_id"),
                payload["frames_voted"], payload["western"]["text"], payload["western"]["confidence"],
                payload["arabic"]["text"], payload["arabic"]["text"].translate(AR2W), payload["arabic"]["confidence"],
                status, res.get("decision_path"), res.get("read_status"), res.get("governorate_code"),
                res.get("plate_number"), ";".join(m["match_type"] for m in res.get("matches", [])),
                res.get("panel_id"), round(rtt, 1) if rtt else None, round(e2e, 1) if e2e else None,
                payload["frame_ref"]])
            events_f.flush()
        return t

    def on_result(payload, res, rtt):
        t = log_event(payload, "ok", res, rtt)
        if t is not None:
            t.server_result = res
        tag = "ALERT" if res.get("matches") else ("auto" if res.get("decision_path") == "auto_pass" else "review")
        print(f"[server] cam {payload['camera_id']} EN={payload['western']['text'] or '-'} "
              f"AR={payload['arabic']['text'].translate(AR2W) or '-'} -> {tag} "
              f"({res.get('read_status')}, rtt {rtt:.0f} ms)")

    def on_error(payload, msg):
        t = log_event(payload, "queued" if "unreachable" in msg or "server error" in msg else "rejected")
        if t is not None:
            t.server_result = {"error": msg}
        print(f"[server] {msg}")

    uplink = None if args.no_backend else Uplink(args.api, args.edge_key, run_dir.parent / "offline_queue.jsonl",
                                                  on_result, on_error)

    reported = [0]

    def report(t):
        reported[0] += 1
        stamp = datetime.fromtimestamp(t.last_frame_ts, tz=timezone.utc)
        eid = uuid.uuid4().hex[:12]
        frame_ref = (run_dir / "evidence" / f"{eid}_frame.jpg").relative_to(ROOT).as_posix()
        crop_ref = (run_dir / "evidence" / f"{eid}_crop.jpg").relative_to(ROOT).as_posix()
        cv2.imwrite(str(ROOT / frame_ref), t.best_frame)
        cv2.imwrite(str(ROOT / crop_ref), t.best_crop)
        x1, y1, x2, y2 = t.best_bbox
        payload = {"camera_id": t.camera_id, "captured_at": stamp.isoformat(), "frame_ref": frame_ref,
                   "crop_ref": crop_ref, "bbox": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
                   "yolo_confidence": round(t.best_det_conf, 4), "models": models, **t.result(),
                   "_track_id": t.track_id}
        pending_tracks[frame_ref] = t
        if uplink is None:
            t.server_result = {"error": "no backend"}
            log_event(payload, "local_only")
        else:
            uplink.send_async(payload)  # "_track_id" is ignored by the server (extra field)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *a: stop.set())
    last_seq = {cid: 0 for cid in cams}
    t_start = time.time()
    frames_done = 0

    while not stop.is_set():
        if args.max_seconds and time.time() - t_start > args.max_seconds:
            break
        if all(c.finished for c in cams.values()):
            break
        worked = False
        for cid, cam in cams.items():
            frame, seq, ts = cam.latest()
            if frame is None or seq == last_seq[cid]:
                continue
            last_seq[cid] = seq
            worked = True
            frames_done += 1
            frame = frame.copy()

            t0 = time.perf_counter()
            dets = detector.detect(frame)
            t1 = time.perf_counter()
            crops = [frame[y1:y2, x1:x2] for (x1, y1, x2, y2, _) in dets]
            reads = reader.read(crops)
            t2 = time.perf_counter()
            timing["detect"].append((t1 - t0) * 1000)
            if dets:
                timing["read"].append((t2 - t1) * 1000)

            items = [((x1, y1, x2, y2), c, en, ar, crop)
                     for (x1, y1, x2, y2, c), (en, ar), crop in zip(dets, reads, crops)]
            for t in tracker.update(cid, ts, frame, items):
                report(t)

            # ---------------- overlay ----------------
            view = frame
            for (x1, y1, x2, y2, c), (en, ar) in zip(dets, reads):
                cv2.rectangle(view, (x1, y1), (x2, y2), (255, 255, 255), 1)
            for t in tracker.active(cid):
                x1, y1, x2, y2 = t.bbox
                col, status = track_style(t) if t.reported else (COL_WAIT, f"reading x{t.hits}")
                cv2.rectangle(view, (x1, y1), (x2, y2), col, 3)
                r = t.result()
                put_label(view, f"#{t.track_id} EN:{r['western']['text'] or '-'} "
                                f"AR:{r['arabic']['text'].translate(AR2W) or '-'}", (x1, max(20, y1 - 26)), col)
                put_label(view, status, (x1, max(40, y1 - 4)), col)
            st = cam.status
            server = "NO BACKEND" if uplink is None else (
                "SERVER OK" if uplink.online else ("SERVER OFFLINE" if uplink.online is False else "SERVER ?"))
            q = uplink.pending() if uplink is not None and uplink.online is False else 0
            put_label(view, f"RaQeeb {cam.name}  {st.width}x{st.height}  cam {st.fps:.1f} fps  "
                            f"{server}{f'  queued {q}' if q else ''}", (10, 24), (255, 255, 255))
            hub.put(cid, view)
            if not args.no_window:
                h, w = view.shape[:2]
                s = min(1.0, 720 / h)
                cv2.imshow(f"RaQeeb {cam.name} (q = quit)", cv2.resize(view, (int(w * s), int(h * s))) if s < 1 else view)

        hub.health = {
            "cameras": {cid: {"name": c.name, "connected": c.status.connected, "mode": c.status.mode,
                              "fps": round(c.status.fps, 1), "frames": c.status.frames,
                              "reconnects": c.status.reconnects, "last_error": c.status.last_error}
                        for cid, c in cams.items()},
            "server_online": None if uplink is None else uplink.online,
            "sent": 0 if uplink is None else uplink.sent,
        }
        if not args.no_window:
            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
        if not worked:
            # waiting for a camera: show a status frame so the window/stream is never blank
            for cid, cam in cams.items():
                if cam.latest()[0] is None:
                    blank = np.zeros((360, 640, 3), np.uint8)
                    put_label(blank, f"{cam.name}: waiting for camera...", (20, 60), COL_REVIEW, 0.8)
                    put_label(blank, str(cam.source)[:60], (20, 100), (255, 255, 255), 0.6, 1)
                    if cam.status.last_error:
                        put_label(blank, cam.status.last_error[:70], (20, 140), COL_ALERT, 0.5, 1)
                    hub.put(cid, blank)
                    if not args.no_window:
                        cv2.imshow(f"RaQeeb {cam.name} (q = quit)", blank)
            time.sleep(0.01)

    # ---------------- shutdown ----------------
    for t in tracker.flush():
        report(t)
    if uplink is not None:
        uplink.close()
    for c in cams.values():
        c.stop()
    if not args.no_window:
        cv2.destroyAllWindows()
    events_f.close()

    def stats(v):
        if not v:
            return None
        a = np.array(v)
        return {"n": len(v), "median_ms": round(float(np.median(a)), 1), "p95_ms": round(float(np.percentile(a, 95)), 1),
                "max_ms": round(float(a.max()), 1)}

    summary = {
        "device": args.device, "models": models, "conf": args.conf, "imgsz": args.imgsz,
        "cameras": {cid: {"source": str(c.source), "frames": c.status.frames, "reconnects": c.status.reconnects}
                    for cid, c in cams.items()},
        "frames_processed": frames_done, "wall_time_s": round(time.time() - t_start, 1),
        "plates_reported": reported[0],
        "delivered_to_server": None if uplink is None else uplink.sent,
        "passed_through_offline_queue": None if uplink is None else uplink.queued,
        "still_queued_at_exit": None if uplink is None else uplink.pending(),
        "rejected_by_server": None if uplink is None else uplink.rejected,
        "timing_detect": stats(timing["detect"]), "timing_read_both_heads": stats(timing["read"]),
        "timing_ingest_rtt": stats(timing["rtt"]),
        "timing_last_frame_to_server_ack": stats(timing["e2e"]),
        "note": ("e2e = from the last frame of a tracked plate to the server's answer (decision + match + "
                 "alert push). A plate is reported after it leaves the view (1 s) or after 12 readings, "
                 "so the time from FIRST sighting is longer by design. Confidence is the uncalibrated "
                 "mean max-softmax used since the 27-10 live demo."),
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
