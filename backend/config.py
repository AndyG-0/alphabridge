import os
from pathlib import Path
from typing import ClassVar

BASE_DIR = Path(__file__).resolve().parent


class Config:
    DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR.parent / 'data' / 'alphabridge.db'}")
    ACCESS_TOKEN = os.getenv("ACCESS_TOKEN", "")
    APP_SECRET = os.getenv("APP_SECRET", "dev-insecure-secret-change-me")
    FRED_API_KEY = os.getenv("FRED_API_KEY", "")
    EDGAR_IDENTITY = os.getenv("EDGAR_IDENTITY", "AlphaBridge user@example.com")
    ENABLE_SCHEDULER = os.getenv("ENABLE_SCHEDULER", "0") == "1"
    MAX_CONTENT_LENGTH = 20 * 1024 * 1024
    # Same-origin by default (nginx and the Vite dev proxy both serve UI and API from one origin). Comma-separated allowlist.
    LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
    LOG_FORMAT = os.getenv("LOG_FORMAT", "json")  # json | text
    CORS_ORIGINS: ClassVar[list[str]] = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    AUTH_MAX_FAILURES = int(os.getenv("AUTH_MAX_FAILURES", "10"))
    AUTH_WINDOW_SECONDS = float(os.getenv("AUTH_WINDOW_SECONDS", "60"))
    TRUST_PROXY = os.getenv("TRUST_PROXY", "0") == "1"  # behind nginx: trust one hop of X-Forwarded-For


_PLACEHOLDERS = {"", "change-me", "change-me-too", "dev-insecure-secret-change-me", "changeme", "secret"}
MIN_SECRET_LEN = 32
SECRET_HINT = "generate one with: openssl rand -base64 48   (or: python -c 'import secrets; print(secrets.token_urlsafe(48))')"  # noqa: S105 - advice, not a secret


def is_production() -> bool:
    """The container image sets ALPHABRIDGE_ENV=production; dev, tests and `./dev.sh` leave it unset."""
    return os.getenv("ALPHABRIDGE_ENV", "").lower() == "production"


def production_config_problems(access_token: str, app_secret: str) -> list[str]:
    """Reasons this configuration must not serve a network: auth off, a placeholder, or a guessable secret."""
    problems = []
    for name, value in (("ACCESS_TOKEN", access_token), ("APP_SECRET", app_secret)):
        v = value.strip()
        if v.lower() in _PLACEHOLDERS or v.lower().startswith("change-me"):
            problems.append(f"{name} is {'empty' if not v else 'a placeholder'}")
        elif len(v) < MIN_SECRET_LEN:
            problems.append(f"{name} is shorter than {MIN_SECRET_LEN} characters")
    if access_token and access_token.strip() == app_secret.strip():
        problems.append("ACCESS_TOKEN and APP_SECRET must differ")
    return problems


def check_production_config(access_token: str | None = None, app_secret: str | None = None) -> None:
    """Refuse to start a production instance with auth disabled or default secrets (raises SystemExit with the fix)."""
    if not is_production():
        return
    token = Config.ACCESS_TOKEN if access_token is None else access_token
    secret = Config.APP_SECRET if app_secret is None else app_secret
    problems = production_config_problems(token, secret)
    if problems:
        raise SystemExit("AlphaBridge will not start: " + "; ".join(problems) + f". Set them in .env and restart; {SECRET_HINT}")
