from datetime import date, datetime

import pytest

import db
from models import Account, ExternalAccountLink, Holding, IngestionLog, SimpleFinConfig
from services import actions, freshness

TODAY = date(2026, 10, 31)
OLD_IMPORT = datetime(2026, 8, 1)  # 91 days before TODAY: past every nudge age


def _account(s, name, bucket="TAXABLE_BROKERAGE", value=1000.0, imported=OLD_IMPORT, parser="csv", **kw):
    a = Account(name=name, institution=kw.pop("institution", "FIDELITY_RETAIL"), tax_bucket=bucket, **kw)
    s.add(a)
    s.flush()
    s.add(Holding(account_id=a.id, symbol="VTI", shares=1, current_price=value, market_value=value))
    if imported:
        s.add(IngestionLog(filename="x", account_id=a.id, parser=parser, status="OK", created_at=imported))
    s.flush()
    return a


def _connect(s, last_sync=datetime(2026, 10, 31, 6)):
    s.add(SimpleFinConfig(access_url_encrypted="encrypted-url", last_sync=last_sync))  # only its presence matters here


def _link(s, a, mode, status, balance_date=datetime(2026, 10, 30), drift_pct=None, ext="ACT-1"):
    s.add(ExternalAccountLink(external_id=ext, label=a.name, account_id=a.id, mode=mode, status=status, balance_date=balance_date, drift_pct=drift_pct))


def _by_name(s):
    return {r["account_name"]: r for r in freshness.account_freshness(s, TODAY)}


def test_file_import_ages_by_cadence(app):
    s = db.session()
    _account(s, "Old brokerage")
    _account(s, "Recent brokerage", imported=datetime(2026, 10, 20))  # 11 days: past the 7-day cadence, not the nudge
    _account(s, "Plan", bucket="PRE_TAX_401K", imported=datetime(2026, 10, 20), is_restricted_plan=True)
    _account(s, "Scan", parser="ally_bank_pdf", bucket="CASH_MMF", imported=datetime(2026, 10, 29))
    _account(s, "Typed in", imported=None)
    s.commit()
    r = _by_name(s)
    assert r["Old brokerage"]["status"] == "stale" and r["Old brokerage"]["source"] == "file"
    assert r["Old brokerage"]["login_url"] and r["Old brokerage"]["export_steps"]
    assert r["Recent brokerage"]["status"] == "due"
    assert r["Plan"]["status"] == "fresh" and r["Plan"]["cadence_days"] == 30
    assert r["Scan"]["source"] == "pdf" and r["Scan"]["status"] == "fresh"
    assert r["Typed in"]["status"] == "manual"
    assert [i["title"] for i in actions.stale_statement_items(s, TODAY)] == ["Refresh Old brokerage"]


@pytest.mark.parametrize("mode", ["drift_check", "holdings"])
def test_simplefin_confirmed_investment_is_fresh(app, mode):
    """A 401(k) imported months ago whose total SimpleFIN confirms is not asked for a refresh."""
    s = db.session()
    _connect(s)
    a = _account(s, "401k", bucket="PRE_TAX_401K", is_restricted_plan=True)
    _link(s, a, mode, "ok", drift_pct=0.01)
    s.commit()
    r = _by_name(s)["401k"]
    assert (r["status"], r["source"]) == ("fresh", "file+simplefin")
    assert r["positions_as_of"].startswith("2026-08-01")
    assert actions.stale_statement_items(s, TODAY) == []


def test_unchanged_cash_balance_synced_is_fresh(app):
    """apply_parse skips an unchanged account without logging, so a savings balance that never moves has only its old CSV
    import on record; the link, not the import log, decides."""
    s = db.session()
    _connect(s)
    a = _account(s, "Savings", bucket="CASH_MMF")
    _link(s, a, "cash", "ok")
    s.commit()
    r = _by_name(s)["Savings"]
    assert (r["status"], r["source"], r["as_of"]) == ("fresh", "simplefin", "2026-10-30T00:00:00")
    assert actions.stale_statement_items(s, TODAY) == []


def test_holdings_mode_with_positions_is_simplefin_fed(app):
    s = db.session()
    _connect(s)
    a = _account(s, "Brokerage")
    _link(s, a, "holdings", "ok", drift_pct=None)
    s.commit()
    assert _by_name(s)["Brokerage"]["source"] == "simplefin"


def test_stale_link_asks_for_reconnect(app):
    s = db.session()
    _connect(s)
    a = _account(s, "401k", bucket="PRE_TAX_401K", is_restricted_plan=True)
    _link(s, a, "drift_check", "stale")
    b = _account(s, "Checking", bucket="CASH_MMF", imported=None)
    _link(s, b, "cash", "ok", balance_date=datetime(2026, 10, 1), ext="ACT-2")  # sync says ok, but the date is a month old
    s.commit()
    r = _by_name(s)
    assert r["401k"]["status"] == "reconnect" and r["Checking"]["status"] == "reconnect"
    items = actions.stale_statement_items(s, TODAY)
    assert sorted(i["key"] for i in items) == sorted(f"reconnect:{x.id}:2026-10" for x in (a, b))
    assert all(i["title"].startswith("Reconnect") and i["where"] == "/settings" for i in items)
    assert all(i["priority"] < actions.rules()["notify_priority"] for i in items)  # the sync already alerted


def test_drift_asks_for_positions(app):
    s = db.session()
    _connect(s)
    a = _account(s, "Brokerage", value=10000)
    _link(s, a, "drift_check", "drift", drift_pct=0.042)
    s.commit()
    (it,) = actions.stale_statement_items(s, TODAY)
    assert it["kind"] == "drift" and it["key"] == f"drift:{a.id}:2026-10"
    assert "+4.2%" in it["title"]


@pytest.mark.parametrize("status", ["skipped", "new"])
def test_unusable_link_falls_back_to_import_age(app, status):
    s = db.session()
    _connect(s)
    a = _account(s, "Brokerage")
    _link(s, a, "drift_check", status)
    s.commit()
    assert _by_name(s)["Brokerage"]["status"] == "stale"


def test_disconnected_simplefin_is_ignored(app):
    s = db.session()
    a = _account(s, "401k")
    _link(s, a, "drift_check", "ok")
    s.commit()
    assert _by_name(s)["401k"]["status"] == "stale"


def test_route_and_report(client):
    s = db.session()
    _account(s, "Old brokerage")
    s.commit()
    body = client.get("/api/portfolio/freshness").get_json()
    assert body["counts"] == {"stale": 1} and body["attention"] == 1
    assert body["accounts"][0]["account_class"] == "brokerage"


def test_stale_reminders_go_out_as_one_digest(app, monkeypatch):
    from routes._helpers import get_profile
    from services import notifier

    s = db.session()
    _account(s, "Old brokerage")
    _account(s, "Old IRA")
    s.commit()
    sent = []
    monkeypatch.setattr(notifier, "notify", lambda *a, **k: sent.append(a) or "discord")
    items = actions.stale_statement_items(s, TODAY)
    assert all(i["priority"] < actions.rules()["notify_priority"] for i in items)
    assert sorted(actions.notify_new(s, get_profile(), TODAY, items=items)) == sorted(i["key"] for i in items)
    assert actions.notify_new(s, get_profile(), TODAY, items=items) == []  # once per key (one a month)
    ((title, _detail, _kind, fields),) = sent
    assert title == "2 accounts need a fresh export"
    assert sorted(f[0] for f in fields) == ["Old IRA", "Old brokerage"]
    assert fields[0][1] == "The last import was 91 days ago"
