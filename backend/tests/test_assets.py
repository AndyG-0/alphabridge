"""P19 physical assets: value growth, sale proceeds, plan wiring, net worth, routes and the home_value migration."""

from datetime import date
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import MetaData, Table, create_engine, text

import db
from schemas import AssetIn
from services import assets as A
from services import household as H
from services import liabilities as L
from services import real_estate as RE
from tests.test_household import TODAY, _asset, _flows, _profile
from tests.test_migrations import _cfg

H2 = {"X-AlphaBridge-User": "2"}


def _loan(**kw):
    d = dict(
        id=7, name="Mortgage", kind="MORTGAGE", balance=200_000, apr=0.04, monthly_payment=1500, payoff_date=None,
        owner="JOINT", extra_monthly_payment=0.0, extra_payment_until="RETIREMENT", escrow_monthly=500,
    )  # fmt: skip
    d.update(kw)
    return SimpleNamespace(**d)


# ---- pure math -------------------------------------------------------------------------------------------------------


def test_value_at_grows_and_depreciates():
    assert A.value_at(_asset(value=100_000, appreciation=0.03), 10) == pytest.approx(100_000 * 1.03**10)
    car = _asset(kind="VEHICLE", value=40_000, appreciation=-0.15)
    assert A.value_at(car, 2) == pytest.approx(40_000 * 0.85**2)
    assert A.value_at(_asset(appreciation=None, kind="VEHICLE", value=10_000), 1) == pytest.approx(8_500)  # kind default


def test_basis_zero_means_todays_value():
    assert A.basis(_asset(value=300_000, cost_basis=0)) == 300_000
    assert A.basis(_asset(value=300_000, cost_basis=120_000)) == 120_000


def test_balance_after_matches_mortgage_path():
    m = _loan(balance=250_000, apr=0.05, monthly_payment=1800)
    path = RE.mortgage_balance_path(250_000, 0.05, 1800, 5)
    assert L.balance_after(m, 60, today=TODAY) == pytest.approx(path[-1], rel=1e-6)
    assert L.balance_after(_loan(balance=10_000, apr=0.0, monthly_payment=1000), 24, today=TODAY) == 0


def test_primary_home_under_exclusion_pays_no_tax():
    home = _asset(value=500_000, cost_basis=400_000, appreciation=0.0, selling_cost_pct=0.06)
    r = A.sale_proceeds(home, years=0, status="MFJ", year=2026)
    assert r["gain"] == pytest.approx(500_000 - 30_000 - 400_000)
    assert r["taxable_gain"] == 0 and r["tax"] == 0
    assert r["net_proceeds"] == pytest.approx(470_000)


def test_primary_home_over_exclusion_taxes_the_excess():
    home = _asset(value=1_200_000, cost_basis=300_000, appreciation=0.0, selling_cost_pct=0.0)
    r = A.sale_proceeds(home, years=0, status="SINGLE", year=2026)
    assert r["exclusion"] == 250_000 and r["taxable_gain"] == pytest.approx(650_000)
    assert r["tax"] == pytest.approx(RE.gain_tax(650_000, status="SINGLE", year=2026))
    assert r["net_proceeds"] == pytest.approx(1_200_000 - r["tax"])


def test_rental_pays_tax_on_whole_gain():
    rental = _asset(kind="RENTAL", value=400_000, cost_basis=300_000, appreciation=0.0, selling_cost_pct=0.0)
    r = A.sale_proceeds(rental, years=0, status="MFJ", year=2026)
    assert r["exclusion"] == 0 and r["taxable_gain"] == pytest.approx(100_000) and r["tax"] > 0


def test_vehicle_loss_is_untaxed_and_loan_is_paid():
    car = _asset(kind="VEHICLE", value=30_000, cost_basis=45_000, appreciation=-0.15, selling_cost_pct=0.0)
    loan = _loan(kind="AUTO", balance=20_000, apr=0.0, monthly_payment=500, escrow_monthly=0)
    r = A.sale_proceeds(car, loan, years=2, status="MFJ", year=2026, today=TODAY)
    assert r["tax"] == 0 and r["gain"] == 0
    assert r["loan_payoff"] == pytest.approx(20_000 - 24 * 500)
    assert r["net_proceeds"] == pytest.approx(30_000 * 0.85**2 - 8_000)


