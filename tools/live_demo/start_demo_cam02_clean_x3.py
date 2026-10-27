"""
RaQeeb - one-click launcher for the live demo (stdlib only).

Runs tools/live_demo/raqeeb_live_demo.py with the project's MAIN venv
(venv\\Scripts\\python.exe, where torch + ultralytics are installed), using the
CCTV-style test clip as a simulated live camera.

It only starts the demo script. It does not install, modify or delete anything.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / "venv" / "Scripts" / "python.exe"
DEMO = ROOT / "tools" / "live_demo" / "raqeeb_live_demo.py"
SOURCE = ROOT / "outputs" / "live_demo" / "clean_cam02_360p_x3.mp4"

print("=" * 60)
print(" RaQeeb live demo  -  simulated CCTV camera  CAM-02 CLEAN (360p, no noise, clip x3 = 56s)")
print("=" * 60)
for label, p in (("python", PY), ("demo", DEMO), ("source", SOURCE)):
    print(f" {label:7}: {p}  [{'OK' if p.exists() else 'MISSING'}]")
    if not p.exists():
        sys.exit(1)
print("-" * 60, flush=True)

sys.exit(subprocess.call([str(PY), str(DEMO), "--source", str(SOURCE)], cwd=str(ROOT)))
