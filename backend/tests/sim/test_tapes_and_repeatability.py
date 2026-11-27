"""Step 3 required tests 1, 2, 3, 4 and 5 (tapes, repeatability, policy independence, no network, no future)."""
from __future__ import annotations

import ast
import gc
import json
import os
import socket
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.sim.engine import Engine, RoadLookup
from app.sim.policies import BaselinePolicy, PolicyView
from app.sim.tape import Tape, TapeOrder
from tests.sim.simkit import run_engine, small_config, tape_for

BACKEND = Path(__file__).resolve().parents[2]
ROOT = BACKEND.parent

FRESH = textwrap.dedent('''
    import hashlib, json, socket, sys
    if "--no-network" in sys.argv:
        def _blocked(*a, **k): raise RuntimeError("NETWORK ACCESS ATTEMPTED")
        class _S(socket.socket):
            def connect(self, *a, **k): _blocked()
            def connect_ex(self, *a, **k): _blocked()
        socket.socket = _S; socket.create_connection = _blocked
    sys.path.insert(0, sys.argv[1])
    from tests.sim.simkit import small_config, tape_for, run_engine
    from app.sim.runner import canonical_events
    from app.sim import metrics as M
    cfg = small_config(300)
    t = tape_for("S3", 7, 40, cfg)
    e = run_engine(t, cfg)
    ev = canonical_events(e)
    outcomes = sorted((o.id, o.outcome, o.delivered_t) for o in e.orders.values())
    print(json.dumps({"tape": t.sha256, "events": hashlib.sha256(ev).hexdigest(),
                      "outcomes": hashlib.sha256(json.dumps(outcomes).encode()).hexdigest(),
                      "n": len(e.events)}))
''')


