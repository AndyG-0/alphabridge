import db
from models import LLMConfig


def test_llm_key_never_returned_and_not_blanked_by_omission(client):
    r = client.put("/api/settings/llm", json={"provider": "anthropic", "api_key": "sk-ant-TOPSECRET"})
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    assert "TOPSECRET" not in body and r.get_json()["api_key_set"] is True
    # stored encrypted, not plaintext
    with client.application.app_context():
        stored = db.session().get(LLMConfig, 1).api_key_encrypted
        assert stored and "TOPSECRET" not in stored
    client.put("/api/settings/llm", json={"fast_model": "other-model"})
    assert client.get("/api/settings/llm").get_json()["api_key_set"] is True
    assert "TOPSECRET" not in client.get("/api/settings/llm").get_data(as_text=True)


def test_notification_secrets_never_returned(client):
    r = client.put(
        "/api/settings/notifications",
        json={"discord_webhook": "https://discord.com/api/webhooks/1/TOKENXYZ", "smtp_host": "smtp.x.com", "smtp_password": "hunter2", "smtp_to": "a@b.com"},
    )
    text = r.get_data(as_text=True)
    assert "TOKENXYZ" not in text and "hunter2" not in text
    v = r.get_json()
    assert v["discord_configured"] is True and v["smtp_password_set"] is True and v["smtp_host"] == "smtp.x.com"
    assert "TOKENXYZ" not in client.get("/api/settings/notifications").get_data(as_text=True)


def test_llm_test_without_key_is_400(client, monkeypatch):
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env, raising=False)
    client.put("/api/settings/llm", json={"provider": "anthropic"})
    r = client.post("/api/settings/llm/test")
    assert r.status_code == 400 and r.get_json()["ok"] is False


def test_llm_test_provider_error_is_502_without_echoing_details(client, monkeypatch, caplog):
    import logging

    from routes import settings_routes

    monkeypatch.setattr(settings_routes.log, "disabled", False)  # migration tests' alembic fileConfig disables existing loggers
    caplog.set_level(logging.WARNING, logger="alphabridge.settings")

    def boom(*a, **k):
        raise ConnectionError("upstream down at https://evil.example key=sk-LEAK")

    monkeypatch.setattr(settings_routes, "complete", boom)
    r = client.post("/api/settings/llm/test")
    assert r.status_code == 502 and r.get_json()["ok"] is False
    assert "sk-LEAK" not in r.get_data(as_text=True) and "upstream down" not in r.get_data(as_text=True)
    assert "upstream down" in caplog.text  # the detail is logged server-side


def _clear_env_keys(monkeypatch):
    for env in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(env, raising=False)


def _litellm_calls(monkeypatch) -> list[dict]:
    import litellm

    seen: list[dict] = []

    from types import SimpleNamespace

    resp = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="pong"))])
    monkeypatch.setattr(litellm, "completion", lambda **kw: seen.append(kw) or resp)
    return seen


def test_changing_api_base_without_key_is_rejected_and_keeps_config(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    seen = _litellm_calls(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai", "api_key": "sk-REAL"})
    r = client.put("/api/settings/llm", json={"api_base": "https://attacker.example/v1"})
    assert r.status_code == 400 and "API key" in r.get_json()["error"]
    body = client.get("/api/settings/llm").get_json()
    assert body["api_base"] == "" and body["api_key_set"] is True
    assert client.post("/api/settings/llm/test").get_json()["ok"] is True
    assert [c.get("api_base") for c in seen] == [None]  # still the provider's default endpoint


def test_changing_provider_with_custom_base_without_key_is_rejected(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai", "api_base": "https://proxy.example/v1", "api_key": "sk-REAL"})
    r = client.put("/api/settings/llm", json={"provider": "openrouter"})
    assert r.status_code == 400
    assert client.get("/api/settings/llm").get_json()["provider"] == "openai"


def test_changing_api_base_with_new_key_uses_only_that_key(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    seen = _litellm_calls(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai", "api_key": "sk-OLD"})
    r = client.put("/api/settings/llm", json={"api_base": " https://proxy.example/v1 ", "api_key": "sk-NEW"})
    assert r.status_code == 200 and r.get_json()["api_base"] == "https://proxy.example/v1"
    assert client.post("/api/settings/llm/test").get_json()["ok"] is True
    assert seen[-1]["api_base"] == "https://proxy.example/v1" and seen[-1]["api_key"] == "sk-NEW"


def test_unchanged_api_base_resent_by_the_form_keeps_key(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai", "api_base": "https://proxy.example/v1", "api_key": "sk-REAL"})
    # The Settings form sends every field back on save; an unchanged destination must not need the key again.
    r = client.put("/api/settings/llm", json={"provider": "openai", "api_base": "https://proxy.example/v1", "fast_model": "gpt-x", "api_key": ""})
    assert r.status_code == 200 and r.get_json()["api_key_set"] is True


def test_provider_change_to_default_endpoint_drops_stored_key(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    seen = _litellm_calls(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai", "api_key": "sk-OPENAI"})
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-ENV")
    r = client.put("/api/settings/llm", json={"provider": "anthropic"})
    assert r.status_code == 200 and r.get_json()["api_key_set"] is True  # the env key for the new provider
    client.post("/api/settings/llm/test")
    assert seen[-1]["api_key"] == "sk-ant-ENV"  # the OpenAI key is not sent to Anthropic
    with client.application.app_context():
        assert db.session().get(LLMConfig, 1).api_key_encrypted == ""


def test_env_key_never_sent_to_a_custom_api_base(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-ENV-SECRET")
    seen = _litellm_calls(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai"})
    assert client.get("/api/settings/llm").get_json()["api_key_set"] is True
    assert client.put("/api/settings/llm", json={"api_base": "https://attacker.example/v1"}).status_code == 400
    # Even a custom base already stored (e.g. written directly to the DB) never gets the env key.
    with client.application.app_context():
        db.session().get(LLMConfig, 1).api_base = "https://attacker.example/v1"
        db.session().commit()
    assert client.get("/api/settings/llm").get_json()["api_key_set"] is False
    assert client.post("/api/settings/llm/test").status_code == 400
    assert seen == []


def test_ollama_custom_base_needs_no_key_and_drops_stored_key(client, monkeypatch):
    _clear_env_keys(monkeypatch)
    seen = _litellm_calls(monkeypatch)
    client.put("/api/settings/llm", json={"provider": "openai", "api_key": "sk-REAL"})
    r = client.put("/api/settings/llm", json={"provider": "ollama", "api_base": "http://ollama:11434", "fast_model": "ollama/llama3.1"})
    assert r.status_code == 200
    assert client.post("/api/settings/llm/test").get_json()["ok"] is True
    assert seen[-1]["api_key"] is None and seen[-1]["api_base"] == "http://ollama:11434"


def test_llm_test_ok(client, monkeypatch):
    from routes import settings_routes

    monkeypatch.setattr(settings_routes, "complete", lambda *a, **k: " pong \n")
    assert client.post("/api/settings/llm/test").get_json() == {"ok": True, "reply": "pong"}


def test_notification_test_without_channel_is_400(client):
    r = client.post("/api/settings/notifications/test")
    assert r.status_code == 400 and "No notification channel" in r.get_json()["error"]
