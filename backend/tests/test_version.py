"""/api/health reports which build is running, so the UI can flag a frontend/backend version skew."""

import version


def test_health_reports_build_from_env(client, monkeypatch):
    monkeypatch.setenv("APP_VERSION", "1.2.3")
    monkeypatch.setenv("RELEASE_CHANNEL", "stable")
    monkeypatch.setenv("GIT_SHA", "abc123")
    monkeypatch.setenv("BUILD_DATE", "2026-12-13T00:00:00Z")
    body = client.get("/api/health").get_json()
    assert body == {"status": "ok", "version": "1.2.3", "channel": "stable", "commit": "abc123", "build_date": "2026-12-13T00:00:00Z"}


def test_checkout_falls_back_to_pyproject(monkeypatch):
    for var in ("APP_VERSION", "RELEASE_CHANNEL", "GIT_SHA", "BUILD_DATE"):
        monkeypatch.delenv(var, raising=False)
    info = version.version_info()
    assert info["channel"] == "dev"
    assert info["version"].count(".") == 2


def test_health_needs_no_token(authed_app):
    assert authed_app.test_client().get("/api/health").status_code == 200
