"""Camera input for the live pipeline.

One background thread per camera keeps ONLY the latest frame, so slow
inference never builds up a backlog of stale frames (a live system must
look at "now", not at a queue from 10 seconds ago).

Sources:
  - IP Webcam (Android app) / any MJPEG over HTTP:  http://<phone-ip>:8080/video
    shorthand accepted: "192.168.1.5:8080"  -> http://192.168.1.5:8080/video
  - RTSP:          rtsp://user:pass@host:554/...
  - USB webcam:    0, 1, ...
  - Video file:    path/to/clip.mp4  (paced at the file's own FPS, like a camera)

If OpenCV cannot open an IP Webcam MJPEG stream (it happens on some
Windows OpenCV builds), the reader falls back to polling the app's
/shot.jpg snapshot endpoint. Disconnects are retried forever with backoff
(AD-8.1: a camera dropping off Wi-Fi is normal, not fatal).
"""
from __future__ import annotations

import re
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np


def normalize_source(src: str) -> str | int:
    s = src.strip()
    if s.isdigit():
        return int(s)
    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}(:\d+)?", s):  # bare ip[:port] -> IP Webcam video URL
        if ":" not in s:
            s += ":8080"
        return f"http://{s}/video"
    return s


def snapshot_url(src: str) -> str | None:
    """IP Webcam serves a single JPEG at /shot.jpg next to /video."""
    if isinstance(src, str) and src.startswith("http") and src.rstrip("/").endswith("/video"):
        return src.rstrip("/")[: -len("/video")] + "/shot.jpg"
    return None


@dataclass
class CameraStatus:
    connected: bool = False
    mode: str = "-"           # "stream" | "snapshot" | "file" | "device"
    frames: int = 0
    fps: float = 0.0
    reconnects: int = 0
    last_error: str = ""
    width: int = 0
    height: int = 0
    _fps_window: list = field(default_factory=list)


class CameraStream:
    def __init__(self, camera_id: int, source: str, name: str | None = None,
                 loop_file: bool = False, reconnect_max_delay: float = 10.0):
        self.camera_id = camera_id
        self.source = normalize_source(source)
        self.name = name or f"CAM-{camera_id:02d}"
        self.loop_file = loop_file
        self.reconnect_max_delay = reconnect_max_delay
        self.status = CameraStatus()
        self._lock = threading.Lock()
        self._frame: np.ndarray | None = None
        self._seq = 0
        self._ts = 0.0
        self._stop = threading.Event()
        self._finished = threading.Event()
        self._thread = threading.Thread(target=self._run, name=f"cam-{camera_id}", daemon=True)

    # ------------------------------------------------------------------ API
    def start(self) -> "CameraStream":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=3)

    @property
    def finished(self) -> bool:
        """True only for a non-looping file that reached its end."""
        return self._finished.is_set()

    def latest(self) -> tuple[np.ndarray | None, int, float]:
        with self._lock:
            return self._frame, self._seq, self._ts

    # ------------------------------------------------------------- internals
    def _publish(self, frame: np.ndarray) -> None:
        now = time.time()
        with self._lock:
            self._frame = frame
            self._seq += 1
            self._ts = now
        st = self.status
        st.frames += 1
        st.height, st.width = frame.shape[:2]
        st._fps_window.append(now)
        st._fps_window = [t for t in st._fps_window if now - t <= 2.0]
        st.fps = (len(st._fps_window) - 1) / max(1e-6, st._fps_window[-1] - st._fps_window[0]) if len(st._fps_window) > 1 else 0.0

    def _is_file(self) -> bool:
        return isinstance(self.source, str) and Path(self.source).exists()

    def _run(self) -> None:
        delay = 1.0
        snap = snapshot_url(self.source) if isinstance(self.source, str) else None
        failures_in_stream_mode = 0
        while not self._stop.is_set():
            try:
                if snap and failures_in_stream_mode >= 2:
                    self._run_snapshot(snap)
                else:
                    ok = self._run_capture()
                    if self._finished.is_set():
                        return
                    if not ok:
                        failures_in_stream_mode += 1
                delay = 1.0 if self.status.frames else delay
            except Exception as e:  # never let the thread die
                self.status.last_error = f"{type(e).__name__}: {e}"
            self.status.connected = False
            if self._stop.is_set():
                break
            self.status.reconnects += 1
            time.sleep(delay)
            delay = min(self.reconnect_max_delay, delay * 2)

    def _run_capture(self) -> bool:
        """Returns False if the source could not be opened at all."""
        is_file = self._is_file()
        cap = cv2.VideoCapture(self.source, cv2.CAP_FFMPEG) if isinstance(self.source, str) and not is_file \
            else cv2.VideoCapture(self.source)
        if not cap.isOpened():
            self.status.last_error = f"cannot open {self.source}"
            cap.release()
            return False
        self.status.mode = "file" if is_file else ("device" if isinstance(self.source, int) else "stream")
        self.status.connected = True
        self.status.last_error = ""
        period = 1.0 / (cap.get(cv2.CAP_PROP_FPS) or 25.0) if is_file else 0.0
        try:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                ok, frame = cap.read()
                if not ok or frame is None:
                    if is_file:
                        if self.loop_file:
                            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            continue
                        self._finished.set()
                    else:
                        self.status.last_error = "stream read failed (camera disconnected?)"
                    return True
                self._publish(frame)
                if period:
                    spare = period - (time.perf_counter() - t0)
                    if spare > 0:
                        time.sleep(spare)
        finally:
            cap.release()
        return True

    def _run_snapshot(self, url: str) -> None:
        self.status.mode = "snapshot"
        misses = 0
        while not self._stop.is_set():
            try:
                with urllib.request.urlopen(url, timeout=5) as r:
                    data = np.frombuffer(r.read(), dtype=np.uint8)
                frame = cv2.imdecode(data, cv2.IMREAD_COLOR)
                if frame is None:
                    raise ValueError("bad JPEG")
                self.status.connected = True
                self.status.last_error = ""
                misses = 0
                self._publish(frame)
            except Exception as e:
                misses += 1
                self.status.connected = False
                self.status.last_error = f"snapshot failed: {e}"
                if misses >= 3:
                    return
                time.sleep(0.5)
