"""Tests for the unified error contract (#129): no raw exception text leaked to clients."""

import json
import logging

import pytest

from app import create_app


@pytest.fixture
def boom_app():
    app = create_app({"DATABASE_URL": "sqlite://", "ACCESS_TOKEN": "", "TESTING": True, "PROPAGATE_EXCEPTIONS": False})

    @app.get("/api/test-boom")
    def _boom():
        raise RuntimeError("SECRET_SQL_FRAGMENT_XYZ path=/etc/shadow")

    return app


def test_unhandled_exception_does_not_leak_details(boom_app, monkeypatch, caplog):
    import app as app_module

    monkeypatch.setattr(app_module.log, "disabled", False)  # migration tests' alembic fileConfig disables existing loggers
    caplog.set_level(logging.ERROR, logger="alphabridge")
    c = boom_app.test_client()
    r = c.get("/api/test-boom", headers={"X-Request-ID": "req-abc-123"})
    assert r.status_code == 500
    body = r.get_json()
    text = r.get_data(as_text=True)
    assert "SECRET_SQL_FRAGMENT_XYZ" not in text
    assert "/etc/shadow" not in text
    assert body["error"] == "internal error"
    assert body["request_id"] == "req-abc-123"
    assert "SECRET_SQL_FRAGMENT_XYZ" in caplog.text


def test_cash_plan_market_data_error_does_not_leak(client, monkeypatch, caplog):
    from services import market_data

    def fail(_key):
        raise RuntimeError("UPSTREAM_YAHOO_LEAK token=abc123")

    monkeypatch.setattr(market_data, "market_inputs", fail)
    caplog.set_level(logging.ERROR)
    r = client.get("/api/planner/cash/plan")
    assert r.status_code == 503
    text = r.get_data(as_text=True)
    assert "UPSTREAM_YAHOO_LEAK" not in text and "abc123" not in text
    assert r.get_json()["error"] == "Market data unavailable"


def test_chat_llm_error_does_not_leak(client, monkeypatch, caplog):
    from routes import chat_routes

    sid = client.post("/api/chat/sessions").get_json()["id"]

    def fail(*_a, **_kw):
        raise RuntimeError("LLM_INTERNAL_LEAK sk-secret-999")

    monkeypatch.setattr(chat_routes, "chat_with_tools", fail)
    caplog.set_level(logging.ERROR)
    r = client.post(f"/api/chat/sessions/{sid}/messages", json={"content": "hello"})
    assert r.status_code == 502
    text = r.get_data(as_text=True)
    assert "LLM_INTERNAL_LEAK" not in text and "sk-secret-999" not in text


def test_portfolio_upload_parse_error_logs_detail_without_echoing(client, monkeypatch):
    import io

    from services import ingestion

    def fail(_text):
        raise RuntimeError("RAW_PARSER_STACK_LEAK /tmp/secret.csv")

    monkeypatch.setattr(ingestion, "parse_csv", fail)
    r = client.post("/api/ingest", data={"file": (io.BytesIO(b"a,b\n1,2\n"), "bad.csv")}, content_type="multipart/form-data")
    assert r.status_code == 422
    text = r.get_data(as_text=True)
    assert "RAW_PARSER_STACK_LEAK" not in text
    assert "bad.csv" in r.get_json()["error"]
    # Full text is still saved in IngestionLog for import history
    log_rows = client.get("/api/ingest/log").get_json()
    assert any("RAW_PARSER_STACK_LEAK" in row["message"] for row in log_rows)


def test_liability_upload_parse_error_logs_detail_without_echoing(client, monkeypatch):
    import io

    from services import liability_ingest

    def fail(_text):
        raise RuntimeError("RAW_DEBT_PARSER_LEAK /tmp/debt.csv")

    monkeypatch.setattr(liability_ingest, "parse_csv", fail)
    r = client.post("/api/liabilities/ingest", data={"file": (io.BytesIO(b"a,b\n1,2\n"), "debt.csv")}, content_type="multipart/form-data")
    assert r.status_code == 422
    text = r.get_data(as_text=True)
    assert "RAW_DEBT_PARSER_LEAK" not in text
    assert "debt.csv" in r.get_json()["error"]
    log_rows = client.get("/api/ingest/log").get_json()
    assert any("RAW_DEBT_PARSER_LEAK" in row["message"] for row in log_rows)


def test_chat_tools_dispatch_hides_unexpected_exception_details(client, monkeypatch):
    from services import chat_tools

    monkeypatch.setitem(chat_tools.HANDLERS, "_test_boom", lambda _a: (_ for _ in ()).throw(RuntimeError("TOOL_DB_LEAK password=xyz")))
    out = json.loads(chat_tools.dispatch("_test_boom", {}))
    assert out == {"error": "tool failed"}


def test_chat_tools_dispatch_returns_user_error_message(client, monkeypatch):
    from services import chat_tools
    from services.errors import UserError

    monkeypatch.setitem(chat_tools.HANDLERS, "_test_user_err", lambda _a: (_ for _ in ()).throw(UserError("invalid preset")))
    out = json.loads(chat_tools.dispatch("_test_user_err", {}))
    assert out == {"error": "invalid preset"}


def test_llm_error_message_maps_known_errors_safely():
    from services.errors import llm_error_message

    auth_err = type("AuthenticationError", (Exception,), {})
    rate_err = type("RateLimitError", (Exception,), {})
    not_found_err = type("NotFoundError", (Exception,), {})

    assert "API key" in llm_error_message(auth_err("sk-secret-key"))
    assert "sk-secret-key" not in llm_error_message(auth_err("sk-secret-key"))
    assert "rate limit" in llm_error_message(rate_err("org-123 quota"))
    assert "model was not found" in llm_error_message(not_found_err("secret-model"))
    assert "server log" in llm_error_message(RuntimeError("raw boom"))
