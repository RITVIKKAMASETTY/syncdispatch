"""SQLite persistence: every run keeps its seed, config, policy version, full event history and KPIs."""
from __future__ import annotations

import gzip
import json
import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.environ.get("HS_DB", Path(__file__).resolve().parent.parent / "data" / "hyperspeed.db"))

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
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("PRAGMA journal_mode = WAL")
    con.executescript(SCHEMA)
    return con


def summary_of(run: dict) -> dict:
    return {"runId": run["runId"], "createdAt": run["createdAt"], "config": run["config"],
            "judgeOrderId": run["judgeOrderId"], "comparison": run["comparison"],
            "kpis": {p: {k: v["kpis"][k] for k in ("avgDeliveryMin", "onTimeRate", "costPerOrder", "delivered")}
                     for p, v in run["policies"].items()}}


def save_run(run: dict) -> None:
    with connect() as con:
        con.execute("INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)", (
            run["runId"], run["createdAt"], run["config"]["seed"], run["policyVersion"], json.dumps(run["config"]),
            run["judgeOrderId"], json.dumps(summary_of(run)), gzip.compress(json.dumps(run).encode())))
        rows = []
        for pol, res in run["policies"].items():
            for i, e in enumerate(res["events"]):
                rows.append((run["runId"], i, pol, e["t"], e["orderId"], e["type"], e["text"]))
        con.executemany("INSERT INTO events VALUES (?,?,?,?,?,?,?)", rows)


def load_run(run_id: str) -> bytes | None:
    with connect() as con:
        row = con.execute("SELECT payload FROM runs WHERE id = ?", (run_id,)).fetchone()
    return gzip.decompress(row[0]) if row else None


def list_runs(limit: int = 30) -> list[dict]:
    with connect() as con:
        rows = con.execute("SELECT summary FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [json.loads(r[0]) for r in rows]
