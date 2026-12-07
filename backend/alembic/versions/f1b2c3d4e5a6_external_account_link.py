"""external_account_link: map SimpleFIN accounts to accounts, with sync mode and freshness

Revision ID: f1b2c3d4e5a6
Revises: e1a7c3f9b5d2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f1b2c3d4e5a6"
down_revision: Union[str, Sequence[str], None] = "e1a7c3f9b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "external_account_link" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "external_account_link",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("provider", sa.String(20), nullable=False),
        sa.Column("external_id", sa.String(120), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("account_id", sa.Integer(), sa.ForeignKey("account.id", ondelete="SET NULL"), nullable=True),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("import_transactions", sa.Boolean(), nullable=False),
        sa.Column("last_balance", sa.Float(), nullable=True),
        sa.Column("balance_date", sa.DateTime(), nullable=True),
        sa.Column("balance_changed", sa.DateTime(), nullable=True),
        sa.Column("drift_pct", sa.Float(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("message", sa.String(300), nullable=False),
        sa.UniqueConstraint("provider", "external_id", name="uq_external_account"),
    )


def downgrade() -> None:
    op.drop_table("external_account_link")
