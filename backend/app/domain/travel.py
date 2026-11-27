"""Travel conditions and time-of-day factors. Pure rules: no I/O, no system time.

Every adjustment to road travel time happens in exactly one place: `adjust()`. Road (base) values
come from OSRM or the matrix for the condition's BASE PROFILE and are never stored adjusted, so a
factor can never be applied twice.

ASSUMPTIONS (project values, configurable), not measured traffic:
  DRY   : dry road data  x time-of-day factor
  LIGHT : dry road data  x time-of-day factor x 1.2
  HEAVY : rain road data x time-of-day factor x 1.2, and +1 minute handover
Default time-of-day factors (local time; start included, end excluded):
  08:00-11:00 = 1.3, 17:00-21:00 = 1.4, otherwise 1.0. Every factor must be >= 1.0.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time
from enum import StrEnum
from zoneinfo import ZoneInfo


class Condition(StrEnum):
    DRY = "DRY"
    LIGHT = "LIGHT"
    HEAVY = "HEAVY"


@dataclass(frozen=True)
class ConditionRule:
    base_profile: str  # "dry" | "rain": which road data to use
    multiplier: float
    extra_handover_s: float
    planning_speed_cap_kmh: float  # Safety Guard cap for this condition


@dataclass(frozen=True)
class TodWindow:
    start: time
    end: time
    factor: float

    def contains(self, t: time) -> bool:
        return self.start <= t < self.end


@dataclass(frozen=True)
class TravelRules:
    conditions: dict[Condition, ConditionRule]
    windows: tuple[TodWindow, ...]
    timezone: str
    base_handover_s: float

    def __post_init__(self):
        for w in self.windows:
            if w.factor < 1.0:
                raise ValueError(f"time-of-day factor {w.factor} < 1.0")
            if not w.start < w.end:
                raise ValueError(f"window {w.start}-{w.end} must not wrap midnight")
        for c, r in self.conditions.items():
            if r.multiplier < 1.0:
                raise ValueError(f"{c} multiplier {r.multiplier} < 1.0")

    def tod_factor(self, at: datetime) -> float:
        local = at.astimezone(ZoneInfo(self.timezone)).time()
        for w in self.windows:
            if w.contains(local):
                return w.factor
        return 1.0

    def rule(self, c: Condition | str) -> ConditionRule:
        return self.conditions[Condition(c)]

    def factor(self, c: Condition | str, at: datetime) -> float:
        return self.tod_factor(at) * self.rule(c).multiplier

    def adjust(self, base_s: float, c: Condition | str, at: datetime) -> float:
        """THE single place where road time is adjusted for conditions and time of day."""
        return base_s * self.factor(c, at)

    def handover_s(self, c: Condition | str) -> float:
        return self.base_handover_s + self.rule(c).extra_handover_s


def parse_windows(spec: str) -> tuple[TodWindow, ...]:
    """'08:00-11:00=1.3,17:00-21:00=1.4' -> windows."""
    out = []
    for part in filter(None, (p.strip() for p in spec.split(","))):
        span, factor = part.split("=")
        a, b = span.split("-")
        out.append(TodWindow(time.fromisoformat(a), time.fromisoformat(b), float(factor)))
    return tuple(out)


def default_rules(timezone: str = "Asia/Kolkata", windows: str = "08:00-11:00=1.3,17:00-21:00=1.4",
                  light: float = 1.2, heavy: float = 1.2, heavy_extra_handover_s: float = 60.0,
                  base_handover_s: float = 60.0, dry_cap: float = 30.0, rain_cap: float = 20.0) -> TravelRules:
    return TravelRules(
        conditions={
            Condition.DRY: ConditionRule("dry", 1.0, 0.0, dry_cap),
            Condition.LIGHT: ConditionRule("dry", light, 0.0, dry_cap),
            Condition.HEAVY: ConditionRule("rain", heavy, heavy_extra_handover_s, rain_cap),
        },
        windows=parse_windows(windows),
        timezone=timezone,
        base_handover_s=base_handover_s,
    )
