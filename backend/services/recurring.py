"""Recurring charges and income from imported transactions (D14). Deterministic: no LLM touches the numbers.

Live transactions (duplicates hidden) in the lookback window, transfers excluded, are grouped by a normalized payee and by
direction (money out = charge, money in = income). A group is recurring when the median gap between its dates falls in a
cadence band, most gaps are on that cadence, and the amounts are stable enough. Each item gets its cadence, typical amount,
next expected date, annualized total and status (active, late, ended), plus flags: new, price increase, missed income.
Thresholds live in data/recurring_rules.json.
"""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import cache
from itertools import pairwise
from pathlib import Path
from typing import Any

import db
from models import Transaction
from services import transactions


@cache
def rules() -> dict[str, Any]:
    return json.loads((Path(__file__).resolve().parent.parent / "data" / "recurring_rules.json").read_text())


def payee(description: str) -> str:
    """'NETFLIX.COM 866-579-7172 CA #1234' -> 'netflix'; digits, store numbers, card endings and filler words dropped."""
    noise = set(rules()["noise_words"])
    words = [w for w in re.findall(r"[a-z]+", re.sub(r"\d+", " ", (description or "").lower())) if len(w) > 1 and w not in noise]
    return " ".join(words[:3])


def _cadence(gaps: list[int]) -> tuple[str, int] | None:
    r = rules()
    med = statistics.median(gaps)
    for name, (lo, hi, per_year) in r["cadences"].items():
        if lo <= med <= hi:
            on = sum(1 for g in gaps if lo - 2 <= g <= hi + 2)
            if on / len(gaps) >= r["on_cadence_share"]:
                return name, per_year
    return None


def _item(key: str, rows: list[Transaction], today: date) -> dict[str, Any] | None:
    r = rules()
    by_day: dict[date, float] = defaultdict(float)
    for t in rows:
        by_day[t.tx_date] += t.amount  # two rows on one day (split charge) are one occurrence
    days = sorted(by_day)
    amounts = [abs(by_day[d]) for d in days]
    gaps = [(b - a).days for a, b in pairwise(days)]
    cad = _cadence(gaps) if gaps else None
    if cad is None:
        return None
    name, per_year = cad
    if len(days) < (r["min_occurrences_annual"] if name == "annual" else r["min_occurrences"]):
        return None
    category = Counter(t.category for t in rows).most_common(1)[0][0]
    mean = statistics.fmean(amounts)
    cv = statistics.pstdev(amounts) / mean if mean else 0.0
    if cv > (r["loose_cv_max"] if category in r["loose_categories"] else r["amount_cv_max"]):
        return None
    income = by_day[days[-1]] > 0
    interval = round(statistics.median(gaps))
    pi = r["price_increase"]
    # the current price run: trailing charges within the change threshold of the latest one
    start = len(amounts) - 1
    while start > 0 and abs(amounts[start - 1] - amounts[-1]) < max(pi["pct"] * amounts[-1], pi["min_dollars"]):
        start -= 1
    typical = statistics.median(amounts[start:]) if len(amounts) - start >= 2 else statistics.median(amounts)
    nxt = days[-1] + timedelta(days=interval)
    grace = max(r["grace_days"], round(r["grace_fraction"] * interval))
    overdue = (today - nxt).days
    status = "active" if overdue <= grace else ("late" if (today - days[-1]).days <= r["ended_after_cycles"] * interval else "ended")
    prior = statistics.median(amounts[:start]) if start else amounts[-1]
    increased = (
        not income
        and amounts[-1] > prior * (1 + pi["pct"])
        and amounts[-1] - prior >= pi["min_dollars"]
        and (today - days[start]).days <= r["new_days"]  # flagged while the change is recent, then it is just the price
    )
    latest = max(rows, key=lambda t: (t.tx_date, t.id))
    return {
        "payee": key,
        "description": latest.description,
        "account": latest.account_label,
        "category": category or "uncategorized",
        "kind": "income" if income else "charge",
        "cadence": name,
        "interval_days": interval,
        "count": len(days),
        "typical_amount": round(typical, 2),
        "last_amount": round(amounts[-1], 2),
        "previous_typical": round(prior, 2),
        "changed_on": days[start].isoformat(),
        "amount_cv": round(cv, 4),
        "first_date": days[0].isoformat(),
        "last_date": days[-1].isoformat(),
        "next_expected": nxt.isoformat(),
        "days_overdue": max(overdue, 0),
        "annualized": round(typical * per_year, 2),
        "monthly": round(typical * per_year / 12, 2),
        "status": status,
        "flags": {
            "new": not income and status != "ended" and (today - days[0]).days <= r["new_days"],
            "price_increase": increased and status != "ended",
            "missed_income": income and status == "late",
        },
    }


