"""SimpleFIN Bridge: exchange a one-time setup token for an access URL (stored encrypted), then pull balances and
transactions. Each SimpleFIN account gets an ExternalAccountLink that says what a sync does with it:

* cash: the balance replaces the linked account's holdings with one cash-class holding (banks). An unlinked cash account
  is matched by name or created, as before linking existed.
* drift_check: holdings are left alone; the SimpleFIN total is compared with them and a drift past SIMPLEFIN_DRIFT_PCT is
  flagged (investment and plan accounts, whose positions come from file imports).
* holdings: positions from the bridge when it sends any (not part of the protocol spec, so best effort), else drift_check.
* liability: the amount owed (a negative balance) replaces the linked Liability's balance (cards, loans, mortgages); APR and
  payment stay as entered. A new account with a negative balance starts in this mode, matched to a Liability by name or last
  four digits; otherwise it waits for one to be picked (or created) in Settings. Card transactions are imported as spending.
* ignore.

Transactions: cash and liability links import theirs as spending. Investment links (drift_check, holdings) turn theirs into
performance cash flows (services/investment_flows.py): contributions and withdrawals count, trades and dividends do not.

Freshness: a balance-date older than SIMPLEFIN_STALE_DAYS, or an investment balance that has not moved in
SIMPLEFIN_UNCHANGED_DAYS, marks the link stale. Bridges are known to keep returning the last balance with a fresh date
while a login waits for re-authentication, so the second check catches what the first can't.
A negative balance on a cash, drift_check or holdings link is skipped (debts are not holdings).

Request budget: SimpleFIN Bridge is built for daily updates and asks clients to stay at or under 24 requests a day per
token; past a warning level it disables the token. Every GET /accounts is recorded in SimpleFinConfig, refused when this
instance has used its SIMPLEFIN_DAILY_BUDGET in the last 24h or synced within SIMPLEFIN_MIN_INTERVAL_MINUTES, and claimed
with a conditional UPDATE so instances sharing one database never both sync in the same slot. A quota or rate warning from
the bridge (or an HTTP 429) pauses syncing for 24h. Instances with separate databases can't see each other: give each its
own setup token (SimpleFIN lets you create several and revoke each), or leave the scheduler on in only one."""

import base64
import logging
import os
import re
import socket
from collections import Counter
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

import requests
from sqlalchemy import update

import db
from models import Account, ExternalAccountLink, Holding, Liability, SimpleFinConfig, UserProfile
from services import ingestion, investment_flows, liability_ingest, transactions
from services.crypto import decrypt, encrypt
from services.ingestion import ParsedRow, ParseResult, money

log = logging.getLogger("alphabridge.simplefin")

TIMEOUT = 20
PROVIDER = "simplefin"
MODES = ("cash", "drift_check", "holdings", "liability", "ignore")
TX_LOOKBACK_DAYS = 30  # first sync
TX_OVERLAP_DAYS = 7  # later syncs re-read this much so late-posting transactions are not missed
_INVESTMENT_WORDS = re.compile(r"401|403|457|ira|roth|hsa|brokerage|invest|retire|pension|netbenefits|individual|joint wros|trust", re.I)


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def stale_days() -> float:
    return _env_float("SIMPLEFIN_STALE_DAYS", 4)


def unchanged_days() -> float:
    return _env_float("SIMPLEFIN_UNCHANGED_DAYS", 7)


def drift_limit() -> float:
    return _env_float("SIMPLEFIN_DRIFT_PCT", 0.03)


BRIDGE_DAILY_LIMIT = 24  # SimpleFIN developer guide: "24 requests or fewer per day"
MAX_WINDOW_DAYS = 89  # the bridge serves at most 90 days per request
QUOTA_PAUSE = timedelta(hours=24)
_QUOTA_WORDS = re.compile(r"quota|rate.?limit|too many|exceed|limit reached", re.I)


def _env_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(os.getenv(name, default))))
    except ValueError:
        return default


def syncs_per_day() -> int:
    """Scheduled syncs a day (1-6). Data upstream refreshes about daily, so more buys little."""
    return _env_int("SIMPLEFIN_SYNCS_PER_DAY", 4, 1, 6)


