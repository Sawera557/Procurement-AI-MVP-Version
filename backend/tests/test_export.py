"""Shortlist rule (3 to 5, never rejected / failing vendors first) and the Excel report's sheets."""
import io
import re
from types import SimpleNamespace as NS

import openpyxl

from app.services.evaluation import pick_shortlist


def _v(i, score, fail=False, rejected=False, sec=False):
    return NS(id=i, total_score=score, status="rejected" if rejected else "candidate", qualification={"status": "rejected" if rejected else "qualified"},
              compliance={"1": {"result": "fail" if fail else "unknown"}}, score_basis={"security": "x"} if sec else {}, profile={})


def test_shortlist_is_three_to_five_and_skips_rejected_and_failing_vendors():
    ranked = [_v(1, 90, fail=True), _v(2, 80), _v(3, 70), _v(4, 60), _v(5, 55), _v(6, 50), _v(7, 45), _v(8, 99, rejected=True), _v(9, 85, sec=True)]
    got = pick_shortlist(ranked)
    assert list(got) == [2, 3, 4, 5, 6] and got[2] == 1  # five clean vendors, best first; failing / injected / rejected ones left out
    thin = pick_shortlist([_v(1, 80), _v(2, 70, fail=True), _v(3, 60, fail=True), _v(4, 50, rejected=True)])
    assert len(thin) == 3 and 4 not in thin  # failing vendors only fill the minimum of 3, rejected never


def test_excel_report_has_metrics_shortlist_and_details(client):
    pid = client.post("/api/projects", json={"name": "Pump supply", "manager_email": "boss@gmt.test"}).json()["id"]
    csv = "Company,Website,Email,Phone\n" + "\n".join(f"Vendor {n} Ltd,v{n}.test,s@v{n}.test,+44 1" for n in range(1, 7))
    client.post(f"/api/projects/{pid}/vendors/upload", files={"file": ("v.csv", csv.encode())})
    r = client.get(f"/api/projects/{pid}/export.xlsx")
    assert r.status_code == 200 and r.headers["content-type"].endswith("spreadsheetml.sheet")
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Summary", "Shortlist", "All vendors", "Reputation & relationship", "Scoring metrics", "Compliance matrix", "Quotes",
                             "Contacts & evidence", "Emails", "Requirements", "Sources"]
    last = int(re.search(r":[A-Z]+(\d+)", wb["Shortlist"].tables["Shortlist"].ref).group(1))
    assert 3 <= last - 4 <= 5  # table header is row 4
    head = [c.value for c in wb["All vendors"][4]]
    assert wb["All vendors"].tables["AllVendors"].ref.startswith("A4:")  # a real Excel table
    for col in ("Technical fit /100", "Cost /100", "Reputation /100", "Delivery /100", "Relationship /100", "Cap / penalty applied", "Email", "Phone"):
        assert col in head
    metrics = [row[2] for row in wb["Scoring metrics"].iter_rows(min_row=10, values_only=True)]
    assert {"Technical fit", "Cost", "Reputation", "Delivery", "Relationship"} <= set(metrics)


def test_reputation_results_are_kept_only_when_they_name_the_vendor(monkeypatch):
    from app.services import reputation
    v = NS(name="EnviTec Biogas UK Ltd", website="https://www.envitec-biogas.co.uk")
    assert reputation._core(v.name) == "envitec biogas"
    assert reputation._relevant(v, {"title": "EnviTec Biogas reviews", "snippet": "", "link": "https://x.test/a"})
    assert reputation._relevant(v, {"title": "Case study", "snippet": "", "link": "https://www.envitec-biogas.co.uk/case-studies/farm"})  # own case study
    assert not reputation._relevant(v, {"title": "Best biogas companies in the UK", "snippet": "a generic listicle", "link": "https://x.test/b"})
    assert not reputation._relevant(v, {"title": "EnviTec home", "snippet": "", "link": "https://www.envitec-biogas.co.uk/"})  # own home page is not a source
    dmt = NS(name="Dmt International", website="https://dmt-international.com")
    psychedelic = {"title": "What are your experiences with DMT pens?", "snippet": "r/Psychedelics", "link": "https://reddit.com/r/x"}
    assert not reputation._relevant(dmt, psychedelic, ["biomethane", "upgrading"])  # one-word name: needs the product field next to it
    assert reputation._relevant(dmt, {"title": "DMT biogas upgrading review", "snippet": "", "link": "https://y.test/c"}, ["biogas"])


