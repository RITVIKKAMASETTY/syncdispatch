"""Live replay: load ONE scenario tape into the separate live-replay database and write the run clock.

    python -m app.sim.live_seed --scenario S1 --seed 1 --speed 60 [--paused]

Runs after `migrate` on a FRESH live-replay database (the launcher wipes only that database). It replaces the
demo riders and stock with the tape's roster and opening stock, adds one synthetic customer per delivery point
the tape uses, and writes run_clock (state paused until the driver starts it). Synthetic data only.
"""
from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.adapters.db.models import Assignment, Customer, Inventory, Order, Rider, RunClock, TravelCondition
from app.adapters.db.session import get_sessionmaker
from app.sim.runner import check_seed, frozen_roster
from app.sim.tape import Tape, build_tape
from app.sim.world import ROOT, build_world, load_config, map_inputs

START_LEAD_S = 120  # the clock starts 2 simulated minutes before opening


def make_tape(scenario: str, seed: int, roster: int | None = None) -> tuple[Tape, dict, str]:
    cfg, sha = load_config()
    check_seed(seed, cfg)  # final-evaluation seeds are refused; training seeds need the benchmark --training flag
    roster = roster or frozen_roster()
    if roster is None:
        raise SystemExit("no frozen roster: run scripts/sim.py freeze first, or pass --roster")
    from app.sim.tape import SCENARIOS
    if scenario not in SCENARIOS:  # Step 6/7: ruleset v2 scenarios (S7-S14, D1, extra-demand variants)
        from app.sim.runner_v2 import load_rules_v2
        from app.sim.tape_v2 import build_tape_v2
        rules, _ = load_rules_v2()
        return build_tape_v2(cfg, sha, rules, scenario, seed, roster, build_world()), cfg, sha
    return build_tape(cfg, sha, scenario, seed, roster, build_world()), cfg, sha


def seed_run(scenario: str, seed: int, speed: float, paused: bool = True, roster: int | None = None) -> dict:
    tape, cfg, cfg_sha = make_tape(scenario, seed, roster)
    reg, _ = map_inputs()
    midnight = tape.day_midnight_utc()
    at = lambda s: midnight + timedelta(seconds=s)  # noqa: E731
    run_id = f"live-{scenario}-s{seed}-{tape.sha256[:8]}-{uuid.uuid4().hex[:6]}"
    with get_sessionmaker()() as s, s.begin():
        if s.execute(select(func.count()).select_from(Order)).scalar():
            raise SystemExit("the live-replay database already has orders; the launcher must wipe it first")
        s.execute(delete(Assignment))
        s.execute(delete(Rider))  # demo riders are replaced by the tape roster (live-replay database only)
        s.execute(delete(Inventory))
        for store, lines in sorted(tape.initial_stock.items()):
            rows = [{"store_id": store, "sku": sku, "on_hand": int(q), "reserved": 0, "version": 1}
                    for sku, q in sorted(lines.items())]
            for i in range(0, len(rows), 500):
                s.execute(insert(Inventory).values(rows[i:i + 500]))
        points = sorted({o.point_id for o in tape.orders})
        rows = []
        for pid in points:
            p = reg.get(pid)
            rows.append({"id": pid, "name": f"Sim customer {pid}", "area": f"delivery point {pid}",
                         "lat": p.lat, "lng": p.lng})
        for i in range(0, len(rows), 500):
            s.execute(insert(Customer).values(rows[i:i + 500]).on_conflict_do_nothing())
        riders = []
        for r in tape.riders:
            p = reg.get(r.start_store)
            riders.append({"id": r.id, "name": f"Sim rider {r.id}", "lat": p.lat, "lng": p.lng, "status": "OFF_DUTY",
                           "version": 1, "shift_seconds": 0.0, "work_seconds": 0.0, "break_required": False,
                           "point_id": r.start_store, "shift_start_at": at(r.shift_start), "shift_end_at": at(r.shift_end),
                           "planned_break_after_s": r.planned_break_after_s})
        for i in range(0, len(riders), 500):
            s.execute(insert(Rider).values(riders[i:i + 500]))
        now_wall = datetime.now(timezone.utc)
        tc = s.get(TravelCondition, 1)
        if tc is not None:
            tc.condition, tc.updated_at, tc.updated_by = "DRY", at(tape.open_s - START_LEAD_S), "live_seed"
        info = {"tape_sha256": tape.sha256, "config_sha256": cfg_sha, "config_version": cfg["config_version"],
                "roster_size": tape.roster_size, "day": tape.day, "timezone": tape.timezone, "open_s": tape.open_s,
                "close_s": tape.close_s, "hard_stop_s": tape.hard_stop_s, "orders_on_tape": len(tape.orders),
                "riders_on_tape": len(tape.riders), "stress_bypass_capacity": tape.stress_bypass_capacity,
                "service_window_s": cfg["metrics"]["service_window_s"], "policy": "baseline",
                "frozen_baseline": json.loads((ROOT / "sim" / "frozen-baseline.json").read_text())
                if (ROOT / "sim" / "frozen-baseline.json").exists() else None}
        vals = {"run_id": run_id, "state": "paused" if paused else "running", "speed": float(speed),
                "anchor_sim": at(tape.open_s - START_LEAD_S), "anchor_wall": now_wall, "scenario": scenario,
                "seed": seed, "info": info}
        s.execute(insert(RunClock).values(id=1, version=1, **vals)
                  .on_conflict_do_update(index_elements=["id"], set_={**vals, "version": RunClock.version + 1}))
    return {"run_id": run_id, "tape_sha256": tape.sha256, "orders": len(tape.orders), "riders": len(tape.riders),
            "customers": len(points)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default="S1")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--speed", type=float, default=60.0)
    ap.add_argument("--roster", type=int, default=0)
    ap.add_argument("--paused", action="store_true")
    a = ap.parse_args()
    print(json.dumps(seed_run(a.scenario, a.seed, a.speed, a.paused, a.roster or None)))


if __name__ == "__main__":
    main()
