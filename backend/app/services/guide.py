"""The AI employee's guided walkthrough: one plain-language question at a time.

`guide()` is what the dashboard shows as "what I need from you" and what voice mode speaks. `question_key()` tells the chat
which question is currently open, so a bare "yes" / "no" is understood in context.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Approval, Document, Project, Requirement, Vendor


def _pending(db: Session, p: Project) -> list[Approval]:
    return list(db.scalars(select(Approval).where(Approval.project_id == p.id, Approval.status == "pending").order_by(Approval.id)))


def question_key(db: Session, p: Project) -> str:
    """nda | share | confirm_reqs | vendor_source | send_emails | choose_vendor | send_legal | '' (nothing open)."""
    pend = {a.type: a for a in _pending(db, p)}
    if "requirements_confirmation" in pend:
        if p.nda_required is None:
            return "nda"
        if not p.shareable:
            return "share"
        return "confirm_reqs"
    if "vendor_source" in pend:
        return "vendor_source"
    if "outreach_batch" in pend:
        return "send_emails"
    if "vendor_selection" in pend:
        return "choose_vendor"
    if "contract_send" in pend:
        return "send_legal"
    return ""


def guide(db: Session, p: Project) -> dict:
    """Short on purpose: `say` is shown and spoken, `tip` appears in a small popup, `options` are one-tap answers."""
    key = question_key(db, p)
    pend = {a.type: a for a in _pending(db, p)}
    opts: list[dict] = []
    title = say = tip = ""
    working = False  # true while the AI is busy reading documents (the page shows progress, not a drop box)
    if key == "nda":
        title, say, tip = "Is an NDA needed?", "Do suppliers need to sign an NDA before they see your documents?", "An NDA protects your documents."
        opts = [{"label": "Yes", "say": "nda yes"}, {"label": "No", "say": "nda no"}]
    elif key == "share":
        title, say, tip = "What may suppliers know?", "May the system tell suppliers the requirements and timeline?", "Your budget and other quotes always stay private."
        opts = [{"label": "Yes", "say": "yes"}, {"label": "No", "say": "no"}]
    elif key == "confirm_reqs":
        title, say, tip = "Confirm requirements", "Lock in the requirements that were found?", "Required certificates and hard limits become must-haves."
        opts = [{"label": "Confirm", "say": "confirm"}]
    elif key == "vendor_source":
        title, say, tip = "Where do suppliers come from?", "Do you have a supplier list, or should suppliers be found for you?", "You can also drop a CSV or Excel file."
        opts = [{"label": "Find suppliers", "say": "discover vendors"}, {"label": "I have a list", "say": "upload list"}]
    elif key == "send_emails":
        n = len((pend["outreach_batch"].payload or {}).get("email_ids", []))
        title, say, tip = "Send the emails?", f"{n} supplier emails are ready. Say send them to approve.", "They go out from your Gmail, 2 to 3 seconds apart."
        opts = [{"label": f"Send {n} emails", "say": "send them"}]
    elif key == "choose_vendor":
        top = db.scalars(select(Vendor).where(Vendor.project_id == p.id, Vendor.total_score > 0).order_by(Vendor.rank)).all()[:3]
        title, say, tip = "Choose your supplier", "My top picks: " + ", ".join(v.name for v in top) + ". Which one?", "This is advice only. You decide."
        opts = [{"label": v.name, "say": f"choose {v.name}"} for v in top]
    elif key == "send_legal":
        title, say, tip = "Send to legal?", "Send the contract review to legal?", "Legal makes the final call."
        opts = [{"label": "Send to legal", "say": "send to legal"}]
    elif p.stage == "requirements":
        docs = db.scalar(select(Document.id).where(Document.project_id == p.id, Document.kind == "technical").limit(1))
        title = "Start with your documents" if not docs else "Reading your documents"
        say = "Add your technical specification to begin." if not docs else "Your specification is being read and every requirement listed."
        tip = "PDF, Excel, Word or a photo works." if not docs else "This takes about 2 minutes for a long document. You can leave this page; it will be ready when you come back."
        working = bool(docs)
    elif p.stage in ("vendor_discovery", "evaluation"):
        title, say = "Finding suppliers", "Finding and ranking suppliers."
    elif p.stage == "outreach":
        title, say = "Preparing emails", "Preparing the supplier emails."
    elif p.stage == "monitoring":
        title, say, tip = "Waiting for quotes", "Emails are out. You will be told when quotes arrive.", "Say compare to see them early."
        opts = [{"label": "Compare now", "say": "compare"}]
    elif p.stage == "selection":
        title, say = "Preparing comparison", "Building your comparison."
    elif p.stage == "contract" and "legal_review" in pend:
        title, say, tip = "With legal", "The contract is with GMT legal. You will be told as soon as they decide.", "Legal records the decision with the legal token; nothing else is needed from you."
    elif p.stage == "contract":
        title, say, tip = "Add the contract", "Add the supplier's contract and it will be checked.", "It is compared with their quote."
    elif p.stage == "closed":
        title, say = "All done", "This purchase is complete."
    else:
        title, say = "Working", p.status
    return {"key": key, "title": title, "say": say, "tip": tip, "options": opts, "stage": p.stage, "working": working}
