"""Problems found while playing manager and supplier over real Gmail, each pinned by a test."""
import base64
from email import message_from_bytes
from types import SimpleNamespace as NS

from app.db import session_scope
from app.integrations import maton
from app.models import Approval, OutreachEmail, Project, Requirement, Vendor
from app.services import gates, outreach
from app.services.responses import real_conditions

LLM_TEMPLATE = """Subject: RFQ: {{project_name}}
Dear {{contact_name}},

{{company}} is seeking proposals for {{project_name}}.

Please review the requirements and supporting documentation located at {{doc_links}}. Additional context is provided in {{shared_info}}.

This request is for information only.

{{signature}}
"""


def test_rfq_has_no_dangling_sentence_when_there_are_no_document_links(client):
    p = client.post("/api/projects", json={"name": "No docs RFQ"}).json()
    with session_scope() as db:
        proj = db.get(Project, p["id"])
        proj.shareable = {"technical_specs": True}
        proj.email_template, proj.signature = LLM_TEMPLATE, "Regards, GMT"
        db.add(Requirement(project_id=p["id"], category="technical", text="Flow rate", label="Flow rate", value="500", unit="m3/h", operator=">=", mandatory=True))
        v = Vendor(project_id=p["id"], name="Acme", email="a@acme.example")
        db.add(v)
        db.flush()
        _, body = outreach.render(db, proj, v, [])
    assert "located at" not in body and "\n.\n" not in body and ". ." not in body
    assert "Flow rate: minimum 500 m3/h" in body and "Regards, GMT" in body


def test_redraft_does_not_leave_the_replaced_approval_pending(client):
    p = client.post("/api/projects", json={"name": "Redraft"}).json()
    with session_scope() as db:
        v = Vendor(project_id=p["id"], name="Acme", email="a@acme.example")
        db.add(v)
        db.flush()
        e = OutreachEmail(project_id=p["id"], vendor_id=v.id, kind="outreach", to_email="a@acme.example", subject="RFQ", body="x", status="draft")
        db.add(e)
        db.flush()
        ap = Approval(project_id=p["id"], type="outreach_batch", title="Approve outreach", payload={"email_ids": [e.id]})
        db.add(ap)
        db.flush()
        aid = ap.id
    client.post(f"/api/projects/{p['id']}/outreach/redraft")
    with session_scope() as db:
        ap = db.get(Approval, aid)
        assert ap.status == "rejected" and ap.decided_by == "system" and "redraft" in ap.comment


def test_scope_descriptions_are_not_conditions():
    got = real_conditions(["ex-works", "2 x 520 m3/h centrifugal pumps incl. motors and base frames", "purchase order reaches us by 15 December",
                           "expedited production slot", "50% advance payment", "", None])
    assert got == ["ex-works", "purchase order reaches us by 15 December", "expedited production slot", "50% advance payment"]


def test_follow_ups_carry_reply_headers_so_the_supplier_sees_one_conversation(monkeypatch):
    sent = {}

    def fake_req(method, app, path, **kw):
        if method == "GET":
            return {"messages": [{"payload": {"headers": [{"name": "Message-ID", "value": "<first@mail.gmail.com>"}]}},
                                 {"payload": {"headers": [{"name": "Message-Id", "value": "<latest@mail.gmail.com>"}]}}]}
        sent.update(kw["json"])
        return {"id": "m1", "threadId": "T1"}

    monkeypatch.setattr(maton, "_req", fake_req)
    res = maton.gmail_send({"key": "k"}, "me@gmail.com", "you@example.com", "Re: RFQ", "hello", thread_id="T1")
    msg = message_from_bytes(base64.urlsafe_b64decode(sent["raw"]))
    assert res["threadId"] == "T1" and sent["threadId"] == "T1"
    assert msg["In-Reply-To"] == "<latest@mail.gmail.com>" and msg["References"] == "<latest@mail.gmail.com>"

    def broken(method, app, path, **kw):
        if method == "GET":
            raise maton.MatonError("nope")
        sent.clear()
        sent.update(kw["json"])
        return {"id": "m2", "threadId": "T1"}

    monkeypatch.setattr(maton, "_req", broken)
    maton.gmail_send({"key": "k"}, "me@gmail.com", "you@example.com", "Re: RFQ", "hello", thread_id="T1")  # headers are best effort: the send still goes out
    assert message_from_bytes(base64.urlsafe_b64decode(sent["raw"]))["In-Reply-To"] is None


def test_pdf_cell_answers_keep_the_answer_as_evidence():
    reqs = [NS(id=2, category="delivery", text="Delivery deadline maximum 60 days", label="Delivery deadline", value="60", unit="days", operator="<=", issues=[])]
    got = gates.parse_answers("Compliance matrix\nQ2\nDelivery deadline: maximum 60 days\nYes - 60 days\n", reqs)
    assert got["2"]["answer"] == "yes" and "Yes - 60 days" in got["2"]["evidence"]
