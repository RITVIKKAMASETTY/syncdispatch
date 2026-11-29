#!/usr/bin/env python3
"""HyperSpeed judge rerun (Step 7). Cross-platform; re-runs itself inside the project venv. Needs NO internet,
Redis, PostgreSQL or OSRM after setup: the benchmark reads only the tapes it builds, the configs and the local
map / matrix / model files, whose checksums are checked first.

  python3 scripts/judge.py                 check versions + checksums, rerun the S3 pair (seed 3000) of the frozen
                                           evaluation, audit both, compare with the saved frozen runs, open a report
  python3 scripts/judge.py --quick         a short demo pair on a development day (D1, seed 1) - not a final result
  python3 scripts/judge.py --seed 3004     another named S3 pair of the frozen set
  python3 scripts/judge.py --full          rerun the WHOLE frozen set into a new folder and compare every log
  add --no-browser to skip opening the report
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import platform
import sys
import time
import webbrowser
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VPY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve() and VPY.exists() and not os.environ.get("HS_SIM_NO_REEXEC"):
    os.execv(str(VPY), [str(VPY), __file__, *sys.argv[1:]])
sys.path.insert(0, str(ROOT / "backend"))
os.chdir(ROOT / "backend")
os.environ.setdefault("HS_ML_CONFIG", str(ROOT / "sim" / "ml-config-v2.json"))
os.environ.setdefault("HS_ML_MODELS_DIR", str(ROOT / "data" / "ml" / "models-v2"))
OUT = ROOT / "data" / "judge"


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def say(m):
    print(f"==> {m}", flush=True)


def versions() -> dict:
    import numpy
    import simpy
    out = {"python": platform.python_version(), "platform": platform.platform(), "machine": platform.machine(),
           "simpy": simpy.__version__, "numpy": numpy.__version__}
    try:
        import lightgbm
        out["lightgbm"] = lightgbm.__version__
    except ImportError:
        out["lightgbm"] = None
    return out


def check_inputs() -> dict:
    from app.sim import evaluation_v2 as EV2
    if not EV2.FREEZE_FILE.exists():
        say("no frozen v2 evaluation yet: only --quick is available")
        return {}
    rec = json.loads(EV2.FREEZE_FILE.read_text())
    now = EV2.current_checksums()
    bad = []
    for k in ("files", "data"):
        for f in sorted(set(rec[k]) | set(now[k])):
            if rec[k].get(f) != now[k].get(f):
                bad.append(f)
    if now["code_sha256"] != rec["code_sha256"]:
        bad.append("code")
    if bad:
        raise SystemExit("checksums differ from the frozen evaluation (refusing a judge rerun): " + ", ".join(bad[:10]))
    say(f"all frozen inputs match (commit {rec['commit'][:10]}, code {rec['code_sha256'][:12]})")
    return rec


def run_pair(scenario: str, seed: int, out: Path, final: bool) -> list[dict]:
    from app.sim.runner_v2 import run_one_v2
    res = []
    for pol in ("baseline", "P6"):
        t0 = time.time()
        r = run_one_v2(scenario, seed, pol, out_root=out, allow_final=final)
        res.append({"policy": pol, "dir": r["dir"], "wall_s": round(time.time() - t0, 1), "manifest": r["manifest"],
                    "kpis": r["kpis"], "step6": r["step6"], "audit": r["audit"]})
        say(f"{scenario} seed {seed} {pol}: {res[-1]['wall_s']} s, audit {'VALID' if r['audit']['valid'] else 'INVALID'}")
    if res[0]["manifest"]["tape_sha256"] != res[1]["manifest"]["tape_sha256"]:
        raise SystemExit("the two runs used different tapes: not a fair pair")
    return res


def compare_with_frozen(res: list[dict], rec: dict) -> list[dict]:
    from app.sim import evaluation_v2 as EV2
    have = EV2.existing(EV2.out_dir(rec)) if rec else {}
    out = []
    for r in res:
        m = r["manifest"]
        saved = have.get((m["scenario"], m["seed"], r["policy"]))
        if saved is None:
            out.append({"policy": r["policy"], "saved": None})
            continue
        s = json.loads((saved / "manifest.json").read_text())
        out.append({"policy": r["policy"], "saved": str(saved), "identical_event_log": s["event_log_sha256"] == m["event_log_sha256"],
                    "identical_kpis": json.loads((saved / "kpis.json").read_text()) == json.loads((Path(r["dir"]) / "kpis.json").read_text())})
    return out


def report_html(res: list[dict], same: list[dict], info: dict, path: Path) -> None:
    rows = [("On-time success (all attempts)", "step6", "success_on_time", "pct"),
            ("Delivered", "kpis", "delivered", "n"), ("Delivery time mean", "kpis", "delivery_time_s.mean", "min"),
            ("Delivery time p95", "kpis", "delivery_time_s.p95", "min"), ("Refused (capacity)", "kpis", "refused_capacity", "n"),
            ("Refused (stock)", "kpis", "refused_stock", "n"), ("Deferred", "step6", "deferred", "n"),
            ("Cost per successful order (INR)", "step6", "costs_inr.per_successful_order", "inr"),
            ("First-ETA error (formula)", "kpis", "eta_error_mean_abs_s", "min"),
            ("Customer ETA error (model)", "step6", "customer_eta_error_mean_abs_s", "min"),
            ("Orders per rider hour", "kpis", "orders_per_rider_hour", "x"), ("Utilisation", "kpis", "utilisation", "pct"),
            ("Safety violations", "kpis", "safety_violations", "n")]

    def get(d, k):
        for p in k.split("."):
            d = d.get(p) if isinstance(d, dict) else None
        return d

    def f(v, kind):
        if v is None:
            return "n/a"
        return {"pct": f"{v * 100:.1f}%", "min": f"{v / 60:.1f} min", "inr": f"₹{v:.1f}", "n": f"{v:.0f}",
                "x": f"{v:.2f}"}[kind]
    body = "".join(f"<tr><td>{html.escape(n)}</td>" + "".join(f"<td>{f(get(r[src], k), kind)}</td>" for r in res) + "</tr>"
                   for n, src, k, kind in rows)
    parts = res[0]["step6"].get("delivery_time_parts", {}).get("mean_s") or {}
    pb = res[1]["step6"].get("delivery_time_parts", {}).get("mean_s") or {}
    prow = "".join(f"<tr><td>{k.replace('_', ' ')}</td><td>{(parts.get(k) or 0) / 60:.2f}</td><td>{(pb.get(k) or 0) / 60:.2f}</td></tr>"
                   for k in parts)
    path.write_text(f"""<!doctype html><meta charset=utf-8><title>HyperSpeed judge rerun</title>
