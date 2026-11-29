"""Order, assignment, picking and rider state machines. Pure Python."""
from __future__ import annotations

from enum import StrEnum

from app.domain.errors import InvalidTransition


class OrderStatus(StrEnum):
    HELD = "HELD"  # Step 6 two-step checkout: items reserved, waiting for the customer to confirm (v2 only)
    CONFIRMED = "CONFIRMED"
    PICKING = "PICKING"
    PACKED = "PACKED"
    PICKED_UP = "PICKED_UP"
    DELIVERED = "DELIVERED"
    CANCELLED = "CANCELLED"


class AssignmentStatus(StrEnum):
    OFFERED = "OFFERED"
    ACCEPTED = "ACCEPTED"
    AT_STORE = "AT_STORE"
    COLLECTED = "COLLECTED"
    COMPLETED = "COMPLETED"
    DECLINED = "DECLINED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class RiderStatus(StrEnum):
    OFF_DUTY = "OFF_DUTY"
    IDLE = "IDLE"
    BUSY = "BUSY"
    ON_BREAK = "ON_BREAK"
    RETURNING = "RETURNING"  # Step 3 baseline: riding back to the nearest store after a delivery (not eligible)


class PickingStatus(StrEnum):
    NEW = "NEW"
    PICKING = "PICKING"
    PACKED = "PACKED"
    CANCELLED = "CANCELLED"


ORDER_TRANSITIONS: dict[OrderStatus, frozenset[OrderStatus]] = {
    OrderStatus.HELD: frozenset({OrderStatus.CONFIRMED, OrderStatus.CANCELLED}),
    OrderStatus.CONFIRMED: frozenset({OrderStatus.PICKING, OrderStatus.CANCELLED}),
    # Step 6 recovery (v2): an order moved to another store before collection is picked again there
    OrderStatus.PICKING: frozenset({OrderStatus.PACKED, OrderStatus.CANCELLED, OrderStatus.CONFIRMED}),
    OrderStatus.PACKED: frozenset({OrderStatus.PICKED_UP, OrderStatus.CANCELLED, OrderStatus.CONFIRMED}),
    OrderStatus.PICKED_UP: frozenset({OrderStatus.DELIVERED}),
    OrderStatus.DELIVERED: frozenset(),
    OrderStatus.CANCELLED: frozenset(),
}

ASSIGNMENT_TRANSITIONS: dict[AssignmentStatus, frozenset[AssignmentStatus]] = {
    AssignmentStatus.OFFERED: frozenset(
        {AssignmentStatus.ACCEPTED, AssignmentStatus.DECLINED, AssignmentStatus.EXPIRED, AssignmentStatus.CANCELLED}
    ),
    AssignmentStatus.ACCEPTED: frozenset({AssignmentStatus.AT_STORE, AssignmentStatus.CANCELLED}),
    AssignmentStatus.AT_STORE: frozenset({AssignmentStatus.COLLECTED, AssignmentStatus.CANCELLED}),
    AssignmentStatus.COLLECTED: frozenset({AssignmentStatus.COMPLETED}),
    AssignmentStatus.COMPLETED: frozenset(),
    AssignmentStatus.DECLINED: frozenset(),
    AssignmentStatus.EXPIRED: frozenset(),
    AssignmentStatus.CANCELLED: frozenset(),
}

RIDER_TRANSITIONS: dict[RiderStatus, frozenset[RiderStatus]] = {
    RiderStatus.OFF_DUTY: frozenset({RiderStatus.IDLE}),
    # Step 5 live standby: an idle rider who ACCEPTS a suggestion rides to another store like a returning rider
    RiderStatus.IDLE: frozenset({RiderStatus.OFF_DUTY, RiderStatus.BUSY, RiderStatus.ON_BREAK, RiderStatus.RETURNING}),
    # Step 6 (ruleset v2 only; v1 never makes these changes): a rider who STOPS mid-order goes off duty; a rider
    # holding at shelter takes the required break there and then carries on with the same trip.
    RiderStatus.BUSY: frozenset({RiderStatus.IDLE, RiderStatus.RETURNING, RiderStatus.OFF_DUTY, RiderStatus.ON_BREAK}),
    RiderStatus.ON_BREAK: frozenset({RiderStatus.IDLE, RiderStatus.OFF_DUTY, RiderStatus.BUSY, RiderStatus.RETURNING}),
    RiderStatus.RETURNING: frozenset({RiderStatus.IDLE, RiderStatus.OFF_DUTY, RiderStatus.ON_BREAK}),
}

PICKING_TRANSITIONS: dict[PickingStatus, frozenset[PickingStatus]] = {
    PickingStatus.NEW: frozenset({PickingStatus.PICKING, PickingStatus.CANCELLED}),
    PickingStatus.PICKING: frozenset({PickingStatus.PACKED, PickingStatus.CANCELLED}),
    PickingStatus.PACKED: frozenset({PickingStatus.CANCELLED}),
    PickingStatus.CANCELLED: frozenset(),
}

ACTIVE_ASSIGNMENT_STATUSES = frozenset(
    {AssignmentStatus.OFFERED, AssignmentStatus.ACCEPTED, AssignmentStatus.AT_STORE, AssignmentStatus.COLLECTED}
)
ACCEPTED_TRIP_STATUSES = frozenset({AssignmentStatus.ACCEPTED, AssignmentStatus.AT_STORE, AssignmentStatus.COLLECTED})
CANCELLABLE_ORDER_STATUSES = frozenset({OrderStatus.CONFIRMED, OrderStatus.PICKING, OrderStatus.PACKED})
DISPATCHABLE_ORDER_STATUSES = CANCELLABLE_ORDER_STATUSES
OPEN_ORDER_STATUSES = frozenset(
    {OrderStatus.CONFIRMED, OrderStatus.PICKING, OrderStatus.PACKED, OrderStatus.PICKED_UP}
)


def _check(kind: str, table: dict, current: str, target: str) -> None:
    cur, tgt = type(next(iter(table)))(current), type(next(iter(table)))(target)
    if tgt not in table[cur]:
        raise InvalidTransition(kind, cur.value, tgt.value)


def order_transition(current: str, target: str) -> OrderStatus:
    _check("order", ORDER_TRANSITIONS, current, target)
    return OrderStatus(target)


def assignment_transition(current: str, target: str) -> AssignmentStatus:
    _check("assignment", ASSIGNMENT_TRANSITIONS, current, target)
    return AssignmentStatus(target)


def rider_transition(current: str, target: str) -> RiderStatus:
    _check("rider", RIDER_TRANSITIONS, current, target)
    return RiderStatus(target)


def picking_transition(current: str, target: str) -> PickingStatus:
    _check("picking", PICKING_TRANSITIONS, current, target)
    return PickingStatus(target)


def can_collect(order_status: str, assignment_status: str) -> tuple[bool, str]:
    """Collection requires order PACKED and assignment AT_STORE."""
    if assignment_status != AssignmentStatus.AT_STORE:
        return False, "Mark arrival at the store first."
    if order_status != OrderStatus.PACKED:
        return False, "The store has not packed this order yet."
    return True, ""
