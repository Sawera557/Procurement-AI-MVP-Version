"""Compliance questionnaire: asking suppliers to confirm every non-negotiable, reading their answers, and the manager's checklist."""
from datetime import datetime, timezone

from app import llm
from app.db import session_scope
from app.models import EmailMessage, OutreachEmail, Project, Requirement, Vendor, VendorResponse
from app.services import gates, outreach, responses
from app.services.compliance import merged_response_data


def _setup(client, name="Gates", shareable=True):
    p = client.post("/api/projects", json={"name": name}).json()
    ids = {}
    with session_scope() as db:
        proj = db.get(Project, p["id"])
        proj.shareable = {"technical_specs": shareable, "company_name": True}
        rows = [("ch4", "technical", "Methane content", "96", "vol%", ">=", {"field": "methane_content", "op": "min", "value": 96}),
                ("atex", "certification", "ATEX", "ATEX 2014/34/EU certified equipment", "", "", {"field": "certifications", "op": "includes", "value": ["ATEX"]}),
                ("warranty", "warranty", "Defects liability", "24", "months", ">=", {"field": "warranty_months", "op": "min", "value": 24}),
                ("budget", "budget", "Budget", "6500000", "GBP", "<=", {"field": "price", "op": "max", "value": 6500000}),
                ("tbc", "technical", "Output", "[TBC] Nm3/h", "", "", {})]
        for key, cat, label, value, unit, op, con in rows:
            r = Requirement(project_id=p["id"], category=cat, text=f"{label} {value} {unit}".strip(), label=label, value=value, unit=unit, operator=op,
                            mandatory=True, priority="mandatory", non_negotiable=True, constraint=con, issues=[])
            db.add(r)
            db.flush()
            ids[key] = r.id
        v = Vendor(project_id=p["id"], name="Acme Upgrading", email="s@acme.example", status="responded")
        db.add(v)
        db.flush()
        ids["vendor"] = v.id
    return p, ids


def _reqs(db, pid):
    return gates.gate_requirements(db, db.get(Project, pid))


def test_questionnaire_lists_only_askable_gates_and_never_the_budget(client):
    p, ids = _setup(client)
    with session_scope() as db:
        reqs = _reqs(db, p["id"])
        assert {r.id for r in reqs} == {ids["ch4"], ids["atex"], ids["warranty"]}  # budget is internal, [TBC] is not decided yet
        text = gates.questionnaire_text(reqs)
    assert f"Q{ids['ch4']}: Methane content: minimum 96 vol%" in text and "6500000" not in text and "6,500,000" not in text and "TBC" not in text


def test_replies_are_read_line_by_line_and_echoes_and_quotes_are_ignored(client):
    p, ids = _setup(client)
    with session_scope() as db:
        reqs = _reqs(db, p["id"])
        reply = (f"Dear GMT,\nQ{ids['ch4']}: Yes - 96.5% guaranteed\nq{ids['atex']} - No, our ATEX file is pending\nQ{ids['warranty']}: 36 months\nQ9999: Yes\n"
                 f"> Q{ids['ch4']}: Methane content: minimum 96 vol%\nQ{ids['ch4']}: No\n")
        got = gates.parse_answers(reply, reqs)
    assert got[str(ids["ch4"])]["answer"] == "yes" and got[str(ids["ch4"])]["value"].startswith("96.5")      # first answer counts; the later "No" is ignored
    assert got[str(ids["atex"])]["answer"] == "no" and "pending" in got[str(ids["atex"])]["value"]
    assert got[str(ids["warranty"])] == {**got[str(ids["warranty"])], "answer": "value", "value": "36 months", "source": "supplier"}
    assert "9999" not in got
    with session_scope() as db:  # the mail program pasted our own questions back without quoting them: not an answer
        echo = "\n".join(f"Q{r.id}: {gates.rfq_text.rfq_line(r)}" for r in _reqs(db, p["id"]))
        assert gates.parse_answers(echo, _reqs(db, p["id"])) == {}


def test_the_rfq_carries_the_questionnaire_only_when_specs_may_be_shared(client):
    p, ids = _setup(client, "RFQ with gates")
    with session_scope() as db:
        proj, v = db.get(Project, p["id"]), db.get(Vendor, ids["vendor"])
        proj.email_template = outreach.DEFAULT_TEMPLATE
        _, body = outreach.render(db, proj, v, [])
        assert f"Q{ids['ch4']}:" in body and "Compliance confirmation" in body and body.index("Compliance confirmation") < body.index("Please include in your response")
        proj.email_template = "Subject: RFQ {{project_name}}\n\nHello {{vendor_name}}\n\n{{signature}}"  # an older custom template without the placeholder
        proj.signature = "Procurement team"
        _, body = outreach.render(db, proj, v, [])
        assert f"Q{ids['atex']}:" in body and body.index("Compliance confirmation") < body.index("Procurement team")
        proj.shareable = {"technical_specs": False}
        _, body = outreach.render(db, proj, v, [])
        assert "Compliance confirmation" not in body  # nothing technical leaves the building unless the manager allowed it


