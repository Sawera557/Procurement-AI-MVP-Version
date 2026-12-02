from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# Workflow stages, in order.
STAGES = [
    "requirements",      # upload docs, extract, confirm non-negotiables / NDA / sharing
    "vendor_discovery",  # upload list or discover
    "evaluation",        # rank 5-10
    "outreach",          # email setup, drafts, approval, send
    "monitoring",        # workers collect / evaluate / negotiate
    "selection",         # comparison + manager choice
    "contract",          # meetings, contract analysis, legal
    "closed",
]


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    manager_email: Mapped[str] = mapped_column(String(200), default="")
    stage: Mapped[str] = mapped_column(String(40), default="requirements")
    status: Mapped[str] = mapped_column(String(200), default="Waiting for technical documents")
    # Manager-confirmed settings
    nda_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # None = not answered yet
    nda_signed: Mapped[bool] = mapped_column(Boolean, default=False)
    shareable: Mapped[dict] = mapped_column(JSON, default=dict)  # what may be shared with vendors
    requirements_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    vendor_source: Mapped[str | None] = mapped_column(String(20), nullable=True)  # upload|discover
    # Outreach setup
    gmail_connected: Mapped[bool] = mapped_column(Boolean, default=False)
    gmail_address: Mapped[str] = mapped_column(String(200), default="")
    email_template: Mapped[str] = mapped_column(Text, default="")
    signature: Mapped[str] = mapped_column(Text, default="")
    # Negotiation boundaries (explicitly approved by the manager)
    negotiation_bounds: Mapped[dict] = mapped_column(JSON, default=dict)
    rfq_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # when quotations are due
    package: Mapped[str] = mapped_column(String(120), default="")  # groups the lots of one big purchase
    score_weights: Mapped[dict] = mapped_column(JSON, default=dict)  # per-purchase priorities; empty = defaults
    # Legal gate (Procurement Act 2023)
    legal_act_status: Mapped[str] = mapped_column(String(20), default="unconfirmed")  # unconfirmed|applies|not_applicable
    legal_act_notes: Mapped[str] = mapped_column(Text, default="")
    selected_vendor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    final_status: Mapped[str] = mapped_column(String(300), default="")
    # Outreach preconditions the manager must explicitly settle (None / False = not yet)
    budget_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    competing_quotes_configured: Mapped[bool] = mapped_column(Boolean, default=False)
    competing_quotes_allowed: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(30), default="technical")  # technical|vendor_list|contract|template|quote|other
    source: Mapped[str] = mapped_column(String(30), default="upload")  # upload|google_sheet|email
    vendor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    path: Mapped[str] = mapped_column(String(500), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    confidential: Mapped[bool] = mapped_column(Boolean, default=True)
    approved_for_sharing: Mapped[bool] = mapped_column(Boolean, default=False)
    drive_file_id: Mapped[str] = mapped_column(String(200), default="")
    drive_link: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DocChunk(Base):
    __tablename__ = "doc_chunks"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    idx: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list | None] = mapped_column(JSON, nullable=True)  # optional; pgvector upgrade path


class Requirement(Base):
    __tablename__ = "requirements"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    # technical|budget|delivery|warranty|certification|commercial|other
    category: Mapped[str] = mapped_column(String(40), default="technical")
    text: Mapped[str] = mapped_column(Text)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)  # AI's suggestion
    non_negotiable: Mapped[bool] = mapped_column(Boolean, default=False)  # manager-confirmed
    # {"field": "delivery_days", "op": "max", "value": 60} | {"field": "certifications", "op": "includes", "value": [...]}
    constraint: Mapped[dict] = mapped_column(JSON, default=dict)
    source_document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source_excerpt: Mapped[str] = mapped_column(Text, default="")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    # Structured, labelled form of the requirement (see services/req_normalize.py)
    label: Mapped[str] = mapped_column(String(120), default="")
    value: Mapped[str] = mapped_column(String(200), default="")
    unit: Mapped[str] = mapped_column(String(40), default="")
    operator: Mapped[str] = mapped_column(String(4), default="")  # >= | <= | = | ""
    priority: Mapped[str] = mapped_column(String(12), default="info")  # mandatory|preferred|info
    normalized: Mapped[dict] = mapped_column(JSON, default=dict)
    issues: Mapped[list] = mapped_column(JSON, default=list)  # what is unclear / invalid about this requirement


class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str] = mapped_column(String(300))
    website: Mapped[str] = mapped_column(String(300), default="")
    email: Mapped[str] = mapped_column(String(200), default="")
    phone: Mapped[str] = mapped_column(String(80), default="")
    address: Mapped[str] = mapped_column(String(400), default="")
    source: Mapped[str] = mapped_column(String(30), default="upload")  # upload|google_search|google_maps|manual
    previous_gmt_relationship: Mapped[bool] = mapped_column(Boolean, default=False)
    relationship_notes: Mapped[str] = mapped_column(Text, default="")
    contacts: Mapped[list] = mapped_column(JSON, default=list)
    profile: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="candidate")  # candidate|shortlisted|contacted|responded|selected|rejected
    scores: Mapped[dict] = mapped_column(JSON, default=dict)
    score_basis: Mapped[dict] = mapped_column(JSON, default=dict)
    total_score: Mapped[float] = mapped_column(Float, default=0.0)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    missing_info: Mapped[list] = mapped_column(JSON, default=list)
    compliance: Mapped[dict] = mapped_column(JSON, default=dict)
    # Identity & qualification (see services/vendor_quality.py)
    legal_name: Mapped[str] = mapped_column(String(300), default="")
    country: Mapped[str] = mapped_column(String(80), default="")
    company_type: Mapped[str] = mapped_column(String(40), default="")  # manufacturer|distributor|service|directory|unknown
    qualification: Mapped[dict] = mapped_column(JSON, default=dict)  # {status, score, reasons[], matched[]}
    diligence: Mapped[dict] = mapped_column(JSON, default=dict)  # {status: ok|review|blocked, checks[]}; see services/diligence.py
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    evidence: Mapped[list["VendorEvidence"]] = relationship(cascade="all, delete-orphan", lazy="selectin")