def test_future_sale_is_in_todays_dollars():
    home = _asset(value=400_000, appreciation=0.025, selling_cost_pct=0.0)
    r = A.sale_proceeds(home, years=10, status="MFJ", year=2026, inflation=0.025)
    assert r["sale_price"] == pytest.approx(400_000) and r["net_proceeds_nominal"] == pytest.approx(400_000 * 1.025**10)


def test_totals_by_kind_and_owner():
    t = A.totals([_asset(value=500_000), _asset(id=2, kind="VEHICLE", value=30_000, owner="SELF")])
    assert t["total"] == 530_000 and t["by_kind"] == {"PRIMARY_HOME": 500_000, "VEHICLE": 30_000}
    assert t["by_owner"] == {"JOINT": 500_000, "SELF": 30_000}


# ---- plan wiring ------------------------------------------------------------------------------------------------------


def test_no_assets_changes_nothing():
    a, b = _flows(), _flows(assets=[])
    assert (a.income == b.income).all() and (a.extra_spend == b.extra_spend).all() and (a.debt_nominal == b.debt_nominal).all()
    assert b.asset_sales == []


def test_home_sale_adds_proceeds_and_ends_only_its_loan():
    m1, m2 = _loan(id=1), _loan(id=2, name="Second home loan", balance=100_000, monthly_payment=900, escrow_monthly=300)
    home = _asset(liability_id=1, sale_year=2045, appreciation=0.025, selling_cost_pct=0.0, cost_basis=400_000)
    base = _flows(debts=[m1, m2], assets=[_asset(liability_id=1, appreciation=0.025)])
    f = _flows(debts=[m1, m2], assets=[home])
    y = 2045 - TODAY.year
    (row,) = f.asset_sales
    assert row["sale_year"] == 2045 and row["net_proceeds"] > 0
    assert f.income[y] - base.income[y] == pytest.approx(row["net_proceeds"])
    assert f.breakdown["asset_sales"][y] == pytest.approx(row["net_proceeds"])
    # only the linked loan's escrow and the home's upkeep stop; the second mortgage keeps running
    assert f.breakdown["escrow"][y] == 300 * 12 and base.breakdown["escrow"][y] == 800 * 12
    assert f.breakdown["home_upkeep"][y] == 0 and base.breakdown["home_upkeep"][y] > 0
    solo = _flows(debts=[m2], assets=[])
    assert f.debt_nominal[y:].sum() == pytest.approx(solo.debt_nominal[y:].sum())


def test_sale_outside_horizon_is_ignored():
    f = _flows(assets=[_asset(sale_year=2200)])
    assert f.asset_sales == []


def test_underwater_sale_is_a_cost():
    car = _asset(kind="VEHICLE", value=10_000, appreciation=-0.15, selling_cost_pct=0.0, liability_id=3, sale_year=2027)
    loan = _loan(id=3, kind="AUTO", balance=30_000, apr=0.0, monthly_payment=100, escrow_monthly=0)
    f = _flows(debts=[loan], assets=[car])
    assert f.asset_sales[0]["net_proceeds"] < 0 and f.breakdown["purchases"][1] > 0


def test_legacy_home_sale_event_still_ends_upkeep():
    from tests.test_household import _ev

    f = _flows(events=[_ev(name="Sell", kind="INFLOW", amount=1, start_year=2045, is_home_sale=True)], assets=[_asset()])
    assert f.breakdown["home_upkeep"][18] > 0 and f.breakdown["home_upkeep"][19] == 0


def test_build_flows_signature_default():
    assert H.build_flows(_profile(), [], [], retire_age=55, years=10, inflation=0.025, today=TODAY).asset_sales == []


# ---- API ----------------------------------------------------------------------------------------------------------------


