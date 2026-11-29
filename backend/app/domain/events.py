"""Stream names and event types (plain strings, no infrastructure)."""
from __future__ import annotations

ORDERS = "orders.events"
PICKING = "picking.tasks"
DISPATCH = "dispatch.requests"
ASSIGNMENTS = "assignments.events"
INVENTORY = "inventory.events"
ALERTS = "alerts.events"
# reserved for later steps
RIDER_TELEMETRY = "rider.telemetry"
WORLD = "world.events"
FORECAST = "forecast.events"  # Step 5: demand forecasts (store need, rush and stock warnings)
POSITIONING = "positioning.events"  # Step 5: rider standby suggestions

ALL_STREAMS = (ORDERS, PICKING, DISPATCH, ASSIGNMENTS, INVENTORY, ALERTS, WORLD)
LIVE_STREAMS = (ORDERS, ASSIGNMENTS, INVENTORY, ALERTS, WORLD, FORECAST, POSITIONING)


def dlq(stream: str) -> str:
    return f"{stream}.dlq"


# consumer groups
STORE_GROUP = "store-worker"
DISPATCH_GROUP = "dispatch-worker"
