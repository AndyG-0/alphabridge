import base64
import time
from datetime import timedelta

import pytest
import responses

import db
from models import Account, Holding, Transaction
from services import simplefin

CLAIM = "https://bridge.example/simplefin/claim/TOK"
ACCESS = "https://user:s3cret-pw-Zq9@bridge.example/simplefin"


@pytest.fixture(autouse=True)
def _bridge_host(monkeypatch):
    monkeypatch.setenv("SIMPLEFIN_HOSTS", "bridge.example")
    # these tests sync back to back; the request budget has its own tests in test_simplefin_budget.py
    monkeypatch.setenv("SIMPLEFIN_MIN_INTERVAL_MINUTES", "0")
    monkeypatch.setenv("SIMPLEFIN_DAILY_BUDGET", "20")


TOKEN = base64.b64encode(CLAIM.encode()).decode()
PAYLOAD = {
    "errors": [],
    "accounts": [
        {"id": "ACT-111111", "name": "Checking", "org": {"name": "Test Bank"}, "currency": "USD", "balance": "1200.50"},
        {"id": "ACT-222222", "name": "Card", "org": {"name": "Test Bank"}, "currency": "USD", "balance": "-300.00"},
        {"id": "ACT-333333", "name": "Euro", "org": {"name": "Test Bank"}, "currency": "EUR", "balance": "10"},
    ],
}


@responses.activate
def test_connect_sync_and_status(client):
    responses.post(CLAIM, body=ACCESS)
    responses.get("https://bridge.example/simplefin/accounts", json=PAYLOAD)
    assert client.get("/api/simplefin").get_json()["connected"] is False
    assert client.post("/api/simplefin/connect", json={"setup_token": TOKEN}).status_code == 201
    r = client.post("/api/simplefin/sync")
    assert r.status_code == 200
    body = r.get_json()
    assert len(body["row_errors"]) == 1 and body["money_check"] == 1200.5  # the euro account; the card waits for a debt
    card = client.get("/api/simplefin").get_json()["links"][0]
    assert (card["label"].endswith("Card"), card["mode"], card["status"]) == (True, "liability", "skipped")
    with client.application.app_context():
        h = db.session().query(Holding).all()
        assert [(x.symbol, x.market_value) for x in h] == [("SF-111111", 1200.5)]
    # credentials were sent as basic auth, not in the stored status
    assert responses.calls[-1].request.headers["Authorization"].startswith("Basic ")
    assert client.get("/api/simplefin").get_json()["last_status"].startswith("ok")
    assert client.delete("/api/simplefin").status_code == 204
    assert client.get("/api/simplefin").get_json()["connected"] is False


@responses.activate
def test_access_url_stored_encrypted(client):
    responses.post(CLAIM, body=ACCESS)
    client.post("/api/simplefin/connect", json={"setup_token": TOKEN})
    with client.application.app_context():
        from models import SimpleFinConfig

        raw = db.session().query(SimpleFinConfig).one().access_url_encrypted
        assert "s3cret-pw-Zq9" not in raw and raw


@responses.activate
def test_claim_failure_and_bad_token(client):
    responses.post(CLAIM, status=403)
    assert client.post("/api/simplefin/connect", json={"setup_token": TOKEN}).status_code == 422
    assert client.post("/api/simplefin/connect", json={"setup_token": "!!notb64"}).status_code == 422
    assert client.post("/api/simplefin/connect", json={}).status_code == 400
    assert client.post("/api/simplefin/sync").status_code == 422


@responses.activate
def test_refused_access_message(client):
    responses.post(CLAIM, body=ACCESS)
    responses.get("https://bridge.example/simplefin/accounts", status=403)
    client.post("/api/simplefin/connect", json={"setup_token": TOKEN})
    r = client.post("/api/simplefin/sync")
    assert r.status_code == 422 and "reconnect" in r.get_json()["error"]


@responses.activate
def test_unreadable_balance_is_a_row_error(client):
    _connect(client, {"accounts": [{"id": "A1", "name": "x", "balance": "n/a"}]})
    body = client.post("/api/simplefin/sync").get_json()
    assert body["rows"] == 0 and body["row_errors"]
    assert client.get("/api/simplefin").get_json()["links"][0]["status"] == "skipped"


# --- account links, drift, freshness, transactions -------------------------------------------------------------

NOW = int(time.time())
ACCOUNTS_URL = "https://bridge.example/simplefin/accounts"


def _connect(client, payload):
    responses.post(CLAIM, body=ACCESS)
    responses.get(ACCOUNTS_URL, json=payload)
    assert client.post("/api/simplefin/connect", json={"setup_token": TOKEN}).status_code == 201


