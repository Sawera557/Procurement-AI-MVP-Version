"""Pipeline worklist, deadlines and supplier chasers."""
from datetime import datetime, timedelta, timezone

from app.db import session_scope
from app.models import Approval, EmailMessage, OutreachEmail, Project, Vendor
from app.services import chasers


def _project(client, name):
    return client.post("/api/projects", json={"name": name}).json()


def _contacted(pid, name, days_ago, thread="t1"):
    """A supplier we e-mailed `days_ago` days ago (sent RFQ in a thread)."""
    with session_scope() as db:
        v = Vendor(project_id=pid, name=name, email=f"s@{name.lower()}.example", status="contacted")
        db.add(v)
        db.flush()
        db.add(OutreachEmail(project_id=pid, vendor_id=v.id, kind="outreach", to_email=v.email, subject="RFQ pumps", body="hi", status="sent",
                             thread_id=thread, sent_at=datetime.now(timezone.utc) - timedelta(days=days_ago)))
        return v.id


def test_quiet_supplier_gets_a_chaser_draft_that_needs_approval(client):
    p = _project(client, "Chase me")
    quiet, fresh, replied = _contacted(p["id"], "Quiet", 8, "tq"), _contacted(p["id"], "Fresh", 1, "tf"), _contacted(p["id"], "Replied", 9, "tr")
    with session_scope() as db:
        db.add(EmailMessage(project_id=p["id"], vendor_id=replied, thread_id="tr", message_id="m1", direction="in", sender="x", subject="Re", body="quote"))
        db.flush()  # sessions here do not autoflush
        proj = db.get(Project, p["id"])
        proj.rfq_deadline = datetime.now(timezone.utc) + timedelta(days=4)
        n = chasers.draft_chasers(db, proj)
        assert n == 1
        em = db.query(OutreachEmail).filter_by(kind="chaser").one()
        assert em.vendor_id == quiet and em.status == "draft" and em.reply_to_thread == "tq" and "grateful for your quotation by" in em.body
        ap = db.get(Approval, em.approval_id)
        assert ap.type == "outreach_batch" and ap.status == "pending" and "Quiet" in ap.title
        assert chasers.draft_chasers(db, proj) == 0  # one waiting draft is enough; no duplicates
    assert fresh and replied


def test_chasers_stop_after_two(client):
    p = _project(client, "Max chasers")
    vid = _contacted(p["id"], "Silent", 20, "ts")
    with session_scope() as db:
        for days in (12, 6):
            db.add(OutreachEmail(project_id=p["id"], vendor_id=vid, kind="chaser", to_email="s@silent.example", subject="Re", body="x", status="sent",
                                 thread_id="ts", sent_at=datetime.now(timezone.utc) - timedelta(days=days)))
        db.flush()
        assert chasers.due_vendors(db, db.get(Project, p["id"]), now=datetime.now(timezone.utc) + timedelta(days=30)) == []


def test_pipeline_orders_by_urgency_and_reports_deadlines(client):
    a, b, c = _project(client, "Pipe A quiet"), _project(client, "Pipe B overdue"), _project(client, "Pipe C needs me")
    yesterday = (datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat()
    assert client.patch(f"/api/projects/{b['id']}", json={"rfq_deadline": yesterday}).status_code == 200
    assert client.patch(f"/api/projects/{b['id']}", json={"rfq_deadline": "31/12/2026"}).status_code == 400
    with session_scope() as db:
        db.add(Approval(project_id=c["id"], type="outreach_batch", title="Approve emails", payload={}))
    rows = [r for r in client.get("/api/pipeline").json() if r["id"] in (a["id"], b["id"], c["id"])]
    assert [r["id"] for r in rows][:3] == [c["id"], b["id"], a["id"]]  # needs the manager, then overdue, then the rest
    byid = {r["id"]: r for r in rows}
    assert byid[b["id"]]["overdue"] is True and byid[b["id"]]["days_left"] == -1
    assert byid[c["id"]]["pending_approvals"] == 1 and byid[a["id"]]["rfq_deadline"] is None
    assert client.patch(f"/api/projects/{b['id']}", json={"rfq_deadline": ""}).status_code == 200  # clears the deadline
    assert next(r for r in client.get("/api/pipeline").json() if r["id"] == b["id"])["overdue"] is False


def test_chase_endpoint_only_drafts(client):
    p = _project(client, "Chase endpoint")
    _contacted(p["id"], "Slow", 9, "tz")
    assert client.post(f"/api/projects/{p['id']}/chase").json() == {"drafted": 1}
    assert client.post(f"/api/projects/{p['id']}/chase").json() == {"drafted": 0}
    with session_scope() as db:
        assert db.query(OutreachEmail).filter_by(project_id=p["id"], kind="chaser").one().status == "draft"  # nothing was sent