def test_answers_decide_pass_or_fail_and_lift_the_certificate_cap(client):
    p, ids = _setup(client)
    pid, vid = p["id"], ids["vendor"]
    client.post(f"/api/projects/{pid}/vendors/rescore")
    v0 = client.get(f"/api/projects/{pid}/vendors").json()[0]
    assert v0["compliance"][str(ids["atex"])]["result"] == "unknown" and v0["total_score"] <= 60  # unconfirmed mandatory certificate caps the score
    with session_scope() as db:
        db.add(VendorResponse(project_id=pid, vendor_id=vid, missing=[], extracted={"gate_answers": {
            str(ids["atex"]): {"answer": "yes", "value": "", "source": "supplier", "evidence": "x"},
            str(ids["ch4"]): {"answer": "value", "value": "95.1 vol%", "source": "supplier", "evidence": "x"},    # breaks the 96 minimum
            str(ids["warranty"]): {"answer": "value", "value": "36 months", "source": "supplier", "evidence": "x"}}}))
    client.post(f"/api/projects/{pid}/vendors/rescore")
    c = client.get(f"/api/projects/{pid}/vendors").json()[0]["compliance"]
    assert c[str(ids["atex"])]["result"] == "pass" and c[str(ids["warranty"])]["result"] == "pass" and c[str(ids["ch4"])]["result"] == "fail"


def test_manager_checklist_confirms_rejects_and_clears(client):
    p, ids = _setup(client)
    pid, vid = p["id"], ids["vendor"]
    base = f"/api/projects/{pid}/vendors/{vid}/gates"
    rows = client.get(base).json()
    assert rows["summary"]["total"] == 5 and rows["summary"]["unknown"] == 5 and {g["id"]: g["askable"] for g in rows["gates"]}[ids["budget"]] is False
    r = client.put(base, json={"answers": {str(ids["atex"]): {"answer": "yes"}, str(ids["ch4"]): {"answer": "no"}}}).json()
    st = {g["id"]: g for g in r["gates"]}
    assert st[ids["atex"]]["result"] == "pass" and st[ids["atex"]]["source"] == "manager" and st[ids["ch4"]]["result"] == "fail"
    assert r["summary"]["pass"] == 1 and r["summary"]["fail"] == 1
    r = client.put(base, json={"answers": {str(ids["ch4"]): {"answer": "clear"}}}).json()   # clearing one gate keeps the other answer
    st = {g["id"]: g for g in r["gates"]}
    assert st[ids["ch4"]]["answer"] == "" and st[ids["atex"]]["answer"] == "yes"
    assert client.put(base, json={"answers": {"424242": {"answer": "yes"}}}).status_code == 400
    assert client.put(base, json={"answers": {str(ids["atex"]): {"answer": "maybe"}}}).status_code == 422
    other, _ = _setup(client, "Other purchase")
    assert client.get(f"/api/projects/{other['id']}/vendors/{vid}/gates").status_code == 404  # another purchase's supplier


def test_follow_up_questionnaire_asks_only_for_what_is_open_and_does_not_duplicate(client):
    p, ids = _setup(client)
    pid, vid = p["id"], ids["vendor"]
    client.put(f"/api/projects/{pid}/vendors/{vid}/gates", json={"answers": {str(ids["atex"]): {"answer": "yes"}}})
    assert client.post(f"/api/projects/{pid}/questionnaire").json() == {"drafted": 1}
    with session_scope() as db:
        e = db.query(OutreachEmail).filter_by(project_id=pid, kind="followup").one()
        assert e.status == "draft" and f"Q{ids['ch4']}:" in e.body and f"Q{ids['atex']}:" not in e.body and "Budget" not in e.body
    assert client.post(f"/api/projects/{pid}/questionnaire").json() == {"drafted": 0}   # one waiting draft is enough
    p2, ids2 = _setup(client, "Everything answered")
    client.put(f"/api/projects/{p2['id']}/vendors/{ids2['vendor']}/gates",
               json={"answers": {str(ids2[k]): {"answer": "yes"} for k in ("ch4", "atex", "warranty")}})
    assert client.post(f"/api/projects/{p2['id']}/questionnaire").json() == {"drafted": 0}


