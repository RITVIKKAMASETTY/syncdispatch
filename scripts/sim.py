#!/usr/bin/env python3
"""HyperSpeed city simulator (Step 3). Cross-platform; re-runs itself inside the project venv.

  python3 scripts/sim.py tape    --scenario S1 --seed 1 [--roster N]
  python3 scripts/sim.py run     --scenario S3 --seed 1 --policy baseline [--roster N]
  python3 scripts/sim.py runs    --scenarios S1,S2,S3,S4,S5,S6 --seeds 1-20 [--policy baseline] [--jobs 4] [--name NAME]
                                 [--config EXPERIMENT.json]   (experiments only; never the frozen baseline)
  python3 scripts/sim.py roster  --sizes 120,160,200,240,280 --seeds 1-5 [--scenario S1]
  python3 scripts/sim.py freeze  --roster N --window-min 15 --decided-by "..."
  python3 scripts/sim.py compare --policies baseline,smart --scenarios S3 --seeds 1-20   (HTML + CSV report)
  python3 scripts/sim.py ablation --scenarios S3 --seeds 1-20                        (A..E feature comparison)
  python3 scripts/sim.py freeze-evaluation --approved-by "<name>"                     (after the plan is approved)
  python3 scripts/sim.py evaluate [--rerun]                                           (frozen, seeds 1000-1009)
  python3 scripts/sim.py explain data/sim/runs/<run_id> <order id>
  python3 scripts/sim.py audit   data/sim/runs/<run_id>
  python3 scripts/sim.py live    --scenario S1 --seed 1 --speed 60 [--paused] [--no-browser]
                                 (live replay: separate database/Redis db/ports; see README)

Step 6 (ruleset v2 - never compared with v1 runs):
  python3 scripts/sim.py tape-v2    --scenario S9 --seed 1                 (S1-S14, D1, S7X/S9X/S10X/S11X)
  python3 scripts/sim.py run-v2     --scenario S10 --seed 1 --policy baseline|P6|P6-noT|P6-noS
  python3 scripts/sim.py runs-v2    --scenarios S1,S7,S8 --seeds 1-20 --policies baseline,P6 [--jobs 4] [--estimate]
  python3 scripts/sim.py compare-v2 --policies baseline,P6 --scenarios S1-S5,S7-S14 --seeds 1-20 [--estimate]

Step 7 (frozen final evaluation, ruleset v2):
  python3 scripts/sim.py freeze-evaluation-v2 --approved-by "<name>"   (after the plan is approved and committed)
  python3 scripts/sim.py evaluate-v2 [--estimate] [--jobs 4]            (seeds 3000-3009; never overwrites a result)
  python3 scripts/sim.py report-v2                                       (tables from the saved runs)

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
    from app.sim.runner import RUNS_DIR, run_one
    scenario, seed, policy, roster, training, *rest = a
    config = Path(rest[0]) if rest and rest[0] else None
    final = len(rest) > 1 and rest[1]
    out_root = Path(rest[2]) if len(rest) > 2 and rest[2] else None
    r = run_one(scenario, seed, policy, roster, allow_training=training, config_path=config, allow_final=bool(final),
                out_root=out_root or RUNS_DIR)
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


def _pairs(pol_a: str, pol_b: str, scen: list[str], seeds: list[int], jobs: int, final=False, out_root=None):
    allj = [(sc, d, p, None, False, None, final, out_root) for p in (pol_a, pol_b) for sc in scen for d in seeds]
    res = run_many(allj, jobs)
    return [r for r in res if r["policy"] == pol_a], [r for r in res if r["policy"] == pol_b]


def cmd_compare():
    """Paired policies on identical tape checksums, side-by-side HTML + CSV (+ JSON) report."""
    from app.sim.evaluation import paired, write_reports
    pols = arg("--policies", "baseline,smart").split(",")
    scen = arg("--scenarios", arg("--scenario", "S3")).split(",")
    seeds = seeds_arg(arg("--seeds", "1-20"))
    a, b = _pairs(pols[0], pols[1], scen, seeds, int(arg("--jobs", 4)))
    comp = paired(a, b)
    name = arg("--name", f"compare-{pols[0]}-vs-{pols[1]}-{'-'.join(scen)}-{seeds[0]}-{seeds[-1]}")
    files = write_reports(ROOT / "data" / "sim" / "compare", name, pols[0], pols[1], comp)
    for sc, c in sorted(comp.items()):
        k, t = c["kpis"], c["targets"]
        print(f"{sc}: on-time {k['on_time_success']['mean_a'] * 100:.1f}% -> {k['on_time_success']['mean_b'] * 100:.1f}% "
              f"({t['on_time_relative_pct']:+.1f}% rel, {t['on_time_pp']:+.1f} pp); delivery mean "
              f"{t['delivery_time_relative_pct']:+.1f}%; cost not higher {t['cost_not_higher']}; overall {t['overall']}")
    print("reports:", *[str(f.relative_to(ROOT)) for f in files])


ABLATION = [("A", "baseline", "frozen baseline"), ("B", "B-store-choice", "A + new store choice"),
            ("C", "C-matching", "B + improved matching"), ("D", "D-jit", "C + just-in-time assignment"),
            ("E", "smart", "full method with batching"), ("E-noJIT", "smart-no-jit", "full method without JIT"),
            ("E-noBatch", "smart-no-batching", "full method without batching (same switches as D)")]


def cmd_ablation():
    """Feature comparisons on DEVELOPMENT seeds; every configuration and result is logged, failed ones included."""
    from app.sim.metrics import summarize
    scen = arg("--scenarios", "S3").split(",")
    seeds = seeds_arg(arg("--seeds", "1-20"))
    variants = [v for v in ABLATION if v[0] != "E-noBatch"]  # identical to D; reported as D
    jobs = [(sc, d, pol, None, False) for _, pol, _ in variants for sc in scen for d in seeds]
    res = run_many(jobs, int(arg("--jobs", 4)))
    out = ROOT / "data" / "sim" / "ablation" / f"ablation-{'-'.join(scen)}-{seeds[0]}-{seeds[-1]}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"variants": ABLATION, "scenarios": scen, "seeds": seeds, "results": res}, indent=1))
    print("| variant | policy | meaning | runs valid | on-time | delivery mean (min) | p95 (min) | cost | batched | refused cap |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for tag, pol, meaning in ABLATION:
        rs = [r for r in res if r["policy"] == (pol if tag != "E-noBatch" else "D-jit")]
        g = lambda k: summarize([get(r["kpis"], k) for r in rs])  # noqa: E731
        print(f"| {tag} | {pol} | {meaning} | {sum(r['valid'] for r in rs)}/{len(rs)} | {g('on_time_success')['mean'] * 100:.1f}% "
              f"| {g('delivery_time_s.mean')['mean'] / 60:.1f} | {g('delivery_time_s.p95')['mean'] / 60:.1f} "
              f"| ₹{g('cost_per_delivered_inr')['mean']:.0f} | {(g('batched_share')['mean'] or 0) * 100:.1f}% "
              f"| {g('refused_capacity')['mean']:.0f} |")
    print(f"saved {out.relative_to(ROOT)}")


def cmd_freeze_evaluation():
    from app.sim.evaluation import freeze
    rec = freeze(arg("--policy", "smart"), arg("--scenarios", "S1,S2,S3,S4,S5,S6").split(","),
                 seeds_arg(arg("--seeds", "1000-1009")), arg("--approved-by", "unspecified"))
    print(json.dumps({k: rec[k] for k in ("policy", "scenarios", "seeds", "commit", "code_sha256")}, indent=1))
    print("frozen: sim/evaluation-freeze.json (commit it before running evaluate)")


def cmd_evaluate():
    """Frozen evaluation on the reserved final seeds: refuses changed or uncommitted inputs and never overwrites."""
    from app.sim.evaluation import EVAL_DIR, check_frozen, paired, write_reports
    rec = check_frozen()
    label = arg("--label", "final")
    rerun = "--rerun" in sys.argv
    name = f"{label}{'-rerun' if rerun else ''}-{rec['commit'][:10]}"
    folder = EVAL_DIR / name
    if folder.exists():
        raise SystemExit(f"{folder.relative_to(ROOT)} exists: results are never overwritten (use --rerun or a new --label)")
    folder.mkdir(parents=True)
    scen = arg("--scenarios", ",".join(rec["scenarios"])).split(",")
    if not set(scen) <= set(rec["scenarios"]):
        raise SystemExit(f"--scenarios must be a subset of the frozen scenarios {rec['scenarios']}")
    a, b = _pairs("baseline", rec["policy"], scen, rec["seeds"], int(arg("--jobs", 4)), final=True,
                  out_root=str(folder / "runs"))
    comp = paired(a, b)
    (folder / "freeze.json").write_text(json.dumps(rec, indent=1))
    write_reports(folder, name, "baseline", rec["policy"], comp)
    for sc, c in sorted(comp.items()):
        print(sc, json.dumps(c["targets"]))
    print(f"saved {folder.relative_to(ROOT)} ({'RERUN for verification' if rerun else 'first result'})")


def cmd_explain():
    """Why one order's decision happened: python3 scripts/sim.py explain data/sim/runs/<run_id> <order id>"""
    import gzip
    d, oid = Path(sys.argv[2]), sys.argv[3]
    f = d / "explanations.jsonl.gz"
    if not f.exists():
        raise SystemExit("no explanations in this run (baseline runs make immediate longest-idle offers)")
    for line in gzip.decompress(f.read_bytes()).splitlines():
        e = json.loads(line)
        if e["order"] == oid:
            print(json.dumps(e, indent=1))
            return
    raise SystemExit(f"order {oid} has no recorded decision in {d}")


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


