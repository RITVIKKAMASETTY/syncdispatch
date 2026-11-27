"""Our own circuit breaker.

CLOSED: count the last `window` calls; once at least `min_calls` exist and the failure
rate is >= `failure_rate`, open. OPEN: reject calls for `open_seconds`. HALF_OPEN: allow
`trial_calls` trial calls; all succeed -> CLOSED, any failure -> OPEN again.
Timeouts count as failures. Time comes from the injected Clock.
"""
from __future__ import annotations

import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Callable, TypeVar

from app.ports import Clock

T = TypeVar("T")

CLOSED, OPEN, HALF_OPEN = "CLOSED", "OPEN", "HALF_OPEN"


class BreakerOpen(Exception):
    pass


class CallTimeout(Exception):
    pass


@dataclass
class BreakerConfig:
    timeout_s: float = 0.3
    window: int = 20
    min_calls: int = 10
    failure_rate: float = 0.5
    open_seconds: float = 10.0
    trial_calls: int = 3


class CircuitBreaker:
    def __init__(self, name: str, clock: Clock, config: BreakerConfig | None = None,
                 ignore: tuple[type[BaseException], ...] = ()):
        """`ignore`: exception types that are valid answers (e.g. a bad request). They are re-raised
        but recorded as successes, so they never open the breaker."""
        self.name = name
        self.ignore = ignore
        self.clock = clock
        self.cfg = config or BreakerConfig()
        self._lock = threading.Lock()
        self._state = CLOSED
        self._results: deque[bool] = deque(maxlen=self.cfg.window)  # True = failure
        self._opened_at = None
        self._trials_started = 0
        self._trial_successes = 0
        self.transitions: list[tuple[str, str]] = []
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix=f"breaker-{name}")

    # ----- state -----
    def _set(self, new: str) -> None:
        if new != self._state:
            self.transitions.append((self._state, new))
            self._state = new

    def _refresh(self) -> None:
        if self._state == OPEN and self._opened_at is not None:
            if (self.clock.now() - self._opened_at).total_seconds() >= self.cfg.open_seconds:
                self._set(HALF_OPEN)
                self._trials_started = 0
                self._trial_successes = 0

    @property
    def state(self) -> str:
        with self._lock:
            self._refresh()
            return self._state

    def snapshot(self) -> dict:
        with self._lock:
            self._refresh()
            n = len(self._results)
            fails = sum(self._results)
            return {
                "name": self.name, "state": self._state, "calls_in_window": n, "failures_in_window": fails,
                "failure_rate": round(fails / n, 3) if n else 0.0,
                "opened_at": self._opened_at.isoformat() if self._opened_at else None,
            }

    def _open(self) -> None:
        self._set(OPEN)
        self._opened_at = self.clock.now()
        self._results.clear()

    # ----- calls -----
    def _before(self) -> str:
        with self._lock:
            self._refresh()
            if self._state == OPEN:
                raise BreakerOpen(self.name)
            if self._state == HALF_OPEN:
                if self._trials_started >= self.cfg.trial_calls:
                    raise BreakerOpen(self.name)
                self._trials_started += 1
            return self._state

    def _after(self, phase: str, failed: bool) -> None:
        with self._lock:
            if phase == HALF_OPEN:
                if self._state != HALF_OPEN:
                    return
                if failed:
                    self._open()
                else:
                    self._trial_successes += 1
                    if self._trial_successes >= self.cfg.trial_calls:
                        self._set(CLOSED)
                        self._results.clear()
                        self._opened_at = None
                return
            if self._state != CLOSED:
                return
            self._results.append(failed)
            n = len(self._results)
            if n >= self.cfg.min_calls and sum(self._results) / n >= self.cfg.failure_rate:
                self._open()

    def call(self, fn: Callable[[], T]) -> T:
        phase = self._before()
        fut = self._pool.submit(fn)
        try:
            result = fut.result(timeout=self.cfg.timeout_s)
        except FutureTimeout:
            self._after(phase, True)
            raise CallTimeout(f"{self.name} timed out after {self.cfg.timeout_s}s")
        except self.ignore:
            self._after(phase, False)
            raise
        except Exception:
            self._after(phase, True)
            raise
        self._after(phase, False)
        return result
