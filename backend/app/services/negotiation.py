"""Agent 2 logic: negotiation opportunities, drafts within manager-approved bounds, escalation outside them."""
import statistics

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..guardrails import GuardrailError, find_leaks
from ..models import Approval, OutreachEmail, Project, Requirement, Vendor
from .compliance import merged_response_data, price_gbp
from .outreach import create_batch_approval, send_one

DEFAULT_BOUNDS = {"approved": False, "topics": ["price", "delivery", "warranty"], "max_discount_pct": 10,
                  "max_rounds": 2, "auto_send": False}


def bounds(project: Project) -> dict:
    return {**DEFAULT_BOUNDS, **(project.negotiation_bounds or {})}


def _req_value(reqs: list[Requirement], field: str):
    for r in reqs:
        if r.non_negotiable and (r.constraint or {}).get("field") == field:
            return r.constraint.get("value")
    return None


def find_opportunities(db: Session, project: Project) -> dict[int, list[dict]]:
    vendors = db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.status == "responded")).all()
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id)).all()
    data = {v.id: merged_response_data(db, v.id) for v in vendors}
    gbp = {vid: price_gbp(d) for vid, d in data.items()}  # compare like with like across currencies
    prices = [p for p in gbp.values() if p]
    days = [d["delivery_days"] for d in data.values() if d.get("delivery_days")]
    out: dict[int, list[dict]] = {}
    for v in vendors:
        d, ops = data[v.id], []
        if gbp.get(v.id) and len(prices) > 1 and gbp[v.id] > statistics.median(prices) * 1.03:
            ops.append({"topic": "price", "reason": "Quoted above the median of received quotations"})
        max_price = _req_value(reqs, "price")  # internal budget: used for decisions only, never disclosed
        if d.get("price") and max_price and d["price"] > max_price:
            ops.append({"topic": "price", "reason": "Quote exceeds the internal budget ceiling", "internal": True})
        max_days = _req_value(reqs, "delivery_days")
        if d.get("delivery_days") and ((max_days and d["delivery_days"] > max_days) or
                                       (days and len(days) > 1 and d["delivery_days"] > min(days) * 1.25)):
            ops.append({"topic": "delivery", "reason": "Lead time is longer than required or than the fastest offer",
                        "current": d["delivery_days"], "target": max_days if max_days and d["delivery_days"] > max_days else None})
        min_w = _req_value(reqs, "warranty_months")
        if d.get("warranty_months") and min_w and d["warranty_months"] < min_w:
            ops.append({"topic": "warranty", "reason": f"Warranty below the {min_w:g} month requirement",
                        "current": d["warranty_months"], "target": min_w})
        unmet = _unmet_requirements(v, reqs)
        if unmet:
            ops.append({"topic": "requirements", "reason": "Does not meet non-negotiable requirements", "requirements": unmet})
        v.profile = {**(v.profile or {}), "opportunities": ops}
        out[v.id] = ops
    return out


COVERED_FIELDS = ("delivery_days", "warranty_months", "price")  # raised under their own topic (or kept internal), not as an unmet requirement


def _unmet_requirements(v: Vendor, reqs: list[Requirement]) -> list[str]:
    """Supplier-safe wording of the non-negotiables this supplier has said it does NOT meet (or whose answer breaks a limit)."""
    from . import rfq_text
    by_id = {str(r.id): r for r in reqs}
    out = []
    for rid, c in (v.compliance or {}).items():
        r = by_id.get(rid)
        if not r or c.get("result") != "fail" or (r.constraint or {}).get("field") in COVERED_FIELDS:
            continue
        line = rfq_text.rfq_line(r)  # None for anything internal or uncertain: those are never put in an email
        if line:
            out.append(line)
    return out


def _fmt_money(data: dict) -> str:
    p = data.get("price")
    return f"{data.get('currency', '')} {float(p):,.0f}".strip() if p else ""


def _rounds(db: Session, vendor_id: int) -> int:
    return len(db.scalars(select(OutreachEmail.id).where(OutreachEmail.vendor_id == vendor_id,
                                                         OutreachEmail.kind == "negotiation",
                                                         OutreachEmail.status.in_(["sent", "approved", "draft"]))).all())


