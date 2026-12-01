"""LangGraph orchestrator: one persistent thread per procurement project.

Each stage is a node that is idempotent against the database (the source of truth). Human gates use `interrupt()` so the
graph pauses durably (checkpointed in PostgreSQL) and survives restarts; on resume every node re-checks the DB, so a
resume without an actual decision can never push the workflow forward.
"""
import logging
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from sqlalchemy import select

from .. import audit
from ..db import session_scope
from ..models import Approval, Contract, OutreachEmail, Project, Requirement, Vendor
from ..services import approvals as appr
from ..services import blockers, contracts, evaluation, outreach, requirements, selection, vendors
from .checkpointer import get_checkpointer

log = logging.getLogger(__name__)


class OState(TypedDict, total=False):
    project_id: int
    outcome: str  # "continue" | "blocked"
    trail: list[str]


def _blocked(msg: str, node: str):
    return {"outcome": "blocked", "trail": [f"{node}: {msg}"]}


def _continue(node: str, msg: str = "done"):
    return {"outcome": "continue", "trail": [f"{node}: {msg}"]}


def _gate(approval_id: int) -> bool:
    """Pause until the approval is decided. True once decided (approved or rejected)."""
    def status() -> str:
        with session_scope() as db:
            return db.get(Approval, approval_id).status

    if status() == "pending":
        interrupt({"approval_id": approval_id})  # durable pause; returns on resume
        return status() != "pending"
    return True


def _set(db, project: Project, stage: str | None = None, status: str | None = None):
    if stage:
        project.stage = stage
    if status:
        project.status = status


# ----------------------------------------------------------------------------- nodes
def requirements_node(state: OState):
    pid = state["project_id"]
    ap_id = None
    with session_scope() as db:
        p = db.get(Project, pid)
        if p.requirements_confirmed:
            _set(db, p, "vendor_discovery", "Requirements confirmed")
            return _continue("requirements", "confirmed")
        docs = [d for d in db.scalars(select(Requirement.id).where(Requirement.project_id == pid))]
        from ..models import Document
        n_docs = len(db.scalars(select(Document.id).where(Document.project_id == pid, Document.kind == "technical")).all())
        if n_docs == 0:
            _set(db, p, status="Waiting for technical documents (PDF, Excel or Google Sheet)")
            return _blocked("no technical documents", "requirements")
        if not docs:
            requirements.extract_requirements(db, p)
        reqs = db.scalars(select(Requirement).where(Requirement.project_id == pid)).all()
        ap = appr.request(db, p, "requirements_confirmation", "Confirm non-negotiables, NDA and information sharing",
                          {"questions": requirements.open_questions(db, p), "requirement_ids": [r.id for r in reqs]})
        _set(db, p, status="Waiting for you to confirm non-negotiables, NDA and what can be shared")
        ap_id = ap.id
    if not _gate(ap_id):
        return _blocked("awaiting confirmation", "requirements")
    return _blocked("decision recorded; re-evaluating", "requirements") if not _is_confirmed(pid) else _continue("requirements")


def _is_confirmed(pid: int) -> bool:
    with session_scope() as db:
        return db.get(Project, pid).requirements_confirmed


def discovery_node(state: OState):
    pid = state["project_id"]
    ap_id = None
    with session_scope() as db:
        p = db.get(Project, pid)
        if p.vendor_source is None:
            ap = appr.request(db, p, "vendor_source", "Do you have an existing vendor list?",
                              {"options": ["upload", "discover"]})
            _set(db, p, status="Waiting: upload your vendor list or let me discover vendors")
            ap_id = ap.id
    if ap_id and not _gate(ap_id):
        return _blocked("awaiting vendor source", "discovery")
    with session_scope() as db:
        p = db.get(Project, pid)
        if p.vendor_source is None:
            return _blocked("no vendor source chosen", "discovery")
        existing = db.scalars(select(Vendor).where(Vendor.project_id == pid)).all()
        if p.vendor_source == "upload" and not existing:
            _set(db, p, status="Waiting for your vendor list, drag and drop a file in the Vendors tab")
            return _blocked("awaiting vendor list", "discovery")
        if p.vendor_source == "discover" and not existing:
            res = vendors.discover_vendors(db, p)
            existing = db.scalars(select(Vendor).where(Vendor.project_id == pid)).all()
            if not existing:
                _set(db, p, status="No vendors found. " + " ".join(res["warnings"]) + " Upload a list or add vendors manually.")
                return _blocked("discovery empty", "discovery")
        for v in existing:
            vendors.enrich_vendor(db, v)
        _set(db, p, "evaluation", f"{len(existing)} vendors profiled")
    return _continue("discovery")


