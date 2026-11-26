#!/usr/bin/env python3
"""Read-only system check for HyperSpeed. Changes nothing. Standard library only.

    python3 scripts/check.py        (Windows: py scripts\\check.py)
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IS_WIN = os.name == "nt"


def out(cmd: list[str], timeout: float = 10) -> str | None:
    exe = shutil.which(cmd[0])
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *cmd[1:]], capture_output=True, text=True, timeout=timeout)
        return (r.stdout + r.stderr).strip() if r.returncode == 0 else None
    except Exception:
        return None


def ver(text: str | None) -> tuple[int, ...]:
    if not text:
        return ()
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    return tuple(int(x) for x in m.groups() if x) if m else ()


def env_file() -> dict:
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def port_busy(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    rows: list[tuple[str, str, str, str]] = []
    problems: list[str] = []

    rows.append(("Operating system", "found", f"{platform.system()} {platform.release()} ({platform.machine()})", "-"))

    py = sys.version.split()[0]
    ok = sys.version_info >= (3, 12)
    rows.append(("Python", "found" if ok else "too old", py, f"{sys.executable} -> project .venv" if ok else "need 3.12+"))
    if not ok:
        problems.append("Python 3.12+ is required")

    try:
        pip = subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True, text=True).stdout
    except Exception:
        pip = None
    rows.append(("pip", "found" if pip else "missing", (pip or "").split(" from ")[0], "inside .venv only"))

    venv_py = ROOT / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")
    fa = None
    if venv_py.exists():
        try:
            fa = subprocess.run([str(venv_py), "-c", "import fastapi;print(fastapi.__version__)"],
                                capture_output=True, text=True).stdout.strip() or None
        except Exception:
            pass
    rows.append(("FastAPI (.venv)", "found" if fa else "not installed", fa or "-",
                 "installed by dev.py setup" if not fa else "project venv"))

    node = out(["node", "--version"])
    nv = ver(node)
    node_ok = bool(nv) and (nv >= (22, 12) or (nv[0] == 20 and nv >= (20, 19)))
    rows.append(("Node.js", "found" if node_ok else ("too old" if node else "missing"), node or "-",
                 "Vite 8 needs 20.19+ or 22.12+"))
    if not node_ok:
        problems.append("Node.js 20.19+ / 22.12+ is required")
    npmv = out(["npm.cmd" if IS_WIN else "npm", "--version"])
    rows.append(("npm", "found" if npmv else "missing", npmv or "-", "npm ci in frontend/"))
    fe = (ROOT / "frontend" / "node_modules").exists()
    rows.append(("React setup (frontend/)", "installed" if fe else "not installed",
                 "node_modules present" if fe else "-", "installed by dev.py setup" if not fe else "-"))

    pg = out(["postgres", "--version"]) or out(["psql", "--version"])
    ready = out(["pg_isready", "-h", "127.0.0.1"])
    pgv = ver(pg)
    rows.append(("PostgreSQL (local)", "found" if pg else "missing", pg or "-",
                 ("running" if ready else "not running") + "; see POSTGRES_MODE in .env"))

    dk = out(["docker", "--version"])
    dc = out(["docker", "compose", "version"])
    engine = out(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=15)
    rows.append(("Docker CLI", "found" if dk else "missing", dk or "-", "Redis (+ Postgres if chosen)"))
    rows.append(("Docker Compose", "found" if dc else "missing", dc or "-", "docker compose"))
    rows.append(("Docker engine", "running" if engine else "not running", engine or "-", "must be running"))
    if not dk or not dc:
        problems.append("Docker with Compose is required")
    elif not engine:
        problems.append("Start Docker (Docker Desktop) before dev.py up")

    env = env_file()
    mode = env.get("POSTGRES_MODE", "docker")
    rows.append(("POSTGRES_MODE", "configured" if env else "no .env yet", mode,
                 "Docker postgres:19.0" if mode == "docker" else "your local PostgreSQL"))
    if pgv and pgv[0] < 16 and mode == "local":
        problems.append(f"Local PostgreSQL {pgv[0]} is end-of-life; prefer POSTGRES_MODE=docker")

    print()
    w = [max(len(r[i]) for r in rows + [("Need", "Status", "Version", "Use")]) for i in range(4)]
    head = ("Need", "Status", "Version", "Use")
    print("  ".join(h.ljust(w[i]) for i, h in enumerate(head)))
    print("  ".join("-" * w[i] for i in range(4)))
    for r in rows:
        print("  ".join(c.ljust(w[i]) for i, c in enumerate(r)))

    print("\nPorts (127.0.0.1):")
    ports = [("WEB_PORT", 5173), ("API_PORT", 8000), ("REDIS_PORT", 6379), ("TEST_REDIS_PORT", 6390),
             ("POSTGRES_PORT", 5433), ("E2E_API_PORT", 8100), ("E2E_WEB_PORT", 5174)]
    for key, default in ports:
        p = int(env.get(key, default))
        print(f"  {key:<16} {p:<6} {'busy' if port_busy(p) else 'free'}")
    print("  (busy is expected for ports this project is already using)")

    if problems:
        print("\nProblems:")
        for p in problems:
            print(f"  - {p}")
        sys.exit(1)
    print("\nAll required tools are present.")


if __name__ == "__main__":
    main()
