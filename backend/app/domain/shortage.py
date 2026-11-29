"""Step 6 Rider Shortage Mode (ruleset v2). Pure rules.

`planned safe rider-minutes` = the roster plan for the same 30 minutes BEFORE absences, stops and rain pauses;
`safe rider-minutes` = what the capacity rule counts now (domain.capacity.available_seconds).

    WATCH     safe < 90 % of plan, or load > 70 %
    SHORTAGE  safe < 75 % of plan, or load > 85 %, or a packed order has waited > 5 min for a rider
    CRITICAL  safe < 50 % of plan, or no eligible rider can serve a new order within the 30-minute capacity ETA

Checked every minute; stricter at once; relax ONE level after the current level's trigger stayed clear for
10 minutes. The capacity limit applies at every level and the rain rules also apply (the stricter rule wins).
A shortage never changes breaks, the number of orders per trip or the batch delay.
"""
from __future__ import annotations

from dataclasses import dataclass, replace

LEVELS = ("NORMAL", "WATCH", "SHORTAGE", "CRITICAL")
RANK = {lv: i for i, lv in enumerate(LEVELS)}


@dataclass(frozen=True)
class ShortageRules:
    watch_ratio: float = 0.9
    shortage_ratio: float = 0.75
    critical_ratio: float = 0.5
    watch_load: float = 0.7
    shortage_load: float = 0.85
    packed_wait_s: float = 300.0
    relax_after_s: float = 600.0
    shortage_intake_max_load: float = 0.8

    @classmethod
    def from_config(cls, c: dict) -> "ShortageRules":
        return cls(**{k: float(c[k]) for k in ("watch_ratio", "shortage_ratio", "critical_ratio", "watch_load",
                                               "shortage_load", "packed_wait_s", "relax_after_s",
                                               "shortage_intake_max_load")})


@dataclass(frozen=True)
class ShortageInputs:
    safe_s: float  # safe available rider-seconds in the next 30 minutes
    planned_s: float  # roster plan for the same window (before absences, stops, pauses)
    load: float | None  # committed / safe available (None = no rider-seconds at all)
    oldest_packed_wait_s: float  # longest a PACKED order has waited for a rider (0 if none)
    can_serve_in_time: bool  # some eligible rider can serve a typical new order within the capacity ETA limit


@dataclass(frozen=True)
class ShortageState:
    level: str = "NORMAL"
    since_t: float = 0.0
    clear_since_t: float | None = None  # since when the CURRENT level's trigger has been clear
    version: int = 1
    reasons: tuple = ()
    ratio: float | None = None


def triggers(rules: ShortageRules, x: ShortageInputs) -> dict[str, list[str]]:
    ratio = x.safe_s / x.planned_s if x.planned_s > 0 else 1.0
    load = x.load if x.load is not None else float("inf")
    out: dict[str, list[str]] = {"WATCH": [], "SHORTAGE": [], "CRITICAL": []}
    if ratio < rules.watch_ratio:
        out["WATCH"].append(f"safe rider-minutes {ratio:.0%} of plan (< {rules.watch_ratio:.0%})")
    if load > rules.watch_load:
        out["WATCH"].append(f"load {load:.0%} > {rules.watch_load:.0%}")
    if ratio < rules.shortage_ratio:
        out["SHORTAGE"].append(f"safe rider-minutes {ratio:.0%} of plan (< {rules.shortage_ratio:.0%})")
    if load > rules.shortage_load:
        out["SHORTAGE"].append(f"load {load:.0%} > {rules.shortage_load:.0%}")
    if x.oldest_packed_wait_s > rules.packed_wait_s:
        out["SHORTAGE"].append(f"a packed order has waited {int(x.oldest_packed_wait_s // 60)} min for a rider")
    if ratio < rules.critical_ratio:
        out["CRITICAL"].append(f"safe rider-minutes {ratio:.0%} of plan (< {rules.critical_ratio:.0%})")
    if not x.can_serve_in_time:
        out["CRITICAL"].append("no eligible rider can serve a new order within 30 minutes")
    return out


def measured_level(rules: ShortageRules, x: ShortageInputs) -> tuple[str, list[str]]:
    tr = triggers(rules, x)
    for lv in ("CRITICAL", "SHORTAGE", "WATCH"):
        if tr[lv]:
            return lv, tr[lv]
    return "NORMAL", []


def step(rules: ShortageRules, s: ShortageState, t: float, x: ShortageInputs) -> ShortageState:
    seen, why = measured_level(rules, x)
    ratio = round(x.safe_s / x.planned_s, 4) if x.planned_s > 0 else None
    if RANK[seen] > RANK[s.level]:
        return ShortageState(seen, t, None, s.version + 1, tuple(why), ratio)
    if RANK[seen] < RANK[s.level]:  # the current level's trigger is clear
        clear = s.clear_since_t if s.clear_since_t is not None else t
        if t - clear >= rules.relax_after_s:
            nxt = LEVELS[RANK[s.level] - 1]
            return ShortageState(nxt, t, t if RANK[seen] < RANK[nxt] else None, s.version + 1,
                                 (f"{s.level} trigger clear for {int((t - clear) // 60)} min -> {nxt}",), ratio)
        return replace(s, clear_since_t=clear, ratio=ratio)
    return replace(s, clear_since_t=None, ratio=ratio, reasons=tuple(why) or s.reasons)


def intake_max_load(rules: ShortageRules, level: str, warn_max: float) -> float:
    """SHORTAGE limits intake: the refusal threshold tightens (never loosens) - the stricter rule wins."""
    return min(warn_max, rules.shortage_intake_max_load) if RANK[level] >= RANK["SHORTAGE"] else warn_max


def planned_rider_seconds(shifts, now: float, window_s: float, required_break_s: float,
                          planned_break_at) -> float:
    """Roster plan for [now, now + window): scheduled shift time minus planned breaks, BEFORE absences, stops and
    pauses. `shifts` = [(rider id, shift start, shift end)]; `planned_break_at(rider)` = planned break start or None."""
    total = 0.0
    a, b = now, now + window_s
    for rid, s0, s1 in shifts:
        on = max(0.0, min(b, s1) - max(a, s0))
        br = planned_break_at(rid)
        if br is not None:
            on -= max(0.0, min(b, br + required_break_s) - max(a, br))
        total += max(0.0, on)
    return total
