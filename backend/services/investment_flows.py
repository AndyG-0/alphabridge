"""Performance cash flows from SimpleFIN investment-account transactions (D13).

Performance (TWR/MWR) measures every account together, banks included, so a flow is money that crosses that boundary:
payroll contributions, employer match, withdrawals. Trades, dividends and fees are market activity (internal). A transfer
is internal when its other leg is visible: an opposite amount in the same account (a fund-to-fund move inside a plan) or in
an imported bank transaction within a few days (money between two of your own accounts); otherwise it is a flow.

Rules (patterns, matching windows) live in data/investment_tx_rules.json. A synced flow matching a hand-entered one (same
amount, within manual_match_window_days) is skipped, so nothing is counted twice; ext_id keeps overlapping sync windows
from adding a row twice, and a synced flow the user deletes is kept as source "ignored" so it never comes back.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta
from functools import cache
from pathlib import Path
from typing import Any

from models import CashFlow, Transaction

KINDS = ("internal", "contribution", "distribution", "transfer")
_CENT = 0.005


@cache
def rules() -> dict[str, Any]:
    return json.loads((Path(__file__).resolve().parent.parent / "data" / "investment_tx_rules.json").read_text())


@cache
def _patterns() -> list[tuple[str, re.Pattern[str]]]:
    r = rules()
    return [(k, re.compile("|".join(f"(?:{p})" for p in r[k]), re.I)) for k in KINDS]


def classify(description: str) -> str | None:
    """internal | contribution | distribution | transfer, or None when no rule matches."""
    for kind, rx in _patterns():
        if rx.search(description or ""):
            return kind
    return None


def _near(a, b, days: int) -> bool:
    return abs((a - b).days) <= days


def record(s, items: list[dict[str, Any]]) -> dict[str, Any]:
    """items: {tx_date, description, amount, ext_id, account_id}. Adds CashFlow rows for external flows; returns counts."""
    r = rules()
    win, mwin = int(r["match_window_days"]), int(r["manual_match_window_days"])
    out: dict[str, Any] = {"added": 0, "internal": 0, "transfers_matched": 0, "manual_matches": 0, "unclassified": 0, "known": 0}
    known = {e for (e,) in s.query(CashFlow.ext_id).filter(CashFlow.ext_id.isnot(None))}
    fresh = [it for it in items if it["ext_id"] not in known and abs(it["amount"]) >= _CENT]
    out["known"] = len(items) - len(fresh)
    kinds = {it["ext_id"]: classify(it["description"]) for it in fresh}

    transfers = [it for it in fresh if kinds[it["ext_id"]] == "transfer"]
    paired: set[str] = set()
    for i, a in enumerate(transfers):  # both legs of a move inside one account
        if a["ext_id"] in paired:
            continue
        for b in transfers[i + 1 :]:
            if (
                b["ext_id"] not in paired
                and b["account_id"] == a["account_id"]
                and abs(a["amount"] + b["amount"]) < _CENT
                and _near(a["tx_date"], b["tx_date"], win)
            ):
                paired |= {a["ext_id"], b["ext_id"]}
                break

    used_bank: set[int] = set()
    manual = s.query(CashFlow).filter(CashFlow.source == "manual").all()
    used_manual: set[int] = set()
    for it in fresh:
        kind = kinds[it["ext_id"]]
        if kind is None:
            out["unclassified"] += 1
            continue
        if kind == "internal" or it["ext_id"] in paired:
            out["internal"] += 1
            continue
        if kind == "transfer":
            lo, hi = it["tx_date"] - timedelta(days=win), it["tx_date"] + timedelta(days=win)
            leg = next(
                (
                    t
                    for t in s.query(Transaction).filter(Transaction.tx_date >= lo, Transaction.tx_date <= hi).all()
                    if t.id not in used_bank and abs(t.amount + it["amount"]) < _CENT and t.dup_state not in ("auto", "confirmed")
                ),
                None,
            )
            if leg is not None:
                used_bank.add(leg.id)
                out["transfers_matched"] += 1
                continue
        twin = next((m for m in manual if m.id not in used_manual and abs(m.amount - it["amount"]) < _CENT and _near(m.on, it["tx_date"], mwin)), None)
        if twin is not None:
            used_manual.add(twin.id)
            out["manual_matches"] += 1
            continue
        s.add(
            CashFlow(
                on=it["tx_date"],
                amount=round(it["amount"], 2),
                note=f"{kind}: {it['description']}"[:200],
                source="simplefin",
                ext_id=it["ext_id"],
                account_id=it["account_id"],
            )
        )
        out["added"] += 1
    s.flush()
    return out
