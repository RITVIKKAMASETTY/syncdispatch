"""Per-process service context: the plugged-in implementations of every interface."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from sqlalchemy.orm import Session

from app.adapters.clock import RunClock, SystemClock, set_default_run_id
from app.adapters.routing.breaker import BreakerConfig
from app.adapters.routing.faults import FaultControl, process_faults
from app.adapters.routing.matrix import MatrixMismatch, MatrixRouting
from app.adapters.routing.osrm import OsrmRouting
from app.adapters.routing.points import PointRegistry, PointsUnavailable
from app.adapters.routing.service import RoutingService
from app.config import Settings, get_settings, osrm_urls
from app.domain.dispatch_policy import LongestIdlePolicy
from app.domain.eta import BaselineEtaEstimator
from app.domain.safety_guard import SafetyLimits
from app.domain.travel import TravelRules, default_rules
from app.logging import get_logger
from app.ports import Clock, DispatchPolicy, EtaEstimator
from app.services.travel import TravelPlanner

log = get_logger("context")


@dataclass
class ServiceContext:
    settings: Settings
    clock: Clock
    routing: RoutingService
    planner: TravelPlanner
    points: PointRegistry
    eta: EtaEstimator
    policy: DispatchPolicy
    limits: SafetyLimits
    session_factory: Callable[[], Session]
    faults: FaultControl
    process_name: str = "unknown"
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex)

    def with_trace(self, trace_id: str | None) -> "ServiceContext":
        return replace(self, trace_id=trace_id or uuid.uuid4().hex)

    @property
    def rules(self) -> TravelRules:
        return self.planner.rules

    @property
    def run_id(self) -> str:
        """The run this process is serving: the shared run clock's run in live replay, settings.run_id otherwise."""
        try:
            rid = getattr(self.clock, "run_id", None)
        except RuntimeError:  # run clock row not written yet
            rid = None
        return rid if isinstance(rid, str) and rid else self.settings.run_id


def limits_from(s: Settings) -> SafetyLimits:
    return SafetyLimits(
        max_planning_speed_kmh=s.max_planning_speed_kmh,
        max_continuous_work_s=s.max_continuous_work_minutes * 60.0,
        required_break_s=s.required_break_minutes * 60.0,
        max_shift_s=s.max_shift_minutes * 60.0,
        caution_factor=s.caution_factor,
        max_orders_per_trip=s.max_orders_per_trip,
        planning_reserve_s=s.planning_reserve_s,
    )


def rules_from(s: Settings) -> TravelRules:
    return default_rules(timezone=s.timezone, windows=s.travel_tod_windows, light=s.travel_light_multiplier,
                         heavy=s.travel_heavy_multiplier, heavy_extra_handover_s=s.travel_heavy_extra_handover_s,
                         base_handover_s=s.eta_handover_minutes * 60, dry_cap=s.max_planning_speed_kmh,
                         rain_cap=s.max_planning_speed_rain_kmh)


def build_routing(s: Settings, clock: Clock, process_name: str, faults: FaultControl,
                  session_factory: Callable[[], Session] | None, registry: PointRegistry,
                  closure_version: int = 0) -> RoutingService:
    map_dir, data_dir = Path(s.map_dir), Path(s.data_dir)
    manifest = json.loads((map_dir / "manifest.json").read_text())
    data_versions = {p: manifest["osrm"][p]["data_version"] for p in ("dry", "rain")}
    try:
        matrix = MatrixRouting(data_dir, map_dir, registry, closure_version)
    except (MatrixMismatch, FileNotFoundError) as e:
        if s.routing_mode == "benchmark":
            raise
        log.error("matrix_fallback_unavailable", error=str(e))
        matrix = None
    live = None
    if s.routing_mode == "live":
        live = OsrmRouting(osrm_urls(s), data_versions, faults, s.routing_slow_ms, s.osrm_http_timeout_s,
                           s.osrm_max_table_size)
    cfg = BreakerConfig(timeout_s=s.routing_timeout_ms / 1000, window=s.breaker_window, min_calls=s.breaker_min_calls,
                        failure_rate=s.breaker_failure_rate, open_seconds=s.breaker_open_seconds,
                        trial_calls=s.breaker_half_open_trials)
    return RoutingService(clock=clock, mode=s.routing_mode, live=live, matrix=matrix, data_versions=data_versions,
                          breaker_cfg=cfg, process_name=process_name,
                          session_factory=session_factory if s.routing_mode == "live" else None,
                          closure_version=closure_version)


def build_context(
    process_name: str,
    session_factory: Callable[[], Session],
    *,
    settings: Settings | None = None,
    clock: Clock | None = None,
    faults: FaultControl | None = None,
    routing: RoutingService | None = None,
) -> ServiceContext:
    s = settings or get_settings()
    set_default_run_id(s.run_id)
    if clock is None:
        # live replay: every process shares ONE accelerated simulated clock (and its run id)
        clock = RunClock(session_factory) if s.clock_mode == "run" else SystemClock()
    faults = faults or process_faults
    faults.enabled = s.dev_controls
    try:
        registry = PointRegistry.load(Path(s.map_dir), Path(s.data_dir))
    except PointsUnavailable as e:
        raise RuntimeError(f"{e}. Build the map data first: python3 scripts/map.py build/points/matrix") from e
    routing = routing or build_routing(s, clock, process_name, faults, session_factory, registry)
    rules = rules_from(s)
    eta = BaselineEtaEstimator(
        pick_s=s.eta_pick_minutes * 60, handover_s=s.eta_handover_minutes * 60,
        assumed_arrival_s=s.eta_assumed_rider_arrival_minutes * 60,
    )
    return ServiceContext(
        settings=s, clock=clock, routing=routing, planner=TravelPlanner(routing, rules), points=registry,
        eta=eta, policy=LongestIdlePolicy(), limits=limits_from(s), session_factory=session_factory,
        faults=faults, process_name=process_name,
    )