def _mk(client, **kw):
    body = {"name": "Home", "kind": "PRIMARY_HOME", "value": 500_000} | kw
    r = client.post("/api/assets", json=body)
    assert r.status_code == 201, r.get_json()
    return r.get_json()


def test_crud_defaults_and_net_worth(client):
    a = _mk(client)
    assert a["appreciation"] == A.defaults("PRIMARY_HOME")["appreciation"] and a["as_of"] == date.today().isoformat()
    pf = client.get("/api/portfolio").get_json()
    assert pf["real_assets"] == 500_000 and pf["net_worth"] == pf["investable"] + 500_000 - pf["liabilities"]
    latest = client.get("/api/networth/history").get_json()[-1]
    assert latest["real_assets"] == 500_000 and latest["investable"] == latest["total"] - 500_000
    r = client.put(f"/api/assets/{a['id']}", json={"name": "Home", "kind": "PRIMARY_HOME", "value": 550_000, "appreciation": 0.04})
    assert r.status_code == 200 and r.get_json()["value"] == 550_000 and r.get_json()["appreciation"] == 0.04
    ov = client.get("/api/assets").get_json()
    assert ov["total_value"] == 550_000 and ov["assets"][0]["equity"] == 550_000 and ov["assets"][0]["sale"] is None
    assert client.delete(f"/api/assets/{a['id']}").status_code == 204
    assert client.get("/api/assets").get_json()["assets"] == []


def test_validation_and_unknown_loan(client):
    assert client.post("/api/assets", json={"name": "", "value": 1}).status_code == 400
    assert client.post("/api/assets", json={"name": "X", "kind": "BOAT"}).status_code == 400
    assert client.post("/api/assets", json={"name": "X", "liability_id": 999}).status_code == 400
    assert client.put("/api/assets/999", json={"name": "X"}).status_code == 404
    assert client.get("/api/assets/999/sale-preview").status_code == 404


def test_linked_loan_and_sale_preview(client):
    m = client.post("/api/liabilities", json={"name": "Mortgage", "kind": "MORTGAGE", "balance": 200_000, "apr": 0.04, "monthly_payment": 1500})
    lid = m.get_json()["id"]
    yr = date.today().year + 5
    a = _mk(client, liability_id=lid, cost_basis=300_000, sale_year=yr)
    ov = client.get("/api/assets").get_json()["assets"][0]
    assert ov["loan_balance"] == 200_000 and ov["equity"] == 300_000 and ov["sale"]["sale_year"] == yr
    p = client.get(f"/api/assets/{a['id']}/sale-preview?year={yr + 2}").get_json()
    assert p["sale_year"] == yr + 2 and 0 < p["loan_payoff"] < 200_000 and p["net_proceeds"] > 0
    # deleting the loan unlinks it rather than deleting the asset
    client.delete(f"/api/liabilities/{lid}")
    assert client.get("/api/assets").get_json()["assets"][0]["liability_id"] is None


def test_plan_counts_the_sale(client):
    yr = date.today().year + 20
    client.put("/api/profile", json={"birth_date": "1981-03-01", "target_retirement_age": 55, "monthly_expenses_retirement": 6000})
    a = _mk(client, value=800_000, cost_basis=800_000, sale_year=yr)
    d = client.get("/api/planner/fire").get_json()
    (row,) = d["asset_sales"]
    assert row["asset_id"] == a["id"] and row["sale_year"] == yr and row["net_proceeds"] > 0
    client.put(f"/api/assets/{a['id']}", json={"name": "Home", "kind": "PRIMARY_HOME", "value": 800_000, "cost_basis": 800_000})
    assert client.get("/api/planner/fire").get_json()["asset_sales"] == []


def test_assets_are_private(client):
    assert client.post("/api/users", json={"name": "Second"}).status_code == 201
    a = _mk(client)
    assert client.get("/api/assets", headers=H2).get_json()["assets"] == []
    assert client.put(f"/api/assets/{a['id']}", json={"name": "hijack"}, headers=H2).status_code == 404
    assert client.get(f"/api/assets/{a['id']}/sale-preview", headers=H2).status_code == 404
    client.delete(f"/api/assets/{a['id']}", headers=H2)
    assert len(client.get("/api/assets").get_json()["assets"]) == 1


