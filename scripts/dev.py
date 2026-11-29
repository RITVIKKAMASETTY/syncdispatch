#!/usr/bin/env python3
"""HyperSpeed developer tool (standard library only, works on macOS, Linux and Windows).

  python scripts/dev.py setup   create .venv, install locked deps, npm ci, Playwright browser, .env
  python scripts/dev.py up      start Docker data services, migrate + seed, start all native processes
  python scripts/dev.py down    stop what this project started (never your local PostgreSQL)
  python scripts/dev.py test    run backend, frontend and end-to-end tests (test DB + test Redis only)
  python scripts/dev.py reset   destroy ONLY this project's demo data, after confirmation
  python scripts/dev.py gen-api regenerate frontend/src/shared/api/schema.d.ts from OpenAPI

On Windows use `py scripts\\dev.py ...`; on macOS/Linux use `python3 scripts/dev.py ...`.
"""
from __future__ import annotations

import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
VENV = ROOT / ".venv"
ENV_FILE = ROOT / ".env"
STATE = ROOT / ".dev"
IS_WIN = os.name == "nt"
VPY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")
COLORS = ["36", "35", "33", "32", "34", "31", "96", "95"]


# ---------------------------------------------------------------- helpers

def say(msg: str) -> None:
    print(f"\033[1;36m==>\033[0m {msg}", flush=True)


def die(msg: str, code: int = 1) -> None:
    print(f"\033[1;31mERROR:\033[0m {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def run(cmd, cwd=None, env=None, check=True, capture=False) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in cmd], cwd=cwd, env=env, check=check, text=True,
                          capture_output=capture)


def read_env() -> dict[str, str]:
    env: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def write_env_value(key: str, value: str) -> None:
    lines = ENV_FILE.read_text().splitlines()
    out, done = [], False
    for line in lines:
        if line.startswith(f"{key}="):
            out.append(f"{key}={value}")
            done = True
        else:
            out.append(line)
    if not done:
        out.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(out) + "\n")


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def compose(*args, check=True, capture=False):
    return run(["docker", "compose", "--project-directory", ROOT, "-f", ROOT / "docker-compose.yml", *args],
               cwd=ROOT, check=check, capture=capture)


def npm() -> str:
    exe = shutil.which("npm.cmd" if IS_WIN else "npm")
    if not exe:
        die("npm not found. Install Node.js 22.12+ (see README).")
    return exe


def npx() -> str:
    exe = shutil.which("npx.cmd" if IS_WIN else "npx")
    if not exe:
        die("npx not found.")
    return exe


def child_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env.update(read_env())
    env["PYTHONUNBUFFERED"] = "1"
    env.pop("HS_FAULT_CRASH_AFTER_COMMIT", None)
    if extra:
        env.update(extra)
    return env


def require_venv():
    if not VPY.exists():
        die("Virtual environment missing. Run: python scripts/dev.py setup")


def require_env():
    if not ENV_FILE.exists():
        die(".env missing. Run: python scripts/dev.py setup")


# ---------------------------------------------------------------- setup

def ensure_env_file():
    if ENV_FILE.exists():
        say(".env exists; keeping it")
        return
    say("creating .env from .env.example with random secrets")
    text = (ROOT / ".env.example").read_text()
    pw = secrets.token_urlsafe(18).replace("-", "x").replace("_", "y")
    text = text.replace("POSTGRES_PASSWORD=change-me", f"POSTGRES_PASSWORD={pw}")
    text = text.replace("hyperspeed:change-me@", f"hyperspeed:{pw}@")
    text = text.replace("JWT_SECRET=change-me-to-a-long-random-string", f"JWT_SECRET={secrets.token_hex(32)}")
    ENV_FILE.write_text(text)
    ENV_FILE.chmod(0o600) if not IS_WIN else None
    choose_ports()


