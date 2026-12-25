"""Postgres path of hs.db. Runs only when HS_TEST_DATABASE_URL is set; removes the run it writes."""
import importlib
import os
import uuid

import pytest

URL = os.environ.get("HS_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="HS_TEST_DATABASE_URL not set")


def test_save_load_list_and_retention(monkeypatch):
    monkeypatch.setenv("HS_DATABASE_URL", URL)
    from hs import db
    db = importlib.reload(db)
    rid = f"test-{uuid.uuid4().hex[:10]}"
    run = {"runId": rid, "createdAt": 4e9, "config": {"seed": 1}, "policyVersion": "t", "judgeOrderId": None,
           "comparison": {}, "policies": {"hyperspeed": {
               "kpis": {"avgDeliveryMin": 1, "onTimeRate": 1, "costPerOrder": 1, "delivered": 1},
               "events": [{"t": 1.5, "orderId": "O1", "type": "x", "text": "tab\tand\nnewline"}]}}}
    try:
        assert db.backend() == "postgres"
        db.save_run(run)
        assert b'"runId": "' + rid.encode() in db.load_run(rid)
        assert db.list_runs(1)[0]["runId"] == rid   # createdAt far in the future: newest
        text = db._pg.run(lambda c: c.execute("SELECT text FROM events WHERE run_id=%s", (rid,)).fetchone()[0])
        assert text == "tab\tand\nnewline"
        assert db.load_run("missing") is None
    finally:
        db._pg.run(lambda c: c.execute("DELETE FROM runs WHERE id=%s", (rid,)))
    monkeypatch.delenv("HS_DATABASE_URL")
    importlib.reload(db)
