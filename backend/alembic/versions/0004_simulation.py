"""Step 3: rider return-to-store and scheduled shift end; shared run clock for live replay. Reversible.

Revision ID: 0004
Revises: 0003
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("riders", sa.Column("return_store_id", sa.String(16), nullable=True))
    op.add_column("riders", sa.Column("return_eta_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("riders", sa.Column("shift_end_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "run_clock",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("run_id", sa.String(80), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("speed", sa.Float(), nullable=False),
        sa.Column("anchor_sim", sa.DateTime(timezone=True), nullable=False),
        sa.Column("anchor_wall", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scenario", sa.String(16), nullable=False),
        sa.Column("seed", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("info", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.CheckConstraint("id = 1", name="ck_run_clock_single_row"),
    )


def downgrade() -> None:
    op.drop_table("run_clock")
    op.drop_column("riders", "shift_end_at")
    op.drop_column("riders", "return_eta_at")
    op.drop_column("riders", "return_store_id")
