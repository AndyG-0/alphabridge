import json

import pypdfium2
import pytest
import responses

import db
import seed
from models import Holding, LLMConfig
from services import export
from services.crypto import encrypt


@pytest.fixture
def seeded(app):
    seed.seed(app)
    return app


def _snapshot(s):
    d = export.export_json(s)
    d.pop("exported_at")
    return json.loads(json.dumps(d))


def test_json_round_trip(seeded):
    with seeded.app_context():
        s = db.session()
        before = _snapshot(s)
        assert before["tables"]["holding"]
        s.query(Holding).delete()
        s.commit()
        assert _snapshot(s) != before
        export.import_json(s, json.loads(json.dumps(export.export_json(s) | {"tables": before["tables"]})))
        s.commit()
        assert _snapshot(s) == before


def test_export_excludes_secrets(seeded):
    with seeded.app_context():
        s = db.session()
        cfg = s.query(LLMConfig).first() or LLMConfig()
        cfg.api_key_encrypted = encrypt("sk-secret")
        s.add(cfg)
        s.commit()
        blob = json.dumps(export.export_json(s))
        assert "sk-secret" not in blob and "llm_config" not in blob


def test_import_rejects_foreign_file(seeded):
    with seeded.app_context(), pytest.raises(ValueError):
        export.import_json(db.session(), {"tables": {}})


def test_pdf_and_csv_report(seeded):
    with seeded.app_context():
        d = export.report_data()
        pdf = export.make_pdf(export.report_lines(d) * 3)
        doc = pypdfium2.PdfDocument(pdf)
        assert len(doc) >= 1
        assert "Net worth" in doc[0].get_textpage().get_text_range()
        rows = export.report_csv(d).splitlines()
        assert rows[0].startswith("AlphaBridge plan report") and any("FSPSX" in r for r in rows)


def test_pdf_escapes_parentheses():
    pdf = export.make_pdf(["a (b) \\ c"])
    assert len(pypdfium2.PdfDocument(pdf)) == 1


def test_share_token(seeded):
    with seeded.app_context():
        t = export.make_share_token(1, now=1000)["token"]
        assert export.verify_share_token(t, now=1500) == 1
        assert export.verify_share_token(t, now=1000 + 86400 + 1) is None
        uid, exp, sig = t.split(".")
        assert export.verify_share_token(f"{uid}.{int(exp) + 999999}.{sig}", now=1500) is None
        assert export.verify_share_token(f"2.{exp}.{sig}", now=1500) is None
        assert export.verify_share_token(f"{exp}.{export._sig(f'report:{exp}')}", now=1500) is None
        assert export.verify_share_token(f"0.{exp}.{export._sig(f'report:0:{exp}')}", now=1500) is None
        assert export.verify_share_token("garbage", now=1500) is None
        assert export.verify_share_token(f"².{exp}.{sig}", now=1500) is None
        assert export.verify_share_token(f"{uid}.{exp}.é", now=1500) is None
        assert export.verify_share_token(f"{'9' * 5000}.{exp}.{sig}", now=1500) is None
        assert export.make_share_token(999, now=0)["token"].startswith(f"1.{30 * 86400}.")


def test_share_link_is_scoped_to_report(seeded):
    from app import create_app

    app = create_app({"DATABASE_URL": "sqlite://", "ACCESS_TOKEN": "tok", "TESTING": True, "APP_SECRET": "s"})
    c = app.test_client()
    h = {"Authorization": "Bearer tok"}
    token = c.post("/api/export/share", json={}, headers=h).get_json()["token"]
    assert c.get(f"/api/share/{token}/report.csv").status_code == 200
    assert c.get(f"/api/share/{token}/report.pdf").data.startswith(b"%PDF")
    assert c.get(f"/api/share/{token}/report.xlsx").status_code == 401  # not a share path
    assert c.get("/api/share/bad.token/report.csv").status_code == 404
    assert c.get("/api/share/1.9999999999.%C3%A9/report.csv").status_code == 404
    assert c.get("/api/profile").status_code == 401
    assert c.get("/api/export/json").status_code == 401