def choose_ports():
    """If a configured port is busy (for example a local Redis on 6379), pick a free one."""
    env = read_env()
    for key in ("REDIS_PORT", "TEST_REDIS_PORT", "POSTGRES_PORT", "API_PORT", "WEB_PORT", "E2E_API_PORT",
                "E2E_WEB_PORT"):
        if key == "POSTGRES_PORT" and env.get("POSTGRES_MODE", "docker") != "docker":
            continue
        port = int(env[key])
        if port_free(port):
            continue
        new = port + 1
        while not port_free(new):
            new += 1
        say(f"port {port} for {key} is busy; using {new}")
        write_env_value(key, str(new))
        env = read_env()
        if key == "REDIS_PORT":
            write_env_value("REDIS_URL", f"redis://127.0.0.1:{new}/0")
        if key == "TEST_REDIS_PORT":
            write_env_value("TEST_REDIS_URL", f"redis://127.0.0.1:{new}/0")
        if key == "POSTGRES_PORT":
            for k in ("DATABASE_URL", "TEST_DATABASE_URL"):
                write_env_value(k, env[k].replace(f":{port}/", f":{new}/"))


def cmd_setup():
    if sys.version_info < (3, 12):
        die(f"Python 3.12+ needed, found {sys.version.split()[0]}")
    ensure_env_file()
    if not VPY.exists():
        say(f"creating virtual environment in {VENV}")
        run([sys.executable, "-m", "venv", VENV])
    say("installing locked Python dependencies (hash-checked)")
    run([VPY, "-m", "pip", "install", "--disable-pip-version-check", "-q", "--require-hashes", "-r",
         BACKEND / "requirements-dev.lock"])
    say("installing locked frontend dependencies (npm ci)")
    run([npm(), "ci", "--no-audit", "--no-fund"], cwd=FRONTEND)
    say("installing Playwright Chromium (user cache)")
    run([npx(), "playwright", "install", "chromium"], cwd=FRONTEND)
    say("setup complete. Next: python scripts/dev.py up")


# ---------------------------------------------------------------- data services

def data_services_up(include_test: bool = False):
    env = read_env()
    services = ["redis"]
    profiles = []
    if env.get("POSTGRES_MODE", "docker") == "docker":
        services.append("postgres")
        profiles += ["--profile", "postgres"]
    if include_test:
        services.append("redis-test")
        profiles += ["--profile", "test"]
    if osrm_built():
        services += ["osrm-dry", "osrm-rain"]
        profiles += ["--profile", "osrm"]
        if include_test:
            services += ["osrm-dry-test", "osrm-rain-test"]
            profiles += ["--profile", "osrm-test"]
    else:
        say("road routing data not built yet (python3 scripts/map.py build); OSRM services not started")
    say(f"starting Docker data services: {', '.join(services)}")
    compose(*profiles, "up", "-d", "--wait", *services)
    ensure_databases()


def osrm_built() -> bool:
    """OSRM datasets exist (built by scripts/map.py build). Maps are never rebuilt on start."""
    return all((ROOT / "data" / "osrm" / p / "zone.osrm.mldgr").exists() for p in ("dry", "rain"))


def ensure_databases():
    """Create the test database inside OUR PostgreSQL if it does not exist."""
    require_venv()
    code = (
        "import sys\n"
        "from sqlalchemy import create_engine, text\n"
        "from sqlalchemy.engine import make_url\n"
        "for url in sys.argv[1:]:\n"
        "    u = make_url(url)\n"
        "    admin = create_engine(u.set(database='postgres'), isolation_level='AUTOCOMMIT')\n"
        "    with admin.connect() as c:\n"
        "        if not c.execute(text('SELECT 1 FROM pg_database WHERE datname=:n'), {'n': u.database}).scalar():\n"
        "            c.execute(text(f'CREATE DATABASE \"{u.database}\"'))\n"
        "            print('created database', u.database)\n"
        "    admin.dispose()\n"
    )
    env = read_env()
    for attempt in range(20):
        r = run([VPY, "-c", code, env["DATABASE_URL"], env["TEST_DATABASE_URL"]], cwd=BACKEND, check=False,
                capture=True)
        if r.returncode == 0:
            if r.stdout.strip():
                print(r.stdout.strip())
            return
        time.sleep(1)
    die(f"could not reach PostgreSQL:\n{r.stderr[-800:]}")


