"""Step 4 fair comparison: paired runs on identical tapes, paired differences, 95 % paired bootstrap intervals,
side-by-side HTML and CSV reports, the frozen-evaluation record and target checks.

Rules carried out here:
* pairs are matched by (scenario, seed) and REFUSED unless both runs used the identical tape checksum;
* on-time success is reported both as relative % change and percentage points; a result passing only one meaning
  is "unresolved" for that target until the organisers say which meaning they use;
* delivery time is compared over all delivered orders AND over orders delivered by both methods; if completion
  (delivered share) gets worse, a delivery-time pass is "inconclusive";
* cost per delivered order must not be higher;
* nothing is hidden: every KPI difference is listed, including worse ones.
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import statistics as st
import subprocess
from pathlib import Path

import numpy as np

from app.sim.world import ROOT

EVAL_DIR = ROOT / "data" / "sim" / "evaluation"
FREEZE_FILE = ROOT / "sim" / "evaluation-freeze.json"
PLAN_FILE = ROOT / "sim" / "evaluation-plan.md"
FROZEN_INPUTS = ["sim/config.json", "sim/smart-dispatch.json", "sim/frozen-baseline.json", "sim/evaluation-plan.md",
                 "map/manifest.json", "backend/requirements.lock", "backend/requirements-dev.lock",
                 "frontend/package-lock.json"]
CODE_GLOBS = ["backend/app/**/*.py", "scripts/sim.py"]
KPI_ROWS = [("on_time_success", "On-time success (share of all attempts)"),
            ("delivery_time_s.mean", "Delivery time mean (s)"), ("delivery_time_s.median", "Delivery time median (s)"),
            ("delivery_time_s.p95", "Delivery time p95 (s)"), ("delivered", "Delivered"),
            ("refused_capacity", "Refused: capacity"), ("refused_stock", "Refused: stock"), ("unfinished", "Unfinished"),
            ("cost_per_delivered_inr", "Cost per delivered order (INR)"), ("orders_per_rider_hour", "Orders per paid rider hour"),
            ("utilisation", "Rider utilisation"), ("wait_for_rider_s.mean", "Wait for rider mean (s)"),
            ("packed_bag_wait_s.mean", "Packed-bag wait mean (s)"), ("batched_share", "Batched share of deliveries"),
            ("eta_error_mean_abs_s", "ETA error mean abs (s)"), ("stock_availability", "Stock availability"),
            ("workload_fairness.trips_per_sched_hour_cv", "Workload fairness CV"),
            ("safety_violations", "Safety violations"), ("dispatch_latency_s.p99", "Decision latency p99 (s)")]


def get(d: dict, dotted: str):
    for k in dotted.split("."):
        d = d.get(k) if isinstance(d, dict) else None
    return d


def sha256(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def bootstrap_ci(diffs: list[float], n: int = 10000, seed: int = 20261128) -> tuple[float | None, float | None]:
    """95 % paired bootstrap interval of the mean difference (fixed seed: the report is reproducible)."""
    if len(diffs) < 2:
        return (None, None)
    rng = np.random.default_rng(seed)
    a = np.asarray(diffs, dtype=float)
    means = a[rng.integers(0, len(a), size=(n, len(a)))].mean(axis=1)
    return float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def _orders(run_dir: str | None) -> dict[str, dict]:
    if not run_dir or not (Path(run_dir) / "orders.csv").exists():
        return {}
    with open(Path(run_dir) / "orders.csv") as f:
        return {r["id"]: r for r in csv.DictReader(f)}


def both_delivered(dir_a: str | None, dir_b: str | None) -> dict:
    """Delivery time over orders delivered by BOTH methods (averages over different order sets can mislead)."""
    a, b = _orders(dir_a), _orders(dir_b)
    common = [k for k in a if k in b and a[k]["outcome"] == b[k]["outcome"] == "DELIVERED"]
    if not common:
        return {"n": 0, "mean_a_s": None, "mean_b_s": None}
    da = [float(a[k]["delivered_t"]) - float(a[k]["t"]) for k in common]
    db = [float(b[k]["delivered_t"]) - float(b[k]["t"]) for k in common]
    return {"n": len(common), "mean_a_s": st.fmean(da), "mean_b_s": st.fmean(db)}


def paired(results_a: list[dict], results_b: list[dict]) -> dict:
    """results_*: entries from scripts/sim.py _job (scenario, seed, kpis, tape_sha256, dir)."""
    by_b = {(r["scenario"], r["seed"]): r for r in results_b}
    out: dict[str, dict] = {}
    for ra in sorted(results_a, key=lambda r: (r["scenario"], r["seed"])):
        rb = by_b.get((ra["scenario"], ra["seed"]))
        if rb is None:
            continue
        if ra["tape_sha256"] != rb["tape_sha256"]:
            raise SystemExit(f"{ra['scenario']} seed {ra['seed']}: tapes differ - not a fair pair")
        sc = out.setdefault(ra["scenario"], {"seeds": []})
        sc["seeds"].append({"seed": ra["seed"], "tape_sha256": ra["tape_sha256"], "a": ra["kpis"], "b": rb["kpis"],
                            "valid": [ra["valid"], rb["valid"]], "both": both_delivered(ra.get("dir"), rb.get("dir"))})
    for sc in out.values():
        sc["kpis"] = {}
        for key, _ in KPI_ROWS:
            pa = [get(x["a"], key) for x in sc["seeds"]]
            pb = [get(x["b"], key) for x in sc["seeds"]]
            pairs = [(x, y) for x, y in zip(pa, pb) if x is not None and y is not None]
            if not pairs:
                sc["kpis"][key] = None
                continue
            d = [y - x for x, y in pairs]
            lo, hi = bootstrap_ci(d)
            ma, mb = st.fmean(x for x, _ in pairs), st.fmean(y for _, y in pairs)
            sc["kpis"][key] = {"mean_a": ma, "mean_b": mb, "mean_diff": st.fmean(d), "ci95": [lo, hi],
                               "relative_pct": ((mb - ma) / ma * 100) if ma else None, "n": len(pairs)}
        common = [x["both"] for x in sc["seeds"] if x["both"]["n"]]
        sc["both_delivered"] = {"seeds": len(common),
                                "mean_a_s": st.fmean(c["mean_a_s"] for c in common) if common else None,
                                "mean_b_s": st.fmean(c["mean_b_s"] for c in common) if common else None}
        sc["targets"] = targets(sc)
    return out


def targets(sc: dict) -> dict:
    k = sc["kpis"]
    ot, dt, cost, deliv = (k.get("on_time_success"), k.get("delivery_time_s.mean"), k.get("cost_per_delivered_inr"),
                           k.get("delivered"))
    cost_ok = cost is not None and cost["mean_b"] <= cost["mean_a"] + 1e-9
    completion_worse = deliv is not None and deliv["mean_b"] < deliv["mean_a"]
    dt_pass = dt is not None and dt["relative_pct"] is not None and dt["relative_pct"] <= -15.0
    ot_rel = ot is not None and ot["relative_pct"] is not None and ot["relative_pct"] >= 20.0
    ot_pp = ot is not None and (ot["mean_b"] - ot["mean_a"]) * 100 >= 20.0
    if dt_pass and completion_worse:
        dt_status = "inconclusive (completion got worse)"
    else:
        dt_status = "pass" if dt_pass else "fail"
    ot_status = "pass (both meanings)" if ot_rel and ot_pp else ("unresolved (passes only the relative-% meaning)"
                                                               if ot_rel else ("unresolved (passes only the pp meaning)"
                                                                               if ot_pp else "fail"))
    overall_pass = cost_ok and (dt_status == "pass" or ot_status.startswith("pass"))
    unresolved = cost_ok and not overall_pass and ot_status.startswith("unresolved")
    return {"delivery_time_15pct": dt_status, "on_time_20pct": ot_status,
            "on_time_relative_pct": ot["relative_pct"] if ot else None,
            "on_time_pp": (ot["mean_b"] - ot["mean_a"]) * 100 if ot else None,
            "delivery_time_relative_pct": dt["relative_pct"] if dt else None,
            "cost_not_higher": cost_ok, "completion_worse": completion_worse,
            "overall": "pass" if overall_pass else ("unresolved" if unresolved else "fail")}


def write_reports(folder: Path, name: str, label_a: str, label_b: str, comp: dict) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    rows = []
    for scen, sc in sorted(comp.items()):
        for x in sc["seeds"]:
            for key, label in KPI_ROWS:
                rows.append({"scenario": scen, "seed": x["seed"], "kpi": key, label_a: get(x["a"], key),
                             label_b: get(x["b"], key), "tape_sha256": x["tape_sha256"]})
    f_csv = folder / f"{name}.csv"
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["scenario", "seed", "kpi", label_a, label_b, "tape_sha256"])
    w.writeheader()
    w.writerows(rows)
    f_csv.write_text(buf.getvalue())
    f_json = folder / f"{name}.json"
    f_json.write_text(json.dumps(comp, indent=1, default=str))
    h = [f"<!doctype html><meta charset=utf-8><title>{html.escape(name)}</title>",
         "<style>body{font:14px system-ui;margin:24px}td,th{border:1px solid #ddd;padding:4px 8px}"
         "table{border-collapse:collapse;margin:12px 0}.w{color:#b00}</style>",
         f"<h1>{html.escape(label_b)} vs {html.escape(label_a)} - paired on identical tapes</h1>",
         "<p>Synthetic simulation only: results apply to this simulation and its assumptions and do not prove "
         "real-world delivery or safety. 95% intervals: paired bootstrap of the mean difference.</p>"]
    for scen, sc in sorted(comp.items()):
        t = sc["targets"]
        h.append(f"<h2>{scen} ({len(sc['seeds'])} seeds)</h2><p>Targets: delivery time -15%: <b>{t['delivery_time_15pct']}</b>; "
                 f"on-time +20%: <b>{t['on_time_20pct']}</b> (relative {fmt(t['on_time_relative_pct'])}%, "
                 f"{fmt(t['on_time_pp'])} pp); cost not higher: <b>{t['cost_not_higher']}</b>; overall: <b>{t['overall']}</b></p>")
        h.append(f"<table><tr><th>KPI</th><th>{label_a}</th><th>{label_b}</th><th>difference</th><th>95% CI</th><th>relative</th></tr>")
        for key, label in KPI_ROWS:
            v = sc["kpis"].get(key)
            if v is None:
                continue
            h.append(f"<tr><td>{label}</td><td>{fmt(v['mean_a'])}</td><td>{fmt(v['mean_b'])}</td><td>{fmt(v['mean_diff'])}</td>"
                     f"<td>{fmt(v['ci95'][0])} .. {fmt(v['ci95'][1])}</td><td>{fmt(v['relative_pct'])}%</td></tr>")
        b = sc["both_delivered"]
        h.append(f"</table><p>Orders delivered by both: mean delivery {fmt(b['mean_a_s'])} s vs {fmt(b['mean_b_s'])} s "
                 f"({b['seeds']} seeds).</p><table><tr><th>seed</th><th>tape</th><th>valid</th>"
                 + "".join(f"<th>{k}</th>" for k in ("on_time_success", "delivery_time_s.mean", "cost_per_delivered_inr")) + "</tr>")
        for x in sc["seeds"]:
            h.append(f"<tr><td>{x['seed']}</td><td>{x['tape_sha256'][:12]}</td><td>{x['valid']}</td>" + "".join(
                f"<td>{fmt(get(x['a'], k))} → {fmt(get(x['b'], k))}</td>" for k in ("on_time_success", "delivery_time_s.mean",
                                                                                   "cost_per_delivered_inr")) + "</tr>")
        h.append("</table>")
    f_html = folder / f"{name}.html"
    f_html.write_text("\n".join(h))
    return [f_csv, f_json, f_html]


def fmt(v) -> str:
    if v is None:
        return "n/a"
    return f"{v:.4g}" if isinstance(v, float) else str(v)


# ---------------------------------------------------------------- frozen evaluation

def git(*a) -> str:
    return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True).stdout.strip()


def current_checksums() -> dict:
    files = {f: sha256(ROOT / f) for f in FROZEN_INPUTS}
    code = hashlib.sha256()
    for g in CODE_GLOBS:
        for p in sorted(ROOT.glob(g)):
            code.update(p.relative_to(ROOT).as_posix().encode())
            code.update(p.read_bytes())
    matrices = {}
    for prof in ("dry", "rain"):
        m = ROOT / "data" / "matrix" / prof / "manifest.json"
        matrices[prof] = sha256(m)
    return {"files": files, "code_sha256": code.hexdigest(), "matrices": matrices}


def uncommitted() -> list[str]:
    paths = FROZEN_INPUTS + ["backend/app", "scripts/sim.py"]
    return [l for l in git("status", "--porcelain", "--", *paths).splitlines() if l.strip()]


def freeze(policy: str, scenarios: list[str], seeds: list[int], approved_by: str) -> dict:
    if not PLAN_FILE.exists():
        raise SystemExit("write sim/evaluation-plan.md and get it approved first")
    dirty = uncommitted()
    if dirty:
        raise SystemExit("refusing to freeze with uncommitted inputs:\n  " + "\n  ".join(dirty))
    rec = {"policy": policy, "baseline": "baseline", "scenarios": scenarios, "seeds": seeds,
           "primary_scenario": "S3", "commit": git("rev-parse", "HEAD"), "approved_by": approved_by,
           **current_checksums()}
    FREEZE_FILE.write_text(json.dumps(rec, indent=1) + "\n")
    return rec


def check_frozen() -> dict:
    if not FREEZE_FILE.exists():
        raise SystemExit("no frozen evaluation (scripts/sim.py freeze-evaluation)")
    rec = json.loads(FREEZE_FILE.read_text())
    dirty = uncommitted()
    if dirty:
        raise SystemExit("refusing to evaluate: uncommitted changes to frozen inputs:\n  " + "\n  ".join(dirty))
    now = current_checksums()
    for k in ("files", "code_sha256", "matrices"):
        if now[k] != rec[k]:
            raise SystemExit(f"refusing to evaluate: {k} changed since the freeze")
    return rec
