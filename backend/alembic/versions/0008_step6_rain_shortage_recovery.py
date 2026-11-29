"""Step 6 (ruleset v2): rain level, weather readings, road closures, shortage level, two-step checkout holds,
stock-out recovery cases, shipments (split / duplicate), stock transfers, judge test actions and decision records.
Reversible; no data is lost (new columns are nullable or defaulted; the reservation uniqueness rule is widened from
one row per (order, sku) to one ACTIVE row per (order, store, sku), which every existing row already satisfies).

Revision ID: 0008
Revises: 0007
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

J = postgresql.JSONB(astext_type=sa.Text())
TS = sa.DateTime(timezone=True)


def _run():
    return sa.Column("run_id", sa.String(80), nullable=False, server_default="live")


def upgrade() -> None:
    op.create_table(
        "rain_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("level", sa.String(8), nullable=False, server_default="DRY"),
        sa.Column("measured_level", sa.String(8), nullable=False, server_default="DRY"),
        sa.Column("since_at", TS, nullable=True),
        sa.Column("below_since_at", TS, nullable=True),
        sa.Column("last_reading_at", TS, nullable=True),
        sa.Column("last_mm", sa.Float(), nullable=True),
        sa.Column("stale", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("prepare", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("reasons", J, nullable=False, server_default="[]"),
        sa.Column("updated_at", TS, nullable=True),
        sa.CheckConstraint("id = 1", name="ck_rain_state_single_row"),
        sa.CheckConstraint("level IN ('DRY','LIGHT','HEAVY','SEVERE')", name="ck_rain_state_level"),
    )
    op.create_table(
        "weather_readings",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _run(),
        sa.Column("at", TS, nullable=False, index=True),
        sa.Column("mm", sa.Float(), nullable=True),
        sa.Column("prob_heavy_30", sa.Float(), nullable=True),
        sa.Column("source", sa.String(40), nullable=False),
    )
    op.create_table(
        "road_closures",
        sa.Column("section_id", sa.String(8), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="OPEN"),  # OPEN | REPORTED | CLOSED | CLEAR_SEEN
        sa.Column("flooded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reported_at", TS, nullable=True),
        sa.Column("reported_by", sa.String(40), nullable=True),
        sa.Column("checked_at", TS, nullable=True),
        sa.Column("clear_seen_at", TS, nullable=True),
        sa.Column("reopened_at", TS, nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_table(
        "shortage_state",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("level", sa.String(10), nullable=False, server_default="NORMAL"),
        sa.Column("since_at", TS, nullable=True),
        sa.Column("clear_since_at", TS, nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("reasons", J, nullable=False, server_default="[]"),
        sa.Column("ratio", sa.Float(), nullable=True),
        sa.Column("load", sa.Float(), nullable=True),
        sa.Column("critical_stores", J, nullable=False, server_default="[]"),
        sa.Column("updated_at", TS, nullable=True),
        sa.CheckConstraint("id = 1", name="ck_shortage_state_single_row"),
    )
    op.create_table(
        "recovery_cases",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _run(),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id"), nullable=False, index=True),
        sa.Column("store_id", sa.String(16), sa.ForeignKey("stores.id"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),  # ASKED | RESOLVED
        sa.Column("missing", J, nullable=False),
        sa.Column("plan", J, nullable=False),
        sa.Column("options", J, nullable=False, server_default="[]"),
        sa.Column("default_choice", sa.String(16), nullable=True),
        sa.Column("deadline_at", TS, nullable=True),
        sa.Column("decided_at", TS, nullable=True),
        sa.Column("decision", sa.String(16), nullable=True),
        sa.Column("consent", sa.String(24), nullable=True),
        sa.Column("replies", J, nullable=False, server_default="[]"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_table(
        "shipments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        _run(),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id"), nullable=False, index=True),
        sa.Column("child_order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id"), nullable=True),
        sa.Column("store_id", sa.String(16), sa.ForeignKey("stores.id"), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),  # split | duplicate
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("lines", J, nullable=False),
        sa.Column("consent", sa.String(24), nullable=False),
        sa.Column("operator_approved", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("delivered_at", TS, nullable=True),
    )
    op.create_table(
        "stock_transfers",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _run(),
        sa.Column("sku", sa.String(24), sa.ForeignKey("products.sku"), nullable=False),
        sa.Column("from_store", sa.String(16), sa.ForeignKey("stores.id"), nullable=False),
        sa.Column("to_store", sa.String(16), sa.ForeignKey("stores.id"), nullable=False),
        sa.Column("qty", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("reasons", J, nullable=False, server_default="[]"),
        sa.Column("cost_inr", sa.Float(), nullable=False, server_default="0"),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("approved_at", TS, nullable=True),
        sa.Column("dispatched_at", TS, nullable=True),
        sa.Column("received_at", TS, nullable=True),
        sa.Column("cancelled_at", TS, nullable=True),
        sa.CheckConstraint("qty > 0", name="ck_stock_transfers_qty"),
        sa.CheckConstraint("from_store <> to_store", name="ck_stock_transfers_stores"),
    )
    op.create_table(
        "judge_actions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _run(),
        sa.Column("at", TS, nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("params", J, nullable=False),
        sa.Column("actor", sa.String(60), nullable=False),
        sa.Column("applied", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_table(
        "step6_decisions",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        _run(),
        sa.Column("at", TS, nullable=False, index=True),
        sa.Column("kind", sa.String(16), nullable=False, index=True),  # rain | shortage | closure | recovery | transfer
        sa.Column("entity_type", sa.String(24), nullable=True),
        sa.Column("entity_id", sa.String(64), nullable=True, index=True),
        sa.Column("summary", sa.String(300), nullable=False),
        sa.Column("why", J, nullable=False),
        sa.Column("effect", J, nullable=False, server_default="{}"),
        sa.Column("detected_at", TS, nullable=True),
    )
    op.add_column("orders", sa.Column("hold_expires_at", TS, nullable=True))
    op.add_column("orders", sa.Column("recovery_status", sa.String(16), nullable=True))
    op.add_column("orders", sa.Column("substituted", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orders", sa.Column("partial", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("orders", sa.Column("parent_order_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.add_column("riders", sa.Column("paused_until", TS, nullable=True))
    op.add_column("riders", sa.Column("stopped_at", TS, nullable=True))
    op.drop_constraint("uq_reservations_order_sku", "reservations", type_="unique")
    op.create_index("uq_reservations_active_order_store_sku", "reservations", ["order_id", "store_id", "sku"],
                    unique=True, postgresql_where=sa.text("status = 'ACTIVE'"))
    op.drop_constraint("ck_travel_conditions_closure_v0", "travel_conditions", type_="check")
    op.create_check_constraint("ck_travel_conditions_closure_ge0", "travel_conditions", "closure_version >= 0")


def downgrade() -> None:
    op.drop_constraint("ck_travel_conditions_closure_ge0", "travel_conditions", type_="check")
    op.execute("UPDATE travel_conditions SET closure_version = 0")
    op.create_check_constraint("ck_travel_conditions_closure_v0", "travel_conditions", "closure_version = 0")
    op.drop_index("uq_reservations_active_order_store_sku", table_name="reservations")
    # restoring the narrower rule fails loudly (never silently drops rows) if an order holds two rows for one sku
    op.create_unique_constraint("uq_reservations_order_sku", "reservations", ["order_id", "sku"])
    op.drop_column("riders", "stopped_at")
    op.drop_column("riders", "paused_until")
    for c in ("parent_order_id", "partial", "substituted", "recovery_status", "hold_expires_at"):
        op.drop_column("orders", c)
    for t in ("step6_decisions", "judge_actions", "stock_transfers", "shipments", "recovery_cases", "shortage_state",
              "road_closures", "weather_readings", "rain_state"):
        op.drop_table(t)
