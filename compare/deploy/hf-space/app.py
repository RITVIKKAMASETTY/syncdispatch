"""Hugging Face Space entry point (Gradio SDK, free CPU): HyperSpeed API with real road routing.

1. Unpacks the official OSRM image (osrm_fetch.py) and starts two routers on the bundled road data:
   dry on :5121, rain on :5122.
2. Serves the FastAPI app on :7860, the port the Space exposes.
If OSRM cannot start, the API still runs on its straight-line fallback and /api/health says so.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "backend"))
os.environ.setdefault("HS_OSRM_URL", "http://127.0.0.1:5121")
os.environ.setdefault("HS_OSRM_RAIN_URL", "http://127.0.0.1:5122")
os.environ.setdefault("HS_DB", "/tmp/hyperspeed.db")   # Space disk is wiped on restart; Postgres replaces this


def log(msg: str) -> None:
    print(f"[space] {msg}", flush=True)


def wait_up(url: str, seconds: float) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        try:
            urllib.request.urlopen(f"{url}/nearest/v1/driving/77.5946,12.9716", timeout=2)
            return True
        except Exception:
            time.sleep(0.5)
    return False


def start_osrm() -> list[subprocess.Popen]:
    procs: list[subprocess.Popen] = []
    try:
        from osrm_fetch import command, fetch
        t = time.time()
        root = fetch(Path(os.environ.get("HS_OSRM_HOME", "/tmp/osrm")))
        log(f"OSRM unpacked in {time.time() - t:.0f}s")
        for profile, port in [("dry", 5121), ("rain", 5122)]:
            p = subprocess.Popen(command(root, HERE / "osrm" / profile, port))
            procs.append(p)
            ok = wait_up(f"http://127.0.0.1:{port}", 60)
            log(f"OSRM {profile} on :{port}: {'up' if ok else 'NOT up, using fallback'}")
    except Exception as e:   # keep serving with straight-line routing
        log(f"OSRM unavailable ({e!r}): straight-line fallback")
    return procs


if __name__ == "__main__":
    procs = start_osrm()
    import uvicorn
    try:
        uvicorn.run("hs.api:app", host="0.0.0.0", port=int(os.environ.get("PORT", 7860)),
                    proxy_headers=True, forwarded_allow_ips="*")
    finally:
        for p in procs:
            p.terminate()