def test_an_inbound_reply_with_q_lines_is_recorded_as_gate_answers(client):
    p, ids = _setup(client, "Inbound")
    pid, vid = p["id"], ids["vendor"]
    with session_scope() as db:
        db.add(OutreachEmail(project_id=pid, vendor_id=vid, kind="outreach", to_email="s@acme.example", subject="RFQ", body="x", status="sent",
                             thread_id="thr1", sent_at=datetime.now(timezone.utc)))
        db.add(EmailMessage(project_id=pid, vendor_id=vid, thread_id="thr1", message_id="m1", direction="in", sender="s@acme.example", subject="Re: RFQ",
                            body=f"Total price GBP 5,000,000. Delivery 120 days. Warranty 24 months. ISO 9001.\nQ{ids['atex']}: Yes\nQ{ids['ch4']}: 96.4 vol%\n"))
        db.flush()
        responses.process_inbound(db, db.get(Project, pid))
        data = merged_response_data(db, vid)
    assert data["gate_answers"][str(ids["atex"])]["answer"] == "yes" and data["gate_answers"][str(ids["ch4"])]["answer"] == "value"
    assert data["price"] == 5000000


def test_prose_replies_use_the_model_only_with_verbatim_evidence(client, monkeypatch):
    p, ids = _setup(client, "Prose")
    reply = "We are pleased to confirm that our unit is ATEX certified for the zone, and we confirm the 24 month defects liability period as requested."
    good = {"id": ids["atex"], "answer": "yes", "value": "", "evidence": "our unit is ATEX certified for the zone"}
    invented = {"id": ids["ch4"], "answer": "yes", "value": "", "evidence": "we guarantee 98% methane"}      # not in the reply
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "complete_json", lambda *a, **k: {"answers": [good, invented]})
    with session_scope() as db:
        got = gates.read_reply(db, db.get(Project, p["id"]), reply)
    assert set(got) == {str(ids["atex"])} and got[str(ids["atex"])]["evidence"] == good["evidence"]


def test_certificate_cap_rises_with_each_confirmed_certificate():
    from app.services.evaluation import certificate_cap
    cert = lambda r: {"category": "certification", "result": r, "text": "x"}
    assert certificate_cap({}) == (None, 0, 0)                                              # no certificates asked: no cap
    assert certificate_cap({"1": cert("pass"), "2": cert("pass")}) == (None, 0, 2)          # all confirmed: no cap
    assert certificate_cap({"1": cert("unknown"), "2": cert("unknown")}) == (60.0, 2, 2)    # none confirmed: the old floor
    assert certificate_cap({"1": cert("pass"), "2": cert("unknown")}) == (80.0, 1, 2)       # half confirmed: half way
    assert certificate_cap({"1": cert("pass"), "2": cert("pass"), "3": cert("pass"), "4": cert("pass"), "5": cert("unknown")}) == (92.0, 1, 5)
    assert certificate_cap({"1": {"category": "technical", "result": "unknown", "text": "x"}}) == (None, 0, 0)   # other open gates do not trigger it


def test_a_supplier_that_confirmed_most_certificates_outranks_one_that_confirmed_none(client):
    from app.db import session_scope
    from app.models import Project, Requirement, Vendor, VendorResponse
    from app.services.evaluation import score_vendors
    p = client.post("/api/projects", json={"name": "Cap ladder"}).json()
    certs = ["ATEX", "PED", "IEC 61511", "ISO 9001"]
    with session_scope() as db:
        ids = []
        for c in certs:
            r = Requirement(project_id=p["id"], category="certification", text=f"{c} certified", label=c, value="required", mandatory=True, priority="mandatory",
                            non_negotiable=True, constraint={"field": "certifications", "op": "includes", "value": [c]}, issues=[])
            db.add(r)
            db.flush()
            ids.append(r.id)
        quote = {"price": 100000, "currency": "GBP", "delivery_days": 60, "warranty_months": 24}
        for name, confirmed in (("Most", 3), ("None", 0)):
            v = Vendor(project_id=p["id"], name=name, email=f"{name.lower()}@x.example", status="responded", previous_gmt_relationship=True)
            db.add(v)
            db.flush()
            answers = {str(ids[i]): {"answer": "yes", "value": "", "source": "supplier", "evidence": "Q"} for i in range(confirmed)}
            db.add(VendorResponse(project_id=p["id"], vendor_id=v.id, extracted={**quote, "gate_answers": answers}, missing=[]))
        db.flush()
        ranked = {v.name: v for v in score_vendors(db, db.get(Project, p["id"]), reshortlist=False)}
        assert ranked["None"].total_score <= 60 and ranked["Most"].total_score <= 90
        assert ranked["Most"].total_score > ranked["None"].total_score
        assert "1 of 4 mandatory certificate(s) not confirmed" in ranked["Most"].score_basis["certifications"]