def daily_budget() -> int:
    """This instance's share of the bridge's 24/day: half by default, so a second instance or a few manual syncs fit."""
    return _env_int("SIMPLEFIN_DAILY_BUDGET", 12, 1, BRIDGE_DAILY_LIMIT - 4)


def min_interval() -> timedelta:
    return timedelta(minutes=_env_int("SIMPLEFIN_MIN_INTERVAL_MINUTES", 60, 0, 24 * 60))


def instance_name() -> str:
    return (os.getenv("INSTANCE_NAME") or socket.gethostname() or "unknown")[:80]


class RateLimited(Exception):
    def __init__(self, message: str, retry_at: datetime | None):
        super().__init__(message)
        self.retry_at = retry_at


def _recent(cfg: SimpleFinConfig, now: datetime) -> list[datetime]:
    out = []
    for v in cfg.request_log or []:
        try:
            t = datetime.fromisoformat(v)
        except (TypeError, ValueError):
            continue
        if now - t < timedelta(hours=24):
            out.append(t)
    return sorted(out)


def budget(cfg: SimpleFinConfig | None = None, now: datetime | None = None) -> dict:
    cfg = cfg or db.session().query(SimpleFinConfig).first()
    now = now or _now()
    recent = _recent(cfg, now) if cfg else []
    limit = daily_budget()
    nxt: list[datetime] = []
    if cfg and cfg.paused_until and cfg.paused_until > now:
        nxt.append(cfg.paused_until)
    if len(recent) >= limit:
        nxt.append(recent[len(recent) - limit] + timedelta(hours=24))
    if cfg and cfg.last_request and now - cfg.last_request < min_interval():
        nxt.append(cfg.last_request + min_interval())
    return {
        "used_24h": len(recent),
        "limit_24h": limit,
        "bridge_limit_24h": BRIDGE_DAILY_LIMIT,
        "min_interval_minutes": int(min_interval().total_seconds() // 60),
        "syncs_per_day": syncs_per_day(),
        "next_allowed": _iso(max(nxt)) if nxt else None,
        "paused_until": _iso(cfg.paused_until) if cfg and cfg.paused_until and cfg.paused_until > now else None,
        "pause_reason": cfg.pause_reason if cfg and cfg.paused_until and cfg.paused_until > now else "",
    }


def _reserve(cfg: SimpleFinConfig) -> None:
    """Record one request against the budget, or raise RateLimited. The conditional UPDATE is the cross-process lock: of
    two instances on one database reaching here together, only one matches `last_request` and goes ahead."""
    s, now = db.session(), _now()
    b = budget(cfg, now)
    if b["next_allowed"]:
        why = b["pause_reason"] or (
            f"{b['used_24h']} of {b['limit_24h']} requests used in the last 24h"
            if b["used_24h"] >= b["limit_24h"]
            else f"last sync under {b['min_interval_minutes']} minutes ago"
        )
        raise RateLimited(f"SimpleFIN sync skipped: {why}", datetime.fromisoformat(b["next_allowed"]))
    prev = cfg.last_request
    cond = SimpleFinConfig.last_request.is_(None) if prev is None else SimpleFinConfig.last_request == prev
    got = s.execute(update(SimpleFinConfig).where(SimpleFinConfig.id == cfg.id, cond).values(last_request=now)).rowcount
    if not got:
        s.rollback()
        raise RateLimited("SimpleFIN sync skipped: another instance is syncing", now + min_interval())
    s.refresh(cfg)
    cfg.request_log = [t.isoformat() for t in _recent(cfg, now)] + [now.isoformat()]
    s.commit()


def _pause(cfg: SimpleFinConfig, reason: str) -> None:
    cfg.paused_until, cfg.pause_reason = _now() + QUOTA_PAUSE, reason[:200]
    log.warning("SimpleFIN paused for 24h: %s", reason)
    try:
        from services import notifier

        notifier.notify(
            "SimpleFIN syncing paused",
            f"{reason}. Syncing resumes in 24 hours. If another copy of AlphaBridge uses the same SimpleFIN token, give it its own "
            "setup token or turn its scheduler off; SimpleFIN disables tokens that keep going over the limit.",
            "warn",
        )
    except Exception:
        log.warning("SimpleFIN pause alert failed", exc_info=True)


def _now() -> datetime:
    """Naive UTC: SQLite hands DateTime columns back without a zone, so comparisons stay naive."""
    return datetime.now(UTC).replace(tzinfo=None)


def _config() -> SimpleFinConfig:
    s = db.session()
    cfg = s.query(SimpleFinConfig).first()
    if cfg is None:
        cfg = SimpleFinConfig()
        s.add(cfg)
        s.flush()
    return cfg


SIMPLEFIN_DOMAIN = "simplefin.org"  # the hosted bridge issues claim/access URLs on subdomains such as beta-bridge.simplefin.org


def _allowed_hosts() -> tuple[str, ...]:
    """Claim URLs come from user input (SSRF), so only known SimpleFIN hosts are contacted. Self-hosted bridges are added with
    SIMPLEFIN_HOSTS=host1,host2."""
    extra = tuple(h.strip().lower() for h in os.getenv("SIMPLEFIN_HOSTS", "").split(",") if h.strip())
    return (SIMPLEFIN_DOMAIN, *extra)


def _host_allowed(host: str) -> bool:
    return host in _allowed_hosts() or host.endswith("." + SIMPLEFIN_DOMAIN)


def _check_public_https(url: str) -> str:
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not _host_allowed(host) or parts.username or parts.password or parts.port not in (None, 443):
        raise ValueError(
            f"Setup token points at {host or 'an unreadable URL'}, which is not a SimpleFIN host. Use https on *.{SIMPLEFIN_DOMAIN}, "
            "or set SIMPLEFIN_HOSTS for a self-hosted bridge."
        )
    return urlunsplit(("https", host, parts.path, parts.query, ""))


def _check_access_url(url: str) -> str:
    """The access URL comes back from the bridge and carries the credentials, so it must point at an allowed SimpleFIN
    host too: otherwise a bad claim response (or a tampered database row) would send them anywhere."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError:
        port = -1
    if parts.scheme != "https" or not _host_allowed(host) or port not in (None, 443):
        raise ValueError("SimpleFIN returned an access URL that is not https on a SimpleFIN host; reconnect with a new setup token")
    return url


def claim(setup_token: str) -> str:
    """Setup token = base64(claim URL). POSTing to it returns the access URL (credentials embedded)."""
    try:
        url = base64.b64decode(setup_token.strip(), validate=True).decode()
    except Exception as e:
        raise ValueError("Setup token is not valid base64") from e
    url = _check_public_https(url)
    r = requests.post(url, timeout=TIMEOUT, allow_redirects=False)
    if r.status_code != 200 or not r.text.startswith("https://"):
        raise ValueError(f"SimpleFIN claim failed (HTTP {r.status_code}); setup tokens are single-use")
    return _check_access_url(r.text.strip())


def connect(setup_token: str) -> None:
    cfg = _config()
    cfg.access_url_encrypted = encrypt(claim(setup_token))
    cfg.last_status = "connected"
    db.session().commit()


def disconnect() -> None:
    """Forget the access URL. Links are kept so a reconnect restores the same account mapping."""
    s = db.session()
    s.query(SimpleFinConfig).delete()
    s.commit()


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _next_scheduled() -> str | None:
    """Next scheduled sync on this instance, or None when its scheduler is off (dev default)."""
    try:
        from flask import current_app

        job = current_app.extensions.get("scheduler") and current_app.extensions["scheduler"].get_job("simplefin_sync")
    except RuntimeError:
        return None
    return job.next_run_time.isoformat() if job and job.next_run_time else None


def owner_names(s) -> dict[str, str]:
    p = s.query(UserProfile).first()
    me = p.name.strip() if p and p.name and p.name.strip() not in ("", "Me") else "You"
    return {"SELF": me, "SPOUSE": (p.spouse_name.strip() if p and p.spouse_name else "") or "Spouse", "JOINT": "Joint"}


def _owner(s, link: ExternalAccountLink) -> str | None:
    """Whose a link is: the owner of the account it feeds (set on Portfolio). SimpleFIN itself sends no owner."""
    acct = s.get(Account, link.account_id) if link.account_id else None
    return acct.owner if acct else None


def display_names(links: list[ExternalAccountLink], s=None) -> dict[int, str]:
    """A name per link that no other link shares. SimpleFIN labels are institution + account name, so two people's
    "Fidelity 401k" read the same: add whose it is, and when that still collides, the end of SimpleFIN's account id."""
    s = s or db.session()
    who = owner_names(s)
    base = {x.id: f"{x.label} ({who[o]})" if (o := _owner(s, x)) in who else x.label for x in links}
    counts = Counter(base.values())
    out = {}
    for x in links:
        name = base[x.id]
        if counts[name] > 1:
            twins = [y.external_id for y in links if base[y.id] == name]
            n = 4
            while n < len(x.external_id) and sum(1 for e in twins if e[-n:] == x.external_id[-n:]) > 1:
                n += 2
            name = f"{name} · ending {x.external_id[-n:]}"
        out[x.id] = name
    return out


def _all_links(s) -> list[ExternalAccountLink]:
    return s.query(ExternalAccountLink).filter_by(provider=PROVIDER).order_by(ExternalAccountLink.label, ExternalAccountLink.id).all()


def link_dict(link: ExternalAccountLink, s=None, names: dict[int, str] | None = None) -> dict:
    s = s or db.session()
    acct = s.get(Account, link.account_id) if link.account_id else None
    liab = s.get(Liability, link.liability_id) if link.liability_id else None
    names = names if names is not None else display_names(_all_links(s), s)
    return {
        "id": link.id,
        "external_id": link.external_id,
        "label": link.label,
        "display_name": names.get(link.id, link.label),
        # another link reads the same even with owners: the accounts need their owners set on Portfolio
        "ambiguous": " · ending " in names.get(link.id, ""),
        "account_id": acct.id if acct else None,
        "account_name": acct.name if acct else None,
        "account_owner": acct.owner if acct else None,
        "liability_id": liab.id if liab else None,
        "liability_name": liab.name if liab else None,
        "mode": link.mode,
        "import_transactions": link.import_transactions,
        "last_balance": link.last_balance,
        "balance_date": _iso(link.balance_date),
        "balance_changed": _iso(link.balance_changed),
        "drift_pct": link.drift_pct,
        "status": link.status,
        "message": link.message,
    }


def status() -> dict:
    s = db.session()
    cfg = s.query(SimpleFinConfig).first()
    links = _all_links(s)
    names = display_names(links, s)
    return {
        "connected": bool(cfg and cfg.access_url_encrypted),
        "last_sync": _iso(cfg.last_sync) if cfg else None,
        "last_status": cfg.last_status if cfg else "",
        "last_sync_by": cfg.last_sync_by if cfg else "",
        "instance": instance_name(),
        "budget": budget(cfg),
        "next_scheduled": _next_scheduled(),
        "links": [link_dict(x, s, names) for x in links],
        "attention": sum(1 for x in links if x.status in ("stale", "drift")),
        "thresholds": {"stale_days": stale_days(), "unchanged_days": unchanged_days(), "drift_pct": drift_limit()},
    }


def update_link(link_id: int, body: dict) -> dict:
    s = db.session()
    link = s.get(ExternalAccountLink, link_id)
    if link is None:
        raise LookupError("link not found")
    changed = False
    if "mode" in body:
        if body["mode"] not in MODES:
            raise ValueError(f"mode must be one of {', '.join(MODES)}")
        changed |= link.mode != body["mode"]
        link.mode = body["mode"]
        if link.mode == "liability":
            link.account_id = None  # a debt never feeds an account's holdings or freshness
        else:
            link.liability_id = None
    if "account_id" in body:
        aid = body["account_id"]
        if aid is not None and (isinstance(aid, bool) or not isinstance(aid, int) or s.get(Account, aid) is None):
            raise ValueError("account_id does not name an account")
        changed |= link.account_id != aid
        link.account_id = aid
    if "liability_id" in body:
        lid = body["liability_id"]
        if lid == "new":  # one click from Settings: a debt named after the link; set its rate and payment on the Plan page
            debt = Liability(name=link.label[:120], kind=liability_ingest.guess_kind(link.label), balance=_owed(link.last_balance))
            s.add(debt)
            s.flush()
            lid = debt.id
        elif lid is not None and (isinstance(lid, bool) or not isinstance(lid, int) or s.get(Liability, lid) is None):
            raise ValueError("liability_id does not name a debt")
        changed |= link.liability_id != lid
        link.liability_id = lid
        if lid is not None:
            link.mode, link.account_id = "liability", None
    if "import_transactions" in body:
        link.import_transactions = bool(body["import_transactions"])
    if changed:
        link.status, link.message, link.drift_pct = "new", "Takes effect at the next sync.", None
    s.commit()
    return link_dict(link, s)


def _sync_made(acct: Account) -> bool:
    """An account a sync created holds only SimpleFIN lines; one from file imports has its own owner, set by the user."""
    return all(h.symbol.startswith("SF-") for h in acct.holdings)


def fetch_accounts(access_url: str, start: datetime | None = None) -> dict:
    """GET /accounts. With `start`, transactions since then come back too; without it, balances only."""
    parts = urlsplit(_check_access_url(access_url))
    auth = (parts.username or "", parts.password or "")
    host = (parts.hostname or "") + (f":{parts.port}" if parts.port else "")
    base = urlunsplit((parts.scheme, host, parts.path.rstrip("/"), "", ""))
    params = {"start-date": int(start.replace(tzinfo=UTC).timestamp())} if start else {"balances-only": 1}
    r = requests.get(f"{base}/accounts", params=params, auth=auth, timeout=TIMEOUT, allow_redirects=False)
    if r.status_code == 429:
        raise RateLimited("SimpleFIN answered 429 Too Many Requests", None)
    if r.status_code in (402, 403):
        raise ValueError("SimpleFIN access was refused; reconnect with a new setup token")
    r.raise_for_status()
    if r.is_redirect:
        raise ValueError(f"SimpleFIN answered with a redirect (HTTP {r.status_code}); not followed")
    return r.json()


def _errors(payload: dict) -> list[str]:
    """v1 sends strings in `errors`; v2 drafts send objects (`errlist`) with a message field."""
    raw = (payload.get("errors") or []) + (payload.get("errlist") or [])
    return [str(e.get("msg") or e.get("message") or e) if isinstance(e, dict) else str(e) for e in raw]


def _label(a: dict, conns: dict[str, dict]) -> str:
    org = a.get("org") or conns.get(str(a.get("conn_id", ""))) or {}
    name = org.get("name") or org.get("org_name") or org.get("domain") or "SimpleFIN"
    return f"{name} {a.get('name', '')}".strip()


def _epoch(v) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(v), UTC).replace(tzinfo=None) if v else None
    except (TypeError, ValueError, OSError):
        return None


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _positions(a: dict) -> list[dict]:
    """Holdings, if the bridge sends them: some put a `holdings` list on the account or in `extra`. Not in the spec."""
    raw = a.get("holdings") or (a.get("extra") or {}).get("holdings") or []
    out = []
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict):
            continue
        sym = str(p.get("symbol") or p.get("ticker") or "").strip().upper()
        mv = _num(p.get("market_value") or p.get("value"))
        if not sym or mv is None:
            continue
        shares = _num(p.get("shares") or p.get("quantity")) or 0.0
        out.append(
            {
                "symbol": sym[:40],
                "name": str(p.get("description") or p.get("name") or sym)[:200],
                "shares": shares,
                "market_value": mv,
                "price": mv / shares if shares else 0.0,
                "cost": _num(p.get("cost_basis")) or 0.0,
            }
        )
    return out


