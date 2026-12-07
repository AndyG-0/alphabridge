"""SimpleFIN request budget: the bridge allows about 24 requests/day per token and disables tokens that keep exceeding it."""

import base64
from datetime import timedelta

import pytest
import responses

import db
from models import SimpleFinConfig
from services import scheduler, simplefin

CLAIM = "https://bridge.example/simplefin/claim/TOK"
ACCESS = "https://user:pw@bridge.example/simplefin"
ACCOUNTS = "https://bridge.example/simplefin/accounts"
TOKEN = base64.b64encode(CLAIM.encode()).decode()
OK = {"errors": [], "accounts": [{"id": "A1", "name": "Checking", "org": {"name": "Bank"}, "currency": "USD", "balance": "100"}]}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SIMPLEFIN_HOSTS", "bridge.example")
    for k in ("SIMPLEFIN_MIN_INTERVAL_MINUTES", "SIMPLEFIN_DAILY_BUDGET", "SIMPLEFIN_SYNCS_PER_DAY"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def clock(monkeypatch):
    """Move simplefin's clock forward without sleeping."""
    t = {"now": simplefin._now()}
    monkeypatch.setattr(simplefin, "_now", lambda: t["now"])

    def advance(**kw):
        t["now"] += timedelta(**kw)

    return advance


@pytest.fixture
def alerts(monkeypatch):
    from services import notifier

    sent: list = []
    monkeypatch.setattr(notifier, "notify", lambda *a, **k: sent.append(a) or "discord")
    return sent


def _connect(client, payload=OK):
    responses.post(CLAIM, body=ACCESS)
    responses.get(ACCOUNTS, json=payload)
    assert client.post("/api/simplefin/connect", json={"setup_token": TOKEN}).status_code == 201


def _gets() -> int:
    return sum(1 for c in responses.calls if c.request.method == "GET")


@responses.activate
def test_second_sync_within_the_hour_is_refused_without_calling_the_bridge(client, clock):
    _connect(client)
    assert client.post("/api/simplefin/sync").status_code == 200
    clock(minutes=20)
    r = client.post("/api/simplefin/sync")
    assert r.status_code == 429 and "under 60 minutes" in r.get_json()["error"] and r.get_json()["retry_at"]
    assert _gets() == 1
    clock(minutes=41)
    assert client.post("/api/simplefin/sync").status_code == 200 and _gets() == 2


@responses.activate
def test_daily_budget_is_a_rolling_24_hours(client, clock, monkeypatch):
    monkeypatch.setenv("SIMPLEFIN_DAILY_BUDGET", "3")
    _connect(client)
    for _ in range(3):
        assert client.post("/api/simplefin/sync").status_code == 200
        clock(hours=2)
    r = client.post("/api/simplefin/sync")
    assert r.status_code == 429 and "3 of 3 requests" in r.get_json()["error"]
    b = client.get("/api/simplefin").get_json()["budget"]
    assert b["used_24h"] == 3 and b["limit_24h"] == 3 and b["bridge_limit_24h"] == 24 and b["next_allowed"]
    clock(hours=19)  # the first request is now more than 24h old
    assert client.post("/api/simplefin/sync").status_code == 200 and _gets() == 4


@responses.activate
def test_quota_warning_pauses_all_syncs_for_a_day_and_alerts(client, clock, alerts):
    _connect(client, {**OK, "errlist": [{"code": "gen.quota", "msg": "You are approaching your daily request quota"}]})
    body = client.post("/api/simplefin/sync").get_json()
    assert any("quota" in w for w in body["warnings"])  # the sync itself still applied
    assert alerts and alerts[0][0] == "SimpleFIN syncing paused" and alerts[0][2] == "warn"
    st = client.get("/api/simplefin").get_json()
    assert st["budget"]["paused_until"] and "request limit" in st["budget"]["pause_reason"]
    clock(hours=6)
    assert client.post("/api/simplefin/sync").status_code == 429 and _gets() == 1
    clock(hours=19)
    assert client.post("/api/simplefin/sync").status_code == 200


@responses.activate
def test_http_429_from_the_bridge_pauses(client, alerts):
    responses.post(CLAIM, body=ACCESS)
    responses.get(ACCOUNTS, status=429)
    client.post("/api/simplefin/connect", json={"setup_token": TOKEN})
    r = client.post("/api/simplefin/sync")
    assert r.status_code == 429 and r.get_json()["retry_at"]
    assert client.get("/api/simplefin").get_json()["last_status"] == "paused: rate limited" and alerts


@responses.activate
def test_instances_sharing_a_database_do_not_both_sync(client):
    """Simulates a second process that read the config before the first one claimed the slot."""
    _connect(client)
    with client.application.app_context():
        s = db.session()
        cfg = s.query(SimpleFinConfig).one()
        stale_view = cfg.last_request  # what the other instance saw: no request yet
        s.execute(SimpleFinConfig.__table__.update().values(last_request=simplefin._now()))  # the other instance won
        s.commit()
        cfg.last_request = stale_view  # this process's stale copy
        with pytest.raises(simplefin.RateLimited, match="another instance"):
            simplefin._reserve(cfg)
    assert _gets() == 0


@responses.activate
def test_scheduled_run_skips_quietly_when_throttled(app, client):
    _connect(client)
    client.post("/api/simplefin/sync")  # a manual sync just ran
    scheduler.simplefin_sync(app)
    assert scheduler.RUNS["simplefin_sync"]["status"] == "ok" and _gets() == 1


@responses.activate
def test_first_window_is_capped_at_the_bridge_maximum(client, monkeypatch):
    _connect(client)
    with client.application.app_context():
        s = db.session()
        s.query(SimpleFinConfig).one().last_sync = simplefin._now() - timedelta(days=200)  # long offline
        s.commit()
    client.post("/api/simplefin/sync")
    start = int(responses.calls[-1].request.params["start-date"])
    assert simplefin._now().timestamp() - start <= 90 * 86400


def test_schedule_spacing_and_status_fields(client, monkeypatch):
    assert scheduler.simplefin_hours(4) == "1,7,13,19"
    assert scheduler.simplefin_hours(1) == "1" and scheduler.simplefin_hours(6) == "1,5,9,13,17,21"
    monkeypatch.setenv("SIMPLEFIN_SYNCS_PER_DAY", "48")
    assert simplefin.syncs_per_day() == 6  # capped well under the bridge's limit
    monkeypatch.setenv("SIMPLEFIN_DAILY_BUDGET", "100")
    assert simplefin.daily_budget() == 20
    monkeypatch.setenv("INSTANCE_NAME", "homelab")
    st = client.get("/api/simplefin").get_json()
    assert st["instance"] == "homelab" and st["next_scheduled"] is None  # scheduler is off in tests
