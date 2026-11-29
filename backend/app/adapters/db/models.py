"""SQLAlchemy models. PostgreSQL is the source of truth."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.adapters.clock import current_run_id

TS = DateTime(timezone=True)


def run_col(index: bool = False):
    """run_id stamped on every record: the shared run clock's run in live replay, settings.run_id otherwise."""
    return mapped_column(String(80), default=current_run_id, server_default=text("'live'"), index=index)
ACTIVE_ASSIGNMENT_SQL = "status IN ('OFFERED','ACCEPTED','AT_STORE','COLLECTED')"


class Base(DeclarativeBase):
    pass


class Store(Base):
    __tablename__ = "stores"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    orig_lat: Mapped[float | None] = mapped_column(Float)  # before road snap (Step 2)
    orig_lng: Mapped[float | None] = mapped_column(Float)
    version: Mapped[int] = mapped_column(Integer, default=1)


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    area: Mapped[str] = mapped_column(String(120))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    orig_lat: Mapped[float | None] = mapped_column(Float)  # before road snap (Step 2)
    orig_lng: Mapped[float | None] = mapped_column(Float)


class Product(Base):
    __tablename__ = "products"
    sku: Mapped[str] = mapped_column(String(24), primary_key=True)
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(60), index=True)
    unit: Mapped[str] = mapped_column(String(40))
    price_paise: Mapped[int] = mapped_column(Integer)


class Inventory(Base):
    __tablename__ = "inventory"
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), primary_key=True)
    sku: Mapped[str] = mapped_column(ForeignKey("products.sku"), primary_key=True)
    on_hand: Mapped[int] = mapped_column(Integer)
    reserved: Mapped[int] = mapped_column(Integer, default=0)
    version: Mapped[int] = mapped_column(Integer, default=1)
    __table_args__ = (
        CheckConstraint("on_hand >= 0", name="ck_inventory_on_hand"),
        CheckConstraint("reserved >= 0", name="ck_inventory_reserved"),
        CheckConstraint("reserved <= on_hand", name="ck_inventory_reserved_le_on_hand"),
    )


class Order(Base):
    __tablename__ = "orders"
    run_id: Mapped[str] = run_col(index=True)
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    delivery_lat: Mapped[float] = mapped_column(Float)
    delivery_lng: Mapped[float] = mapped_column(Float)
    delivery_label: Mapped[str] = mapped_column(String(160))
    total_paise: Mapped[int] = mapped_column(Integer)
    missing_item_mode: Mapped[str] = mapped_column(String(16))
    missing_item_backup: Mapped[str | None] = mapped_column(String(16))
    route_to_customer_s: Mapped[float | None] = mapped_column(Float)
    route_to_customer_km: Mapped[float | None] = mapped_column(Float)
    first_eta_at: Mapped[datetime | None] = mapped_column(TS)
    first_eta_label: Mapped[str] = mapped_column(String(16), default="estimate")
    eta_at: Mapped[datetime | None] = mapped_column(TS)
    eta_label: Mapped[str] = mapped_column(String(16), default="estimate")
    dispatch_waiting_since: Mapped[datetime | None] = mapped_column(TS)
    dispatch_wait_reason: Mapped[str | None] = mapped_column(String(48))
    dispatch_requested_at: Mapped[datetime | None] = mapped_column(TS)
    late_notified_at: Mapped[datetime | None] = mapped_column(TS)
    created_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)
    picking_started_at: Mapped[datetime | None] = mapped_column(TS)
    packed_at: Mapped[datetime | None] = mapped_column(TS)
    rider_assigned_at: Mapped[datetime | None] = mapped_column(TS)
    picked_up_at: Mapped[datetime | None] = mapped_column(TS)
    delivered_at: Mapped[datetime | None] = mapped_column(TS)
    cancelled_at: Mapped[datetime | None] = mapped_column(TS)
    cancel_reason: Mapped[str | None] = mapped_column(String(120))
    trace_id: Mapped[str] = mapped_column(String(64))
    # Step 2: road routing. BASE road values (not condition-adjusted) for both profiles, store -> customer.
    delivery_point_id: Mapped[str | None] = mapped_column(String(16))
    base_to_customer_dry_s: Mapped[float | None] = mapped_column(Float)
    base_to_customer_rain_s: Mapped[float | None] = mapped_column(Float)
    dist_to_customer_dry_m: Mapped[float | None] = mapped_column(Float)
    dist_to_customer_rain_m: Mapped[float | None] = mapped_column(Float)
    routing_info: Mapped[dict] = mapped_column(JSONB, default=dict)  # per profile: source, data_version
    eta_info: Mapped[dict] = mapped_column(JSONB, default=dict)  # condition, versions, source, factor of current ETA
    first_eta_info: Mapped[dict | None] = mapped_column(JSONB)  # same, frozen with the first ETA
    # Step 5: customer ETA (display only; capacity and dispatch keep using the formula ETA above)
    customer_eta_at: Mapped[datetime | None] = mapped_column(TS)
    customer_eta_info: Mapped[dict | None] = mapped_column(JSONB)
    # Step 6: two-step checkout hold, stock-out recovery, split / duplicate shipments
    hold_expires_at: Mapped[datetime | None] = mapped_column(TS)
    recovery_status: Mapped[str | None] = mapped_column(String(16))
    substituted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    partial: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    parent_order_id: Mapped[uuid.UUID | None] = mapped_column()
    items: Mapped[list["OrderItem"]] = relationship(
        back_populates="order", order_by="OrderItem.sku", lazy="selectin"
    )