def migrate(extra_env: dict | None = None):
    say("running migrate (Alembic + idempotent seed)")
    r = run([VPY, "-m", "app.workers.migrate"], cwd=BACKEND, env=child_env({"PROCESS_NAME": "migrate", **(extra_env or {})}),
            check=False)
    if r.returncode != 0:
        die("migrate failed")
    say("migrate exited successfully")


# ---------------------------------------------------------------- process supervisor

class Proc:
    def __init__(self, name, cmd, cwd, env, color, restart=True):
        self.name, self.cmd, self.cwd, self.env, self.color, self.restart = name, cmd, cwd, env, color, restart
        self.p: subprocess.Popen | None = None
        self.failures = 0
        self.tail: list[str] = []

    def start(self):
        kw = {}
        if IS_WIN:
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        self.p = subprocess.Popen([str(c) for c in self.cmd], cwd=self.cwd, env=self.env, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1, **kw)
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        prefix = f"\033[{self.color}m{self.name:>15} |\033[0m "
        for line in self.p.stdout:
            line = line.rstrip()
            self.tail = (self.tail + [line])[-15:]
            print(prefix + line, flush=True)

    def stop(self, timeout=8):
        if not self.p or self.p.poll() is not None:
            return
        try:
            if IS_WIN:
                self.p.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                os.killpg(self.p.pid, signal.SIGTERM)
        except Exception:
            self.p.terminate()
        try:
            self.p.wait(timeout)
        except subprocess.TimeoutExpired:
            if IS_WIN:
                self.p.kill()
            else:
                os.killpg(self.p.pid, signal.SIGKILL)


def build_procs(env: dict, api_port: str, web_port: str, reload: bool = True) -> list[Proc]:
    def py(name, module_args, restart=True):
        return Proc(name, [VPY, *module_args], BACKEND, {**env, "PROCESS_NAME": name}, "", restart)

    api_cmd = ["-m", "uvicorn", "app.api.main:app", "--host", "127.0.0.1", "--port", api_port]
    if reload:
        api_cmd += ["--reload", "--reload-dir", "app"]
    procs = [
        py("api", api_cmd),
        py("outbox-relay", ["-m", "app.workers.outbox_relay"]),
        py("store-worker", ["-m", "app.workers.store_worker"]),
        py("dispatch-worker", ["-m", "app.workers.dispatch_worker"]),
        py("scheduler", ["-m", "app.workers.scheduler"]),
        py("forecast-worker", ["-m", "app.workers.forecast_worker"]),  # Step 5: forecasts and standby suggestions
        py("conditions-worker", ["-m", "app.workers.conditions_worker"]),  # Step 6: rain / shortage levels, timeouts, transfers
        Proc("web", [npm(), "run", "dev", "--", "--port", web_port, "--strictPort", "--host", "127.0.0.1"],
             FRONTEND, {**env, "VITE_API_TARGET": f"http://127.0.0.1:{api_port}"}, "", True),
    ]
    for i, p in enumerate(procs):
        p.color = COLORS[i % len(COLORS)]
    return procs