def _guess_mode(label: str) -> str:
    return "drift_check" if _INVESTMENT_WORDS.search(label) else "cash"


def _owed(bal: float | None) -> float:
    """SimpleFIN reports what is owed on a card or loan as a negative balance; a credit (overpayment) owes nothing."""
    return round(max(-(bal or 0.0), 0.0), 2)


def _match_liability(s, label: str) -> Liability | None:
    debts = s.query(Liability).all()
    name = label.strip().lower()
    if hit := next((x for x in debts if x.name.strip().lower() == name), None):
        return hit
    last4 = liability_ingest.last4(label)
    hits = [x for x in debts if last4 and liability_ingest.last4(x.name) == last4] if last4 else []
    return hits[0] if len(hits) == 1 else None


def _new_link(s, ext_id: str, label: str, shared: bool = False, debt: bool = False) -> ExternalAccountLink:
    link = ExternalAccountLink(provider=PROVIDER, external_id=ext_id, label=label, mode=_guess_mode(label), import_transactions=True, status="new", message="")
    if debt:
        link.mode = "liability"
        if (x := _match_liability(s, label)) is not None:
            link.liability_id = x.id
        s.add(link)
        s.flush()
        return link
    acct = None
    if not shared:  # two SimpleFIN accounts with one name (often spouses' plans) must never be matched to the same account
        try:
            acct = ingestion.match_account(s, label, None)
        except ingestion.AmbiguousOwner:
            acct = None
    if acct:
        link.account_id = acct.id
        # an account an earlier (pre-link) sync created holds only its SimpleFIN cash line: keep treating it as cash
        syms = [h.symbol for h in acct.holdings]
        if syms and all(x.startswith("SF-") for x in syms):
            link.mode = "cash"
    s.add(link)
    s.flush()
    return link