class OrderItem(Base):
    __tablename__ = "order_items"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    sku: Mapped[str] = mapped_column(ForeignKey("products.sku"))
    name: Mapped[str] = mapped_column(String(160))
    qty: Mapped[int] = mapped_column(Integer)
    price_paise: Mapped[int] = mapped_column(Integer)
    substitute_sku: Mapped[str | None] = mapped_column(ForeignKey("products.sku"))
    picked: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    order: Mapped[Order] = relationship(back_populates="items")
    __table_args__ = (
        UniqueConstraint("order_id", "sku", name="uq_order_items_order_sku"),
        CheckConstraint("qty > 0", name="ck_order_items_qty"),
    )


class Reservation(Base):
    __tablename__ = "reservations"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    sku: Mapped[str] = mapped_column(ForeignKey("products.sku"))
    qty: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16))  # ACTIVE | CONSUMED | RELEASED
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)
    # Step 6: one ACTIVE row per (order, store, sku) - an order moved to another store holds the new store's rows
    # BEFORE the old ones are released
    __table_args__ = (Index("uq_reservations_active_order_store_sku", "order_id", "store_id", "sku", unique=True,
                            postgresql_where=text("status = 'ACTIVE'")),)


class PickingTask(Base):
    __tablename__ = "picking_tasks"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), unique=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS)
    started_at: Mapped[datetime | None] = mapped_column(TS)
    packed_at: Mapped[datetime | None] = mapped_column(TS)


class Rider(Base):
    __tablename__ = "riders"
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    lat: Mapped[float] = mapped_column(Float)
    lng: Mapped[float] = mapped_column(Float)
    orig_lat: Mapped[float | None] = mapped_column(Float)  # before road snap (Step 2)
    orig_lng: Mapped[float | None] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(16), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    idle_since: Mapped[datetime | None] = mapped_column(TS)
    shift_date: Mapped[date | None] = mapped_column(Date)
    shift_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    work_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    segment_started_at: Mapped[datetime | None] = mapped_column(TS)
    break_required: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime | None] = mapped_column(TS)
    # Step 2: the rider's saved / last-known point (a known road point id). Not live GPS.
    point_id: Mapped[str | None] = mapped_column(String(16))
    # Step 3: returning to a store after delivery (status RETURNING)
    return_store_id: Mapped[str | None] = mapped_column(String(16))
    return_eta_at: Mapped[datetime | None] = mapped_column(TS)
    shift_end_at: Mapped[datetime | None] = mapped_column(TS)  # scheduled shift end (live replay rosters)
    shift_start_at: Mapped[datetime | None] = mapped_column(TS)  # scheduled shift start (live replay rosters)
    planned_break_after_s: Mapped[float | None] = mapped_column(Float)  # staggered break plan (shared break policy)
    paused_until: Mapped[datetime | None] = mapped_column(TS)  # Step 6: rider pause (rain), no penalty
    stopped_at: Mapped[datetime | None] = mapped_column(TS)  # Step 6: rider stopped mid-shift: no new work