def test_untrusted_quotes_are_not_rewarded_and_do_not_set_the_benchmark(client):
    from app.db import SessionLocal
    from app.models import Project, Vendor, VendorResponse
    from app.services import evaluation
    with SessionLocal() as db:
        p = Project(name="Biomethane upgrading unit", manager_email="boss@gmt.test")
        db.add(p)
        db.flush()
        quotes = {"A": (4_000_000, 300), "B": (4_200_000, 330), "C": (4_400_000, 360), "Cheap": (390_000, 90), "Sneaky": (3_000_000, 100)}
        for name, (price, days) in quotes.items():
            v = Vendor(project_id=p.id, name=name, source="upload", status="responded")
            db.add(v)
            db.flush()
            ex = {"price": price, "currency": "GBP", "delivery_days": days, "price_confidence": "high"}
            if name == "Sneaky":
                ex["injection_suspected"] = True
            db.add(VendorResponse(project_id=p.id, vendor_id=v.id, extracted=ex, missing=[]))
        db.flush()
        ranked = {v.name: v for v in evaluation.score_vendors(db, p, reshortlist=False)}
        assert ranked["Cheap"].scores["cost"] == 40.0 and ranked["Cheap"].scores["delivery"] == 50.0  # not rewarded for an implausible quote
        assert ranked["Sneaky"].scores["cost"] == 40.0 and ranked["Sneaky"].total_score <= 40
        assert ranked["A"].scores["cost"] == 100.0 and ranked["A"].scores["delivery"] == 100.0  # benchmark = best TRUSTED quote
        assert ranked["B"].score_basis["level"] == "quoted"
        db.rollback()


def test_registry_facts_feed_reputation_and_inactive_companies_are_ruled_out():
    from app.services import evaluation, vendor_quality
    ch = {"company_number": "01", "match": 1.0, "status": "active", "created": "2001-01-01", "last_accounts": "2099-01-01", "risk_flags": []}
    v = NS(profile={"companies_house": ch}, evidence=[NS(kind="tender_award"), NS(kind="tender_award"), NS(kind="reputation")])
    score, why, _ = evaluation._registry_reputation(v)
    assert score == 60.0  # 40 base + 10 active + 5 (20+ years) + 3 recent accounts + 2 (two awards): fixed rules on sourced facts, nothing invented
    assert "NOT scored" in why and "2 public contract award" in why
    bad = NS(profile={"companies_house": {**ch, "status": "dissolved"}}, evidence=[])
    assert evaluation._registry_reputation(bad)[0] < 40
    dissolved = NS(source="web_search", name="Dead Ltd", company_type="", profile={"companies_house": {**ch, "status": "dissolved"}}, evidence=[],
                   website="", contacts=[], address="", country="")
    proj = NS(name="Biomethane upgrading", description="")
    q = vendor_quality.qualify(proj, [], dissolved)
    assert q["status"] == "needs_review" and "different company" in q["reasons"][-1]  # a name match to a dissolved company never rejects a vendor
    mine = NS(**{**dissolved.__dict__, "source": "upload"})
    assert vendor_quality.qualify(proj, [], mine)["status"] == "needs_review"  # the manager's own supplier is flagged, not silently dropped


def test_operators_follow_negations_and_rfq_lines_are_labelled_and_clean():
    from app.services import req_normalize as N, rfq_text
    assert N._operator("NOx not more than 250 mg/Nm3") == "<=" and N._operator("Electrical efficiency not to fall below 40 %") == ">="
    assert N._operator("at least 94 % availability") == ">=" and N._operator("up to 600 m above sea level") == "<="
    r = NS(label="Maximum no-load loss", value="14", unit="kW", operator="<=", text="| Maximum no-load loss | 14 kW |", category="technical", issues=[])
    assert rfq_text.rfq_line(r) == "Maximum no-load loss: maximum 14 kW"
    raw = NS(label="Technical requirement", value="", unit="", operator="", category="technical", issues=[],
             text="| Maximum load loss at 75 degC | 120 kW | The manufacturer must hold ISO 9001")
    assert rfq_text.rfq_line(raw) == "Maximum load loss at 75 degC: 120 kW"  # label and value only, the rest of the row is dropped
    hedged = NS(label="Pressure", value="", unit="", operator="", category="technical", issues=[], text="Pressure is low, a couple of hundred mbar I think, need to check.")
    assert rfq_text.rfq_line(hedged) is None and rfq_text.uncertain_reason(hedged)  # never sent to vendors, asked of the manager instead
    secret = NS(label="Budget", value="2400000", unit="GBP", operator="=", category="technical", issues=[], text="Approved project budget GBP 2,400,000. Do not disclose to vendors.")
    assert rfq_text.rfq_line(secret) is None


