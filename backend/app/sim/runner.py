"""Run one benchmark scenario and save everything: manifest, canonical event log, records, KPIs, audit,
HTML report and clean training data. Results are never edited or hand-picked; failed audits are kept."""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import platform
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import simpy

from app.config import get_settings
from app.services.context import limits_from, rules_from
from app.sim import metrics as M
from app.sim.audit import audit
from app.sim.engine import Engine, make_engine_config
from app.sim.policies import POLICIES
from app.sim.smart_policy import SMART_CONFIG, make_policy
from app.sim.report import render_report
from app.sim.tape import Tape, build_tape
from app.sim.world import ROOT, build_world, load_config, map_inputs

RUNS_DIR = ROOT / "data" / "sim" / "runs"
TAPES_DIR = ROOT / "data" / "sim" / "tapes"
FROZEN = ROOT / "sim" / "frozen-baseline.json"


def sha_file(p: Path) -> str | None:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None


def code_state() -> dict:
    def git(*a):
        try:
            return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
        except Exception:
            return ""
    dirty = git("status", "--porcelain")
    return {"commit": git("rev-parse", "HEAD") or None, "uncommitted_changes": bool(dirty),
            "uncommitted_files": dirty.splitlines()[:50]}


def seed_class(seed: int, cfg: dict) -> str:
    s = cfg["seeds"]
    if s["final_evaluation_reserved"][0] <= seed <= s["final_evaluation_reserved"][1]:
        return "final_evaluation"
    if s["training_reserved"][0] <= seed <= s["training_reserved"][1]:
        return "training"
    if s["development"][0] <= seed <= s["development"][1]:
        return "development"
    return "other"


def check_seed(seed: int, cfg: dict, allow_training: bool = False, allow_final: bool = False) -> None:
    c = seed_class(seed, cfg)
    if c == "final_evaluation" and not allow_final:  # only `scripts/sim.py evaluate` after a frozen, approved plan
        raise SystemExit(f"seed {seed} is reserved for FINAL evaluation (1000-1009); it is not used or inspected in Step 3")
    if c == "training" and not allow_training:
        raise SystemExit(f"seed {seed} is reserved for model training (100-199); pass --training to use it")


def frozen_roster() -> int | None:
    return json.loads(FROZEN.read_text())["roster_size"] if FROZEN.exists() else None


def picker_hours(tape: Tape) -> float:
    total = 0.0
    for t in range(tape.open_s, tape.hard_stop_s, 60):
        n = tape.pickers["default"]
        for a, b, k in tape.pickers["windows"]:
            if a <= t < b:
                n = k
        total += n * 60
    return total / 3600 * len({s for s in tape.initial_stock})


def records(e: Engine) -> dict:
    orders = [{"id": o.id, "origin": o.origin, "t": o.t, "outcome": o.outcome, "store": o.store, "point": o.point,
               "lines": len(o.basket), "units": o.units, "stock_available": o.stock_available, "complete": True,
               "confirm_t": o.confirm_t, "pick_start_t": o.pick_start_t, "packed_t": o.packed_t, "offer_t": o.offer_t,
               "at_store_t": o.at_store_t, "collected_t": o.collected_t, "delivered_t": o.delivered_t,
               "first_eta_t": o.first_eta_t, "customer_eta_t": o.customer_eta_t, "rider": o.rider, "capacity_outcome": o.capacity.get("outcome"),
               "capacity_load": o.capacity.get("load"), "quoted_eta_s": o.capacity.get("quoted_eta_s"),
               "features": o.features, "trip_size": e.trip_size.get(o.id, 1 if o.offer_t is not None else 0)} for o in sorted(e.orders.values(), key=lambda x: (x.t, x.id))]
    riders = [{"id": r.id, "absent": r.absent, "template": r.template, "start_store": r.start_store,
               "shift_start": r.shift_start, "shift_end": r.shift_end, "on_t": r.on_t, "off_t": r.off_t,
               "km": r.km, "trips": r.trips, "time": dict(r.time)} for r in sorted(e.riders.values(), key=lambda x: x.id)]
    legs = [{"kind": d["kind"], "planned_s": d["planned_s"], "actual_s": d["actual_s"], "dist_m": d["dist_m"]}
            for _, _, typ, d in e.events if typ == "LEG_START"]
    lat = [{"t": t, "order": o, "compute_s": c, "queue_s": q} for t, o, c, q in e.latency]
    return {"orders": orders, "riders": riders, "legs": legs, "latency": lat}


def canonical_events(e: Engine) -> bytes:
    buf = io.StringIO()
    for ev in e.events:
        buf.write(json.dumps(ev, sort_keys=True, separators=(",", ":")) + "\n")
    return buf.getvalue().encode()