class Assignment(Base):
    __tablename__ = "assignments"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    rider_id: Mapped[str] = mapped_column(ForeignKey("riders.id"), index=True)
    status: Mapped[str] = mapped_column(String(16))
    version: Mapped[int] = mapped_column(Integer, default=1)
    policy: Mapped[str] = mapped_column(String(40))
    plan_distance_km: Mapped[float] = mapped_column(Float)
    plan_to_store_s: Mapped[float] = mapped_column(Float)
    plan_wait_s: Mapped[float] = mapped_column(Float)
    plan_to_customer_s: Mapped[float] = mapped_column(Float)
    plan_handover_s: Mapped[float] = mapped_column(Float)
    plan_cautious_s: Mapped[float] = mapped_column(Float)
    route_label: Mapped[str] = mapped_column(String(60))
    offered_at: Mapped[datetime] = mapped_column(TS)
    expires_at: Mapped[datetime] = mapped_column(TS)
    accepted_at: Mapped[datetime | None] = mapped_column(TS)
    at_store_at: Mapped[datetime | None] = mapped_column(TS)
    collected_at: Mapped[datetime | None] = mapped_column(TS)
    completed_at: Mapped[datetime | None] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    end_reason: Mapped[str | None] = mapped_column(String(60))
    # Step 2: base road values for both profiles (rider point -> store); store -> customer is on the order
    base_to_store_dry_s: Mapped[float | None] = mapped_column(Float)
    base_to_store_rain_s: Mapped[float | None] = mapped_column(Float)
    dist_to_store_dry_m: Mapped[float | None] = mapped_column(Float)
    dist_to_store_rain_m: Mapped[float | None] = mapped_column(Float)
    rider_point_id: Mapped[str | None] = mapped_column(String(16))
    condition: Mapped[str | None] = mapped_column(String(8))
    condition_version: Mapped[int | None] = mapped_column(Integer)
    routing_info: Mapped[dict] = mapped_column(JSONB, default=dict)
    trip_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("trips.id"), index=True)  # Step 4 (1-2 orders)
    __table_args__ = (
        Index("uq_assignments_active_rider", "rider_id", unique=True,
              postgresql_where=text(ACTIVE_ASSIGNMENT_SQL + " AND trip_id IS NULL")),
        Index("uq_assignments_active_order", "order_id", unique=True, postgresql_where=text(ACTIVE_ASSIGNMENT_SQL)),
    )


