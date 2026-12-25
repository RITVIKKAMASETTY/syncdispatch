"""Persistence: every run keeps its seed, config, policy version, full event history and KPIs.

SQLite file by default (HS_DB). When HS_DATABASE_URL is set (a postgresql:// URL, e.g. Neon),
the same tables live in Postgres instead, so runs survive a hosted backend's restarts. Postgres
keeps only the newest HS_KEEP_RUNS runs (default 300), to stay inside a free database's size.
"""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
import threading
from pathlib import Path

DB_PATH = Path(os.environ.get("HS_DB", Path(__file__).resolve().parent.parent / "data" / "hyperspeed.db"))
DATABASE_URL = os.environ.get("HS_DATABASE_URL", "").strip()
KEEP_RUNS = int(os.environ.get("HS_KEEP_RUNS", "300"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, created_at REAL NOT NULL, seed INTEGER NOT NULL, policy_version TEXT NOT NULL,
  config TEXT NOT NULL, judge_order_id TEXT, summary TEXT NOT NULL, payload BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE, seq INTEGER NOT NULL, policy TEXT NOT NULL,
  t REAL NOT NULL, order_id TEXT, type TEXT NOT NULL, text TEXT NOT NULL, PRIMARY KEY (run_id, policy, seq)
);
CREATE INDEX IF NOT EXISTS events_order ON events(run_id, order_id);
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY, created_at REAL NOT NULL, updated_at REAL NOT NULL, name TEXT NOT NULL,
  key_hash TEXT NOT NULL, config TEXT NOT NULL
);
"""
PG_SCHEMA = SCHEMA.replace("BLOB", "BYTEA").replace("REAL", "DOUBLE PRECISION") + \
    "CREATE INDEX IF NOT EXISTS runs_created ON runs(created_at DESC);"


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    return con


class _Postgres:
    """One shared connection, reopened when the server dropped it (Neon suspends idle databases)."""

    def __init__(self, url: str):
        self.url, self.con, self.lock = url, None, threading.Lock()

    def _open(self):
        import psycopg
        con = psycopg.connect(self.url, autocommit=True, connect_timeout=15)
        con.execute(PG_SCHEMA)
        return con

    def run(self, fn):
        import psycopg
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.con is None or self.con.closed:
                        self.con = self._open()
                    return fn(self.con)
                except psycopg.OperationalError:
                    self.con = None
                    if attempt == 2:
                        raise


_pg = _Postgres(DATABASE_URL) if DATABASE_URL else None


def backend() -> str:
    return "postgres" if _pg else "sqlite"


def summary_of(run: dict) -> dict:
    return {"runId": run["runId"], "createdAt": run["createdAt"], "config": run["config"],
            "judgeOrderId": run["judgeOrderId"], "comparison": run["comparison"],
            "kpis": {p: {k: v["kpis"][k] for k in ("avgDeliveryMin", "onTimeRate", "costPerOrder", "delivered")}
                     for p, v in run["policies"].items()}}


def _rows(run: dict) -> tuple[tuple, list[tuple]]:
    head = (run["runId"], run["createdAt"], run["config"]["seed"], run["policyVersion"], json.dumps(run["config"]),
            run["judgeOrderId"], json.dumps(summary_of(run)), gzip.compress(json.dumps(run).encode()))
    events = [(run["runId"], i, pol, e["t"], e["orderId"], e["type"], e["text"])
              for pol, res in run["policies"].items() for i, e in enumerate(res["events"])]
    return head, events


def save_run(run: dict) -> None:
    head, events = _rows(run)
    if _pg:
        def save(con):
            with con.transaction():
                con.execute("INSERT INTO runs VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", head)
                with con.cursor().copy("COPY events (run_id, seq, policy, t, order_id, type, text) FROM STDIN") as cp:
                    for r in events:
                        cp.write_row(r)
                con.execute("DELETE FROM runs WHERE id IN (SELECT id FROM runs ORDER BY created_at DESC OFFSET %s)",
                            (KEEP_RUNS,))
        _pg.run(save)
        return
    with connect() as con:
        con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)", head)
        con.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?)", events)


def load_run(run_id: str) -> bytes | None:
    if _pg:
        row = _pg.run(lambda con: con.execute("SELECT payload FROM runs WHERE id = %s", (run_id,)).fetchone())
    else:
        with connect() as con:
            row = con.execute("SELECT payload FROM runs WHERE id = ?", (run_id,)).fetchone()
    return gzip.decompress(row[0]) if row else None


def list_runs(limit: int = 30) -> list[dict]:
    if _pg:
        rows = _pg.run(lambda con: con.execute(
            "SELECT summary FROM runs ORDER BY created_at DESC LIMIT %s", (limit,)).fetchall())
    else:
        with connect() as con:
            rows = con.execute("SELECT summary FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [json.loads(r[0]) for r in rows]


# ---------------------------------------------------------------- company setups (hs/workspace.py)

def save_workspace(ws_id: str, name: str, key_hash: str, config: dict) -> float:
    """Insert or update a setup; the key hash is only written on insert. Returns the new version time."""
    import time
    now = time.time()
    row = (ws_id, now, now, name, key_hash, json.dumps(config))
    sql = ("INSERT INTO workspaces (id, created_at, updated_at, name, key_hash, config) VALUES ({p},{p},{p},{p},{p},{p}) "
           "ON CONFLICT (id) DO UPDATE SET updated_at = excluded.updated_at, name = excluded.name, config = excluded.config")
    if _pg:
        _pg.run(lambda con: con.execute(sql.format(p="%s"), row))
    else:
        with connect() as con:
            con.execute(sql.format(p="?"), row)
    return now


def set_workspace_key(ws_id: str, key_hash: str) -> None:
    if _pg:
        _pg.run(lambda con: con.execute("UPDATE workspaces SET key_hash = %s WHERE id = %s", (key_hash, ws_id)))
    else:
        with connect() as con:
            con.execute("UPDATE workspaces SET key_hash = ? WHERE id = ?", (key_hash, ws_id))


def load_workspace(ws_id: str) -> dict | None:
    q = "SELECT id, created_at, updated_at, name, key_hash, config FROM workspaces WHERE id = {p}"
    if _pg:
        row = _pg.run(lambda con: con.execute(q.format(p="%s"), (ws_id,)).fetchone())
    else:
        with connect() as con:
            row = con.execute(q.format(p="?"), (ws_id,)).fetchone()
    if not row:
        return None
    return {"id": row[0], "createdAt": row[1], "updatedAt": row[2], "name": row[3], "keyHash": row[4],
            "config": json.loads(row[5])}
