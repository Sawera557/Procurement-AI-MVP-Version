from __future__ import annotations

import csv
import io

from fastapi import Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import ApprovedSupplier
from ..services.diligence import domain_of
from .common import router, row


# =============================================================== GMT approved supplier list
class ApprovedIn(BaseModel):
    name: str = Field(min_length=2, max_length=300)
    website: str = ""
    email: str = ""
    categories: str = ""
    notes: str = ""


def _add(db: Session, name: str, website: str = "", email: str = "", categories: str = "", notes: str = "") -> bool:
    """False if it is already on the list (same domain or same name)."""
    dom = domain_of(website) or domain_of(email)
    for a in db.scalars(select(ApprovedSupplier)):
        if a.name.strip().lower() == name.strip().lower() or (dom and a.domain == dom):
            return False
    db.add(ApprovedSupplier(name=name.strip(), domain=dom, email=email.strip(), categories=categories.strip(), notes=notes.strip()))
    return True


@router.get("/approved-suppliers")
def list_approved(db: Session = Depends(get_db)):
    return [row(a) for a in db.scalars(select(ApprovedSupplier).order_by(ApprovedSupplier.name))]


@router.post("/approved-suppliers")
def add_approved(body: ApprovedIn, db: Session = Depends(get_db)):
    if not _add(db, body.name, body.website, body.email, body.categories, body.notes):
        raise HTTPException(409, "Already on the approved list")
    audit.log(db, "manager", "approved_supplier_added", None, "approved_supplier", None, name=body.name)
    db.commit()
    return list_approved(db)


@router.post("/approved-suppliers/import")
async def import_approved(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """CSV with a header row. Recognised columns: name/company, website/url, email, categories, notes."""
    text = (await file.read()).decode("utf-8-sig", "replace")
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise HTTPException(400, "The file has no rows. Use a CSV with a header like: name,website,email")
    added = skipped = 0
    for r in rows:
        low = {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}
        name = low.get("name") or low.get("company") or low.get("supplier") or ""
        if len(name) < 2:
            skipped += 1
            continue
        if _add(db, name, low.get("website") or low.get("url") or "", low.get("email") or "", low.get("categories") or low.get("category") or "", low.get("notes") or ""):
            added += 1
        else:
            skipped += 1
    audit.log(db, "manager", "approved_suppliers_imported", None, "approved_supplier", None, added=added, skipped=skipped)
    db.commit()
    return {"added": added, "skipped": skipped, "total": len(list_approved(db))}


@router.delete("/approved-suppliers/{aid}")
def delete_approved(aid: int, db: Session = Depends(get_db)):
    a = db.get(ApprovedSupplier, aid)
    if not a:
        raise HTTPException(404, "Not on the list")
    db.delete(a)
    audit.log(db, "manager", "approved_supplier_removed", None, "approved_supplier", aid, name=a.name)
    db.commit()
    return {"deleted": aid}