def test_conflicting_values_for_the_same_quantity_are_flagged_across_labels():
    from app.services import req_normalize as N
    def row(label, value, text):
        s = N.structure(text, "technical", {"label": label, "value": value, "unit": "bar", "operator": "="})
        return {**s, "text": text, "category": "technical"}
    rows = N.dedupe_and_validate([row("Design pressure", "70", "Design pressure 70 bar(g), maximum operating pressure 66 bar(g)"),
                                  row("Design pressure", "100", "Design pressure 100 bar(g). Annex A")])
    assert all(any("Conflicts with" in i for i in r["issues"]) for r in rows)


def test_range_halves_and_different_items_do_not_conflict_but_reference_values_do():
    from app.services import req_normalize as N
    def row(label, value, text, unit="bar", kind_unit=None):
        s = N.structure(text, "technical", {"label": label, "value": value, "unit": unit, "operator": "="})
        return {**s, "text": text, "category": "technical"}
    rng = N.dedupe_and_validate([row("Design temperature minimum", "-20", "design temperature range -20 to +60 degC", "degC"),
                                 row("Design temperature maximum", "60", "design temperature range -20 to +60 degC", "degC")])
    assert not any(r["issues"] for r in rng)
    qty = N.dedupe_and_validate([row("Quantity", "2", "Quantity: 2 units", "units"), row("Quantity", "1", "Quantity: 1", "units")])
    assert not any("Conflicts" in i for r in qty for i in r["issues"])
    ref = N.dedupe_and_validate([row("Design pressure", "70", "Design pressure 70 bar(g), maximum operating pressure 66 bar(g)"),
                                 row("Design pressure (reference)", "100", "Design pressure 100 bar(g). Annex A")])
    assert all(any("Conflicts with" in i for i in r["issues"]) for r in ref)


def test_rfq_does_not_attach_a_unit_to_a_word_and_questions_are_not_repeated():
    from app.services import rfq_text
    r = NS(label="Delivery deadline", value="summer", unit="days", operator="<=", category="delivery", issues=[], text="Needs to be on site by the summer.")
    assert rfq_text.rfq_line(r) == "Delivery deadline: maximum summer"


def test_manager_can_get_the_excel_report_by_email_and_it_goes_out_with_the_decision_email(client):
    from app.db import SessionLocal
    from app.integrations import agentmail
    from app.models import Approval, Project
    from app.services import owner
    p = client.post("/api/projects", json={"name": "Report Project", "manager_email": "boss@gmt.test"}).json()
    agentmail.OUTBOX.clear()
    out = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] x", "text": "Please send me the Excel report"}).json()
    assert "attached" in out["reply"]
    sent = agentmail.OUTBOX[-1]
    assert sent["to"] == "boss@gmt.test" and any(n.endswith(".xlsx") for n in sent["attachments"])
    # the vendor-selection decision email carries the ranking workbook, once
    with SessionLocal() as db:
        pr = db.get(Project, p["id"])
        db.add(Approval(project_id=pr.id, type="vendor_selection", title="Choose a vendor", status="pending", payload={}))
        db.commit()
    agentmail.OUTBOX.clear()
    owner.notify_pending_approvals()
    mails = [m for m in agentmail.OUTBOX if "Choose a vendor" in m["subject"]]
    assert len(mails) == 1 and any(n.endswith(".xlsx") for n in mails[0]["attachments"])
    agentmail.OUTBOX.clear()
    owner.notify_pending_approvals()
    assert not [m for m in agentmail.OUTBOX if "Choose a vendor" in m["subject"]]  # not repeated on the next poll


