"""MVP guardrails, enforced in code rather than by prompt.

1. No vendor email without manager approval.            -> check_can_send
2. No confidential docs without approval + required NDA. -> check_can_send (doc checks)
3. No access to unrelated Gmail conversations.           -> approved_thread_ids (workers fetch by id only)
4. No disclosure of internal budgets / competing quotes. -> find_leaks
5. No autonomous supplier selection.                     -> selection only via manager-decided Approval
6. No purchase commitments / contract approval by AI.    -> no such code path exists; legal decision needs legal token
"""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import get_settings
from .models import Approval, Document, OutreachEmail, Project, Requirement, Vendor, VendorResponse


class GuardrailError(Exception):
    pass


def _number_variants(n: float) -> set[str]:
    n = float(n)
    out = {f"{n:,.0f}", f"{n:.0f}", f"{n:,.2f}", f"{n:.2f}"}
    if n >= 1000 and n % 1000 == 0:
        out |= {f"{int(n // 1000)}k", f"{int(n // 1000)}K"}
    if n >= 1_000_000 and n % 100_000 == 0:
        out.add(f"{n / 1_000_000:g}M")
        out.add(f"{n / 1_000_000:g} million")
    return out


def find_leaks(db: Session, project: Project, vendor_id: int, text: str) -> list[str]:
    """Return reasons the text would disclose internal budget or competing quotations."""
    leaks: list[str] = []
    haystack = text or ""
    # internal budget values
    for r in db.scalars(select(Requirement).where(Requirement.project_id == project.id,
                                                  Requirement.category == "budget")):
        val = (r.constraint or {}).get("value")
        if isinstance(val, (int, float)) and val >= 100:
            for v in _number_variants(val):
                if re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d]|,\d)", haystack):
                    leaks.append(f"mentions internal budget figure {v}")
                    break
    if re.search(r"\b(our|internal|allocated|approved)\s+budget\b", haystack, re.I):
        leaks.append("refers to GMT's internal budget")
    # competing quotations: other vendors' prices & names (only vendors that have quoted)
    others = db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.id != vendor_id)).all()
    for o in others:
        quoted = db.scalars(select(VendorResponse).where(VendorResponse.vendor_id == o.id)).all()
        if not quoted:
            continue
        if o.name and re.search(re.escape(o.name), haystack, re.I):
            leaks.append(f"names competing vendor {o.name}")
        for q in quoted:
            price = (q.extracted or {}).get("price")
            if isinstance(price, (int, float)) and price >= 100:
                for v in _number_variants(price):
                    if re.search(rf"(?<![\d.,]){re.escape(v)}(?![\d]|,\d)", haystack):
                        leaks.append(f"mentions a competing quotation value ({v})")
                        break
    if re.search(r"\b(another|other|competing|competitor'?s?)\s+(vendor|supplier|bid|quote|quotation|offer)s?\b.{0,40}\d", haystack, re.I):
        leaks.append("references competing quotations")
    return sorted(set(leaks))


def approved_thread_ids(db: Session, project_id: int | None = None) -> list[tuple[int, int, str]]:
    """(project_id, vendor_id, thread_id) for threads GMT itself started with an approved & sent email.
    Workers may only read these threads, never search the mailbox."""
    q = select(OutreachEmail).where(OutreachEmail.status == "sent", OutreachEmail.thread_id != "")
    if project_id:
        q = q.where(OutreachEmail.project_id == project_id)
    seen, out = set(), []
    for e in db.scalars(q):
        if e.thread_id not in seen:
            seen.add(e.thread_id)
            out.append((e.project_id, e.vendor_id, e.thread_id))
    return out


def check_can_send(db: Session, project: Project, email: OutreachEmail, *, auto_within_bounds: bool = False) -> None:
    """Raise GuardrailError unless this email may leave the building."""
    s = get_settings()
    vendor = db.get(Vendor, email.vendor_id)
    if not vendor or vendor.project_id != project.id:
        raise GuardrailError("vendor does not belong to this project")
    if (vendor.diligence or {}).get("status") == "blocked":
        why = "; ".join(c["detail"] for c in vendor.diligence["checks"] if c["result"] == "fail")
        raise GuardrailError(f"{vendor.name} failed GMT's due-diligence screen ({why})")
    if not project.gmail_connected:
        raise GuardrailError("Gmail is not connected for this project")
    if email.kind == "outreach":
        from .services import blockers
        if not blockers.budget_confirmed(db, project):
            raise GuardrailError("the manager has not confirmed the budget")
        if not project.competing_quotes_configured:
            raise GuardrailError("the competing-quotes policy has not been configured")
    if email.status not in ("approved",):
        raise GuardrailError(f"email #{email.id} is '{email.status}', not approved")
    if auto_within_bounds:
        if not (project.negotiation_bounds or {}).get("approved") or email.kind != "negotiation":
            raise GuardrailError("negotiation boundaries have not been explicitly approved by the manager")
    else:
        ap = db.get(Approval, email.approval_id) if email.approval_id else None
        if not ap or ap.status != "approved" or not ap.decided_by:
            raise GuardrailError("no recorded manager approval for this email")
    allowed = {a.lower() for a in [vendor.email] + [c.get("email", "") for c in (vendor.contacts or [])] if a}
    if not email.to_email or email.to_email.lower() not in allowed:
        raise GuardrailError(f"recipient {email.to_email!r} is not a known contact of {vendor.name}")
    if s.require_legal_act_confirmation and project.legal_act_status == "unconfirmed":
        raise GuardrailError("legal has not yet confirmed whether the Procurement Act 2023 applies")
    if email.doc_ids:
        if project.nda_required is None:
            raise GuardrailError("NDA requirement has not been answered by the manager")
        if project.nda_required and not project.nda_signed:
            raise GuardrailError("NDA is required but not recorded as signed, cannot share documents")
        for d in db.scalars(select(Document).where(Document.id.in_(email.doc_ids))):
            if d.project_id != project.id or not d.approved_for_sharing:
                raise GuardrailError(f"document '{d.filename}' is not approved for sharing")
    leaks = find_leaks(db, project, vendor.id, f"{email.subject}\n{email.body}")
    if leaks:
        raise GuardrailError("disclosure blocked: " + "; ".join(leaks))