def evaluation_node(state: OState):
    with session_scope() as db:
        p = db.get(Project, state["project_id"])
        ranked = evaluation.score_vendors(db, p, reshortlist=True)
        n = sum(1 for v in ranked if v.status == "shortlisted")
        try:  # public reputation search for the 3-5 shortlisted vendors, so the ranking report is complete (stored verbatim, no model writing)
            from ..services import reputation
            reputation.research_shortlist(db, p)
            evaluation.score_vendors(db, p, reshortlist=True)  # the sourced facts now feed the reputation score
        except Exception:
            log.exception("reputation research failed for project %s", p.id)
        _set(db, p, "outreach", f"{n} vendors shortlisted, set up email outreach")
    return _continue("evaluation", f"{n} shortlisted")


def outreach_node(state: OState):
    pid = state["project_id"]
    ap_id = None
    with session_scope() as db:
        p = db.get(Project, pid)
        pending_or_unsent = db.scalars(select(OutreachEmail).where(
            OutreachEmail.project_id == pid, OutreachEmail.kind == "outreach",
            OutreachEmail.status.in_(["draft", "approved"]))).all()
        if not pending_or_unsent:
            outreach.auto_setup(db, p)
            st = outreach.setup_status(db, p)
            if not st["ready"]:
                txt = blockers.status_text(blockers.project_blockers(db, p), "Outreach on hold")
                _set(db, p, status=txt if txt != "Outreach on hold" else "Outreach setup incomplete: " + "; ".join(st["missing"]))
                return _blocked("setup incomplete", "outreach")
            drafts = outreach.draft_outreach(db, p)
            if not drafts:
                already = db.scalars(select(OutreachEmail.id).where(OutreachEmail.project_id == pid,
                                                                    OutreachEmail.kind == "outreach")).all()
                if already:  # everything handled previously
                    _set(db, p, "monitoring", "Monitoring vendor responses")
                    return _continue("outreach", "all outreach handled")
                _set(db, p, status="No shortlisted vendors to contact")
                return _blocked("no vendors", "outreach")
            ap = outreach.create_batch_approval(db, p, drafts, "outreach_batch",
                                                f"Approve outreach to {len(drafts)} shortlisted vendors")
            ap_id = ap.id
            _set(db, p, status="Waiting for you to review & approve vendor emails")
        else:
            pend = db.scalar(select(Approval).where(Approval.project_id == pid, Approval.type == "outreach_batch",
                                                    Approval.status == "pending").order_by(Approval.id))
            if pend:
                ap_id = pend.id
            elif any(e.status == "draft" for e in pending_or_unsent):
                drafts = [e for e in pending_or_unsent if e.status == "draft"]
                ap_id = outreach.create_batch_approval(db, p, drafts, "outreach_batch", f"Approve outreach to {len(drafts)} vendors").id
    if ap_id and not _gate(ap_id):
        return _blocked("awaiting approval", "outreach")
    with session_scope() as db:
        p = db.get(Project, pid)
        approved = db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == pid, OutreachEmail.kind == "outreach",
                                                          OutreachEmail.status == "approved").order_by(OutreachEmail.id)).all()
        _set(db, p, status=f"Sending {len(approved)} approved emails")
        db.commit()
        stats = outreach.send_emails(db, p, approved) if approved else {"sent": 0, "failed": 0}
        left = db.scalars(select(OutreachEmail.id).where(OutreachEmail.project_id == pid, OutreachEmail.kind == "outreach",
                                                         OutreachEmail.status.in_(["draft", "approved"]))).all()
        sent_any = db.scalars(select(OutreachEmail.id).where(OutreachEmail.project_id == pid, OutreachEmail.status == "sent")).all()
        if not left and sent_any:
            _set(db, p, "monitoring", "Monitoring vendor responses (workers run on a schedule)")
            return _continue("outreach", f"sent {stats['sent']}")
        _set(db, p, status="Outreach incomplete: some emails failed or are waiting, see the Outreach tab")
        return _blocked(f"sent {stats['sent']}, failed {stats['failed']}", "outreach")


def monitoring_node(state: OState):
    return _blocked("workers own this stage", "monitoring")


