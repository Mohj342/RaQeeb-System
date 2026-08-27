"""Multi-user labeling tool for plate crops (pilot version).

A single server on one machine, other annotators connect from their own
browsers over the local network. Each plate is labeled as two SEPARATE
fields (governorate code, plate number) rather than one hyphenated string,
with server-side validation on both. Images are reserved to whoever is
currently working on them so two annotators never see the same image at
once; a stale reservation (client vanished) expires after RESERVE_TIMEOUT
seconds and becomes available again.

Usage:
    python ai_engine/labeling_tool.py --crops-dir outputs/pilot_labeling/crops --port 8765
    python ai_engine/labeling_tool.py --crops-dir dirA,dirB,dirC --labels-json path/to/labels.json --port 8765

--crops-dir accepts a comma-separated list of directories - useful when
images from different preparation batches (legacy crops/, crops_batch2/,
a new large batch, ...) all need to be servable from one session without
copying files around. The same image filename is assumed not to repeat
across directories.

Labels save to --labels-json if given, else to <first crops-dir>/../labels.json
(immediately after every submission), as:
    {
      "image.jpg": {
        "governorate": "1",
        "plate_number": "152928",
        "annotator": "Ahmed",
        "status": "labeled",   # or "excluded"
        "timestamp": "2026-07-29T02:40:00"
      },
      ...
    }
"""
import argparse
import json
import re
import socket
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent

_parser = argparse.ArgumentParser()
_parser.add_argument("--crops-dir", default=str(ROOT / "outputs" / "ocr_eval" / "crops"),
                      help="comma-separated list of directories to serve crops from")
_parser.add_argument("--labels-json", default=None,
                      help="path to labels.json (default: <first crops-dir>/../labels.json)")
_parser.add_argument("--port", type=int, default=8765)
_parser.add_argument("--host", default="0.0.0.0")
_parser.add_argument("--backup-interval", type=int, default=5 * 60,
                      help="seconds between automatic labels.json backups (0 disables)")
_args = _parser.parse_args()

CROPS_DIRS = [Path(p.strip()) for p in _args.crops_dir.split(",") if p.strip()]
LABELS_PATH = Path(_args.labels_json) if _args.labels_json else CROPS_DIRS[0].parent / "labels.json"
BACKUP_DIR = LABELS_PATH.parent / "backups"
PORT = _args.port
HOST = _args.host
BACKUP_INTERVAL = _args.backup_interval
RESERVE_TIMEOUT = 5 * 60  # seconds - stale reservations become available again

MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

# in-memory reservation state: {filename: {"client_id": ..., "annotator": ..., "ts": epoch}}
_lock = threading.Lock()
_reservations = {}

# separate lock guarding the labels.json read-modify-write cycle. Two annotators
# submitting/excluding within milliseconds of each other must not interleave a
# load_labels() + save_labels() pair, or one's update silently overwrites the
# other's and/or the file gets corrupted mid-write. Kept separate from _lock
# (reservations) so the two concerns can't deadlock each other.
_labels_lock = threading.Lock()


