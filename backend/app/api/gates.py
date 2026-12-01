from __future__ import annotations

from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import audit
from ..db import get_db
from ..models import Vendor
from ..services import evaluation, gates
from .common import _own, get_project, router


# =============================================================== compliance questionnaire
class GateAnswer(BaseModel):
    answer: str = Field(pattern="^(yes|no|clear)$")  # clear = remove the earlier answer
    value: str = Field(default="", max_length=200)


class GatesIn(BaseModel):
    answers: dict[int, GateAnswer] = Field(min_length=1, max_length=200)


def _summary(rows: list[dict]) -> dict:
    n = lambda r: sum(1 for x in rows if x["result"] == r)
    return {"total": len(rows), "pass": n("pass"), "fail": n("fail"), "unknown": n("unknown")}


@router.get("/projects/{pid}/vendors/{vid}/gates")
def vendor_gates(pid: int, vid: int, db: Session = Depends(get_db)):
    """One supplier's checklist of non-negotiable requirements: what it answered, what the manager confirmed, and what is still open."""
    p = get_project(db, pid)
    v = _own(db, Vendor, vid, pid)
    rows = gates.state(db, p, v)
    return {"vendor": v.name, "gates": rows, "summary": _summary(rows)}


@router.put("/projects/{pid}/vendors/{vid}/gates")
def confirm_gates(pid: int, vid: int, body: GatesIn, db: Session = Depends(get_db)):
    """The manager confirms (yes), rejects (no) or clears a gate for this supplier, for example after a call or from an attached data sheet."""
    p = get_project(db, pid)
    v = _own(db, Vendor, vid, pid)
    valid = {r.id for r in gates.gate_requirements(db, p)} | {g["id"] for g in gates.state(db, p, v)}
    unknown = [i for i in body.answers if i not in valid]
    if unknown:
        raise HTTPException(400, "These are not non-negotiable requirements of this purchase: " + ", ".join(map(str, unknown)))
    answers = {str(i): {"answer": a.answer, "value": a.value.strip(), "evidence": "", "source": "manager"} for i, a in body.answers.items()}
    gates.record(db, p, v, answers, by="manager")
    if v.status in ("candidate", "shortlisted", "contacted"):
        v.status = "responded"
    audit.log(db, "manager", "gates_recorded", pid, "vendor", vid, answers={k: a["answer"] for k, a in answers.items()})
    db.flush()
    evaluation.score_vendors(db, p, reshortlist=False)
    db.commit()
    rows = gates.state(db, p, v)
    return {"vendor": v.name, "gates": rows, "summary": _summary(rows)}


@router.post("/projects/{pid}/questionnaire")
def ask_suppliers(pid: int, db: Session = Depends(get_db)):
    """Draft a request to every supplier that has replied but not answered all the compliance requirements. Needs the manager's approval to send."""
    p = get_project(db, pid)
    n = gates.draft_questionnaires(db, p)
    db.commit()
    return {"drafted": n}
