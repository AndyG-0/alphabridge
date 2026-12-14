"""What build is running: baked into images as env vars by the release pipeline, read from pyproject.toml in a checkout."""

import os
import tomllib
from functools import cache
from pathlib import Path

_PYPROJECT = Path(__file__).resolve().parent / "pyproject.toml"


@cache
def _pyproject_version() -> str:
    try:
        return str(tomllib.loads(_PYPROJECT.read_text())["project"]["version"])
    except (OSError, KeyError, tomllib.TOMLDecodeError):
        return "0.0.0"


@cache
def _git_head() -> str:
    """Commit of a source checkout, read from .git without running git (works on detached HEADs and packed refs)."""
    git = _PYPROJECT.parent.parent / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head
        ref = head.removeprefix("ref: ")
        loose = git / ref
        if loose.exists():
            return loose.read_text().strip()
        for line in (git / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0]
    except OSError:
        pass
    return ""


def version_info() -> dict[str, str]:
    """version (semver), channel (stable | edge | dev), commit (full SHA or "") and build date (ISO 8601 or "")."""
    return {
        "version": os.getenv("APP_VERSION") or _pyproject_version(),
        "channel": os.getenv("RELEASE_CHANNEL") or "dev",
        "commit": os.getenv("GIT_SHA") or _git_head(),
        "build_date": os.getenv("BUILD_DATE", ""),
    }
