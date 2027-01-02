"""Shared JSON serializers for ORM models used by routes and read-only tools."""

from models import Account, Holding
from services import ingestion


def holding_dict(h: Holding) -> dict:
    return {
        c: getattr(h, c)
        for c in ("id", "account_id", "symbol", "name", "shares", "cost_basis_total", "current_price", "market_value", "asset_class", "proxy_ticker")
    } | {"last_updated": h.last_updated.isoformat() if h.last_updated else None}


def account_dict(a: Account, with_holdings: bool = True) -> dict:
    d = {c: getattr(a, c) for c in ("id", "name", "institution", "tax_bucket", "risk_tier", "is_restricted_plan", "owner", "is_current_employer_plan")}
    d["total"] = sum(h.market_value for h in a.holdings)
    d["bucket"] = ingestion.classify_account(a)
    if with_holdings:
        d["holdings"] = [holding_dict(h) for h in a.holdings]
    return d
