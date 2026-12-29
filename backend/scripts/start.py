"""Container entrypoint: check the configuration, protect the database across upgrades, then hand PID 1 to gunicorn.

    python -m scripts.start serve            # default CMD: checks -> pre-upgrade backup -> migrate -> exec gunicorn
    python -m scripts.start migrate          # same checks and backup, then exit
    python -m scripts.start backup [--keep N]
    python -m scripts.start restore FILE --force   (stop the app first)
    python -m scripts.start seed             # demo data
    python -m scripts.start mcp [--http]     # read-only MCP server
    python -m scripts.start version
    python -m scripts.start health           # exit 0 when /api/health answers (container healthchecks)

Upgrades: when the database is behind this image's migrations, a WAL-safe copy is written to
data/backups/pre-upgrade/ (newest 5 kept) before `alembic upgrade`. When the database is *ahead* of this image
(an older image started on a newer database), it refuses to start instead of failing half-way.
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:  # `python scripts/start.py` as well as `python -m scripts.start`
    sys.path.insert(0, str(BACKEND))

PRE_UPGRADE_KEEP = 5


@dataclass(frozen=True)
class DbState:
    current: tuple[str, ...]  # revisions stamped in the database (empty: new or never migrated)
    heads: tuple[str, ...]  # this image's migration heads
    unknown: tuple[str, ...]  # stamped revisions this image does not know: the database is newer than the image

    @property
    def status(self) -> str:
        if self.unknown:
            return "ahead"
        if not self.current:
            return "empty"
        return "current" if set(self.current) == set(self.heads) else "behind"


def _alembic_config(url: str):
    from alembic.config import Config as AlembicConfig

    cfg = AlembicConfig(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    cfg.attributes["url"] = url
    cfg.attributes["keep_app_logging"] = True
    return cfg


def db_state(url: str) -> DbState:
    from alembic.runtime.migration import MigrationContext
    from alembic.script import ScriptDirectory
    from alembic.util.exc import CommandError
    from sqlalchemy import create_engine

    script = ScriptDirectory.from_config(_alembic_config(url))
    path = sqlite_path(url)
    if path and not path.exists():
        return DbState((), tuple(script.get_heads()), ())  # do not create the file just to look at it
    engine = create_engine(url)
    try:
        with engine.connect() as conn:
            current = tuple(MigrationContext.configure(conn).get_current_heads())
    finally:
        engine.dispose()
    unknown = []
    for rev in current:
        try:
            if script.get_revision(rev) is None:
                unknown.append(rev)
        except CommandError:  # alembic raises ResolutionError (a CommandError) for a revision it has never seen
            unknown.append(rev)
    return DbState(current, tuple(script.get_heads()), tuple(unknown))


def sqlite_path(url: str) -> Path | None:
    from sqlalchemy.engine import make_url

    u = make_url(url)
    if not u.drivername.startswith("sqlite") or not u.database or u.database == ":memory:":
        return None
    return Path(u.database)


def backup_dir(url: str) -> Path:
    path = sqlite_path(url)
    return (path.parent if path else BACKEND.parent / "data") / "backups"


def pre_upgrade_backup(url: str, state: DbState) -> Path | None:
    """WAL-safe copy of a SQLite database before migrating it; Postgres users are pointed at pg_dump instead."""
    from scripts.backup import backup

    path = sqlite_path(url)
    if path is None:
        print("note: non-SQLite database; take a pg_dump before upgrading, no automatic pre-upgrade copy is made", file=sys.stderr)
        return None
    if not path.exists():
        return None
    dest = backup(path, backup_dir(url) / "pre-upgrade", keep=PRE_UPGRADE_KEEP)
    labelled = dest.with_name(f"{dest.stem}-from-{'+'.join(state.current) or 'unversioned'}.db")
    dest.rename(labelled)
    return labelled


def check_db_location(url: str) -> None:
    """/app/data is bundled reference data: a database or volume there hides it and is lost on upgrade."""
    path = sqlite_path(url)
    if path is not None and path.resolve().is_relative_to(BACKEND):
        raise SystemExit(
            f"AlphaBridge will not start: DATABASE_URL points inside the application directory ({path}).\n"
            "Keep the database in the data volume: set DATABASE_URL=sqlite:////data/alphabridge.db (or remove it from\n"
            "your .env to use that default) and mount your volume at /data instead of /app/data. An existing database\n"
            "file moves with the volume; nothing else changes."
        )


def prepare_database(url: str) -> DbState:
    """Refuse a database newer than this image; back up and migrate one that is older. Returns the state found."""
    state = db_state(url)
    if state.status == "ahead":
        raise SystemExit(
            f"AlphaBridge will not start: the database is at migration {', '.join(state.unknown)}, which this image "
            f"(migrations up to {', '.join(state.heads)}) does not know. It was upgraded by a newer AlphaBridge. "
            f"Run that newer image tag again, or restore the copy taken before that upgrade from {backup_dir(url) / 'pre-upgrade'} "
            "with `python -m scripts.start restore FILE --force`."
        )
    path = sqlite_path(url)
    has_data = bool(path and path.exists() and path.stat().st_size)
    if state.status == "behind" or (state.status == "empty" and has_data):  # an unstamped file with data is still worth a copy
        dest = pre_upgrade_backup(url, state)
        if dest:
            print(f"pre-upgrade backup: {dest}", file=sys.stderr)
    if state.status != "current":
        import db

        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
        db.migrate(url)
    return state


def gunicorn_argv() -> list[str]:
    # One worker: the in-process scheduler must not be duplicated. Scale with threads.
    return [
        "gunicorn",
        "-w",
        "1",
        "--threads",
        os.getenv("WEB_THREADS", "8"),
        "--no-control-socket",
        "--graceful-timeout",
        "20",
        "-b",
        f"0.0.0.0:{os.getenv('PORT', '5000')}",
        "wsgi:app",
    ]


def health(timeout: float = 4.0) -> int:
    """Container healthcheck without shell quoting (Quadlet HealthCmd, compose, Dockerfile)."""
    import urllib.request

    url = f"http://127.0.0.1:{os.getenv('PORT', '5000')}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # nosec B310
            return 0 if resp.status == 200 else 1
    except OSError as exc:
        print(f"unhealthy: {exc}", file=sys.stderr)
        return 1


def apply_preview_env() -> list[str]:
    """In a preview container, load the runner's generated secrets into the environment before config is read.

    Returns why a live preview must not start (see preview_seed); empty outside a preview.
    """
    import preview_seed

    os.environ.update(preview_seed.preview_env())
    return preview_seed.live_problems()


def main(argv: list[str] | None = None) -> int:
    preview_errors = apply_preview_env()  # before importing config: Config reads the environment at import time
    from config import Config, check_production_config, is_production
    from version import version_info

    args = list(sys.argv[1:] if argv is None else argv) or ["serve"]
    cmd, rest = args[0], args[1:]
    url = Config.DATABASE_URL
    os.chdir(BACKEND)

    if cmd == "health":
        return health()
    if cmd == "version":
        print(" ".join(f"{k}={v}" for k, v in version_info().items()))
        return 0
    if cmd in ("serve", "migrate"):
        if preview_errors:
            raise SystemExit("AlphaBridge will not start: " + "; ".join(preview_errors))
        check_production_config()
        if is_production():
            check_db_location(url)
        info = version_info()
        print(f"AlphaBridge {info['version']} ({info['channel']}, {info['commit'][:12] or 'unknown commit'})", file=sys.stderr)
        prepare_database(url)
        if cmd == "migrate":
            return 0
        os.execvp("gunicorn", gunicorn_argv())  # noqa: S606, S607 - replaces this process so gunicorn receives SIGTERM directly
    if cmd in ("backup", "restore"):
        from scripts import backup as sqlite_backup

        path = sqlite_path(url)
        if path is None:
            print("error: backup/restore here is for SQLite; use pg_dump/pg_restore for Postgres", file=sys.stderr)
            return 2
        extra = ["--out", str(backup_dir(url))] if cmd == "backup" else []
        return sqlite_backup.main([cmd, *rest, "--db", str(path), *extra])
    if cmd == "seed":
        os.execvp(sys.executable, [sys.executable, "-m", "seed", *rest])  # noqa: S606
    if cmd == "mcp":
        os.execvp(sys.executable, [sys.executable, "mcp_server.py", *rest])  # noqa: S606
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
