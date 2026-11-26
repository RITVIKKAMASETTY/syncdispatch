"""Per-process service context: the plugged-in implementations of every interface."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field, replace
from typing import Callable

from sqlalchemy.orm import Session

from app.adapters.clock import SystemClock
from app.adapters.routing.breaker import BreakerConfig, CircuitBreaker
from app.adapters.routing.fake import FakeRoutingProvider
from app.adapters.routing.faults import FaultControl, process_faults
from app.adapters.routing.router import ResilientRouter
from app.config import Settings, get_settings
from app.domain.dispatch_policy import LongestIdlePolicy
from app.domain.eta import BaselineEtaEstimator
from app.domain.safety_guard import SafetyLimits
from app.ports import Clock, DispatchPolicy, EtaEstimator


@dataclass
class ServiceContext:
    settings: Settings
    clock: Clock
    router: ResilientRouter
    eta: EtaEstimator
    policy: DispatchPolicy
    limits: SafetyLimits
    session_factory: Callable[[], Session]
    faults: FaultControl
    process_name: str = "unknown"
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def with_trace(self, trace_id: str | None) -> "ServiceContext":
        return replace(self, trace_id=trace_id or uuid.uuid4().hex)


def limits_from(s: Settings) -> SafetyLimits:
    return SafetyLimits(
        max_planning_speed_kmh=s.max_planning_speed_kmh,
        max_continuous_work_s=s.max_continuous_work_minutes * 60.0,
        required_break_s=s.required_break_minutes * 60.0,
        max_shift_s=s.max_shift_minutes * 60.0,
        caution_factor=s.caution_factor,
        max_orders_per_trip=s.max_orders_per_trip,
    )


def build_context(
    process_name: str,
    session_factory: Callable[[], Session],
    *,
    settings: Settings | None = None,
    clock: Clock | None = None,
    faults: FaultControl | None = None,
) -> ServiceContext:
    s = settings or get_settings()
    clock = clock or SystemClock()
    faults = faults or process_faults
    faults.enabled = s.dev_controls
    provider = FakeRoutingProvider(s.routing_detour_factor, s.routing_speed_kmh, faults, s.routing_slow_ms)
    breaker = CircuitBreaker(
        f"routing@{process_name}", clock,
        BreakerConfig(
            timeout_s=s.routing_timeout_ms / 1000, window=s.breaker_window, min_calls=s.breaker_min_calls,
            failure_rate=s.breaker_failure_rate, open_seconds=s.breaker_open_seconds,
            trial_calls=s.breaker_half_open_trials,
        ),
    )
    router = ResilientRouter(provider, breaker, clock, session_factory)
    eta = BaselineEtaEstimator(
        pick_s=s.eta_pick_minutes * 60, handover_s=s.eta_handover_minutes * 60,
        assumed_arrival_s=s.eta_assumed_rider_arrival_minutes * 60,
    )
    return ServiceContext(
        settings=s, clock=clock, router=router, eta=eta, policy=LongestIdlePolicy(),
        limits=limits_from(s), session_factory=session_factory, faults=faults, process_name=process_name,
    )
