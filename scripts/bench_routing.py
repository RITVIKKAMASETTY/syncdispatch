#!/usr/bin/env python3
"""Routing latency at different load levels (Step 2). Read-only against the project's OSRM servers.

Run with the project venv from backend/:
    cd backend && ../.venv/bin/python ../scripts/bench_routing.py [--seconds 8]

Measures two real request shapes through the application's OsrmRouting adapter (no breaker, no cache):
  * dispatch table: 30 candidate rider points + the store  ->  [store, customer]   (one call per profile)
  * route shape:    store -> customer with full geometry
at concurrency 1, 4, 16 and 32 for each profile, and prints median, p95, p99, max and throughput.
This does NOT prove the dispatch target at 500+ active orders (that needs the Step 3 simulator).
"""
from __future__ import annotations

import json
import os
import platform
import random
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.adapters.routing.osrm import OsrmRouting  # noqa: E402
from app.adapters.routing.points import PointRegistry  # noqa: E402
from app.config import get_settings, osrm_urls  # noqa: E402


def pct(v: list[float], q: float) -> float:
    s = sorted(v)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def laptop() -> str:
    def sh(cmd):
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
        except Exception:
            return "?"
    if sys.platform == "darwin":
        cpu = sh(["sysctl", "-n", "machdep.cpu.brand_string"])
        mem = int(sh(["sysctl", "-n", "hw.memsize"]) or 0) / 2**30
    else:
        cpu, mem = platform.processor(), 0
    return f"{cpu}, {os.cpu_count()} CPU threads, {mem:.0f} GB RAM, {platform.system()} {platform.release()}"


def main():
    seconds = float(sys.argv[sys.argv.index("--seconds") + 1]) if "--seconds" in sys.argv else 8.0
    s = get_settings()
    man = json.loads((ROOT / "map" / "manifest.json").read_text())
    osrm = OsrmRouting(osrm_urls(s), {p: man["osrm"][p]["data_version"] for p in ("dry", "rain")}, http_timeout_s=10)
    reg = PointRegistry.load(ROOT / "map", ROOT / "data")
    ids = reg.ids
    stores = [reg.get(i) for i in ("S1", "S2", "S3")]
    deliveries = [reg.get(i) for i in ids if i.startswith("D")]
    riders = [reg.get(i) for i in ids if i.startswith("RS-")] + deliveries[:200]
    print(f"Laptop: {laptop()}")
    print(f"OSRM {json.loads((ROOT / 'map' / 'tools.json').read_text())['osrm']['version']} (MLD), "
          f"{seconds:.0f} s per cell, Docker Desktop\n")
    print(f"{'request':<16}{'profile':<8}{'conc':>5}{'calls':>8}{'calls/s':>9}{'p50 ms':>9}{'p95 ms':>9}{'p99 ms':>9}{'max ms':>9}")
    results = []
    for kind in ("dispatch_table", "route_shape"):
        for prof in ("dry", "rain"):
            for conc in (1, 4, 16, 32):
                lat: list[float] = []
                errors = 0
                lock = threading.Lock()
                stop_at = time.perf_counter() + seconds

                def worker(seed: int):
                    nonlocal errors
                    rng = random.Random(seed)
                    while time.perf_counter() < stop_at:
                        st, dest = rng.choice(stores), rng.choice(deliveries)
                        t0 = time.perf_counter()
                        try:
                            if kind == "dispatch_table":
                                osrm.table(prof, rng.sample(riders, 30) + [st], [st, dest])
                            else:
                                osrm.route(prof, st, dest)
                            dt = (time.perf_counter() - t0) * 1000
                            with lock:
                                lat.append(dt)
                        except Exception:
                            with lock:
                                errors += 1

                threads = [threading.Thread(target=worker, args=(i,)) for i in range(conc)]
                t0 = time.perf_counter()
                [t.start() for t in threads]
                [t.join() for t in threads]
                wall = time.perf_counter() - t0
                row = {"request": kind, "profile": prof, "concurrency": conc, "calls": len(lat), "errors": errors,
                       "per_s": len(lat) / wall, "p50": statistics.median(lat), "p95": pct(lat, .95),
                       "p99": pct(lat, .99), "max": max(lat)}
                results.append(row)
                print(f"{kind:<16}{prof:<8}{conc:>5}{len(lat):>8}{row['per_s']:>9.0f}{row['p50']:>9.1f}"
                      f"{row['p95']:>9.1f}{row['p99']:>9.1f}{row['max']:>9.1f}" + (f"  errors={errors}" if errors else ""))
    out = ROOT / "data" / "bench" / f"routing-latency-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"laptop": laptop(), "seconds_per_cell": seconds, "results": results}, indent=1))
    print(f"\nSaved {out.relative_to(ROOT)}. Breaker timeout is 300 ms: compare p99/max against it.")
    print("This measures routing only. It does not prove the dispatch target at 500+ active orders.")


if __name__ == "__main__":
    main()