def _fresh(*flags, env_extra=None):
    script = Path(os.environ.get("TMPDIR", "/tmp")) / "hs_fresh_sim.py"
    script.write_text(FRESH)
    env = {**os.environ, "PYTHONPATH": str(BACKEND), **(env_extra or {})}
    r = subprocess.run([sys.executable, str(script), str(BACKEND), *flags], cwd=BACKEND, env=env,
                       capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_1_identical_logs_outcomes_in_fresh_processes_with_different_hash_seeds():
    a = _fresh(env_extra={"PYTHONHASHSEED": "1"})
    b = _fresh(env_extra={"PYTHONHASHSEED": "987654"})
    assert a == b and a["n"] > 1000


def test_4_benchmark_runs_with_network_and_data_services_unavailable():
    """Sockets blocked; DATABASE_URL / REDIS_URL / OSRM point at closed ports: matrix + memory only."""
    env = {"DATABASE_URL": "postgresql+psycopg://x:y@127.0.0.1:1/none", "REDIS_URL": "redis://127.0.0.1:1/0",
           "OSRM_DRY_PORT": "1", "OSRM_RAIN_PORT": "1", "PYTHONHASHSEED": "3"}
    a = _fresh("--no-network", env_extra=env)
    assert a["n"] > 1000


def test_2_seed_changes_tape_policy_does_not():
    cfg = small_config()
    t1, t2 = tape_for("S1", 1, 40, cfg), tape_for("S1", 2, 40, cfg)
    assert t1.sha256 != t2.sha256
    before = t1.sha256
    run_engine(t1, cfg, "baseline")
    run_engine(t1, cfg, "test-nearest")
    assert t1.sha256 == before == tape_for("S1", 1, 40, cfg).sha256  # policies never change the tape


def test_scenarios_change_only_their_named_conditions(tmp_path):
    cfg = small_config()
    s1, s2, s3, s4, s5, s6 = (tape_for(s, 4, 60, cfg) for s in ("S1", "S2", "S3", "S4", "S5", "S6"))
    base = [o for o in s1.orders]
    for t in (s2, s3, s4, s5):
        assert [o for o in t.orders if o.origin == "base"] == base  # existing demand identical
        assert any(o.origin == "surge" for o in t.orders)
        assert all(19 * 3600 <= o.t < 20.5 * 3600 for o in t.orders if o.origin == "surge")
    assert [o for o in s6.orders if o.origin == "base"] == base and s6.stress_bypass_capacity
    assert s3.weather == [[0, "DRY"], [19.25 * 3600, "HEAVY"], [20.25 * 3600, "LIGHT"], [20.5 * 3600, "DRY"]]
    dinner = [r for r in s4.riders if r.template in (2, 3)]
    assert sum(r.absent for r in s4.riders) == round(len(dinner) * 0.3) and not any(r.absent for r in s1.riders)
    assert any(r.delayed for r in s5.restocks) and not any(r.delayed for r in s1.restocks)
    assert s2.restocks == s1.restocks and s2.initial_stock == s1.initial_stock and s2.riders == s1.riders
    f = s3.save(tmp_path)
    assert Tape.load(f).sha256 == s3.sha256  # saved tape round-trips with the same checksum


SIM_LOGIC = ("engine.py", "tape.py", "policies.py", "memory.py", "rng.py", "world.py", "audit.py", "metrics.py")


def test_no_python_hash_or_unseeded_randomness_in_simulator():
    # runner.py / report.py / live.py write wall-clock METADATA (manifest created_at, latency) outside the
    # repeatable event log, which the prompt allows; everything that shapes simulated outcomes is checked here.
    for f in (BACKEND / "app" / "sim" / n for n in SIM_LOGIC):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "hash":
                raise AssertionError(f"{f.name} uses hash()")
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "random" \
                    and node.attr in ("random", "choice", "randint", "shuffle", "gauss", "uniform"):
                raise AssertionError(f"{f.name} uses the global random module")
            if isinstance(node, ast.Attribute) and node.attr in ("uuid4", "now", "utcnow", "today") \
                    and isinstance(node.value, ast.Name) and node.value.id in ("uuid", "datetime", "date"):
                raise AssertionError(f"{f.name} uses {node.value.id}.{node.attr}")


def test_3_other_policy_changes_choices_but_not_any_draws():
    cfg = small_config(300)
    tape = tape_for("S3", 5, 30, cfg)
    a = run_engine(tape, cfg, "baseline")
    b = run_engine(tape, cfg, "test-nearest")
    choice = lambda e: {d["order"]: d["rider"] for _, _, typ, d in e.events if typ == "OFFER"}  # noqa: E731
    assert choice(a) != choice(b)  # the test policy really chooses differently
    attempts = lambda e: [(t, d["order"], json.dumps(d["basket"])) for t, _, typ, d in e.events if typ == "ORDER_ATTEMPT"]  # noqa
    assert attempts(a) == attempts(b)
    picks = lambda e: {d["order"]: d["pick_s"] for _, _, typ, d in e.events if typ == "PACKED"}  # noqa: E731
    pa, pb = picks(a), picks(b)
    assert all(pa[k] == pb[k] for k in set(pa) & set(pb)) and len(set(pa) & set(pb)) > 100
    weather = lambda e: [(t, d["condition"]) for t, _, typ, d in e.events if typ == "CONDITION"]  # noqa: E731
    assert weather(a) == weather(b)
    legs = lambda e: {(d["frm"], d["to"], int(t // 900), d["condition"]): d["variation"]  # noqa: E731
                      for t, _, typ, d in e.events if typ == "LEG_START"}
    la, lb = legs(a), legs(b)
    common = set(la) & set(lb)
    assert common and all(la[k] == lb[k] for k in common)  # same leg, bucket and condition -> same delay draw
    hand = lambda e: {d["order"]: d["handover_s"] for _, _, typ, d in e.events if typ == "DELIVER"}  # noqa: E731
    ha, hb = hand(a), hand(b)
    tape_hand = {o.id: o.handover_factor for o in tape.orders}
    for k in set(ha) & set(hb):  # same order, same hidden handover draw (planned handover may differ by condition)
        assert round(ha[k] / tape_hand[k], 6) in (60.0, 120.0) and round(hb[k] / tape_hand[k], 6) in (60.0, 120.0)


class SpyPolicy(BaselinePolicy):
    name = "spy"

    def __init__(self):
        self.views: list[PolicyView] = []

    def choose(self, v):
        self.views.append(v)
        return super().choose(v)


def _reachable(root, depth=4) -> list:
    seen, frontier, out = set(), [root], []
    for _ in range(depth):
        nxt = []
        for obj in frontier:
            for ref in gc.get_referents(obj):
                if id(ref) in seen or isinstance(ref, (str, bytes, int, float, type(None))):
                    continue
                seen.add(id(ref))
                out.append(ref)
                nxt.append(ref)
        frontier = nxt
    return out


def test_5_policies_cannot_reach_the_future_or_hidden_values():
    from app.config import get_settings
    from app.services.context import limits_from, rules_from
    from app.sim.engine import make_engine_config
    from app.sim.world import map_inputs
    cfg = small_config(250)
    tape = tape_for("S1", 9, 30, cfg)
    s = get_settings()
    spy = SpyPolicy()
    e = Engine(tape, make_engine_config(cfg, limits_from(s), rules_from(s)), map_inputs()[1], spy)
    e.run()
    v = spy.views[0]
    assert set(PolicyView.__dataclass_fields__) == {"now", "condition", "rules", "limits", "order", "candidates",
                                                    "leg", "return_leg"}
    assert isinstance(v.leg.__self__, RoadLookup)
    for ref in _reachable(v):
        assert not isinstance(ref, (Tape, TapeOrder, Engine)), f"policy view can reach {type(ref).__name__}"
    # planning estimates use the PLANNED picking time, never the hidden actual one
    first = spy.views[0]
    o = e.orders[first.order.id]
    assert first.order.pick_remaining_est_s != o.pick_s or o.pick_s == o.planned_pick_s

    # changing only hidden values (actual picking/handover times, travel delay seed) leaves the decisions that
    # happen before anything is revealed identical
    import dataclasses
    hidden = dataclasses.replace(tape, travel_seed=tape.travel_seed + 1, orders=[
        dataclasses.replace(x, pick_s=x.pick_s * 1.3, handover_factor=x.handover_factor * 0.7) for x in tape.orders])
    spy2 = SpyPolicy()
    Engine(hidden, make_engine_config(cfg, limits_from(s), rules_from(s)), map_inputs()[1], spy2).run()
    a, b = spy.views[0], spy2.views[0]
    assert (a.now, a.order, a.condition, [(c.rider_id, c.point_id) for c in a.candidates]) == \
           (b.now, b.order, b.condition, [(c.rider_id, c.point_id) for c in b.candidates])