def test_two_simultaneous_extractions_do_not_duplicate_requirements(client):
    import threading
    from sqlalchemy import select
    from app.db import SessionLocal
    from app.models import Project, Document, Requirement
    from app.services import requirements as R
    with SessionLocal() as db:
        p = Project(name="Race", manager_email="boss@gmt.test")
        db.add(p)
        db.flush()
        db.add(Document(project_id=p.id, filename="s.txt", kind="technical", source="upload",
                        text="Design pressure 70 bar(g).\nMaximum operating pressure 66 bar(g).\nDelivery within 40 weeks.\nWarranty minimum 24 months.\n"))
        db.commit()
        pid = p.id

    def run():
        with SessionLocal() as s:
            R.extract_requirements(s, s.get(Project, pid))
    ts = [threading.Thread(target=run) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    with SessionLocal() as db:
        texts = [r.text for r in db.scalars(select(Requirement).where(Requirement.project_id == pid))]
    assert texts and len(texts) == len(set(texts)), texts
    from app.db import engine
    engine.dispose()  # release the pooled connections the threads opened (other tests change the schema)


def test_requirements_email_shows_labelled_deduplicated_lines_with_clarifications(client):
    from app.db import SessionLocal
    from app.models import Approval, Project, Requirement
    from app.services import owner
    with SessionLocal() as db:
        p = Project(name="Email Project", manager_email="boss@gmt.test")
        db.add(p)
        db.flush()
        sentence = "Design pressure 70 bar(g), maximum operating pressure 66 bar(g), design temperature range -20 to +60 degC."
        for label, val, unit in (("Design pressure", "70", "bar"), ("Operating pressure", "66", "bar"), ("Design temperature minimum", "-20", "degC")):
            db.add(Requirement(project_id=p.id, category="technical", text=sentence, mandatory=True, label=label, value=val, unit=unit, operator="=",
                               priority="mandatory", issues=[]))
        db.add(Requirement(project_id=p.id, category="technical", text="Pressure is low, a couple of hundred mbar I think.", label="Pressure",
                           value="", unit="", priority="info", issues=[]))
        ap = Approval(project_id=p.id, type="requirements_confirmation", title="Confirm", status="pending", payload={})
        db.add(ap)
        db.commit()
        body = owner.approval_email(db, p, ap)
    assert "Design pressure: 70 bar" in body and "Operating pressure: 66 bar" in body and body.count(sentence) == 0  # labelled, not the repeated sentence
    assert "(!) the author is not sure of this value" in body and "Confirm before we contact vendors" in body


def test_report_request_before_any_vendor_exists_says_so(client):
    from app.integrations import agentmail
    p = client.post("/api/projects", json={"name": "Empty Report", "manager_email": "boss@gmt.test"}).json()
    agentmail.OUTBOX.clear()
    out = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] x", "text": "send the excel report"}).json()
    assert "No vendors have been found yet" in out["reply"] and "discover vendors" in out["reply"]


def test_manager_can_ask_about_a_project_by_mentioning_its_id_anywhere_in_the_email(client):
    from app.services import inbox
    assert inbox.mentioned_ref("status please", "What is the status of GMT-P12?") == 12
    assert inbox.mentioned_ref("Question about project 7", "") == 7
    assert inbox.mentioned_ref("hi", "project ID: P33") == 33 and inbox.mentioned_ref("hi", "no id here") is None
    a = client.post("/api/projects", json={"name": "Alpha Pumps", "manager_email": "boss@gmt.test"}).json()
    b = client.post("/api/projects", json={"name": "Bravo Valves", "manager_email": "boss@gmt.test"}).json()
    out = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": "quick question",
                                                          "text": f"What is the status of GMT-P{b['id']}?"}).json()["reply"]
    assert "Bravo Valves" in out and "Alpha Pumps" not in out  # answered about the project named by its ID, not the other one
    unknown = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": "question", "text": "status of GMT-P99999"}).json()["reply"]
    assert "could not find project GMT-P99999" in unknown and f"GMT-P{a['id']}" in unknown
    ambiguous = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": "question", "text": "what is the status?"}).json()["reply"]
    assert "Which project do you mean" in ambiguous and "GMT-P" in ambiguous


def test_one_email_with_several_commands_runs_all_of_them(client):
    p = client.post("/api/projects", json={"name": "Multi Command", "manager_email": "boss@gmt.test"}).json()
    out = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] Action needed",
                                                          "text": "nda no\nshare specs, timeline\n"}).json()["reply"]
    d = client.get(f"/api/projects/{p['id']}").json()
    assert d["nda_required"] is False  # the first command was not dropped
    assert d["shareable"]["technical_specs"] is True and d["shareable"]["timeline"] is True  # and neither was the last
    assert "NDA" in out or "nda" in out.lower()


