"""Step 5: demand forecasts, rider standby advice and the display-only customer ETA. Reversible; no data is lost.

Revision ID: 0007
Revises: 0006
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "forecasts",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(80), nullable=False, server_default="live"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("model", sa.String(40), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    )
    op.create_table(
        "standby_advice",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("run_id", sa.String(80), nullable=False, server_default="live"),
        sa.Column("rider_id", sa.String(16), sa.ForeignKey("riders.id"), nullable=False, index=True),
        sa.Column("store_id", sa.String(16), sa.ForeignKey("stores.id"), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("travel_s", sa.Float(), nullable=False),
        sa.Column("distance_m", sa.Float(), nullable=False),
        sa.Column("message", sa.String(300), nullable=False),
        sa.Column("reason", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("forecast_id", sa.BigInteger(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("orders", sa.Column("customer_eta_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("orders", sa.Column("customer_eta_info", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("orders", "customer_eta_info")
    op.drop_column("orders", "customer_eta_at")
    op.drop_table("standby_advice")
    op.drop_table("forecasts")