def _payload(*accounts, **extra):
    return {"errors": [], "accounts": list(accounts), **extra}


def _acct(ext_id, name, balance, org="Fidelity NetBenefits", bdate=NOW, **kw):
    return {"id": ext_id, "name": name, "org": {"name": org}, "currency": "USD", "balance": str(balance), "balance-date": bdate, **kw}


def _plan_account(client, value=100_000.0):
    with client.application.app_context():
        s = db.session()
        a = Account(name="My 401k", institution="FIDELITY_NETBENEFITS", tax_bucket="PRE_TAX_401K")
        s.add(a)
        s.flush()
        s.add(Holding(account_id=a.id, symbol="FXAIX", name="500 Index", shares=500, current_price=value / 500, market_value=value))
        s.commit()
        return a.id


def _links(client):
    return {x["external_id"]: x for x in client.get("/api/simplefin").get_json()["links"]}


@pytest.fixture
def alerts(monkeypatch):
    from services import notifier

    sent: list = []
    monkeypatch.setattr(notifier, "notify", lambda *a, **k: sent.append(a) or "discord")
    return sent


@responses.activate
def test_investment_account_is_not_turned_into_cash(client, alerts):
    _plan_account(client)
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 104_000)))
    body = client.post("/api/simplefin/sync").get_json()
    assert body["rows"] == 0  # nothing written: no duplicate cash account for a plan
    link = _links(client)["NB-401K"]
    assert link["mode"] == "drift_check" and link["account_id"] is None and link["status"] == "skipped"
    with client.application.app_context():
        assert db.session().query(Account).count() == 1


@responses.activate
def test_linked_drift_check_flags_drift_once_and_leaves_holdings(client, alerts):
    aid = _plan_account(client)
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 104_000)))
    client.post("/api/simplefin/sync")
    lid = _links(client)["NB-401K"]["id"]
    r = client.patch(f"/api/simplefin/links/{lid}", json={"account_id": aid})
    assert r.status_code == 200 and r.get_json()["status"] == "new"

    body = client.post("/api/simplefin/sync").get_json()
    link = _links(client)["NB-401K"]
    assert link["status"] == "drift" and link["drift_pct"] == pytest.approx(0.04)
    assert [x["external_id"] for x in body["attention"]] == ["NB-401K"]
    assert len(alerts) == 1 and "re-import" in alerts[0][3][0][1]
    with client.application.app_context():
        assert [(h.symbol, h.market_value) for h in db.session().query(Holding).filter_by(account_id=aid)] == [("FXAIX", 100_000.0)]

    client.post("/api/simplefin/sync")  # still drifting: no second alert
    assert len(alerts) == 1


@responses.activate
def test_drift_within_tolerance_is_ok(client, alerts):
    aid = _plan_account(client)
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 101_000)))
    client.post("/api/simplefin/sync")
    client.patch(f"/api/simplefin/links/{_links(client)['NB-401K']['id']}", json={"account_id": aid})
    client.post("/api/simplefin/sync")
    assert _links(client)["NB-401K"]["status"] == "ok" and not alerts


@responses.activate
def test_old_balance_date_is_stale(client, alerts):
    _connect(client, _payload(_acct("CHK-1", "Checking", 5_000, org="Chase", bdate=NOW - 10 * 86400)))
    client.post("/api/simplefin/sync")
    link = _links(client)["CHK-1"]
    assert link["status"] == "stale" and "10 days old" in link["message"]
    assert len(alerts) == 1


@responses.activate
def test_frozen_investment_balance_is_stale_even_with_fresh_date(client, alerts, monkeypatch):
    aid = _plan_account(client, 104_000)
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 104_000)))
    client.post("/api/simplefin/sync")
    client.patch(f"/api/simplefin/links/{_links(client)['NB-401K']['id']}", json={"account_id": aid})
    client.post("/api/simplefin/sync")
    assert _links(client)["NB-401K"]["status"] == "ok"

    later = simplefin._now() + timedelta(days=8)
    monkeypatch.setattr(simplefin, "_now", lambda: later)
    responses.replace(responses.GET, ACCOUNTS_URL, json=_payload(_acct("NB-401K", "401(k) Plan", 104_000, bdate=int(later.timestamp()))))
    client.post("/api/simplefin/sync")
    link = _links(client)["NB-401K"]
    assert link["status"] == "stale" and "hasn't moved" in link["message"]


