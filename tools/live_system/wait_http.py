"""Wait until a URL answers 200 (used by the launcher). Exit 0 = up, 1 = timeout."""
import sys
import time
import urllib.request

url, timeout = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 40
t0 = time.time()
while time.time() - t0 < timeout:
    try:
        with urllib.request.urlopen(url, timeout=2) as r:
            if r.status == 200:
                print(f"up: {url}")
                sys.exit(0)
    except Exception:
        pass
    time.sleep(1)
print(f"TIMEOUT waiting for {url}")
sys.exit(1)
