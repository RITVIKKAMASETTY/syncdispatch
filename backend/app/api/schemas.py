"""Pydantic request and response models (source of the generated TypeScript types)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict = {}


class ErrorResponse(BaseModel):
    error: ErrorBody


# ---------------- auth ----------------
class LoginRequest(BaseModel):
    role: Literal["customer", "store", "rider", "ops"]
    subject_id: str = Field(min_length=1, max_length=16)


class LoginResponse(BaseModel):
    token: str
    role: str
    subject_id: str
    display_name: str
    expires_at: str
    dev_controls: bool
    demo_notice: str


class Subject(BaseModel):
    id: str
    name: str
    detail: str = ""


class DemoSubjects(BaseModel):
    customers: list[Subject]
    stores: list[Subject]
    riders: list[Subject]
    notice: str


# ---------------- catalog ----------------
class ProductOut(BaseModel):
    sku: str
    name: str
    category: str
    unit: str
    price_paise: int
    stores_in_stock: int
    max_available: int


class CatalogOut(BaseModel):
    items: list[ProductOut]
    total: int
    categories: list[str]


class LocationOut(BaseModel):
    id: str
    name: str
    area: str
    lat: float
    lng: float


# ---------------- checkout / orders ----------------
class CartLineIn(BaseModel):
    sku: str
    qty: int = Field(ge=1, le=20)
    substitute_sku: str | None = None


class CheckoutIn(BaseModel):
    location_id: str
    items: list[CartLineIn] = Field(min_length=1, max_length=30)
    missing_item_mode: Literal["SUBSTITUTE", "SEND_REST", "CANCEL", "ASK_ME"]
    missing_item_backup: Literal["SEND_REST", "CANCEL"] | None = None


# ---------------- Step 6 ----------------
class HoldConfirmIn(BaseModel):
    pass


class RecoveryReplyIn(BaseModel):
    choice: Literal["MOVE", "SPLIT", "SEND_REST", "CANCEL", "YES"]


class MissingItemIn(BaseModel):
    sku: str = Field(max_length=24)
    qty: int = Field(ge=1, le=20)
    shelf_checked: bool = True


class RecountIn(BaseModel):
    counted: int = Field(ge=0, le=100000)


class TransferActionIn(BaseModel):
    version: int | None = None


class PauseIn(BaseModel):
    minutes: float = Field(ge=5, le=60)


class RoadReportIn(BaseModel):
    section_id: str = Field(max_length=8)


class ClosureCheckIn(BaseModel):
    blocked: bool


class WeatherIn(BaseModel):
    mm: float | None = Field(default=None, ge=0, le=500)
    prob_heavy_30: float | None = Field(default=None, ge=0, le=1)


class BagDecisionIn(BaseModel):
    action: Literal["duplicate", "cancel"]
    customer_consent: bool = False


class JudgeIn(BaseModel):
    confirm: bool = False
    params: dict = Field(default_factory=dict)


class OrderItemOut(BaseModel):
    id: str
    sku: str
    name: str
    qty: int
    price_paise: int
    substitute_sku: str | None
    substitute_name: str | None
    picked: bool


class TimelineEntry(BaseModel):
    key: str
    label: str
    at: str | None
    state: Literal["done", "current", "pending", "skipped", "cancelled"]


class OrderAssignmentOut(BaseModel):
    id: str
    status: str
    version: int
    rider_id: str
    rider_name: str
    offered_at: str | None
    expires_at: str | None
    accepted_at: str | None
    rider_arrival_at: str | None = None  # Step 4: planned arrival at the store (store screen: packing priority)
    trip_orders: int = 1  # Step 4: 2 = batched trip (no details of the other order)


class OrderOut(BaseModel):
    id: str
    version: int
    status: str
    customer_id: str
    store_id: str
    store_name: str
    delivery_label: str
    delivery_lat: float
    delivery_lng: float
    total_paise: int
    customer_eta_at: str | None = None  # Step 5: display-only model ETA
    customer_eta_source: str | None = None
    hold_expires_at: str | None = None  # Step 6
    recovery_status: str | None = None
    substituted: bool = False
    partial: bool = False
    parent_order_id: str | None = None
    items: list[OrderItemOut]
    missing_item_mode: str
    missing_item_backup: str | None
    eta_at: str | None
    eta_label: str
    first_eta_at: str | None
    first_eta_label: str
    route_label: str
    created_at: str
    delivered_at: str | None
    cancelled_at: str | None
    cancel_reason: str | None
    waiting_since: str | None
    waiting_reason: str | None
    late: bool
    picking_status: str | None
    assignment: OrderAssignmentOut | None
    cancellable: bool
    timeline: list[TimelineEntry]


class OrderList(BaseModel):
    orders: list[OrderOut]


class CancelIn(BaseModel):
    reason: str = Field(default="customer_request", max_length=120)


# ---------------- store ----------------
class StoreRef(BaseModel):
    id: str
    name: str
    version: int


class StoreQueue(BaseModel):
    store: StoreRef
    orders: list[OrderOut]


class InventoryLine(BaseModel):
    sku: str
    name: str
    category: str
    on_hand: int
    reserved: int
    available: int
    version: int


class InventoryOut(BaseModel):
    items: list[InventoryLine]
    total: int
    sum_on_hand: int
    sum_reserved: int


class PickIn(BaseModel):
    picked: bool


# ---------------- rider ----------------
class TaskStore(BaseModel):
    id: str
    name: str
    lat: float
    lng: float


class TaskItem(BaseModel):
    name: str
    qty: int


class TaskPlan(BaseModel):
    distance_km: float
    to_store_min: float
    to_customer_min: float
    label: str


class TaskOut(BaseModel):
    assignment_id: str
    status: str
    version: int
    order_id: str
    order_status: str
    order_version: int
    store: TaskStore
    delivery_label: str
    delivery_lat: float
    delivery_lng: float
    items: list[TaskItem]
    offered_at: str | None
    expires_at: str | None
    plan: TaskPlan
    can_collect: bool
    collect_blocked_reason: str | None
    end_reason: str | None
    trip_id: str | None = None  # Step 4: shared by both orders of a batch
    drop_index: int = 1
    trip_orders: int = 1


class RiderRef(BaseModel):
    id: str
    name: str
    status: str
    version: int
    idle_since: str | None
    lat: float
    lng: float
    return_store_id: str | None = None  # RETURNING: the store the rider is riding back to (Step 3)
    return_eta_at: str | None = None
    shift_end_at: str | None = None


class WorkOut(BaseModel):
    work_s: float
    shift_s: float
    max_work_s: float
    max_shift_s: float
    required_break_s: float
    break_elapsed_s: float
    break_required: bool
    needs_break: bool
    shift_exhausted: bool
    note: str


class RiderAlert(BaseModel):
    id: int
    kind: str
    severity: str
    message: str
    created_at: str | None


class RiderMe(BaseModel):
    rider: RiderRef
    work: WorkOut
    offer: TaskOut | None
    active: TaskOut | None
    recent: list[TaskOut]
    alerts: list[RiderAlert]
    offer_batch: list[TaskOut] = []  # Step 4: other drop(s) of the offered trip
    active_batch: list[TaskOut] = []  # Step 4: other drop(s) of the active trip


class AcceptOut(BaseModel):
    accepted: bool
    reasons: list[str]
    me: RiderMe


# ---------------- ops ----------------
class Metrics(BaseModel):
    active: int
    delivered: int
    cancelled: int
    avg_delivery_s: float | None
    delivered_by_first_eta: int
    delivered_with_first_eta: int
    delivered_by_first_eta_pct: float | None
    delivered_by_first_eta_note: str


class StoreLoad(BaseModel):
    store_id: str
    name: str
    new: int
    picking: int
    packed: int
    out: int


class OpsRider(BaseModel):
    id: str
    name: str
    status: str
    version: int
    idle_since: str | None
    work_s: float
    shift_s: float
    needs_break: bool
    assignment_status: str | None
    order_id: str | None


class OpsOverview(BaseModel):
    generated_at: str
    metrics: Metrics
    orders: list[OrderOut]
    waiting: list[OrderOut]
    late: list[OrderOut]
    store_load: list[StoreLoad]
    riders: list[OpsRider]
    rider_counts: dict[str, int]


class ProcessOut(BaseModel):
    process_id: str
    name: str
    pid: int
    started_at: str
    last_beat_at: str
    age_s: float
    healthy: bool
    info: dict


class GroupOut(BaseModel):
    name: str
    pending: int
    lag: int | None
    consumers: int


class StreamOut(BaseModel):
    stream: str
    length: int
    groups: list[GroupOut]


class AlertOut(BaseModel):
    id: int
    kind: str
    severity: str
    message: str
    entity_type: str | None
    entity_id: str | None
    rider_id: str | None
    created_at: str | None


class BreakerOut(BaseModel):
    process: str
    instance: str  # "dry" | "rain" (one breaker per OSRM instance per process)
    state: str
    calls_in_window: int
    failures_in_window: int
    failure_rate: float
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    sources: dict[str, int]
    last_error: str | None


class DevControlsOut(BaseModel):
    enabled: bool
    routing_fault: str
    travel_condition: str


class RoutingStatusOut(BaseModel):
    mode: str
    condition: str
    condition_version: int
    closure_version: int
    condition_label: str
    data_versions: dict[str, str]
    matrix_versions: dict[str, str] | None
    map_source_osm_timestamp: str | None


class OpsHealth(BaseModel):
    generated_at: str
    db_ok: bool
    redis_ok: bool
    processes: list[ProcessOut]
    streams: list[StreamOut]
    dlq: list[StreamOut]
    dead_letters: int
    outbox_unpublished: int
    breakers: list[BreakerOut]
    routing: RoutingStatusOut
    alerts: list[AlertOut]
    dev_controls: DevControlsOut


class MapPoint(BaseModel):
    id: str
    name: str = ""
    lat: float
    lng: float
    status: str = ""
    store_id: str = ""


class MapBounds(BaseModel):
    min_lat: float
    max_lat: float
    min_lng: float
    max_lng: float


class OpsMap(BaseModel):
    note: str
    bounds: MapBounds | None
    stores: list[MapPoint]
    riders: list[MapPoint]
    customers: list[MapPoint]
    orders: list[MapPoint]


class RoutingFaultIn(BaseModel):
    mode: Literal["none", "fail", "slow"]


class TravelConditionIn(BaseModel):
    """Routing preview only - not complete Rain Mode."""
    condition: Literal["DRY", "LIGHT", "HEAVY"]


class OkOut(BaseModel):
    ok: bool = True


class HealthOut(BaseModel):
    status: str
    checks: dict[str, str] = {}


# ---------------- road maps (Step 2) ----------------
class MapPointOut(BaseModel):
    id: str
    kind: Literal["store", "rider", "delivery"]
    lat: float
    lng: float
    label: str
    status: str | None = None
    name: str | None = None
    order_id: str | None = None


class MapRouteOut(BaseModel):
    id: str
    kind: Literal["to_store", "to_customer"]
    order_id: str
    available: bool
    source: str | None
    profile: str
    points: list[list[float]]  # [[lat, lng], ...]
    duration_s: float | None
    distance_m: float | None


class RoadMapOut(BaseModel):
    condition: str
    condition_version: int
    profile: str
    attribution: str
    note: str
    points: list[MapPointOut]
    routes: list[MapRouteOut]
    eta_at: str | None = None
    eta_label: str | None = None
    routes_truncated: bool = False


# ---------------- live replay (Step 3) ----------------
class SimClockOut(BaseModel):
    """The shared run clock (live replay). enabled=false outside live replay."""
    enabled: bool
    run_id: str | None = None
    state: str | None = None  # running | paused | resetting | finished
    speed: float | None = None
    sim_now: str | None = None
    wall_now: str | None = None
    scenario: str | None = None
    seed: int | None = None
    label: str = "simulated clock (live replay), not real time"


class SimControlIn(BaseModel):
    action: Literal["pause", "resume", "speed", "reset"]
    speed: Literal[1, 10, 60] | None = None
    confirm: str | None = Field(default=None, description="Type 'reset' to confirm a reset (destroys ONLY the live-replay data).")
    run_id: str | None = Field(default=None, description="The run this control is meant for; rejected if it is not current.")


class SimManualIn(BaseModel):
    kind: Literal["rider", "store"]
    id: str = Field(min_length=1, max_length=16)
    manual: bool


class SimRestockIn(BaseModel):
    restock_id: str = Field(min_length=1, max_length=40)
    store_id: str = Field(min_length=1, max_length=16)
    sku: str = Field(min_length=1, max_length=24)
    qty: int = Field(ge=0, le=100000)


class SimPositionOut(BaseModel):
    rider_id: str
    lat: float
    lng: float
    status: str
    leg: str | None = None
    order_id: str | None = None
    sim_at: str
    simulated: bool = True


class SimPositionsOut(BaseModel):
    run_id: str | None
    positions: list[SimPositionOut]
    note: str = "Simulated positions along planned road routes (live replay). Not GPS."


class SimKpisOut(BaseModel):
    attempts: int
    confirmed: int
    delivered: int
    active: int
    refused_stock: int
    refused_capacity: int
    cancelled: int
    service_window_s: float
    on_time: int
    on_time_share: float | None
    window_breaches: int  # delivered later than the window + open orders already older than it
    avg_delivery_s: float | None
    riders_by_status: dict[str, int]
    safety_violations: int


class SimStatusOut(BaseModel):
    clock: SimClockOut
    tape: dict
    driver: dict
    kpis: SimKpisOut | None
    manual: dict[str, list[str]]
    stores: list[str]


class ExplanationOut(BaseModel):
    order_id: str
    created_at: str | None
    assignment_id: str | None
    explanation: dict
