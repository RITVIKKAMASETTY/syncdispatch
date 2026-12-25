"""Phone tracking and integration endpoints."""
import importlib

import pytest
from fastapi.testclient import TestClient

client: TestClient


@pytest.fixture(autouse=True)
def _api(tmp_path, monkeypatch):
    """A throwaway database, so tests never add runs to the real one."""
    global client
    monkeypatch.setenv("HS_DB", str(tmp_path / "t.db"))
    import hs.db
    importlib.reload(hs.db)
    import hs.api
    importlib.reload(hs.api)
    client = TestClient(hs.api.app)
ORDER = {"order_id": "ACME-7", "items": [{"sku": "FV01", "qty": 1}, {"sku": "DY01", "qty": 1}], "lat": 12.9756, "lng": 77.6066}


def test_decide_returns_every_decision_under_the_callers_id():
    r = client.post("/api/v1/decide", json={**ORDER, "city": "quiet"})
    assert r.status_code == 200
    d = r.json()
    assert d["orderId"] == "ACME-7"
    dec = d["decisions"]
    assert dec["store"]["id"] in {"S1", "S2", "S3"}
    assert dec["picking"]["sequence"] and dec["rider"]["id"]
    assert dec["eta"]["minutes"] > 0
    assert d["outcome"]["hyperspeed"]["deliveredMin"] > 0 and d["outcome"]["traditional"]["deliveredMin"] > 0
    assert "YOU-001" not in str(d["decisions"]) and "YOU-001" not in str(d["events"])


def test_decide_rejects_bad_input():
    assert client.post("/api/v1/decide", json={**ORDER, "items": [{"sku": "NOPE", "qty": 1}]}).status_code == 422
    assert client.post("/api/v1/decide", json={**ORDER, "lat": 13.4, "lng": 77.0}).status_code == 422
    assert client.post("/api/v1/decide", json={**ORDER, "city": "busy"}).status_code == 422


def test_my_order_is_small_and_complete():
    run = client.post("/api/runs", json={"order_count": 0, "customer_order": {"items": ORDER["items"], "lat": ORDER["lat"], "lng": ORDER["lng"]}}).json()
    r = client.get(f"/api/runs/{run['runId']}/mine")
    assert r.status_code == 200
    m = r.json()
    assert m["order"]["judge"] and set(m["records"]) == {"TRADITIONAL", "HYPERSPEED"}
    assert m["end"] > m["order"]["created_t"]
    assert len(r.content) < 200_000
    assert client.get(f"/api/runs/{run['runId']}/mine?order=nope").status_code == 404
    assert client.get("/api/runs/run-missing/mine").status_code == 404


def test_share_gives_a_url():
    s = client.get("/api/share").json()
    assert s["kind"] in {"public", "lan"}
