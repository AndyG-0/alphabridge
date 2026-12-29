"""Container entrypoint: production secret guard, pre-upgrade backups, refusing a database newer than the image."""

from pathlib import Path

import pytest
from alembic.config import Config as AlembicConfig
from sqlalchemy import create_engine, text

import config
from alembic import command
from app import create_app
from scripts import start

BACKEND = Path(__file__).resolve().parents[1]
GOOD = "x" * 40
OTHER = "y" * 40


def _upgrade(url: str, rev: str) -> None:
    cfg = AlembicConfig(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["keep_app_logging"] = True
    command.upgrade(cfg, rev)


# --- production secret guard -------------------------------------------------


@pytest.mark.parametrize(
    ("token", "secret", "reason"),
    [
        ("", OTHER, "ACCESS_TOKEN is empty"),
        ("change-me", OTHER, "ACCESS_TOKEN is a placeholder"),
        (GOOD, "change-me-too", "APP_SECRET is a placeholder"),
        (GOOD, "dev-insecure-secret-change-me", "APP_SECRET is a placeholder"),
        ("short", OTHER, "ACCESS_TOKEN is shorter than 32"),
        (GOOD, GOOD, "must differ"),
    ],
)
def test_production_refuses_weak_secrets(monkeypatch, token, secret, reason):
    monkeypatch.setenv("ALPHABRIDGE_ENV", "production")
    with pytest.raises(SystemExit, match=reason):
        config.check_production_config(token, secret)


def test_production_accepts_strong_secrets(monkeypatch):
    monkeypatch.setenv("ALPHABRIDGE_ENV", "production")
    config.check_production_config(GOOD, OTHER)


def test_dev_is_not_guarded(monkeypatch):
    monkeypatch.delenv("ALPHABRIDGE_ENV", raising=False)
    config.check_production_config("", "dev-insecure-secret-change-me")


def test_create_app_applies_the_guard_outside_tests(monkeypatch):
    monkeypatch.setenv("ALPHABRIDGE_ENV", "production")
    with pytest.raises(SystemExit, match="ACCESS_TOKEN is empty"):
        create_app({"DATABASE_URL": "sqlite://", "ACCESS_TOKEN": "", "APP_SECRET": OTHER})


# --- database preparation ----------------------------------------------------


def test_new_database_is_migrated_without_a_backup(tmp_path):
    url = f"sqlite:///{tmp_path / 'data' / 'ab.db'}"
    state = start.prepare_database(url)
    assert state.status == "empty"
    assert start.db_state(url).status == "current"
    assert not (tmp_path / "data" / "backups").exists()


def test_current_database_is_left_alone(tmp_path):
    url = f"sqlite:///{tmp_path / 'ab.db'}"
    _upgrade(url, "head")
    assert start.prepare_database(url).status == "current"
    assert not (tmp_path / "backups").exists()


def test_older_database_is_backed_up_then_upgraded(tmp_path):
    url = f"sqlite:///{tmp_path / 'ab.db'}"
    _upgrade(url, "e5f6a7b8c9d0")
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(text("CREATE TABLE probe (v TEXT)"))
        c.execute(text("INSERT INTO probe VALUES ('kept')"))
    engine.dispose()

    assert start.prepare_database(url).status == "behind"
    assert start.db_state(url).status == "current"
    (copy,) = (tmp_path / "backups" / "pre-upgrade").glob("*.db")
    assert copy.name.endswith("-from-e5f6a7b8c9d0.db")
    snap = create_engine(f"sqlite:///{copy}")
    with snap.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "e5f6a7b8c9d0"
        assert c.execute(text("SELECT v FROM probe")).scalar() == "kept"
    snap.dispose()


def test_pre_upgrade_backups_are_rotated(tmp_path):
    url = f"sqlite:///{tmp_path / 'ab.db'}"
    _upgrade(url, "e5f6a7b8c9d0")
    state = start.db_state(url)
    for _ in range(start.PRE_UPGRADE_KEEP + 2):
        start.pre_upgrade_backup(url, state)
    assert len(list((tmp_path / "backups" / "pre-upgrade").glob("*.db"))) == start.PRE_UPGRADE_KEEP


def test_database_newer_than_the_image_is_refused(tmp_path):
    url = f"sqlite:///{tmp_path / 'ab.db'}"
    _upgrade(url, "head")
    engine = create_engine(url)
    with engine.begin() as c:
        c.execute(text("UPDATE alembic_version SET version_num = 'ffffffffffff'"))
    engine.dispose()
    assert start.db_state(url).status == "ahead"
    with pytest.raises(SystemExit, match=r"ffffffffffff.*newer AlphaBridge"):
        start.prepare_database(url)


def test_non_sqlite_has_no_automatic_copy(capsys):
    state = start.DbState(("a",), ("b",), ())
    assert start.pre_upgrade_backup("postgresql+psycopg://u:p@db/ab", state) is None
    assert "pg_dump" in capsys.readouterr().err


# --- commands ----------------------------------------------------------------


def test_gunicorn_keeps_one_worker(monkeypatch):
    monkeypatch.setenv("WEB_THREADS", "4")
    argv = start.gunicorn_argv()
    assert argv[argv.index("-w") + 1] == "1"
    assert argv[argv.index("--threads") + 1] == "4"
    assert argv[-1] == "wsgi:app"


def test_database_inside_the_app_dir_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="mount your volume at /data"):
        start.check_db_location(f"sqlite:///{start.BACKEND / 'data' / 'alphabridge.db'}")
    start.check_db_location(f"sqlite:///{tmp_path / 'alphabridge.db'}")
    start.check_db_location("postgresql+psycopg://u:p@db/ab")


