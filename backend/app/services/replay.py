"""Step 7 side-by-side RECORDED SIMULATION REPLAY: two saved benchmark runs (baseline and final method) of the SAME
tape, played on one shared clock. Frames are built from each run's canonical event log; the KPIs of a frame use only
events at or before that frame's time (no future values). The two runs must share the tape checksum.
"""
from __future__ import annotations

import gzip
import json
from functools import lru_cache
from pathlib import Path

from app.domain.errors import NotFound, ValidationFailed
from app.sim.world import ROOT

ROOTS = [ROOT / "data" / "sim" / "runs-v2", ROOT / "data" / "judge", ROOT / "data" / "sim" / "evaluation-v2"]
STEP_S = 60


def _runs() -> dict[str, Path]:
    out = {}
    for r in ROOTS:
        if r.exists():
            for m in r.rglob("manifest.json"):
                if (m.parent / "events.jsonl.gz").exists():
                    out[m.parent.name] = m.parent
    return out


def pairs() -> list[dict]:
    by_tape: dict = {}
    for name, d in _runs().items():
        m = json.loads((d / "manifest.json").read_text())
        by_tape.setdefault(m["tape_sha256"], []).append({"run": name, "policy": m["policy"], "scenario": m["scenario"],
                                                         "seed": m["seed"], "ruleset": m.get("ruleset", "v1")})
    out = []
    for tape, rs in by_tape.items():
        base = [r for r in rs if r["policy"] == "baseline"]
        fin = [r for r in rs if r["policy"] != "baseline"]
        for a in base[:1]:
            for b in fin:
                out.append({"tape_sha256": tape, "scenario": a["scenario"], "seed": a["seed"], "a": a["run"],
                            "b": b["run"], "policy_b": b["policy"]})
    return sorted(out, key=lambda x: (x["scenario"], x["seed"], x["policy_b"]))


@lru_cache(maxsize=8)
def frames(run: str) -> dict:
    d = _runs().get(run)
    if d is None:
        raise NotFound("Run not found.")
    m = json.loads((d / "manifest.json").read_text())
    ev = [json.loads(x) for x in gzip.decompress((d / "events.jsonl.gz").read_bytes()).splitlines()]
    window = 900
    attempts = delivered = on_time = late = refused = 0
    attempt_t: dict = {}
    active: set = set()
    rider_at: dict = {}
    busy: set = set()
    store_q: dict = {}
    order_store: dict = {}
    out, i, t = [], 0, 0.0
    end = ev[-1][0] if ev else 0
    rain, short = "DRY", "NORMAL"
    while t <= end:
        while i < len(ev) and ev[i][0] <= t:  # only events up to this frame: never a future value
            et, _, typ, x = ev[i]
            i += 1
            if typ == "ORDER_ATTEMPT":
                attempts += 1
                attempt_t[x["order"]] = et
            elif typ == "ORDER_CONFIRMED":
                active.add(x["order"])
                order_store[x["order"]] = x["store"]
                store_q[x["store"]] = store_q.get(x["store"], 0) + 1
            elif typ == "COLLECT":
                s = order_store.get(x["order"])
                if s:
                    store_q[s] = max(0, store_q.get(s, 0) - 1)
            elif typ == "DELIVER":
                delivered += 1
                active.discard(x["order"])
                took = et - attempt_t.get(x["order"], et)
                on_time += took <= window
                late += took > window
            elif typ == "ORDER_FINAL":
                active.discard(x["order"])
                refused += x["outcome"].startswith("REFUSED")
            elif typ == "LEG_START" and x["rider"] != "VEHICLE":
                rider_at[x["rider"]] = x["to"]  # shown at the leg's destination (no invented mid-road position)
            elif typ == "RIDER_STATUS":
                (busy.add if x["to"] in ("BUSY", "RETURNING") else busy.discard)(x["rider"])
                if x.get("point"):
                    rider_at.setdefault(x["rider"], x["point"])
            elif typ == "RAIN_LEVEL":
                rain = x["level"]
            elif typ == "SHORTAGE_LEVEL":
                short = x["level"]
        out.append({"t": t, "attempts": attempts, "delivered": delivered, "on_time": on_time, "late": late,
                    "refused": refused, "on_time_share": (on_time / attempts) if attempts else None,
                    "active_orders": len(active), "riders_busy": len(busy), "store_queue": dict(store_q),
                    "rain": rain, "shortage": short, "rider_points": sorted({p for p in rider_at.values() if p})[:400]})
        t += STEP_S
    return {"run": run, "policy": m["policy"], "scenario": m["scenario"], "seed": m["seed"],
            "tape_sha256": m["tape_sha256"], "frames": out}


def pair(a: str, b: str, ctx) -> dict:
    fa, fb = frames(a), frames(b)
    if fa["tape_sha256"] != fb["tape_sha256"]:
        raise ValidationFailed("These runs used different tapes: a side-by-side replay needs the same recorded tape.")
    pts = {}
    for f in (fa, fb):
        for fr in f["frames"]:
            for p in fr["rider_points"]:
                if p not in pts:
                    g = ctx.points.get(p)
                    if g is not None:
                        pts[p] = [g.lat, g.lng]
    return {"label": "recorded simulation replay", "tape_sha256": fa["tape_sha256"], "a": fa, "b": fb, "points": pts}
