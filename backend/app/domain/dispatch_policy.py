"""Baseline dispatch policy: longest-idle eligible rider first. One order per trip."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from app.ports import RiderCandidate

_EPOCH_MAX = datetime.max.replace(tzinfo=timezone.utc)


class LongestIdlePolicy:
    name = "longest_idle"

    def rank(self, candidates: Iterable[RiderCandidate]) -> list[RiderCandidate]:
        return sorted(candidates, key=lambda c: (c.idle_since or _EPOCH_MAX, c.rider_id))
