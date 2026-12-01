"""Offline rehearsal of the live test: spec -> RFQ with the compliance questionnaire -> supplier replies in different styles -> Compare.
Sending is simulated (no Gmail key), exactly as in the live test's dry run; nothing leaves the machine."""
import re

SPEC = b"""Industrial Pump Procurement - Technical Specification
1. The pump shall deliver a flow rate of at least 500 m3/h.
2. Delivery must be completed within 60 days of order.
3. The supplier must provide a minimum warranty of 24 months.
4. Supplier shall hold ISO 9001 certification.
5. Total price must not exceed $200,000.
6. Payment terms: 30 days net.
"""
VENDORS = b"""Company,Website,Email,Phone,Previous GMT Relationship
Alpha Pumps,alpha.test,sales@alpha.test,+1 555 0001,yes
Beta Flow,beta.test,sales@beta.test,+1 555 0002,
Gamma Hydraulics,gamma.test,sales@gamma.test,,
"""


def _to_monitoring(client):
    p = client.post("/api/projects", json={"name": "Pumps with questionnaire", "manager_email": "boss@gmt.test"}).json()
    pid = p["id"]
    client.post(f"/api/projects/{pid}/documents", files={"file": ("spec.txt", SPEC)}, data={"kind": "technical"})
    reqs = client.get(f"/api/projects/{pid}/requirements").json()
    ok = client.post(f"/api/projects/{pid}/requirements/confirm", json={
        "requirements": [{"id": r["id"], "non_negotiable": r["mandatory"]} for r in reqs],
        "nda_required": False, "shareable": {"technical_specs": True, "timeline": True}})
    assert ok.status_code == 200, ok.text
    client.post(f"/api/projects/{pid}/vendors/upload", files={"file": ("vendors.csv", VENDORS)})
    client.post(f"/api/projects/{pid}/outreach/connect-gmail", json={"address": "boss@gmt.test"})
    client.put(f"/api/projects/{pid}/legal-act", headers={"X-Legal-Token": "legal-secret"}, json={"status": "not_applicable", "by": "Counsel", "notes": "Private"})
    client.patch(f"/api/projects/{pid}/settings", json={"competing_quotes_configured": True, "competing_quotes_allowed": False, "signature": "Regards,\nGMT Procurement"})
    client.post(f"/api/projects/{pid}/outreach/template/generate")
    for d in client.get(f"/api/projects/{pid}/documents").json():
        client.patch(f"/api/documents/{d['id']}", json={"approved_for_sharing": True})
    ap = next(a for a in client.get(f"/api/projects/{pid}").json()["pending_approvals"] if a["type"] == "outreach_batch")
    assert client.post(f"/api/approvals/{ap['id']}/decide", json={"decision": "approved"}).status_code == 200
    assert client.get(f"/api/projects/{pid}").json()["stage"] == "monitoring"
    return pid


def _vendor(client, pid, name):
    return next(v for v in client.get(f"/api/projects/{pid}/vendors").json() if v["name"] == name)


def _reply(client, pid, name, body):
    client.post(f"/api/dev/projects/{pid}/simulate-reply", json={"vendor_id": _vendor(client, pid, name)["id"], "body": body})
    r = client.post(f"/api/projects/{pid}/workers/response_collection/run").json()
    assert "error" not in r, r


