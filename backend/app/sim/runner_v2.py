"""Run one ruleset-v2 (Step 6) benchmark day and save everything, like runner.run_one for v1. A v1 run and a v2 run
are never compared: every v2 manifest says ruleset "v2" and the comparison commands refuse mixed rulesets.

Policies under v2 (shared rules identical for both; see sim/engine_v2.py):
  baseline   nearest in-stock store by road + longest-idle eligible rider (Step 3 rules), v2 shared rules
  P6         proposed: Step 4 method + Step 5 standby advice and customer ETA + shortage priority + stock transfers
  P6-noT     P6 with stock transfers off (transfers on/off report)
  P6-noS     P6 without standby advice
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from app.config import get_settings
from app.services.context import limits_from, rules_from
from app.sim import metrics as M
from app.sim.audit import audit
from app.sim.engine import make_engine_config
from app.sim.engine_v2 import EngineV2
from app.sim.policies import POLICIES
from app.sim.runner import _csv, canonical_events, code_state, export_training, frozen_roster, hourly, picker_hours, sha_file
from app.sim.smart_policy import SMART_CONFIG, SmartDispatchPolicy, load_smart_config
from app.sim.tape_v2 import RESERVES, build_tape_v2
from app.sim.world import ROOT, build_world, load_config, map_inputs

RULES_V2 = ROOT / "sim" / "rules-v2.json"
RUNS_DIR_V2 = ROOT / "data" / "sim" / "runs-v2"
TAPES_DIR_V2 = ROOT / "data" / "sim" / "tapes-v2"
POLICIES_V2 = ("baseline", "P6", "P6-noT", "P6-noS", "P6-noStore", "P6-noMatch", "P6-noJIT", "P6-noBatch", "P6-noETA",
               "P4v2")
# Ablations (final method = P6). Each removes ONE part; P4v2 = the frozen Step 4 method under ruleset v2 (no standby,
# no customer ETA model, no transfers, no shortage priority).
ABLATION_FEATURES = {"P6-noStore": {"store_choice": False}, "P6-noMatch": {"matching": False},
                     "P6-noJIT": {"just_in_time": False}, "P6-noBatch": {"batching": False}}


def load_rules_v2(path: Path | None = None) -> tuple[dict, str]:
    raw = (path or RULES_V2).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def check_seed_v2(seed: int, rules: dict, cfg: dict, allow_training: bool = False, allow_final: bool = False) -> str:
    """allow_final is passed ONLY by the frozen evaluation (evaluation_v2, after check_frozen)."""
    s = rules["seeds"]
    for a, b in s["never_open"]:
        if a <= seed <= b:
            if allow_final:
                return "final_evaluation" if a == 3000 else "final_evaluation_backup"
            raise SystemExit(f"seed {seed} is reserved for the frozen final evaluation ({a}-{b}); "
                             "only `scripts/sim.py evaluate-v2` may open it")
    f = cfg["seeds"]["final_evaluation_reserved"]
    if f[0] <= seed <= f[1] or 2000 <= seed <= 2009:
        raise SystemExit(f"seed {seed} belongs to a frozen evaluation; not used under ruleset v2")
    lo, hi = s["ml_training"][0], s["ml_test"][1]
    if lo <= seed <= hi:
        if not allow_training:
            raise SystemExit(f"seed {seed} is reserved for Step 6 model data ({lo}-{hi}); pass --training")
        return "ml_" + ("training" if seed <= s["ml_training"][1] else "validation" if seed <= s["ml_validation"][1] else "test")
    tr = cfg["seeds"]["training_reserved"]
    if tr[0] <= seed <= tr[1]:
        raise SystemExit(f"seed {seed} is Step 5 model data (100-199); not used under ruleset v2")
    d = s["development"]
    return "development" if d[0] <= seed <= d[1] else "other"


def load_closure_matrices(reg) -> dict:
    """Matrices built by `scripts/map.py closures --build` (data/matrix-closure/<closure_version>/matrix/<profile>).
    A folder is used only if its identity matches the map, points AND its closure version; otherwise skipped."""
    from app.adapters.routing.matrix import MatrixRouting
    out = {}
    root = ROOT / "data" / "matrix-closure"
    if not root.exists():
        return out
    s = get_settings()
    for d in sorted(root.iterdir()):
        if not d.name.isdigit():
            continue
        try:
            out[int(d.name)] = MatrixRouting(d, Path(s.map_dir), reg, int(d.name))
        except Exception:
            continue
    return out


def make_policy_v2(name: str, smart_config: Path | None = None):
    """Returns (policy, proposed, transfers_on)."""
    if name == "baseline":
        return POLICIES["baseline"](), False, False
    if name not in POLICIES_V2:
        raise KeyError(name)
    pol = SmartDispatchPolicy(load_smart_config(smart_config, **ABLATION_FEATURES.get(name, {})), name=name)
    if name == "P4v2":
        pol.shortage_priority = False
        return pol, True, False
    if name != "P6-noS":
        pol.standby = {"model": "selected"}
    if name != "P6-noETA":  # display only: delivery results must be identical with and without it
        from app.ml.eta import EtaModel
        pol.eta_model = EtaModel.load()
    return pol, True, name != "P6-noT"


def _final_records(e: EngineV2) -> list[dict]:
    """Order attempts only (shipments are folded into their order): split = done when the LAST part arrives;
    partial / cancelled / refused / deferred / unfinished are unsuccessful; substitutes are counted separately."""
    out = []
    for o in sorted(e.orders.values(), key=lambda x: (x.t, x.id)):
        if getattr(o, "parent", None) is not None:
            continue
        rec = {"id": o.id, "origin": o.origin, "t": o.t, "outcome": o.outcome, "store": o.store, "point": o.point,
               "lines": len(o.basket), "units": o.units, "stock_available": o.stock_available, "complete": True,
               "confirm_t": o.confirm_t, "pick_start_t": o.pick_start_t, "packed_t": o.packed_t, "offer_t": o.offer_t,
               "at_store_t": o.at_store_t, "collected_t": o.collected_t, "delivered_t": o.delivered_t,
               "first_eta_t": o.first_eta_t, "customer_eta_t": o.customer_eta_t, "rider": o.rider,
               "capacity_outcome": o.capacity.get("outcome"), "capacity_load": o.capacity.get("load"),
               "quoted_eta_s": o.capacity.get("quoted_eta_s"), "intake": o.capacity.get("intake"),
               "rain_level_at_attempt": o.capacity.get("rain_level"), "shortage_level_at_attempt": o.capacity.get("shortage_level"),
               "features": o.features, "trip_size": e.trip_size.get(o.id, 1 if o.offer_t is not None else 0),
               "substituted": bool(getattr(o, "substituted", False)), "partial": bool(getattr(o, "partial", False)),
               "moved": getattr(o, "moved", 0), "split": bool(getattr(o, "split_children", [])),
               "duplicate": getattr(o, "duplicate_child", None) is not None,
               "deferred_slot_t": getattr(o, "deferred_slot_t", None), "v2_outcome": o.outcome}
        kids = [e.orders[c] for c in getattr(o, "split_children", [])]
        if kids:
            if o.outcome == "DELIVERED" and all(k.outcome == "DELIVERED" for k in kids):
                rec["delivered_t"] = max([o.delivered_t] + [k.delivered_t for k in kids])
                rec["v2_outcome"] = "SPLIT_COMPLETE"
            elif o.outcome == "DELIVERED":
                rec["outcome"] = rec["v2_outcome"] = "PARTIAL"
                rec["complete"] = False
        if rec["partial"] and rec["outcome"] == "DELIVERED":
            rec["outcome"] = rec["v2_outcome"] = "PARTIAL"
            rec["complete"] = False
        if rec["substituted"] and rec["outcome"] == "DELIVERED":
            rec["v2_outcome"] = "SUBSTITUTE_DELIVERED"
        out.append(rec)
    return out


def breakdown(e: EngineV2, orders: list[dict]) -> dict:
    """Delivery time parts for delivered complete orders. Sequential and non-overlapping, so the parts add up EXACTLY
    to attempt -> delivery:
      checkout (attempt -> confirmed) | wait_to_pick (-> first picking start) | picking (-> shelf check, or -> packed)
      | recovery_delay (shelf check -> packed; includes a move to another store and re-picking)
      | wait_for_rider (packed -> rider at the store, if later) | waiting_at_store (-> collected: batch partner when the
      trip holds 2 orders, otherwise handing over the bag) | travel (collected -> arrival; includes shelter / held time)
      | handover | split_last_part (own delivery -> last shipment of a split order)."""
    first_pick, shelf, hand = {}, {}, {}
    for t, _, typ, d in e.events:
        if typ == "PICK_START":
            first_pick.setdefault(d["order"], t)
        elif typ == "SHELF_CHECK":
            shelf.setdefault(d["order"], t)
        elif typ == "DELIVER":
            hand[d["order"]] = d["handover_s"]
    parts = ("checkout", "wait_to_pick", "picking", "recovery_delay", "wait_for_rider", "waiting_for_batch_partner",
             "waiting_at_store_solo", "travel", "handover", "split_last_part")
    rows, skipped = [], 0
    for r in orders:
        if r["outcome"] != "DELIVERED" or not r["complete"] or r["duplicate"]:
            continue
        o = e.orders[r["id"]]
        if None in (o.confirm_t, o.packed_t, o.at_store_t, o.collected_t, o.delivered_t) or o.id not in first_pick:
            skipped += 1
            continue
        fp, sh = first_pick[o.id], shelf.get(o.id)
        pk, ats, col, dl = o.packed_t, o.at_store_t, o.collected_t, o.delivered_t
        ready = max(pk, ats)
        ho = hand.get(o.id, 0.0)
        x = {"checkout": o.confirm_t - o.t, "wait_to_pick": fp - o.confirm_t,
             "picking": (sh if sh is not None else pk) - fp, "recovery_delay": (pk - sh) if sh is not None else 0.0,
             "wait_for_rider": ready - pk,
             "waiting_for_batch_partner": (col - ready) if r["trip_size"] == 2 else 0.0,
             "waiting_at_store_solo": (col - ready) if r["trip_size"] != 2 else 0.0,
             "travel": dl - col - ho, "handover": ho, "split_last_part": r["delivered_t"] - dl}
        x["total"] = r["delivered_t"] - o.t
        x["check_sum_error_s"] = round(sum(x[p] for p in parts) - x["total"], 6)
        rows.append({"id": o.id, **{k: round(v, 3) for k, v in x.items()}})
    n = len(rows)
    mean = {p: (sum(r[p] for r in rows) / n if n else None) for p in parts + ("total",)}
    return {"orders": n, "skipped_missing_times": skipped, "mean_s": mean,
            "max_abs_sum_error_s": max((abs(r["check_sum_error_s"]) for r in rows), default=0.0),
            "empty_travel_km_share": None, "rows": rows}


def v2_report(e: EngineV2, orders: list[dict], k: dict, cfg: dict, rules: dict) -> dict:
    w = cfg["metrics"]["service_window_s"]
    n = len(orders)

    def share(pred):
        return sum(1 for o in orders if pred(o)) / n if n else None
    on_time = lambda o: o["outcome"] == "DELIVERED" and o["complete"] and o["delivered_t"] - o["t"] <= w  # noqa: E731
    counts = {}
    for o in orders:
        counts[o["v2_outcome"] or "UNFINISHED"] = counts.get(o["v2_outcome"] or "UNFINISHED", 0) + 1
    end = e.tape.close_s

    def spans(changes, start_level):
        out, cur, t0 = {}, start_level, e.tape.open_s
        for t, lv in changes:
            t = max(t, e.tape.open_s)
            out[cur] = out.get(cur, 0.0) + max(0.0, min(t, end) - t0)
            cur, t0 = lv, t
        out[cur] = out.get(cur, 0.0) + max(0.0, end - t0)
        return {a: round(b / 60, 1) for a, b in out.items()}
    c = rules["costs"]
    m = cfg["metrics"]
    reserve_h = sum(((r.off_t if r.off_t is not None else r.shift_end) - r.on_t) / 3600 for r in e.riders.values()
                    if getattr(r, "reserve", False) and r.on_t is not None)
    extra = {
        "reserve_riders": e.v2["reserve_requested"] * rules["shortage"]["reserve_callout_cost_inr"]
        + reserve_h * (m["extra_rider_cost_per_hour_inr"] - m["rider_pay_per_hour_inr"]),
        "rain_pay": e.v2["rain_rider_s"] / 3600 * c["rain_pay_per_hour_inr"],
        "shelter_time": e.v2["shelter_s"] / 3600 * c["shelter_pay_per_hour_inr"],
        "recovery_extra_picks": sum(v for kk, v in e.v2["recovery"].items() if kk in ("SUBSTITUTE", "MOVE", "SPLIT"))
        * c["recovery_extra_pick_inr"],
        "duplicates": e.v2["duplicates"] * c["duplicate_order_cost_inr"],
        "transfers": sum(t["cost"] for t in e.transfers if t["state"] in ("IN_TRANSIT", "RECEIVED")),
    }
    base_cost = sum(k["cost_breakdown_inr"].values())
    success = sum(1 for o in orders if o["outcome"] == "DELIVERED" and o["complete"])
    waits = [o["offer_t"] - o["packed_t"] for o in orders if o.get("offer_t") and o.get("packed_t") and o["offer_t"] > o["packed_t"]]
    return {
        "ruleset": "v2", "rules_version": rules["ruleset_version"],
        "success_on_time": share(on_time),
        "on_time_complete": share(lambda o: on_time(o) and not o["substituted"] and o["v2_outcome"] != "SPLIT_COMPLETE"),
        "approved_substitute_on_time": share(lambda o: on_time(o) and o["substituted"]),
        "split_complete_on_time": share(lambda o: on_time(o) and o["v2_outcome"] == "SPLIT_COMPLETE"),
        "late": share(lambda o: o["outcome"] == "DELIVERED" and o["complete"] and o["delivered_t"] - o["t"] > w),
        "unsuccessful": {x: counts.get(x, 0) for x in ("PARTIAL", "CANCELLED", "REFUSED_STOCK", "REFUSED_CAPACITY",
                                                         "DEFERRED", "UNFINISHED")},
        "outcomes": dict(sorted(counts.items())),
        "deferred": e.v2["deferred"], "intake_paused": e.v2["paused_intake"], "later_slot_declined": e.v2["later_slot_declined"],
        "level_minutes": {"rain": spans(e.v2["levels"]["rain"], "DRY"), "shortage": spans(e.v2["levels"]["shortage"], "NORMAL")},
        "level_changes": e.v2["levels"],
        "response": e.v2["response"][:300],
        "waiting_packed_to_offer_s": {"mean": M._mean(waits), "p95": M._q(waits, 0.95)},
        "workload_spread": k["workload_fairness"],
        "stock_availability": k["stock_availability"],
        "stops": e.v2["stops"], "bags_written_off": e.v2["bags_written_off"], "duplicates": e.v2["duplicates"],
        "rain_pauses": e.v2["rain_pauses"], "held_legs": e.v2["held_legs"], "shelter_events": e.v2["shelter_events"],
        "shelter_minutes": round(e.v2["shelter_s"] / 60, 1), "operator_tasks": e.v2["operator_tasks"],
        "reserve": {"in_scenario": RESERVES.get(e.tape.scenario.rstrip("X"), 0), "requested": e.v2["reserve_requested"],
                    "arrived": e.v2["reserve_arrived"], "hours": round(reserve_h, 2)},
        "recovery": dict(e.v2["recovery"]), "replies": dict(e.v2["replies"]), "recounts": e.v2["recounts"],
        "written_off_units": e.v2["written_off_units"], "hold_expired": e.v2["hold_expired"],
        "transfers": {"on": e.transfers_on, "count": len(e.transfers),
                      "by_state": {s: sum(1 for t in e.transfers if t["state"] == s) for s in
                                   ("SUGGESTED", "APPROVED", "RESERVED", "IN_TRANSIT", "RECEIVED", "CANCELLED")},
                      "units_received": sum(t["qty"] for t in e.transfers if t["state"] == "RECEIVED"),
                      "vehicle_km": round(e.vehicle["km"], 2)},
        "priority_orders_in_shortage": e.v2["priority_orders"],
        "costs_inr": {"v1_model": round(base_cost, 1), **{a: round(b, 1) for a, b in extra.items()},
                      "total": round(base_cost + sum(extra.values()), 1),
                      "per_successful_order": round((base_cost + sum(extra.values())) / success, 2) if success else None},
        "active_when_conditions_changed": len(e.v2["active_when_changed"]),
    }


def run_one_v2(scenario: str, seed: int, policy: str = "baseline", roster: int | None = None,
               out_root: Path | None = None, save: bool = True, allow_training: bool = False,
               smart_config: Path | None = None, rules_path: Path | None = None, allow_final: bool = False) -> dict:
    cfg, cfg_sha = load_config()
    rules, rules_sha = load_rules_v2(rules_path)
    seed_cls = check_seed_v2(seed, rules, cfg, allow_training, allow_final)
    roster = roster or frozen_roster()
    if roster is None:
        raise SystemExit("no roster size: pass --roster N or freeze the baseline first")
    world = build_world()
    reg, matrix = map_inputs()
    tape = build_tape_v2(cfg, cfg_sha, rules, scenario, seed, roster, world)
    s = get_settings()
    limits = replace(limits_from(s), planning_reserve_s=float(cfg.get("safety", {}).get("planning_reserve_s", 0.0)))
    ec = make_engine_config(cfg, limits, rules_from(s))
    ec = replace(ec, limits=replace(ec.limits, max_orders_per_trip=2))
    pol, proposed, transfers_on = make_policy_v2(policy, smart_config)
    points = {}
    for pid in reg.ids:
        p = reg.get(pid)
        points[pid] = (p.lat, p.lng)
    products = {p["sku"]: p["category"] for p in world.products}
    e = EngineV2(tape, ec, matrix, pol, rules, points, proposed, transfers_on, products, load_closure_matrices(reg))
    t0 = time.perf_counter()
    e.run()
    wall = time.perf_counter() - t0
    orders = _final_records(e)
    riders = []
    for r in sorted(e.riders.values(), key=lambda x: x.id):
        tm = {"to_store": 0.0, "wait": 0.0, "delivery": 0.0, "handover": 0.0, "return": 0.0, "break": 0.0,
              "standby": 0.0, "shelter": 0.0, **r.time}
        riders.append({"id": r.id, "absent": r.absent, "template": r.template, "start_store": r.start_store,
                       "shift_start": r.shift_start, "shift_end": r.shift_end, "on_t": r.on_t, "off_t": r.off_t,
                       "km": r.km, "trips": r.trips, "time": tm, "reserve": bool(getattr(r, "reserve", False)),
                       "stopped": r.id in e.stopped})
    legs = [{"kind": d["kind"], "planned_s": d["planned_s"], "actual_s": d["actual_s"], "dist_m": d["dist_m"]}
            for _, _, typ, d in e.events if typ == "LEG_START" and d["rider"] != "VEHICLE"]
    lat = [{"t": t, "order": o, "compute_s": c, "queue_s": q} for t, o, c, q in e.latency]
    events_bytes = canonical_events(e)
    aud = audit(e.events, points=points)
    k = M.kpis(orders, riders, legs, lat, cfg, picker_hours(tape), aud["violations"])
    k6 = v2_report(e, orders, k, cfg, rules)
    bd = breakdown(e, orders)
    km_ret = sum(d["dist_m"] for _, _, typ, d in e.events if typ == "LEG_START" and d.get("kind") == "return") / 1000
    km_all = sum(d["dist_m"] for _, _, typ, d in e.events if typ == "LEG_START" and d["rider"] != "VEHICLE") / 1000
    bd["empty_travel_km_share"] = (km_ret / km_all) if km_all else None
    k6["delivery_time_parts"] = {x: bd[x] for x in ("orders", "skipped_missing_times", "mean_s", "max_abs_sum_error_s",
                                                    "empty_travel_km_share")}
    k6["formula_eta_error_mean_abs_s"] = k["eta_error_mean_abs_s"]
    cust = [abs(o["delivered_t"] - o["customer_eta_t"]) for o in orders if o["outcome"] == "DELIVERED"
            and o["complete"] and o.get("customer_eta_t") is not None]
    k6["customer_eta_error_mean_abs_s"] = (sum(cust) / len(cust)) if cust else None
    run_id = f"v2-{scenario}-s{seed}-{policy}-r{roster}-{tape.sha256[:8]}"
    end = e.stock.totals()
    init_units = sum(sum(v.values()) for v in tape.initial_stock.values())
    st = e.stock
    in_transit = sum(t["qty"] for t in e.transfers if t["state"] == "IN_TRANSIT")
    conservation = {"initial_units": init_units, "restocked_units": st.restocked_units, "consumed_units": st.consumed_units,
                    "written_off_units": st.written_off_units, "transfer_out_units": st.transfer_out_units,
                    "transfer_in_units": st.transfer_in_units, "in_transit_units": in_transit,
                    "final_on_hand": end["on_hand"], "final_reserved": end["reserved"],
                    "balanced": init_units + st.restocked_units - st.consumed_units - st.written_off_units
                    - st.transfer_out_units + st.transfer_in_units == end["on_hand"]
                    and st.transfer_out_units - st.transfer_in_units == in_transit}
    manifest = {
        "run_id": run_id, "ruleset": "v2", "rules_version": rules["ruleset_version"], "rules_sha256": rules_sha,
        "scenario": scenario, "seed": seed, "seed_class": seed_cls, "policy": policy, "proposed": proposed,
        "transfers_on": transfers_on, "roster_size": roster,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "config_version": cfg["config_version"], "config_sha256": cfg_sha, "tape_version": tape.version,
        "tape_sha256": tape.sha256, "event_log_sha256": hashlib.sha256(events_bytes).hexdigest(), "events": len(e.events),
        "code": code_state(), "wall_seconds": round(wall, 2), "audit_valid": aud["valid"],
        "stock_conservation": conservation, "tape_notes": tape.notes,
        "every_attempt_has_outcome": all(o["outcome"] is not None for o in orders) and len(orders) == len(tape.orders),
        "reserve_riders_in_scenario": tape.notes.get("reserve_riders", 0),
        "cycle_stats": e.cycle_stats if e.cycle else None, "standby_stats": e.standby_stats if e.standby_cfg else None,
        "smart_config_sha256": sha_file(smart_config or SMART_CONFIG) if proposed else None,
        "locks": {"backend/requirements.lock": sha_file(ROOT / "backend" / "requirements.lock")},
    }
    result = {"manifest": manifest, "kpis": k, "step6": k6, "audit": aud, "hourly": hourly({"orders": orders, "riders": riders}, e)}
    if save:
        out = (out_root or RUNS_DIR_V2) / run_id
        out.mkdir(parents=True, exist_ok=True)
        tape.save(TAPES_DIR_V2)
        for name, obj in (("manifest", manifest), ("kpis", k), ("step6", k6), ("audit", aud), ("hourly", result["hourly"])):
            (out / f"{name}.json").write_text(json.dumps(obj, indent=1, default=str))
        (out / "events.jsonl.gz").write_bytes(gzip.compress(events_bytes, 6, mtime=0))
        (out / "latency_wallclock.json").write_text(json.dumps(lat))
        _csv(out / "orders.csv", [{k2: v for k2, v in o.items() if k2 != "features"} for o in orders])
        _csv(out / "riders.csv", [{**{k2: v for k2, v in r.items() if k2 != "time"}, **{f"time_{a}": b for a, b in r["time"].items()}}
                                  for r in riders])
        _csv(out / "delivery_parts.csv", bd["rows"])
        _csv(out / "transfers.csv", [{k2: t.get(k2) for k2 in ("id", "sku", "frm", "to", "qty", "state", "suggested_t",
                                                               "received_t", "cost", "benefit", "reasons")}
                                     for t in e.transfers])
        export_training(out, tape, {"orders": orders}, cfg)
        result["dir"] = str(out)
    return result