def _compose(project: Project, vendor: Vendor, topics: list[str], b: dict, data: dict, ops: list[dict] | None = None) -> str:
    """The email states each problem plainly: what the supplier offered, what GMT requires, and what is being asked. The requirement values that are
    quoted are the ones already shared with suppliers (never the budget, never another supplier's offer)."""
    ops = {o["topic"]: o for o in (ops or [])}
    asks = []
    if "requirements" in topics and ops.get("requirements"):
        for line in ops["requirements"]["requirements"]:
            asks.append(f"- Requirement not met: {line}. Please confirm whether you can meet it, or tell us what you can offer instead.")
    if "delivery" in topics:
        o = ops.get("delivery", {})
        if o.get("target") and o.get("current"):
            asks.append(f"- Delivery: you quoted {o['current']:g} days and our requirement is {o['target']:g} days or less. Can you meet {o['target']:g} days? "
                        "If it depends on an order date or an expedited slot, please say so. Partial shipments are acceptable if that helps.")
        else:
            asks.append("- Delivery: could the lead time be shortened, or partial shipments be offered?")
    if "warranty" in topics:
        o = ops.get("warranty", {})
        if o.get("target") and o.get("current"):
            asks.append(f"- Warranty: you offered {o['current']:g} months and our requirement is at least {o['target']:g} months. Can you extend the warranty to {o['target']:g} months?")
        else:
            asks.append("- Warranty: could the warranty period be extended to meet our requirement?")
    if "price" in topics:
        asks.append(f"- Price: is there flexibility on the quoted price{' of ' + _fmt_money(data) if _fmt_money(data) else ''}? We would value an improvement of up to "
                    f"{b['max_discount_pct']}%, or volume/payment-term options that achieve the same.")
    text = None
    if llm.available():
        text = llm.complete("You write short, courteous negotiation emails for procurement. Never mention budgets, other vendors or their offers. "
                            "Make no commitments to buy. Keep every number, unit and requirement in the points EXACTLY as given; do not soften, drop or invent any.",
                            f"Write the body (no subject) to {vendor.name} thanking them for their quotation and covering each point:\n"
                            + "\n".join(asks) + f"\nSign off with:\n{project.signature}", 600, tier="strong")
    return (text or f"Dear {vendor.name} team,\n\nThank you for your quotation. We are keen to progress and would like to "
            "raise the following:\n" + "\n".join(asks) +
            f"\n\nThis is not a purchase commitment.\n\n{project.signature}").strip() + "\n"


def prepare_negotiations(db: Session, project: Project) -> dict:
    b = bounds(project)
    ops_by_vendor = find_opportunities(db, project)
    stats = {"drafted": 0, "auto_sent": 0, "escalated": 0}
    for vid, ops in ops_by_vendor.items():
        if not ops:
            continue
        vendor = db.get(Vendor, vid)
        thread = db.scalar(select(OutreachEmail.thread_id).where(OutreachEmail.vendor_id == vid, OutreachEmail.status == "sent",
                                                                 OutreachEmail.thread_id != "").order_by(OutreachEmail.id))
        topics = sorted({o["topic"] for o in ops})
        allowed = [t for t in topics if t in b["topics"] or t == "requirements"]  # stating a requirement concedes nothing, so it needs no bound
        pending = db.scalar(select(OutreachEmail.id).where(OutreachEmail.vendor_id == vid, OutreachEmail.kind == "negotiation",
                                                           OutreachEmail.status.in_(["draft", "approved"])))
        if pending:
            continue
        rounds = _rounds(db, vid)
        # Escalate: bounds not approved, nothing allowed, or rounds exhausted while still off-target
        if not thread:
            continue
        if not allowed or rounds >= b["max_rounds"]:
            if not db.scalar(select(Approval.id).where(Approval.project_id == project.id, Approval.type == "escalation",
                                                       Approval.status == "pending",
                                                       Approval.title.like(f"%{vendor.name}%negotiation%"))):
                db.add(Approval(project_id=project.id, type="escalation", title=f"{vendor.name}: negotiation needs your decision",
                                payload={"vendor_id": vid, "opportunities": ops,
                                         "why": "Outside approved negotiation boundaries" if not allowed else "Max rounds reached"}))
                stats["escalated"] += 1
                audit.log(db, "worker:evaluation_negotiation", "escalated", project.id, "vendor", vid, topics=topics)
            continue
        data = merged_response_data(db, vid)
        first = db.scalar(select(OutreachEmail).where(OutreachEmail.vendor_id == vid, OutreachEmail.thread_id == thread))
        e = OutreachEmail(project_id=project.id, vendor_id=vid, kind="negotiation", to_email=first.to_email if first else vendor.email,
                          subject="Re: " + (first.subject if first else project.name), body=_compose(project, vendor, allowed, b, data, ops),
                          reply_to_thread=thread, round=rounds + 1)
        db.add(e)
        db.flush()
        stats["drafted"] += 1
        leaks = find_leaks(db, project, vid, e.subject + "\n" + e.body)
        if leaks:
            e.status, e.error = "failed", "Draft blocked: " + "; ".join(leaks)
            continue
        if b["approved"] and b["auto_send"] and "requirements" not in allowed:  # unmet requirements always go to the manager first
            # Pre-authorised: the manager explicitly approved these bounds, so the email within them may go out.
            ap = Approval(project_id=project.id, type="negotiation", title=f"Negotiation round {e.round} with {vendor.name}",
                          payload={"email_ids": [e.id], "bounds": b}, status="approved", decided_by="policy:approved_negotiation_bounds")
            db.add(ap)
            db.flush()
            e.approval_id, e.status = ap.id, "approved"
            db.commit()
            stats["auto_sent"] += send_one(db, project, e, auto_within_bounds=True)
            db.commit()
        else:
            create_batch_approval(db, project, [e], "negotiation", f"Negotiation email to {vendor.name}")
    return stats
