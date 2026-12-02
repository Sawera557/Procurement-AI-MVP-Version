from __future__ import annotations

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..integrations import google_oauth, maton
from ..models import Approval, EmailMessage, OutreachEmail, Vendor
from ..services import maton_keys
from ..services import outreach, workflow
from .common import get_project, public, router, row


# =============================================================== outreach
@router.get("/projects/{pid}/outreach/setup")
def outreach_setup(pid: int, db: Session = Depends(get_db)):
    return outreach.setup_status(db, get_project(db, pid))


class GmailIn(BaseModel):
    address: str = ""
    api_key: str = ""         # the client's own Maton key for THIS project (stored encrypted, never echoed)
    connection_id: str = ""


class GmailReuseIn(BaseModel):
    from_project_id: int
    confirm: bool = False     # the manager must explicitly agree to reuse an earlier project's Gmail


@router.post("/projects/{pid}/outreach/connect-gmail")
def connect_gmail(pid: int, body: GmailIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if body.api_key.strip():
        try:
            maton_keys.set_key(db, pid, body.api_key, body.connection_id)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    creds = maton_keys.creds(db, pid)
    try:
        prof = maton.gmail_profile(creds)
    except maton.MatonError as exc:
        db.rollback()
        raise HTTPException(400, f"Maton could not reach Gmail with that key: {exc}")
    p.gmail_address = prof.get("emailAddress") or body.address or p.gmail_address
    if not p.gmail_address:
        raise HTTPException(400, "Paste the client Maton API key (or, to record the sending address only, type the Gmail address).")
    p.gmail_connected = True
    simulated = not maton.gmail_live(creds)
    audit.log(db, "manager", "gmail_connected", pid, "project", pid, address=p.gmail_address, simulated=simulated,
              key_ends_with=maton_keys.last4(db, pid))
    db.commit()
    workflow.advance_async(pid)
    return {"address": p.gmail_address, "simulated": simulated, "key_ends_with": maton_keys.last4(db, pid)}


@router.post("/projects/{pid}/outreach/google/start")
def google_start(pid: int, request: Request, body: GmailIn | None = None, db: Session = Depends(get_db)):
    """The URL of Google's own approval page. Nothing is connected until the manager approves there."""
    p = get_project(db, pid)
    if not google_oauth.configured():
        raise HTTPException(400, "Sign in with Google is not set up on this server yet (GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET).")
    base = str(request.base_url)
    return {"url": google_oauth.auth_url(pid, base, (body.address if body else "") or p.gmail_address or "")}


@public.get("/oauth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = "", db: Session = Depends(get_db)):
    """Google sends the manager back here. The state proves which purchase started it (encrypted, expires in 15 minutes)."""
    try:
        pid = google_oauth.read_state(state)
        if error or not code:
            return RedirectResponse(f"/#/p/{pid}?gmail=cancelled")
        p = get_project(db, pid)
        token = google_oauth.exchange_code(code, str(request.base_url))
        maton_keys.set_google(db, pid, token)
        prof = maton.gmail_profile(maton_keys.creds(db, pid))
        p.gmail_address = prof.get("emailAddress") or p.gmail_address
        p.gmail_connected = True
        audit.log(db, "manager", "gmail_connected", pid, "project", pid, address=p.gmail_address, simulated=False, via="google_oauth")
        db.commit()
        workflow.advance_async(pid)
    except (google_oauth.GoogleOAuthError, maton.MatonError) as exc:
        db.rollback()
        return RedirectResponse(f"/#/p/{pid if 'pid' in locals() else ''}?gmail=error")
    return RedirectResponse(f"/#/p/{pid}?gmail=ok")


@router.get("/projects/{pid}/outreach/gmail-previous")
def gmail_previous(pid: int, db: Session = Depends(get_db)):
    """Earlier projects whose Gmail connection could be reused. The UI must ASK the manager before using one."""
    get_project(db, pid)
    return {"options": maton_keys.previous_options(db, pid)}


@router.post("/projects/{pid}/outreach/gmail-reuse")
def gmail_reuse(pid: int, body: GmailReuseIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if not body.confirm:
        raise HTTPException(400, "Ask the manager first: reuse needs their explicit confirmation.")
    try:
        res = maton_keys.reuse(db, body.from_project_id, p)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    db.commit()
    workflow.advance_async(pid)
    return {**res, "simulated": False, "key_ends_with": maton_keys.last4(db, pid)}


@router.post("/projects/{pid}/outreach/template/generate")
def gen_template(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    t = outreach.generate_template(db, p)
    db.commit()
    workflow.advance_async(pid)
    return {"template": t}


@router.post("/projects/{pid}/outreach/redraft")
def redraft(pid: int, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    for e in db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == pid, OutreachEmail.kind == "outreach",
                                                    OutreachEmail.status == "draft")):
        e.status = "rejected"
    db.flush()
    for ap in db.scalars(select(Approval).where(Approval.project_id == pid, Approval.type == "outreach_batch", Approval.status == "pending")):
        mails = db.scalars(select(OutreachEmail).where(OutreachEmail.id.in_((ap.payload or {}).get("email_ids", [])))).all()
        if mails and all(m.status == "rejected" for m in mails):  # every email it covered was replaced: it must not linger as "to approve"
            ap.status, ap.decided_by, ap.comment = "rejected", "system", "Superseded by a redraft"
    db.commit()
    workflow.advance_async(pid)
    return {"queued": True}


@router.get("/projects/{pid}/emails")
def list_emails(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    vnames = {v.id: v.name for v in db.scalars(select(Vendor).where(Vendor.project_id == pid))}
    return [{**row(e), "vendor_name": vnames.get(e.vendor_id, "")} for e in
            db.scalars(select(OutreachEmail).where(OutreachEmail.project_id == pid).order_by(OutreachEmail.id))]


class EmailPatch(BaseModel):
    subject: str | None = None
    body: str | None = None
    to_email: str | None = None


@router.patch("/emails/{eid}")
def patch_email(eid: int, body: EmailPatch, db: Session = Depends(get_db)):
    e = db.get(OutreachEmail, eid)
    if not e:
        raise HTTPException(404)
    if e.status != "draft":
        raise HTTPException(409, f"Only drafts can be edited (this one is {e.status}).")
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(e, k, v)
    e.error = ""
    audit.log(db, "manager", "email_edited", e.project_id, "email", e.id)
    db.commit()
    return row(e)


@router.get("/projects/{pid}/threads")
def thread_messages(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [row(m) for m in db.scalars(select(EmailMessage).where(EmailMessage.project_id == pid).order_by(EmailMessage.id))]
