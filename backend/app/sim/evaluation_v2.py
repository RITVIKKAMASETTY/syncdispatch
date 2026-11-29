"""Step 7 frozen final evaluation under ruleset v2 (seeds 3000-3009; backup set 4000-4009).

* `freeze` records the commit, the checksums of every input (configs, rules, plan, map, matrices incl. closure
  matrices, models, locks) and a hash of all code; it refuses uncommitted inputs.
* `run_all` refuses changed / uncommitted inputs (check_frozen) and NEVER overwrites a result: a run that already
  exists in the output folder is kept and skipped (the first result always stands); `--resume` only fills gaps.
* `report` pairs runs on identical tape checksums, reports every seed, means, paired differences, 95 % paired
  bootstrap intervals, all outcomes, both-delivered comparison, targets (pass / fail / unresolved / inconclusive),
  ablations, transfers on/off, ETA on/off (delivery must be identical), S6 speed, delivery-time parts and cost
  sensitivity. Ten seeds are a small sample; a mean pass whose interval includes no gain is weak evidence.
"""
from __future__ import annotations

import hashlib
import json
import statistics as st
from pathlib import Path

from app.sim import evaluation as EV
from app.sim.world import ROOT

EVAL_DIR = ROOT / "data" / "sim" / "evaluation-v2"
FREEZE_FILE = ROOT / "sim" / "evaluation-freeze-v2.json"
PLAN_FILE = ROOT / "sim" / "evaluation-plan-v2.md"
FROZEN_INPUTS = ["sim/config.json", "sim/smart-dispatch.json", "sim/frozen-baseline.json", "sim/rules-v2.json",
                 "sim/ml-config.json", "sim/ml-config-v2.json", "sim/evaluation-plan-v2.md", "map/manifest.json",
                 "backend/requirements.lock", "backend/requirements-dev.lock", "frontend/package-lock.json"]
CODE_GLOBS = ["backend/app/**/*.py", "scripts/sim.py", "scripts/judge.py"]
DATA_GLOBS = ["data/matrix/*/manifest.json", "data/matrix-closure/*/matrix/*/manifest.json",
              "data/ml/models-v2/*/manifest.json", "data/ml/models-v2/*.json"]
PRIMARY = "S3"
SECONDARY = ["S1", "S2", "S4", "S5", "S7", "S8", "S9", "S10", "S11", "S12", "S13", "S14", "S7X", "S9X", "S10X", "S11X"]
ABLATIONS = ["P6-noStore", "P6-noMatch", "P6-noJIT", "P6-noBatch", "P6-noS", "P4v2"]
TRANSFER_SCENARIOS = ["S5", "S13", "S14"]
FINAL = "P6"


def jobs(seeds: list[int]) -> list[tuple]:
    out = [(sc, d, p) for sc in [PRIMARY] + SECONDARY for d in seeds for p in ("baseline", FINAL)]
    out += [(PRIMARY, d, p) for d in seeds for p in ABLATIONS]
    out += [(sc, d, "P6-noT") for sc in TRANSFER_SCENARIOS for d in seeds]
    out += [(PRIMARY, d, "P6-noETA") for d in seeds]
    out += [("S6", d, p) for d in seeds for p in ("baseline", FINAL)]
    return out


def current_checksums() -> dict:
    files = {f: EV.sha256(ROOT / f) for f in FROZEN_INPUTS}
    code = hashlib.sha256()
    for g in CODE_GLOBS:
        for p in sorted(ROOT.glob(g)):
            code.update(p.relative_to(ROOT).as_posix().encode())
            code.update(p.read_bytes())
    data = {p.relative_to(ROOT).as_posix(): EV.sha256(p) for g in DATA_GLOBS for p in sorted(ROOT.glob(g))}
    return {"files": files, "code_sha256": code.hexdigest(), "data": data}


def uncommitted() -> list[str]:
    paths = [f for f in FROZEN_INPUTS if (ROOT / f).exists()] + ["backend/app", "scripts/sim.py", "scripts/judge.py"]
    return [ln for ln in EV.git("status", "--porcelain", "--", *paths).splitlines() if ln.strip()]


def freeze(seeds: list[int], approved_by: str) -> dict:
    if not PLAN_FILE.exists():
        raise SystemExit("write sim/evaluation-plan-v2.md and get it approved first")
    dirty = uncommitted()
    if dirty:
        raise SystemExit("refusing to freeze with uncommitted inputs:\n  " + "\n  ".join(dirty))
    rec = {"ruleset": "v2", "final_policy": FINAL, "baseline": "baseline", "primary": PRIMARY, "secondary": SECONDARY,
           "ablations": ABLATIONS, "transfer_scenarios": TRANSFER_SCENARIOS, "seeds": seeds,
           "backup_seeds": list(range(4000, 4010)), "runs": len(jobs(seeds)), "commit": EV.git("rev-parse", "HEAD"),
           "approved_by": approved_by, **current_checksums()}
    FREEZE_FILE.write_text(json.dumps(rec, indent=1) + "\n")
    return rec