def test_share_link_is_bound_to_its_user():
    import time

    from app import create_app
    from models import Account, UserProfile

    app = create_app({"DATABASE_URL": "sqlite://", "ACCESS_TOKEN": "tok", "TESTING": True, "APP_SECRET": "s"})
    c = app.test_client()
    h1 = {"Authorization": "Bearer tok"}
    h2 = {"Authorization": "Bearer tok", "X-AlphaBridge-User": "2"}

    assert c.post("/api/users", json={"name": "Second"}, headers=h1).status_code == 201
    with app.app_context():
        s = db.session()
        a1 = Account(user_id=1, name="U1Acct", institution="X", tax_bucket="TAXABLE_BROKERAGE")
        a2 = Account(user_id=2, name="U2Acct", institution="Y", tax_bucket="TAXABLE_BROKERAGE")
        s.add_all([a1, a2])
        s.flush()
        s.add_all(
            [
                Holding(account_id=a1.id, symbol="ONEONLY", name="One", shares=1, current_price=100, market_value=100),
                Holding(account_id=a2.id, symbol="TWOONLY", name="Two", shares=2, current_price=200, market_value=400),
            ]
        )
        s.commit()

    tok1 = c.post("/api/export/share", json={}, headers=h1).get_json()["token"]
    tok2 = c.post("/api/export/share", json={}, headers=h2).get_json()["token"]

    # User 2's share link serves user 2's report (not user 1's), with or without X-AlphaBridge-User.
    r_csv = c.get(f"/api/share/{tok2}/report.csv")
    assert r_csv.status_code == 200
    assert b"TWOONLY" in r_csv.data and b"ONEONLY" not in r_csv.data
    r_pdf = c.get(f"/api/share/{tok2}/report.pdf")
    assert r_pdf.status_code == 200
    pdf_text = pypdfium2.PdfDocument(r_pdf.data)[0].get_textpage().get_text_range()
    assert "U2Acct" in pdf_text and "U1Acct" not in pdf_text

    # X-AlphaBridge-User is ignored on share routes (even pointing to another, unknown, or invalid user).
    for hdr in ({"X-AlphaBridge-User": "1"}, {"X-AlphaBridge-User": "99"}, {"X-AlphaBridge-User": "abc"}):
        r = c.get(f"/api/share/{tok2}/report.csv", headers=hdr)
        assert r.status_code == 200
        assert b"TWOONLY" in r.data and b"ONEONLY" not in r.data
    r1 = c.get(f"/api/share/{tok1}/report.csv", headers={"X-AlphaBridge-User": "2"})
    assert r1.status_code == 200
    assert b"ONEONLY" in r1.data and b"TWOONLY" not in r1.data

    # Bearer-exempt health/ready endpoints also ignore X-AlphaBridge-User.
    assert c.get("/api/health", headers={"X-AlphaBridge-User": "99"}).status_code == 200
    assert c.get("/api/ready", headers={"X-AlphaBridge-User": "99"}).status_code == 200

    # Tampered user id and legacy 2-part tokens are rejected.
    _, exp, sig = tok2.split(".")
    assert c.get(f"/api/share/1.{exp}.{sig}/report.csv").status_code == 404
    with app.app_context():
        future = int(time.time()) + 3600
        legacy = f"{future}.{export._sig(f'report:{future}')}"
        ghost = f"99.{future}.{export._sig(f'report:99:{future}')}"
    assert c.get(f"/api/share/{legacy}/report.csv").status_code == 404
    assert c.get(f"/api/share/{ghost}/report.csv").status_code == 404
    with app.app_context():
        assert db.session().get(UserProfile, 99) is None


def test_import_route_requires_confirm(client):
    assert client.post("/api/export/import", json={"data": {}}).status_code == 400
    assert client.post("/api/export/import", json={"confirm": True, "data": {"nope": 1}}).status_code == 400


def test_local_backup_encrypted_and_restorable(seeded, tmp_path, monkeypatch):
    monkeypatch.setenv("BACKUP_DEST", "local")
    monkeypatch.setenv("BACKUP_PATH", str(tmp_path))
    monkeypatch.setenv("BACKUP_KEEP", "2")
    with seeded.app_context():
        s = db.session()
        paths = [export.run_backup(s) for _ in range(3)]
        files = sorted(tmp_path.glob("*.json.enc"))
        assert len(files) == 2
        raw = files[-1].read_bytes()
        assert b"FSPSX" not in raw
        assert export.decrypt_backup(raw)["tables"]["holding"]
        with pytest.raises(ValueError):
            export.decrypt_backup(b"not-a-token")
    assert paths


@responses.activate
def test_webdav_backup(seeded, monkeypatch):
    monkeypatch.setenv("BACKUP_DEST", "webdav")
    monkeypatch.setenv("WEBDAV_URL", "https://dav.example.com/ab")
    responses.add(responses.PUT, "https://dav.example.com/ab/x.enc", status=201)
    with seeded.app_context():
        assert export.write_backup(b"x", "x.enc") == "https://dav.example.com/ab/x.enc"


def test_backup_route_needs_destination(client, monkeypatch):
    monkeypatch.delenv("BACKUP_DEST", raising=False)
    assert client.post("/api/export/backup").status_code == 400