@responses.activate
def test_bank_transactions_import_once(client, alerts):
    txs = [
        {"id": "T1", "posted": NOW - 86400, "amount": "-42.10", "description": "GROCERY STORE"},
        {"id": "T2", "posted": NOW - 2 * 86400, "amount": "2500.00", "description": "PAYROLL"},
        {"id": "T3", "posted": 0, "amount": "-9.99", "description": "PENDING THING", "pending": True},
    ]
    _connect(client, _payload(_acct("CHK-1", "Checking", 5_000, org="Chase", transactions=txs)))
    first = client.post("/api/simplefin/sync").get_json()
    assert first["transactions"] == {"added": 2, "duplicates": 0}
    second = client.post("/api/simplefin/sync").get_json()
    assert second["transactions"] == {"added": 0, "duplicates": 2}
    # a start-date was sent so transactions come back; balances-only is not
    assert "start-date=" in responses.calls[-1].request.url and "balances-only" not in responses.calls[-1].request.url
    with client.application.app_context():
        assert db.session().query(Transaction).count() == 2


@responses.activate
def test_transactions_can_be_turned_off(client):
    _connect(client, _payload(_acct("CHK-1", "Checking", 5_000, org="Chase", transactions=[{"id": "T1", "posted": NOW, "amount": "-1"}])))
    client.post("/api/simplefin/sync")
    client.patch(f"/api/simplefin/links/{_links(client)['CHK-1']['id']}", json={"import_transactions": False})
    with client.application.app_context():
        db.session().query(Transaction).delete()
        db.session().commit()
    assert client.post("/api/simplefin/sync").get_json()["transactions"]["added"] == 0


@responses.activate
def test_cash_link_to_existing_account_does_not_duplicate(client):
    with client.application.app_context():
        s = db.session()
        a = Account(name="Joint Checking", institution="CHASE", tax_bucket="CASH")
        s.add(a)
        s.commit()
        aid = a.id
    _connect(client, _payload(_acct("CHK-1", "Checking", 5_000, org="Chase")))
    client.post("/api/simplefin/sync")  # first sync creates "Chase Checking" (pre-link behaviour for banks)
    lid = _links(client)["CHK-1"]["id"]
    client.patch(f"/api/simplefin/links/{lid}", json={"account_id": aid})
    responses.replace(responses.GET, ACCOUNTS_URL, json=_payload(_acct("CHK-1", "Checking", 5_100, org="Chase")))
    client.post("/api/simplefin/sync")
    with client.application.app_context():
        h = db.session().query(Holding).filter_by(account_id=aid).one()
        assert (h.symbol, h.market_value) == ("SF-CHK-1", 5_100.0)


@responses.activate
def test_legacy_sf_account_is_relinked_as_cash(client):
    with client.application.app_context():
        s = db.session()
        a = Account(name="Fidelity NetBenefits 401(k) Plan", institution="OTHER")
        s.add(a)
        s.flush()
        s.add(Holding(account_id=a.id, symbol="SF-NB401K", shares=1, current_price=1, market_value=1, asset_class="MONEY_MARKET"))
        s.commit()
        aid = a.id
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 104_000)))
    client.post("/api/simplefin/sync")
    link = _links(client)["NB-401K"]
    assert link["account_id"] == aid and link["mode"] == "cash" and link["status"] == "ok"


@responses.activate
def test_holdings_mode_uses_bridge_positions_with_cash_remainder(client):
    aid = _plan_account(client)
    positions = [{"symbol": "fxaix", "shares": "400", "market_value": "90000", "cost_basis": "60000", "description": "500 Index"}]
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 95_000, extra={"holdings": positions})))
    client.post("/api/simplefin/sync")
    client.patch(f"/api/simplefin/links/{_links(client)['NB-401K']['id']}", json={"account_id": aid, "mode": "holdings"})
    client.post("/api/simplefin/sync")
    with client.application.app_context():
        got = {h.symbol: (h.shares, h.market_value, h.cost_basis_total) for h in db.session().query(Holding).filter_by(account_id=aid)}
    assert got == {"FXAIX": (400.0, 90_000.0, 60_000.0), "SF-CASH": (5_000.0, 5_000.0, 0.0)}


@responses.activate
def test_holdings_mode_without_positions_falls_back_to_drift(client):
    aid = _plan_account(client)
    _connect(client, _payload(_acct("NB-401K", "401(k) Plan", 100_500)))
    client.post("/api/simplefin/sync")
    client.patch(f"/api/simplefin/links/{_links(client)['NB-401K']['id']}", json={"account_id": aid, "mode": "holdings"})
    client.post("/api/simplefin/sync")
    link = _links(client)["NB-401K"]
    assert link["status"] == "ok" and link["message"].startswith("SimpleFIN sent no positions")


