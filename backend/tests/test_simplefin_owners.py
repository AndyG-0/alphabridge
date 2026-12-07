"""Same-named SimpleFIN accounts (often two spouses' accounts at one bank): never merged, named apart by the owner set on Portfolio."""

import base64

import pytest
import responses

import db
from models import Account, ExternalAccountLink, UserProfile
from services import simplefin

CLAIM = "https://bridge.example/simplefin/claim/TOK"
ACCESS = "https://user:pw@bridge.example/simplefin"
ACCOUNTS = "https://bridge.example/simplefin/accounts"
TOKEN = base64.b64encode(CLAIM.encode()).decode()


def _acct(i, conn, bal, name="Savings"):
    return {"id": f"ACT-{i}", "name": name, "conn_id": conn, "org": {"name": "Ally Bank"}, "currency": "USD", "balance": str(bal)}


PAYLOAD = {
    "errors": [],
    "connections": [{"conn_id": "C-ME", "name": "Ally Bank"}, {"conn_id": "C-SPOUSE", "name": "Ally Bank"}],
    "accounts": [_acct("A1111", "C-ME", 100), _acct("B2222", "C-SPOUSE", 250), _acct("C3333", "C-SPOUSE", 40, "Checking")],
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SIMPLEFIN_HOSTS", "bridge.example")
    monkeypatch.setenv("SIMPLEFIN_MIN_INTERVAL_MINUTES", "0")
    monkeypatch.setenv("SIMPLEFIN_DAILY_BUDGET", "20")


def _connect(client, payload=PAYLOAD):
    responses.post(CLAIM, body=ACCESS)
    responses.get(ACCOUNTS, json=payload)
    assert client.post("/api/simplefin/connect", json={"setup_token": TOKEN}).status_code == 201
    assert client.post("/api/simplefin/sync").status_code == 200


def _links(client):
    return {x["external_id"]: x for x in client.get("/api/simplefin").get_json()["links"]}


def _balances():
    s = db.session()
    return sorted((a.name, a.owner, round(sum(h.market_value for h in a.holdings), 2)) for a in s.query(Account))


@responses.activate
def test_same_named_accounts_get_their_own_accounts(client):
    _connect(client)
    assert _balances() == [
        ("Ally Bank Checking", "SELF", 40.0),
        ("Ally Bank Savings · ending 1111", "SELF", 100.0),
        ("Ally Bank Savings · ending 2222", "SELF", 250.0),
    ]
    links = _links(client)
    assert links["ACT-A1111"]["ambiguous"] and not links["ACT-C3333"]["ambiguous"]
    assert links["ACT-A1111"]["account_id"] != links["ACT-B2222"]["account_id"]
    client.post("/api/simplefin/sync")
    assert len(_balances()) == 3  # a second sync reuses them


@responses.activate
def test_names_follow_the_owner_set_on_portfolio(client):
    with client.application.app_context():
        s = db.session()
        p = s.query(UserProfile).first() or UserProfile()
        p.name, p.spouse_name = "Andy", "Sam"
        s.add(p)
        s.commit()
    _connect(client)
    links = _links(client)
    with client.application.app_context():
        s = db.session()
        s.get(Account, links["ACT-B2222"]["account_id"]).owner = "SPOUSE"  # what Portfolio's owner picker does
        s.commit()
    links = _links(client)
    assert links["ACT-A1111"]["display_name"] == "Ally Bank Savings (Andy)" and not links["ACT-A1111"]["ambiguous"]
    assert links["ACT-B2222"]["display_name"] == "Ally Bank Savings (Sam)" and links["ACT-B2222"]["account_owner"] == "SPOUSE"
    assert links["ACT-C3333"]["display_name"] == "Ally Bank Checking (Andy)"


@responses.activate
def test_accounts_merged_before_the_fix_are_split(client):
    _connect(client)
    with client.application.app_context():
        s = db.session()
        a1 = s.query(ExternalAccountLink).filter_by(external_id="ACT-A1111").one()
        b2 = s.query(ExternalAccountLink).filter_by(external_id="ACT-B2222").one()
        merged = s.get(Account, a1.account_id)
        for h in s.get(Account, b2.account_id).holdings:  # what the old name match did: both balances in one account
            h.account_id = merged.id
        b2.account_id = merged.id  # (its old, now empty account stays behind)
        s.commit()
    body = client.post("/api/simplefin/sync").get_json()
    assert any("split Ally Bank Savings into 2 accounts" in w for w in body["warnings"])
    assert sorted(bal for _, _, bal in _balances() if bal) == [40.0, 100.0, 250.0]
    links = _links(client)
    assert links["ACT-A1111"]["account_id"] != links["ACT-B2222"]["account_id"]
    assert not any("split" in w for w in client.post("/api/simplefin/sync").get_json()["warnings"])


def test_display_names_stay_unique_when_ids_end_alike(app):
    with app.app_context():
        links = [ExternalAccountLink(id=i, external_id=e, label="Bank 401k") for i, e in ((1, "XX-001234"), (2, "YY-991234"), (3, "ZZ-5"))]
        names = simplefin.display_names(links, db.session())
        assert len(set(names.values())) == 3 and names[3] == "Bank 401k · ending ZZ-5"
