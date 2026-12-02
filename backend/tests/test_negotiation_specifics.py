"""Negotiation drafts say what is wrong: the supplier's number, GMT's requirement, and what is asked, without leaking the budget or other offers."""
from datetime import datetime, timezone

from app.db import session_scope
from app.models import Approval, OutreachEmail, Project, Requirement, Vendor, VendorResponse
from app.services import evaluation, negotiation


def _scenario(client, name, bounds=None, answers=None, extra=None):
    p = client.post("/api/projects", json={"name": name}).json()
    pid = p["id"]
    with session_scope() as db:
        proj = db.get(Project, pid)
        proj.signature = "Regards,\nGMT Procurement"
        proj.negotiation_bounds = {"approved": True, "topics": ["price", "delivery", "warranty"], "max_discount_pct": 8, "max_rounds": 2, "auto_send": False, **(bounds or {})}
        rows = [("delivery", "Delivery deadline", "60", "days", "<=", {"field": "delivery_days", "op": "max", "value": 60}),
                ("warranty", "Warranty period", "24", "months", ">=", {"field": "warranty_months", "op": "min", "value": 24}),
                ("certification", "ISO 9001", "required", "", "", {"field": "certifications", "op": "includes", "value": ["ISO 9001"]}),
                ("technical", "Methane content", "96", "vol%", ">=", {"field": "methane_content", "op": "min", "value": 96}),
                ("budget", "Budget", "200000", "USD", "<=", {"field": "price", "op": "max", "value": 200000})]
        ids = {}
        for cat, label, value, unit, op, con in rows:
            r = Requirement(project_id=pid, category=cat, text=f"{label} {value} {unit}".strip(), label=label, value=value, unit=unit, operator=op,
                            mandatory=True, priority="mandatory", non_negotiable=True, confirmed=True, constraint=con, issues=[])
            db.add(r)
            db.flush()
            ids[cat] = r.id
        v = Vendor(project_id=pid, name="Acme Pumps", email="s@acme.example", status="responded")
        db.add(v)
        db.flush()
        db.add(OutreachEmail(project_id=pid, vendor_id=v.id, kind="outreach", to_email=v.email, subject="RFQ pumps", body="x", status="sent",
                             thread_id="thr1", sent_at=datetime.now(timezone.utc)))
        quote = {"price": 185000, "currency": "USD", "delivery_days": 75, "warranty_months": 12, "certifications": ["ISO 9001:2015"],
                 "gate_answers": {str(ids[k]): a for k, a in (answers or {}).items()}, **(extra or {})}
        db.add(VendorResponse(project_id=pid, vendor_id=v.id, extracted=quote, missing=[]))
        db.flush()
        evaluation.score_vendors(db, proj, reshortlist=False)
        stats = negotiation.prepare_negotiations(db, proj)
        mail = db.query(OutreachEmail).filter_by(project_id=pid, kind="negotiation").first()
        return stats, (mail.body if mail else ""), ids, pid


def test_delivery_and_warranty_asks_quote_the_supplier_and_the_requirement(client):
    stats, body, _, _ = _scenario(client, "Specific asks")
    assert stats["drafted"] == 1
    assert "you quoted 75 days and our requirement is 60 days or less" in body and "Can you meet 60 days?" in body
    assert "you offered 12 months and our requirement is at least 24 months" in body
    assert "Price:" not in body                                        # a fair price is not haggled over just because other topics are
    assert "GMT Procurement" in body


def test_a_price_above_the_internal_ceiling_asks_for_an_improvement_without_naming_the_ceiling(client):
    stats, body, _, _ = _scenario(client, "Price ask", extra={"price": 230000})
    assert "Price: is there flexibility on the quoted price of USD 230,000?" in body and "up to 8%" in body   # their own price and the approved bound
    assert "200,000" not in body and "budget" not in body.lower() and "ceiling" not in body.lower()           # the internal limit is never disclosed


def test_a_requirement_the_supplier_says_it_cannot_meet_is_raised_and_always_needs_approval(client):
    stats, body, ids, pid = _scenario(client, "Unmet gate", bounds={"auto_send": True},
                                      answers={"technical": {"answer": "no", "value": "we reach 94%", "source": "supplier", "evidence": "Q"}})
    assert "Requirement not met: Methane content: minimum 96 vol%" in body
    assert stats["drafted"] == 1 and stats["auto_sent"] == 0           # even with auto-send on, this goes to the manager first
    with session_scope() as db:
        mail = db.query(OutreachEmail).filter_by(project_id=pid, kind="negotiation").one()
        assert mail.status == "draft" and db.get(Approval, mail.approval_id).status == "pending"


def test_requirements_are_raised_even_when_price_delivery_and_warranty_are_not_in_the_bounds(client):
    stats, body, _, _ = _scenario(client, "Bounds", bounds={"topics": ["price"]},
                                  answers={"certification": {"answer": "no", "value": "expired", "source": "supplier", "evidence": "Q"}})
    assert "Requirement not met: ISO 9001" in body
    assert "you quoted 75 days" not in body and "you offered 12 months" not in body   # not allowed topics: not negotiated


def test_nothing_to_raise_means_no_draft(client):
    stats, body, _, _ = _scenario(client, "All good", extra={"delivery_days": 45, "warranty_months": 36, "price": 150000})
    assert stats["drafted"] == 0 and body == ""
