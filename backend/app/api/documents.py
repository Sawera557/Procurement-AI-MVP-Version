from __future__ import annotations

from fastapi import Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..integrations import maton
from ..models import Document, Project
from ..services import documents as docs_svc
from ..services import workflow
from .common import _after_vendor_list, get_project, router, row


# =============================================================== documents
@router.post("/projects/{pid}/documents")
async def upload_document(pid: int, file: UploadFile = File(...), kind: str = Form("technical"), db: Session = Depends(get_db)):
    p = get_project(db, pid)
    if kind not in ("technical", "template", "other"):
        raise HTTPException(400, "kind must be technical, template or other (use the vendors/contracts endpoints for those)")
    data = await file.read()
    if len(data) > 50 * 1024 * 1024:
        raise HTTPException(413, "File too large (50MB max)")
    doc = docs_svc.store_document(db, p, file.filename or "upload", data, kind=kind)
    if kind == "template":
        p.email_template = doc.text
    db.commit()
    workflow.advance_async(pid)
    return {**row(doc, ("text",)), "chars": len(doc.text), "warning": None if doc.text.strip() else
            "No text could be extracted (scanned file? install Tesseract for OCR)."}


class SheetIn(BaseModel):
    url: str
    kind: str = "technical"  # technical | vendor_list


def _sheet_id(url: str) -> str:
    import re
    m = re.search(r"/spreadsheets/d/([a-zA-Z0-9_-]+)", url)
    if not m:
        raise HTTPException(400, "Not a Google Sheets URL")
    return m.group(1)


@router.post("/projects/{pid}/documents/google-sheet")
def import_sheet(pid: int, body: SheetIn, db: Session = Depends(get_db)):
    p = get_project(db, pid)
    try:
        rows = maton.sheets_get_rows(_sheet_id(body.url))
    except maton.MatonError as exc:
        raise HTTPException(400, str(exc))
    text = docs_svc.rows_to_text(rows)
    kind = "vendor_list" if body.kind == "vendor_list" else "technical"
    doc = docs_svc.store_document(db, p, f"Google Sheet {_sheet_id(body.url)[:8]}", text.encode(), kind=kind,
                                  source="google_sheet", text=text)
    result = None
    if kind == "vendor_list":
        result = _after_vendor_list(db, p, doc)
    db.commit()
    workflow.advance_async(pid)
    return {**row(doc, ("text",)), "import": result}


@router.get("/projects/{pid}/documents")
def list_documents(pid: int, db: Session = Depends(get_db)):
    get_project(db, pid)
    return [{**row(d, ("text",)), "chars": len(d.text)} for d in
            db.scalars(select(Document).where(Document.project_id == pid).order_by(Document.id))]


class DocPatch(BaseModel):
    approved_for_sharing: bool | None = None
    confidential: bool | None = None


@router.patch("/documents/{did}")
def patch_document(did: int, body: DocPatch, db: Session = Depends(get_db)):
    d = db.get(Document, did)
    if not d:
        raise HTTPException(404)
    p = db.get(Project, d.project_id)
    if body.approved_for_sharing is not None:
        if body.approved_for_sharing and p.nda_required is None:
            raise HTTPException(409, "Answer the NDA question first, documents can only be approved for sharing once it is known.")
        d.approved_for_sharing = body.approved_for_sharing
        audit.log(db, "manager", "document_sharing_set", p.id, "document", d.id, approved=body.approved_for_sharing)
    if body.confidential is not None:
        d.confidential = body.confidential
    db.commit()
    workflow.advance_async(p.id)
    return row(d, ("text",))