def _sf_symbol(ext_id: str) -> str:
    return f"SF-{ext_id[-6:].upper() or 'ACCT'}"


def _account_for(s, link: ExternalAccountLink, name: str, shared: bool) -> Account:
    """The account a cash link's balance goes to. A name another SimpleFIN account also has gets an account of its own,
    named so the two read differently (set whose each is on Portfolio); otherwise an existing account with that name is reused."""
    if not shared:
        try:
            if acct := ingestion.match_account(s, link.label, None):
                return acct
        except ingestion.AmbiguousOwner:
            pass
    acct = Account(name=(name if shared else link.label)[:160], **ingestion._default_account_attrs(link.label))
    s.add(acct)
    s.flush()
    return acct


def _split_merged(s, links: list[ExternalAccountLink], names: dict[int, str]) -> list[str]:
    """Before same-named accounts got their own, two cash links with one label could share an account (both balances
    in it). Give each extra link its own account and move its SimpleFIN line there."""
    notes = []
    groups: dict[tuple[int, str], list[ExternalAccountLink]] = {}
    for x in links:
        if x.mode == "cash" and x.account_id:
            groups.setdefault((x.account_id, x.label), []).append(x)
    for (aid, label), group in groups.items():
        acct = s.get(Account, aid)
        if len(group) < 2 or acct is None or not _sync_made(acct):
            continue
        for extra in sorted(group, key=lambda x: x.id)[1:]:
            new = _account_for(s, extra, names[extra.id], True)
            for h in [h for h in acct.holdings if h.symbol == _sf_symbol(extra.external_id)]:
                h.account_id = new.id
            extra.account_id = new.id
        s.flush()
        s.expire(acct)
        notes.append(f"SimpleFIN: split {label} into {len(group)} accounts; they are separate SimpleFIN accounts that share a name.")
    return notes