def selection_node(state: OState):
    pid = state["project_id"]
    with session_scope() as db:
        p = db.get(Project, pid)
        if p.selected_vendor_id:
            _set(db, p, "contract", "Vendor selected by manager, awaiting contract")
            return _continue("selection", "vendor selected")
        comp = selection.build_comparison(db, p)
        ap = appr.request(db, p, "vendor_selection", "Select your preferred vendor",
                          {"recommendation": comp["recommendation"], "vendor_ids": [v["vendor_id"] for v in comp["vendors"]]})
        _set(db, p, status="Waiting for you to select a vendor (the AI only recommends)")
        ap_id = ap.id
    if not _gate(ap_id):
        return _blocked("awaiting vendor selection", "selection")
    with session_scope() as db:
        p = db.get(Project, pid)
        if p.selected_vendor_id:
            _set(db, p, "contract", "Vendor selected by manager, awaiting contract")
            return _continue("selection", "vendor selected")
        _set(db, p, "monitoring", "Selection declined, back to monitoring responses")
    return _blocked("selection rejected", "selection")


def contract_node(state: OState):
    pid = state["project_id"]
    ap_id = None
    with session_scope() as db:
        p = db.get(Project, pid)
        c = db.scalar(select(Contract).where(Contract.project_id == pid, Contract.vendor_id == p.selected_vendor_id)
                      .order_by(Contract.id.desc()))
        if not c:
            _set(db, p, status="Waiting for the selected vendor's contract (upload it or it is picked up from the thread)")
            return _blocked("no contract", "contract")
        if c.status == "legal_approved":
            _set(db, p, "closed", "Contract approved by legal, ready for GMT to proceed (no purchase made by AI)")
            return _continue("contract", "legal approved")
        if c.status in ("legal_rejected", "legal_changes_requested"):
            _set(db, p, status=f"Legal: {c.status.replace('legal_', '').replace('_', ' ')}. Upload a revised contract to continue.")
            return _blocked(c.status, "contract")
        if c.status == "analyzed":
            ap = appr.request(db, p, "contract_send", "Send analysed contract to GMT legal for approval",
                              {"contract_id": c.id}, dedupe_key=f"c{c.id}")
            _set(db, p, status="Waiting for you to approve sending the contract to legal")
            ap_id = ap.id
        elif c.status == "sent_to_legal":
            ap = appr.request(db, p, "legal_review", "Legal decision on contract", {"contract_id": c.id}, dedupe_key=f"c{c.id}")
            _set(db, p, status="With GMT legal for approval")
            ap_id = ap.id
        else:
            return _blocked(f"contract status {c.status}", "contract")
    if not _gate(ap_id):
        return _blocked("awaiting decision", "contract")
    return _continue("contract", "decision recorded")


NODES = {"requirements": requirements_node, "vendor_discovery": discovery_node, "evaluation": evaluation_node,
         "outreach": outreach_node, "monitoring": monitoring_node, "selection": selection_node, "contract": contract_node}


def _route(state: OState) -> str:
    if state.get("outcome") == "blocked":
        return END
    with session_scope() as db:
        stage = db.get(Project, state["project_id"]).stage
    return stage if stage in NODES else END


def _entry(state: OState) -> OState:
    return {"outcome": "continue", "trail": ["start"]}


def build_graph():
    g = StateGraph(OState)
    g.add_node("entry", _entry)
    for name, fn in NODES.items():
        g.add_node(name, fn)
    g.add_edge(START, "entry")
    targets = {n: n for n in NODES} | {END: END}
    g.add_conditional_edges("entry", _route, targets)
    for name in NODES:
        g.add_conditional_edges(name, _route, targets)
    return g.compile(checkpointer=get_checkpointer())


_graph = None


def graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph


def _cfg(project_id: int) -> dict:
    return {"configurable": {"thread_id": f"project-{project_id}"}, "recursion_limit": 40}


def advance(project_id: int) -> dict:
    """Run the project workflow until it needs a human or an external event. Safe to call repeatedly."""
    g = graph()
    cfg = _cfg(project_id)
    try:
        snap = g.get_state(cfg)
        if snap.next:  # paused at an interrupt -> resume; nodes re-check the DB, so a missing decision just re-blocks
            out = g.invoke(Command(resume=True), cfg)
        else:
            out = g.invoke({"project_id": project_id}, cfg)
    except Exception as exc:
        log.exception("workflow error for project %s", project_id)
        with session_scope() as db:
            audit.log(db, "system", "workflow_error", project_id, "project", project_id, error=str(exc)[:500])
        raise
    with session_scope() as db:
        p = db.get(Project, project_id)
        return {"stage": p.stage, "status": p.status, "trail": out.get("trail", [])[-6:]}


def recover_all() -> int:
    """After a restart: re-run every open project so paused/blocked workflows re-evaluate their DB state."""
    n = 0
    with session_scope() as db:
        ids = [p.id for p in db.scalars(select(Project).where(Project.stage.notin_(["closed"])))]
    for pid in ids:
        try:
            advance(pid)
            n += 1
        except Exception:  # one broken project must not stop recovery of the others
            log.exception("workflow recovery failed for project %s", pid)
    return n
