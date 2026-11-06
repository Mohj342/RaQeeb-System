"""Local MJPEG server for the annotated live view.

  GET /cameras/<id>/stream.mjpg   annotated frames, multipart/x-mixed-replace
  GET /health                     camera + uplink status as JSON

Bound to 127.0.0.1 by default: the dashboard never connects here directly;
the backend proxies it behind RBAC + audit (AD-8.2).
"""
from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import numpy as np

BOUNDARY = "frame"


class FrameHub:
    def __init__(self, jpeg_quality: int = 80, max_fps: float = 12.0):
        self._jpeg: dict[int, bytes] = {}
        self._cond = threading.Condition()
        self.quality, self.min_period = jpeg_quality, 1.0 / max_fps
        self.health: dict = {}

    def put(self, camera_id: int, frame: np.ndarray) -> None:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
        if ok:
            with self._cond:
                self._jpeg[camera_id] = buf.tobytes()
                self._cond.notify_all()

    def get(self, camera_id: int, timeout: float = 2.0) -> bytes | None:
        with self._cond:
            self._cond.wait(timeout)
            return self._jpeg.get(camera_id)


def make_server(hub: FrameHub, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):  # keep the console clean
            pass

        def do_GET(self):
            m = re.fullmatch(r"/cameras/(\d+)/stream\.mjpg", self.path.split("?")[0])
            if self.path == "/health":
                body = json.dumps(hub.health, ensure_ascii=False, default=str).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if not m:
                self.send_error(404)
                return
            cam = int(m.group(1))
            self.send_response(200)
            self.send_header("Content-Type", f"multipart/x-mixed-replace; boundary={BOUNDARY}")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            last = 0.0
            try:
                while True:
                    jpg = hub.get(cam)
                    if jpg is None:
                        continue
                    wait = hub.min_period - (time.time() - last)
                    if wait > 0:
                        time.sleep(wait)
                    last = time.time()
                    self.wfile.write(f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(jpg)}\r\n\r\n".encode())
                    self.wfile.write(jpg)
                    self.wfile.write(b"\r\n")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

    srv = ThreadingHTTPServer((host, port), Handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True, name="mjpeg-server").start()
    return srv