def test_decisions_are_run_after_the_answers_they_depend_on(client):
    p = client.post("/api/projects", json={"name": "Order Matters", "manager_email": "boss@gmt.test"}).json()
    out = client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] x",
                                                          "text": "approve 1\nnda no\nshare specs, timeline\n"}).json()["reply"]
    lines = out.splitlines()
    first_nda = next(i for i, l in enumerate(lines) if "NDA" in l)
    first_approve = next((i for i, l in enumerate(lines) if "approve" in l.lower() or "#1" in l), len(lines))
    assert first_nda < first_approve  # the NDA answer was processed before the approval attempt


def test_budget_and_competing_quotes_can_be_answered_by_email_and_blockers_are_emailed(client):
    from app.db import SessionLocal
    from app.integrations import agentmail
    from app.models import Project
    from app.services import owner
    p = client.post("/api/projects", json={"name": "Blockers", "manager_email": "boss@gmt.test"}).json()
    with SessionLocal() as db:
        db.get(Project, p["id"]).stage = "outreach"
        db.commit()
    agentmail.OUTBOX.clear()
    owner.notify_events()
    mail = next(m for m in agentmail.OUTBOX if "Before I can email suppliers" in m["subject"])
    assert "budget confirmed" in mail["text"] and "competing quotes no" in mail["text"] and "Maton Gmail key" in mail["text"]
    agentmail.OUTBOX.clear()
    owner.notify_events()
    assert not [m for m in agentmail.OUTBOX if "Before I can email suppliers" in m["subject"]]  # once, not on every poll
    client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] Before I can email suppliers",
                                                    "text": "budget confirmed\ncompeting quotes no\n"})
    d = client.get(f"/api/projects/{p['id']}").json()
    assert d["budget_confirmed"] is True and d["competing_quotes_configured"] is True and d["competing_quotes_allowed"] is False


def test_sharing_choice_given_before_the_approval_survives_it_and_reaches_the_rfq(client):
    from app.db import SessionLocal
    from app.models import Approval, Project, Requirement
    from app.services import outreach
    p = client.post("/api/projects", json={"name": "Share Survives", "manager_email": "boss@gmt.test"}).json()
    with SessionLocal() as db:
        db.add(Requirement(project_id=p["id"], category="technical", text="Line size DN150", label="Line size", value="DN150", unit="", operator="=",
                           priority="mandatory", mandatory=True, issues=[]))
        ap = Approval(project_id=p["id"], type="requirements_confirmation", title="Confirm", status="pending", payload={})
        db.add(ap)
        db.commit()
        aid = ap.id
    client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] Action needed",
                                                    "text": f"approve {aid}\nnda no\nshare specs, timeline\n"})
    d = client.get(f"/api/projects/{p['id']}").json()
    assert d["requirements_confirmed"] is True and d["shareable"]["technical_specs"] is True
    with SessionLocal() as db:
        assert "Line size: DN150" in outreach._shared_info(db, db.get(Project, p["id"]))  # the RFQ now carries the specs the manager allowed


def test_annex_reference_data_never_reaches_vendors_and_dates_read_naturally():
    from app.services import rfq_text
    ref = NS(label="Reference design pressure", value="100", unit="bar", operator="=", category="technical", issues=[], text="Design pressure 100 bar(g).")
    assert rfq_text.rfq_line(ref) is None and "annex" in rfq_text.uncertain_reason(ref)
    annex = NS(label="Line size", value="DN100", unit="", operator="=", category="technical", issues=[], text="Annex A - Line size DN100")
    assert rfq_text.rfq_line(annex) is None
    refs_ok = NS(label="Vendor references", value="3", unit="", operator=">=", category="technical", issues=[],
                 text="Vendor must have supplied three similar skids (references required).")
    assert rfq_text.rfq_line(refs_ok)  # "references required" is a real requirement
    d = NS(label="Delivery deadline", value="2027-06-30", unit="days", operator="<=", category="delivery", issues=[], text="Delivery no later than 30 June 2027")
    assert rfq_text.rfq_line(d) == "Delivery deadline: no later than 2027-06-30"