V2_ALL = ["S1", "S2", "S3", "S4", "S5", "S7", "S8", "S9", "S10", "S11", "S12", "S13", "S14"]


def scen_v2(spec: str) -> list[str]:
    from app.sim.tape_v2 import SCENARIOS_V2
    out = []
    for part in spec.split(","):
        if part == "dev":
            out += V2_ALL
        elif "-" in part:
            a, b = part.split("-")
            out += [f"S{i}" for i in range(int(a[1:]), int(b[1:]) + 1) if f"S{i}" != "S6"]
        else:
            out.append(part)
    bad = [x for x in out if x not in SCENARIOS_V2]
    if bad:
        raise SystemExit(f"unknown v2 scenarios {bad}")
    return out


def _job_v2(a):
    from app.sim.runner_v2 import RUNS_DIR_V2, run_one_v2
    scenario, seed, policy, training = a
    r = run_one_v2(scenario, seed, policy, allow_training=training, out_root=RUNS_DIR_V2)
    return {"scenario": scenario, "seed": seed, "policy": policy, "ruleset": "v2", "dir": r.get("dir"), "kpis": r["kpis"],
            "step6": r["step6"], "valid": r["audit"]["valid"], "violations": r["audit"]["by_check"],
            "wall_s": r["manifest"]["wall_seconds"], "tape_sha256": r["manifest"]["tape_sha256"],
            "event_log_sha256": r["manifest"]["event_log_sha256"], "hourly": r["hourly"],
            "conservation": r["manifest"]["stock_conservation"]["balanced"]}


