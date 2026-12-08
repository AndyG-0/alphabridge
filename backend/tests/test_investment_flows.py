"""D13: SimpleFIN investment-account transactions become performance cash flows."""

from datetime import UTC, date, datetime

import pytest
import responses

import db
from models import CashFlow, NetWorthSnapshot, Transaction
from services import investment_flows
from tests.test_simplefin import ACCOUNTS_URL, _acct, _bridge_host, _connect, _links, _payload, _plan_account  # noqa: F401 (autouse fixture)

DAY = 86_400
T0 = int(datetime(2026, 11, 2, 12, tzinfo=UTC).timestamp())


@pytest.mark.parametrize(
    ("desc", "kind"),
    [
        ("CONTRIBUTION EMPLOYEE PRE-TAX", "contribution"),
        ("Employer Match", "contribution"),
        ("YOU BOUGHT VANGUARD TARGET 2045", "internal"),
        ("DIVIDEND RECEIVED FXAIX", "internal"),
        ("REINVESTMENT FXAIX", "internal"),
        ("Exchange Out", "internal"),
        ("RECORDKEEPING FEE", "internal"),
        ("PARTIAL DISTRIBUTION", "distribution"),
        ("Electronic Funds Transfer Received", "transfer"),
        ("TRANSFERRED FROM VS X12-345678-1", "transfer"),
        ("Something odd", None),
    ],
)
def test_classify(desc, kind):
    assert investment_flows.classify(desc) == kind


def _tx(i, desc, amount, when=T0):
    return {"id": f"t{i}", "posted": when, "amount": str(amount), "description": desc}


PLAN_TXS = [
    _tx(1, "CONTRIBUTION EMPLOYEE PRE-TAX", 750),
    _tx(2, "YOU BOUGHT FXAIX", -750),
    _tx(3, "DIVIDEND RECEIVED", 12.34),
    _tx(4, "Transfer out of Stable Value", -5000, T0 + DAY),  # a fund move inside the plan: both legs here
    _tx(5, "Transfer into Index Fund", 5000, T0 + DAY),
    _tx(6, "Electronic Funds Transfer Received", 2000, T0 + 2 * DAY),  # its other leg is in the linked checking account
    _tx(7, "PARTIAL DISTRIBUTION", -1000, T0 + 3 * DAY),
    _tx(8, "Mystery item", 3),
]
CHECKING = _acct("CHK-1", "Checking", 4000, org="Test Bank", transactions=[_tx(90, "ONLINE TRANSFER TO FIDELITY", -2000, T0 + DAY)])


def _plan_payload(txs=PLAN_TXS):
    return _payload(_acct("NB-1", "My 401k", 100_000, transactions=txs), CHECKING)


def _linked_sync(client, aid, payload):
    """First sync only creates the link; link it to the plan account, then sync again."""
    _connect(client, payload)
    client.post("/api/simplefin/sync")
    assert client.patch(f"/api/simplefin/links/{_links(client)['NB-1']['id']}", json={"account_id": aid}).status_code == 200
    return client.post("/api/simplefin/sync").get_json()


def _flows(client):
    with client.application.app_context():
        return sorted((f.on.isoformat(), f.amount, f.source) for f in db.session().query(CashFlow).all())


@responses.activate
def test_sync_records_only_money_crossing_the_boundary_once(client):
    aid = _plan_account(client)
    body = _linked_sync(client, aid, _plan_payload())
    cf = body["cash_flows"]
    assert (cf["added"], cf["internal"], cf["transfers_matched"], cf["unclassified"]) == (2, 4, 1, 1)
    assert _flows(client) == [("2026-11-02", 750.0, "simplefin"), ("2026-11-05", -1000.0, "simplefin")]
    with client.application.app_context():
        s = db.session()
        assert {f.account_id for f in s.query(CashFlow)} == {aid}
        assert s.query(Transaction).count() == 1  # the bank leg; plan activity is never spending
    again = client.post("/api/simplefin/sync").get_json()["cash_flows"]
    assert (again["added"], again["known"]) == (0, 2)
    assert len(_flows(client)) == 2


@responses.activate
def test_hand_entered_flow_is_not_counted_twice(client):
    aid = _plan_account(client)
    assert client.post("/api/cashflows", json={"on": "2026-11-03", "amount": 750, "note": "paycheck 401k"}).status_code == 201
    cf = _linked_sync(client, aid, _plan_payload([PLAN_TXS[0]]))["cash_flows"]
    assert (cf["added"], cf["manual_matches"]) == (0, 1)
    assert _flows(client) == [("2026-11-03", 750.0, "manual")]


@responses.activate
def test_deleted_synced_flow_stays_gone_and_unlinked_or_opted_out_accounts_add_nothing(client):
    aid = _plan_account(client)
    _linked_sync(client, aid, _plan_payload([PLAN_TXS[0]]))
    (row,) = client.get("/api/cashflows").get_json()
    assert (row["source"], row["account_id"]) == ("simplefin", aid)
    assert client.delete(f"/api/cashflows/{row['id']}").status_code == 204
    assert client.delete(f"/api/cashflows/{row['id']}").status_code == 404
    client.post("/api/simplefin/sync")
    assert client.get("/api/cashflows").get_json() == []
    assert _flows(client) == [("2026-11-02", 750.0, "ignored")]

    link = _links(client)["NB-1"]
    client.patch(f"/api/simplefin/links/{link['id']}", json={"import_transactions": False})
    responses.replace(responses.GET, ACCOUNTS_URL, json=_plan_payload([_tx(20, "CONTRIBUTION", 300)]))
    client.post("/api/simplefin/sync")
    assert len(_flows(client)) == 1


def test_performance_counts_synced_flows_and_skips_ignored(client, app, monkeypatch):
    with app.app_context():
        s = db.session()
        for d, v in ((date(2026, 10, 1), 1000.0), (date(2026, 12, 1), 1650.0)):
            s.add(NetWorthSnapshot(taken_at=datetime(d.year, d.month, d.day, 22), total=v, safe_core=v, satellite=0, dry_powder=0, liabilities=0))
        s.add(CashFlow(on=date(2026, 11, 2), amount=500.0, source="simplefin", ext_id="sf:NB-1:t1", note="contribution"))
        s.add(CashFlow(on=date(2026, 11, 3), amount=9999.0, source="ignored", ext_id="sf:NB-1:t2", note="removed"))
        s.commit()
    from services import market_data

    monkeypatch.setattr(market_data, "get_closes", lambda sym, *a, **k: [100.0 + i * 0.1 for i in range(900)])
    monkeypatch.setattr(market_data, "get_fundamentals", lambda sym, *a, **k: {})
    j = client.get("/api/performance").get_json()
    assert (j["flows"], j["flows_synced"]) == (1, 1)
    assert j["returns"]["twr"]["total"] == pytest.approx((1650 - 500) / 1000 - 1)


def test_rules_file_cites_a_source():
    r = investment_flows.rules()
    assert r["source_url"].startswith("https://") and r["verified"] is False
