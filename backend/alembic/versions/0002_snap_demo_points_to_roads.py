"""Step 2: move 7 Step 1 demo points that were > 100 m from any two-wheeler road to their nearest road point.

Keeps the original coordinates in orig_lat/orig_lng. Downgrade restores them exactly and drops the columns.
Approved by the user on 2026-11-26 (option 1). Only rows still at their original coordinates are moved.

Revision ID: 0002
Revises: 0001
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# table, id, original (lat, lng), road point (lat, lng)
MOVES = [
    ("stores", "S2", (12.967983, 77.616724), (12.9671, 77.615973)),
    ("customers", "C06", (12.973186, 77.588062), (12.972535, 77.586864)),
    ("customers", "C10", (12.979297, 77.560983), (12.978796, 77.559893)),
    ("customers", "C19", (12.945009, 77.614978), (12.945512, 77.616468)),
    ("riders", "R15", (12.951413, 77.585463), (12.952945, 77.586778)),
    ("riders", "R22", (12.990596, 77.58469), (12.990733, 77.585616)),
    ("riders", "R24", (12.951353, 77.584672), (12.95202, 77.58311)),
]
TABLES = ("stores", "customers", "riders")


def upgrade() -> None:
    for t in TABLES:
        op.add_column(t, sa.Column("orig_lat", sa.Float(), nullable=True))
        op.add_column(t, sa.Column("orig_lng", sa.Float(), nullable=True))
    for t, pid, (olat, olng), (nlat, nlng) in MOVES:
        op.execute(sa.text(
            f"UPDATE {t} SET orig_lat = lat, orig_lng = lng, lat = :nlat, lng = :nlng "
            f"WHERE id = :id AND lat = :olat AND lng = :olng"
        ).bindparams(id=pid, olat=olat, olng=olng, nlat=nlat, nlng=nlng))
    op.execute(sa.text("UPDATE stores SET version = version + 1 WHERE orig_lat IS NOT NULL"))


def downgrade() -> None:
    for t in TABLES:
        op.execute(sa.text(f"UPDATE {t} SET lat = orig_lat, lng = orig_lng WHERE orig_lat IS NOT NULL"))
        op.drop_column(t, "orig_lng")
        op.drop_column(t, "orig_lat")
