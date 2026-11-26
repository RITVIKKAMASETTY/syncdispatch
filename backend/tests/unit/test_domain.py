"""Pure domain rules: state machines, stock, preferences, ETA, dispatch policy, import rules."""
from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.domain.dispatch_policy import LongestIdlePolicy
from app.domain.errors import InvalidTransition, ValidationFailed
from app.domain.eta import BaselineEtaEstimator
from app.domain.preferences import validate_preference
from app.domain.states import (
    assignment_transition,
    can_collect,
    order_transition,
    picking_transition,
    rider_transition,
)
from app.domain.stock import StockLine, shortfalls
from app.ports import EtaInput, GeoPoint, RiderCandidate

T0 = datetime(2026, 1, 5, 4, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("a,b", [("CONFIRMED", "PICKING"), ("PICKING", "PACKED"), ("PACKED", "PICKED_UP"),
                                 ("PICKED_UP", "DELIVERED"), ("CONFIRMED", "CANCELLED"), ("PACKED", "CANCELLED")])
def test_valid_order_transitions(a, b):
    assert order_transition(a, b) == b


@pytest.mark.parametrize("a,b", [("CONFIRMED", "PACKED"), ("PICKED_UP", "CANCELLED"), ("DELIVERED", "CANCELLED"),
                                 ("CANCELLED", "PICKING"), ("DELIVERED", "PICKED_UP")])
def test_invalid_order_transitions(a, b):
    with pytest.raises(InvalidTransition):
        order_transition(a, b)


def test_assignment_and_rider_transitions():
    assert assignment_transition("OFFERED", "ACCEPTED") == "ACCEPTED"
    for bad in [("OFFERED", "COLLECTED"), ("COLLECTED", "CANCELLED"), ("DECLINED", "ACCEPTED"), ("COMPLETED", "OFFERED")]:
        with pytest.raises(InvalidTransition):
            assignment_transition(*bad)
    assert rider_transition("OFF_DUTY", "IDLE") == "IDLE"
    for bad in [("OFF_DUTY", "BUSY"), ("BUSY", "OFF_DUTY"), ("BUSY", "ON_BREAK"), ("ON_BREAK", "BUSY")]:
        with pytest.raises(InvalidTransition):
            rider_transition(*bad)
    with pytest.raises(InvalidTransition):
        picking_transition("NEW", "PACKED")


def test_collect_requires_packed_and_at_store():
    assert can_collect("PACKED", "AT_STORE")[0]
    assert not can_collect("PICKING", "AT_STORE")[0]
    assert not can_collect("PACKED", "ACCEPTED")[0]


def test_stock_available_and_shortfalls():
    stock = {"A": StockLine("A", 5, 3), "B": StockLine("B", 1, 0)}
    assert stock["A"].available == 2
    assert shortfalls(stock, {"A": 2, "B": 1}) == {}
    assert shortfalls(stock, {"A": 3, "B": 1, "C": 1}) == {"A": 1, "C": 1}


def test_missing_item_preferences():
    assert validate_preference("SEND_REST", None, {}, ["A"]).mode == "SEND_REST"
    p = validate_preference("SUBSTITUTE", "CANCEL", {"A": "B"}, ["A"])
    assert p.backup == "CANCEL" and p.substitutes == {"A": "B"}
    assert validate_preference("ASK_ME", "SEND_REST", {}, ["A"]).backup == "SEND_REST"
    with pytest.raises(ValidationFailed):
        validate_preference("SUBSTITUTE", None, {"A": "B"}, ["A"])  # needs backup
    with pytest.raises(ValidationFailed):
        validate_preference("SUBSTITUTE", "CANCEL", {}, ["A"])  # needs a named product per item
    with pytest.raises(ValidationFailed):
        validate_preference("ASK_ME", "ASK_ME", {}, ["A"])  # backup must be SEND_REST or CANCEL
    with pytest.raises(ValidationFailed):
        validate_preference("CANCEL", "SEND_REST", {}, ["A"])  # no backup allowed
    with pytest.raises(ValidationFailed):
        validate_preference("SUBSTITUTE", "CANCEL", {"A": "A"}, ["A"])


def test_eta_rules():
    est = BaselineEtaEstimator(pick_s=180, handover_s=60, assumed_arrival_s=180)
    first = est.estimate(EtaInput(T0, T0, None, False, None, 600, None))
    assert first.label == "estimate" and first.eta_at == T0 + timedelta(seconds=180 + 600 + 60)
    planned = est.estimate(EtaInput(T0, T0, T0, False, 400, 600, None))
    assert planned.label == "planned" and planned.eta_at == T0 + timedelta(seconds=400 + 600 + 60)
    collected = est.estimate(EtaInput(T0, T0, T0, True, 0, 600, T0))
    assert collected.eta_at == T0 + timedelta(seconds=660)
    assert est.estimate(EtaInput(T0, T0, None, False, None, None, None)).label == "unavailable"


def test_longest_idle_first():
    c = [RiderCandidate("R2", T0, GeoPoint(0, 0)), RiderCandidate("R1", T0 - timedelta(minutes=5), GeoPoint(0, 0)),
         RiderCandidate("R3", None, GeoPoint(0, 0))]
    assert [x.rider_id for x in LongestIdlePolicy().rank(c)] == ["R1", "R2", "R3"]


def test_domain_has_no_infrastructure_imports_or_system_time():
    banned = {"fastapi", "sqlalchemy", "redis", "starlette", "psycopg"}
    for f in (Path(__file__).resolve().parents[2] / "app" / "domain").glob("*.py"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                names = []
            for n in names:
                assert n.split(".")[0] not in banned, f"{f.name} imports {n}"
            if isinstance(node, ast.Attribute) and node.attr in ("now", "utcnow", "today", "time") and \
                    isinstance(node.value, ast.Name) and node.value.id in ("datetime", "date", "time"):
                raise AssertionError(f"{f.name} reads the system clock ({node.value.id}.{node.attr})")
