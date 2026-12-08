"""D14: recurring charges and income from transactions."""

import random
from datetime import date, timedelta

import pytest

import db
from models import Transaction
from routes._helpers import get_profile
from services import actions, recurring

TODAY = date(2026, 12, 7)
_n = 0


def _add(s, day, desc, amount, category="", dup_state=""):
    global _n
    _n += 1
    s.add(Transaction(tx_date=day, description=desc, amount=amount, category=category, tx_hash=f"h{_n}", source="simplefin", dup_state=dup_state))


def _series(s, desc, amount, start, step, n, category="", jitter=0, amounts=None):
    rnd = random.Random(desc)
    for i in range(n):
        _add(s, start + timedelta(days=step * i + rnd.randint(-jitter, jitter)), f"{desc} #{1000 + i}", amounts[i] if amounts else amount, category)


def _report(app):
    with app.app_context():
        return recurring.report(get_profile(), TODAY)


def _by(rep):
    return {x["payee"]: x for x in rep["items"]}


def test_payee_normalization():
    assert recurring.payee("NETFLIX.COM 866-579-7172 CA") == "netflix ca"
    assert recurring.payee("POS DEBIT SPOTIFY USA 1234") == "spotify usa"
    assert recurring.payee("SQ *BLUE BOTTLE #0021") == "blue bottle"


def test_cadences_amounts_and_noise(app):
    with app.app_context():
        s = db.session()
        _series(s, "NETFLIX", -15.49, date(2026, 6, 3), 30, 7, "discretionary", jitter=1)
        _series(s, "ACME PAYROLL", 2400.0, date(2026, 8, 7), 14, 9, "income")
        _series(s, "YMCA", -12.0, date(2026, 9, 1), 7, 14, jitter=1)
        _series(s, "ROAD ASSIST", -110.0, date(2026, 3, 10), 91, 3, jitter=2)
        _series(s, "AMAZON PRIME", -139.0, date(2024, 12, 20), 365, 2)
        _series(s, "CITY UTILITIES", -80.0, date(2026, 7, 15), 30, 5, "housing", amounts=[-62, -95, -80, -71, -101])
        _series(s, "GROCER", -50.0, date(2026, 9, 1), 3, 25, "food", amounts=[-(20 + 7 * i) for i in range(25)])  # frequent but varied: not a bill
        for d in (date(2026, 9, 2), date(2026, 9, 25), date(2026, 11, 30)):
            _add(s, d, "RANDOM SHOP", -40.0)  # irregular gaps
        _series(s, "ONLINE TRANSFER TO SAVINGS", -500.0, date(2026, 7, 1), 30, 5, "transfer")  # transfers never count
        s.commit()
    rep = _report(app)
    got = {k: (v["cadence"], v["kind"]) for k, v in _by(rep).items()}
    assert got == {
        "netflix": ("monthly", "charge"),
        "acme payroll": ("biweekly", "income"),
        "ymca": ("weekly", "charge"),
        "road assist": ("quarterly", "charge"),
        "amazon prime": ("annual", "charge"),
        "city utilities": ("monthly", "charge"),  # housing bills may vary more
    }
    n = _by(rep)["netflix"]
    assert (n["typical_amount"], n["annualized"], n["monthly"]) == (15.49, pytest.approx(185.88), pytest.approx(15.49))
    assert n["next_expected"] > n["last_date"] and n["status"] == "active"
    assert rep["totals"]["income_monthly"] == pytest.approx(2400 * 26 / 12)


def test_flags_new_price_increase_missed_income_and_ended(app):
    with app.app_context():
        s = db.session()
        _series(s, "STREAMCO", -10.0, date(2026, 5, 5), 30, 7, amounts=[-10, -10, -10, -10, -10, -10, -13])
        _series(s, "NEWAPP", -4.99, date(2026, 9, 20), 30, 3)
        _series(s, "WIDGET PAYROLL", 1800.0, date(2026, 9, 4), 14, 6, "income")  # last 2026-11-13; due 11-27, now 10 days late
        _series(s, "OLD GYM", -30.0, date(2025, 11, 1), 30, 5)  # stopped in March
        s.commit()
    rep = _report(app)
    by = _by(rep)
    assert by["streamco"]["flags"]["price_increase"] and by["streamco"]["previous_typical"] == 10.0
    assert by["newapp"]["flags"]["new"] and not by["streamco"]["flags"]["new"]
    assert by["widget payroll"]["status"] == "late" and by["widget payroll"]["flags"]["missed_income"]
    assert by["old gym"]["status"] == "ended" and rep["items"][-1]["payee"] == "old gym"
    assert rep["flags"] == {"new": ["newapp"], "price_increase": ["streamco"], "missed_income": ["widget payroll"]}
    assert "old gym" not in [x for v in rep["flags"].values() for x in v]
    assert rep["totals"]["count_charges"] == 2  # ended ones are not counted

    with app.app_context():
        items = {i["kind"]: i for i in actions.recurring_items(db.session(), get_profile(), TODAY)}
    assert set(items) == {"missed_income", "price_increase", "new_recurring"}
    assert items["missed_income"]["priority"] >= actions.rules()["notify_priority"]
    assert items["new_recurring"]["priority"] < items["price_increase"]["priority"] < actions.rules()["notify_priority"]
    assert "$10.00 to $13.00" in items["price_increase"]["title"]


def test_hidden_duplicates_do_not_make_a_series(app):
    with app.app_context():
        s = db.session()
        for i in range(3):
            _add(s, date(2026, 9, 1) + timedelta(days=30 * i), "GYMPASS", -20.0, dup_state="" if i == 0 else "auto")
        s.commit()
    assert _report(app)["items"] == []


def test_savings_rate_and_route(app, client):
    with app.app_context():
        s = db.session()
        for m in (9, 10, 11):
            _add(s, date(2026, m, 1), "ACME PAYROLL", 5000.0, "income")
            _add(s, date(2026, m, 15), "ACME PAYROLL", 5000.0, "income")
            _add(s, date(2026, m, 5), "RENT CO", -3000.0, "housing")
            _add(s, date(2026, m, 20), "GROCER", -1000.0, "food")
        _add(s, date(2026, 12, 2), "GROCER", -999.0, "food")  # current month is partial: left out
        s.commit()
    sv = _report(app)["savings"]
    assert sv["months"] == ["2026-09", "2026-10", "2026-11"]
    assert (sv["income_monthly_avg"], sv["spend_monthly_avg"], sv["savings_rate"]) == (10000.0, 4000.0, 0.6)
    j = client.get("/api/spending/recurring").get_json()
    assert set(j) >= {"items", "totals", "flags", "savings"}


def test_price_change_resets_typical_and_ages_out(app):
    with app.app_context():
        s = db.session()
        _series(s, "STREAMCO", -15.49, date(2026, 1, 3), 30, 11, amounts=[-15.49] * 8 + [-17.99] * 3)
        _series(s, "OLDHIKE", -9.0, date(2025, 6, 3), 30, 18, amounts=[-9.0] * 6 + [-12.0] * 12)  # raised a year ago
        s.commit()
    by = _by(_report(app))
    sc = by["streamco"]
    assert (sc["typical_amount"], sc["previous_typical"], sc["changed_on"]) == (17.99, 15.49, "2026-08-31")
    assert sc["annualized"] == pytest.approx(17.99 * 12) and sc["flags"]["price_increase"]
    assert by["oldhike"]["typical_amount"] == 12.0 and not by["oldhike"]["flags"]["price_increase"]