def test_health_command(monkeypatch):
    import http.server
    import threading

    class Ok(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/api/health" else 404)
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("PORT", str(srv.server_port))
        assert start.health() == 0
    finally:
        srv.shutdown()
        srv.server_close()
    assert start.health(timeout=0.5) == 1  # nothing listening any more


def test_serve_execs_gunicorn_after_migrating(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'ab.db'}"
    monkeypatch.setattr(config.Config, "DATABASE_URL", url)
    monkeypatch.delenv("ALPHABRIDGE_ENV", raising=False)
    calls = []
    monkeypatch.setattr(start.os, "execvp", lambda f, a: calls.append(a))
    monkeypatch.setattr(start.os, "chdir", lambda _p: None)
    start.main(["serve"])
    assert calls[0][0] == "gunicorn"
    assert start.db_state(url).status == "current"


def test_live_preview_with_the_public_demo_token_does_not_start(tmp_path, monkeypatch):
    import preview_seed

    monkeypatch.setattr(preview_seed, "SECRETS_DIR", tmp_path)  # the runner generated nothing
    monkeypatch.setenv("PREVIEW_PROFILE", "live")
    monkeypatch.setenv("ACCESS_TOKEN", preview_seed.DEMO_ACCESS_TOKEN)
    monkeypatch.setenv("APP_SECRET", OTHER)
    calls = []
    monkeypatch.setattr(start.os, "execvp", lambda f, a: calls.append(a))
    monkeypatch.setattr(start.os, "chdir", lambda _p: None)
    with pytest.raises(SystemExit, match="generated ACCESS_TOKEN"):
        start.main(["serve"])
    assert calls == []


def test_preview_loads_generated_secrets_before_serving(tmp_path, monkeypatch):
    import preview_seed

    (tmp_path / "ACCESS_TOKEN").write_text(GOOD)
    (tmp_path / "APP_SECRET").write_text(OTHER)
    monkeypatch.setattr(preview_seed, "SECRETS_DIR", tmp_path)
    monkeypatch.setenv("PREVIEW_PROFILE", "live")
    monkeypatch.setenv("ACCESS_TOKEN", preview_seed.DEMO_ACCESS_TOKEN)
    monkeypatch.setenv("APP_SECRET", preview_seed.DEMO_APP_SECRET_PREFIX + "1")
    monkeypatch.setenv("PREVIEW_DEMO_AUTH_MAX_FAILURES", "500")
    monkeypatch.delenv("AUTH_MAX_FAILURES", raising=False)
    assert start.apply_preview_env() == []
    assert start.os.environ["ACCESS_TOKEN"] == GOOD and start.os.environ["APP_SECRET"] == OTHER
    assert "AUTH_MAX_FAILURES" not in start.os.environ


def test_backup_command_writes_next_to_the_database(tmp_path, monkeypatch, capsys):
    url = f"sqlite:///{tmp_path / 'ab.db'}"
    _upgrade(url, "head")
    monkeypatch.setattr(config.Config, "DATABASE_URL", url)
    monkeypatch.setattr(start.os, "chdir", lambda _p: None)
    assert start.main(["backup", "--keep", "3"]) == 0
    assert Path(capsys.readouterr().out.strip()).parent == tmp_path / "backups"


def test_unknown_command_prints_usage(capsys, monkeypatch):
    monkeypatch.setattr(start.os, "chdir", lambda _p: None)
    assert start.main(["nope"]) == 2
    assert "Container entrypoint" in capsys.readouterr().err