def detect(txns: list[Transaction], today: date) -> list[dict[str, Any]]:
    groups: dict[tuple[str, bool], list[Transaction]] = defaultdict(list)
    for t in txns:
        if t.category == "transfer" or not t.amount:
            continue
        if key := payee(t.description):
            groups[(key, t.amount > 0)].append(t)
    found = [it for (key, _), rows in groups.items() if (it := _item(key, rows, today))]
    return sorted(found, key=lambda x: (x["status"] == "ended", -x["annualized"]))


def report(profile, today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    r = rules()
    s = db.session()
    txns = transactions.live(s.query(Transaction)).filter(Transaction.tx_date >= today - timedelta(days=r["lookback_days"])).all()
    items = detect(txns, today)
    live_items = [x for x in items if x["status"] != "ended"]
    charges = [x for x in live_items if x["kind"] == "charge"]
    incomes = [x for x in live_items if x["kind"] == "income"]

    # savings over the last full months: income rows (category income, or a recurring deposit) minus spending
    cur = f"{today:%Y-%m}"
    spend = {m: sum(v.values()) for m, v in transactions.monthly_spend(txns).items() if m < cur}
    months = sorted(spend)[-r["savings_months"] :]
    income_payees = {x["payee"] for x in items if x["kind"] == "income"}
    inc: dict[str, float] = defaultdict(float)
    for t in txns:
        m = f"{t.tx_date:%Y-%m}"
        if m in months and t.amount > 0 and t.category != "transfer" and (t.category == "income" or payee(t.description) in income_payees):
            inc[m] += t.amount
    income_avg = sum(inc[m] for m in months) / len(months) if months else 0.0
    spend_avg = sum(spend[m] for m in months) / len(months) if months else 0.0
    saved = income_avg - spend_avg
    savings: dict[str, Any] = {
        "months": months,
        "income_monthly_avg": round(income_avg, 2),
        "spend_monthly_avg": round(spend_avg, 2),
        "saved_monthly_avg": round(saved, 2),
        "savings_rate": round(saved / income_avg, 4) if income_avg > 0 else None,
        "plan_monthly_contribution": float(profile.monthly_contribution or 0),
        "note": "Income seen in linked or imported accounts only: payroll deferrals to a 401(k) and income landing elsewhere are not in it.",
    }
    return {
        "items": items,
        "totals": {
            "charges_monthly": round(sum(x["monthly"] for x in charges), 2),
            "charges_annual": round(sum(x["annualized"] for x in charges), 2),
            "income_monthly": round(sum(x["monthly"] for x in incomes), 2),
            "count_charges": len(charges),
            "count_income": len(incomes),
        },
        "flags": {
            "new": [x["payee"] for x in charges if x["flags"]["new"]],
            "price_increase": [x["payee"] for x in charges if x["flags"]["price_increase"]],
            "missed_income": [x["payee"] for x in incomes if x["flags"]["missed_income"]],
        },
        "savings": savings,
        "transactions_considered": len(txns),
    }