def test_chat_tool(client):
    from services import chat_tools

    _mk(client)
    with client.application.test_request_context():
        out = chat_tools.HANDLERS["get_assets"]({})
    assert out["total_value"] == 500_000


def test_onboarding_home_step(client):
    from routes._helpers import get_profile
    from services import onboarding

    def filled():
        with client.application.test_request_context():
            return next(i for i in onboarding.completeness(db.session(), get_profile())["inputs"] if i["key"] == "home")["filled"]

    assert not filled()
    _mk(client)
    assert filled()


# ---- migration --------------------------------------------------------------------------------------------------------


def _insert(c, table: str, **vals):
    """Insert a row at an old schema revision, filling every other NOT NULL column with a type-appropriate blank."""
    from sqlalchemy import inspect

    for col in inspect(c).get_columns(table):
        if col["name"] in vals or col["nullable"] or col.get("default") is not None or col.get("primary_key"):
            continue
        t = str(col["type"]).upper()
        vals[col["name"]] = date(2000, 1, 1) if "DATE" in t else (0 if any(k in t for k in ("INT", "FLOAT", "NUM", "BOOL", "REAL")) else "")
    c.execute(Table(table, MetaData(), autoload_with=c).insert(), vals)


def test_migration_moves_home_value_into_asset(tmp_path):
    from alembic import command

    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = _cfg(url)
    command.upgrade(cfg, "d4f7b1c8e2a9")
    eng = create_engine(url)
    with eng.begin() as c:
        _insert(c, "user_profile", id=1, name="Me", home_value=450000, home_upkeep_pct=0.015)
        _insert(c, "liability", id=5, user_id=1, name="Mortgage", kind="MORTGAGE", balance=200000)
    command.upgrade(cfg, "e1a7c3f9b5d2")
    with eng.begin() as c:
        row = c.execute(text("SELECT kind, value, upkeep_pct, liability_id FROM asset")).one()
        cols = [r[1] for r in c.execute(text("PRAGMA table_info(user_profile)"))]
    assert tuple(row) == ("PRIMARY_HOME", 450000, 0.015, 5) and "home_value" not in cols
    command.downgrade(cfg, "d4f7b1c8e2a9")
    with eng.begin() as c:
        assert c.execute(text("SELECT home_value, home_upkeep_pct FROM user_profile")).one() == (450000, 0.015)


def test_legacy_export_import_creates_home():
    from services import export

    rows = export._legacy_home_assets(
        {"user_profile": [{"id": 1, "home_value": 300000, "home_upkeep_pct": None}], "liability": [{"id": 9, "user_id": 1, "kind": "MORTGAGE"}]}
    )
    assert rows[0]["value"] == 300000 and rows[0]["liability_id"] == 9 and rows[0]["upkeep_pct"] == A.defaults("PRIMARY_HOME")["upkeep_pct"]


def test_milestones_and_drift_ignore_real_assets():
    from services import networth

    series = [
        {"taken_at": "2026-01-31T00:00:00", "total": 600_000, "investable": 100_000},
        {"taken_at": "2026-02-28T00:00:00", "total": 700_000, "investable": 100_000},
    ]
    m = networth.milestones(series)
    assert max(r["level"] for r in m["reached"]) == 100_000
    assert networth.monthly_drift(series, 0.0, 0.0)[-1]["drift"] == 0


def test_schema_kinds_and_default_rates_match_service_kinds():
    """AssetIn, assets.KINDS and data/assets.json must name the same kinds, or a kind silently gets OTHER's rates."""
    for kind in A.KINDS:
        assert AssetIn(name="x", kind=kind).kind == kind
    with pytest.raises(ValidationError):
        AssetIn(name="x", kind="BOAT")
    assert set(A.defaults()["kinds"]) == set(A.KINDS)
