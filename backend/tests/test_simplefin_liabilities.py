"""D12: SimpleFIN cards and loans keep Liability balances current."""

import responses

import db
from models import Account, ExternalAccountLink, Liability, NetWorthSnapshot, Transaction
from tests.test_simplefin import ACCOUNTS_URL, _acct, _bridge_host, _connect, _links, _payload  # noqa: F401 (autouse fixture)

CARD = _acct(
    "CARD-0001",
    "Sapphire Visa 4321",
    -1234.56,
    org="Chase",
    transactions=[
        {"id": "t1", "posted": 1_760_000_000, "amount": "-45.10", "description": "GROCER"},
    ],
)
LOAN = _acct("LOAN-0002", "Auto Loan", "-18000", org="Ally")


def _debt(client, **kw):
    with client.application.app_context():
        s = db.session()
        x = Liability(**{"name": "Chase Sapphire 4321", "kind": "CARD", "balance": 900.0, "apr": 0.24, "monthly_payment": 50.0, **kw})
        s.add(x)
        s.commit()
        return x.id


def _balance(client, lid):
    with client.application.app_context():
        return db.session().get(Liability, lid).balance


@responses.activate
def test_card_matched_by_last_four_keeps_its_rate_and_payment(client):
    lid = _debt(client)
    _connect(client, _payload(CARD))
    body = client.post("/api/simplefin/sync").get_json()
    assert body["row_errors"] == []
    link = _links(client)["CARD-0001"]
    assert (link["mode"], link["status"], link["liability_id"], link["account_id"]) == ("liability", "ok", lid, None)
    assert link["liability_name"] == "Chase Sapphire 4321"
    with client.application.app_context():
        s = db.session()
        x = s.get(Liability, lid)
        assert (x.balance, x.apr, x.monthly_payment) == (1234.56, 0.24, 50.0)
        assert s.query(Account).count() == 0  # a debt never becomes an account
        assert s.query(Transaction).count() == 1  # card spending is still imported
        assert s.query(NetWorthSnapshot).one().liabilities >= 1234.56


@responses.activate
def test_unmatched_debt_waits_then_one_click_creates_it(client):
    _connect(client, _payload(LOAN))
    client.post("/api/simplefin/sync")
    link = _links(client)["LOAN-0002"]
    assert (link["mode"], link["status"], link["liability_id"]) == ("liability", "skipped", None)
    r = client.patch(f"/api/simplefin/links/{link['id']}", json={"liability_id": "new"})
    assert r.status_code == 200, r.get_json()
    lid = r.get_json()["liability_id"]
    with client.application.app_context():
        x = db.session().get(Liability, lid)
        assert (x.name, x.kind, x.balance) == (link["label"], "AUTO", 18000.0)
    responses.replace(responses.GET, ACCOUNTS_URL, json=_payload(_acct("LOAN-0002", "Auto Loan", "-17650.25", org="Ally")))
    client.post("/api/simplefin/sync")
    assert _balance(client, lid) == 17650.25 and _links(client)["LOAN-0002"]["status"] == "ok"


@responses.activate
def test_credit_balance_owes_nothing_and_bad_ids_are_refused(client):
    lid = _debt(client)
    _connect(client, _payload(_acct("CARD-0001", "Sapphire Visa 4321", "25.00", org="Chase")))
    client.post("/api/simplefin/sync")
    link = _links(client)["CARD-0001"]
    assert link["mode"] == "drift_check" or link["mode"] == "cash"  # positive at first sight: not guessed a debt
    assert client.patch(f"/api/simplefin/links/{link['id']}", json={"liability_id": 999}).status_code in (400, 422)
    assert client.patch(f"/api/simplefin/links/{link['id']}", json={"liability_id": lid}).get_json()["mode"] == "liability"
    client.post("/api/simplefin/sync")
    assert _balance(client, lid) == 0.0


@responses.activate
def test_debt_skipped_before_liability_mode_is_moved_to_it(client):
    lid = _debt(client)
    _connect(client, _payload(CARD))
    with client.application.app_context():
        s = db.session()
        s.add(ExternalAccountLink(provider="simplefin", external_id="CARD-0001", label="Chase Sapphire Visa 4321", mode="cash", status="skipped", message=""))
        s.commit()
    client.post("/api/simplefin/sync")
    link = _links(client)["CARD-0001"]
    assert (link["mode"], link["liability_id"], link["status"]) == ("liability", lid, "ok")


@responses.activate
def test_switching_modes_clears_the_other_target(client):
    lid = _debt(client)
    _connect(client, _payload(CARD))
    client.post("/api/simplefin/sync")
    link = _links(client)["CARD-0001"]
    back = client.patch(f"/api/simplefin/links/{link['id']}", json={"mode": "ignore"}).get_json()
    assert (back["mode"], back["liability_id"]) == ("ignore", None)
    client.post("/api/simplefin/sync")
    assert _balance(client, lid) == 1234.56  # untouched since
    with client.application.app_context():
        s = db.session()
        s.delete(s.get(Liability, lid))
        s.commit()
    again = client.patch(f"/api/simplefin/links/{link['id']}", json={"mode": "liability"}).get_json()
    assert again["liability_id"] is None and again["status"] == "new"
