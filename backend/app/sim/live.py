"""Live replay launcher (Step 3): `python3 scripts/sim.py live --scenario S3 --seed 1 --speed 60`.

Starts a SEPARATE stack so the Step 1/2 demo data is never touched:
  * database  hyperspeed_live   (same project PostgreSQL; LIVE_DATABASE_URL overrides)
  * Redis     logical db 2      of the project Redis   (LIVE_REDIS_URL overrides)
  * ports     API 8011, web 5181 (LIVE_API_PORT / LIVE_WEB_PORT override)
Every process (api, outbox-relay, store-worker, dispatch-worker, scheduler) runs with the ONE shared run clock
(CLOCK_MODE=run), return-to-store and the shared capacity limit on, plus the simulated actors (live_driver),
which act only through the same HTTP API commands as people do.

Start always begins a fresh run (new run id): the live-replay database and its Redis db are wiped first.
Reset (from the ops screen, typed confirmation) does the same while running. Ctrl+C stops everything.
"""
from __future__ import annotations

import importlib.util
import json
import signal
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[3]
BACKEND = ROOT / "backend"


def _dev():
    spec = importlib.util.spec_from_file_location("hs_dev", ROOT / "scripts" / "dev.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def live_urls(env: dict) -> tuple[str, str]:
    db = env.get("LIVE_DATABASE_URL") or str(make_url(env["DATABASE_URL"]).set(database="hyperspeed_live")
                                              .render_as_string(hide_password=False))
    rd = env.get("LIVE_REDIS_URL") or env["REDIS_URL"].rsplit("/", 1)[0] + "/2"
    demo_db, test_db = make_url(env["DATABASE_URL"]).database, make_url(env["TEST_DATABASE_URL"]).database
    if make_url(db).database in (demo_db, test_db):
        raise SystemExit("LIVE_DATABASE_URL must name its own database (never the demo or test database)")
    if rd.rstrip("/").endswith("/0") and rd.split("/")[2] == env["REDIS_URL"].split("/")[2]:
        raise SystemExit("LIVE_REDIS_URL must not be the demo Redis database (db 0)")
    return db, rd


def ensure_database(url: str) -> None:
    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname=:n"), {"n": u.database}).scalar():
            c.execute(text(f'CREATE DATABASE "{u.database}"'))
            print(f"created database {u.database}")
    admin.dispose()


def wipe_live_data(db_url: str, redis_url: str) -> None:
    """Destroys ONLY the live-replay database schema and the live-replay Redis logical database."""
    import redis

    e = create_engine(db_url)
    with e.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE"))
        c.execute(text("CREATE SCHEMA public"))
    e.dispose()
    redis.Redis.from_url(redis_url).flushdb()


def read_clock(db_url: str) -> dict | None:
    e = create_engine(db_url, pool_pre_ping=True)
    try:
        with e.connect() as c:
            row = c.execute(text("SELECT run_id, state, speed FROM run_clock WHERE id = 1")).mappings().first()
            return dict(row) if row else None
    except Exception:
        return None
    finally:
        e.dispose()


def launch(scenario: str, seed: int, speed: float, e2e: bool = False, open_browser: bool = True,
           paused: bool = False, policy: str = "baseline") -> None:
    dev = _dev()
    dev.require_env()
    dev.require_venv()
    env = dev.read_env()
    db_url, redis_url = live_urls(env)
    api_port = env.get("LIVE_API_PORT", "8011")
    web_port = env.get("LIVE_WEB_PORT", "5181")
    for p in (api_port, web_port):
        if not dev.port_free(int(p)):
            raise SystemExit(f"port {p} is busy (is a live replay already running?). Set LIVE_API_PORT / LIVE_WEB_PORT.")
    dev.data_services_up()
    ensure_database(db_url)
    from app.sim.world import load_config
    cfg, _ = load_config()
    stress = scenario == "S6"
    extra = {
        "DATABASE_URL": db_url, "REDIS_URL": redis_url, "RUN_ID": "live-replay", "CLOCK_MODE": "run",
        "SIM_LIVE": "true", "DEV_CONTROLS": "true", "RIDER_RETURN_TO_STORE": "true",
        "CAPACITY_LIMIT_ENABLED": "true", "CAPACITY_STRESS_BYPASS": "true" if stress else "false",
        "CAPACITY_WINDOW_S": str(cfg["capacity"]["window_s"]), "CAPACITY_ACCEPT_MAX": str(cfg["capacity"]["accept_max"]),
        "CAPACITY_WARN_MAX": str(cfg["capacity"]["warn_max"]), "CAPACITY_MAX_QUOTE_S": str(cfg["capacity"]["max_quote_s"]),
        "STORE_PICKERS_DEFAULT": str(cfg["stores"]["pickers"]["default"]),
        "PLANNING_RESERVE_S": str(cfg.get("safety", {}).get("planning_reserve_s", 0.0)),
        "SIM_SERVICE_WINDOW_S": str(cfg["metrics"]["service_window_s"]),
        "LOG_LEVEL": "WARNING" if e2e else env.get("LOG_LEVEL", "INFO"),
        "SIM_API_URL": f"http://127.0.0.1:{api_port}", "SIM_AUTOSTART": "false" if paused else "true",
        "DISPATCH_POLICY": policy,
    }
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    first = True
    while not stop.is_set():
        print(f"==> preparing a fresh live replay: {scenario} seed {seed} at {speed:g}x "
              f"(database {make_url(db_url).database}, Redis {redis_url.rsplit('/', 1)[-1]})", flush=True)
        wipe_live_data(db_url, redis_url)
        dev.migrate(extra)
        r = subprocess.run([str(dev.VPY), "-m", "app.sim.live_seed", "--scenario", scenario, "--seed", str(seed),
                            "--speed", str(speed), "--paused"], cwd=BACKEND, env=dev.child_env(extra),
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f"live seed failed:\n{r.stdout[-1500:]}\n{r.stderr[-1500:]}")
        info = json.loads(r.stdout.strip().splitlines()[-1])
        print(f"==> run {info['run_id']}: tape {info['tape_sha256'][:12]}, {info['orders']} order attempts, "
              f"{info['riders']} riders", flush=True)
        procs = dev.build_procs(dev.child_env(extra), api_port, web_port, reload=False)
        procs.append(dev.Proc("sim-driver", [dev.VPY, "-m", "app.sim.live_driver"], BACKEND,
                              {**dev.child_env(extra), "PROCESS_NAME": "sim-driver"}, "93", True))
        run_stop = threading.Event()
        t = threading.Thread(target=dev.supervise, args=(procs, run_stop, "pids-live.json"), daemon=True)
        t.start()
        if dev.wait_http(f"http://127.0.0.1:{api_port}/health/ready", 90):
            url = f"http://localhost:{web_port}/ops"
            print(f"==> live replay ready: {url}  (Customer/Store/Rider screens under the same address; Ctrl+C stops)",
                  flush=True)
            if first and open_browser and not e2e:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
        first = False
        reset = False
        while not stop.is_set():
            st = read_clock(db_url)
            if st and st["state"] == "resetting":
                print(f"==> reset requested for {st['run_id']}: stopping and starting a fresh run", flush=True)
                reset = True
                break
            if not t.is_alive():
                break
            stop.wait(1.0)
        run_stop.set()
        t.join(60)
        if not reset:
            break
    print("==> live replay stopped (demo data untouched)", flush=True)


if __name__ == "__main__":
    launch(sys.argv[1] if len(sys.argv) > 1 else "S1", int(sys.argv[2]) if len(sys.argv) > 2 else 1,
           float(sys.argv[3]) if len(sys.argv) > 3 else 60.0)
