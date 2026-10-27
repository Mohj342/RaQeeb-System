"""
RaQeeb - three simulated CCTV cameras at the same time (stdlib only).

Starts three copies of tools/live_demo/raqeeb_live_demo.py in parallel, each
reading its own clip ONCE (no looping), each in its own window placed side by
side, all sharing the same GPU - like three cameras wired to one server.

    CAM-01 : cctv_cam01.mp4        (720x1280, degraded, 5.6 s)
    CAM-02 : cctv_cam02_360p.mp4   (640x360, heavy noise/compression, 18.7 s)
    CAM-03 : clean_cam02_360p.mp4  (640x360, clean, 18.7 s)

It only starts the demo script. It does not install, modify or delete anything.
Each camera writes to its own new folder: outputs/live_demo/run_<time>_CAM-0X/
"""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / "venv" / "Scripts" / "python.exe"
DEMO = ROOT / "tools" / "live_demo" / "raqeeb_live_demo.py"
CLIPS = ROOT / "outputs" / "live_demo"

CAMS = [
    # name,    clip file,               window x, y, width
    ("CAM-01", "cctv_cam01.mp4",        0,   40, 300),
    ("CAM-02", "cctv_cam02_360p.mp4",   320, 40, 560),
    ("CAM-03", "clean_cam02_360p.mp4",  900, 40, 560),
]

print("=" * 60)
print(" RaQeeb - 3 simulated CCTV cameras on one machine")
print("=" * 60)
for p in (PY, DEMO):
    print(f" {p}  [{'OK' if p.exists() else 'MISSING'}]")
    if not p.exists():
        sys.exit(1)
for name, clip, *_ in CAMS:
    p = CLIPS / clip
    print(f" {name}: {p.name}  [{'OK' if p.exists() else 'MISSING'}]")
    if not p.exists():
        sys.exit(1)
print("-" * 60, flush=True)

procs = []
for name, clip, x, y, w in CAMS:
    cmd = [str(PY), str(DEMO), "--source", str(CLIPS / clip), "--cam-name", name,
           "--win-x", str(x), "--win-y", str(y), "--view-w", str(w)]
    procs.append((name, subprocess.Popen(cmd, cwd=str(ROOT))))
    print(f" started {name}", flush=True)
    time.sleep(0.3)

codes = [(name, p.wait()) for name, p in procs]
print("-" * 60)
for name, c in codes:
    print(f" {name}: exit code {c}")
sys.exit(max(c for _, c in codes))