def _freshness(link: ExternalAccountLink, bal: float, bdate: datetime | None, now: datetime) -> str:
    """Updates the stored balance; returns a staleness message or ''."""
    if link.last_balance is None or abs(bal - link.last_balance) > 0.005 or link.balance_changed is None:
        link.balance_changed = now
    link.last_balance, link.balance_date = bal, bdate
    if bdate and (age := (now - bdate).total_seconds() / 86400) > stale_days():
        return f"SimpleFIN's balance is {age:.0f} days old; the login may need re-authentication at SimpleFIN Bridge."
    if link.mode in ("drift_check", "holdings") and (frozen := (now - link.balance_changed).total_seconds() / 86400) > unchanged_days():
        return f"Balance hasn't moved in {frozen:.0f} days, which is unusual for an investment account; check the connection at SimpleFIN Bridge."
    return ""


def _drift(s, link: ExternalAccountLink, bal: float) -> tuple[str, str]:
    if not link.account_id:
        return "skipped", "Link this to an account to compare its balance with your imported holdings."
    total = sum(h.market_value for h in s.query(Holding).filter(Holding.account_id == link.account_id))
    if total <= 0:
        link.drift_pct = None
        return "skipped", "The linked account has no holdings yet; import positions once to start the comparison."
    link.drift_pct = (bal - total) / total
    if abs(link.drift_pct) > drift_limit():
        return "drift", f"SimpleFIN shows {money(bal):,.2f} vs {money(total):,.2f} in holdings ({link.drift_pct:+.1%}); re-import positions."
    return "ok", f"Holdings match SimpleFIN within {drift_limit():.0%}."