def _estimate_v2(jobs: list, n: int) -> None:
    """Estimated run time from the newest saved v2 runs of the same scenarios (never runs anything)."""
    import statistics
    from app.sim.runner_v2 import RUNS_DIR_V2
    walls: dict = {}
    for m in RUNS_DIR_V2.glob("*/manifest.json") if RUNS_DIR_V2.exists() else []:
        d = json.loads(m.read_text())
        walls.setdefault((d["scenario"], d["policy"]), []).append(d["wall_seconds"])
    est, unknown = 0.0, 0
    for sc, _seed, pol, _t in jobs:
        w = walls.get((sc, pol))
        if w:
            est += statistics.median(w)
        else:
            unknown += 1
    print(f"{len(jobs)} runs on {n} workers: about {est / max(1, n) / 60:.0f} min from saved runs"
          + (f"; {unknown} runs have no saved timing yet (assume 2-6 min each on this laptop)" if unknown else ""))


def cmd_tape_v2():
    from app.sim.runner_v2 import TAPES_DIR_V2, check_seed_v2, load_rules_v2
    from app.sim.runner import frozen_roster
    from app.sim.tape_v2 import build_tape_v2
    from app.sim.world import build_world, load_config
    cfg, sha = load_config()
    rules, _ = load_rules_v2()
    seed = int(arg("--seed", 1))
    check_seed_v2(seed, rules, cfg, "--training" in sys.argv)
    t = build_tape_v2(cfg, sha, rules, arg("--scenario", "S7"), seed, int(arg("--roster", 0)) or frozen_roster(),
                      build_world())
    f = t.save(TAPES_DIR_V2)
    print(json.dumps({"file": str(f.relative_to(ROOT)), "sha256": t.sha256, **t.notes,
                      "disruptions": [d.get("type") for d in t.disruptions]}, indent=1))


