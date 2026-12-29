"""Output schemas of every tool (sent to clients as outputSchema; results are validated against them).

Fields not declared here are dropped, so a tool can never leak a backend field by accident.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------- orders

class Location(Out):
    lat: float | None
    lng: float | None
    precision: str


class AssignmentBrief(Out):
    assignment_id: str
    status: str
    rider_id: str
    offered_at: str | None
    accepted_at: str | None
    offer_expires_at: str | None


class OrderSummary(Out):
    order_id: str
    status: str
    store_id: str
    store_name: str
    delivery_location: Location
    items_count: int
    created_at: str | None
    delivered_at: str | None
    cancelled_at: str | None
    promised_eta_at: str | None = Field(description="First ETA shown to the customer (the promise)")
    current_eta_at: str | None = Field(description="Latest ESTIMATED arrival")
    eta_label: str | None
    late: bool
    waiting_for_rider_since: str | None
    waiting_reason: str | None
    picking_status: str | None
    assignment: AssignmentBrief | None


class OrderList(Out):
    generated_at: str
    scope: Literal["active", "pending"]
    total: int
    returned: int
    orders: list[OrderSummary]
    data_notice: str


class TimelineStep(Out):
    key: str
    label: str
    at: str | None
    state: str


class RouteInfo(Out):
    to_customer_km: float | None
    to_customer_s: float | None
    source: str


class AssignmentHistory(Out):
    assignment_id: str
    rider_id: str
    status: str
    policy: str
    offered_at: str | None
    ended_at: str | None
    end_reason: str | None


class OrderDetail(OrderSummary):
    timeline: list[TimelineStep]
    route: RouteInfo
    assignment_history: list[AssignmentHistory]
    generated_at: str
    data_notice: str


# ---------------------------------------------------------------- riders

class RiderLocation(Out):
    lat: float
    lng: float
    point_id: str | None
    kind: str


class Workload(Out):
    active_assignments: int
    active_order_ids: list[str]
    deliveries_completed_today: int
    continuous_work_min: float
    max_continuous_work_min: float
    shift_min: float
    max_shift_min: float
    needs_break: bool


class RiderRow(Out):
    rider_id: str
    name: str
    status: str
    available: bool
    unavailable_reason: str | None
    location: RiderLocation
    idle_since: str | None
    workload: Workload
    shift_end_at: str | None


class RiderList(Out):
    generated_at: str
    scope: Literal["available", "all"]
    total: int
    returned: int
    status_counts: dict[str, int]
    riders: list[RiderRow]
    data_notice: str


class RecentAssignment(Out):
    assignment_id: str
    order_id: str
    status: str
    policy: str
    offered_at: str | None
    accepted_at: str | None
    completed_at: str | None
    end_reason: str | None
    planned_trip_min: float
    actual_trip_min: float | None


class RiderDetail(RiderRow):
    recent_assignments: list[RecentAssignment]
    generated_at: str
    data_notice: str


# ---------------------------------------------------------------- assignment

class TripEstimate(Out):
    to_store_min: float | None = None
    to_store_km: float | None = None
    wait_at_store_min: float | None = None
    to_customer_min: float | None = None
    handover_min: float | None = None
    estimated_delivery_in_min: float | None = None
    eta_estimated_at: str | None = None
    cautious_trip_min: float | None = None
    trip_km: float | None = None
    route_source: str | None = None


class AssignChecks(Out):
    order_dispatchable: bool
    order_has_no_active_assignment: bool
    rider_idle_and_eligible: bool
    safety_guard_allowed: bool


class AssignResult(Out):
    stage: Literal["preview", "assigned"] = Field(description="preview = nothing changed yet; assigned = offer written")
    order_id: str
    rider_id: str
    message: str
    # preview
    can_assign: bool | None = None
    confirm_token: str | None = Field(None, description="Pass back as confirm_token to execute the assignment")
    confirm_expires_at: int | None = Field(None, description="Unix time after which the confirmation is void")
    checks: AssignChecks | None = None
    trip: TripEstimate | None = None
    blocked_reasons: list[str] = []
    condition: str | None = None
    # assigned
    assigned: bool | None = None
    assignment_id: str | None = None
    assignment_status: str | None = None
    order_status: str | None = None
    offered_at: str | None = None
    offer_expires_at: str | None = None
    planned_trip_min: float | None = None


# ---------------------------------------------------------------- recommendation

class CandidateEval(TripEstimate):
    rider_id: str
    baseline_rank: int
    idle_since: str | None
    allowed: bool
    reasons: list[str]
    continuous_work_min: float | None = None


class Recommendation(Out):
    order_id: str
    evaluated_at: str
    condition: str
    recommended: CandidateEval | None
    alternatives: list[CandidateEval]
    baseline_choice: CandidateEval | None
    blocked_riders: list[CandidateEval]
    candidates_evaluated: int
    riders_excluded_after_decline: int
    reasoning: list[str]
    method: str
    estimate_notice: str


# ---------------------------------------------------------------- ETA

class EtaComponents(Out):
    assignment_status: str | None
    planned_ride_to_customer_min: float | None
    handover_min: float | None
    travel_condition: str | None
    time_of_day_factor: float | None
    route_source: str | None


class EtaResult(Out):
    order_id: str
    status: str
    kind: Literal["estimate", "actual", "none"] = Field(description="estimate = calculated; actual = recorded delivery")
    generated_at: str
    promised_eta_at: str | None
    created_at: str | None = None
    estimated_eta_at: str | None = None
    eta_label: str | None = None
    minutes_from_now: float | None = None
    projected_late_by_min: float | None = None
    components: EtaComponents | None = None
    delivered_at: str | None = None
    actual_delivery_min: float | None = None
    late_by_min: float | None = None
    method: str | None = None
    note: str


class EtaModelInfo(Out):
    type: Literal["historical_bias_correction", "formula_only"]
    history_scope: str | None
    history_orders: int
    in_sample_mae_formula_min: float | None
    in_sample_mae_corrected_min: float | None
    validated: bool
    ml_model: str
    customer_eta_at_shown: str | None
    customer_eta_source: str | None


class EtaPrediction(Out):
    order_id: str
    status: str
    kind: Literal["prediction", "none"]
    generated_at: str
    promised_eta_at: str | None
    predicted_eta_at: str | None = None
    formula_eta_at: str | None = None
    minutes_from_now: float | None = None
    correction_min: float | None = None
    model: EtaModelInfo | None = None
    delivered_at: str | None = None
    note: str


# ---------------------------------------------------------------- delays

class DelayedOrder(Out):
    order_id: str
    status: str
    store_id: str
    severity: Literal["late", "at_risk", "watch"]
    promised_eta_at: str | None
    estimated_eta_at: str | None
    rider_id: str | None
    reasons: list[str]


class DelayReport(Out):
    generated_at: str
    open_orders_checked: int
    flagged: int
    orders: list[DelayedOrder]
    rules: dict[str, str]
    note: str
    data_notice: str


# ---------------------------------------------------------------- metrics

class Metrics(Out):
    orders_processed: int
    delivered: int
    cancelled: int
    open: int
    avg_dispatch_time_min: float | None
    avg_delivery_time_min: float | None
    on_time_pct: float | None
    delayed_orders: int
    delayed_delivered: int
    delayed_open: int
    rider_utilisation_pct: float | None
    riders_on_duty_now: int
    riders_busy_now: int


class Window(Out):
    start: str
    end: str
    minutes: int
    store_id: str | None


class MetricsReport(Out):
    window: Window
    metrics: Metrics
    definitions: dict[str, str]
    data_notice: str


class ComparisonRow(Out):
    model_config = ConfigDict(extra="allow")  # the two value columns are named after the compared groups
    metric: str
    change: float | None
    verdict: Literal["improved", "regressed", "unchanged", "no_data"]


class ComparisonReport(Out):
    generated_at: str
    baseline: Literal["previous_window", "policy"]
    window_minutes: int
    store_id: str | None
    compared: str | None = None
    against: str | None = None
    comparison: list[ComparisonRow]
    groups: dict[str, Metrics] | None = None
    current_window: Metrics | None = None
    previous_window: Metrics | None = None
    periods: dict[str, dict[str, str]] | None = None
    summary: str
    caution: str | None = None
    data_notice: str


# ---------------------------------------------------------------- routes

class Leg(Out):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    from_: str = Field(alias="from")
    to: str
    base_road_min: float | None
    road_km: float | None


class GuardInfo(Out):
    allowed: bool
    cautious_trip_min: float


class TripPlan(Out):
    rider_id: str
    store_id: str
    drop_sequence: list[str]
    batched: bool
    rider_to_store_min: float
    leave_store_in_min: float
    delivery_in_min: dict[str, float]
    estimated_delivery_at: dict[str, str | None]
    trip_km: float
    rider_busy_min: float
    legs: list[Leg]
    safety_guard: GuardInfo
    score: float | None
    score_parts: dict[str, Any] | None
    pair: dict[str, Any] | None
    alternative_riders: list[dict[str, Any]] | None
    rejected_riders: list[dict[str, Any]] | None


class PlanTotals(Out):
    orders_matched: int
    trips: int
    avg_delivery_in_min: float | None
    total_rider_busy_min: float
    total_km: float


class Plan(Out):
    policy: str
    totals: PlanTotals
    trips: list[TripPlan]


class RoutePlan(Out):
    generated_at: str
    dry_run: bool
    store_id: str | None
    travel_condition: str
    waiting_orders: int
    riders_considered: int
    riders_idle_now: int
    selected_plan: Plan
    alternative_plan: Plan
    unmatched_orders: dict[str, str]
    later_matches: dict[str, str]
    why_selected: list[str]
    method: str
    notice: str


# ---------------------------------------------------------------- what-if (simulator; compare/backend)

class MetricRow(Out):
    metric: str
    label: str
    unit: str
    traditional: float | None
    syncdispatch: float | None
    change: float | None = Field(description="syncdispatch - traditional")
    change_pct: float | None
    verdict: Literal["better", "worse", "same"]


class DecisionRow(Out):
    label: str
    traditional: int
    syncdispatch: int


class SimStore(Out):
    id: str
    name: str
    riders: int
    pickers: int


class SimSetup(Out):
    orders_in_hour: int
    riders: int
    demand: str
    customers: str
    stores: list[SimStore]
    routing: str | None
    rain_routing: str | None


class SimWindow(Out):
    from_min: float
    to_min: float
    note: str


class SimDisruption(Out):
    type: str
    label: str | None
    from_min: float
    to_min: float
    detail: str | None


class SystemMoves(Out):
    transfers: int
    restocks: int
    repositions: int
    batches: int
    traditional_restocks: int
    log: list[str] = Field(description="What SyncDispatch did, in order (minute of the hour: action)")


class PerOrder(Out):
    orders: int
    faster_with_syncdispatch: int
    slower_with_syncdispatch: int
    within_half_a_minute: int


class ExampleSide(Out):
    store: str | None
    nearest_store: str | None
    store_km: float | None
    rider: str | None
    rider_from_other_store: bool
    promised_min: float | None
    took_min: float | None
    minutes_by_stage: dict[str, float | None]
    why_store: str | None
    why_rider: str | None
    substitutions: list[Any]
    missing: list[Any]


class ExampleOrder(Out):
    order_id: str | None
    placed_at_min: float | None
    items: list[str]
    traditional: ExampleSide
    syncdispatch: ExampleSide


class StressTest(Out):
    case: str
    label: str
    seed: int
    window: SimWindow
    setup: SimSetup
    disruptions: list[SimDisruption]
    scorecard: list[MetricRow]
    minutes_by_stage: list[MetricRow]
    decisions: list[DecisionRow]
    system_moves: SystemMoves
    per_order: PerOrder
    example_order: ExampleOrder | None
    links: dict[str, str]
    data_notice: str


class WhatIfScenario(Out):
    orders: int | None
    window_min: int
    riders: int
    demand: str
    customers: str
    seed: int
    disruptions: list[dict[str, Any]]


class WhatIfHeadline(Out):
    delivery_time_cut_pct: float | None
    on_time_points_gained: float | None
    cost_per_order_cut_pct: float | None
    rider_km_cut_pct: float | None
    eta_error_cut_pct: float | None
    targets_met: dict[str, bool] | None


class WhatIf(Out):
    run_id: str
    scenario: WhatIfScenario
    scorecard: list[MetricRow]
    syncdispatch_moves: dict[str, int]
    store_load: dict[str, dict[str, int] | None]
    headline: WhatIfHeadline
    links: dict[str, str]
    data_notice: str


class PlanStoreHour(Out):
    store: str
    name: str | None
    orders: float
    low: float
    high: float
    riders: int
    pickers: int


class PlanPeak(Out):
    hour: int
    orders: float
    high: float
    riders: int
    rain: bool
    by_store: list[PlanStoreHour]


class PlanHour(Out):
    hour: int
    orders: float
    high: float
    riders: int
    pickers: int | None
    rain: bool
    note: str


class PlanCheckRun(Out):
    label: str
    riders_by_store: dict[str, int] | None = None
    traditional: dict[str, float]
    syncdispatch: dict[str, float]


class PlanCheck(Out):
    what: str
    hour: int | None = None
    orders: int
    riders: int
    rain: bool
    runs: list[PlanCheckRun]


class DayPlan(Out):
    date: str
    weekday: str
    rain: str
    totals: dict[str, float]
    peak_hour: PlanPeak
    hours: list[PlanHour]
    target_on_time_pct: float
    warnings: dict[str, Any] | None
    forecast_accuracy: dict[str, Any]
    check: PlanCheck | None = None
    links: dict[str, str]
    data_notice: str


class StockItemRisk(Out):
    sku: str
    name: str
    expected: float
    range: list[float]
    on_shelf_now: float
    plan: float
    short_now: float


class StockStore(Out):
    id: str
    name: str
    orders: int
    units_short_with_one_list: float
    units_short_with_plan: float
    local_tastes: list[str]
    items_most_at_risk: list[StockItemRisk]


class StockMove(Out):
    sku: str
    name: str
    from_store: str
    to_store: str
    units: int


class StockPlan(Out):
    date: str
    weekday: str
    rain: str
    window: str
    units_short: dict[str, float]
    stores: list[StockStore]
    moves: list[StockMove]
    forecast_accuracy: dict[str, Any]
    check: PlanCheck | None = None
    links: dict[str, str]
    data_notice: str


class FeeLine(Out):
    stores: str
    count: int
    price_per_store: int
    amount: int


class QuoteMonthly(Out):
    orders: int
    saving_per_order_inr: float
    delivery_cost_saved_inr: int
    per_store_plan_inr: int
    per_store_plan_lines: list[FeeLine]
    savings_share_plan_inr: int
    savings_share_pct: int
    cheaper_plan: Literal["per_store", "savings_share"]
    you_pay_inr_before_gst: int
    gst_inr: int
    you_pay_inr_with_gst: int
    you_keep_inr: int


class PriceQuote(Out):
    inputs: dict[str, float]
    monthly: QuoteMonthly
    orders_per_store_per_day: dict[str, float | None]
    pilot: dict[str, int]
    basis: str
    links: dict[str, str]
    data_notice: str
