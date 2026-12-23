"""scripts/pip_audit.py: pip-audit ignores are timeboxed and stop being honoured once they expire."""

import datetime as dt
import importlib.util
import sys
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "scripts" / "pip_audit.py"
_spec = importlib.util.spec_from_file_location("pip_audit_wrapper", _PATH)
assert _spec and _spec.loader
pa = importlib.util.module_from_spec(_spec)
sys.modules["pip_audit_wrapper"] = pa
_spec.loader.exec_module(pa)

ENTRY = 'id = "PYSEC-1"\npackage = "orjson"\nadded = 2026-12-22\nuntil = {until}\nreason = "no fix"\n'


def _write(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "ignore.toml"
    p.write_text(body)
    return p


def test_repo_ignore_file_is_valid_and_timeboxed():
    ignores = pa.load(pa.IGNORE_FILE)  # raises on a malformed entry or a window over 90 days
    assert ignores, "empty ignore list: delete the file and the wrapper instead"
    assert len({ig.id for ig in ignores}) == len(ignores)


def test_window_over_90_days_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="0-90 days"):
        pa.load(_write(tmp_path, "[[ignore]]\n" + ENTRY.format(until="2027-03-23")))


@pytest.mark.parametrize("field", ["until", "reason"])
def test_missing_field_is_rejected(tmp_path, field):
    body = "".join(line + "\n" for line in ENTRY.format(until="2027-03-22").splitlines() if not line.startswith(field))
    with pytest.raises(ValueError, match=f"missing {field}"):
        pa.load(_write(tmp_path, "[[ignore]]\n" + body))


def test_string_date_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="TOML dates"):
        pa.load(_write(tmp_path, "[[ignore]]\n" + ENTRY.format(until='"2027-03-22"')))


def test_expiry_is_inclusive_of_until(tmp_path):
    [ig] = pa.load(_write(tmp_path, "[[ignore]]\n" + ENTRY.format(until="2027-03-22")))
    assert pa.expired([ig], dt.date(2027, 3, 22)) == []
    assert pa.expired([ig], dt.date(2027, 3, 23)) == [ig]


def test_command_passes_each_ignore(tmp_path):
    ignores = pa.load(_write(tmp_path, "[[ignore]]\n" + ENTRY.format(until="2027-01-01")))
    cmd = pa.command(ignores, ["--desc", "on"])
    assert cmd[1:5] == ["-m", "pip_audit", "-r", "requirements.txt"]
    assert cmd[-4:] == ["--ignore-vuln", "PYSEC-1", "--desc", "on"]


def test_main_fails_without_auditing_once_an_ignore_expires(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(pa.subprocess, "call", lambda *a, **k: calls.append(a) or 0)
    last = max(ig.until for ig in pa.load(pa.IGNORE_FILE))
    assert pa.main([], today=last + dt.timedelta(days=1)) == 1
    assert calls == []
    assert "expired" in capsys.readouterr().err


def test_main_runs_pip_audit_with_ignores_before_expiry(monkeypatch):
    calls = []
    monkeypatch.setattr(pa.subprocess, "call", lambda cmd, cwd: calls.append((cmd, cwd)) or 0)
    first = min(ig.added for ig in pa.load(pa.IGNORE_FILE))
    assert pa.main([], today=first) == 0
    [(cmd, cwd)] = calls
    assert cwd == pa.BACKEND
    assert cmd.count("--ignore-vuln") == len(pa.load(pa.IGNORE_FILE))
