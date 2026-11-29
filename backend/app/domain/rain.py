"""Step 6 Rain Mode (ruleset v2): rain level state machine. Pure rules - no I/O, no system time.

Levels (assumed project settings, sim/rules-v2.json):
    DRY    0 mm/h                 dry road data (30 km/h cap)            batching up to 2, +3 min at most
    LIGHT  above 0, below 7.5     dry data x 1.2                         batching up to 2, +2 min at most
    HEAVY  7.5 to below 30        rain data (20 km/h cap) x 1.2, +1 min  batching off
    SEVERE 30 or more             no NEW trips in the zone               batching off
The travel factor is applied together with the time-of-day factor exactly once (domain.travel.adjust); SEVERE uses
the HEAVY travel rule for trips already active.

Changes: a stricter reading moves the level at once (it may jump several levels). Relaxing goes ONE level at a time
and only after every reading for `relax_after_s` stayed below the current level's lower limit. A forecast with at
least 60 % chance of heavy rain within 30 minutes sets PREPARE (warnings only; the level is unchanged). When the
newest reading is older than `stale_after_s`: never relax, use at least HEAVY rules, keep any SEVERE pause, alert.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

LEVELS = ("DRY", "LIGHT", "HEAVY", "SEVERE")
RANK = {lv: i for i, lv in enumerate(LEVELS)}


@dataclass(frozen=True)
class RainRules:
    heavy_min_mm: float = 7.5
    severe_min_mm: float = 30.0
    relax_after_s: float = 900.0
    prepare_probability: float = 0.6
    prepare_horizon_s: float = 1800.0
    stale_after_s: float = 300.0
    travel_condition: tuple = (("DRY", "DRY"), ("LIGHT", "LIGHT"), ("HEAVY", "HEAVY"), ("SEVERE", "HEAVY"))
    batch_max_added_delay_s: tuple = (("DRY", 180.0), ("LIGHT", 120.0), ("HEAVY", None), ("SEVERE", None))

    @classmethod
    def from_config(cls, c: dict) -> "RainRules":
        return cls(heavy_min_mm=float(c["heavy_min_mm"]), severe_min_mm=float(c["severe_min_mm"]),
                   relax_after_s=float(c["relax_after_s"]), prepare_probability=float(c["prepare_probability"]),
                   prepare_horizon_s=float(c["prepare_horizon_s"]), stale_after_s=float(c["stale_after_s"]),
                   travel_condition=tuple(sorted(c["travel_condition"].items())),
                   batch_max_added_delay_s=tuple(sorted(c["batch_max_added_delay_s"].items())))

    def travel_for(self, level: str) -> str:
        return dict(self.travel_condition)[level]

    def batch_delay(self, level: str) -> float | None:
        return dict(self.batch_max_added_delay_s)[level]

    def lower_limit(self, level: str) -> float:
        """Readings must stay BELOW this value to relax from `level` (DRY has nothing to relax)."""
        return {"LIGHT": 1e-9, "HEAVY": self.heavy_min_mm, "SEVERE": self.severe_min_mm}.get(level, 0.0)


def level_for_mm(rules: RainRules, mm: float) -> str:
    """Boundaries: 0 -> DRY; (0, 7.5) -> LIGHT; [7.5, 30) -> HEAVY; >= 30 -> SEVERE."""
    if mm >= rules.severe_min_mm:
        return "SEVERE"
    if mm >= rules.heavy_min_mm:
        return "HEAVY"
    if mm > 0:
        return "LIGHT"
    return "DRY"


def stricter(a: str, b: str) -> str:
    return a if RANK[a] >= RANK[b] else b


@dataclass(frozen=True)
class RainState:
    level: str = "DRY"  # the level in force for planning (already includes the stale-data rule)
    measured_level: str = "DRY"  # level held from readings alone (before the stale rule)
    since_t: float = 0.0  # when `level` started
    below_since_t: float | None = None  # first reading since which every reading stayed below the lower limit
    last_reading_t: float | None = None
    last_mm: float | None = None
    stale: bool = False
    prepare: bool = False
    version: int = 1
    reasons: tuple = field(default_factory=tuple)

    @property
    def batching_allowed(self) -> bool:
        return self.level in ("DRY", "LIGHT")

    @property
    def new_trips_allowed(self) -> bool:
        return self.level != "SEVERE"


def on_reading(rules: RainRules, s: RainState, t: float, mm: float) -> RainState:
    """A fresh weather reading at time t."""
    seen = level_for_mm(rules, mm)
    if s.stale:  # data is back after a stale period: hold the level in force and restart the relax clock
        s = replace(s, measured_level=stricter(s.measured_level, s.level), below_since_t=None)
    cur = s.measured_level
    below = s.below_since_t
    if RANK[seen] > RANK[cur]:  # stricter at once
        return _settle(rules, replace(s, measured_level=seen, below_since_t=None, last_reading_t=t, last_mm=mm,
                                      reasons=(f"reading {mm} mm/h -> {seen} (stricter at once)",)), t)
    if mm < rules.lower_limit(cur) and cur != "DRY":
        below = t if below is None else below
        if t - below >= rules.relax_after_s:  # relax ONE level; the clock restarts for the next level
            nxt = LEVELS[RANK[cur] - 1]
            return _settle(rules, replace(s, measured_level=nxt, below_since_t=t if mm < rules.lower_limit(nxt) else None,
                                          last_reading_t=t, last_mm=mm,
                                          reasons=(f"below {rules.lower_limit(cur)} mm/h for {int(t - below)} s -> {nxt}",)), t)
    else:
        below = None
    return _settle(rules, replace(s, below_since_t=below, last_reading_t=t, last_mm=mm, reasons=()), t)


def on_tick(rules: RainRules, s: RainState, t: float) -> RainState:
    """Called every minute without a reading: applies the stale-data rule."""
    return _settle(rules, replace(s, reasons=()), t)


def on_forecast(rules: RainRules, s: RainState, prob_heavy: float, horizon_s: float) -> RainState:
    p = prob_heavy >= rules.prepare_probability and horizon_s <= rules.prepare_horizon_s
    if p == s.prepare:
        return s
    return replace(s, prepare=p, reasons=(f"forecast {prob_heavy:.0%} heavy within {int(horizon_s // 60)} min"
                                          + (" -> PREPARE" if p else " -> PREPARE off"),))


def _settle(rules: RainRules, s: RainState, t: float) -> RainState:
    stale = s.last_reading_t is None or t - s.last_reading_t > rules.stale_after_s
    level = s.measured_level
    reasons = s.reasons
    if stale:
        # never relax below the level in force; at least HEAVY; a SEVERE pause is kept
        level = stricter(stricter(level, s.level), "HEAVY")
        if not s.stale:
            reasons = reasons + ("weather data older than 5 min: at least HEAVY rules, no relaxing",)
    out = replace(s, stale=stale, reasons=reasons)
    if level != s.level:
        out = replace(out, level=level, since_t=t, version=s.version + 1)
    return out
