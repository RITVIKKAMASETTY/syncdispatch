"""Rider work ledger: continuous work and shift time.

Assumptions (documented in README):
* Shift time = time on duty (IDLE, BUSY, ON_BREAK). Off-duty time pauses the shift clock.
* Continuous work = time IDLE or BUSY since the last full break.
* Only a break of at least REQUIRED_BREAK minutes resets continuous work.
* Going off and on duty never resets either value. One shift per rider per calendar day
  in the configured time zone: a new day starts a fresh ledger.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime

from app.domain.states import RiderStatus

WORKING = frozenset({RiderStatus.IDLE, RiderStatus.BUSY, RiderStatus.RETURNING})  # waiting and returning are work
ON_DUTY = frozenset({RiderStatus.IDLE, RiderStatus.BUSY, RiderStatus.ON_BREAK, RiderStatus.RETURNING})


@dataclass(frozen=True)
class WorkLedger:
    status: RiderStatus
    shift_date: date | None
    shift_seconds: float  # closed segments only
    work_seconds: float  # closed segments only, since last full break
    segment_started_at: datetime | None
    break_required: bool = False

    def _open_segment(self, now: datetime) -> float:
        if self.segment_started_at is None:
            return 0.0
        return max(0.0, (now - self.segment_started_at).total_seconds())

    def current_shift_seconds(self, now: datetime) -> float:
        extra = self._open_segment(now) if self.status in ON_DUTY else 0.0
        return self.shift_seconds + extra

    def current_work_seconds(self, now: datetime) -> float:
        extra = self._open_segment(now) if self.status in WORKING else 0.0
        return self.work_seconds + extra

    def break_elapsed_seconds(self, now: datetime) -> float:
        return self._open_segment(now) if self.status == RiderStatus.ON_BREAK else 0.0

    def close_segment(self, now: datetime, break_reset_seconds: float) -> "WorkLedger":
        """Close the open segment and fold it into the totals."""
        elapsed = self._open_segment(now)
        shift, work = self.shift_seconds, self.work_seconds
        if self.status in ON_DUTY:
            shift += elapsed
        if self.status in WORKING:
            work += elapsed
        if self.status == RiderStatus.ON_BREAK and elapsed >= break_reset_seconds:
            work = 0.0
        return replace(self, shift_seconds=shift, work_seconds=work, segment_started_at=now)

    def start_new_day_if_needed(self, today: date) -> "WorkLedger":
        if self.shift_date != today:
            return replace(self, shift_date=today, shift_seconds=0.0, work_seconds=0.0, break_required=False)
        return self

    def with_status(self, status: RiderStatus, now: datetime, break_reset_seconds: float) -> "WorkLedger":
        closed = self.close_segment(now, break_reset_seconds)
        return replace(closed, status=status, segment_started_at=now)
