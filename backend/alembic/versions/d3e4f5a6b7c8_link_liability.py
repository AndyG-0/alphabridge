"""external_account_link.liability_id: SimpleFIN debts feed a Liability (D12)

Revision ID: d3e4f5a6b7c8
Revises: c0d1e2f3a4b5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d3e4f5a6b7c8"
down_revision: Union[str, Sequence[str], None] = "c0d1e2f3a4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "liability_id" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("external_account_link")}:
        return
    with op.batch_alter_table("external_account_link") as b:
        b.add_column(sa.Column("liability_id", sa.Integer(), nullable=True))
        b.create_foreign_key("fk_external_account_link_liability", "liability", ["liability_id"], ["id"], ondelete="SET NULL")


def downgrade() -> None:
    with op.batch_alter_table("external_account_link") as b:
        b.drop_constraint("fk_external_account_link_liability", type_="foreignkey")
        b.drop_column("liability_id")