def check_frozen() -> dict:
    if not FREEZE_FILE.exists():
        raise SystemExit("no frozen v2 evaluation (scripts/sim.py freeze-evaluation-v2)")
    rec = json.loads(FREEZE_FILE.read_text())
    dirty = uncommitted()
    if dirty:
        raise SystemExit("refusing to evaluate: uncommitted changes to frozen inputs:\n  " + "\n  ".join(dirty))
    now = current_checksums()
    for k in ("files", "code_sha256", "data"):
        if now[k] != rec[k]:
            diff = sorted(x for x in (set(now[k]) | set(rec[k])) if now[k].get(x) != rec[k].get(x)) if isinstance(now[k], dict) else [k]
            raise SystemExit(f"refusing to evaluate: {k} changed since the freeze: {diff[:8]}")
    return rec


def out_dir(rec: dict) -> Path:
    return EVAL_DIR / f"final-{rec['commit'][:10]}"


def existing(folder: Path) -> dict:
    found = {}
    for m in folder.glob("runs/*/manifest.json"):
        d = json.loads(m.read_text())
        found[(d["scenario"], d["seed"], d["policy"])] = m.parent
    return found


def summary(run_dir: Path) -> dict:
    m = json.loads((run_dir / "manifest.json").read_text())
    return {"scenario": m["scenario"], "seed": m["seed"], "policy": m["policy"], "dir": str(run_dir),
            "kpis": json.loads((run_dir / "kpis.json").read_text()), "step6": json.loads((run_dir / "step6.json").read_text()),
            "valid": m["audit_valid"], "violations": json.loads((run_dir / "audit.json").read_text())["by_check"],
            "tape_sha256": m["tape_sha256"], "event_log_sha256": m["event_log_sha256"], "wall_s": m["wall_seconds"],
            "conservation": m["stock_conservation"]["balanced"]}


def _s6(r: dict) -> dict:
    lat = r["kpis"]["dispatch_latency_s"]
    return {"p95_s": lat["p95"], "p99_s": lat["p99"], "max_s": lat["max"], "decisions": lat["decisions"],
            "wall_s": r["wall_s"]}