def supervise(procs: list[Proc], stop_event: threading.Event, pidfile_name: str = "pids.json"):
    pidfile = STATE / pidfile_name
    STATE.mkdir(exist_ok=True)
    for p in procs:
        p.start()
    pidfile.write_text(json.dumps({p.name: p.p.pid for p in procs}))
    next_restart: dict[str, float] = {}
    try:
        while not stop_event.is_set():
            for p in procs:
                code = p.p.poll()
                if code is None:
                    if p.failures and time.time() - next_restart.get(p.name + ":ok", 0) > 60:
                        p.failures = 0
                    continue
                if not p.restart:
                    continue
                due = next_restart.get(p.name)
                if due is None:
                    p.failures += 1
                    delay = min(30, 2 ** (p.failures - 1))
                    print(f"\033[1;31m{p.name} exited with code {code}; restarting in {delay}s. Last output:\033[0m")
                    for line in p.tail[-8:]:
                        print(f"    {line}")
                    next_restart[p.name] = time.time() + delay
                elif time.time() >= due:
                    next_restart.pop(p.name, None)
                    next_restart[p.name + ":ok"] = time.time()
                    p.start()
                    pidfile.write_text(json.dumps({q.name: q.p.pid for q in procs}))
            stop_event.wait(0.5)
    finally:
        say("stopping native processes")
        for p in reversed(procs):
            p.stop()
        pidfile.unlink(missing_ok=True)
        say("all native processes stopped")


def wait_http(url: str, timeout: float = 60) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        try:
            with urllib.request.urlopen(url, timeout=2) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.5)
    return False


def cmd_up():
    require_env()
    require_venv()
    data_services_up()
    migrate()
    env = read_env()
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    procs = build_procs(child_env(), env["API_PORT"], env["WEB_PORT"])

    def announce():
        if wait_http(f"http://127.0.0.1:{env['API_PORT']}/health/ready", 60):
            say(f"API ready. Open http://localhost:{env['WEB_PORT']}  (Ctrl+C stops everything)")
    threading.Thread(target=announce, daemon=True).start()
    supervise(procs, stop)


def cmd_down():
    require_env()
    for pidfile in (STATE / "pids.json", STATE / "pids-live.json"):  # demo stack and live replay stack
        if not pidfile.exists():
            continue
        for name, pid in json.loads(pidfile.read_text()).items():
            try:
                if IS_WIN:
                    run(["taskkill", "/PID", str(pid), "/T", "/F"], check=False, capture=True)
                else:
                    os.killpg(pid, signal.SIGTERM)
                say(f"stopped {name} (pid {pid})")
            except ProcessLookupError:
                pass
        pidfile.unlink(missing_ok=True)
    say("stopping this project's Docker services (volumes are kept)")
    compose("--profile", "postgres", "--profile", "test", "--profile", "osrm", "--profile", "osrm-test", "stop",
            check=False)
    say("done. Your local PostgreSQL (if any) was not touched.")


def cmd_reset():
    require_env()
    require_venv()
    env = read_env()
    print("This destroys ONLY HyperSpeed demo data:")
    print(f"  - every table in database: {env['DATABASE_URL'].rsplit('/', 1)[-1]}")
    print(f"  - demo Redis at {env['REDIS_URL']}")
    if input("Type 'reset' to continue: ").strip() != "reset":
        say("cancelled")
        return
    data_services_up()
    code = (
        "import sys\nfrom sqlalchemy import create_engine, text\nimport redis\n"
        "e = create_engine(sys.argv[1])\n"
        "with e.begin() as c:\n"
        "    c.execute(text('DROP SCHEMA public CASCADE')); c.execute(text('CREATE SCHEMA public'))\n"
        "redis.Redis.from_url(sys.argv[2]).flushdb()\nprint('demo data destroyed')\n"
    )
    run([VPY, "-c", code, env["DATABASE_URL"], env["REDIS_URL"]], cwd=BACKEND)
    migrate()


# ---------------------------------------------------------------- tests

def test_env() -> dict:
    env = read_env()
    return {"DATABASE_URL": env["TEST_DATABASE_URL"], "REDIS_URL": env["TEST_REDIS_URL"], "RUN_ID": "test",
            "LOG_LEVEL": "WARNING", "DEV_CONTROLS": "true",
            "OSRM_DRY_PORT": env.get("TEST_OSRM_DRY_PORT", "5111"), "OSRM_RAIN_PORT": env.get("TEST_OSRM_RAIN_PORT", "5112")}


