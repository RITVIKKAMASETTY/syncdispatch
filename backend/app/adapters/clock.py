"""Clock implementations. Business rules receive a Clock; they never read system time.

SystemClock  - real time (Step 1/2 demo).
FakeClock    - tests.
RunClock     - live replay (Step 3): ONE shared, accelerated simulated clock for every process, read from the
               single-row `run_clock` table. now = anchor_sim + (wall - anchor_wall) x speed while running,
               frozen at anchor_sim while paused. The run id travels with the clock, so every event and record
               a process writes carries the run it belongs to.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

_RUN_ID = {"value": "live"}  # the run id records are stamped with (set by RunClock; settings.run_id otherwise)


def current_run_id() -> str:
    """Column default for run_id on every record table (see adapters/db/models.py)."""
    return _RUN_ID["value"]


def set_default_run_id(run_id: str) -> None:
    _RUN_ID["value"] = run_id


def wall_now() -> datetime:
    """Real time, for infrastructure only (heartbeats, token expiry). Never for business rules."""
    return datetime.now(timezone.utc)


def speed_of(clock) -> float:
    """How many simulated seconds pass per wall second (1.0 for real time)."""
    return float(getattr(clock, "speed", 1.0) or 1.0)


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FakeClock:
    def __init__(self, start: datetime | None = None):
        self._now = start or datetime(2026, 1, 5, 4, 30, tzinfo=timezone.utc)  # 10:00 IST
        self._lock = threading.Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, seconds: float = 0, **kw) -> datetime:
        with self._lock:
            self._now = self._now + timedelta(seconds=seconds, **kw)
            return self._now

    def set(self, when: datetime) -> None:
        with self._lock:
            self._now = when


@dataclass(frozen=True)
class ClockState:
    run_id: str
    state: str  # running | paused | resetting | finished
    speed: float
    anchor_sim: datetime
    anchor_wall: datetime
    version: int
    scenario: str = ""
    seed: int = 0
    info: dict | None = None

    def sim_at(self, wall: datetime) -> datetime:
        if self.state != "running":
            return self.anchor_sim
        return self.anchor_sim + (wall - self.anchor_wall) * self.speed


def read_state(session) -> ClockState | None:
    from app.adapters.db.models import RunClock as Row  # local import: adapters.db imports this module

    row = session.get(Row, 1)
    if row is None:
        return None
    return ClockState(row.run_id, row.state, float(row.speed), row.anchor_sim, row.anchor_wall, row.version,
                      row.scenario, row.seed, dict(row.info or {}))


class RunClock:
    """Shared run clock. Each process refreshes the row in the background (every `refresh_s` wall seconds)
    and computes time locally in between. Time never goes backwards inside a process: a pause seen up to
    `refresh_s` late is clamped (at 60x and 0.2 s that is at most ~12 simulated seconds)."""

    def __init__(self, session_factory: Callable, refresh_s: float = 0.2, wall: Callable[[], datetime] = wall_now):
        self._sf = session_factory
        self._wall = wall
        self._refresh_s = refresh_s
        self._lock = threading.Lock()
        self._state: ClockState | None = None
        self._last: datetime | None = None
        self._last_run: str | None = None
        self._stop = threading.Event()
        self.refresh()
        self._thread = threading.Thread(target=self._loop, name="run-clock", daemon=True)
        self._thread.start()

    # -- state --
    def refresh(self) -> ClockState | None:
        try:
            with self._sf() as s:
                st = read_state(s)
        except Exception:
            return self._state  # keep the last known state; the database may be restarting
        with self._lock:
            if st is not None:
                if st.run_id != self._last_run:
                    self._last, self._last_run = None, st.run_id  # a new run starts its own timeline
                    set_default_run_id(st.run_id)
                self._state = st
        return st

    def _loop(self):
        while not self._stop.wait(self._refresh_s):
            self.refresh()

    def stop(self):
        self._stop.set()

    @property
    def state(self) -> ClockState:
        with self._lock:
            if self._state is None:
                raise RuntimeError("run clock is not initialised (run_clock row missing)")
            return self._state

    @property
    def run_id(self) -> str:
        return self.state.run_id

    @property
    def speed(self) -> float:
        st = self._state
        return st.speed if st is not None else 1.0

    @property
    def running(self) -> bool:
        st = self._state
        return st is not None and st.state == "running"

    def now(self) -> datetime:
        st = self.state
        t = st.sim_at(self._wall())
        with self._lock:
            if self._last is not None and t < self._last and self._last_run == st.run_id:
                return self._last
            self._last = t
        return t

    def wait_sim(self, sim_seconds: float, stop: threading.Event | None = None) -> None:
        """Sleep about `sim_seconds` of simulated time (polls, so pauses and speed changes are respected)."""
        target = self.now() + timedelta(seconds=sim_seconds)
        while (stop is None or not stop.is_set()) and self.now() < target:
            time.sleep(min(0.1, max(0.01, (target - self.now()).total_seconds() / max(self.speed, 1e-6))))


# ---------------------------------------------------------------- control (ops endpoint and launcher)

def control(session, action: str, *, speed: float | None = None, wall: datetime | None = None,
            run_id: str | None = None) -> ClockState:
    """Change the shared clock in one locked transaction. Re-anchors so simulated time stays continuous.
    action: pause | resume | speed | reset_requested | finished. Caller commits."""
    from app.adapters.db.models import RunClock as Row

    row = session.get(Row, 1, with_for_update=True)
    if row is None:
        raise RuntimeError("run clock is not initialised")
    if run_id is not None and row.run_id != run_id:
        raise StaleRun(row.run_id)
    w = wall or wall_now()
    cur = ClockState(row.run_id, row.state, float(row.speed), row.anchor_sim, row.anchor_wall, row.version)
    now_sim = cur.sim_at(w)
    if action == "pause" and row.state == "running":
        row.anchor_sim, row.anchor_wall, row.state = now_sim, w, "paused"
    elif action == "resume" and row.state == "paused":
        row.anchor_sim, row.anchor_wall, row.state = now_sim, w, "running"
    elif action == "speed":
        if speed is None or speed <= 0:
            raise ValueError("speed must be positive")
        row.anchor_sim, row.anchor_wall, row.speed = now_sim, w, float(speed)
    elif action == "reset_requested":
        row.anchor_sim, row.anchor_wall, row.state = now_sim, w, "resetting"
    elif action == "finished":
        row.anchor_sim, row.anchor_wall, row.state = now_sim, w, "finished"
    elif action not in ("pause", "resume"):
        raise ValueError(f"unknown clock action {action!r}")
    row.version += 1
    session.flush()
    return ClockState(row.run_id, row.state, float(row.speed), row.anchor_sim, row.anchor_wall, row.version,
                      row.scenario, row.seed, dict(row.info or {}))


class StaleRun(Exception):
    """A command or event belongs to a run that is no longer the current one."""

    def __init__(self, current: str):
        super().__init__(f"current run is {current}")
        self.current = current
