"""Ops dispatch intelligence API (/api/v1/ops/dispatch/*) used by the SyncDispatch MCP server.

Runs against the TEST database, TEST Redis and TEST OSRM (real road routing). Orders are placed with the same checkout
service as the API. The dispatch worker is NOT run here, so orders stay pending until assigned by the test.
"""
from __future__ import annotations

import hashlib
import threading
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from app.adapters.db.models import Assignment, AuditLog, Order, Rider
from app.api.main import app
from app.config import get_settings
from tests.conftest import common_sku, new_key, set_stock
from tests.helpers import on_duty, place

SVC = "hss_test-service-token-0123456789abcdef"
D = "/api/v1/ops/dispatch"


@pytest.fixture
def client(redis_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "service_tokens", f"mcp:{hashlib.sha256(SVC.encode()).hexdigest()}")
    with TestClient(app) as c:
        yield c


@pytest.fixture
def H():
    return {"Authorization": f"Bearer {SVC}"}


@pytest.fixture
def actx(client):
    return app.state.ctx


def _orders(sf, actx, n=1, customers=("C01", "C02", "C03", "C04")):
    sku = common_sku(sf)
    for st in ("S1", "S2", "S3"):
        set_stock(sf, st, sku, 50)
    return [place(sf, actx, customer=customers[i % len(customers)], items={sku: 1})[0] for i in range(n)]


