"""Set up a throwaway preview copy: python -m preview_seed

claude-queue runs this in the backend container after a PR preview passes its health checks (`.preview/preview.toml`).
It loads the fictional household from `seed.py` and marks onboarding finished, so the preview opens on a populated
Command Center instead of the setup wizard. Nothing in it is real personal or financial data.

Safe to re-run: it only seeds a database nobody has used yet (no accounts and no onboarding state), so it never
overwrites anything changed in the app. It refuses to run outside a preview (PREVIEW_PROFILE unset), and in the demo
profile it refuses unless market data is synthetic, so a misconfigured demo can never call Yahoo, FRED or SEC EDGAR.
"""

import os
import sys

PROFILES = ("demo", "live")


def problems() -> list[str]:
    profile = os.getenv("PREVIEW_PROFILE", "")
    if profile not in PROFILES:
        return [f"PREVIEW_PROFILE must be one of {', '.join(PROFILES)} (got {profile!r}); this only seeds preview copies"]
    from services import synthetic_market

    if profile == "demo" and not synthetic_market.enabled():
        return ["the demo profile needs MARKET_DATA_SOURCE=synthetic so the preview makes no market-data calls"]
    return []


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
