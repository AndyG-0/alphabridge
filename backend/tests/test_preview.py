"""Preview copies (claude-queue): the demo seed, synthetic market data and the .preview/ contract."""

import json
import tomllib
from pathlib import Path

import pytest
import yaml

import db
import preview_seed
from models import Account, Holding, UserProfile
from services import market_data as md
from services import synthetic_market as syn

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def demo_env(monkeypatch):
    monkeypatch.setenv("PREVIEW_PROFILE", "demo")
    monkeypatch.setenv("MARKET_DATA_SOURCE", "synthetic")


def _counts(app):
    with app.app_context():
        s = db.session()
        return s.query(Account).count(), s.query(Holding).count()


# --- seed ---------------------------------------------------------------------------------------------------------


def test_refuses_without_preview_profile(app, monkeypatch, capsys):
    monkeypatch.delenv("PREVIEW_PROFILE", raising=False)
    assert preview_seed.main(app) == 2
    assert "PREVIEW_PROFILE" in capsys.readouterr().err
    assert _counts(app) == (0, 0)


def test_refuses_unknown_profile(app, monkeypatch):
    monkeypatch.setenv("PREVIEW_PROFILE", "prod")
    assert preview_seed.main(app) == 2
    assert _counts(app) == (0, 0)


def test_demo_refuses_live_market_data(app, monkeypatch, capsys):
    monkeypatch.setenv("PREVIEW_PROFILE", "demo")
    monkeypatch.delenv("MARKET_DATA_SOURCE", raising=False)
    assert preview_seed.main(app) == 2
    assert "MARKET_DATA_SOURCE=synthetic" in capsys.readouterr().err
    assert _counts(app) == (0, 0)


def test_live_profile_seeds_without_synthetic(app, monkeypatch):
    monkeypatch.setenv("PREVIEW_PROFILE", "live")
    monkeypatch.delenv("MARKET_DATA_SOURCE", raising=False)
    assert preview_seed.main(app) == 0
    assert _counts(app)[0] > 0


def test_demo_seed_populates_and_skips_the_wizard(app, client, demo_env):
    assert preview_seed.main(app) == 0
    accounts, holdings = _counts(app)
    assert accounts >= 5 and holdings >= 5
    ob = client.get("/api/onboarding").get_json()
    assert ob["completed"] is True and ob["show"] is False and ob["first_run"] is False


def test_seed_is_idempotent(app, demo_env):
    assert preview_seed.main(app) == 0
    first = _counts(app)
    assert preview_seed.main(app) == 0
    assert _counts(app) == first


def test_rerun_never_overwrites_user_changes(app, demo_env):
    assert preview_seed.main(app) == 0
    with app.app_context():
        s = db.session()
        s.get(UserProfile, 1).name = "Renamed in the app"
        for a in s.query(Account).all():
            s.delete(a)
        s.commit()
    assert preview_seed.main(app) == 0
    with app.app_context():
        s = db.session()
        assert s.get(UserProfile, 1).name == "Renamed in the app"
        assert s.query(Account).count() == 0


def test_skips_a_database_someone_started_using(app, demo_env):
    with app.app_context():
        s = db.session()
        p = s.get(UserProfile, 1) or UserProfile(id=1)
        p.name, p.onboarding = "Someone", {"step": "accounts"}
        s.merge(p)
        s.commit()
    assert preview_seed.seed_preview(app) is False
    assert _counts(app) == (0, 0)


# --- synthetic market data ---------------------------------------------------------------------------------------


def test_synthetic_mode_is_opt_in(monkeypatch):
    monkeypatch.delenv("MARKET_DATA_SOURCE", raising=False)
    assert not syn.enabled()
    monkeypatch.setenv("MARKET_DATA_SOURCE", "Synthetic")
    assert syn.enabled()


def test_synthetic_closes_are_deterministic_and_sized():
    a, b = syn.closes("VGT", "2y"), syn.closes("VGT", "2y")
    assert a == b and len(a) == 504 and all(p > 0 for p in a)
    assert syn.closes("NVDA", "1y") != syn.closes("VGT", "1y")
    assert len(syn.closes("SPY", "5d")) == 5 and syn.closes("SPY", "1y")[-1] == 600.0
    assert syn.closes("SPAXX", "1y") == [1.0] * 252
    assert 3.5 < syn.closes("^IRX", "5d")[-1] < 5.0
    assert 0.5 <= syn.closes("EURUSD=X", "5d")[-1] <= 1.6


