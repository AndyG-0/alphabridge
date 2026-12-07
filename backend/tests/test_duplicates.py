"""Cross-source duplicate transactions: the same purchase from a bank CSV and from SimpleFIN."""

from datetime import date

import db
from models import Transaction
from services import transactions


def _file(*rows):
    return transactions.import_rows([{"tx_date": d, "description": desc, "amount": amt, "account_label": "Chase"} for d, desc, amt in rows])


def _sf(*rows):
    return transactions.import_rows(
        [{"tx_date": d, "description": desc, "amount": amt, "account_label": "Chase Checking", "ext_id": f"sf:a:{i}"} for i, (d, desc, amt) in enumerate(rows)]
    )


def _state():
    return {t.description: (t.dup_state, t.duplicate_of is not None) for t in db.session().query(Transaction)}


def test_clear_cross_source_copy_is_hidden_and_spend_counts_once(client):
    _file((date(2026, 10, 3), "AMAZON MKTPL*2K3J4 Amzn.com/bill WA", -42.17), (date(2026, 10, 5), "SHELL OIL 123", -50.0))
    r = _sf((date(2026, 10, 4), "Amazon Marketplace", -42.17), (date(2026, 10, 5), "Shell", -50.0))
    assert r["added"] == 2 and r["cross_source_duplicates"] == {"auto": 2, "suspect": 0}
    st = _state()
    assert st["Amazon Marketplace"] == ("auto", True) and st["AMAZON MKTPL*2K3J4 Amzn.com/bill WA"] == ("", False)
    spend = transactions.monthly_spend(transactions.live(db.session().query(Transaction)).all())
    assert round(sum(spend["2026-10"].values()), 2) == 92.17


def test_ambiguous_match_waits_for_the_user(client):
    _file((date(2026, 10, 3), "VENMO PAYMENT", -20.0), (date(2026, 10, 4), "VENMO PAYMENT 2", -20.0))
    r = _sf((date(2026, 10, 4), "Venmo", -20.0))
    assert r["cross_source_duplicates"] == {"auto": 0, "suspect": 1}
    d = transactions.list_duplicates()
    assert d["suspect_count"] == 1 and d["suspect_spend"] == 20.0 and d["pairs"][0]["original"]["source"] == "file"
    assert "1 day(s) apart" in d["pairs"][0]["reason"] or "0 day(s) apart" in d["pairs"][0]["reason"]


def test_unlike_descriptions_are_only_suspects(client):
    _file((date(2026, 10, 3), "TARGET 00012", -15.0))
    assert _sf((date(2026, 10, 3), "Starbucks", -15.0))["cross_source_duplicates"] == {"auto": 0, "suspect": 1}


def test_real_repeats_are_left_alone(client):
    # two coffees in one file, two different syncs from the bridge, and a same-text repeat a few days apart in two files
    _file((date(2026, 10, 3), "BLUE BOTTLE", -5.5), (date(2026, 10, 3), "BLUE BOTTLE", -5.5))
    _sf((date(2026, 10, 10), "Lunch place", -12.0))
    transactions.import_rows([{"tx_date": date(2026, 10, 11), "description": "Lunch place", "amount": -12.0, "account_label": "x", "ext_id": "sf:a:99"}])
    _file((date(2026, 10, 20), "NETFLIX", -15.49))
    _file((date(2026, 10, 22), "NETFLIX", -15.49))
    assert all(state == "" for state, _ in _state().values())


def test_different_amount_or_far_apart_never_match(client):
    _file((date(2026, 10, 3), "Whole Foods", -80.0), (date(2026, 10, 3), "Costco", -99.0))
    assert _sf((date(2026, 10, 3), "Whole Foods", -80.01), (date(2026, 10, 9), "Costco", -99.0))["cross_source_duplicates"] == {"auto": 0, "suspect": 0}


def test_each_original_pairs_once(client):
    _file((date(2026, 10, 3), "UBER TRIP", -9.0))
    _sf((date(2026, 10, 3), "Uber", -9.0), (date(2026, 10, 4), "Uber trip", -9.0))
    states = sorted(t.dup_state for t in db.session().query(Transaction).filter_by(source="simplefin"))
    assert states == ["", "suspect"]  # two bridge rows, one CSV row: only one can be its copy, and it isn't clear which


def test_resolve_merge_keep_and_undo(client):
    _file((date(2026, 10, 3), "TARGET 00012", -15.0))
    _sf((date(2026, 10, 3), "Starbucks", -15.0))
    tid = transactions.list_duplicates()["pairs"][0]["id"]
    r = client.post(f"/api/spending/duplicates/{tid}", json={"action": "merge"})
    assert r.status_code == 200 and r.get_json()["state"] == "confirmed"
    assert transactions.list_duplicates()["hidden_count"] == 1
    assert client.post(f"/api/spending/duplicates/{tid}", json={"action": "keep"}).get_json()["state"] == "distinct"
    assert transactions.find_duplicates() == {"auto": 0, "suspect": 0}  # a "keep" decision is not suggested again
    assert len(transactions.live(db.session().query(Transaction)).all()) == 2
    assert client.post(f"/api/spending/duplicates/{tid}", json={"action": "nope"}).status_code == 400
    assert client.post("/api/spending/duplicates/9999", json={"action": "keep"}).status_code == 404


def test_user_category_moves_to_the_row_that_stays(client):
    _file((date(2026, 10, 3), "TARGET 00012", -15.0))
    _sf((date(2026, 10, 3), "Starbucks", -15.0))
    copy = db.session().query(Transaction).filter_by(source="simplefin").one()
    transactions.set_category(copy.id, "food")  # labelled while still a suspect, then merged
    transactions.resolve_duplicate(copy.id, "merge")
    kept = transactions.live(db.session().query(Transaction)).one()
    assert kept.source == "file" and (kept.category, kept.category_source) == ("food", "user")


def test_routes_and_actuals_report_duplicates(client):
    _file((date(2026, 10, 3), "TARGET 00012", -15.0))
    _sf((date(2026, 10, 3), "Starbucks", -15.0))
    body = client.get("/api/spending/duplicates").get_json()
    assert body["suspect_count"] == 1 and body["rules"]["window_days"] == 3
    a = client.get("/api/spending/actuals").get_json()
    assert a["possible_duplicates"] == 1 and a["hidden_duplicates"] == 0
    assert client.post("/api/spending/duplicates/scan").get_json() == {"auto": 0, "suspect": 0}
