#!/usr/bin/env python3
"""Run pip-audit on backend/requirements.txt, skipping the timeboxed advisories in backend/pip-audit-ignore.toml.

    cd backend && . .venv/bin/activate && python ../scripts/pip_audit.py [extra pip-audit args]

Fails before auditing if an ignore entry is malformed, is timeboxed for more than 90 days, or has passed its
`until` date, so an exception can't outlive its review. Used by `make audit` and the Security workflow.
Standard library only (pip-audit itself comes from requirements-dev.txt).
"""

import datetime as dt
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
IGNORE_FILE = BACKEND / "pip-audit-ignore.toml"
MAX_DAYS = 90


@dataclass(frozen=True)
class Ignore:
    id: str
    package: str
    added: dt.date
    until: dt.date
    reason: str


def load(path: Path) -> list[Ignore]:
    data = tomllib.loads(path.read_text())
    out = []
    for i, raw in enumerate(data.get("ignore", [])):
        missing = {"id", "package", "added", "until", "reason"} - raw.keys()
        if missing:
            raise ValueError(f"{path.name} entry {i + 1}: missing {', '.join(sorted(missing))}")
        added, until = raw["added"], raw["until"]
        if not isinstance(added, dt.date) or not isinstance(until, dt.date):
            raise ValueError(f"{path.name} {raw['id']}: `added` and `until` must be TOML dates (YYYY-MM-DD)")
        if not 0 <= (until - added).days <= MAX_DAYS:
            raise ValueError(f"{path.name} {raw['id']}: `until` must be 0-{MAX_DAYS} days after `added`")
        out.append(Ignore(raw["id"], raw["package"], added, until, raw["reason"]))
    return out


def expired(ignores: list[Ignore], today: dt.date) -> list[Ignore]:
    return [ig for ig in ignores if today > ig.until]


def command(ignores: list[Ignore], extra: list[str]) -> list[str]:
    cmd = [sys.executable, "-m", "pip_audit", "-r", "requirements.txt", "--progress-spinner", "off"]
    for ig in ignores:
        cmd += ["--ignore-vuln", ig.id]
    return cmd + extra


def main(argv: list[str], today: dt.date | None = None) -> int:
    ignores = load(IGNORE_FILE)
    stale = expired(ignores, today or dt.date.today())
    if stale:
        for ig in stale:
            print(f"pip-audit ignore for {ig.id} ({ig.package}) expired on {ig.until}: {ig.reason}", file=sys.stderr)
        print(f"Upgrade the package (make lock UPGRADE=1) or re-review and re-date it in {IGNORE_FILE.name}.", file=sys.stderr)
        return 1
    for ig in ignores:
        print(f"ignoring {ig.id} ({ig.package}) until {ig.until}: {ig.reason}", file=sys.stderr)
    return subprocess.call(command(ignores, argv), cwd=BACKEND)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
