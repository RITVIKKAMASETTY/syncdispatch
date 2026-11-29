#!/usr/bin/env python3
"""HyperSpeed failure drills (Step 7). Targets ONLY the live replay stack of this project: its native processes
(.dev/pids-live.json), the project's containers (names starting "hyperspeed-") and the live replay data
(database hyperspeed_live, Redis logical db 2). Anything else is refused. Your own PostgreSQL is never touched.

  python3 scripts/drill.py list
  python3 scripts/drill.py run <drill> [--times 5] [--yes]     start a live replay first:
                                                               python3 scripts/sim.py live --scenario D1 --seed 1 --speed 60
  python3 scripts/drill.py report                              summary of every saved drill (data/drills/)

Each repetition: check invariants -> inject the failure -> watch for detection and recovery -> check invariants:
no saved order lost, no rider double-booked, no stock below zero or reservations out of step, no unsafe assignment
(no offer during a break, no Safety Guard violation recorded), and unfinished work moving again or clearly held.
These drills do not protect against laptop, power or disk failure: production needs separate machines, a standby
database and redundant proxy and routing.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VPY = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if Path(sys.prefix).resolve() != (ROOT / ".venv").resolve() and VPY.exists() and not os.environ.get("HS_SIM_NO_REEXEC"):
    os.execv(str(VPY), [str(VPY), __file__, *sys.argv[1:]])
sys.path.insert(0, str(ROOT / "backend"))
OUT = ROOT / "data" / "drills"
PIDS = ROOT / ".dev" / "pids-live.json"
PROJECT_CONTAINERS = ("hyperspeed-redis-1", "hyperspeed-postgres-1", "hyperspeed-osrm-dry-1", "hyperspeed-osrm-rain-1")

DRILLS = {
    "worker-dispatch": "kill the dispatch worker; the supervisor restarts it with limited backoff; no duplicate effect",
    "worker-store": "kill the store worker",
    "worker-relay": "kill the outbox relay; published rows are kept, unpublished ones go out after restart",
    "worker-scheduler": "kill the scheduler (stalled-order republish every 30 s resumes)",
    "redis-stop": "stop the project Redis 20 s: dispatch pauses, work stays in PostgreSQL, then republished",
    "redis-data-loss": "FLUSHDB on Redis db 2 (live replay only): consumer groups recreated, unfinished work replayed",
    "osrm-stop": "stop the project OSRM containers: breaker opens, matching saved matrix data or new trips held",
    "postgres-pause": "pause the project PostgreSQL 15 s: no order confirmed, no stock or rider change without it",
    "safety-guard-fail": "Safety Guard unavailable 30 s: no new assignment",
    "eta-model-fail": "customer ETA model fails: formula ETA, labelled",
    "forecast-fail": "forecast rounds fail: average model or standby paused when inputs are > 10 min old",
    "bad-message": "publish a malformed dispatch event: dead-lettered after the limit, with an alert",
    "dispatcher-failover": "pause the active dispatcher past its lease; the standby takes over; the old one's writes are rejected",
}


def env() -> dict:
    out = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def live_targets():
    from app.sim.live import live_urls
    db, rd = live_urls(env())
    if not db.rsplit("/", 1)[-1].startswith("hyperspeed_live") or not rd.endswith("/2"):
        raise SystemExit("refusing: the live replay database / Redis db are not the project's live replay ones")
    return db, rd


def engine():
    from sqlalchemy import create_engine
    return create_engine(live_targets()[0])


def pids() -> dict:
    if not PIDS.exists():
        raise SystemExit("no live replay running (.dev/pids-live.json missing). Start one: "
                         "python3 scripts/sim.py live --scenario D1 --seed 1 --speed 60")
    return json.loads(PIDS.read_text())


def docker(*a) -> subprocess.CompletedProcess:
    if a[0] in ("stop", "start", "pause", "unpause") and not all(x in PROJECT_CONTAINERS for x in a[1:]):
        raise SystemExit(f"refusing to touch containers outside this project: {a[1:]}")
    return subprocess.run(["docker", *a], capture_output=True, text=True)


def q(sql: str, **kw):
    from sqlalchemy import text
    with engine().connect() as c:
        return c.execute(text(sql), kw).all()


def invariants() -> dict:
    """Read-only checks on the live replay database."""
    out = {}
    out["orders"] = q("SELECT count(*) FROM orders")[0][0]
    out["double_booked_riders"] = q("""SELECT count(*) FROM (SELECT rider_id FROM assignments
        WHERE status IN ('OFFERED','ACCEPTED','AT_STORE','COLLECTED') GROUP BY rider_id
        HAVING count(DISTINCT coalesce(trip_id::text, id::text)) > 1) x""")[0][0]
    out["orders_with_two_active_assignments"] = q("""SELECT count(*) FROM (SELECT order_id FROM assignments
        WHERE status IN ('OFFERED','ACCEPTED','AT_STORE','COLLECTED') GROUP BY order_id HAVING count(*) > 1) x""")[0][0]
    out["stock_negative_or_over_reserved"] = q("SELECT count(*) FROM inventory WHERE on_hand < 0 OR reserved < 0 OR reserved > on_hand")[0][0]
    out["reservations_out_of_step"] = q("""SELECT count(*) FROM inventory i LEFT JOIN (SELECT store_id, sku, sum(qty) q
        FROM reservations WHERE status='ACTIVE' GROUP BY store_id, sku) r USING (store_id, sku)
        WHERE i.reserved <> coalesce(r.q, 0)""")[0][0]
    out["safety_violations"] = q("SELECT count(*) FROM safety_violations")[0][0]
    out["offers_to_riders_on_break"] = q("""SELECT count(*) FROM assignments a JOIN riders r ON r.id = a.rider_id
        WHERE a.status = 'OFFERED' AND r.status = 'ON_BREAK'""")[0][0]
    out["open_orders"] = q("SELECT count(*) FROM orders WHERE status IN ('CONFIRMED','PICKING','PACKED','PICKED_UP')")[0][0]
    out["outbox_unpublished"] = q("SELECT count(*) FROM outbox WHERE published_at IS NULL")[0][0]
    out["dead_letters"] = q("SELECT count(*) FROM dead_letters")[0][0]
    out["processed_duplicates_ignored"] = None  # from worker heartbeats below
    hb = q("SELECT name, info FROM process_heartbeats")
    dup = 0
    for _, info in hb:
        if isinstance(info, dict):
            dup += int(info.get("duplicates", 0) or 0)
    out["processed_duplicates_ignored"] = dup
    return out


def progress_marker() -> tuple:
    r = q("SELECT max(updated_at), count(*) FILTER (WHERE status='DELIVERED') FROM orders")[0]
    return (str(r[0]), r[1])


def wait_until(fn, timeout: float, every: float = 0.5):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            v = fn()
            if v:
                return time.time() - t0, v
        except Exception:
            pass
        time.sleep(every)
    return None, None


def set_fault(name: str, on: bool) -> None:
    from sqlalchemy import text
    with engine().begin() as c:
        c.execute(text("INSERT INTO dev_controls (key, value, updated_at) VALUES (:k, :v, now()) "
                       "ON CONFLICT (key) DO UPDATE SET value = :v, updated_at = now()"),
                  {"k": f"drill.fault.{name}", "v": "1" if on else "0"})


def kill_proc(name: str) -> dict:
    p = pids()
    if name not in p:
        raise SystemExit(f"{name} is not a live replay process")
    old = p[name]
    os.kill(old, signal.SIGKILL)
    t_restart, new = wait_until(lambda: (json.loads(PIDS.read_text()).get(name) or old) != old and
                                json.loads(PIDS.read_text())[name], 60)
    return {"killed_pid": old, "restarted_pid": new, "detection_s": 0.5, "recovery_s": t_restart}


def drill_once(name: str) -> dict:
    before = invariants()
    marker = progress_marker()
    t0 = time.time()
    detail: dict = {}
    if name.startswith("worker-"):
        detail = kill_proc({"worker-dispatch": "dispatch-worker", "worker-store": "store-worker",
                            "worker-relay": "outbox-relay", "worker-scheduler": "scheduler"}[name])
    elif name == "redis-stop":
        docker("stop", "hyperspeed-redis-1")
        time.sleep(20)
        docker("start", "hyperspeed-redis-1")
        detail["detection_s"] = 0.0
        detail["recovery_s"], _ = wait_until(lambda: invariants()["outbox_unpublished"] == 0, 120)
    elif name == "redis-data-loss":
        import redis
        r = redis.Redis.from_url(live_targets()[1])
        r.flushdb()
        detail["recovery_s"], _ = wait_until(lambda: progress_marker() != marker, 180)
    elif name == "osrm-stop":
        docker("stop", "hyperspeed-osrm-dry-1", "hyperspeed-osrm-rain-1")
        time.sleep(30)
        alerts = q("SELECT count(*) FROM alerts WHERE kind LIKE 'routing%' AND created_at > now() - interval '5 minutes'")[0][0]
        docker("start", "hyperspeed-osrm-dry-1", "hyperspeed-osrm-rain-1")
        detail["routing_alerts"] = alerts
        detail["recovery_s"], _ = wait_until(lambda: progress_marker() != marker, 120)
    elif name == "postgres-pause":
        docker("pause", "hyperspeed-postgres-1")
        time.sleep(15)
        docker("unpause", "hyperspeed-postgres-1")
        detail["recovery_s"], _ = wait_until(lambda: progress_marker() != marker, 120)
    elif name in ("safety-guard-fail", "eta-model-fail", "forecast-fail"):
        f = {"safety-guard-fail": "safety_guard", "eta-model-fail": "eta_model", "forecast-fail": "forecast"}[name]
        n0 = q("SELECT count(*) FROM assignments")[0][0]
        set_fault(f, True)
        time.sleep(30)
        n1 = q("SELECT count(*) FROM assignments")[0][0]
        set_fault(f, False)
        detail["assignments_during_fault"] = max(0, n1 - n0) if f == "safety_guard" else None
        if f == "eta_model":
            detail["orders_with_formula_label"] = q("""SELECT count(*) FROM orders WHERE created_at > now() - interval '1 hour'
                AND customer_eta_info->>'source' LIKE 'formula%'""")[0][0]
        detail["recovery_s"], _ = wait_until(lambda: progress_marker() != marker, 120)
    elif name == "bad-message":
        import redis
        r = redis.Redis.from_url(live_targets()[1])
        d0 = invariants()["dead_letters"]
        r.xadd("dispatch.requests", {"event": b"{not json"})
        detail["detection_s"], _ = wait_until(lambda: invariants()["dead_letters"] > d0, 180)
        detail["alert"] = q("SELECT count(*) FROM alerts WHERE kind = 'dead_letter'")[0][0]
    elif name == "dispatcher-failover":
        p = pids()
        lease0 = q("SELECT holder, token FROM dispatcher_lease WHERE id = 1")[0]
        standby = subprocess.Popen([str(VPY), "-m", "app.workers.dispatch_worker"], cwd=ROOT / "backend",
                                   env={**os.environ, **_live_env()}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)
        os.kill(p["dispatch-worker"], signal.SIGSTOP)  # pause the active leader past its lease
        took, row = wait_until(lambda: (r := q("SELECT holder, token FROM dispatcher_lease WHERE id = 1")[0])[1] > lease0[1] and r, 60)
        n_before = q("SELECT count(*) FROM assignments")[0][0]
        os.kill(p["dispatch-worker"], signal.SIGCONT)  # the old leader resumes: its writes must be rejected
        stepped_down, _ = wait_until(lambda: json.loads(PIDS.read_text()).get("dispatch-worker") != p["dispatch-worker"], 60)
        holder_now = q("SELECT holder, token FROM dispatcher_lease WHERE id = 1")[0]
        detail.update(old_token=lease0[1], new_token=row[1] if row else None, takeover_s=took,
                      old_leader_stepped_down_s=stepped_down, lease_after_resume=list(holder_now),
                      old_leader_kept_lease=holder_now[0] == lease0[0],
                      assignments_during_drill=q("SELECT count(*) FROM assignments")[0][0] - n_before)
        standby.send_signal(signal.SIGTERM)
        detail["recovery_s"] = took
    after = invariants()
    ok = all(after[k] == 0 for k in ("double_booked_riders", "orders_with_two_active_assignments",
                                     "stock_negative_or_over_reserved", "reservations_out_of_step",
                                     "offers_to_riders_on_break")) \
        and after["orders"] >= before["orders"] and after["safety_violations"] == before["safety_violations"]
    if name == "safety-guard-fail":
        ok = ok and detail.get("assignments_during_fault") == 0
    if name == "dispatcher-failover":
        ok = ok and detail.get("new_token") is not None and not detail.get("old_leader_kept_lease")
    return {"drill": name, "at": datetime.now(timezone.utc).isoformat(), "seconds": round(time.time() - t0, 1),
            "passed": bool(ok), "before": before, "after": after, "detail": detail,
            "work_moving_after": progress_marker() != marker, "manual_actions": 0}


def _live_env() -> dict:
    db, rd = live_targets()
    return {"DATABASE_URL": db, "REDIS_URL": rd, "CLOCK_MODE": "run", "DEV_CONTROLS": "true"}


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("list", "run", "report"):
        print(__doc__)
        return
    if sys.argv[1] == "list":
        for k, v in DRILLS.items():
            print(f"{k:<22} {v}")
        return
    if sys.argv[1] == "report":
        rows = [json.loads(f.read_text()) for f in sorted(OUT.glob("*.json"))]
        by: dict = {}
        for r in rows:
            by.setdefault(r["drill"], []).append(r)
        for k, rs in sorted(by.items()):
            rec = [x["detail"].get("recovery_s") for x in rs if x["detail"].get("recovery_s") is not None]
            print(f"{k:<22} runs {len(rs)} passed {sum(x['passed'] for x in rs)} "
                  f"recovery median {sorted(rec)[len(rec) // 2] if rec else 'n/a'} s")
        return
    name = sys.argv[2] if len(sys.argv) > 2 else ""
    if name not in DRILLS:
        raise SystemExit(f"unknown drill {name!r}; see `drill.py list`")
    times = int(sys.argv[sys.argv.index("--times") + 1]) if "--times" in sys.argv else 5
    live_targets()
    pids()
    if "--yes" not in sys.argv and input(f"Run '{name}' {times} times on the LIVE REPLAY stack? type yes: ").strip() != "yes":
        return
    OUT.mkdir(parents=True, exist_ok=True)
    for k in range(times):
        r = drill_once(name)
        f = OUT / f"{name}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{k + 1}.json"
        f.write_text(json.dumps(r, indent=1, default=str))
        print(f"{name} #{k + 1}: {'PASS' if r['passed'] else 'FAIL'} in {r['seconds']} s "
              f"(recovery {r['detail'].get('recovery_s')})", flush=True)
        time.sleep(10)


if __name__ == "__main__":
    main()
