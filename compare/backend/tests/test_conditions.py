"""Condition lab: every case runs both systems on the same orders and reports the window's numbers."""
import pytest
from fastapi.testclient import TestClient

from hs.api import app
from hs.conditions import CASES

client = TestClient(app)


@pytest.mark.parametrize("case", list(CASES))
def test_case_runs_both_systems_on_same_orders(case):
    r = client.get(f"/api/conditions/{case}?seed=3")
    assert r.status_code == 200
    d = r.json()
    t, h = d["policies"]["TRADITIONAL"], d["policies"]["HYPERSPEED"]
    assert t["window"]["orders"] == h["window"]["orders"] > 0
    assert t["window"]["decisions"]["crossStoreRiders"] == 0      # traditional riders serve their own store
    assert t["window"]["decisions"]["batchedOrders"] == 0         # and carry one order per trip
    s = d["spread"]
    assert s["hsFaster"] + s["hsSlower"] + s["same"] <= t["window"]["delivered"]


def test_unknown_case():
    assert client.get("/api/conditions/snow").status_code == 404