<style>body{{font:14px system-ui;margin:24px;max-width:960px}}td,th{{border-bottom:1px solid #ddd;padding:4px 10px;text-align:right}}
td:first-child,th:first-child{{text-align:left}}table{{border-collapse:collapse;margin:12px 0}}</style>
<h1>Judge rerun: {html.escape(info['scenario'])} seed {info['seed']}</h1>
<p><b>Recorded simulation</b> (ruleset v2) on one laptop; identical tapes for both policies (tape {res[0]['manifest']['tape_sha256'][:16]}).
Simulated data only - this does not prove real-world performance or safety.</p>
<table><tr><th>Measure</th><th>Baseline</th><th>Final method (P6)</th></tr>{body}</table>
<h2>Delivery time parts (mean minutes; they add up to the total)</h2>
<table><tr><th>Part</th><th>Baseline</th><th>P6</th></tr>{prow}</table>
<h2>Checks</h2><pre>{html.escape(json.dumps({'audits': [r['audit']['by_check'] or 'valid' for r in res], 'same_as_frozen_runs': same,
                                                    'versions': info['versions'], 'run_seconds': [r['wall_s'] for r in res]}, indent=1))}</pre>""")


def main():
    info = {"versions": versions(), "started": datetime.now(timezone.utc).isoformat()}
    say(f"Python {info['versions']['python']} on {info['versions']['platform']}")
    quick = "--quick" in sys.argv
    rec = {} if quick else check_inputs()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = OUT / f"{'quick' if quick else 'pair'}-{stamp}"
    if "--full" in sys.argv:
        if not rec:
            raise SystemExit("--full needs the frozen evaluation")
        from app.sim import evaluation_v2 as EV2
        from app.sim.runner_v2 import run_one_v2
        have = EV2.existing(EV2.out_dir(rec))
        diff = []
        for sc, d, p in EV2.jobs(rec["seeds"]):
            r = run_one_v2(sc, d, p, out_root=out, allow_final=True)
            saved = have.get((sc, d, p))
            same = saved is not None and json.loads((saved / "manifest.json").read_text())["event_log_sha256"] == r["manifest"]["event_log_sha256"]
            print(f"{sc} seed {d} {p}: {'identical' if same else 'DIFFERENT or missing'}", flush=True)
            if not same:
                diff.append((sc, d, p))
        say(f"full rerun: {len(EV2.jobs(rec['seeds'])) - len(diff)} identical, {len(diff)} different/missing {diff[:5]}")
        return
    scenario, seed = ("D1", int(arg("--seed", 1))) if quick else ("S3", int(arg("--seed", 3000)))
    if not quick and seed not in rec.get("seeds", []):
        raise SystemExit("--seed must be one of the frozen seeds")
    t0 = time.time()
    res = run_pair(scenario, seed, out, final=not quick)
    same = [] if quick else compare_with_frozen(res, rec)
    info.update(scenario=scenario, seed=seed)
    path = out / "judge-report.html"
    report_html(res, same, info, path)
    (out / "judge.json").write_text(json.dumps({"info": info, "same_as_frozen": same, "seconds": round(time.time() - t0, 1)},
                                               indent=1))
    say(f"report {path.relative_to(ROOT)} ({time.time() - t0:.0f} s)")
    for s in same:
        say(f"{s['policy']}: identical to the frozen run: {s.get('identical_event_log')}")
    if "--no-browser" not in sys.argv:
        webbrowser.open(path.as_uri())


if __name__ == "__main__":
    main()
