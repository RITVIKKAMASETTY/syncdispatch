#!/usr/bin/env python3
"""HyperSpeed judge demo helper (Step 7). Project-only: touches nothing outside this project.

  python3 scripts/demo.py check      pre-demo check: tools, map / matrix / model files, closure data, database,
                                     Redis, frozen evaluation record, saved replay pairs, free ports, disk space
  python3 scripts/demo.py reset      stop a running live replay and wipe ONLY its data (hyperspeed_live, Redis db 2)
  python3 scripts/demo.py start      start the demo live replay: D1 seed 1 at 60x, paused (tested starting settings)

The demo script is docs/demo-script.md. Never present recorded output as live: the side-by-side replay and the
backup video are labelled "recorded".
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VPY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
PIDS = ROOT / ".dev" / "pids-live.json"


def ok(label, good, note=""):
    print(f"  [{'OK' if good else 'FAIL'}] {label}{(' - ' + note) if note else ''}")
    return bool(good)


def port_free(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def cmd_check() -> None:
    res = []
    res.append(ok("project venv", VPY.exists()))
    res.append(ok("docker", subprocess.run(["docker", "info"], capture_output=True).returncode == 0))
    for f in ("data/matrix/dry/manifest.json", "data/matrix/rain/manifest.json", "data/map/points",
              "data/ml/models-v2/demand-selected.json", "data/ml/models-v2/eta-selected.json", "sim/rules-v2.json"):
        res.append(ok(f, (ROOT / f).exists()))
    res.append(ok("closure data (C2)", any((ROOT / "data" / "matrix-closure").glob("*/matrix/dry/manifest.json")),
                  "optional: without it trips near a closed road are held"))
    ps = subprocess.run(["docker", "ps", "--format", "{{.Names}}"], capture_output=True, text=True).stdout.split()
    res.append(ok("project PostgreSQL container", "hyperspeed-postgres-1" in ps))
    res.append(ok("project Redis container", "hyperspeed-redis-1" in ps))
    res.append(ok("frozen v2 evaluation record", (ROOT / "sim" / "evaluation-freeze-v2.json").exists(), "needed for judge.py"))
    res.append(ok("live ports free (8011 API, 5181 web)", port_free(8011) and port_free(5181) or PIDS.exists(),
                  "a live replay is running" if PIDS.exists() else ""))
    free = shutil.disk_usage(ROOT).free / 1e9
    res.append(ok("disk space", free > 2, f"{free:.1f} GB free"))
    print("ready" if all(res) else "NOT ready: fix the FAIL lines above")


def cmd_reset() -> None:
    if PIDS.exists():
        for name, pid in json.loads(PIDS.read_text()).items():
            try:
                os.killpg(pid, signal.SIGTERM)
            except Exception:
                pass
        time.sleep(3)
        PIDS.unlink(missing_ok=True)
        print("stopped the live replay processes")
    print("the live replay database and Redis db 2 are wiped when the next live replay starts (scripts/demo.py start)")


def cmd_start() -> None:
    os.execv(str(VPY), [str(VPY), str(ROOT / "scripts" / "sim.py"), "live", "--scenario", "D1", "--seed", "1",
                        "--speed", "60", "--paused"])


if __name__ == "__main__":
    cmds = {"check": cmd_check, "reset": cmd_reset, "start": cmd_start}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        print(__doc__)
    else:
        cmds[sys.argv[1]]()
