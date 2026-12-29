"""Set up a throwaway preview copy: python -m preview_seed

claude-queue runs this in the backend container after a PR preview passes its health checks (`.preview/preview.toml`).
It loads the fictional household from `seed.py` and marks onboarding finished, so the preview opens on a populated
Command Center instead of the setup wizard. Nothing in it is real personal or financial data.

Safe to re-run: it only seeds a database nobody has used yet (no accounts and no onboarding state), so it never
overwrites anything changed in the app. It refuses to run outside a preview (PREVIEW_PROFILE unset), and in the demo
profile it refuses unless market data is synthetic, so a misconfigured demo can never call Yahoo, FRED or SEC EDGAR.

Preview secrets: the runner writes the `[generated]` values from preview.toml to /run/secrets/<NAME>. `preview_env()`
turns them into environment overrides; `scripts/start.py` applies them before the app reads its config. APP_SECRET
always comes from the generated file when it exists. ACCESS_TOKEN does too, except in `demo`, which keeps the public
token printed on the PR (fake data only) so reviewers and the e2e suite can sign in. `live` (real keys) refuses to
start or seed with the public demo token or the predictable fallback APP_SECRET, and never gets the raised
failed-auth limit the demo uses.
"""

import os
import sys
from collections.abc import Mapping
from pathlib import Path

PROFILES = ("demo", "live")
SECRETS_DIR = Path("/run/secrets")
GENERATED = ("ACCESS_TOKEN", "APP_SECRET")
# The demo values in .preview/compose.yaml. Public (in git, on the PR), so a live preview must never run with them.
DEMO_ACCESS_TOKEN = "alphabridge-preview-demo-access-token"  # noqa: S105 - public demo token, refused for live
DEMO_APP_SECRET_PREFIX = "alphabridge-preview-app-secret-"  # noqa: S105 - predictable fallback, refused for live


def preview_env(environ: Mapping[str, str] | None = None, secrets_dir: Path | None = None) -> dict[str, str]:
    """Environment overrides for a preview container; empty outside a preview (PREVIEW_PROFILE unset)."""
    env = os.environ if environ is None else environ
    profile = env.get("PREVIEW_PROFILE", "")
    if not profile:
        return {}
    folder = SECRETS_DIR if secrets_dir is None else secrets_dir
    out = {}
    for name in GENERATED:
        if name == "ACCESS_TOKEN" and profile == "demo":
            continue
        path = folder / name
        if path.is_file() and (value := path.read_text().strip()):
            out[name] = value
    if profile == "demo" and (limit := env.get("PREVIEW_DEMO_AUTH_MAX_FAILURES")):
        out["AUTH_MAX_FAILURES"] = limit
    return out


def live_problems(environ: Mapping[str, str] | None = None, secrets_dir: Path | None = None) -> list[str]:
    """Why a live preview must not start: its token or signing key would be public or guessable."""
    env = os.environ if environ is None else environ
    if env.get("PREVIEW_PROFILE", "") != "live":
        return []
    env = {**env, **preview_env(env, secrets_dir)}
    errs = []
    if env.get("ACCESS_TOKEN", "").strip() == DEMO_ACCESS_TOKEN:
        errs.append("the live profile needs a generated ACCESS_TOKEN (/run/secrets/ACCESS_TOKEN), not the public demo token")
    if env.get("APP_SECRET", "").strip().startswith(DEMO_APP_SECRET_PREFIX):
        errs.append("the live profile needs a generated APP_SECRET (/run/secrets/APP_SECRET), not the predictable fallback")
    return errs


def problems() -> list[str]:
    profile = os.getenv("PREVIEW_PROFILE", "")
    if profile not in PROFILES:
        return [f"PREVIEW_PROFILE must be one of {', '.join(PROFILES)} (got {profile!r}); this only seeds preview copies"]
    from services import synthetic_market

    if profile == "demo" and not synthetic_market.enabled():
        return ["the demo profile needs MARKET_DATA_SOURCE=synthetic so the preview makes no market-data calls"]
    return live_problems()


def seed_preview(app) -> bool:
    """Seed demo data into an unused database. Returns True if it seeded, False if the database was already in use."""
    import db
    import seed
    from models import Account, UserProfile

    with app.app_context():
        s = db.session()
        profile = s.get(UserProfile, 1)
        if s.query(Account).count() or (profile is not None and profile.onboarding):
            return False
    seed.seed(app)
    with app.app_context():
        s = db.session()
        profile = s.get(UserProfile, 1)
        profile.onboarding = {"completed": True, "dismissed": False, "skipped": []}
        s.commit()
    return True


def main(app=None) -> int:
    if errs := problems():
        for e in errs:
            print(f"preview_seed: {e}", file=sys.stderr)
        return 2
    if app is None:
        from app import create_app

        app = create_app()
    if seed_preview(app):
        print("preview_seed: seeded the demo household")
    else:
        print("preview_seed: database already in use; left unchanged")
    return 0


if __name__ == "__main__":
    sys.exit(main())
