"""Edge -> server link with an offline queue (AD-8.1).

Every finished plate is POSTed to /api/v1/plate-reads/ingest. If the
server cannot be reached (network down, server restarting), the payload is
appended to a local JSONL queue and resent automatically every few seconds
- nothing is ever dropped. Resending is safe: the server is idempotent on
frame_ref. A 4xx answer (bad key, unknown camera) is NOT queued forever:
it is logged, because retrying cannot fix it.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


class Uplink:
    def __init__(self, api_base: str, edge_key: str, queue_path: Path, on_result=None, on_error=None):
        self.url = api_base.rstrip("/") + "/api/v1/plate-reads/ingest"
        self.edge_key = edge_key
        self.queue_path = Path(queue_path)
        self.on_result = on_result or (lambda payload, res, rtt: None)
        self.on_error = on_error or (lambda payload, msg: None)
        self.online = None          # unknown until the first call
        self.sent = self.queued = self.rejected = 0
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="uplink")
        self._stop = threading.Event()
        self._flusher = threading.Thread(target=self._flush_loop, daemon=True, name="uplink-flush")
        self._flusher.start()

    def pending(self) -> int:
        if not self.queue_path.exists():
            return 0
        with self._lock, open(self.queue_path, encoding="utf-8") as f:
            return sum(1 for line in f if line.strip())

    def send_async(self, payload: dict) -> None:
        self._pool.submit(self._send, payload, True)

    def _post(self, payload: dict) -> tuple[int, dict | str]:
        req = urllib.request.Request(
            self.url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-Edge-Key": self.edge_key},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    def _send(self, payload: dict, queue_on_fail: bool) -> bool:
        t0 = time.perf_counter()
        try:
            code, body = self._post(payload)
        except (urllib.error.URLError, OSError) as e:
            self.online = False
            if queue_on_fail:
                self._enqueue(payload)
            self.on_error(payload, f"server unreachable: {e}")
            return False
        rtt = (time.perf_counter() - t0) * 1000
        if code == 200:
            self.online = True
            self.sent += 1
            self.on_result(payload, body, rtt)
            return True
        if code >= 500:
            self.online = False
            if queue_on_fail:
                self._enqueue(payload)
            self.on_error(payload, f"server error {code}: {body}")
            return False
        self.online = True
        self.rejected += 1
        self.on_error(payload, f"rejected {code}: {body}")
        return True  # do not retry a 4xx

    def _enqueue(self, payload: dict) -> None:
        with self._lock:
            self.queue_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.queue_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
            self.queued += 1

    def _flush_loop(self) -> None:
        while not self._stop.wait(5.0):
            self.flush_once()

    def flush_once(self) -> int:
        with self._lock:
            if not self.queue_path.exists():
                return 0
            lines = [l for l in self.queue_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if not lines:
            return 0
        remaining, done = [], 0
        for i, line in enumerate(lines):
            if self._send(json.loads(line), queue_on_fail=False):
                done += 1
            else:
                remaining = lines[i:]
                break
        with self._lock:
            # keep anything appended while we were flushing
            current = [l for l in self.queue_path.read_text(encoding="utf-8").splitlines() if l.strip()]
            appended = current[len(lines):]
            self.queue_path.write_text("\n".join(remaining + appended) + ("\n" if remaining + appended else ""),
                                       encoding="utf-8")
        return done

    def close(self, timeout: float = 10.0) -> None:
        self._pool.shutdown(wait=True, cancel_futures=False)
        self.flush_once()
        self._stop.set()
