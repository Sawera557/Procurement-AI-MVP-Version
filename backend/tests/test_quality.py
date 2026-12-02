"""Requirement structuring, vendor identity/qualification, blockers, security gates and project hygiene."""
import pytest

from app.config import get_settings
from app.models import Project, Requirement, Vendor, VendorEvidence
from app.services import req_normalize as rn
from app.services import vendor_quality as vq


# ------------------------------------------------------------------ requirement extraction
@pytest.mark.parametrize("text,cat,label,value,unit,op", [
    ("3 Units", "technical", "Quantity", "3", "units", ""),
    ("Delivery by 30 Dec 2026", "delivery", "Delivery deadline", "2026-12-30", "", "<="),
    ("Minimum 10 bar", "technical", "Operating pressure", "10", "bar", ">="),
    ("Flow rate of at least 500 m3/h", "technical", "Flow rate", "500", "m3/h", ">="),
    ("Total budget must not exceed £500,000", "budget", "Budget ceiling", "500000", "GBP", "<="),
])
def test_values_get_labels_units_and_direction(text, cat, label, value, unit, op):
    s = rn.structure(text, cat)
    assert (s["label"], s["value"], s["unit"], s["operator"]) == (label, value, unit, op)
    assert s["issues"] == []


def test_bare_budget_is_flagged_not_guessed():
    s = rn.structure("500000", "budget")
    assert s["value"] == "500000" and s["unit"] == "" and any("Currency" in i for i in s["issues"])


def test_priority_and_duplicates_and_conflicts():
    assert rn.structure("The pump shall be rated Minimum 10 bar", "technical")["priority"] == "mandatory"
    assert rn.structure("Ideally supplied in stainless steel", "technical")["priority"] == "preferred"
    items = []
    for t in ("Stainless Steel 316", "SS 316 casing", "Casing material: stainless steel 316"):
        items.append({**rn.structure(t, "technical"), "text": t, "category": "technical"})
    items += [{**rn.structure(t, "technical"), "text": t, "category": "technical"} for t in ("Minimum 10 bar", "Minimum 16 bar")]
    out = rn.dedupe_and_validate(items)
    assert sum(1 for i in out if i["label"] == "Material") == 1  # one material, three phrasings
    pressure = [i for i in out if i["label"] == "Operating pressure"]
    assert len(pressure) == 2 and all(any("Conflicts" in x for x in i["issues"]) for i in pressure)


def test_past_deadline_is_flagged():
    assert any("past" in i for i in rn.structure("Delivery by 30 Dec 2001", "delivery")["issues"])


def test_labelled_fields_from_llm_win_over_rules():
    s = rn.structure("30 Dec 2026", "delivery", {"label": "Site acceptance date", "priority": "preferred"})
    assert s["label"] == "Site acceptance date" and s["priority"] == "preferred" and s["value"] == "2026-12-30"


# ------------------------------------------------------------------ vendor identity
def test_company_name_not_product_title():
    assert vq.pick_company_name("ESLHT Series Pump | DESMI", "desmi.com")[0] == "DESMI"
    assert vq.pick_company_name("Welcome", "sulzer.com")[0] == "Sulzer"
    assert vq.pick_company_name("Centrifugal Pumps - Buy Online", "acmeflow.co.uk")[0] == "Acmeflow"
    assert vq.pick_company_name("Grundfos Pumps Ltd - Industrial pumps", "grundfos.com")[0] == "Grundfos Pumps Ltd"


def test_country_phone_address_extraction():
    assert vq.infer_country("Unit 4, Park Road, Leeds LS1 4AB") == "United Kingdom"
    assert vq.infer_country("", "desmi.dk") == "Denmark"
    assert vq.infer_country("", "example.com", "+45 9632 8000") == "Denmark"
    assert vq.extract_phones("Call +44 (0)113 496 0000 today") == ["+44 (0)113 496 0000"]
    assert vq.extract_address("Our site: Unit 4, Park Road, Leeds LS1 4AB. Open daily").endswith("Leeds LS1 4AB")


def _vendor(name, text, source="google_search", **kw):
    v = Vendor(project_id=1, name=name, source=source, profile={"site_text": text}, **kw)
    v.evidence = []
    return v


def test_qualification_rejects_unrelated_companies_with_reasons():
    p = Project(name="Industrial Pumps", description="")
    reqs = [Requirement(project_id=1, category="technical", text="The pump shall deliver 500 m3/h in stainless steel casing")]
    pump = vq.qualify(p, reqs, _vendor("DESMI", "We manufacture centrifugal pumps and pump systems for marine and industry " * 3))
    tools = vq.qualify(p, reqs, _vendor("Acme Tools", "Quality hand tools, spanners and screwdrivers. Add to basket. Free shipping. " * 5))
    directory = vq.qualify(p, reqs, _vendor("Top 10 pump list", "A directory of pump suppliers", company_type="directory"))
    assert pump["status"] == "qualified" and "pump" in pump["matched"]
    assert tools["status"] == "rejected" and "hand tools" in tools["reasons"][0]
    assert directory["status"] == "rejected"
    mine = vq.qualify(p, reqs, _vendor("Own Supplier", "", source="upload"))
    assert mine["status"] == "qualified"  # the manager's own list is trusted