class Trip(Base):
    """Step 4: one rider trip with 1-2 orders from one store. One ACTIVE trip per rider."""
    __tablename__ = "trips"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    rider_id: Mapped[str] = mapped_column(ForeignKey("riders.id"))
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    status: Mapped[str] = mapped_column(String(12))  # ACTIVE | ENDED
    order_count: Mapped[int] = mapped_column(Integer)
    sequence: Mapped[list] = mapped_column(JSONB, default=list)  # order ids in drop order
    plan: Mapped[dict] = mapped_column(JSONB, default=dict)  # TripPlan fields for the Safety Guard re-check
    created_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (
        Index("uq_trips_active_rider", "rider_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
        CheckConstraint("order_count BETWEEN 1 AND 2", name="ck_trips_order_count"),
    )


class DecisionExplanation(Base):
    __tablename__ = "decision_explanations"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    assignment_id: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(TS)
    explanation: Mapped[dict] = mapped_column(JSONB)


class Forecast(Base):
    """Step 5: one demand forecast (per store expected pickups, need, gap, rush / stock warnings, top cells)."""
    __tablename__ = "forecasts"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(TS, index=True)
    model: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(JSONB)


class StandbyAdvice(Base):
    """Step 5: a SUGGESTION for an idle rider to wait at another store. Never an order; declining has no penalty."""
    __tablename__ = "standby_advice"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    rider_id: Mapped[str] = mapped_column(ForeignKey("riders.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    status: Mapped[str] = mapped_column(String(12))  # SUGGESTED | ACCEPTED | DECLINED | EXPIRED | REPLACED
    travel_s: Mapped[float] = mapped_column(Float)
    distance_m: Mapped[float] = mapped_column(Float)
    message: Mapped[str] = mapped_column(String(300))
    reason: Mapped[dict] = mapped_column(JSONB)
    forecast_id: Mapped[int | None] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS)
    decided_at: Mapped[datetime | None] = mapped_column(TS)


class Outbox(Base):
    __tablename__ = "outbox"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stream: Mapped[str] = mapped_column(String(64))
    event_id: Mapped[uuid.UUID] = mapped_column(unique=True)
    event: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(TS)
    published_at: Mapped[datetime | None] = mapped_column(TS)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    __table_args__ = (
        Index("ix_outbox_unpublished", "id", postgresql_where=text("published_at IS NULL")),
    )


class ProcessedEvent(Base):
    __tablename__ = "processed_events"
    consumer_group: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(TS)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    principal: Mapped[str] = mapped_column(String(80), primary_key=True)
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(TS)


class DeadLetter(Base):
    __tablename__ = "dead_letters"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    stream: Mapped[str] = mapped_column(String(64))
    consumer_group: Mapped[str] = mapped_column(String(64))
    event_id: Mapped[str] = mapped_column(String(64))
    message_id: Mapped[str] = mapped_column(String(40))
    deliveries: Mapped[int] = mapped_column(Integer)
    event: Mapped[dict] = mapped_column(JSONB)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS)
    __table_args__ = (UniqueConstraint("stream", "consumer_group", "event_id", name="uq_dead_letters_event"),)


class Alert(Base):
    __tablename__ = "alerts"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(48), index=True)
    severity: Mapped[str] = mapped_column(String(16))  # info | warning | critical
    message: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    rider_id: Mapped[str | None] = mapped_column(String(16))
    dedupe_key: Mapped[str | None] = mapped_column(String(160), unique=True)
    created_at: Mapped[datetime] = mapped_column(TS)
    resolved_at: Mapped[datetime | None] = mapped_column(TS)


class SafetyViolation(Base):
    __tablename__ = "safety_violations"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    rider_id: Mapped[str] = mapped_column(ForeignKey("riders.id"), index=True)
    assignment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("assignments.id"))
    kind: Mapped[str] = mapped_column(String(48))
    detail: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(TS)
    __table_args__ = (UniqueConstraint("assignment_id", "kind", name="uq_safety_violations_assignment_kind"),)


class RouteCache(Base):
    __tablename__ = "route_cache"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    distance_km: Mapped[float] = mapped_column(Float)
    duration_s: Mapped[float] = mapped_column(Float)
    provider: Mapped[str] = mapped_column(String(40))
    label: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(TS)


class RouteShapeCache(Base):
    """Exact cached road geometry for display: same profile, data version, closure version and points."""
    __tablename__ = "route_shapes"
    key: Mapped[str] = mapped_column(String(240), primary_key=True)
    profile: Mapped[str] = mapped_column(String(8))
    data_version: Mapped[str] = mapped_column(String(80))
    closure_version: Mapped[int] = mapped_column(Integer)
    coords: Mapped[list] = mapped_column(JSONB)  # [[lat, lng], ...]
    duration_s: Mapped[float] = mapped_column(Float)
    distance_m: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(TS)


class TravelCondition(Base):
    """The one shared travel condition (routing preview). Row id is always 1. closure_version stays 0 in Step 2."""
    __tablename__ = "travel_conditions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    condition: Mapped[str] = mapped_column(String(8))
    version: Mapped[int] = mapped_column(Integer)
    closure_version: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(TS)
    updated_by: Mapped[str] = mapped_column(String(80))
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_travel_conditions_single_row"),
        CheckConstraint("condition IN ('DRY','LIGHT','HEAVY')", name="ck_travel_conditions_condition"),
        CheckConstraint("closure_version >= 0", name="ck_travel_conditions_closure_ge0"),
    )