def cmd_run_v2():
    r = _job_v2((arg("--scenario", "S7"), int(arg("--seed", 1)), arg("--policy", "baseline"), "--training" in sys.argv))
    k, k6 = r["kpis"], r["step6"]
    print(f"v2 {r['scenario']} seed {r['seed']} {r['policy']}: {r['wall_s']} s, audit {'VALID' if r['valid'] else 'INVALID'}"
          f" {r['violations'] or ''}, saved {r['dir']}")
    print(f"  success on time {fmt(k6['success_on_time'], 'pct')} (substitutes {fmt(k6['approved_substitute_on_time'], 'pct')},"
          f" splits {fmt(k6['split_complete_on_time'], 'pct')}); late {fmt(k6['late'], 'pct')}; unsuccessful {k6['unsuccessful']}")
    print(f"  rain minutes {k6['level_minutes']['rain']}; shortage minutes {k6['level_minutes']['shortage']}")
    print(f"  cost per successful order ₹{k6['costs_inr']['per_successful_order']}; transfers {k6['transfers']['by_state']}")


def cmd_runs_v2():
    scen = scen_v2(arg("--scenarios", "dev"))
    seeds = seeds_arg(arg("--seeds", "1-20"))
    pols = arg("--policies", "baseline,P6").split(",")
    jobs = [(sc, d, p, "--training" in sys.argv) for p in pols for sc in scen for d in seeds]
    n = int(arg("--jobs", 4))
    _estimate_v2(jobs, n)
    if "--estimate" in sys.argv:
        return
    res = run_many_v2(jobs, n)
    name = arg("--name", f"runs-v2-{'-'.join(pols)}-{seeds[0]}-{seeds[-1]}")
    out = ROOT / "data" / "sim" / "compare-v2" / f"{name}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([{k: v for k, v in r.items() if k != "hourly"} for r in res], indent=1, default=str))
    for p in pols:
        for sc in scen:
            rr = [r for r in res if r["policy"] == p and r["scenario"] == sc]
            ok = sum(1 for r in rr if r["valid"])
            on = [r["step6"]["success_on_time"] for r in rr if r["step6"]["success_on_time"] is not None]
            print(f"{p:<8} {sc:<5} runs {len(rr)} audit-valid {ok}  success on time "
                  f"{(sum(on) / len(on) * 100) if on else float('nan'):.1f}%")
    print("saved", out.relative_to(ROOT))


def run_many_v2(jobs: list[tuple], n: int) -> list[dict]:
    if n <= 1:
        return [_job_v2(j) for j in jobs]
    with ProcessPoolExecutor(max_workers=n) as ex:
        return list(ex.map(_job_v2, jobs))


def cmd_compare_v2():
    """Baseline vs proposed under ruleset v2 only (development seeds). NOT final results."""
    from app.sim.evaluation import paired, write_reports
    pols = arg("--policies", "baseline,P6").split(",")
    scen = scen_v2(arg("--scenarios", "dev"))
    seeds = seeds_arg(arg("--seeds", "1-20"))
    jobs = [(sc, d, p, False) for p in pols for sc in scen for d in seeds]
    n = int(arg("--jobs", 4))
    _estimate_v2(jobs, n)
    if "--estimate" in sys.argv:
        return
    res = run_many_v2(jobs, n)
    if {r["ruleset"] for r in res} != {"v2"}:
        raise SystemExit("refusing to compare runs of different rule versions")
    comp = paired([r for r in res if r["policy"] == pols[0]], [r for r in res if r["policy"] == pols[1]])
    files = write_reports(ROOT / "data" / "sim" / "compare-v2", arg("--name", f"v2-{pols[0]}-vs-{pols[1]}"), pols[0],
                          pols[1], comp)
    print("development comparison under ruleset v2 (not final results):", *[str(f.relative_to(ROOT)) for f in files])