def test_rfq_questionnaire_through_replies_to_the_comparison(client):
    pid = _to_monitoring(client)

    # 1. the RFQ that "went out" carries the questionnaire, with the budget nowhere in it
    sent = [e for e in client.get(f"/api/projects/{pid}/emails").json() if e["status"] == "sent"]
    assert len(sent) == 3 and all(e["simulated"] for e in sent)
    body = sent[0]["body"]
    assert "Compliance confirmation" in body and "200,000" not in body and "budget" not in body.lower()
    q = {m.group(2).strip(): int(m.group(1)) for m in re.finditer(r"^Q(\d+): (.+)$", body, re.M)}
    assert len(q) >= 3, body
    iso = next(i for t, i in q.items() if "ISO 9001" in t)
    warranty = next(i for t, i in q.items() if "warranty" in t.lower())
    flow = next(i for t, i in q.items() if "500" in t)

    # 2. Alpha answers in the requested format; Beta answers in a different style, partly; Gamma only echoes our questions back
    _reply(client, pid, "Alpha Pumps", f"Total price $180,000. Delivery 45 days. Warranty 36 months.\nQ{iso}: Yes\nQ{warranty}: Yes - 36 months\nQ{flow}: 520 m3/h\n")
    _reply(client, pid, "Beta Flow", f"Total price $150,000. Delivery 50 days. Warranty 24 months.\nq{iso} - No, our certificate has expired\n> Q{flow}: Yes\n")
    _reply(client, pid, "Gamma Hydraulics", "Total price $190,000. Delivery 55 days.\n" + "\n".join(f"Q{i}: {t}" for t, i in q.items()) + "\n")

    # 3. what the checklist now says for each supplier
    def gates(name):
        return {g["id"]: g for g in client.get(f"/api/projects/{pid}/vendors/{_vendor(client, pid, name)['id']}/gates").json()["gates"]}
    a, b, g = gates("Alpha Pumps"), gates("Beta Flow"), gates("Gamma Hydraulics")
    assert a[iso]["result"] == "pass" and a[warranty]["result"] == "pass" and a[flow]["result"] == "pass" and a[flow]["answer"] == "value"
    assert b[iso]["result"] == "fail" and b[iso]["answer"] == "no" and "expired" in b[iso]["value"]
    assert b[flow]["answer"] == ""                                   # a quoted line is not an answer
    assert g[iso]["answer"] == "" and g[flow]["answer"] == ""        # an echo of our own questions is not an answer

    # 4. Compare reflects it, and the failed certificate is a real failure
    comp = {v["name"]: v for v in client.get(f"/api/projects/{pid}/comparison").json()["vendors"]}
    assert comp["Alpha Pumps"]["gates"]["pass"] >= 3 and comp["Beta Flow"]["gates"]["fail"] >= 1
    assert comp["Alpha Pumps"]["total_score"] > comp["Beta Flow"]["total_score"]

    # 5. "ask suppliers to confirm" drafts one batch for the suppliers that still have open gates, never auto-sent
    assert client.post(f"/api/projects/{pid}/questionnaire").json()["drafted"] >= 2
    drafts = [e for e in client.get(f"/api/projects/{pid}/emails").json() if e["kind"] == "followup" and e["status"] == "draft"]
    assert drafts and all("Compliance confirmation" in e["body"] and "200,000" not in e["body"] for e in drafts)
    alpha_draft = [e for e in drafts if e["to_email"] == "sales@alpha.test"]
    assert not alpha_draft or f"Q{iso}:" not in alpha_draft[0]["body"]   # Alpha already answered that line


# ------------------------------------------------------------------ answers inside attachments: PDF, Excel, table layouts
import base64  # noqa: E402
import io  # noqa: E402


def _matrix_pdf(rows):
    """A compliance matrix as a supplier would send it: a table with the question id, our wording, and their answer in separate cells."""
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    y = 72
    page.insert_text((50, y), "Compliance matrix - Beta Flow Ltd", fontsize=14)
    for qid, wording, answer in rows:
        y += 26
        page.insert_text((50, y), f"Q{qid}", fontsize=10)
        page.insert_text((100, y), wording[:55], fontsize=9)
        page.insert_text((470, y), answer, fontsize=10)
    return doc.tobytes()


def _matrix_xlsx(rows):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Ref", "Requirement", "Compliant?"])
    for qid, wording, answer in rows:
        ws.append([f"Q{qid}", wording, answer])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _asked(client, pid):
    body = next(e for e in client.get(f"/api/projects/{pid}/emails").json() if e["status"] == "sent")["body"]
    return {int(m.group(1)): m.group(2).strip() for m in re.finditer(r"^Q(\d+): (.+)$", body, re.M)}


def _reply_with_file(client, pid, name, text, filename, data):
    vid = _vendor(client, pid, name)["id"]
    r = client.post(f"/api/dev/projects/{pid}/simulate-reply", json={"vendor_id": vid, "body": text,
                                                                    "attachments": [{"filename": filename, "content_base64": base64.b64encode(data).decode()}]})
    assert r.status_code == 200, r.text
    assert "error" not in client.post(f"/api/projects/{pid}/workers/response_collection/run").json()
    return vid