class VendorEvidence(Base):
    __tablename__ = "vendor_evidence"
    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"), index=True)
    kind: Mapped[str] = mapped_column(String(30), default="web")  # web|maps|apollo|upload|email
    url: Mapped[str] = mapped_column(String(600), default="")
    title: Mapped[str] = mapped_column(String(400), default="")
    snippet: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class OutreachEmail(Base):
    __tablename__ = "outreach_emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20), default="outreach")  # outreach|followup|negotiation|meeting
    to_email: Mapped[str] = mapped_column(String(200), default="")
    subject: Mapped[str] = mapped_column(String(300), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    doc_ids: Mapped[list] = mapped_column(JSON, default=list)  # approved docs shared through restricted Drive links
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft|approved|sent|failed|rejected
    approval_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    thread_id: Mapped[str] = mapped_column(String(200), default="")
    message_id: Mapped[str] = mapped_column(String(200), default="")
    reply_to_thread: Mapped[str] = mapped_column(String(200), default="")
    round: Mapped[int] = mapped_column(Integer, default=0)
    simulated: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class EmailMessage(Base):
    """Messages on approved vendor threads only."""
    __tablename__ = "email_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    vendor_id: Mapped[int] = mapped_column(Integer, index=True)
    thread_id: Mapped[str] = mapped_column(String(200), index=True)
    message_id: Mapped[str] = mapped_column(String(200), index=True)
    direction: Mapped[str] = mapped_column(String(10))  # in|out
    sender: Mapped[str] = mapped_column(String(300), default="")
    subject: Mapped[str] = mapped_column(String(400), default="")
    body: Mapped[str] = mapped_column(Text, default="")
    attachments: Mapped[list] = mapped_column(JSON, default=list)
    processed: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class VendorResponse(Base):
    __tablename__ = "vendor_responses"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    vendor_id: Mapped[int] = mapped_column(Integer, index=True)
    message_id: Mapped[str] = mapped_column(String(200), default="")
    # price, currency, delivery_days, warranty_months, certifications[], payment_terms, validity, specifications{}, notes
    extracted: Mapped[dict] = mapped_column(JSON, default=dict)
    missing: Mapped[list] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Approval(Base):
    __tablename__ = "approvals"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    # requirements_confirmation|vendor_source|outreach_batch|negotiation|escalation|vendor_selection|meeting|contract_send|legal_review
    type: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300), default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|approved|rejected
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    decision_data: Mapped[dict] = mapped_column(JSON, default=dict)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Contract(Base):
    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("projects.id"), index=True)
    vendor_id: Mapped[int] = mapped_column(Integer)
    document_id: Mapped[int] = mapped_column(Integer)
    analysis: Mapped[dict] = mapped_column(JSON, default=dict)  # summary, discrepancies[], legal_risks[]
    status: Mapped[str] = mapped_column(String(30), default="received")
    # received|analyzed|sent_to_legal|legal_approved|legal_rejected|legal_changes_requested
    legal_decision_by: Mapped[str] = mapped_column(String(200), default="")
    legal_comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True)
    channel: Mapped[str] = mapped_column(String(20), default="web")  # web|agentmail
    role: Mapped[str] = mapped_column(String(20))  # manager|assistant
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    actor: Mapped[str] = mapped_column(String(100))  # manager|ai|worker:<name>|legal|system
    action: Mapped[str] = mapped_column(String(100))
    entity: Mapped[str] = mapped_column(String(50), default="")
    entity_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WorkerRun(Base):
    __tablename__ = "worker_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    worker: Mapped[str] = mapped_column(String(50))
    status: Mapped[str] = mapped_column(String(20), default="running")  # running|ok|error
    summary: Mapped[dict] = mapped_column(JSON, default=dict)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProjectMatonKey(Base):
    """The client's own Maton key for ONE project's Gmail (encrypted). Never returned by the API."""
    __tablename__ = "project_maton_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(Integer, unique=True, index=True)
    key_enc: Mapped[str] = mapped_column(Text, default="")
    connection_id: Mapped[str] = mapped_column(String(200), default="")
    last4: Mapped[str] = mapped_column(String(8), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ManagerEmail(Base):
    """A manager mailbox (any address in the world) that proved ownership by returning a code sent through AgentMail.
    Only verified addresses may be written to by AgentMail or give commands to the AI."""
    __tablename__ = "manager_emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    code_hash: Mapped[str] = mapped_column(String(100), default="")
    code_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    sent_log: Mapped[list] = mapped_column(JSON, default=list)  # ISO timestamps of codes sent (rate limit)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProcessedMarker(Base):
    """Idempotency marker, e.g. AgentMail message ids already handled."""
    __tablename__ = "processed_markers"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(300), unique=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApprovedSupplier(Base):
    """GMT's own approved-vendor list. A supplier on it is flagged and scored as a known relationship."""
    __tablename__ = "approved_suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    domain: Mapped[str] = mapped_column(String(200), default="", index=True)
    email: Mapped[str] = mapped_column(String(200), default="")
    categories: Mapped[str] = mapped_column(String(300), default="")
    notes: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