def test_partial_certificate_lists_earn_partial_credit_but_stay_unconfirmed():
    from app.services.compliance import check_constraint, includes_counts
    from app.services.evaluation import certificate_cap
    need = {"field": "certifications", "op": "includes", "value": ["ATEX 2014/34/EU", "1999/92/EC", "IEC 60079"]}
    assert includes_counts(need, {"certifications": ["ATEX 2014/34/EU"]}) == (1, 3)
    assert includes_counts(need, {"certifications": ["ATEX 2014/34/EU", "IEC 60079-10"]}) == (2, 3)     # "IEC 60079-10" counts as "IEC 60079"
    assert includes_counts(need, {}) is None and includes_counts({"field": "x", "op": "min", "value": 1}, {"x": 5}) is None
    assert check_constraint(need, {"certifications": ["ATEX 2014/34/EU"]}) == "unknown"                # still not confirmed
    cert = lambda r, **k: {"category": "certification", "result": r, "text": "x", **k}
    assert certificate_cap({"1": cert("unknown", partial=0.5), "2": cert("unknown")}) == (70.0, 2, 2)   # a quarter of the way: 60 + 40 * 0.5 / 2
    assert certificate_cap({"1": cert("pass"), "2": cert("unknown", partial=0.5)}) == (90.0, 1, 2)       # one confirmed + half of the other


def test_a_supplier_listing_some_standards_ranks_between_none_and_a_confirmed_one(client):
    from app.db import session_scope
    from app.models import Project, Requirement, Vendor, VendorResponse
    from app.services.evaluation import score_vendors
    p = client.post("/api/projects", json={"name": "Partial ladder"}).json()
    sets = [["ATEX 2014/34/EU", "1999/92/EC", "IEC 60079"], ["PED 2014/68/EU", "ASME VIII"]]
    with session_scope() as db:
        ids = []
        for i, codes in enumerate(sets):
            r = Requirement(project_id=p["id"], category="certification", text=f"Standards {i}: " + ", ".join(codes), label=f"Standards {i}", value="required",
                            mandatory=True, priority="mandatory", non_negotiable=True,
                            constraint={"field": "certifications", "op": "includes", "value": codes}, issues=[])
            db.add(r)
            db.flush()
            ids.append(r.id)
        base = {"price": 100000, "currency": "GBP", "delivery_days": 60, "warranty_months": 24}
        quotes = {"Full": {**base, "certifications": sum(sets, [])},                         # lists every standard: all confirmed, no cap
                  "Some": {**base, "certifications": ["ATEX 2014/34/EU", "IEC 60079", "PED 2014/68/EU"]},   # 2 of 3 and 1 of 2 listed
                  "None": {**base, "certifications": ["ISO 9001"]}}
        for name, q in quotes.items():
            v = Vendor(project_id=p["id"], name=name, email=f"{name.lower()}@x.example", status="responded", previous_gmt_relationship=True)
            db.add(v)
            db.flush()
            db.add(VendorResponse(project_id=p["id"], vendor_id=v.id, extracted=q, missing=[]))
        db.flush()
        r = {v.name: v for v in score_vendors(db, db.get(Project, p["id"]), reshortlist=False)}
        assert r["None"].total_score <= 60 < r["Some"].total_score <= 100
        assert r["Full"].total_score >= r["Some"].total_score
        assert "certifications" not in r["Full"].score_basis and "not confirmed" in r["Some"].score_basis["certifications"]
        assert r["Some"].compliance[str(ids[0])]["partial"] == 0.67 and r["Some"].compliance[str(ids[0])]["matched"] == 2
    vid = next(v for v in client.get(f"/api/projects/{p['id']}/vendors").json() if v["name"] == "Some")["id"]
    g = {x["id"]: x for x in client.get(f"/api/projects/{p['id']}/vendors/{vid}/gates").json()["gates"]}
    assert g[ids[0]]["result"] == "unknown" and (g[ids[0]]["matched"], g[ids[0]]["needed"]) == (2, 3)    # the checklist shows "2 of 3 standards listed"
    client.put(f"/api/projects/{p['id']}/vendors/{vid}/gates", json={"answers": {str(ids[0]): {"answer": "yes"}}})
    g = {x["id"]: x for x in client.get(f"/api/projects/{p['id']}/vendors/{vid}/gates").json()["gates"]}
    assert g[ids[0]]["result"] == "pass" and g[ids[0]]["partial"] is None                                 # an answer replaces the partial match