def test_answers_in_a_pdf_compliance_matrix_attachment(client):
    pid = _to_monitoring(client)
    asked = _asked(client, pid)
    ids = list(asked)
    rows = [(ids[0], asked[ids[0]], "Yes"), (ids[1], asked[ids[1]], "No - certificate expired"), (ids[2], asked[ids[2]], "36 months")]
    vid = _reply_with_file(client, pid, "Beta Flow", "Dear GMT, our quotation is attached. Total price $150,000. Delivery 50 days.", "beta_compliance_matrix.pdf", _matrix_pdf(rows))
    g = {x["id"]: x for x in client.get(f"/api/projects/{pid}/vendors/{vid}/gates").json()["gates"]}
    assert g[ids[0]]["answer"] == "yes" and g[ids[0]]["source"] == "supplier"
    assert g[ids[1]]["answer"] == "no" and "expired" in g[ids[1]]["value"] and g[ids[1]]["result"] == "fail"
    assert g[ids[2]]["answer"] == "value" and "36" in g[ids[2]]["value"]
    docs = client.get(f"/api/projects/{pid}/documents").json()
    assert any(d["filename"] == "beta_compliance_matrix.pdf" for d in docs)        # the attachment itself is kept on file


def test_answers_in_an_excel_matrix_attachment(client):
    pid = _to_monitoring(client)
    asked = _asked(client, pid)
    ids = list(asked)
    rows = [(ids[0], asked[ids[0]], "Yes"), (ids[1], asked[ids[1]], "No"), (ids[2], asked[ids[2]], "Yes - 5 years")]
    vid = _reply_with_file(client, pid, "Gamma Hydraulics", "Quote attached. Total price $190,000.", "gamma_matrix.xlsx", _matrix_xlsx(rows))
    g = {x["id"]: x for x in client.get(f"/api/projects/{pid}/vendors/{vid}/gates").json()["gates"]}
    assert [g[i]["answer"] for i in ids[:3]] == ["yes", "no", "yes"] and "5 years" in g[ids[2]]["value"]


def test_attachment_that_is_not_what_its_name_says_is_refused(client):
    pid = _to_monitoring(client)
    asked = _asked(client, pid)
    first = next(iter(asked))
    vid = _vendor(client, pid, "Alpha Pumps")["id"]
    r = client.post(f"/api/dev/projects/{pid}/simulate-reply", json={"vendor_id": vid, "body": f"Total price $180,000.\nQ{first}: Yes\n",
                                                                    "attachments": [{"filename": "matrix.pdf", "content_base64": base64.b64encode(b"MZ\x90 not a pdf").decode()}]})
    assert r.status_code == 400 and "programs" in r.json()["detail"]      # a program renamed to .pdf is refused and never stored as a document
    assert not any(d["filename"] == "matrix.pdf" for d in client.get(f"/api/projects/{pid}/documents").json())


def test_table_layouts_and_ordinary_sentences():
    from types import SimpleNamespace as NS
    from app.services import gates
    reqs = [NS(id=41, category="technical", text="Methane content minimum 96 vol%", label="Methane content", value="96", unit="vol%", operator=">=", issues=[]),
            NS(id=42, category="certification", text="ATEX certified", label="ATEX", value="required", unit="", operator="", issues=[]),
            NS(id=3, category="warranty", text="Warranty 24 months", label="Warranty", value="24", unit="months", operator=">=", issues=[])]
    pipe = gates.parse_answers("Q41 | Methane content: minimum 96 vol% | Yes | 96.5% measured\n", reqs)
    assert pipe["41"]["answer"] == "yes" and "96.5" in pipe["41"]["value"]
    tabbed = gates.parse_answers("Q42\tATEX\tNo\texpired\n", reqs)
    assert tabbed["42"]["answer"] == "no" and "expired" in tabbed["42"]["value"]
    cells = gates.parse_answers("Compliance matrix\nQ41\nMethane content: minimum 96 vol%\nYes\nQ42\nATEX\n36 months\nQ3\n", reqs)  # PDF text, one cell per line
    assert cells["41"]["answer"] == "yes" and cells["42"]["answer"] == "value" and "3" not in cells
    prose = gates.parse_answers("Our Q3 results were good and Q41 was a busy quarter. Q3 2024 revenue up 5%.\nQ3 results attached.\n", reqs)
    assert prose == {}  # an ordinary sentence that happens to start with Q3 is never an answer