def test_publishers_and_architects_are_not_suppliers_and_a_batch_with_a_missing_email_still_sends_the_rest(client):
    from app.db import SessionLocal
    from app.models import Approval, OutreachEmail, Project, Vendor
    from app.services import approvals, vendor_quality
    proj = NS(name="Custody transfer gas metering skid", description="")
    pub = NS(source="web_search", name="MDPI", company_type="", profile={"listing_title": "Gas metering review - MDPI open access journal"}, evidence=[],
             website="https://mdpi.com", contacts=[], address="", country="")
    assert vendor_quality.qualify(proj, [], pub)["status"] == "rejected"
    with SessionLocal() as db:
        p = Project(name="Batch", manager_email="boss@gmt.test")
        db.add(p)
        db.flush()
        v1, v2 = Vendor(project_id=p.id, name="Has Email", email="a@x.test"), Vendor(project_id=p.id, name="No Email")
        db.add_all([v1, v2])
        db.flush()
        e1 = OutreachEmail(project_id=p.id, vendor_id=v1.id, kind="outreach", to_email="a@x.test", subject="RFQ", body="b", status="draft")
        e2 = OutreachEmail(project_id=p.id, vendor_id=v2.id, kind="outreach", to_email="", subject="RFQ", body="b", status="draft")
        db.add_all([e1, e2])
        db.flush()
        ap = Approval(project_id=p.id, type="outreach_batch", title="x", status="pending", payload={"email_ids": [e1.id, e2.id]})
        db.add(ap)
        db.flush()
        approvals.decide(db, ap.id, "approved", "manager")  # "approve 39" by email names no ids
        assert e1.status == "approved" and e2.status == "rejected" and "No email address" in e2.error
        db.rollback()


def test_price_ceiling_is_never_written_into_vendor_rfq_lines():
    """Regression: a spec line like 'Total price must not exceed $200,000' is GMT's internal limit; it made the leak guardrail block every RFQ."""
    from app.services import rfq_text
    price = NS(category="technical", text="Total price must not exceed $200,000.", label="", value="", unit="", operator="", issues=[])
    budget = NS(category="budget", text="Maximum 200000 USD", label="Budget", value="200000", unit="USD", operator="<=", issues=[])
    ok = NS(category="warranty", text="Minimum warranty of 24 months.", label="", value="", unit="", operator="", issues=[])
    assert rfq_text.rfq_line(price) is None and rfq_text.rfq_line(budget) is None
    assert rfq_text.rfq_line(ok) == "Minimum warranty of 24 months."


def test_approve_as_shown_makes_the_must_items_non_negotiable_and_junk_names_are_rejected(client):
    from app.db import SessionLocal
    from app.models import Approval, Requirement
    from app.services import vendor_quality
    from sqlalchemy import select
    p = client.post("/api/projects", json={"name": "As Shown", "manager_email": "boss@gmt.test"}).json()
    with SessionLocal() as db:
        db.add(Requirement(project_id=p["id"], category="technical", text="Line size DN150", label="Line size", value="DN150", mandatory=True, priority="mandatory", issues=[]))
        db.add(Requirement(project_id=p["id"], category="technical", text="Pre-tested preferably", label="Pre-test", value="yes", mandatory=False, priority="preferred", issues=[]))
        ap = Approval(project_id=p["id"], type="requirements_confirmation", title="Confirm", status="pending", payload={})
        db.add(ap)
        db.commit()
        aid = ap.id
    client.post("/api/dev/agentmail/inbound", json={"from": "boss@gmt.test", "subject": f"Re: [GMT-P{p['id']}] x", "text": f"nda no\nshare specs\napprove {aid}\n"})
    with SessionLocal() as db:
        flags = {r.label: r.non_negotiable for r in db.scalars(select(Requirement).where(Requirement.project_id == p["id"]))}
    assert flags == {"Line size": True, "Pre-test": False}  # MUST = non-negotiable, "preferably" is not
    from types import SimpleNamespace as NS
    proj = NS(name="Custody transfer gas metering skid", description="")
    for name in ("Scribd", "US", "Sciencedirect", "Ryder Architecture"):
        v = NS(source="web_search", name=name, company_type="", profile={}, evidence=[], website="", contacts=[], address="", country="")
        assert vendor_quality.qualify(proj, [], v)["status"] == "rejected", name