def _tx_items(a: dict, label: str) -> list[dict]:
    items = []
    for t in a.get("transactions") or []:
        posted = _num(t.get("posted"))
        amt = _num(t.get("amount"))
        if not posted or t.get("pending") or amt is None or not t.get("id"):
            continue
        items.append(
            {
                "tx_date": datetime.fromtimestamp(posted, UTC).date(),
                "description": str(t.get("description") or t.get("payee") or "")[:300],
                "amount": amt,
                "account_label": label[:120],
                "ext_id": f"sf:{a.get('id')}:{t['id']}",
            }
        )
    return items


def _alert(changed: list[ExternalAccountLink]) -> None:
    if not changed:
        return
    try:
        from services import notifier

        notifier.notify(
            "Account data needs attention",
            "SimpleFIN sync found accounts that look stale or out of step with your holdings.",
            "warn",
            [(x.label, x.message) for x in changed[:10]],
        )
    except Exception:
        log.info("simplefin alert not sent", exc_info=True)


def sync() -> dict:
    s = db.session()
    cfg = _config()
    url = decrypt(cfg.access_url_encrypted)
    if not url:
        raise ValueError("SimpleFIN is not connected")
    _reserve(cfg)
    now = _now()
    start = (cfg.last_sync.replace(tzinfo=None) - timedelta(days=TX_OVERLAP_DAYS)) if cfg.last_sync else now - timedelta(days=TX_LOOKBACK_DAYS)
    start = max(start, now - timedelta(days=MAX_WINDOW_DAYS))
    try:
        payload = fetch_accounts(url, start)
    except RateLimited as e:
        cfg.last_status = "paused: rate limited"
        _pause(cfg, str(e))
        s.commit()
        e.retry_at = cfg.paused_until
        raise
    except Exception as e:
        cfg.last_status = f"error: {type(e).__name__}"[:100]
        s.commit()
        raise

    conns = {str(c.get("conn_id") or c.get("id")): c for c in payload.get("connections") or [] if isinstance(c, dict)}
    links = {x.external_id: x for x in s.query(ExternalAccountLink).filter_by(provider=PROVIDER)}
    res = ParseResult(parser="simplefin", source="simplefin")
    errs = _errors(payload)
    res.warnings += [f"SimpleFIN: {m}" for m in errs]
    if quota := next((m for m in errs if _QUOTA_WORDS.search(m)), None):
        _pause(cfg, f"SimpleFIN warned about its request limit: {quota}")
    tx_items: list[dict] = []
    attention: list[ExternalAccountLink] = []
    inv_items: list[dict] = []
    debts_changed = False

    accounts = [a for a in payload.get("accounts") or [] if str(a.get("id", ""))]
    labels = {x.external_id: x.label for x in links.values()} | {str(a["id"]): _label(a, conns)[:200] for a in accounts}
    shared = {lb for lb, n in Counter(labels.values()).items() if n > 1}
    for a in accounts:
        ext_id = str(a["id"])
        link = links.get(ext_id) or _new_link(s, ext_id, labels[ext_id], labels[ext_id] in shared, (_num(a.get("balance")) or 0) < 0)
        links[ext_id] = link
        link.label = labels[ext_id]
        if link.account_id and s.get(Account, link.account_id) is None:
            link.account_id = None  # the account was deleted
        if link.liability_id and s.get(Liability, link.liability_id) is None:
            link.liability_id = None  # the debt was deleted
        if link.mode == "cash" and not link.account_id and (_num(a.get("balance")) or 0) < 0:
            # a debt synced before liability mode existed: it was skipped every time and never fed an account
            link.mode = "liability"
            if (x := _match_liability(s, link.label)) is not None:
                link.liability_id = x.id
    s.flush()
    names = display_names(list(links.values()), s)
    res.warnings += _split_merged(s, list(links.values()), names)

    for a in accounts:
        ext_id = str(a["id"])
        link = links[ext_id]
        label = link.label
        before = link.status
        bal = _num(a.get("balance"))
        if bal is None:
            res.row_errors.append({"line": 0, "symbol": ext_id[-4:], "level": "error", "error": f"{label}: unreadable balance; skipped"})
            link.status, link.message = "skipped", "Unreadable balance from SimpleFIN."
            continue
        if a.get("currency", "USD") != "USD":
            res.row_errors.append({"line": 0, "symbol": ext_id[-4:], "level": "error", "error": f"{label}: {a['currency']} not converted; skipped"})
            link.status, link.message = "skipped", f"{a['currency']} accounts are not converted."
            continue
        if link.mode == "liability":
            stale = _freshness(link, bal, _epoch(a.get("balance-date")), now)
            debt = s.get(Liability, link.liability_id) if link.liability_id else None
            if debt is None:
                link.status, link.message = "skipped", "Pick the debt this balance belongs to (or create one) to keep it current."
            else:
                owed = _owed(bal)
                debts_changed |= abs(debt.balance - owed) >= 0.005
                debt.balance = owed
                link.drift_pct = None
                link.status, link.message = "ok", f"Balance owed applied to {debt.name}."
                if link.import_transactions:
                    tx_items += _tx_items(a, label)
            if stale and debt is not None:
                link.status, link.message = "stale", stale
            if link.status == "stale" and before != link.status:
                attention.append(link)
            continue
        if bal < 0:
            res.row_errors.append(
                {"line": 0, "symbol": ext_id[-4:], "level": "warn", "error": f"{label}: negative balance skipped (track debts under Liabilities)"}
            )
            link.status, link.message = "skipped", "Negative balance: track debts under Liabilities."
            continue
        if link.mode == "ignore":
            link.status, link.message = "skipped", "Ignored."
            continue

        stale = _freshness(link, bal, _epoch(a.get("balance-date")), now)
        mode = link.mode
        positions = _positions(a) if mode == "holdings" and link.account_id else []
        if mode == "cash":
            if not link.account_id:
                link.account_id = _account_for(s, link, names[link.id], label in shared).id
            res.rows.append(
                ParsedRow(
                    symbol=_sf_symbol(ext_id),
                    name=label,
                    shares=bal,
                    price=1.0,
                    market_value=bal,
                    asset_class="MONEY_MARKET",
                    account_name=label,
                    account_id=link.account_id,
                )
            )
            link.drift_pct = None
            link.status, link.message = "ok", "Balance applied."
            if link.import_transactions:
                tx_items += _tx_items(a, label)
        elif positions:
            aid = link.account_id
            res.rows += [
                ParsedRow(p["symbol"], p["name"], p["shares"], p["price"], p["market_value"], p["cost"], account_name=label, account_id=aid) for p in positions
            ]
            rest = bal - sum(p["market_value"] for p in positions)
            if rest > 0.01:
                cash = ParsedRow("SF-CASH", "Cash (SimpleFIN remainder)", rest, 1.0, rest, asset_class="MONEY_MARKET", account_name=label, account_id=aid)
                res.rows.append(cash)
            link.drift_pct = None
            link.status, link.message = "ok", f"{len(positions)} positions from SimpleFIN (not part of the protocol spec; check them)."
        else:
            link.status, link.message = _drift(s, link, bal)
            if mode == "holdings":
                link.message = "SimpleFIN sent no positions; compared totals instead. " + link.message
        if mode != "cash" and link.import_transactions and link.account_id:  # investment activity: contributions and withdrawals become performance cash flows
            inv_items += [it | {"account_id": link.account_id} for it in _tx_items(a, label)]
        if stale:
            link.status, link.message = "stale", stale
        if link.status in ("stale", "drift") and before != link.status:
            attention.append(link)

    s.flush()
    out = ingestion.apply_parse(res, "simplefin", None, None) if res.rows else {"rows": 0, "accounts": [], "unchanged": []}
    if debts_changed:
        ingestion.snapshot_net_worth(s)  # one row per day, so this only refreshes what apply_parse may have recorded
    tx = transactions.import_rows(tx_items) if tx_items else {"added": 0, "duplicates": 0}
    flows = investment_flows.record(s, inv_items) if inv_items else {"added": 0}  # after bank rows, so transfers find their other leg
    cfg.last_sync, cfg.last_sync_by = _now(), instance_name()
    flagged = sum(1 for x in links.values() if x.status in ("stale", "drift"))
    cfg.last_status = f"ok: {len(links)} accounts" + (f", {flagged} need attention" if flagged else "")
    s.commit()
    _alert(attention)
    return {
        **out,
        "row_errors": res.row_errors,
        "warnings": res.warnings,
        "money_check": money(sum(r.market_value for r in res.rows)),
        "transactions": {"added": tx["added"], "duplicates": tx["duplicates"]},
        "cash_flows": flows,
        "attention": [link_dict(x, s) for x in links.values() if x.status in ("stale", "drift")],
    }