def hourly(rec: dict, e: Engine) -> list[dict]:
    rows = []
    for h in range(e.tape.open_s // 3600, e.tape.hard_stop_s // 3600):
        a, b = h * 3600, (h + 1) * 3600
        rows.append({
            "hour": h % 24, "attempts": sum(1 for o in rec["orders"] if a <= o["t"] < b),
            "delivered": sum(1 for o in rec["orders"] if o["delivered_t"] is not None and a <= o["delivered_t"] < b),
            "refused": sum(1 for o in rec["orders"] if o["outcome"] in ("REFUSED_CAPACITY", "REFUSED_STOCK") and a <= o["t"] < b),
            "late_15": sum(1 for o in rec["orders"] if o["delivered_t"] is not None and a <= o["t"] < b
                           and o["delivered_t"] - o["t"] > e.ec.cfg["metrics"]["service_window_s"]),
            "riders_scheduled": sum(1 for r in rec["riders"] if r["shift_start"] < b and r["shift_end"] > a),
            "riders_on_duty": sum(1 for r in rec["riders"] if not r["absent"] and r["on_t"] is not None and r["on_t"] < b
                                  and (r["off_t"] if r["off_t"] is not None else e.tape.hard_stop_s) > a),
        })
    return rows


def run_one(scenario: str, seed: int, policy: str = "baseline", roster: int | None = None,
            out_root: Path | None = None, save: bool = True, allow_training: bool = False,
            config_path: Path | None = None, smart_config: Path | None = None, allow_final: bool = False) -> dict:
    cfg, cfg_sha = load_config(config_path)
    check_seed(seed, cfg, allow_training, allow_final)
    roster = roster or frozen_roster()
    if roster is None:
        raise SystemExit("no roster size: pass --roster N or freeze the baseline first (scripts/sim.py freeze)")
    world = build_world()
    reg, matrix = map_inputs()
    tape = build_tape(cfg, cfg_sha, scenario, seed, roster, world)
    s = get_settings()
    limits = limits_from(s)
    # the benchmark takes the planning reserve ONLY from the versioned sim config (never from the environment)
    from dataclasses import replace as _replace
    limits = _replace(limits, planning_reserve_s=float(cfg.get("safety", {}).get("planning_reserve_s", 0.0)))
    ec = make_engine_config(cfg, limits, rules_from(s))
    # Step 4: trips may hold 2 orders (shared Safety Guard limit); the baseline never plans more than 1
    ec = _replace(ec, limits=_replace(ec.limits, max_orders_per_trip=2))
    pol = make_policy(policy, smart_config) if policy not in POLICIES else POLICIES[policy]()
    e = Engine(tape, ec, matrix, pol)
    t0 = time.perf_counter()
    e.run()
    wall = time.perf_counter() - t0
    rec = records(e)
    events_bytes = canonical_events(e)
    aud = audit(e.events)
    k = M.kpis(rec["orders"], rec["riders"], rec["legs"], rec["latency"], cfg, picker_hours(tape), aud["violations"])
    run_id = f"{scenario}-s{seed}-{policy}-r{roster}-{tape.sha256[:8]}"
    stock_end = e.stock.totals()
    init_units = sum(sum(v.values()) for v in tape.initial_stock.values())
    restocked = e.stock.restocked_units
    conservation = {"initial_units": init_units, "restocked_units": restocked, "consumed_units": e.stock.consumed_units,
                    "final_on_hand": stock_end["on_hand"], "final_reserved": stock_end["reserved"],
                    "balanced": init_units + restocked - e.stock.consumed_units == stock_end["on_hand"]}
    outcomes_ok = all(o["outcome"] is not None for o in rec["orders"]) and len(rec["orders"]) == len(tape.orders)
    manifest = {
        "run_id": run_id, "scenario": scenario, "seed": seed, "seed_class": seed_class(seed, cfg), "policy": policy,
        "roster_size": roster, "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "config_version": cfg["config_version"], "config_sha256": cfg_sha, "tape_sha256": tape.sha256,
        "event_log_sha256": hashlib.sha256(events_bytes).hexdigest(), "events": len(e.events),
        "map_clipped_sha256": json.loads((ROOT / "map" / "manifest.json").read_text())["clipped"]["sha256"],
        "matrices": {p: {"raw_sha256": {f: m["raw_sha256"] for f, m in json.loads(
            (ROOT / "data" / "matrix" / p / "manifest.json").read_text())["files"].items()},
            "data_version": matrix.matrices[p].data_version} for p in ("dry", "rain")},
        "code": code_state(),
        "locks": {"backend/requirements.lock": sha_file(ROOT / "backend" / "requirements.lock"),
                  "backend/requirements-dev.lock": sha_file(ROOT / "backend" / "requirements-dev.lock"),
                  "frontend/package-lock.json": sha_file(ROOT / "frontend" / "package-lock.json")},
        "versions": {"python": platform.python_version(), "simpy": simpy.__version__},
        "laptop": platform.platform(), "wall_seconds": round(wall, 2),
        "stress_bypass_capacity": tape.stress_bypass_capacity, "max_active_orders": e.max_active[0],
        "max_active_at_s": e.max_active[1], "audit_valid": aud["valid"], "stock_conservation": conservation,
        "every_attempt_has_outcome": outcomes_ok, "tape_notes": tape.notes, "disruptions": tape.disruptions,
        "policy_stats": getattr(pol, "stats", None), "cycle_stats": e.cycle_stats if e.cycle else None,
        "standby_stats": e.standby_stats if e.standby_cfg else None,
        "customer_eta": _customer_eta_report(rec["orders"]) if e.eta_model is not None else None,
        "smart_config_sha256": sha_file(smart_config or SMART_CONFIG) if policy not in POLICIES else None,
        "smart_config": getattr(pol, "cfg", None),
    }
    result = {"manifest": manifest, "kpis": k, "audit": aud, "hourly": hourly(rec, e)}
    if save:
        out = (out_root or RUNS_DIR) / run_id
        out.mkdir(parents=True, exist_ok=True)
        tape.save(TAPES_DIR)
        (out / "manifest.json").write_text(json.dumps(manifest, indent=1))
        (out / "kpis.json").write_text(json.dumps(k, indent=1))
        (out / "audit.json").write_text(json.dumps(aud, indent=1))
        (out / "hourly.json").write_text(json.dumps(result["hourly"], indent=1))
        (out / "events.jsonl.gz").write_bytes(gzip.compress(events_bytes, 6, mtime=0))
        (out / "latency_wallclock.json").write_text(json.dumps(rec["latency"]))  # outside the repeatable log
        _csv(out / "orders.csv", [{k2: v for k2, v in o.items() if k2 != "features"} for o in rec["orders"]])
        _csv(out / "riders.csv", [{**{k2: v for k2, v in r.items() if k2 != "time"}, **{f"time_{a}": b for a, b in r["time"].items()}}
                                  for r in rec["riders"]])
        _csv(out / "inventory.csv", [{"store": st, "sku": sku, "on_hand": v[0], "reserved": v[1],
                                      "initial": tape.initial_stock[st].get(sku, 0)}
                                     for st, lines in e.stock.snapshot().items() for sku, v in lines.items()])
        export_training(out, tape, rec, cfg)
        if e.explanations:  # Step 4: one bounded explanation per offered order
            (out / "explanations.jsonl.gz").write_bytes(gzip.compress("".join(
                json.dumps({"order": k, **v}, sort_keys=True) + "\n" for k, v in sorted(e.explanations.items())).encode(),
                6, mtime=0))
        (out / "report.html").write_text(render_report(result))
        result["dir"] = str(out)
    return result


def _csv(path: Path, rows: list[dict]) -> None:
    if not rows:
        path.write_text("")
        return
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def export_training(out: Path, tape: Tape, rec: dict, cfg: dict) -> None:
    """Clean data for later ETA and hotspot models. Only information known AT PREDICTION TIME (order
    confirmation) is used as input; the outcome is the target. Seeds: development 1-20 here; 100-199 reserved."""
    d = out / "training"
    d.mkdir(exist_ok=True)
    rows = []
    for o in rec["orders"]:
        if o["confirm_t"] is None:
            continue
        f = o["features"]
        rows.append({"tape_seed": tape.seed, "scenario": tape.scenario, "order_id": o["id"],
                     "prediction_time_s": o["confirm_t"], **{k: f.get(k) for k in (
                         "hour", "store", "condition", "lines", "units", "planned_travel_s", "distance_m", "queue_len",
                         "pickers", "idle_riders", "waiting_orders", "capacity_load", "quoted_eta_s", "first_eta_s",
                         "soon_free_riders", "picking_now", "recent_pick_err_s", "recent_leg_ratio")},
                     "target_delivery_s": (o["delivered_t"] - o["t"]) if o["delivered_t"] is not None else None,
                     "target_outcome": o["outcome"]})
    _csv(d / "eta_training.csv", rows)
    buckets: dict[tuple, int] = {}
    for o in rec["orders"]:
        k = (o["point"], int(o["t"] // 900) * 900)
        buckets[k] = buckets.get(k, 0) + 1
    _csv(d / "demand_hotspots.csv", [{"tape_seed": tape.seed, "scenario": tape.scenario, "point_id": p,
                                      "bucket_start_s": b, "attempts": n} for (p, b), n in sorted(buckets.items())])


def _customer_eta_report(orders: list[dict]) -> dict:
    """Step 5: first customer ETA (model) vs the capacity ETA (frozen formula). Display only."""
    d = [o for o in orders if o["outcome"] == "DELIVERED" and o.get("customer_eta_t") is not None]
    err = [abs(o["delivered_t"] - o["customer_eta_t"]) for o in d]
    acc = [o for o in orders if o.get("customer_eta_t") is not None and o.get("first_eta_t") is not None]
    over = sum(1 for o in acc if o["customer_eta_t"] - o["t"] > 1800 >= o["first_eta_t"] - o["t"])
    return {"delivered_with_model_eta": len(d), "mae_s": (sum(err) / len(err)) if err else None,
            "accepted_with_customer_eta_over_30min_only_because_etas_differ": over}
