"""Step 3 live replay: run_id on every record, rider shift start and planned break time. Reversible.

Existing rows get run_id 'live' (the Step 1/2 demo run). Nothing is deleted.

Revision ID: 0005
Revises: 0004
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RUN_TABLES = ("orders", "order_items", "reservations", "picking_tasks", "assignments", "outbox", "alerts",
              "safety_violations", "audit_log", "dead_letters")


def upgrade() -> None:
    for t in RUN_TABLES:
        op.add_column(t, sa.Column("run_id", sa.String(80), nullable=False, server_default="live"))
    op.create_index("ix_orders_run_id", "orders", ["run_id"])
    op.add_column("riders", sa.Column("shift_start_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("riders", sa.Column("planned_break_after_s", sa.Float(), nullable=True))


def downgrade() -> None:
    op.drop_column("riders", "planned_break_after_s")
    op.drop_column("riders", "shift_start_at")
    op.drop_index("ix_orders_run_id", table_name="orders")
    for t in reversed(RUN_TABLES):
        op.drop_column(t, "run_id")
