"""asset table (homes, rentals, vehicles...), net_worth_snapshot.real_assets; profile home fields move into a PRIMARY_HOME asset

Revision ID: e1a7c3f9b5d2
Revises: d4f7b1c8e2a9
"""

from datetime import date
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e1a7c3f9b5d2"
down_revision: Union[str, Sequence[str], None] = "d4f7b1c8e2a9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Frozen copies of the data/assets.json home defaults at the time of this migration (a migration must not change if the file does).
HOME_APPRECIATION, HOME_SELLING_COST = 0.03, 0.06


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "asset" not in insp.get_table_names():
        op.create_table(
            "asset",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("user_profile.id"), nullable=False),
            sa.Column("name", sa.String(160), nullable=False),
            sa.Column("kind", sa.String(20), nullable=False, server_default="OTHER"),
            sa.Column("value", sa.Float(), nullable=False, server_default="0"),
            sa.Column("as_of", sa.Date(), nullable=False),
            sa.Column("owner", sa.String(10), nullable=False, server_default="JOINT"),
            sa.Column("appreciation", sa.Float(), nullable=False, server_default="0"),
            sa.Column("cost_basis", sa.Float(), nullable=False, server_default="0"),
            sa.Column("upkeep_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("selling_cost_pct", sa.Float(), nullable=False, server_default="0"),
            sa.Column("liability_id", sa.Integer(), sa.ForeignKey("liability.id", ondelete="SET NULL"), nullable=True),
            sa.Column("sale_year", sa.Integer(), nullable=True),
        )
    if "real_assets" not in {c["name"] for c in insp.get_columns("net_worth_snapshot")}:
        with op.batch_alter_table("net_worth_snapshot") as b:
            b.add_column(sa.Column("real_assets", sa.Float(), nullable=False, server_default="0"))

    profile_cols = {c["name"] for c in insp.get_columns("user_profile")}
    if "home_value" not in profile_cols:
        return
    asset = sa.table(
        "asset",
        *(sa.column(n) for n in ("user_id", "name", "kind", "value", "as_of", "owner", "appreciation", "cost_basis", "upkeep_pct", "selling_cost_pct", "liability_id")),
    )
    upkeep = "home_upkeep_pct" if "home_upkeep_pct" in profile_cols else "0.01"
    rows = bind.execute(sa.text(f"SELECT id, home_value, {upkeep} FROM user_profile WHERE home_value > 0")).fetchall()
    for uid, value, upkeep_pct in rows:
        mortgage = bind.execute(
            sa.text("SELECT id FROM liability WHERE user_id = :u AND kind = 'MORTGAGE' ORDER BY id LIMIT 1"), {"u": uid}
        ).scalar()
        bind.execute(
            asset.insert().values(
                user_id=uid,
                name="Home",
                kind="PRIMARY_HOME",
                value=value,
                as_of=date.today(),
                owner="JOINT",
                appreciation=HOME_APPRECIATION,
                cost_basis=0,
                upkeep_pct=upkeep_pct if upkeep_pct is not None else 0.01,
                selling_cost_pct=HOME_SELLING_COST,
                liability_id=mortgage,
            )
        )
    with op.batch_alter_table("user_profile") as b:
        b.drop_column("home_value")
        if "home_upkeep_pct" in profile_cols:
            b.drop_column("home_upkeep_pct")


def downgrade() -> None:
    bind = op.get_bind()
    with op.batch_alter_table("user_profile") as b:
        b.add_column(sa.Column("home_value", sa.Float(), nullable=False, server_default="0"))
        b.add_column(sa.Column("home_upkeep_pct", sa.Float(), nullable=False, server_default="0.01"))
    homes = bind.execute(sa.text("SELECT user_id, value, upkeep_pct FROM asset WHERE kind = 'PRIMARY_HOME' ORDER BY id DESC")).fetchall()
    for uid, value, upkeep_pct in homes:  # newest first, so each user ends with their lowest-id home (assets.primary_home)
        bind.execute(sa.text("UPDATE user_profile SET home_value = :v, home_upkeep_pct = :p WHERE id = :u"), {"v": value, "p": upkeep_pct, "u": uid})
    with op.batch_alter_table("net_worth_snapshot") as b:
        b.drop_column("real_assets")
    op.drop_table("asset")
