"""simplefin_config: request budget, quota pause and the instance that last synced

Revision ID: b9d0e1f2a3c4
Revises: a7c8d9e0f1b2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b9d0e1f2a3c4"
down_revision: Union[str, Sequence[str], None] = "a7c8d9e0f1b2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

COLS = ("last_request", "request_log", "paused_until", "pause_reason", "last_sync_by")


def upgrade() -> None:
    # Each column is added only if missing, so a database that ran an earlier draft of this revision still gets the rest.
    have = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("simplefin_config")}
    new_cols = [
        sa.Column("last_request", sa.DateTime(), nullable=True),
        sa.Column("request_log", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("paused_until", sa.DateTime(), nullable=True),
        sa.Column("pause_reason", sa.String(200), nullable=False, server_default=""),
        sa.Column("last_sync_by", sa.String(80), nullable=False, server_default=""),
    ]
    with op.batch_alter_table("simplefin_config") as b:
        for col in new_cols:
            if col.name not in have:
                b.add_column(col)


def downgrade() -> None:
    with op.batch_alter_table("simplefin_config") as b:
        for c in reversed(COLS):
            b.drop_column(c)
