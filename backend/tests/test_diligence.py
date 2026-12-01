"""Due-diligence screen, approved supplier list and the send guardrail."""
import io

import pytest


def _project(client, name="Diligence"):
    return client.post("/api/projects", json={"name": name}).json()


def _vendor(client, pid, **kw):
    body = {"name": "Acme Gas Ltd", "website": "https://acmegas.example", "email": "sales@acmegas.example", **kw}
    return client.post(f"/api/projects/{pid}/vendors", json=body).json()


def _diligence(client, pid, vid):
    v = next(x for x in client.get(f"/api/projects/{pid}/vendors").json() if x["id"] == vid)
    return v, {c["code"]: c for c in v["diligence"]["checks"]}


def test_blocked_country_by_domain_fails_and_caps_score(client):
    p = _project(client)
    v = _vendor(client, p["id"], name="Neva Pumps", website="https://nevapumps.ru", email="a@nevapumps.ru")
    vend, checks = _diligence(client, p["id"], v["id"])
    assert checks["country"]["result"] == "fail" and vend["diligence"]["status"] == "blocked"
    assert vend["total_score"] <= 40


def test_review_country_warns_and_unknown_is_not_a_pass(client):
    p = _project(client, "Review")
    v = _vendor(client, p["id"], name="Shenzhen Valves", website="https://svalves.cn", email="x@svalves.cn")
    vend, checks = _diligence(client, p["id"], v["id"])
    assert checks["country"]["result"] == "warn" and vend["diligence"]["status"] == "review"
    assert checks["registry"]["result"] == "unknown" and checks["approved_list"]["result"] == "unknown"


def test_watchlist_matches_whole_names(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "watchlist_names", "Evil Corp")
    p = _project(client, "Watch")
    bad = _vendor(client, p["id"], name="Evil Corp Limited", website="https://evilcorp.example", email="a@evilcorp.example")
    ok = _vendor(client, p["id"], name="Devil Corporation Services", website="https://dcs.example", email="a@dcs.example")
    assert _diligence(client, p["id"], bad["id"])[1]["watchlist"]["result"] == "fail"
    assert _diligence(client, p["id"], ok["id"])[1]["watchlist"]["result"] == "pass"


def test_approved_list_import_matching_and_relationship_score(client):
    csvf = "name,website,email,notes\nAcme Gas Ltd,https://www.acmegas.example,,Framework 2024\nBeta Pumps,,info@beta.example,\n,,,\n"
    r = client.post("/api/approved-suppliers/import", files={"file": ("approved.csv", io.BytesIO(csvf.encode()), "text/csv")}).json()
    assert r["added"] == 2 and r["skipped"] == 1
    again = client.post("/api/approved-suppliers/import", files={"file": ("approved.csv", io.BytesIO(csvf.encode()), "text/csv")}).json()
    assert again["added"] == 0  # duplicates are not added twice
    p = _project(client, "Approved")
    v = _vendor(client, p["id"])  # same domain as the list entry, different spelling of the URL
    client.post(f"/api/projects/{p['id']}/vendors/rescore")
    vend, checks = _diligence(client, p["id"], v["id"])
    assert checks["approved_list"]["result"] == "pass" and "Framework 2024" in checks["approved_list"]["detail"]
    assert vend["scores"]["relationship"] == 100
    listing = client.get("/api/approved-suppliers").json()
    assert {a["name"] for a in listing} >= {"Acme Gas Ltd", "Beta Pumps"}
    assert client.delete(f"/api/approved-suppliers/{listing[0]['id']}").status_code == 200
    assert client.delete("/api/approved-suppliers/99999").status_code == 404


def test_baseline_certifications_checked_against_the_quote(client, monkeypatch):
    from app.config import get_settings
    monkeypatch.setattr(get_settings(), "baseline_certifications", "ISO 9001,CE")
    p = _project(client, "Certs")
    v = _vendor(client, p["id"], name="Certless Ltd", website="https://certless.example", email="a@certless.example")
    assert _diligence(client, p["id"], v["id"])[1]["certifications"]["result"] == "unknown"  # no quote yet
    from app.db import session_scope
    from app.models import VendorResponse
    with session_scope() as db:
        db.add(VendorResponse(project_id=p["id"], vendor_id=v["id"], extracted={"price": 100, "currency": "GBP", "certifications": ["ISO 14001"]}, missing=[]))
    client.post(f"/api/projects/{p['id']}/vendors/rescore")
    assert _diligence(client, p["id"], v["id"])[1]["certifications"]["result"] == "warn"


def test_guardrail_refuses_to_email_a_blocked_supplier(client):
    from app.db import session_scope
    from app.guardrails import GuardrailError, check_can_send
    from app.models import OutreachEmail, Project, Vendor
    p = _project(client, "Guard")
    v = _vendor(client, p["id"], name="Neva Pumps", website="https://nevapumps.ru", email="a@nevapumps.ru")
    client.post(f"/api/projects/{p['id']}/vendors/rescore")
    with session_scope() as db:
        e = OutreachEmail(project_id=p["id"], vendor_id=v["id"], to_email="a@nevapumps.ru", subject="RFQ", body="hello", status="approved")
        db.add(e)
        db.flush()
        with pytest.raises(GuardrailError, match="due-diligence"):
            check_can_send(db, db.get(Project, p["id"]), e)
        assert db.get(Vendor, v["id"]).diligence["status"] == "blocked"
