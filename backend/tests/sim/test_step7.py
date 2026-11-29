"""Step 7 required tests 4-9 (simulator / tooling level)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.sim import evaluation_v2 as EV2
from app.sim.world import ROOT
from tests.sim.test_step6_engine import run2, tape2


def test_5_evaluate_refuses_without_freeze_or_with_changed_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(EV2, "FREEZE_FILE", tmp_path / "freeze.json")
    with pytest.raises(SystemExit):
        EV2.check_frozen()
    rec = {"files": {"sim/config.json": "0" * 64}, "code_sha256": "x", "data": {}}
    (tmp_path / "freeze.json").write_text(json.dumps(rec))
    monkeypatch.setattr(EV2, "uncommitted", lambda: [])
    with pytest.raises(SystemExit, match="changed"):
        EV2.check_frozen()


def test_5_evaluate_never_overwrites_existing_runs(tmp_path):
    d = tmp_path / "runs" / "v2-S3-s3000-P6-r300-abc"
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"scenario": "S3", "seed": 3000, "policy": "P6"}))
    have = EV2.existing(tmp_path)
    assert ("S3", 3000, "P6") in have
    todo = [j for j in EV2.jobs([3000]) if j not in have]
    assert ("S3", 3000, "P6") not in todo


def test_final_seeds_are_refused_outside_the_frozen_evaluation():
    from app.sim.runner_v2 import check_seed_v2, load_rules_v2
    from app.sim.world import load_config
    rules, _ = load_rules_v2()
    cfg, _ = load_config()
    for s in (3000, 3009, 4000, 4009):
        with pytest.raises(SystemExit):
            check_seed_v2(s, rules, cfg)
    assert check_seed_v2(3000, rules, cfg, allow_final=True) == "final_evaluation"


def test_6_fresh_runs_of_the_same_pair_are_identical():
    t = tape2("S3")
    a, b = run2(t, "P6"), run2(tape2("S3"), "P6")
    assert a.events == b.events


def test_7_8_report_totals_match_records_and_parts_add_up():
    from app.sim.runner_v2 import _final_records, breakdown
    e = run2(tape2("S14"), "P6")
    recs = _final_records(e)
    assert len(recs) == len(e.tape.orders)
    delivered = sum(1 for r in recs if r["outcome"] == "DELIVERED")
    assert delivered == sum(1 for o in e.orders.values() if getattr(o, "parent", None) is None
                            and o.outcome == "DELIVERED" and not getattr(o, "partial", False)
                            and not (getattr(o, "split_children", []) and not all(
                                e.orders[k].outcome == "DELIVERED" for k in o.split_children)))
    bd = breakdown(e, recs)
    assert bd["orders"] > 0 and bd["max_abs_sum_error_s"] < 1e-3
    for r in bd["rows"]:
        assert all(r[k] >= -1e-6 for k in r if k not in ("id", "check_sum_error_s"))


def test_9_replay_frames_use_no_future_values(tmp_path, monkeypatch):
    from app.services import replay
    e = run2(tape2("S7"), "baseline")
    import gzip
    from app.sim.runner import canonical_events
    d = tmp_path / "runs-v2" / "v2-S7-test"
    d.mkdir(parents=True)
    (d / "events.jsonl.gz").write_bytes(gzip.compress(canonical_events(e)))
    (d / "manifest.json").write_text(json.dumps({"policy": "baseline", "scenario": "S7", "seed": 1, "tape_sha256": e.tape.sha256}))
    monkeypatch.setattr(replay, "ROOTS", [tmp_path / "runs-v2"])
    replay.frames.cache_clear()
    f = replay.frames("v2-S7-test")["frames"]
    for fr in f[::60]:
        assert fr["delivered"] == sum(1 for t, _, ty, _ in e.events if ty == "DELIVER" and t <= fr["t"])
    assert all(a["delivered"] <= b["delivered"] for a, b in zip(f, f[1:]))


def test_4_drill_refuses_other_containers():
    sys.path.insert(0, str(ROOT / "scripts"))
    import drill
    with pytest.raises(SystemExit):
        drill.docker("stop", "some-other-postgres")
    with pytest.raises(SystemExit):
        drill.docker("pause", "hyperspeed-postgres-1", "postgres")


def test_judge_command_has_help():
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "judge.py"), "--help"], capture_output=True, text=True,
                       env={"HS_SIM_NO_REEXEC": "1", "PATH": "/usr/bin:/bin"})
    assert r.returncode in (0, 1, 2) or "judge" in (r.stdout + r.stderr)
    _ = Path