# ------------------------------------------------------------------ blockers, security, hygiene
def test_blockers_explain_what_to_do(client):
    pid = client.post("/api/projects", json={"name": "Blocker Demo"}).json()["id"]
    d = client.get(f"/api/projects/{pid}").json()
    assert d["blocker_summary"]["blocked"]
    b = next(x for x in d["blockers"] if x["code"] == "no_documents")
    assert b["action"]["kind"] == "tab" and b["action"]["target"] == "Documents" and b["detail"]


def test_api_fails_closed_without_token(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "dev_mode", False)
    monkeypatch.setattr(s, "api_token", "")
    assert client.get("/api/projects").status_code == 503
    monkeypatch.setattr(s, "api_token", "x" * 40)
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"Authorization": "Bearer " + "x" * 40}).status_code == 200
    assert client.get("/api/health").status_code == 200  # health stays public


def test_security_report_lists_findings(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "require_legal_act_confirmation", False)
    codes = {f["code"] for f in client.get("/api/security").json()["findings"]}
    assert "legal_gate_off" in codes
    assert "legal-secret" not in client.get("/api/security").text  # findings never echo secret values


def test_duplicate_projects_are_archived_not_deleted(client):
    a = client.post("/api/projects", json={"name": "Dup Project"}).json()["id"]
    b = client.post("/api/projects", json={"name": "dup  project"}).json()["id"]
    client.post(f"/api/projects/{a}/documents", files={"file": ("s.txt", b"The pump must deliver 500 m3/h.")}, data={"kind": "technical"})
    res = client.post("/api/projects/dedupe").json()
    assert len(res["archived"]) >= 1
    listed = {p["id"] for p in client.get("/api/projects").json()}
    assert (a in listed) and (b not in listed)  # the one with real work in it is kept, even though it is older
    gone = b
    assert gone in {p["id"] for p in client.get("/api/projects?include_archived=true").json()}
    client.post(f"/api/projects/{gone}/archive?restore=true")
    assert gone in {p["id"] for p in client.get("/api/projects").json()}


def test_requirement_edit_clears_stale_issue(client):
    from app.db import session_scope
    pid = client.post("/api/projects", json={"name": "Req Edit"}).json()["id"]
    with session_scope() as db:
        s = rn.structure("500000", "budget")
        r = Requirement(project_id=pid, category="budget", text="500000", label=s["label"], value=s["value"], unit=s["unit"],
                        operator=s["operator"], priority="info", normalized=s["normalized"], issues=s["issues"])
        db.add(r)
        db.flush()
        rid = r.id
    assert client.get(f"/api/projects/{pid}/requirements").json()[0]["issues"]
    out = client.patch(f"/api/requirements/{rid}", json={"unit": "GBP", "priority": "mandatory"}).json()
    assert out["issues"] == [] and out["mandatory"] is True
    assert client.patch(f"/api/requirements/{rid}", json={"operator": "??"}).status_code == 400


def test_migration_adds_missing_columns():
    from sqlalchemy import text
    from app.db import _add_missing_columns, engine
    with engine.begin() as c:
        c.execute(text("ALTER TABLE requirements DROP COLUMN issues"))
    _add_missing_columns()
    with engine.begin() as c:
        c.execute(text("SELECT issues FROM requirements")).fetchall()


def test_real_spec_pdf_extracts_labelled_requirements_without_llm(client):
    """Regression on the repo's sample spec: key/value tables, bullets and lead-in lists keep their labels."""
    from pathlib import Path
    pdf = next(Path(__file__).resolve().parents[2].glob("Test-Documents/*.pdf"))
    pid = client.post("/api/projects", json={"name": "Spec PDF"}).json()["id"]
    client.post(f"/api/projects/{pid}/documents", files={"file": (pdf.name, pdf.read_bytes())}, data={"kind": "technical"})
    by = {}
    for r in client.get(f"/api/projects/{pid}/requirements").json():
        by.setdefault(r["label"], []).append(r)
    assert (by["Quantity"][0]["value"], by["Quantity"][0]["unit"]) == ("3", "units")
    assert by["Operating Pressure"][0]["operator"] == ">=" and by["Operating Pressure"][0]["value"] == "10"
    assert by["Rated Flow"][0]["unit"] == "m3/h" and by["Operating Voltage"][0]["value"] == "400"
    assert by["Warranty"][0]["category"] == "warranty" and by["Warranty"][0]["value"] == "24"
    assert by["Delivery Period"][0]["category"] == "delivery"
    assert by["Pump Casing"][0]["value"].startswith("Stainless steel 316") and "Impeller" in by  # components not merged
    assert len(by["Required documentation"]) == 9
    assert by["Hydraulic efficiency"][0]["priority"] == "preferred"  # "should", not "must"
    assert "Required Material" not in by and "Required Documentation" not in by  # headings are not requirements
    assert not any(r["issues"] for rs in by.values() for r in rs)