class RunClock(Base):
    """Live replay (Step 3): ONE shared simulated clock for every process. Row id is always 1.
    now = anchor_sim + (wall_now - anchor_wall) * speed while running; frozen at anchor_sim while paused."""
    __tablename__ = "run_clock"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(12))  # running | paused | finished
    speed: Mapped[float] = mapped_column(Float)
    anchor_sim: Mapped[datetime] = mapped_column(TS)
    anchor_wall: Mapped[datetime] = mapped_column(TS)
    scenario: Mapped[str] = mapped_column(String(16))
    seed: Mapped[int] = mapped_column(Integer)
    version: Mapped[int] = mapped_column(Integer, default=1)
    info: Mapped[dict] = mapped_column(JSONB, default=dict)
    __table_args__ = (CheckConstraint("id = 1", name="ck_run_clock_single_row"),)


class ProcessHeartbeat(Base):
    __tablename__ = "process_heartbeats"
    process_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    pid: Mapped[int] = mapped_column(Integer)
    started_at: Mapped[datetime] = mapped_column(TS)
    last_beat_at: Mapped[datetime] = mapped_column(TS)
    info: Mapped[dict] = mapped_column(JSONB, default=dict)


class DevControl(Base):
    __tablename__ = "dev_controls"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(TS)


class AuditLog(Base):
    __tablename__ = "audit_log"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(TS, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    action: Mapped[str] = mapped_column(String(60))
    entity_type: Mapped[str] = mapped_column(String(32))
    entity_id: Mapped[str] = mapped_column(String(64), index=True)
    detail: Mapped[dict] = mapped_column(JSONB, default=dict)
    trace_id: Mapped[str | None] = mapped_column(String(64))


# ---------------------------------------------------------------------------- Step 6 (ruleset v2)
class RainState(Base):
    """The one rain level in force (row 1). Weather readings arrive in weather_readings; the conditions worker applies
    domain.rain and keeps travel_conditions in step (SEVERE uses HEAVY travel; no new trips)."""
    __tablename__ = "rain_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    level: Mapped[str] = mapped_column(String(8), default="DRY")
    measured_level: Mapped[str] = mapped_column(String(8), default="DRY")
    since_at: Mapped[datetime | None] = mapped_column(TS)
    below_since_at: Mapped[datetime | None] = mapped_column(TS)
    last_reading_at: Mapped[datetime | None] = mapped_column(TS)
    last_mm: Mapped[float | None] = mapped_column(Float)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    prepare: Mapped[bool] = mapped_column(Boolean, default=False)
    version: Mapped[int] = mapped_column(Integer, default=1)
    reasons: Mapped[list] = mapped_column(JSONB, default=list)
    updated_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (CheckConstraint("id = 1", name="ck_rain_state_single_row"),
                      CheckConstraint("level IN ('DRY','LIGHT','HEAVY','SEVERE')", name="ck_rain_state_level"))


class WeatherReading(Base):
    __tablename__ = "weather_readings"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(TS, index=True)
    mm: Mapped[float | None] = mapped_column(Float)
    prob_heavy_30: Mapped[float | None] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(40))


class RoadClosure(Base):
    __tablename__ = "road_closures"
    section_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(12), default="OPEN")  # OPEN | REPORTED | CLOSED | CLEAR_SEEN
    flooded: Mapped[bool] = mapped_column(Boolean, default=False)
    reported_at: Mapped[datetime | None] = mapped_column(TS)
    reported_by: Mapped[str | None] = mapped_column(String(40))
    checked_at: Mapped[datetime | None] = mapped_column(TS)
    clear_seen_at: Mapped[datetime | None] = mapped_column(TS)
    reopened_at: Mapped[datetime | None] = mapped_column(TS)
    version: Mapped[int] = mapped_column(Integer, default=1)


class ShortageState(Base):
    __tablename__ = "shortage_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    level: Mapped[str] = mapped_column(String(10), default="NORMAL")
    since_at: Mapped[datetime | None] = mapped_column(TS)
    clear_since_at: Mapped[datetime | None] = mapped_column(TS)
    version: Mapped[int] = mapped_column(Integer, default=1)
    reasons: Mapped[list] = mapped_column(JSONB, default=list)
    ratio: Mapped[float | None] = mapped_column(Float)
    load: Mapped[float | None] = mapped_column(Float)
    critical_stores: Mapped[list] = mapped_column(JSONB, default=list)
    updated_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (CheckConstraint("id = 1", name="ck_shortage_state_single_row"),)


