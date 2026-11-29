#!/usr/bin/env python3
"""HyperSpeed project database backup / restore check (Step 7). Only THIS project's PostgreSQL databases are ever
touched (the project container on 127.0.0.1:5433, names starting with "hyperspeed"); your own PostgreSQL is never
used. Passwords stay in .env and are passed to the tools through PGPASSWORD, never printed.

  python3 scripts/backup.py versions                 client tool and server versions (must match major versions)
  python3 scripts/backup.py backup [--test]          pg_dump -Fc of the project (or test) database -> data/backups/
  python3 scripts/backup.py restore-check [--test]   newest backup -> NEW database hyperspeed_restore_<time>, then
                                                     compare every table (row count + content checksum)
  python3 scripts/backup.py cleanup                  drop hyperspeed_restore_* databases only

What can be lost: everything written after the newest backup (backup age = the recovery point). Run a backup before
a demo; production would need continuous WAL archiving and a standby database instead.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
BACKUPS = ROOT / "data" / "backups"


def env() -> dict:
    out = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def target(test: bool) -> dict:
    url = urlparse(env()["TEST_DATABASE_URL" if test else "DATABASE_URL"].replace("postgresql+psycopg", "postgresql"))
    db = url.path.lstrip("/")
    if not db.startswith("hyperspeed") or url.port != 5433 or url.hostname not in ("127.0.0.1", "localhost"):
        raise SystemExit(f"refusing: {db} on {url.hostname}:{url.port} is not this project's database")
    return {"host": url.hostname, "port": str(url.port), "user": url.username, "password": url.password, "db": db}


def tool(name: str) -> str:
    return name  # run inside the project container (see run())


CONTAINER = "hyperspeed-postgres-1"  # the project's own PostgreSQL container (tools match the server version)


def run(args: list[str], t: dict, capture=True, stdin=None, stdout=None) -> subprocess.CompletedProcess:
    """Client tools run INSIDE the project container (same major version as the server); host tools are only a
    fallback when the container is not used. The password goes through the environment, never the command line."""
    e = {**os.environ, "PGPASSWORD": t["password"] or ""}
    name = Path(args[0]).name
    if name in ("pg_dump", "pg_restore", "psql") and t.get("docker", True):
        inner = [name] + [a for a in args[1:]]
        inner = [x if x != t["host"] else "127.0.0.1" for x in inner]
        inner = [x if x != t["port"] else "5432" for x in inner]
        args = ["docker", "exec", "-i", "-e", "PGPASSWORD", CONTAINER, *inner]
    r = subprocess.run(args, env=e, capture_output=capture and stdout is None, text=stdout is None, stdin=stdin,
                       stdout=stdout)
    if r.returncode:
        raise SystemExit(f"{Path(args[0]).name} failed: {r.stderr.strip()[-800:]}")
    return r


def psql(t: dict, db: str, sql: str) -> str:
    return run([tool("psql"), "-h", t["host"], "-p", t["port"], "-U", t["user"], "-d", db, "-At", "-c", sql], t).stdout.strip()


def cmd_versions(test: bool) -> dict:
    t = target(test)
    client = run([tool("pg_dump"), "--version"], t).stdout.strip()
    server = psql(t, t["db"], "SHOW server_version")
    print(json.dumps({"pg_dump": client, "server": server}, indent=1))
    import re
    cmaj = re.search(r"(\d+)(\.\d+)?", client.split(")", 1)[-1] if ")" in client else client)
    if cmaj is None or cmaj.group(1) != server.split(".")[0]:
        raise SystemExit("pg_dump major version differs from the server: use a matching client")
    return {"client": client, "server": server}


def cmd_backup(test: bool) -> Path:
    t = target(test)
    cmd_versions(test)
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    f = BACKUPS / f"{t['db']}-{stamp}.dump"
    t0 = time.time()
    with open(f, "wb") as out:
        run([tool("pg_dump"), "-h", t["host"], "-p", t["port"], "-U", t["user"], "-Fc", t["db"]], t, stdout=out)
    (f.with_suffix(".json")).write_text(json.dumps({"db": t["db"], "at": stamp, "bytes": f.stat().st_size,
                                                    "seconds": round(time.time() - t0, 1)}, indent=1))
    print(f"backup {f.relative_to(ROOT)} ({f.stat().st_size / 1e6:.1f} MB, {time.time() - t0:.1f} s)")
    return f


def tables(t: dict, db: str) -> list[str]:
    return [x for x in psql(t, db, "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1").splitlines() if x]


def fingerprint(t: dict, db: str, table: str) -> tuple[int, str]:
    out = psql(t, db, f'SELECT count(*), coalesce(md5(string_agg(x::text, \'|\' ORDER BY x::text)), \'\') FROM "{table}" x')
    n, h = out.split("|")
    return int(n), h


def cmd_restore_check(test: bool) -> dict:
    t = target(test)
    dumps = sorted(BACKUPS.glob(f"{t['db']}-*.dump"))
    if not dumps:
        raise SystemExit("no backup yet: run `backup` first")
    f = dumps[-1]
    new = f"hyperspeed_restore_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}"
    psql(t, t["db"], f'CREATE DATABASE "{new}"')
    t0 = time.time()
    with open(f, "rb") as inp:
        run([tool("pg_restore"), "-h", t["host"], "-p", t["port"], "-U", t["user"], "-d", new, "--no-owner"], t, stdin=inp)
    took = time.time() - t0
    src_tables, dst_tables = tables(t, t["db"]), tables(t, new)
    diffs = []
    meta = json.loads(f.with_suffix(".json").read_text())
    for tb in src_tables:
        if tb not in dst_tables:
            diffs.append({"table": tb, "problem": "missing in restore"})
            continue
        a, b = fingerprint(t, t["db"], tb), fingerprint(t, new, tb)
        if a != b:
            diffs.append({"table": tb, "source_rows": a[0], "restored_rows": b[0],
                          "note": "rows written after the backup are expected to differ" if a[0] >= b[0] else "unexpected"})
    age = (datetime.now(timezone.utc) - datetime.strptime(meta["at"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)).total_seconds()
    rep = {"backup": f.name, "restored_into": new, "restore_seconds": round(took, 1), "tables": len(src_tables),
           "identical_tables": len(src_tables) - len(diffs), "differences": diffs, "backup_age_s": round(age),
           "could_be_lost": f"everything written in the last {age / 60:.0f} min (since the backup)"}
    print(json.dumps(rep, indent=1))
    (BACKUPS / f"{new}-check.json").write_text(json.dumps(rep, indent=1))
    return rep


def cmd_cleanup() -> None:
    t = target(False)
    for db in psql(t, t["db"], "SELECT datname FROM pg_database WHERE datname LIKE 'hyperspeed\\_restore\\_%'").splitlines():
        if db.startswith("hyperspeed_restore_"):
            psql(t, t["db"], f'DROP DATABASE "{db}"')
            print("dropped", db)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("versions", "backup", "restore-check", "cleanup"):
        print(__doc__)
        return
    test = "--test" in sys.argv
    {"versions": lambda: cmd_versions(test), "backup": lambda: cmd_backup(test),
     "restore-check": lambda: cmd_restore_check(test), "cleanup": cmd_cleanup}[sys.argv[1]]()


if __name__ == "__main__":
    main()
