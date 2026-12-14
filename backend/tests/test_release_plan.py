"""scripts/release_plan.py: next version and notes from Conventional Commits (the stable release workflow uses it)."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "release_plan.py"
_spec = importlib.util.spec_from_file_location("release_plan", _PATH)
assert _spec and _spec.loader
rp = importlib.util.module_from_spec(_spec)
sys.modules["release_plan"] = rp
_spec.loader.exec_module(rp)
C = rp.Commit


@pytest.mark.parametrize(
    ("current", "subjects", "bump", "expected"),
    [
        (None, ["feat: x"], "auto", (0, 1, 0)),
        ((0, 1, 0), ["fix: a", "docs: b"], "auto", (0, 1, 1)),
        ((0, 1, 3), ["fix: a", "feat(ui): b"], "auto", (0, 2, 0)),
        ((0, 4, 1), ["feat(deploy)!: move volume"], "auto", (0, 5, 0)),  # breaking stays minor on 0.x
        ((1, 4, 1), ["feat(deploy)!: move volume"], "auto", (2, 0, 0)),
        ((1, 4, 1), ["ci: only"], "auto", (1, 4, 2)),
        ((1, 4, 1), ["fix: a"], "major", (2, 0, 0)),
        ((0, 9, 0), ["fix: a"], "1.0.0", (1, 0, 0)),
    ],
)
def test_next_version(current, subjects, bump, expected):
    assert rp.next_version(current, [C("a" * 40, s) for s in subjects], bump) == expected


def test_breaking_footer_counts_and_explicit_version_must_be_newer():
    commits = [C("b" * 40, "refactor: rename", "Details.\n\nBREAKING CHANGE: set FOO instead of BAR")]
    assert commits[0].breaking_note == "set FOO instead of BAR"
    assert rp.next_version((1, 0, 0), commits) == (2, 0, 0)
    with pytest.raises(ValueError, match="not newer"):
        rp.next_version((1, 0, 0), commits, "1.0.0")
    with pytest.raises(ValueError, match="unknown bump"):
        rp.next_version((1, 0, 0), commits, "huge")


def test_breaking_note_stops_at_trailers_and_blank_lines():
    body = "Why.\n\nBREAKING CHANGE: move the volume\nto /data.\nCo-Authored-By: A <a@example.invalid>\nRefs #3"
    assert C("c" * 40, "feat!: x", body).breaking_note == "move the volume to /data."
    assert C("c" * 40, "feat: x", "BREAKING-CHANGE: one\n\nMore prose").breaking_note == "one"


def test_release_notes_group_by_type_and_hide_internal_changes():
    commits = [
        C("1" * 40, "feat(deploy)!: server install", "BREAKING CHANGE: mount the volume at /data"),
        C("2" * 40, "fix: rounding (#30)"),
        C("3" * 40, "ci: speed up"),
        C("4" * 40, "Old style subject (#7)"),
    ]
    notes = rp.release_notes(commits, "v0.1.0", (0, 2, 0), "o/r")
    assert "### ⚠ Breaking changes\n- **deploy:** server install (1111111)\n  mount the volume at /data" in notes
    assert "### Features\n- **deploy:** server install (1111111)" in notes
    assert "### Bug fixes\n- rounding (#30) (2222222)" in notes
    assert "speed up" not in notes
    assert "### Other changes\n- Old style subject (#7) (4444444)" in notes
    assert "compare/v0.1.0...v0.2.0" in notes


def _git(repo: Path, *args: str) -> str:
    env = {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
        "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin",
    }
    return subprocess.run(["/usr/bin/env", "git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env).stdout


def test_cli_against_a_real_repository(tmp_path, monkeypatch, capsys):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "feat: first")
    _git(repo, "tag", "v0.1.0")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "fix: second")
    _git(repo, "tag", "not-a-version")
    monkeypatch.chdir(repo)
    out_file, notes = tmp_path / "out", tmp_path / "notes.md"
    assert rp.main(["--notes", str(notes), "--github-output", str(out_file)]) == 0
    assert "version=0.1.1\ntag=v0.1.1\nprevious=v0.1.0\n" in out_file.read_text()
    assert "- second" in notes.read_text() and "first" not in notes.read_text()
    _git(repo, "tag", "v0.1.1")
    assert rp.main([]) == 1  # nothing new since the last tag
    assert "nothing to release" in capsys.readouterr().err