class RecoveryCase(Base):
    __tablename__ = "recovery_cases"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    status: Mapped[str] = mapped_column(String(12))  # ASKED | RESOLVED
    missing: Mapped[dict] = mapped_column(JSONB)
    plan: Mapped[dict] = mapped_column(JSONB)
    options: Mapped[list] = mapped_column(JSONB, default=list)
    default_choice: Mapped[str | None] = mapped_column(String(16))
    deadline_at: Mapped[datetime | None] = mapped_column(TS)
    decided_at: Mapped[datetime | None] = mapped_column(TS)
    decision: Mapped[str | None] = mapped_column(String(16))
    consent: Mapped[str | None] = mapped_column(String(24))
    replies: Mapped[list] = mapped_column(JSONB, default=list)
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(TS)


class Shipment(Base):
    __tablename__ = "shipments"
    run_id: Mapped[str] = run_col()
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    order_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("orders.id"), index=True)
    child_order_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("orders.id"))
    store_id: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    kind: Mapped[str] = mapped_column(String(12))  # split | duplicate
    status: Mapped[str] = mapped_column(String(12))
    lines: Mapped[dict] = mapped_column(JSONB)
    consent: Mapped[str] = mapped_column(String(24))
    operator_approved: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS)
    delivered_at: Mapped[datetime | None] = mapped_column(TS)


class StockTransfer(Base):
    __tablename__ = "stock_transfers"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sku: Mapped[str] = mapped_column(ForeignKey("products.sku"))
    from_store: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    to_store: Mapped[str] = mapped_column(ForeignKey("stores.id"))
    qty: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(12))
    version: Mapped[int] = mapped_column(Integer, default=1)
    reasons: Mapped[list] = mapped_column(JSONB, default=list)
    cost_inr: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(TS)
    approved_at: Mapped[datetime | None] = mapped_column(TS)
    dispatched_at: Mapped[datetime | None] = mapped_column(TS)
    received_at: Mapped[datetime | None] = mapped_column(TS)
    cancelled_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (CheckConstraint("qty > 0", name="ck_stock_transfers_qty"),
                      CheckConstraint("from_store <> to_store", name="ck_stock_transfers_stores"))


class JudgeAction(Base):
    """A judge test button press (live simulation runs only). Never touches benchmark tapes or results."""
    __tablename__ = "judge_actions"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(TS)
    kind: Mapped[str] = mapped_column(String(24))
    params: Mapped[dict] = mapped_column(JSONB)
    actor: Mapped[str] = mapped_column(String(60))
    applied: Mapped[bool] = mapped_column(Boolean, default=False)


class Step6Decision(Base):
    """'Why this decision?' for rain, shortage, closure, recovery and transfer choices; also the response timeline
    (detected_at -> at = level or plan changed; effect = what it did to orders)."""
    __tablename__ = "step6_decisions"
    run_id: Mapped[str] = run_col()
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(TS, index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)
    entity_type: Mapped[str | None] = mapped_column(String(24))
    entity_id: Mapped[str | None] = mapped_column(String(64), index=True)
    summary: Mapped[str] = mapped_column(String(300))
    why: Mapped[dict] = mapped_column(JSONB)
    effect: Mapped[dict] = mapped_column(JSONB, default=dict)
    detected_at: Mapped[datetime | None] = mapped_column(TS)


class DispatcherLease(Base):
    """Step 7: ONE active dispatcher. A new holder always gets a larger token; every dispatcher write re-checks
    holder + token + expiry inside its own transaction (services/fencing.py), so a paused old leader cannot write."""
    __tablename__ = "dispatcher_lease"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    holder: Mapped[str | None] = mapped_column(String(80))
    token: Mapped[int] = mapped_column(BigInteger, default=0)
    expires_at: Mapped[datetime | None] = mapped_column(TS)
    renewed_at: Mapped[datetime | None] = mapped_column(TS)
    __table_args__ = (CheckConstraint("id = 1", name="ck_dispatcher_lease_single_row"),)