def _token(client, H, oid, rider):
    r = client.post(f"{D}/orders/{oid}/assign/preview", json={"rider_id": rider}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["can_assign"] is True, r.json()
    return r.json()["confirm_token"]


def _commit(client, H, oid, rider, tok, key=None):
    return client.post(f"{D}/orders/{oid}/assign", json={"rider_id": rider, "confirm_token": tok},
                       headers={**H, "Idempotency-Key": key or new_key()})


def _active(sf, oid=None, rider=None):
    q = select(func.count()).select_from(Assignment).where(
        Assignment.status.in_(["OFFERED", "ACCEPTED", "AT_STORE", "COLLECTED"]))
    if oid:
        q = q.where(Assignment.order_id == oid)
    if rider:
        q = q.where(Assignment.rider_id == rider)
    with sf() as s:
        return s.execute(q).scalar()


# ---------------------------------------------------------------- authentication

def test_service_token_and_role_checks(client, H, monkeypatch):
    assert client.get(f"{D}/config", headers=H).status_code == 200
    assert client.get(f"{D}/config").json()["error"]["code"] == "NOT_SIGNED_IN"
    r = client.get(f"{D}/config", headers={"Authorization": "Bearer hss_wrong-token-xxxxxxxxxxxxxxxx"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "BAD_TOKEN"
    cust = client.post("/api/v1/auth/demo-login", json={"role": "customer", "subject_id": "C01"}).json()["token"]
    assert client.get(f"{D}/config", headers={"Authorization": f"Bearer {cust}"}).status_code == 403
    monkeypatch.setattr(get_settings(), "demo_ops_login_enabled", False)
    r = client.post("/api/v1/auth/demo-login", json={"role": "ops", "subject_id": "ops"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "FORBIDDEN"
    cfg = client.get(f"{D}/config", headers=H).json()
    assert "jwt_secret" not in str(cfg).lower() and "database" not in str(cfg).lower()


# ---------------------------------------------------------------- reads

def test_pending_active_and_available_lists_are_real_and_privacy_reduced(client, H, sf, actx):
    oids = _orders(sf, actx, 2)
    on_duty(sf, actx, "R01")
    pend = client.get(f"{D}/orders", params={"scope": "pending"}, headers=H).json()
    assert pend["total"] == 2 and {o["order_id"] for o in pend["orders"]} == {str(x) for x in oids}
    o = pend["orders"][0]
    assert "delivery_label" not in o and "customer_id" not in o
    assert o["delivery_location"]["lat"] == round(o["delivery_location"]["lat"], 3)
    act = client.get(f"{D}/orders", params={"scope": "active"}, headers=H).json()
    assert act["total"] == 2
    riders = client.get(f"{D}/riders", headers=H).json()
    assert [r["rider_id"] for r in riders["riders"]] == ["R01"] and riders["riders"][0]["available"]
    detail = client.get(f"{D}/riders/R01", headers=H).json()
    assert detail["workload"]["active_assignments"] == 0
    od = client.get(f"{D}/orders/{oids[0]}", headers=H).json()
    assert od["timeline"][0]["key"] == "CONFIRMED" and od["assignment"] is None


def test_invalid_and_missing_ids(client, H):
    assert client.get(f"{D}/orders/not-a-uuid", headers=H).json()["error"]["code"] == "INVALID_ORDER_ID"
    r = client.get(f"{D}/orders/{uuid.uuid4()}", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "ORDER_NOT_FOUND"
    assert client.get(f"{D}/riders/R99", headers=H).json()["error"]["code"] == "RIDER_NOT_FOUND"
    assert client.get(f"{D}/orders", params={"scope": "everything"}, headers=H).status_code == 422
    assert client.get(f"{D}/riders/<script>", headers=H).status_code == 404
    assert client.get(f"{D}/metrics", params={"window_min": 1}, headers=H).status_code == 422


# ---------------------------------------------------------------- recommendation and assignment

def test_recommend_then_assign_writes_the_database(client, H, sf, actx):
    oid, = _orders(sf, actx, 1)
    on_duty(sf, actx, "R01", "R02")
    rec = client.get(f"{D}/orders/{oid}/recommend-rider", headers=H).json()
    assert rec["candidates_evaluated"] == 2 and rec["recommended"]["allowed"]
    best = rec["recommended"]
    assert best["route_source"] == "live" and best["estimated_delivery_in_min"] > 0
    assert rec["reasoning"] and "Safety Guard" in rec["reasoning"][1]
    tok = _token(client, H, oid, best["rider_id"])
    assert _active(sf, oid) == 0  # preview changes nothing
    r = _commit(client, H, oid, best["rider_id"], tok)
    assert r.status_code == 200, r.text
    assert r.json()["assignment_status"] == "OFFERED"
    with sf() as s:
        a = s.execute(select(Assignment).where(Assignment.order_id == oid)).scalars().one()
        assert (a.rider_id, a.status, a.policy) == (best["rider_id"], "OFFERED", "manual_ops")
        assert s.get(Rider, best["rider_id"]).status == "BUSY"
        acts = [x.action for x in s.execute(select(AuditLog).where(AuditLog.entity_id == str(a.id))).scalars()]
        assert "assignment.manual_offer" in acts and "assignment.offer" in acts


def test_assign_requires_confirmation_and_idempotency(client, H, sf, actx):
    oid, = _orders(sf, actx, 1)
    on_duty(sf, actx, "R01", "R02")
    tok = _token(client, H, oid, "R01")
    r = client.post(f"{D}/orders/{oid}/assign", json={"rider_id": "R01", "confirm_token": tok}, headers=H)
    assert r.json()["error"]["code"] == "IDEMPOTENCY_KEY_REQUIRED"
    assert _commit(client, H, oid, "R02", tok).json()["error"]["code"] == "CONFIRMATION_MISMATCH"
    assert _commit(client, H, oid, "R01", "x" * 40).json()["error"]["code"] == "CONFIRMATION_INVALID"
    first = _commit(client, H, oid, "R01", tok, key="same-key-123")
    again = _commit(client, H, oid, "R01", tok, key="same-key-123")
    assert first.status_code == again.status_code == 200
    assert again.headers.get("Idempotent-Replayed") == "true"
    assert _active(sf, oid) == 1


def test_expired_confirmation_is_refused(client, H, sf, actx, monkeypatch):
    oid, = _orders(sf, actx, 1)
    on_duty(sf, actx, "R01")
    monkeypatch.setattr(get_settings(), "assign_confirm_ttl_s", -5)
    tok = _token(client, H, oid, "R01")
    r = _commit(client, H, oid, "R01", tok)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONFIRMATION_EXPIRED"
    assert _active(sf, oid) == 0


def test_duplicate_assignment_is_refused(client, H, sf, actx):
    oid, = _orders(sf, actx, 1)
    on_duty(sf, actx, "R01", "R02")
    t1, t2 = _token(client, H, oid, "R01"), _token(client, H, oid, "R02")
    assert _commit(client, H, oid, "R01", t1).status_code == 200
    r = _commit(client, H, oid, "R02", t2)  # a valid token issued BEFORE the first commit
    assert r.status_code == 409 and r.json()["error"]["code"] == "ORDER_ALREADY_ASSIGNED"
    r = client.post(f"{D}/orders/{oid}/assign/preview", json={"rider_id": "R02"}, headers=H)
    assert r.json()["error"]["code"] == "ORDER_ALREADY_ASSIGNED"
    assert _active(sf, oid) == 1 and _active(sf, rider="R02") == 0


def test_unavailable_rider_is_refused(client, H, sf, actx):
    a, b = _orders(sf, actx, 2)
    on_duty(sf, actx, "R01")
    r = client.post(f"{D}/orders/{a}/assign/preview", json={"rider_id": "R05"}, headers=H)  # off duty
    assert r.status_code == 409 and r.json()["error"]["code"] == "RIDER_NOT_AVAILABLE"
    assert _commit(client, H, a, "R01", _token(client, H, a, "R01")).status_code == 200
    r = client.post(f"{D}/orders/{b}/assign/preview", json={"rider_id": "R01"}, headers=H)  # now busy
    assert r.json()["error"]["code"] == "RIDER_NOT_AVAILABLE" and "BUSY" in r.json()["error"]["message"]


def test_concurrent_assignments_have_exactly_one_winner(client, H, sf, actx):
    a, b = _orders(sf, actx, 2)
    on_duty(sf, actx, "R01", "R02")
    # same order, two riders, at the same time
    toks = {r: _token(client, H, a, r) for r in ("R01", "R02")}
    # same rider, two orders, at the same time (R02 for b)
    tok_b = _token(client, H, b, "R02")
    results = []
    barrier = threading.Barrier(3)

    def go(oid, rider, tok):
        barrier.wait()
        results.append((oid, rider, _commit(client, H, oid, rider, tok)))
    ts = [threading.Thread(target=go, args=x) for x in ((a, "R01", toks["R01"]), (a, "R02", toks["R02"]),
                                                         (b, "R02", tok_b))]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    codes = {(str(o), r): resp.status_code for o, r, resp in results}
    assert all(c in (200, 409) for c in codes.values()), {k: v.json() for k, v in [((o, r), x) for o, r, x in results]}
    assert _active(sf, a) == 1  # never two active assignments for one order
    assert _active(sf, rider="R02") <= 1  # never two active assignments for one rider
    assert _active(sf, rider="R01") <= 1
    assert sum(c == 200 for (o, _), c in codes.items() if o == str(a)) == 1


# ---------------------------------------------------------------- routes, ETA, delays, metrics

def test_route_plan_is_a_real_dry_run(client, H, sf, actx):
    _orders(sf, actx, 3, customers=("C01", "C01", "C02"))
    on_duty(sf, actx, "R01", "R02")
    before = _active(sf)
    plan = client.post(f"{D}/route-plan", headers=H).json()
    assert plan["dry_run"] is True and plan["waiting_orders"] == 3 and plan["riders_idle_now"] == 2
    trips = plan["selected_plan"]["trips"]
    assert trips and all(t["safety_guard"]["allowed"] for t in trips)
    assert all(leg["road_km"] is not None for t in trips for leg in t["legs"])
    assert plan["selected_plan"]["totals"]["orders_matched"] >= plan["alternative_plan"]["totals"]["orders_matched"]
    assert plan["why_selected"] and "hungarian" in plan["method"].lower()
    assert _active(sf) == before  # wrote nothing


def test_eta_is_labelled_estimate_then_actual(client, H, sf, actx):
    oid, = _orders(sf, actx, 1)
    e = client.get(f"{D}/orders/{oid}/eta", headers=H).json()
    assert e["kind"] == "estimate" and e["estimated_eta_at"] and e["components"]["route_source"] == "live"
    p = client.get(f"{D}/orders/{oid}/eta-prediction", headers=H).json()
    assert p["kind"] == "prediction" and p["model"]["validated"] is False and p["model"]["type"] == "formula_only"
    with sf() as s, s.begin():  # test setup: mark the order delivered 5 min after its promise
        o = s.get(Order, oid)
        o.status, o.delivered_at = "DELIVERED", o.first_eta_at + timedelta(minutes=5)
    with sf() as s:
        assert s.get(Order, oid).eta_at is not None
    a = client.get(f"{D}/orders/{oid}/eta", headers=H).json()
    assert a["kind"] == "actual" and a["late_by_min"] == 5.0


def test_eta_calculation_never_writes(client, H, sf, actx):
    oid, = _orders(sf, actx, 1)
    with sf() as s:
        before = (s.get(Order, oid).eta_at, s.get(Order, oid).version)
    client.get(f"{D}/orders/{oid}/eta", headers=H)
    client.get(f"{D}/delays", headers=H)
    with sf() as s:
        assert (s.get(Order, oid).eta_at, s.get(Order, oid).version) == before


def test_prediction_learns_from_delivered_history(client, H, sf, actx):
    oids = _orders(sf, actx, 13)
    with sf() as s, s.begin():  # test setup: 12 delivered, each 4 min late
        for oid in oids[:12]:
            o = s.get(Order, oid)
            o.status, o.delivered_at = "DELIVERED", o.first_eta_at + timedelta(minutes=4)
    p = client.get(f"{D}/orders/{oids[12]}/eta-prediction", headers=H).json()
    assert p["model"]["type"] == "historical_bias_correction" and p["model"]["history_orders"] >= 10
    assert p["correction_min"] == 4.0 and p["model"]["in_sample_mae_corrected_min"] == 0.0


def test_delays_are_flagged_with_reasons(client, H, sf, actx):
    late, ok = _orders(sf, actx, 2)
    now = actx.clock.now()
    with sf() as s, s.begin():
        o = s.get(Order, late)
        o.first_eta_at = now - timedelta(minutes=3)
        o.dispatch_waiting_since, o.dispatch_wait_reason = now - timedelta(minutes=10), "NO_IDLE_RIDER"
    rep = client.get(f"{D}/delays", headers=H).json()
    flagged = {f["order_id"]: f for f in rep["orders"]}
    assert flagged[str(late)]["severity"] == "late"
    assert any("Past the promised time" in r for r in flagged[str(late)]["reasons"])
    assert any("Waiting for a rider" in r for r in flagged[str(late)]["reasons"])
    assert str(ok) not in flagged or flagged[str(ok)]["severity"] != "late"


def test_metrics_and_comparison_are_computed_from_records(client, H, sf, actx):
    oids = _orders(sf, actx, 4)
    now = actx.clock.now()
    with sf() as s, s.begin():  # test setup: two delivered in the current hour (one late), two in the previous hour
        for i, oid in enumerate(oids):
            o = s.get(Order, oid)
            created = now - timedelta(minutes=30 if i < 2 else 90)
            o.created_at, o.status = created, "DELIVERED"
            o.first_eta_at = created + timedelta(minutes=15)
            o.delivered_at = created + timedelta(minutes=[10, 20, 12, 14][i])
    m = client.get(f"{D}/metrics", params={"window_min": 60}, headers=H).json()["metrics"]
    assert m["orders_processed"] == 2 and m["delivered"] == 2
    assert m["avg_delivery_time_min"] == 15.0 and m["on_time_pct"] == 50.0 and m["delayed_delivered"] == 1
    c = client.get(f"{D}/comparison", params={"window_min": 60}, headers=H).json()
    rows = {r["metric"]: r for r in c["comparison"]}
    assert rows["avg_delivery_time_min"]["current_window"] == 15.0
    assert rows["avg_delivery_time_min"]["previous_window"] == 13.0
    assert rows["avg_delivery_time_min"]["verdict"] == "regressed"
    assert rows["on_time_pct"]["verdict"] == "regressed" and "caution" in c


# ---------------------------------------------------------------- failures

def test_routing_failure_falls_back_to_saved_matrix(client, H, sf, actx):
    oid, = _orders(sf, actx, 1)
    on_duty(sf, actx, "R01")
    assert client.get(f"{D}/orders/{oid}/recommend-rider", headers=H).json()["recommended"]["route_source"] == "live"
    actx.faults.set_routing_mode("fail")  # live OSRM calls now fail (dev fault injection)
    try:
        rec = client.get(f"{D}/orders/{oid}/recommend-rider", headers=H)
        assert rec.status_code == 200
        assert rec.json()["recommended"]["route_source"] in ("matrix", "cache")
    finally:
        actx.faults.set_routing_mode("none")


def test_database_failure_returns_a_safe_error(redis_client, monkeypatch):
    monkeypatch.setattr(get_settings(), "service_tokens", f"mcp:{hashlib.sha256(SVC.encode()).hexdigest()}")
    with TestClient(app, raise_server_exceptions=False) as c:
        good = app.state.ctx.session_factory
        app.state.ctx.session_factory = sessionmaker(create_engine(
            "postgresql+psycopg://nobody:nothing@127.0.0.1:1/none", connect_args={"connect_timeout": 2}))
        try:
            r = c.get(f"{D}/orders", headers={"Authorization": f"Bearer {SVC}"})
            assert r.status_code == 500
            assert "psycopg" not in r.text and "nobody" not in r.text
        finally:
            app.state.ctx.session_factory = good