@responses.activate
def test_v2_connections_and_error_objects(client):
    acct = {"id": "CHK-9", "name": "Savings", "conn_id": "C1", "currency": "USD", "balance": "10", "balance-date": NOW}
    errs = [{"code": "con.auth", "msg": "Ally needs attention"}]
    _connect(client, {"errlist": errs, "connections": [{"conn_id": "C1", "name": "Ally Bank"}], "accounts": [acct]})
    body = client.post("/api/simplefin/sync").get_json()
    assert "SimpleFIN: Ally needs attention" in body["warnings"]
    assert _links(client)["CHK-9"]["label"] == "Ally Bank Savings"


@responses.activate
def test_link_update_validation(client):
    _connect(client, _payload(_acct("CHK-1", "Checking", 5, org="Chase")))
    client.post("/api/simplefin/sync")
    lid = _links(client)["CHK-1"]["id"]
    assert client.patch(f"/api/simplefin/links/{lid}", json={"mode": "everything"}).status_code == 400
    assert client.patch(f"/api/simplefin/links/{lid}", json={"account_id": 9999}).status_code == 400
    assert client.patch("/api/simplefin/links/9999", json={"mode": "ignore"}).status_code == 404
    assert client.patch(f"/api/simplefin/links/{lid}", json={"mode": "ignore"}).get_json()["mode"] == "ignore"
    client.post("/api/simplefin/sync")
    assert _links(client)["CHK-1"]["status"] == "skipped"


@responses.activate
def test_links_survive_disconnect(client):
    _connect(client, _payload(_acct("CHK-1", "Checking", 5, org="Chase")))
    client.post("/api/simplefin/sync")
    client.delete("/api/simplefin")
    st = client.get("/api/simplefin").get_json()
    assert st["connected"] is False and len(st["links"]) == 1


def test_scheduler_noop_when_disconnected(app):
    from services import scheduler

    scheduler.simplefin_sync(app)
    assert scheduler.RUNS["simplefin_sync"]["status"] == "ok"
    pytest.importorskip("responses")


@pytest.mark.parametrize(
    "host",
    [
        "http://bridge.example/c",
        "https://localhost/c",
        "https://127.0.0.1/c",
        "https://10.0.0.5/c",
        "https://intranet/c",
        "https://nas.local/c",
        "https://evil.example/c",
        "https://bridge.example:8443/c",
        "https://u:p@bridge.example/c",
        "https://simplefin.org.evil.example/c",
        "https://evilsimplefin.org/c",
        "http://beta-bridge.simplefin.org/c",
    ],
)
def test_claim_rejects_internal_hosts(host):
    with pytest.raises(ValueError):
        simplefin._check_public_https(host)


@pytest.mark.parametrize("url", ["https://beta-bridge.simplefin.org/simplefin/claim/demo", "https://bridge.simplefin.org/simplefin/claim/x"])
def test_claim_accepts_hosted_bridge(url):
    assert simplefin._check_public_https(url) == url


@responses.activate
@pytest.mark.parametrize(
    "access",
    ["https://u:p@169.254.169.254/latest", "http://u:p@bridge.example/simplefin", "https://u:p@bridge.example:8443/simplefin", "https://u:p@evil.example/sf"],
)
def test_claim_rejects_access_url_off_simplefin(access):
    responses.post(CLAIM, body=access)
    with pytest.raises(ValueError, match=r"access URL|claim failed"):
        simplefin.claim(TOKEN)


def test_fetch_refuses_stored_access_url_off_simplefin():
    with responses.RequestsMock() as rsps:  # no request may be made
        with pytest.raises(ValueError, match="access URL"):
            simplefin.fetch_accounts("https://u:p@10.0.0.5/simplefin")
        assert len(rsps.calls) == 0


@responses.activate
def test_redirects_are_not_followed():
    responses.post(CLAIM, status=302, headers={"Location": "https://internal.example/x"})
    with pytest.raises(ValueError, match="claim failed"):
        simplefin.claim(TOKEN)
    responses.get("https://bridge.example/simplefin/accounts", status=302, headers={"Location": "https://internal.example/x"})
    with pytest.raises(ValueError, match="redirect"):
        simplefin.fetch_accounts(ACCESS)
    assert all("internal.example" not in c.request.url for c in responses.calls)


def test_quota_pause_alert_arguments(app, monkeypatch):
    from services import notifier

    sent = []
    monkeypatch.setattr(notifier, "notify", lambda *a, **k: sent.append(a))
    with app.app_context():
        simplefin._pause(simplefin._config(), "SimpleFIN answered 429")
    title, body, kind = sent[0][:3]
    assert title == "SimpleFIN syncing paused" and kind == "warn" and "429" in body
