"""Step 6 flooded / closed roads (ruleset v2). Pure rules.

A small fixed list of closable road sections (sim/rules-v2.json). A flooded road is closed at EVERY rain level.
`closure_version` names the SET of closed sections (0 = all open; otherwise a stable id of the sorted set), so
cached travel data can only be used when it names the same rain profile AND closure version.

Proof that a route avoids a section, without route geometry: a road route of length L between a and b never
leaves the ellipse {q : d(a,q) + d(q,b) <= L} (straight lines are never longer than roads). So if every point of
the section (densified, minus a margin for snapping and rounding) has d(a,q) + d(q,b) > L, the route avoids it
FOR CERTAIN. Anything else is "cannot prove": with no matching closure matrix the trip is HELD (never routed over
open-road data). A rider report blocks a section for new routes until an operator checks it. A section reopens only
when the world shows it clear AND an operator confirms.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field, replace


def haversine_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    r = 6371008.8
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


@dataclass(frozen=True)
class Section:
    id: str
    name: str
    points: tuple[tuple[float, float], ...]  # densified [lat, lng]


def densify(coords, step_m: float) -> tuple[tuple[float, float], ...]:
    out = []
    for (a, b) in zip(coords, coords[1:]):
        d = haversine_m(a, b)
        n = max(1, int(math.ceil(d / step_m)))
        for k in range(n):
            f = k / n
            out.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
    out.append(tuple(coords[-1]))
    return tuple(out)


def sections_from_config(c: dict) -> dict[str, Section]:
    return {s["id"]: Section(s["id"], s["name"], densify([tuple(p) for p in s["coords"]], float(c["densify_m"])))
            for s in c["sections"]}


def closure_version(closed: frozenset | set) -> int:
    """0 = no closure; otherwise a stable positive id of the sorted set of closed sections."""
    if not closed:
        return 0
    return (int.from_bytes(hashlib.sha256(",".join(sorted(closed)).encode()).digest()[:4], "big") & 0x7FFFFFFF) or 1  # fits INTEGER


def avoids(section: Section, a: tuple[float, float], b: tuple[float, float], road_m: float, margin_m: float) -> bool:
    """True only when the route a->b of road length road_m PROVABLY does not touch the section."""
    lim = road_m + margin_m
    return all(haversine_m(a, q) + haversine_m(q, b) > lim for q in section.points)


@dataclass(frozen=True)
class ClosureState:
    closed: frozenset = frozenset()  # closed for new routes (known flood or unchecked rider report)
    flooded: frozenset = frozenset()  # the world says flooded (known to the system once reported)
    reported: frozenset = frozenset()  # rider reports awaiting an operator check
    clear_seen: frozenset = frozenset()  # world shows clear, waiting for operator confirmation
    version: int = 0
    history: tuple = field(default_factory=tuple)

    @property
    def closure_version(self) -> int:
        return closure_version(self.closed)


def _close(s: ClosureState, sid: str, t: float, why: str) -> ClosureState:
    closed = s.closed | {sid}
    return replace(s, closed=closed, clear_seen=s.clear_seen - {sid}, version=s.version + (sid not in s.closed),
                   history=s.history + ((t, sid, "closed", why),))


def on_flood(s: ClosureState, sid: str, t: float) -> ClosureState:
    return _close(replace(s, flooded=s.flooded | {sid}), sid, t, "flooded")


def on_rider_report(s: ClosureState, sid: str, t: float) -> ClosureState:
    return _close(replace(s, reported=s.reported | {sid}), sid, t, "rider report (awaiting operator check)")


def on_operator_check(s: ClosureState, sid: str, t: float, blocked: bool) -> ClosureState:
    """The operator checked a rider report: blocked -> treated as flooded; not blocked -> the report is cleared."""
    s = replace(s, reported=s.reported - {sid})
    if blocked:
        return on_flood(s, sid, t)
    if sid in s.closed and sid not in s.flooded:
        return replace(s, closed=s.closed - {sid}, version=s.version + 1,
                       history=s.history + ((t, sid, "opened", "operator: report not confirmed"),))
    return s


def on_world_clear(s: ClosureState, sid: str, t: float) -> ClosureState:
    return replace(s, clear_seen=s.clear_seen | {sid}, history=s.history + ((t, sid, "clear_seen", "world shows clear"),))


def on_operator_reopen(s: ClosureState, sid: str, t: float) -> tuple[ClosureState, bool]:
    """Reopen ONLY when the world shows clear AND the operator confirms (and no unchecked report remains)."""
    if sid not in s.clear_seen or sid in s.reported:
        return s, False
    return replace(s, closed=s.closed - {sid}, flooded=s.flooded - {sid}, clear_seen=s.clear_seen - {sid},
                   version=s.version + 1, history=s.history + ((t, sid, "opened", "clear + operator confirmed"),)), True


@dataclass(frozen=True)
class RouteCheck:
    ok: bool
    blocked_by: tuple[str, ...]  # sections the route cannot be proved to avoid
    source: str  # "open" | "proof" | "closure_matrix" | "held"


def check_leg(state: ClosureState, sections: dict[str, Section], a, b, road_m: float | None, margin_m: float,
              closure_matrix_version: int | None = None) -> RouteCheck:
    """May a NEW route a->b be used now? `closure_matrix_version` = closure version of the matrix that produced
    road_m (None / 0 = open-road data). A matrix built for the current closure set already avoids every section."""
    if not state.closed:
        return RouteCheck(True, (), "open")
    if closure_matrix_version is not None and closure_matrix_version == state.closure_version:
        return RouteCheck(True, (), "closure_matrix")
    if road_m is None or a is None or b is None:
        return RouteCheck(False, tuple(sorted(state.closed)), "held")
    bad = tuple(sid for sid in sorted(state.closed) if not avoids(sections[sid], a, b, road_m, margin_m))
    return RouteCheck(not bad, bad, "proof" if not bad else "held")
