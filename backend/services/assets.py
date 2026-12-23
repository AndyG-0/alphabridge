"""Physical assets (P19): homes, rentals, vehicles, land, a business stake. Pure math, no I/O, no LLM.

An asset reaches the plan two ways: its value counts in net worth, and a planned sale turns into an inflow in the sale year. Net
proceeds = appreciated value - selling costs - the linked loan's payoff - capital-gains tax. Growth is a fixed nominal rate per
asset, so proceeds are the same on every Monte Carlo path. Per-kind defaults come from data/assets.json (project assumptions).

Tax on a sale is worked in today's dollars, against this year's brackets (the brackets index with inflation): the nominal
gain is deflated and so is the section 121 exclusion, which is not indexed. Only a PRIMARY_HOME gets the exclusion; every other
kind pays long-term capital gains on the whole gain, and a loss pays nothing."""

import json
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal, get_args

from services import liabilities as liab_svc
from services import real_estate

DATA = Path(__file__).resolve().parents[1] / "data" / "assets.json"
AssetKind = Literal["PRIMARY_HOME", "VACATION_HOME", "RENTAL", "LAND", "VEHICLE", "BUSINESS", "OTHER"]
KINDS: tuple[str, ...] = get_args(AssetKind)
REAL_ESTATE_KINDS = ("PRIMARY_HOME", "VACATION_HOME", "RENTAL", "LAND")


@lru_cache(maxsize=1)
def _data() -> dict:
    return json.loads(DATA.read_text())


def defaults(kind: str | None = None) -> dict:
    """Appreciation, selling cost and upkeep for one kind, or every kind plus the file's provenance."""
    d = _data()
    if kind is not None:
        return dict(d["kinds"].get(kind, d["kinds"]["OTHER"]))
    return {"kinds": d["kinds"], "verified": d["verified"], "notes": d["notes"], "retrieved_on": d["retrieved_on"]}


def rate(asset, field: str) -> float:
    v = getattr(asset, field, None)
    return float(defaults(asset.kind)[field] if v is None else v)


def value_at(asset, years: float) -> float:
    """Nominal value `years` from now at the asset's own appreciation rate (negative for a car)."""
    return max(asset.value, 0.0) * (1 + rate(asset, "appreciation")) ** years


def basis(asset) -> float:
    """Cost basis; 0 means "same as today's value", so only future appreciation is a gain."""
    return asset.cost_basis if (asset.cost_basis or 0) > 0 else max(asset.value, 0.0)


def sale_index(asset, this_year: int, years: int) -> int | None:
    """Simulation-year index of a planned sale, or None when there is none or it falls outside the horizon."""
    if asset.sale_year is None:
        return None
    y = asset.sale_year - this_year
    return y if 0 <= y < years else None


def sale_proceeds(
    asset,
    liability=None,
    *,
    years: int,
    status: str,
    year: int,
    other_income: float = 0.0,
    state: str | None = None,
    inflation: float = 0.0,
    extra_stop_month: int | None = None,
    today: date | None = None,
) -> dict:
    """What selling `years` from now leaves, in today's dollars. `year` is the tax-table year (this year); `other_income`
    (today's $) is the ordinary income the gain stacks on. `liability` is the loan the sale pays off, if any."""
    d = (1 + inflation) ** years
    price = value_at(asset, years)
    costs = price * rate(asset, "selling_cost_pct")
    payoff = liab_svc.balance_after(liability, years * 12, extra_stop_month, today) if liability is not None else 0.0
    gain = max(price - costs - basis(asset), 0.0) / d
    excl = real_estate.exclusion(status) / d if asset.kind == "PRIMARY_HOME" else 0.0
    taxable = max(gain - excl, 0.0)
    t = real_estate.gain_tax(taxable, other_income=other_income, status=status, year=year, state=state)
    net = (price - costs - payoff) / d - t
    return {
        "sale_year": year + years,
        "years_from_now": years,
        "sale_price": price / d,
        "selling_costs": costs / d,
        "loan_payoff": payoff / d,
        "cost_basis": basis(asset) / d,
        "gain": gain,
        "exclusion": excl,
        "taxable_gain": taxable,
        "tax": t,
        "net_proceeds": net,
        "net_proceeds_nominal": net * d,
        "dollars": "today",
    }


def primary_home(assets):
    """The primary home (the lowest id if several were entered), or None."""
    homes = sorted((a for a in assets if a.kind == "PRIMARY_HOME"), key=lambda a: a.id or 0)
    return homes[0] if homes else None


def totals(assets) -> dict:
    """Current value in all, by kind and by owner (net worth)."""
    by_kind: dict[str, float] = {}
    by_owner: dict[str, float] = {}
    for a in assets:
        v = max(a.value, 0.0)
        by_kind[a.kind] = by_kind.get(a.kind, 0.0) + v
        by_owner[a.owner] = by_owner.get(a.owner, 0.0) + v
    return {"total": sum(by_kind.values()), "by_kind": by_kind, "by_owner": by_owner}