def load_labels():
    if LABELS_PATH.exists():
        with open(LABELS_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_labels(labels):
    # atomic write: write to a temp file first, then os.replace() into place.
    # os.replace() is atomic on both Windows and POSIX (same volume), so a
    # reader (load_labels()) can never observe a partially-written file, even
    # if the process crashes mid-write - the old file stays intact until the
    # new one is fully flushed and the rename completes.
    import os
    tmp_path = LABELS_PATH.with_suffix(LABELS_PATH.suffix + ".tmp")
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(labels, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, LABELS_PATH)


def validate_governorate(value):
    if not re.fullmatch(r"\d{1,2}", value or ""):
        return False, "رقم المحافظة لازم يكون رقم فقط (1-2 خانة)"
    n = int(value)
    if not (1 <= n <= 22):
        return False, "رقم المحافظة لازم يكون بين 1 و22"
    return True, None


def validate_plate_number(value):
    if not re.fullmatch(r"\d{1,6}", value or ""):
        return False, "رقم اللوحة لازم يكون رقم فقط (1 إلى 6 خانات)"
    return True, None


def find_crop(filename):
    for d in CROPS_DIRS:
        p = d / filename
        if p.exists():
            return p
    return None


def all_crop_filenames():
    names = []
    seen = set()
    for d in CROPS_DIRS:
        for p in d.glob("*.jpg"):
            if p.name not in seen:
                seen.add(p.name)
                names.append(p.name)
    return sorted(names)


def release_stale_reservations():
    now = time.time()
    with _lock:
        stale = [f for f, r in _reservations.items() if now - r["ts"] > RESERVE_TIMEOUT]
        for f in stale:
            del _reservations[f]


def pick_next_image(client_id, annotator):
    release_stale_reservations()
    labels = load_labels()
    all_files = all_crop_filenames()
    now = time.time()
    with _lock:
        # if this client already holds a reservation, keep returning the same image
        for f, r in _reservations.items():
            if r["client_id"] == client_id:
                r["ts"] = now
                return f
        for f in all_files:
            if f in labels:
                continue
            if f in _reservations:
                continue
            _reservations[f] = {"client_id": client_id, "annotator": annotator, "ts": now}
            return f
    return None


def release_reservation(filename, client_id):
    with _lock:
        r = _reservations.get(filename)
        if r and r["client_id"] == client_id:
            del _reservations[filename]


PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<title>وسم اللوحات - نسخة تجريبية</title>
<style>
  body { font-family:'Segoe UI',Tahoma,sans-serif; background:#0f1115; color:#e6e6e6;
         display:flex; flex-direction:column; align-items:center; padding:30px; }
  #nameGate { background:#1a1d24; border-radius:12px; padding:30px; max-width:360px; text-align:center; }
  #nameGate input { font-size:18px; padding:10px; border-radius:8px; border:2px solid #2a2d35;
                     background:#0f1115; color:#e6e6e6; width:100%; margin:14px 0; text-align:center; }
  #nameGate button { font-size:16px; padding:10px 24px; border-radius:8px; border:none;
                      background:#2f855a; color:white; cursor:pointer; }
  #imgbox { background:#000; border-radius:10px; padding:10px; margin-bottom:16px; }
  img { max-width:520px; max-height:220px; display:block; }
  #fname { font-size:12px; color:#888; direction:ltr; margin-bottom:10px; }
  #progress { font-size:14px; color:#4fd1c5; margin-bottom:6px; }
  #who { font-size:12px; color:#666; margin-bottom:16px; }
  .fields { display:flex; gap:16px; margin-bottom:8px; }
  .field { display:flex; flex-direction:column; align-items:center; }
  .field label { font-size:12px; color:#999; margin-bottom:6px; }
  input.digitbox { font-size:22px; padding:10px 14px; border-radius:8px; border:2px solid #2a2d35;
          background:#1a1d24; color:#e6e6e6; direction:ltr; text-align:center; width:150px; }
  input.digitbox:focus { outline:none; border-color:#4fd1c5; }
  input.digitbox.invalid { border-color:#e53e3e; }
  .fieldhint { font-size:11px; color:#e53e3e; min-height:14px; margin-top:4px; text-align:center; }
  #err { color:#e53e3e; font-size:13px; min-height:18px; margin-top:8px; }
  .row { display:flex; gap:10px; margin-top:16px; }
  button { font-size:16px; padding:10px 20px; border-radius:8px; border:none; cursor:pointer; }
  #saveBtn { background:#2f855a; color:white; }
  #excludeBtn { background:#9b2c2c; color:white; }
  #done { font-size:20px; color:#4fd1c5; margin-top:40px; text-align:center; }
  .hint { font-size:12px; color:#777; margin-top:10px; text-align:center; }
  #app { display:none; flex-direction:column; align-items:center; }
</style>
</head>
<body>

<div id="nameGate">
  <div>اكتب اسمك عشان نربطه بالتسميات</div>
  <input id="annotatorInput" placeholder="اسمك">
  <button id="startBtn">ابدأ الوسم</button>
</div>

<div id="app">
  <div id="progress"></div>
  <div id="who"></div>
  <div id="imgbox"><img id="img" src=""></div>
  <div id="fname"></div>
  <div id="done" style="display:none">خلصت كل الصور المتاحة لك الحين! 🎉</div>
  <div class="fields" id="fieldsWrap">
    <div class="field">
      <label>رقم المحافظة (1-22)</label>
      <input class="digitbox" id="governorate" maxlength="2" inputmode="numeric">
      <div class="fieldhint" id="govHint"></div>
    </div>
    <div class="field">
      <label>رقم اللوحة (1-6 خانات)</label>
      <input class="digitbox" id="plate_number" maxlength="6" inputmode="numeric">
      <div class="fieldhint" id="plateHint"></div>
    </div>
  </div>
  <div id="err"></div>
  <div class="row">
    <button id="saveBtn">حفظ والتالي (Enter)</button>
    <button id="excludeBtn">استبعاد / غير واضح</button>
  </div>
  <div class="hint">Tab للتنقل بين الحقول، Enter للحفظ والانتقال للصورة التالية</div>
</div>

<script>
let clientId = localStorage.getItem('plate_labeler_client_id');
if (!clientId) {
  clientId = 'c_' + Math.random().toString(36).slice(2) + Date.now();
  localStorage.setItem('plate_labeler_client_id', clientId);
}
let annotator = localStorage.getItem('plate_labeler_annotator') || '';
let currentImage = null;

const nameGate = document.getElementById('nameGate');
const app = document.getElementById('app');
const annotatorInput = document.getElementById('annotatorInput');
const startBtn = document.getElementById('startBtn');
const govInput = document.getElementById('governorate');
const plateInput = document.getElementById('plate_number');
const govHint = document.getElementById('govHint');
const plateHint = document.getElementById('plateHint');
const errBox = document.getElementById('err');

// live validation while typing, separate from the on-submit check
govInput.addEventListener('input', () => {
  const v = govInput.value.trim();
  if (v === '') { govHint.textContent = ''; return; }
  if (!/^[0-9]+$/.test(v)) {
    govHint.textContent = 'أرقام فقط';
  } else if (parseInt(v, 10) < 1 || parseInt(v, 10) > 22) {
    govHint.textContent = 'لازم يكون بين 1 و22';
  } else {
    govHint.textContent = '';
  }
});

// plate_number: strip any non-digit character as it's typed, no letters allowed through
plateInput.addEventListener('input', () => {
  const cleaned = plateInput.value.replace(/[^0-9]/g, '');
  if (cleaned !== plateInput.value) {
    plateInput.value = cleaned;
    plateHint.textContent = 'أرقام فقط';
  } else {
    plateHint.textContent = '';
  }
});

function showApp() {
  nameGate.style.display = 'none';
  app.style.display = 'flex';
  loadNext();
}

if (annotator) {
  showApp();
} else {
  annotatorInput.focus();
}

startBtn.onclick = () => {
  const v = annotatorInput.value.trim();
  if (!v) { annotatorInput.focus(); return; }
  annotator = v;
  localStorage.setItem('plate_labeler_annotator', annotator);
  showApp();
};
annotatorInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') startBtn.click(); });

async function loadNext() {
  errBox.textContent = '';
  govHint.textContent = '';
  plateHint.textContent = '';
  govInput.classList.remove('invalid');
  plateInput.classList.remove('invalid');
  const r = await fetch(`/api/next?client_id=${encodeURIComponent(clientId)}&annotator=${encodeURIComponent(annotator)}`);
  const data = await r.json();
  if (!data.image) {
    document.getElementById('done').style.display = 'block';
    document.getElementById('imgbox').style.display = 'none';
    document.getElementById('fname').style.display = 'none';
    document.getElementById('fieldsWrap').style.display = 'none';
    document.querySelector('.row').style.display = 'none';
    document.getElementById('progress').textContent = '';
    return;
  }
  currentImage = data.image;
  document.getElementById('img').src = '/crop/' + encodeURIComponent(data.image);
  document.getElementById('fname').textContent = data.image;
  document.getElementById('progress').textContent = `متبقي: ${data.remaining} | موسوم: ${data.labeled_count}`;
  document.getElementById('who').textContent = `الأنوتيتر: ${annotator}`;
  govInput.value = data.prefill_governorate || '';
  plateInput.value = data.prefill_plate_number || '';
  govInput.focus();
}

async function submit() {
  errBox.textContent = '';
  govInput.classList.remove('invalid');
  plateInput.classList.remove('invalid');
  const body = {
    client_id: clientId,
    annotator: annotator,
    image: currentImage,
    governorate: govInput.value.trim(),
    plate_number: plateInput.value.trim(),
  };
  const r = await fetch('/api/submit', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify(body),
  });
  const data = await r.json();
  if (!data.ok) {
    errBox.textContent = data.error;
    if (data.field === 'governorate') govInput.classList.add('invalid');
    if (data.field === 'plate_number') plateInput.classList.add('invalid');
    (data.field === 'plate_number' ? plateInput : govInput).focus();
    return;
  }
  loadNext();
}

async function exclude() {
  await fetch('/api/exclude', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({client_id: clientId, annotator: annotator, image: currentImage}),
  });
  loadNext();
}

document.getElementById('saveBtn').onclick = submit;
document.getElementById('excludeBtn').onclick = exclude;

govInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); plateInput.focus(); }
});
plateInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { e.preventDefault(); submit(); }
});
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # quiet

    def _send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed_path = self.path.split("?")[0]
        query = {}
        if "?" in self.path:
            for part in self.path.split("?", 1)[1].split("&"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    query[k] = unquote(v)

        if parsed_path == "/" or parsed_path == "":
            body = PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed_path == "/api/next":
            client_id = query.get("client_id", "")
            annotator = query.get("annotator", "unknown")
            labels = load_labels()
            all_files = all_crop_filenames()
            image = pick_next_image(client_id, annotator)
            remaining_in_batch = sum(1 for f in all_files if f not in labels)
            self._send_json({
                "image": image,
                "remaining": remaining_in_batch,
                "labeled_count": len(labels),
                "prefill_governorate": "",
                "prefill_plate_number": "",
            })
            return

        if parsed_path.startswith("/crop/"):
            name = unquote(parsed_path[len("/crop/"):])
            fpath = find_crop(name) if ".." not in name else None
            if fpath is None:
                self.send_response(404)
                self.end_headers()
                return
            data = fpath.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(fpath.suffix.lower(), "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length)) if length else {}

        if self.path == "/api/submit":
            image = payload.get("image", "")
            client_id = payload.get("client_id", "")
            annotator = payload.get("annotator", "unknown")
            governorate = payload.get("governorate", "").strip()
            plate_number = payload.get("plate_number", "").strip()

            ok, err = validate_governorate(governorate)
            if not ok:
                self._send_json({"ok": False, "field": "governorate", "error": err})
                return
            ok, err = validate_plate_number(plate_number)
            if not ok:
                self._send_json({"ok": False, "field": "plate_number", "error": err})
                return

            with _labels_lock:
                labels = load_labels()
                labels[image] = {
                    "governorate": governorate,
                    "plate_number": plate_number,
                    "annotator": annotator,
                    "status": "labeled",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                save_labels(labels)
            release_reservation(image, client_id)
            self._send_json({"ok": True})
            return

        if self.path == "/api/exclude":
            image = payload.get("image", "")
            client_id = payload.get("client_id", "")
            annotator = payload.get("annotator", "unknown")
            with _labels_lock:
                labels = load_labels()
                labels[image] = {
                    "governorate": None,
                    "plate_number": None,
                    "annotator": annotator,
                    "status": "excluded",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
                save_labels(labels)
            release_reservation(image, client_id)
            self._send_json({"ok": True})
            return

        self.send_response(404)
        self.end_headers()


def backup_loop():
    import shutil
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    while True:
        time.sleep(BACKUP_INTERVAL)
        if not LABELS_PATH.exists():
            continue
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        dst = BACKUP_DIR / f"labels_{ts}.json"
        try:
            shutil.copy(LABELS_PATH, dst)
            print(f"[backup] {dst}")
        except Exception as e:
            print(f"[backup] failed: {e}")


def get_local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"
    finally:
        s.close()


def main():
    import shutil
    LABELS_PATH.parent.mkdir(parents=True, exist_ok=True)

    if LABELS_PATH.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        session_start_backup = BACKUP_DIR / f"labels_session_start_{ts}.json"
        shutil.copy(LABELS_PATH, session_start_backup)
        print(f"session-start snapshot: {session_start_backup}")

    if BACKUP_INTERVAL > 0:
        threading.Thread(target=backup_loop, daemon=True).start()
        print(f"auto-backup every {BACKUP_INTERVAL}s -> {BACKUP_DIR}")

    server = ThreadingHTTPServer((HOST, PORT), Handler)
    local_ip = get_local_ip()
    print(f"Labeling tool running.")
    print(f"  crops dirs: {[str(d) for d in CROPS_DIRS]}")
    print(f"  labels:     {LABELS_PATH}")
    print(f"  local:   http://localhost:{PORT}")
    print(f"  network: http://{local_ip}:{PORT}  (auto-detected - verify against Get-NetIPAddress if VPN is active)")
    server.serve_forever()


if __name__ == "__main__":
    main()