# ------------------------------------------------------------------ quote extraction & scoring accuracy
from app.services import responses as resp
from app.services.compliance import price_gbp


def test_total_price_beats_unit_price_discount_and_deposit():
    t = "Unit price: £12,000 each. Optional spare kit £900. 10% discount saves £4,000. Deposit £20,000. Total price: £58,500."
    out = resp.regex_extract(t)
    assert out["price"] == 58500 and out["currency"] == "GBP" and out["price_confidence"] == "high"


def test_ambiguous_price_is_flagged_low_confidence():
    out = resp.regex_extract("We can offer this for £41,000 or £39,000 with a longer lead time.")
    assert out["price"] in (41000, 39000) and out["price_confidence"] == "low"


def test_currency_normalisation_for_ranking():
    assert price_gbp({"price": 100000, "currency": "USD"}) < price_gbp({"price": 100000, "currency": "GBP"})
    assert price_gbp({"price": 10, "currency": "XYZ"}) is None
    assert price_gbp({}) is None


def test_total_beats_components_and_durations_stay_in_their_sentence():
    t = ("Unit price: £21,500 each. Installation & commissioning £9,000. Optional spare seal kit £1,200. "
         "Total price for 3 pumps with installation: £73,500 excl. VAT. Delivery 8 weeks from order. Warranty 24 months.")
    out = resp.regex_extract(t)
    assert out["price"] == 73500 and out["price_confidence"] == "high" and out["delivery_days"] == 56 and out["warranty_months"] == 24
    out = resp.regex_extract("Delivery within 60 days. 12 months warranty.")
    assert out["delivery_days"] == 60 and out["warranty_months"] == 12
    out = resp.regex_extract("Total £5,900. 4 weeks. Warranty 12 months.")
    assert "delivery_days" not in out and out["warranty_months"] == 12  # a bare '4 weeks' is queried, not guessed


def test_currency_symbols_and_words_become_iso_codes():
    for raw, iso in [("£", "GBP"), ("pounds sterling", "GBP"), ("US$", "USD"), ("$", "USD"), ("€", "EUR"), ("Euros", "EUR"), ("gbp", "GBP")]:
        assert resp.normalize_currency(raw) == iso
    assert price_gbp({"price": 5900, "currency": resp.normalize_currency("£")}) == 5900


def test_model_consensus_flags_disagreement_and_takes_majority():
    agree = [("a", {"price": 73500, "delivery_days": 56}), ("b", {"price": 73500.0, "delivery_days": 56}), ("c", {"price": 73500, "delivery_days": 56})]
    d, method, votes = resp.consensus(agree)
    assert d["price"] == 73500 and "price_confidence" not in d and votes.startswith("3 models")
    split = [("a", {"price": 73500}), ("b", {"price": 1200}), ("c", {"price": 73500})]
    d, _, _ = resp.consensus(split)
    assert d["price"] == 73500 and d["price_confidence"] == "low" and "disagreed" in d["notes"]


def test_non_ascii_tokens_are_rejected_not_500(client, monkeypatch):
    from app.config import get_settings
    s = get_settings()
    monkeypatch.setattr(s, "api_token", "x" * 40)
    r = client.get("/api/projects", headers={"Authorization": "Bearer ".encode() + "é".encode("utf-8")})
    assert r.status_code == 401
    monkeypatch.setattr(s, "legal_token", "legal-secret")
    from app.api import check_legal_token
    from fastapi import HTTPException
    import pytest
    with pytest.raises(HTTPException) as e:
        check_legal_token("é")
    assert e.value.status_code == 403


def test_rule_based_reader_splits_a_spec_typed_as_one_paragraph():
    from app.services.requirements import heuristic_extract
    spec = ("Pump Procurement. 1. The pump shall deliver at least 500 m3/h. 2. Delivery must be completed within 60 days. "
            "3. Minimum warranty of 24 months. 4. Supplier shall hold ISO 9001 certification. 5. Total price must not exceed $200,000.")
    items = heuristic_extract(spec)
    texts = [i["text"] for i in items]
    assert len(items) >= 5 and not any(t.rstrip().endswith(" 2.") for t in texts)
    assert any("500 m3/h" in t for t in texts) and any("ISO 9001" in t for t in texts) and any("200,000" in t for t in texts)
    assert heuristic_extract("Price: GBP 1.5 million. 2.5 bar minimum.") == heuristic_extract("Price: GBP 1.5 million. 2.5 bar minimum.")  # decimals are not item numbers
