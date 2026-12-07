"""spending_transaction: add import_batch where an early draft of a7c8d9e0f1b2 left it out

Revision ID: c0d1e2f3a4b5
Revises: b9d0e1f2a3c4
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c0d1e2f3a4b5"
down_revision: Union[str, Sequence[str], None] = "b9d0e1f2a3c4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    if "import_batch" in {c["name"] for c in sa.inspect(op.get_bind()).get_columns("spending_transaction")}:
        return
    with op.batch_alter_table("spending_transaction") as b:
        b.add_column(sa.Column("import_batch", sa.String(32), nullable=False, server_default=""))


def downgrade() -> None:
    pass  # the column belongs to a7c8d9e0f1b2, whose downgrade drops it
