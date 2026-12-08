"""How old each account's numbers are, and where they came from (D8).

One row per Account. The source decides what "fresh" means:

* SimpleFIN feeds the balance (link mode cash, or holdings when the bridge sent positions): its balance-date is the as-of
  date. The sync's own staleness check (or a balance-date older than SIMPLEFIN_STALE_DAYS) means the login needs
  re-authentication at SimpleFIN Bridge, so the status is `reconnect`, not "download a file".
* SimpleFIN checks a file import (link mode drift_check, or holdings without positions): positions still come from a
  file, but a sync that finds the total within SIMPLEFIN_DRIFT_PCT confirms them, so the account is fresh as of that
  sync. A drift means the positions are out of date (`drift`); a stale link means `reconnect`.
* Anything else falls back to the newest live import: `due` past the account's cadence, `stale` past nudge_after_days
  (the point where an action and an alert are raised). Never imported and not synced: `manual`, no nudge.

Cadences live in data/freshness_rules.json."""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from models import Account, ExternalAccountLink, IngestionLog, SimpleFinConfig
from services import simplefin
from services.institutions import INSTITUTIONS

_RULES = Path(__file__).resolve().parents[1] / "data" / "freshness_rules.json"
_INST = {i["id"]: i for i in INSTITUTIONS}
NUDGE = ("stale", "reconnect", "drift")  # statuses that raise an action


def rules() -> dict[str, Any]:
    return json.loads(_RULES.read_text())


def account_class(a: Account) -> str:
    if a.tax_bucket == "CASH_MMF":
        return "cash"
    if a.is_restricted_plan or a.tax_bucket == "PRE_TAX_401K":
        return "plan"
    return "brokerage"


def _source(parser: str) -> str:
    p = (parser or "").lower()
    if p == "simplefin":
        return "simplefin"
    return "pdf" if "pdf" in p or "llm" in p or "ocr" in p else "file"


def _days(d: datetime | date | None, today: date) -> int | None:
    if d is None:
        return None
    return (today - (d.date() if isinstance(d, datetime) else d)).days


def _iso(d: datetime | date | None) -> str | None:
    return d.isoformat() if d else None


def _feeds_balance(link: ExternalAccountLink) -> bool:
    """The sync writes this account's holdings: banks, and bridges that sent positions (drift_pct is cleared then)."""
    return link.mode == "cash" or (link.mode == "holdings" and link.status == "ok" and link.drift_pct is None)


def _pick_link(links: list[ExternalAccountLink]) -> ExternalAccountLink | None:
    usable = [x for x in links if x.mode not in ("ignore", "liability") and x.status not in ("new", "skipped")]
    return max(usable, key=lambda x: (x.balance_date is not None, x.balance_date or 0)) if usable else None


def _row(a: Account, cls: str, cadence: int, **kw: Any) -> dict[str, Any]:
    inst = _INST.get(a.institution) or _INST.get("OTHER") or {}
    docs = inst.get("docs") or [{}]
    return {
        "account_id": a.id,
        "account_name": a.name,
        "owner": a.owner,
        "institution": inst.get("label", a.institution),
        "account_class": cls,
        "cadence_days": cadence,
        "value": round(sum(h.market_value for h in a.holdings), 2),
        "login_url": inst.get("login_url"),
        "export_steps": docs[0].get("steps", []),
        "link_id": None,
        "drift_pct": None,
        "positions_as_of": None,
        **kw,
    }


def account_freshness(s: Session, today: date | None = None) -> list[dict[str, Any]]:
    today = today or date.today()
    cfg = rules()
    sf = s.query(SimpleFinConfig).first()
    connected = bool(sf and sf.access_url_encrypted)
    links: dict[int, list[ExternalAccountLink]] = {}
    if connected:
        for x in s.query(ExternalAccountLink):
            if x.account_id is not None:
                links.setdefault(x.account_id, []).append(x)
    sf_stale = simplefin.stale_days()
    out = []
    for a in s.query(Account).order_by(Account.name).all():
        cls = account_class(a)
        cadence = int(cfg["cadence_days"][cls])
        last = (
            s.query(IngestionLog)
            .filter(IngestionLog.account_id == a.id, IngestionLog.status == "OK", IngestionLog.undone_at.is_(None))
            .order_by(IngestionLog.created_at.desc())
            .first()
        )
        link = _pick_link(links.get(a.id, []))
        if link is not None:
            as_of = link.balance_date or (sf.last_sync if sf else None)
            age = _days(as_of, today)
            common = dict(link_id=link.id, as_of=_iso(as_of), age_days=age, drift_pct=link.drift_pct)
            if link.status == "stale" or (age is not None and age > sf_stale):
                out.append(
                    _row(a, cls, cadence, source="simplefin", status="reconnect", reason=link.message or f"SimpleFIN's balance is {age} days old.", **common)
                )
                continue
            if _feeds_balance(link):
                out.append(_row(a, cls, cadence, source="simplefin", status="fresh", reason="Balance synced from SimpleFIN.", **common))
                continue
            positions_as_of = _iso(last.created_at) if last else None
            if link.status == "drift":
                out.append(_row(a, cls, cadence, source="file", status="drift", reason=link.message, positions_as_of=positions_as_of, **common))
                continue
            if link.status == "ok":
                reason = (
                    f"Positions imported {_days(last.created_at, today)} days ago; SimpleFIN confirms the total." if last else "SimpleFIN confirms the total."
                )
                out.append(_row(a, cls, cadence, source="file+simplefin", status="fresh", reason=reason, positions_as_of=positions_as_of, **common))
                continue
        if last is None:
            touched = max((h.last_updated for h in a.holdings if h.last_updated), default=None)
            out.append(
                _row(
                    a,
                    cls,
                    cadence,
                    source="manual",
                    status="manual",
                    as_of=_iso(touched),
                    age_days=_days(touched, today),
                    reason="Entered by hand; not imported or synced.",
                )
            )
            continue
        age = _days(last.created_at, today) or 0
        nudge = max(int(cfg["nudge_after_days"]), cadence)
        status = "stale" if age > nudge else "due" if age > cadence else "fresh"
        reason = f"Last import {age} days ago" + (f"; refresh every {cadence} days." if status != "fresh" else ".")
        out.append(
            _row(
                a,
                cls,
                cadence,
                source=_source(last.parser),
                status=status,
                reason=reason,
                as_of=_iso(last.created_at),
                age_days=age,
                positions_as_of=_iso(last.created_at),
            )
        )
    return out


def report(s: Session, today: date | None = None) -> dict[str, Any]:
    rows = account_freshness(s, today)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"accounts": rows, "counts": counts, "attention": sum(1 for r in rows if r["status"] in (*NUDGE, "due")), "rules": rules()}