def cmd_test(args: list[str]):
    require_env()
    require_venv()
    only = args[0] if args else "all"
    data_services_up(include_test=True)
    results = {}
    if only in ("all", "backend"):
        say("backend tests (pytest) against the TEST database and TEST Redis")
        r = run([VPY, "-m", "pytest", *args[1:]], cwd=BACKEND, env=child_env(test_env()), check=False)
        results["backend (pytest)"] = r.returncode
    if only in ("all", "frontend"):
        say("frontend unit tests (vitest) and type check")
        r1 = run([npm(), "run", "typecheck"], cwd=FRONTEND, check=False)
        r2 = run([npm(), "test", "--", "--run"], cwd=FRONTEND, check=False)
        results["frontend (tsc + vitest)"] = r1.returncode or r2.returncode
    if only in ("all", "e2e"):
        results["e2e (playwright)"] = run_e2e()
    print()
    say("test summary")
    for k, v in results.items():
        print(f"  {'PASS' if v == 0 else 'FAIL'}  {k}")
    sys.exit(0 if all(v == 0 for v in results.values()) else 1)


def run_e2e() -> int:
    """Start a separate stack on E2E ports against the TEST database and TEST Redis."""
    env = read_env()
    api_port, web_port = env["E2E_API_PORT"], env["E2E_WEB_PORT"]
    for p in (api_port, web_port):
        if not port_free(int(p)):
            say(f"port {p} busy; cannot run e2e stack")
            return 1
    say("resetting TEST database and TEST Redis for e2e")
    code = (
        "import sys\nfrom sqlalchemy import create_engine, text\nimport redis\n"
        "e = create_engine(sys.argv[1])\n"
        "with e.begin() as c:\n"
        "    c.execute(text('DROP SCHEMA public CASCADE')); c.execute(text('CREATE SCHEMA public'))\n"
        "redis.Redis.from_url(sys.argv[2]).flushdb()\n"
    )
    run([VPY, "-c", code, env["TEST_DATABASE_URL"], env["TEST_REDIS_URL"]], cwd=BACKEND)
    extra = {**test_env(), "RUN_ID": "e2e", "LOG_LEVEL": "WARNING", "OFFER_TIMEOUT_SECONDS": "300"}
    migrate(extra)
    procs = build_procs(child_env(extra), api_port, web_port, reload=False)
    stop = threading.Event()
    t = threading.Thread(target=supervise, args=(procs, stop, "pids-e2e.json"), daemon=True)
    t.start()
    try:
        if not wait_http(f"http://127.0.0.1:{api_port}/health/ready", 60) or not wait_http(
                f"http://127.0.0.1:{web_port}/", 60):
            say("e2e stack did not become ready")
            return 1
        say("running Playwright")
        r = run([npx(), "playwright", "test"], cwd=FRONTEND,
                env=child_env({"E2E_BASE_URL": f"http://127.0.0.1:{web_port}",
                               "E2E_API_URL": f"http://127.0.0.1:{api_port}"}), check=False)
        return r.returncode
    finally:
        stop.set()
        t.join(30)


def cmd_gen_api():
    require_venv()
    out = FRONTEND / "src/shared/api/openapi.json"
    say("exporting OpenAPI schema")
    r = run([VPY, "-c", "import json; from app.api.main import app; print(json.dumps(app.openapi(), indent=1))"],
            cwd=BACKEND, env=child_env(), capture=True)
    out.write_text(r.stdout)
    say("generating TypeScript types")
    run([npx(), "openapi-typescript", out, "-o", FRONTEND / "src/shared/api/schema.d.ts"], cwd=FRONTEND)


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd, rest = sys.argv[1], sys.argv[2:]
    table = {"setup": cmd_setup, "up": cmd_up, "down": cmd_down, "reset": cmd_reset, "gen-api": cmd_gen_api}
    if cmd == "test":
        cmd_test(rest)
    elif cmd in table:
        table[cmd]()
    else:
        die(f"unknown command {cmd!r}. Try: setup, up, down, test, reset, gen-api")


if __name__ == "__main__":
    main()
