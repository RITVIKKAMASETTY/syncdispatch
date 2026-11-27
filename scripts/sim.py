#!/usr/bin/env python3
"""HyperSpeed city simulator (Step 3). Cross-platform; re-runs itself inside the project venv.

  python3 scripts/sim.py tape    --scenario S1 --seed 1 [--roster N]
  python3 scripts/sim.py run     --scenario S3 --seed 1 --policy baseline [--roster N]
  python3 scripts/sim.py runs    --scenarios S1,S2,S3,S4,S5,S6 --seeds 1-20 [--policy baseline] [--jobs 4] [--name NAME]
                                 [--config EXPERIMENT.json]   (experiments only; never the frozen baseline)
  python3 scripts/sim.py roster  --sizes 120,160,200,240,280 --seeds 1-5 [--scenario S1]
  python3 scripts/sim.py freeze  --roster N --window-min 15 --decided-by "..."
  python3 scripts/sim.py compare --policies baseline,test-nearest --scenario S1 --seeds 1-5
  python3 scripts/sim.py audit   data/sim/runs/<run_id>
  python3 scripts/sim.py live    --scenario S1 --seed 1 --speed 60 [--paused] [--no-browser]
                                 (live replay: separate database/Redis db/ports; see README)

Seeds: development 1-20; training 100-199 need --training; final evaluation 1000-1009 are refused in Step 3.
Windows: py scripts\\sim.py ...
"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VPY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve() and VPY.exists() and not os.environ.get("HS_SIM_NO_REEXEC"):
    os.execv(str(VPY), [str(VPY), __file__, *sys.argv[1:]])
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")

KEYS = [("on_time_success", "pct"), ("delivery_time_s.median", "min"), ("delivery_time_s.p95", "min"),
        ("wait_for_rider_s.mean", "min"),
        ("eta_error_mean_abs_s", "min"), ("refused_capacity", "n"), ("refused_stock", "n"), ("unfinished", "n"),
        ("orders_per_rider_hour", "x"), ("utilisation", "pct"), ("cost_per_delivered_inr", "inr"),
        ("safety_violations", "n"), ("dispatch_latency_s.p99", "ms")]


def arg(name: str, default=None):
    if name in sys.argv:
        return sys.argv[sys.argv.index(name) + 1]
    return default


def seeds_arg(s: str) -> list[int]:
    out = []
    for part in s.split(","):
        if "-" in part:
            a, b = part.split("-")
            out += list(range(int(a), int(b) + 1))
        else:
            out.append(int(part))
    return out


def get(d: dict, dotted: str):
    for k in dotted.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def fmt(v, kind):
    if v is None:
        return "n/a"
    return {"pct": f"{v * 100:.1f}%", "min": f"{v / 60:.1f}m", "inr": f"₹{v:.0f}", "ms": f"{v * 1000:.1f}ms",
            "n": f"{v:.0f}" if float(v).is_integer() else f"{v:.1f}", "x": f"{v:.2f}"}[kind]


def _job(a):
    from app.sim.runner import run_one
    scenario, seed, policy, roster, training, *rest = a
    config = Path(rest[0]) if rest and rest[0] else None
    r = run_one(scenario, seed, policy, roster, allow_training=training, config_path=config)
    return {"scenario": scenario, "seed": seed, "policy": policy, "roster": roster, "dir": r.get("dir"),
            "kpis": r["kpis"], "valid": r["audit"]["valid"], "violations": r["audit"]["by_check"],
            "wall_s": r["manifest"]["wall_seconds"], "max_active": r["manifest"]["max_active_orders"],
            "tape_sha256": r["manifest"]["tape_sha256"], "event_log_sha256": r["manifest"]["event_log_sha256"],
            "hourly": r["hourly"], "conservation": r["manifest"]["stock_conservation"]["balanced"]}


def run_many(jobs: list[tuple], n: int) -> list[dict]:
    """Run jobs in worker processes. A job whose worker dies (memory pressure) or that hits an I/O error (for
    example a briefly disconnected drive) is run again in this process, up to 3 times; the batch never silently
    drops a seed - if a job still fails, the batch stops with that error. Runs are deterministic, so a retry
    produces the same result."""
    if n <= 1:
        return [_retry(j) for j in jobs]
    results: dict[int, dict] = {}
    retry: list[int] = []
    with ProcessPoolExecutor(max_workers=n) as ex:
        futs = {i: ex.submit(_job, j) for i, j in enumerate(jobs)}
        for i, f in futs.items():
            try:
                results[i] = f.result()
            except Exception as exc:  # BrokenProcessPool, OSError, ...
                print(f"  {jobs[i][0]} seed {jobs[i][1]} failed in a worker ({type(exc).__name__}: {exc}); will retry",
                      flush=True)
                retry.append(i)
    for i in retry:
        results[i] = _retry(jobs[i])
    return [results[i] for i in range(len(jobs))]


def _retry(job: tuple, attempts: int = 3) -> dict:
    for a in range(attempts):
        try:
            return _job(job)
        except OSError as exc:
            if a == attempts - 1:
                raise
            print(f"  I/O error on {job[0]} seed {job[1]} ({exc}); retrying in 10 s", flush=True)
            time.sleep(10)
    raise RuntimeError("unreachable")


def table(results: list[dict], group_keys=("scenario",)) -> str:
    from app.sim.metrics import summarize
    groups: dict = {}
    for r in results:
        groups.setdefault(tuple(r[k] for k in group_keys), []).append(r)
    lines = []
    head = " | ".join(group_keys) + " | n | valid | " + " | ".join(k for k, _ in KEYS)
    lines.append(head)
    for g, rs in sorted(groups.items()):
        cells = []
        for k, kind in KEYS:
            s = summarize([get(r["kpis"], k) for r in rs])
            cells.append("n/a" if s["mean"] is None else f"{fmt(s['mean'], kind)} ±{fmt(s['sd'], kind)}")
        lines.append(" | ".join(str(x) for x in g) + f" | {len(rs)} | {sum(r['valid'] for r in rs)}/{len(rs)} | " + " | ".join(cells))
    return "\n".join(lines)


def cmd_tape():
    from app.sim.runner import TAPES_DIR, check_seed, frozen_roster
    from app.sim.tape import build_tape
    from app.sim.world import build_world, load_config
    cfg, sha = load_config()
    seed = int(arg("--seed", 1))
    check_seed(seed, cfg, "--training" in sys.argv)
    roster = int(arg("--roster", 0)) or frozen_roster()
    t = build_tape(cfg, sha, arg("--scenario", "S1"), seed, roster, build_world())
    f = t.save(TAPES_DIR)
    print(json.dumps({"file": str(f.relative_to(ROOT)), "sha256": t.sha256, **t.notes}, indent=1))


def cmd_run():
    from app.sim.runner import run_one
    r = run_one(arg("--scenario", "S1"), int(arg("--seed", 1)), arg("--policy", "baseline"),
                int(arg("--roster", 0)) or None, allow_training="--training" in sys.argv)
    m, k = r["manifest"], r["kpis"]
    print(f"run {m['run_id']}: {m['wall_seconds']} s, audit {'VALID' if m['audit_valid'] else 'INVALID'}, "
          f"max active {m['max_active_orders']}, saved {r['dir']}")
    for key, kind in KEYS:
        print(f"  {key:<28} {fmt(get(k, key), kind)}")
    if not m["audit_valid"]:
        print("  audit violations:", r["audit"]["by_check"])


def cmd_runs():
    scen = arg("--scenarios", "S1").split(",")
    seeds = seeds_arg(arg("--seeds", "1-20"))
    policy = arg("--policy", "baseline")
    roster = int(arg("--roster", 0)) or None
    config = arg("--config")  # an EXPERIMENT config (the official baseline uses sim/config.json)
    if config:  # relative paths are relative to the repository root (this script works from backend/)
        config = str(Path(config) if Path(config).is_absolute() else (ROOT / config).resolve())
    jobs = [(s, d, policy, roster, "--training" in sys.argv, config) for s in scen for d in seeds]
    t0 = time.time()
    res = run_many(jobs, int(arg("--jobs", min(4, os.cpu_count() or 2))))
    name = arg("--name", f"batch-{policy}-{'-'.join(scen)}-{seeds[0]}-{seeds[-1]}")
    out = ROOT / "data" / "sim" / "batches" / f"{name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"name": name, "wall_s": round(time.time() - t0, 1), "results": res}, indent=1))
    print(table(res))
    bad = [r for r in res if not r["valid"]]
    print(f"\n{len(res)} runs in {time.time() - t0:.0f} s; {len(res) - len(bad)} valid; saved {out.relative_to(ROOT)}")
    for r in bad:
        print(f"  INVALID {r['scenario']} seed {r['seed']}: {r['violations']}  ({r['dir']})")


def cmd_roster():
    sizes = [int(x) for x in arg("--sizes", "120,160,200,240,280").split(",")]
    seeds = seeds_arg(arg("--seeds", "1-5"))
    scenario = arg("--scenario", "S1")
    jobs = [(scenario, d, "baseline", n, False) for n in sizes for d in seeds]
    res = run_many(jobs, int(arg("--jobs", min(4, os.cpu_count() or 2))))
    out = ROOT / "data" / "sim" / "roster" / f"roster-{scenario}-{'-'.join(map(str, sizes))}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"sizes": sizes, "seeds": seeds, "scenario": scenario, "results": res}, indent=1))
    print(table(res, ("roster",)))
    print("\nRiders on duty by hour (seed %d):" % seeds[0])
    for n in sizes:
        r = next(x for x in res if x["roster"] == n and x["seed"] == seeds[0])
        print(f"  roster {n:>4}: " + " ".join(f"{h['hour']:02d}:{h['riders_on_duty']:>3}" for h in r["hourly"][:17]))
    print(f"\nsaved {out.relative_to(ROOT)}")


def cmd_freeze():
    from app.sim.runner import FROZEN
    from app.sim.world import load_config
    cfg, sha = load_config()
    roster = int(arg("--roster"))
    window = int(arg("--window-min", 15)) * 60
    if window != cfg["metrics"]["service_window_s"]:
        raise SystemExit("set metrics.service_window_s in sim/config.json to the chosen window first")
    FROZEN.write_text(json.dumps({"roster_size": roster, "service_window_s": window, "config_sha256": sha,
                                  "config_version": cfg["config_version"], "policy": "baseline",
                                  "decided_by": arg("--decided-by", "unspecified"),
                                  "frozen_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                  "rule": arg("--rule", "")}, indent=1) + "\n")
    print(f"frozen baseline written to {FROZEN.relative_to(ROOT)}")


def cmd_compare():
    from app.sim.metrics import relative_and_pp
    pols = arg("--policies", "baseline,test-nearest").split(",")
    scenario = arg("--scenario", "S1")
    seeds = seeds_arg(arg("--seeds", "1-5"))
    res = run_many([(scenario, d, p, None, False) for p in pols for d in seeds], int(arg("--jobs", 4)))
    print(table(res, ("policy",)))
    base = [r for r in res if r["policy"] == pols[0]]
    for p in pols[1:]:
        other = [r for r in res if r["policy"] == p]
        same_tapes = all(a["tape_sha256"] == b["tape_sha256"] for a, b in zip(base, other))
        b_ot = sum(r["kpis"]["on_time_success"] for r in base) / len(base)
        o_ot = sum(r["kpis"]["on_time_success"] for r in other) / len(other)
        d = relative_and_pp(b_ot, o_ot)
        print(f"\n{p} vs {pols[0]} on identical tapes ({same_tapes}): on-time {o_ot * 100:.1f}% vs {b_ot * 100:.1f}% "
              f"= {d['relative_pct']:+.1f}% relative, {d['pp']:+.1f} percentage points; "
              f"20% target: {'PASS' if d['relative_pct'] is not None and d['relative_pct'] >= 20 else 'FAIL'}")


def cmd_audit():
    import gzip
    from app.sim.audit import audit
    d = Path(sys.argv[2])
    events = [json.loads(line) for line in gzip.decompress((d / "events.jsonl.gz").read_bytes()).splitlines()]
    a = audit(events)
    print(json.dumps({k: v for k, v in a.items() if k != "examples"}, indent=1))
    if not a["valid"]:
        print("examples:", json.dumps(a["examples"][:10], indent=1))
        sys.exit(1)


def cmd_live():
    from app.sim.live import launch
    speed = float(arg("--speed", 60))
    if speed not in (1, 10, 60):
        raise SystemExit("--speed must be 1, 10 or 60")
    launch(arg("--scenario", "S1"), int(arg("--seed", 1)), speed, "--e2e" in sys.argv,
           open_browser="--no-browser" not in sys.argv, paused="--paused" in sys.argv)


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmds = {"tape": cmd_tape, "run": cmd_run, "runs": cmd_runs, "roster": cmd_roster, "freeze": cmd_freeze,
            "compare": cmd_compare, "audit": cmd_audit, "live": cmd_live}
    if sys.argv[1] not in cmds:
        raise SystemExit(f"unknown command {sys.argv[1]!r}; try: {', '.join(cmds)}")
    cmds[sys.argv[1]]()


if __name__ == "__main__":
    main()
