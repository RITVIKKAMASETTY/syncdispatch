"""Copy saved runs from the local SQLite file into Postgres (HS_DATABASE_URL), newest first.

    set -a; . ./.env.deploy; set +a
    ../.venv/bin/python scripts/migrate_to_postgres.py [--limit 300]

Runs already in Postgres are skipped, so it is safe to run again.
"""
import argparse
import os
import sqlite3
import sys

import _path  # noqa: F401  (puts backend/ on sys.path)

if not os.environ.get("HS_DATABASE_URL"):
    sys.exit("Set HS_DATABASE_URL first (see .env.deploy).")

from hs import db  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--limit", type=int, default=db.KEEP_RUNS)
args = ap.parse_args()

src = sqlite3.connect(db.DB_PATH)
cols = "id, created_at, seed, policy_version, config, judge_order_id, summary, payload"
runs = src.execute(f"SELECT {cols} FROM runs ORDER BY created_at DESC LIMIT ?", (args.limit,)).fetchall()
have = {r[0] for r in db._pg.run(lambda c: c.execute("SELECT id FROM runs").fetchall())}
copied = 0
for run in reversed(runs):   # oldest first, so retention keeps the newest
    if run[0] in have:
        continue
    events = src.execute("SELECT run_id, seq, policy, t, order_id, type, text FROM events WHERE run_id = ?",
                         (run[0],)).fetchall()

    def put(c, run=run, events=events):
        with c.transaction():
            c.execute("INSERT INTO runs VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", run)
            with c.cursor().copy("COPY events (run_id, seq, policy, t, order_id, type, text) FROM STDIN") as cp:
                for e in events:
                    cp.write_row(e)
    db._pg.run(put)
    copied += 1
    print(f"\r{copied} copied", end="", flush=True)
total, size = db._pg.run(lambda c: c.execute(
    "SELECT count(*), pg_size_pretty(pg_database_size(current_database())) FROM runs").fetchone())
print(f"\ncopied {copied}, skipped {len(runs) - copied}; Postgres now has {total} runs, database size {size}")
