"""Step 2: road routing - saved rider points, base road values, routing provenance, travel conditions,
route shape cache. Fully reversible; existing rows are kept (new columns are nullable / defaulted).

Revision ID: 0003
Revises: 0002
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JSONB = postgresql.JSONB(astext_type=sa.Text())

ORDER_COLS = [
    sa.Column("delivery_point_id", sa.String(16), nullable=True),
    sa.Column("base_to_customer_dry_s", sa.Float(), nullable=True),
    sa.Column("base_to_customer_rain_s", sa.Float(), nullable=True),
    sa.Column("dist_to_customer_dry_m", sa.Float(), nullable=True),
    sa.Column("dist_to_customer_rain_m", sa.Float(), nullable=True),
    sa.Column("routing_info", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("eta_info", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column("first_eta_info", JSONB, nullable=True),
]
ASSIGN_COLS = [
    sa.Column("base_to_store_dry_s", sa.Float(), nullable=True),
    sa.Column("base_to_store_rain_s", sa.Float(), nullable=True),
    sa.Column("dist_to_store_dry_m", sa.Float(), nullable=True),
    sa.Column("dist_to_store_rain_m", sa.Float(), nullable=True),
    sa.Column("rider_point_id", sa.String(16), nullable=True),
    sa.Column("condition", sa.String(8), nullable=True),
    sa.Column("condition_version", sa.Integer(), nullable=True),
    sa.Column("routing_info", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
]


def upgrade() -> None:
    op.add_column("riders", sa.Column("point_id", sa.String(16), nullable=True))
    op.execute("UPDATE riders SET point_id = 'RS-' || id WHERE point_id IS NULL")
    for c in ORDER_COLS:
        op.add_column("orders", c)
    op.execute("UPDATE orders o SET delivery_point_id = c.id FROM customers c "
               "WHERE o.delivery_point_id IS NULL AND o.delivery_lat = c.lat AND o.delivery_lng = c.lng")
    for c in ASSIGN_COLS:
        op.add_column("assignments", c)
    op.create_table(
        "route_shapes",
        sa.Column("key", sa.String(240), primary_key=True),
        sa.Column("profile", sa.String(8), nullable=False),
        sa.Column("data_version", sa.String(80), nullable=False),
        sa.Column("closure_version", sa.Integer(), nullable=False),
        sa.Column("coords", JSONB, nullable=False),
        sa.Column("duration_s", sa.Float(), nullable=False),
        sa.Column("distance_m", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "travel_conditions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("condition", sa.String(8), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("closure_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(80), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_travel_conditions_single_row"),
        sa.CheckConstraint("condition IN ('DRY','LIGHT','HEAVY')", name="ck_travel_conditions_condition"),
        sa.CheckConstraint("closure_version = 0", name="ck_travel_conditions_closure_v0"),
    )
    op.execute("INSERT INTO travel_conditions (id, condition, version, closure_version, updated_at, updated_by) "
               "VALUES (1, 'DRY', 1, 0, now(), 'migration')")
    # Step 1 straight-line cache rows are kept; new cache keys include the data version, so they never match.


def downgrade() -> None:
    op.drop_table("travel_conditions")
    op.drop_table("route_shapes")
    for c in reversed(ASSIGN_COLS):
        op.drop_column("assignments", c.name)
    for c in reversed(ORDER_COLS):
        op.drop_column("orders", c.name)
    op.drop_column("riders", "point_id")
