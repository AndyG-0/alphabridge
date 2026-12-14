#!/usr/bin/env python3
"""Work out the next stable release from Conventional Commit subjects since the last vX.Y.Z tag.

    python3 scripts/release_plan.py                      # print the next version and the release notes
    python3 scripts/release_plan.py --bump minor         # auto (default) | patch | minor | major | X.Y.Z
    python3 scripts/release_plan.py --ref origin/main --notes notes.md --github-output "$GITHUB_OUTPUT"

auto: a breaking change (`type!:` or a `BREAKING CHANGE:` footer) bumps major (minor while on 0.x), `feat` bumps minor,
anything else bumps patch. Used by scripts/release.sh (preview) and .github/workflows/release.yml (the real thing).
Standard library only.
"""

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass

TAG_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
SUBJECT_RE = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]*)\))?(?P<bang>!)?: (?P<desc>.+)$")
# The note runs to the next blank line or git trailer (e.g. "Co-Authored-By: ...", "Refs #12").
FOOTER_RE = re.compile(r"^BREAKING[ -]CHANGE: ?(.*?)(?=\n\s*\n|\n[A-Za-z][\w-]*(?:: | #)|\Z)", re.MULTILINE | re.DOTALL)
FIRST_VERSION = (0, 1, 0)
SECTIONS = [  # (heading, commit types); types not listed (ci, test, chore, refactor, style) are left out of the notes
    ("Features", {"feat"}),
    ("Bug fixes", {"fix"}),
    ("Performance", {"perf"}),
    ("Reverts", {"revert"}),
    ("Build and dependencies", {"build"}),
    ("Documentation", {"docs"}),
]

Version = tuple[int, int, int]


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    body: str = ""

    @property
    def parsed(self) -> re.Match[str] | None:
        return SUBJECT_RE.match(self.subject)

    @property
    def type(self) -> str | None:
        m = self.parsed
        return m["type"] if m else None

    @property
    def breaking_note(self) -> str | None:
        """The upgrade note for a breaking change, '' when marked only with '!', None when not breaking."""
        footer = FOOTER_RE.search(self.body)
        if footer:
            return " ".join(footer.group(1).split())
        m = self.parsed
        return "" if m and m["bang"] else None

    def line(self) -> str:
        m = self.parsed
        text = f"**{m['scope']}:** {m['desc']}" if m and m["scope"] else (m["desc"] if m else self.subject)
        return f"- {text} ({self.sha[:7]})"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout  # noqa: S607


def last_tag(ref: str) -> str | None:
    tags = [t for t in git("tag", "--merged", ref, "--list", "v*").split() if TAG_RE.match(t)]
    return max(tags, key=parse_version) if tags else None


def parse_version(text: str) -> Version:
    m = TAG_RE.match(text if text.startswith("v") else f"v{text}")
    if not m:
        raise ValueError(f"not a version: {text!r} (want X.Y.Z)")
    return int(m[1]), int(m[2]), int(m[3])


def commits_since(tag: str | None, ref: str) -> list[Commit]:
    span = f"{tag}..{ref}" if tag else ref
    out = git("log", "--no-merges", "--format=%H%x1f%s%x1f%b%x1e", span)
    commits = []
    for record in out.split("\x1e"):
        if record.strip():
            sha, subject, body = [*record.strip("\n").split("\x1f"), "", ""][:3]
            commits.append(Commit(sha, subject.strip(), body.strip()))
    return commits


def next_version(current: Version | None, commits: list[Commit], bump: str = "auto") -> Version:
    if re.fullmatch(r"v?\d+\.\d+\.\d+", bump):
        target = parse_version(bump)
        if current and target <= current:
            raise ValueError(f"{bump} is not newer than the last release {fmt(current)}")
        return target
    if current is None:
        return FIRST_VERSION
    if bump == "auto":
        if any(c.breaking_note is not None for c in commits):
            bump = "minor" if current[0] == 0 else "major"
        elif any(c.type == "feat" for c in commits):
            bump = "minor"
        else:
            bump = "patch"
    major, minor, patch = current
    if bump == "major":
        return major + 1, 0, 0
    if bump == "minor":
        return major, minor + 1, 0
    if bump == "patch":
        return major, minor, patch + 1
    raise ValueError(f"unknown bump {bump!r}: use auto, patch, minor, major or X.Y.Z")


def fmt(v: Version) -> str:
    return ".".join(map(str, v))


def release_notes(commits: list[Commit], previous: str | None, version: Version, repo: str = "") -> str:
    out: list[str] = []
    breaking = [c for c in commits if c.breaking_note is not None]
    if breaking:
        out.append("### ⚠ Breaking changes")
        out.extend(c.line() + (f"\n  {c.breaking_note}" if c.breaking_note else "") for c in breaking)
        out.append("")
    for heading, types in SECTIONS:
        items = [c.line() for c in commits if c.type in types]
        if items:
            out += [f"### {heading}", *items, ""]
    other = [c.line() for c in commits if c.type is None]
    if other:
        out += ["### Other changes", *other, ""]
    if not out:
        out = ["Maintenance release (CI, tests and internal changes only).", ""]
    if previous and repo:
        out.append(f"**Full diff:** https://github.com/{repo}/compare/{previous}...v{fmt(version)}")
    out.append("Install or upgrade: see [docs/install.md](https://github.com/AndyG-0/alphabridge/blob/main/docs/install.md).")
    return "\n".join(out).strip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bump", default="auto", help="auto | patch | minor | major | X.Y.Z")
    ap.add_argument("--ref", default="HEAD", help="commit to release (default HEAD)")
    ap.add_argument("--repo", default="", help="owner/name for the compare link")
    ap.add_argument("--notes", help="write the release notes to this file instead of stdout")
    ap.add_argument("--github-output", help="append version=, tag=, previous=, sha= to this file")
    args = ap.parse_args(argv)

    previous = last_tag(args.ref)
    commits = commits_since(previous, args.ref)
    if previous and not commits:
        print(f"nothing to release: {args.ref} is already {previous}", file=sys.stderr)
        return 1
    try:
        version = next_version(parse_version(previous) if previous else None, commits, args.bump)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    notes = release_notes(commits, previous, version, args.repo)
    sha = git("rev-parse", args.ref).strip()

    if args.notes:
        with open(args.notes, "w", encoding="utf-8") as f:
            f.write(notes)
    if args.github_output:
        with open(args.github_output, "a", encoding="utf-8") as f:
            f.write(f"version={fmt(version)}\ntag=v{fmt(version)}\nprevious={previous or ''}\nsha={sha}\n")
    print(f"v{fmt(version)}  (previous: {previous or 'none'}, {len(commits)} commits, {sha[:7]})")
    if not args.notes:
        print("\n" + notes)
    return 0


if __name__ == "__main__":
    sys.exit(main())
