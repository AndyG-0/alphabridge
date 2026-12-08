"""cash_flow: source, ext_id and account_id for flows synced from SimpleFIN (D13)

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e4f5a6b7c8d9"
down_revision: Union[str, Sequence[str], None] = "d3e4f5a6b7c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "ext_id" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("cash_flow")}:
        return
    with op.batch_alter_table("cash_flow") as b:
        b.add_column(sa.Column("source", sa.String(20), nullable=False, server_default="manual"))
        b.add_column(sa.Column("ext_id", sa.String(160), nullable=True))
        b.add_column(sa.Column("account_id", sa.Integer(), nullable=True))
        b.create_unique_constraint("uq_cash_flow_ext_id", ["ext_id"])
        b.create_foreign_key("fk_cash_flow_account", "account", ["account_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("cash_flow") as b:
        b.drop_constraint("fk_cash_flow_account", type_="foreignkey")
        b.drop_constraint("uq_cash_flow_ext_id", type_="unique")
        b.drop_column("account_id")
        b.drop_column("ext_id")
        b.drop_column("source")
