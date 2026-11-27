"""API tests: one full order through the API, idempotency (3), access rules (14), routing hold (13)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.adapters.db.models import Alert, Assignment, Order
from app.api.main import app
from tests.conftest import common_sku, new_key, set_stock, stock
from tests.helpers import Pipeline


@pytest.fixture
def client(redis_client):
    with TestClient(app) as c:
        yield c


def login(c, role, sid):
    r = c.post("/api/v1/auth/demo-login", json={"role": role, "subject_id": sid})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def post(c, url, h, json=None, key=None):
    return c.post(url, json=json, headers={**h, "Idempotency-Key": key or new_key()})


def drain(redis_bus):
    p = Pipeline(app.state.ctx, redis_bus)
    p.drain()
    return p


def stocked(sf):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, 20)
    return sku


def test_full_order_through_api(client, sf, redis_bus):
    sku = stocked(sf)
    cust, rider, ops = login(client, "customer", "C03"), login(client, "rider", "R07"), login(client, "ops", "ops")
    assert post(client, "/api/v1/rider/duty/on", rider).json()["rider"]["status"] == "IDLE"
    r = post(client, "/api/v1/customer/orders", cust, {"location_id": "C03", "items": [{"sku": sku, "qty": 2}],
                                                       "missing_item_mode": "ASK_ME", "missing_item_backup": "CANCEL"})
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["status"] == "CONFIRMED" and order["eta_label"] == "estimate" and order["first_eta_at"]
    store = login(client, "store", order["store_id"])
    drain(redis_bus)
    me = client.get("/api/v1/rider/me", headers=rider).json()
    offer = me["offer"]
    assert offer and offer["order_id"] == order["id"]
    aid = offer["assignment_id"]
    assert post(client, f"/api/v1/rider/assignments/{aid}/accept", rider).json()["accepted"] is True
    assert post(client, f"/api/v1/store/orders/{order['id']}/start-picking", store).status_code == 200
    assert post(client, f"/api/v1/rider/assignments/{aid}/arrive", rider).status_code == 200
    blocked = post(client, f"/api/v1/rider/assignments/{aid}/collect", rider)
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "CANNOT_COLLECT"
    q = client.get("/api/v1/store/queue", headers=store).json()
    o = next(x for x in q["orders"] if x["id"] == order["id"])
    for it in o["items"]:
        assert post(client, f"/api/v1/store/orders/{order['id']}/items/{it['id']}/pick", store, {"picked": True}).status_code == 200
    assert post(client, f"/api/v1/store/orders/{order['id']}/pack", store).json()["status"] == "PACKED"
    me = post(client, f"/api/v1/rider/assignments/{aid}/collect", rider).json()
    assert me["active"]["status"] == "COLLECTED"
    me = post(client, f"/api/v1/rider/assignments/{aid}/deliver", rider).json()
    assert me["rider"]["status"] == "IDLE" and me["active"] is None
    final = client.get(f"/api/v1/customer/orders/{order['id']}", headers=cust).json()
    assert final["status"] == "DELIVERED"
    assert [t["state"] for t in final["timeline"]] == ["done"] * 6
    ov = client.get("/api/v1/ops/overview", headers=ops).json()
    assert ov["metrics"]["delivered"] == 1 and ov["metrics"]["avg_delivery_s"] is not None
    inv = client.get(f"/api/v1/store/inventory?q={sku}", headers=store).json()["items"][0]
    assert (inv["on_hand"], inv["reserved"], inv["available"]) == (18, 0, 18)


def test_3_repeating_a_command_creates_no_duplicate(client, sf):
    sku = stocked(sf)
    cust = login(client, "customer", "C01")
    body = {"location_id": "C01", "items": [{"sku": sku, "qty": 1}], "missing_item_mode": "SEND_REST"}
    key = new_key()
    r1 = post(client, "/api/v1/customer/orders", cust, body, key)
    r2 = post(client, "/api/v1/customer/orders", cust, body, key)
    assert r1.status_code == r2.status_code == 201
    assert r1.json()["id"] == r2.json()["id"] and r2.headers.get("Idempotent-Replayed") == "true"
    with sf() as s:
        assert s.execute(select(func.count()).select_from(Order)).scalar() == 1
    r3 = post(client, "/api/v1/customer/orders", cust, {**body, "items": [{"sku": sku, "qty": 2}]}, key)
    assert r3.status_code == 409 and r3.json()["error"]["code"] == "IDEMPOTENCY_KEY_REUSED"
    r4 = client.post("/api/v1/customer/orders", json=body, headers=cust)
    assert r4.status_code == 400 and r4.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    # every action needs a key too
    assert client.post("/api/v1/rider/duty/on", headers=login(client, "rider", "R01")).status_code == 400
    # concurrent duplicates
    import threading
    key2, codes = new_key(), []
    ts = [threading.Thread(target=lambda: codes.append(post(client, "/api/v1/customer/orders", cust, body, key2).json()["id"]))
          for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(set(codes)) == 1
    with sf() as s:
        assert s.execute(select(func.count()).select_from(Order)).scalar() == 2


def test_14_users_cannot_read_or_change_other_data(client, sf, redis_bus):
    sku = stocked(sf)
    c1, c2 = login(client, "customer", "C01"), login(client, "customer", "C02")
    o = post(client, "/api/v1/customer/orders", c1, {"location_id": "C01", "items": [{"sku": sku, "qty": 1}],
                                                     "missing_item_mode": "SEND_REST"}).json()
    assert client.get(f"/api/v1/customer/orders/{o['id']}", headers=c2).status_code == 404
    assert o["id"] not in [x["id"] for x in client.get("/api/v1/customer/orders", headers=c2).json()["orders"]]
    assert post(client, f"/api/v1/customer/orders/{o['id']}/cancel", c2).status_code == 404
    other_store = next(s for s in ("S1", "S2", "S3") if s != o["store_id"])
    st = login(client, "store", other_store)
    assert o["id"] not in [x["id"] for x in client.get("/api/v1/store/queue", headers=st).json()["orders"]]
    assert post(client, f"/api/v1/store/orders/{o['id']}/start-picking", st).status_code == 404
    # rider cannot act on another rider's offer
    r1, r2 = login(client, "rider", "R01"), login(client, "rider", "R02")
    post(client, "/api/v1/rider/duty/on", r1)
    drain(redis_bus)
    aid = client.get("/api/v1/rider/me", headers=r1).json()["offer"]["assignment_id"]
    assert post(client, f"/api/v1/rider/assignments/{aid}/accept", r2).status_code == 404
    assert client.get("/api/v1/rider/me", headers=r2).json()["offer"] is None
    # roles cannot use other roles' routes
    assert client.get("/api/v1/ops/overview", headers=c1).status_code == 403
    assert client.get("/api/v1/store/queue", headers=r1).status_code == 403
    assert client.get("/api/v1/customer/orders").status_code == 401
    bad = {"Authorization": "Bearer not-a-token"}
    assert client.get("/api/v1/customer/orders", headers=bad).status_code == 401
    # ops sees everything
    ops = login(client, "ops", "ops")
    assert client.get(f"/api/v1/ops/orders/{o['id']}", headers=ops).status_code == 200


def test_14_websocket_scopes(client, sf):
    from app.api.ws import visible
    from app.api.auth import Principal
    ev = {"entity_type": "order", "customer_id": "C01", "store_id": "S1", "rider_id": "R01"}
    assert visible(Principal("customer", "C01"), ev) and not visible(Principal("customer", "C02"), ev)
    assert visible(Principal("store", "S1"), ev) and not visible(Principal("store", "S2"), ev)
    assert visible(Principal("rider", "R01"), ev) and not visible(Principal("rider", "R02"), ev)
    assert visible(Principal("ops", "ops"), {"entity_type": "alert"})
    assert not visible(Principal("customer", "C01"), {"entity_type": "alert", "customer_id": "C01"})
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": "bad"})
        assert ws.receive_json()["type"] == "error"
    tok = client.post("/api/v1/auth/demo-login", json={"role": "customer", "subject_id": "C01"}).json()["token"]
    with client.websocket_connect("/ws") as ws:
        ws.send_json({"type": "auth", "token": tok})
        assert ws.receive_json()["type"] == "ready"


def test_13_and_step2_8_fallback_then_no_data_holds_assignment(client, sf, redis_bus):
    """Step 2: live routing forced down -> matching matrix supplies travel time (ETA says so).
    Matrix also missing and no matching cache -> checkout reserves nothing (503) and dispatch holds the
    existing order with an alert (required test 8: no new assignment without live or matching saved data)."""
    sku = stocked(sf)
    ctx = app.state.ctx
    ops, rider = login(client, "ops", "ops"), login(client, "rider", "R09")
    post(client, "/api/v1/rider/duty/on", rider)
    assert post(client, "/api/v1/ops/dev/routing-fault", ops, {"mode": "fail"}).status_code == 200
    saved_matrix = ctx.routing.matrix
    try:
        o = post(client, "/api/v1/customer/orders", login(client, "customer", "C11"),
                 {"location_id": "C11", "items": [{"sku": sku, "qty": 1}], "missing_item_mode": "SEND_REST"})
        assert o.status_code == 201, o.text
        assert o.json()["eta_at"] is not None and o.json()["route_label"].startswith("saved road matrix")
        ctx.routing.matrix = None  # no matching saved matrix any more; nothing cached for these pairs
        before = stock(sf, "S1", sku), stock(sf, "S2", sku), stock(sf, "S3", sku)
        r = post(client, "/api/v1/customer/orders", login(client, "customer", "C12"),
                 {"location_id": "C12", "items": [{"sku": sku, "qty": 1}], "missing_item_mode": "SEND_REST"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "ROUTING_UNAVAILABLE"
        assert (stock(sf, "S1", sku), stock(sf, "S2", sku), stock(sf, "S3", sku)) == before  # nothing reserved
        drain(redis_bus)
        with ctx.session_factory() as s:
            order = s.get(Order, __import__("uuid").UUID(o.json()["id"]))
            assert order.dispatch_wait_reason == "ROUTING_UNAVAILABLE"
            assert s.execute(select(func.count()).select_from(Assignment)).scalar() == 0
            assert "assignment_held_routing" in set(s.execute(select(Alert.kind)).scalars())
        h = client.get("/api/v1/ops/health", headers=ops).json()
        assert h["dev_controls"]["routing_fault"] == "fail" and h["routing"]["condition"] == "DRY"
    finally:
        ctx.routing.matrix = saved_matrix
        post(client, "/api/v1/ops/dev/routing-fault", ops, {"mode": "none"})


def test_health_endpoints(client):
    assert client.get("/health/live").json()["status"] == "ok"
    r = client.get("/health/ready")
    assert r.status_code == 200 and r.json()["checks"] == {"postgres": "ok", "redis": "ok"}