def test_market_data_uses_synthetic_without_yfinance(app, monkeypatch):
    """With the switch on, nothing reaches yfinance, FRED or edgartools (they would raise here)."""
    import yfinance

    monkeypatch.setenv("MARKET_DATA_SOURCE", "synthetic")
    monkeypatch.setattr(yfinance, "Ticker", lambda *a, **k: (_ for _ in ()).throw(AssertionError("yfinance called")))
    monkeypatch.setattr(md.requests, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("FRED called")))
    with app.app_context():
        assert len(md.get_closes("FXAIX", "2y")) == 504
        f = md.get_fundamentals("NVDA")
        assert f["symbol"] == "NVDA" and f["trailing_pe"] > 0 and f["quote_type"] == "EQUITY"
        assert md.get_fundamentals("SPY")["quote_type"] == "ETF"
        assert sum(md.get_etf_holdings("VGT").values()) > 0
        lt = md.get_fund_lookthrough("FXAIX")
        assert lt["top_holdings"] and lt["sectors"] and lt["asset_mix"]
        m = md.macro_snapshot(fred_key="would-be-ignored")
        assert syn.NOTE in m["notes"] and 0 < m["tbill_3m"] < 0.1 and m["vix"] > 0
        assert len(md.sector_strength()) == len(md.SECTOR_ETFS)
        assert md.insider_transactions("NVDA", "demo") == []
        assert "Synthetic demo" in md.edgar_filing_context("NVDA", "demo")["risk_factors"]


def test_cash_optimizer_works_on_synthetic_data(client, demo_env):
    preview_seed.main(client.application)
    r = client.get("/api/planner/cash")
    assert r.status_code == 200, r.get_json()
    assert syn.NOTE in str(r.get_json())


# --- the .preview/ contract --------------------------------------------------------------------------------------


def test_preview_contract_matches_the_app():
    contract = tomllib.loads((ROOT / ".preview" / "preview.toml").read_text())
    compose = yaml.safe_load((ROOT / ".preview" / "compose.yaml").read_text())
    services = compose["services"]
    assert contract["seed"].split(":", 1) == ["backend", " python -m preview_seed"]
    assert (ROOT / "backend" / "preview_seed.py").is_file()
    env = services["backend"]["environment"]
    assert env["MARKET_DATA_SOURCE"] == "synthetic" and env["ENABLE_SCHEDULER"] == "0"
    assert env["PREVIEW_PROFILE"] == "${PREVIEW_PROFILE}"
    # the demo login printed on the PR is the token the backend gets, and it passes the production secret guard
    from config import production_config_problems

    assert env["ACCESS_TOKEN"] in contract["login"]
    assert production_config_problems(env["ACCESS_TOKEN"], env["APP_SECRET"].replace("${PREVIEW_ID}", "1")) == []
    # the e2e gate: a service `up` never starts, built from preview-e2e/, signing in with the same demo token
    assert contract["e2e"].split(":", 1)[0] == "e2e"
    e2e = services["e2e"]
    assert e2e["profiles"] == ["e2e"] and e2e["build"]["context"] == "../preview-e2e"
    assert e2e["environment"]["BASE_URL"] == "${PREVIEW_URL_FRONTEND}"
    assert f"'{env['ACCESS_TOKEN']}'" in (ROOT / "preview-e2e" / "tests" / "smoke.spec.ts").read_text()
    pinned = json.loads((ROOT / "preview-e2e" / "package.json").read_text())["devDependencies"]["@playwright/test"]
    assert f"playwright:v{pinned}-noble@sha256:" in (ROOT / "preview-e2e" / "Dockerfile").read_text()
    # nothing in the preview may reach real accounts or keys
    for svc in services.values():
        assert "ports" not in svc and "env_file" not in svc
        assert not any(k.endswith("_API_KEY") for k in svc.get("environment", {}))
