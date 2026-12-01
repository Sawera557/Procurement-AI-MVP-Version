"""Split one big specification into lots. Each lot becomes its own purchase (own suppliers, RFQ, quotes, contract) inside a package,
so the proven single-purchase workflow is reused unchanged. The AI only proposes; the manager confirms before anything is created."""
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..models import Project, Requirement

log = logging.getLogger(__name__)
SHARED = ("commercial", "budget", "delivery", "warranty")  # apply to every lot unless the manager says otherwise
_COPY_SKIP = {"id", "project_id"}


def propose_lots(db: Session, project: Project) -> dict:
    """{lots:[{name, requirement_ids}], shared_ids:[...], method}. Empty lots when there is nothing to split or no AI is available."""
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id).order_by(Requirement.id)).all()
    shared = [r.id for r in reqs if r.category in SHARED]
    specific = [r for r in reqs if r.category not in SHARED]
    if len(specific) < 4:
        return {"lots": [], "shared_ids": shared, "method": "none", "note": "Too few technical requirements to split into lots."}
    if not llm.available():
        return {"lots": [], "shared_ids": shared, "method": "none",
                "note": "Splitting needs an AI key. You can still add lots yourself with 'Add a lot'."}
    res = llm.complete_json(
        "You are a procurement engineer. Group the requirements of ONE project specification into separate purchasable LOTS: packages of equipment "
        "or services that would normally be bought from a different supplier (for example a gas upgrading unit, a compressor station, "
        "a metering skid, electrical works, operations and maintenance). Use only the numbered requirements given; every requirement goes "
        "into exactly one lot. Prefer 2 to 6 lots. If the specification is really a single purchase, return one lot.",
        "Requirements:\n" + "\n".join(f"{r.id}: [{r.category}] {r.text[:200]}" for r in specific) +
        '\n\nReturn {"lots":[{"name":str (short),"requirement_ids":[int]}]}', tier="strong")
    valid = {r.id for r in specific}
    seen: set[int] = set()
    lots = []
    for lot in (res or {}).get("lots", []) if isinstance(res, dict) else []:
        ids = [i for i in lot.get("requirement_ids", []) if isinstance(i, int) and i in valid and i not in seen]
        name = str(lot.get("name") or "").strip()[:120]
        if ids and len(name) >= 2:
            lots.append({"name": name, "requirement_ids": ids})
            seen.update(ids)
    leftover = sorted(valid - seen)
    if lots and leftover:  # anything the model skipped goes to the closest-sized lot rather than being lost
        max(lots, key=lambda l: len(l["requirement_ids"]))["requirement_ids"] += leftover
    return {"lots": lots, "shared_ids": shared, "method": "llm" if lots else "none",
            "note": "" if lots else "The AI could not find a clear split. You can add lots yourself with 'Add a lot'."}


def create_lots(db: Session, project: Project, lots: list[dict], share_ids: list[int]) -> list[Project]:
    """Create one purchase per confirmed lot in the same package; requirements are copied (unconfirmed, so each lot is reviewed)."""
    package = (project.package or project.name).strip()[:120]
    all_reqs = {r.id: r for r in db.scalars(select(Requirement).where(Requirement.project_id == project.id))}
    created = []
    for lot in lots:
        p = Project(name=f"{lot['name']}"[:200], package=package, manager_email=project.manager_email, description=f"Lot of {project.name}",
                    score_weights=dict(project.score_weights or {}))
        db.add(p)
        db.flush()
        for rid in list(dict.fromkeys(list(lot.get("requirement_ids", [])) + list(share_ids))):
            r = all_reqs.get(rid)
            if r is None:
                continue
            clone = Requirement(project_id=p.id)
            for c in Requirement.__table__.columns:
                if c.key not in _COPY_SKIP:
                    setattr(clone, c.key, getattr(r, c.key))
            clone.confirmed = False
            db.add(clone)
        audit.log(db, "manager", "lot_created", p.id, "project", p.id, package=package, parent=project.id)
        created.append(p)
    project.package = package
    audit.log(db, "manager", "package_split", project.id, "project", project.id, lots=[l["name"] for l in lots])
    return created
