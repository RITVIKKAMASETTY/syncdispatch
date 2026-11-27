"""Step 2 required test 12: customers, stores and riders cannot read another user's routes or map data."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.main import app
from tests.conftest import common_sku, new_key, set_stock
from tests.helpers import Pipeline


@pytest.fixture
def client(redis_client):
    with TestClient(app) as c:
        yield c


def login(c, role, sid):
    return {"Authorization": f"Bearer {c.post('/api/v1/auth/demo-login', json={'role': role, 'subject_id': sid}).json()['token']}"}


def post(c, url, h, json=None):
    return c.post(url, json=json or {}, headers={**h, "Idempotency-Key": new_key()})


def test_12_route_and_map_data_is_scoped_by_role(client, sf, redis_bus):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, 20)
    c1, c2 = login(client, "customer", "C01"), login(client, "customer", "C02")
    r1, r2 = login(client, "rider", "R01"), login(client, "rider", "R02")
    post(client, "/api/v1/rider/duty/on", r1)
    o = post(client, "/api/v1/customer/orders", c1, {"location_id": "C01", "items": [{"sku": sku, "qty": 1}],
                                                      "missing_item_mode": "SEND_REST"}).json()
    Pipeline(app.state.ctx, redis_bus).drain()
    aid = client.get("/api/v1/rider/me", headers=r1).json()["offer"]["assignment_id"]
    assert post(client, f"/api/v1/rider/assignments/{aid}/accept", r1).json()["accepted"]

    # customer: own order route only
    own = client.get(f"/api/v1/customer/orders/{o['id']}/map", headers=c1)
    assert own.status_code == 200
    m = own.json()
    assert [r["kind"] for r in m["routes"]] == ["to_customer"]
    assert {p["kind"] for p in m["points"]} == {"store", "delivery"}  # no riders shown to customers
    assert m["routes"][0]["available"] and len(m["routes"][0]["points"]) > 2
    assert m["attribution"] == "© OpenStreetMap contributors"
    assert client.get(f"/api/v1/customer/orders/{o['id']}/map", headers=c2).status_code == 404

    # store: only its own orders' riders and routes
    own_store = login(client, "store", o["store_id"])
    other_store = login(client, "store", next(s for s in ("S1", "S2", "S3") if s != o["store_id"]))
    sm = client.get("/api/v1/store/map", headers=own_store).json()
    assert {p["id"] for p in sm["points"] if p["kind"] == "rider"} == {"R01"}
    assert {r["order_id"] for r in sm["routes"]} == {o["id"]}
    om = client.get("/api/v1/store/map", headers=other_store).json()
    assert not [p for p in om["points"] if p["kind"] == "rider"] and om["routes"] == []

    # rider: only own task; another rider sees no routes and no one else's points
    rm = client.get("/api/v1/rider/map", headers=r1).json()
    assert {r["kind"] for r in rm["routes"]} == {"to_store", "to_customer"}
    assert [p["label"] for p in rm["points"] if p["kind"] == "rider"] == ["saved start point"]
    other = client.get("/api/v1/rider/map", headers=r2).json()
    assert other["routes"] == [] and [p["id"] for p in other["points"]] == ["R02"]

    # role boundaries
    assert client.get("/api/v1/ops/road-map", headers=c1).status_code == 403
    assert client.get("/api/v1/ops/road-map", headers=r1).status_code == 403
    assert client.get("/api/v1/store/map", headers=c1).status_code == 403
    assert client.get("/api/v1/rider/map", headers=own_store).status_code == 403
    assert client.get("/api/v1/customer/orders/" + o["id"] + "/map").status_code == 401
    ops = client.get("/api/v1/ops/road-map", headers=login(client, "ops", "ops")).json()
    assert len([p for p in ops["points"] if p["kind"] == "rider"]) == 30

    # base road layer: any signed-in role, never anonymous
    assert client.get("/api/v1/map/roads").status_code == 401
    roads = client.get("/api/v1/map/roads", headers=c2)
    assert roads.status_code == 200 and roads.json()["features"] and "ETag" in roads.headers