def _eval_job(a):
    from app.sim.runner_v2 import run_one_v2
    scenario, seed, policy, out_root = a
    r = run_one_v2(scenario, seed, policy, out_root=Path(out_root), allow_final=True)
    return scenario, seed, policy, r["manifest"]["audit_valid"], r["manifest"]["wall_seconds"]


def cmd_freeze_evaluation_v2():
    from app.sim import evaluation_v2 as EV2
    who = arg("--approved-by")
    if not who:
        raise SystemExit("--approved-by is required (the person who approved sim/evaluation-plan-v2.md)")
    rec = EV2.freeze(list(range(3000, 3010)), who)
    print(f"frozen at {rec['commit'][:10]}: {rec['runs']} runs, code {rec['code_sha256'][:12]}; commit "
          "sim/evaluation-freeze-v2.json before evaluating")


def cmd_evaluate_v2():
    from app.sim import evaluation_v2 as EV2
    rec = EV2.check_frozen()
    if EV2.uncommitted() or EV2.git("status", "--porcelain", "--", "sim/evaluation-freeze-v2.json"):
        raise SystemExit("commit sim/evaluation-freeze-v2.json first")
    folder = EV2.out_dir(rec)
    have = EV2.existing(folder)
    todo = [(sc, d, p, str(folder / "runs")) for sc, d, p in EV2.jobs(rec["seeds"]) if (sc, d, p) not in have]
    print(f"{len(have)} runs already saved (kept, never overwritten); {len(todo)} to run into {folder.relative_to(ROOT)}")
    if "--estimate" in sys.argv or not todo:
        return
    with ProcessPoolExecutor(max_workers=int(arg("--jobs", 4))) as ex:
        for sc, d, p, valid, wall in ex.map(_eval_job, todo):
            print(f"{sc} seed {d} {p}: {wall:.0f} s, audit {'valid' if valid else 'INVALID'}", flush=True)
    cmd_report_v2()


def cmd_report_v2():
    from app.sim import evaluation_v2 as EV2
    rec = json.loads(EV2.FREEZE_FILE.read_text())
    rep = EV2.report(rec)
    print(json.dumps({"runs": f"{rep['runs_found']}/{rep['runs_expected']}", "primary_targets": rep["primary"],
                      "safety": rep["safety_target"], "eta_on_off": rep["eta_on_off"]}, indent=1, default=str))


def cmd_live():
    from app.sim.live import launch
    speed = float(arg("--speed", 60))
    if speed not in (1, 10, 60):
        raise SystemExit("--speed must be 1, 10 or 60")
    launch(arg("--scenario", "S1"), int(arg("--seed", 1)), speed, "--e2e" in sys.argv,
           open_browser="--no-browser" not in sys.argv, paused="--paused" in sys.argv,
           policy=arg("--policy", "baseline"))


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmds = {"tape": cmd_tape, "run": cmd_run, "runs": cmd_runs, "roster": cmd_roster, "freeze": cmd_freeze,
            "compare": cmd_compare, "audit": cmd_audit, "live": cmd_live, "ablation": cmd_ablation,
            "freeze-evaluation": cmd_freeze_evaluation, "evaluate": cmd_evaluate, "explain": cmd_explain,
            "tape-v2": cmd_tape_v2, "run-v2": cmd_run_v2, "runs-v2": cmd_runs_v2, "compare-v2": cmd_compare_v2,
            "freeze-evaluation-v2": cmd_freeze_evaluation_v2, "evaluate-v2": cmd_evaluate_v2, "report-v2": cmd_report_v2}
    if sys.argv[1] not in cmds:
        raise SystemExit(f"unknown command {sys.argv[1]!r}; try: {', '.join(cmds)}")
    cmds[sys.argv[1]]()


if __name__ == "__main__":
    main()
