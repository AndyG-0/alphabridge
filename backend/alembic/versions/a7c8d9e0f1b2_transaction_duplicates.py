"""spending_transaction: source and cross-source duplicate tracking

Revision ID: a7c8d9e0f1b2
Revises: f1b2c3d4e5a6
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a7c8d9e0f1b2"
down_revision: Union[str, Sequence[str], None] = "f1b2c3d4e5a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Each piece is added only if missing, so a database that ran an earlier draft of this revision still gets the rest.
    insp = sa.inspect(op.get_bind())
    cols = {c["name"] for c in insp.get_columns("spending_transaction")}
    fks = {f["name"] for f in insp.get_foreign_keys("spending_transaction")}
    idx = {i["name"] for i in insp.get_indexes("spending_transaction")}
    new_cols = [
        sa.Column("source", sa.String(20), nullable=False, server_default="file"),
        sa.Column("import_batch", sa.String(32), nullable=False, server_default=""),
        sa.Column("duplicate_of", sa.Integer(), nullable=True),
        sa.Column("dup_state", sa.String(12), nullable=False, server_default=""),
    ]
    with op.batch_alter_table("spending_transaction") as b:
        for col in new_cols:
            if col.name not in cols:
                b.add_column(col)
        if "fk_spending_transaction_duplicate_of" not in fks:
            b.create_foreign_key("fk_spending_transaction_duplicate_of", "spending_transaction", ["duplicate_of"], ["id"], ondelete="SET NULL")
        if "ix_spending_transaction_dup_state" not in idx:
            b.create_index("ix_spending_transaction_dup_state", ["dup_state"])


def downgrade() -> None:
    with op.batch_alter_table("spending_transaction") as b:
        b.drop_index("ix_spending_transaction_dup_state")
        b.drop_constraint("fk_spending_transaction_duplicate_of", type_="foreignkey")
        b.drop_column("dup_state")
        b.drop_column("duplicate_of")
        b.drop_column("import_batch")
        b.drop_column("source")
