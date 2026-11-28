"""Step 4: rider trips holding 1-2 orders, and decision explanations. Reversible; no data is lost.

* trips: one ACTIVE trip per rider (partial unique index). A trip holds at most 2 assignments (checked under the
  trip row lock in code, and by CHECK order_count <= 2).
* assignments.trip_id: assignments of one trip share it. The old "one active assignment per rider" index is
  narrowed to assignments WITHOUT a trip (Steps 1-3 rows keep exactly their old rule); "one active assignment per
  order" is unchanged.
* decision_explanations: bounded "Why this decision?" records.

Downgrade: refused while any ACTIVE trip holds 2 orders (that state cannot be represented by the old index);
otherwise restores the old index and drops the new tables/column.

Revision ID: 0006
Revises: 0005
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ACTIVE = "status IN ('OFFERED','ACCEPTED','AT_STORE','COLLECTED')"


def upgrade() -> None:
    op.create_table(
        "trips",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", sa.String(80), nullable=False, server_default="live"),
        sa.Column("rider_id", sa.String(16), sa.ForeignKey("riders.id"), nullable=False),
        sa.Column("store_id", sa.String(16), sa.ForeignKey("stores.id"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("order_count", sa.Integer(), nullable=False),
        sa.Column("sequence", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("plan", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("order_count BETWEEN 1 AND 2", name="ck_trips_order_count"),
    )
    op.create_index("uq_trips_active_rider", "trips", ["rider_id"], unique=True,
                    postgresql_where=sa.text("status = 'ACTIVE'"))
    op.add_column("assignments", sa.Column("trip_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("trips.id"),
                                           nullable=True))
    op.create_index("ix_assignments_trip_id", "assignments", ["trip_id"])
    op.drop_index("uq_assignments_active_rider", table_name="assignments")
    op.create_index("uq_assignments_active_rider", "assignments", ["rider_id"], unique=True,
                    postgresql_where=sa.text(f"{ACTIVE} AND trip_id IS NULL"))
    op.create_table(
        "decision_explanations",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(80), nullable=False, server_default="live"),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("orders.id"), nullable=False),
        sa.Column("assignment_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("explanation", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    )
    op.create_index("ix_decision_explanations_order_id", "decision_explanations", ["order_id"])


def downgrade() -> None:
    conn = op.get_bind()
    n = conn.execute(sa.text("SELECT count(*) FROM trips WHERE status = 'ACTIVE' AND order_count = 2")).scalar()
    if n:
        raise RuntimeError(f"{n} active 2-order trip(s): finish them before downgrading (the old schema allows one).")
    op.drop_index("ix_decision_explanations_order_id", table_name="decision_explanations")
    op.drop_table("decision_explanations")
    op.drop_index("uq_assignments_active_rider", table_name="assignments")
    op.create_index("uq_assignments_active_rider", "assignments", ["rider_id"], unique=True,
                    postgresql_where=sa.text(ACTIVE))
    op.drop_index("ix_assignments_trip_id", table_name="assignments")
    op.drop_column("assignments", "trip_id")
    op.drop_index("uq_trips_active_rider", table_name="trips")
    op.drop_table("trips")