def report(rec: dict) -> dict:
    folder = out_dir(rec)
    runs = [summary(d) for d in existing(folder).values()]
    by = {}
    for r in runs:
        by.setdefault(r["policy"], []).append(r)
    rep: dict = {"ruleset": "v2", "commit": rec["commit"], "seeds": rec["seeds"], "runs_found": len(runs),
                 "runs_expected": rec["runs"], "note": "10 seeds is a small sample; a mean pass whose 95 % interval "
                 "includes no gain is weak evidence. Development and training seeds were never mixed in."}
    base = [r for r in by.get("baseline", []) if r["scenario"] != "S6"]
    fin = [r for r in by.get(FINAL, []) if r["scenario"] != "S6"]
    comp = EV.paired(base, fin)
    for sc, c in comp.items():
        c["step6"] = {}
        for key in ("success_on_time", "approved_substitute_on_time", "split_complete_on_time", "late",
                    "costs_inr.per_successful_order", "customer_eta_error_mean_abs_s", "formula_eta_error_mean_abs_s",
                    "deferred", "intake_paused", "unsuccessful.CANCELLED", "unsuccessful.PARTIAL",
                    "unsuccessful.REFUSED_STOCK", "unsuccessful.REFUSED_CAPACITY", "unsuccessful.UNFINISHED"):
            pa = {r["seed"]: EV.get(r["step6"], key) for r in base if r["scenario"] == sc}
            pb = {r["seed"]: EV.get(r["step6"], key) for r in fin if r["scenario"] == sc}
            pairs = [(pa[s], pb[s]) for s in sorted(pa) if s in pb and pa[s] is not None and pb[s] is not None]
            if pairs:
                d = [y - x for x, y in pairs]
                c["step6"][key] = {"mean_a": st.fmean(x for x, _ in pairs), "mean_b": st.fmean(y for _, y in pairs),
                                   "mean_diff": st.fmean(d), "ci95": list(EV.bootstrap_ci(d))}
        parts_a = [r["step6"].get("delivery_time_parts", {}).get("mean_s") for r in base if r["scenario"] == sc]
        parts_b = [r["step6"].get("delivery_time_parts", {}).get("mean_s") for r in fin if r["scenario"] == sc]
        c["delivery_time_parts"] = {"baseline": _mean_dict(parts_a), FINAL: _mean_dict(parts_b)}
        c["eta_target_customer_eta_below_120s"] = (c["step6"].get("customer_eta_error_mean_abs_s") or {}).get("mean_b")
        c["cost_sensitivity"] = _cost_sensitivity([r for r in base if r["scenario"] == sc],
                                                  [r for r in fin if r["scenario"] == sc])
    rep["comparison"] = comp
    rep["primary"] = comp.get(PRIMARY, {}).get("targets")
    abl = {}
    full = {r["seed"]: r for r in fin if r["scenario"] == PRIMARY}
    for name in ABLATIONS:
        xs = [r for r in by.get(name, []) if r["scenario"] == PRIMARY]
        abl[name] = EV.paired([full[r["seed"]] for r in xs if r["seed"] in full], xs).get(PRIMARY, {}).get("kpis")
    rep["ablations_vs_final_on_S3"] = abl
    rep["ablation_note"] = "Each row removes one part from the final method. Effects may not add up and are not proof of a single cause."
    tr = {}
    for sc in TRANSFER_SCENARIOS:
        xs = [r for r in by.get("P6-noT", []) if r["scenario"] == sc]
        on = {r["seed"]: r for r in fin if r["scenario"] == sc}
        tr[sc] = EV.paired(xs, [on[r["seed"]] for r in xs if r["seed"] in on]).get(sc, {}).get("kpis")
    rep["transfers_off_vs_on"] = tr
    eta_off = [r for r in by.get("P6-noETA", []) if r["scenario"] == PRIMARY]
    same = [r["event_log_sha256"] == full[r["seed"]]["event_log_sha256"] for r in eta_off if r["seed"] in full]
    rep["eta_on_off"] = {"pairs": len(same), "delivery_identical_event_logs": all(same) if same else None,
                         "customer_eta_error_on_s": st.fmean(x for x in [full[r["seed"]]["step6"].get(
                             "customer_eta_error_mean_abs_s") for r in eta_off if r["seed"] in full] if x is not None)
                         if eta_off else None,
                         "formula_eta_error_s": st.fmean(r["kpis"]["eta_error_mean_abs_s"] for r in eta_off
                                                         if r["kpis"]["eta_error_mean_abs_s"] is not None) if eta_off else None}
    rep["s6_speed"] = {p: [_s6(r) for r in by.get(p, []) if r["scenario"] == "S6"] for p in ("baseline", FINAL)}
    invalid = [{"scenario": r["scenario"], "seed": r["seed"], "policy": r["policy"], "violations": r["violations"]}
               for r in runs if not r["valid"]]
    rep["audit"] = {"runs": len(runs), "valid": len(runs) - len(invalid), "invalid": invalid,
                    "stock_balanced": all(r["conservation"] for r in runs)}
    rep["safety_target"] = "pass" if not invalid else "fail"
    (folder / "report.json").write_text(json.dumps(rep, indent=1, default=str))
    EV.write_reports(folder, "final-v2", "baseline", FINAL, comp)
    return rep


def _mean_dict(ds: list) -> dict | None:
    ds = [d for d in ds if d]
    if not ds:
        return None
    return {k: st.fmean(d[k] for d in ds if d.get(k) is not None) for k in ds[0]}


def _cost_sensitivity(a: list, b: list) -> dict:
    """Cost per delivered order under other assumed rates (rider pay, travel, extra / reserve riders)."""
    out = {}
    for label, fr, ft, fx in (("as configured", 1, 1, 1), ("rider pay -20 %", 0.8, 1, 1), ("rider pay +20 %", 1.2, 1, 1),
                              ("travel x0.5", 1, 0.5, 1), ("travel x1.5", 1, 1.5, 1), ("extra riders x2", 1, 1, 2)):
        def cost(r):
            cb, c6 = r["kpis"]["cost_breakdown_inr"], r["step6"]["costs_inr"]
            tot = cb["riders"] * fr + cb["travel"] * ft + cb["pickers"] + c6.get("reserve_riders", 0) * fx + sum(
                c6.get(k, 0) for k in ("rain_pay", "shelter_time", "recovery_extra_picks", "duplicates", "transfers"))
            n = r["kpis"]["delivered"]
            return tot / n if n else None
        ca = [x for x in map(cost, a) if x is not None]
        cb_ = [x for x in map(cost, b) if x is not None]
        out[label] = {"baseline": st.fmean(ca) if ca else None, FINAL: st.fmean(cb_) if cb_ else None}
    return out
