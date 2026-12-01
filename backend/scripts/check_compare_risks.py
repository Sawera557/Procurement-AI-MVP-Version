"""What a supplier's 'risks / open items' look like in Compare for a given set of non-negotiables.

    python scripts/check_compare_risks.py <db-file> <project-id-with-requirements>

Copies that project's requirements twice (every 'must' ticked, then only the suggested gates), adds the same three quoted suppliers to
each, and prints the risk lists side by side. Works on a throwaway database file you point it at; it only adds rows."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
db_file, src_id = Path(sys.argv[1]).resolve(), int(sys.argv[2])
os.environ.update({"PROCURE_DATABASE_URL": f"sqlite:///{db_file.as_posix()}", "ENABLE_SCHEDULER": "false", "STORAGE_BACKEND": "local"})

from app import llm  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.models import Project, Requirement, Vendor, VendorResponse  # noqa: E402
from app.services import req_defaults, selection  # noqa: E402
from app.services.evaluation import score_vendors  # noqa: E402

llm.available = lambda: False  # no model call for the recommendation text: this is only about the risk lists
QUOTES = [("Alpine Gas Upgrading GmbH (demo)", {"price": 5400000, "currency": "EUR", "delivery_days": 420, "warranty_months": 24, "certifications": ["EN 16723-1", "ATEX"]}),
          ("Nordic Biogas Systems AB (demo)", {"price": 4950000, "currency": "EUR", "delivery_days": 480, "warranty_months": 24})]


def scenario(name: str, pick) -> dict:
    with session_scope() as db:
        src = db.get(Project, src_id)
        p = Project(name=f"{name} (risk check)")
        db.add(p)
        db.flush()
        for r in db.query(Requirement).filter_by(project_id=src_id):
            c = Requirement(project_id=p.id)
            for col in Requirement.__table__.columns:
                if col.key not in ("id", "project_id"):
                    setattr(c, col.key, getattr(r, col.key))
            c.non_negotiable, c.confirmed = bool(pick(r)), True
            db.add(c)
        for vname, data in QUOTES:
            v = Vendor(project_id=p.id, name=vname, email="x@example.test", status="responded")
            db.add(v)
            db.flush()
            db.add(VendorResponse(project_id=p.id, vendor_id=v.id, extracted=data, missing=[]))
        db.flush()
        score_vendors(db, p, reshortlist=False)
        comp = selection.build_comparison(db, p)
        out = {"gates": sum(1 for r in db.query(Requirement).filter_by(project_id=p.id) if r.non_negotiable), "vendors": {}}
        for v in comp["vendors"]:
            out["vendors"][v["name"]] = {"risks": v["risks"], "cons": v["cons"], "score": v["total_score"], "compliant": v["compliant"]}
        return out


for label, pick in (("every must ticked", lambda r: r.mandatory), ("suggested gates only", lambda r: req_defaults.for_requirement(r)["suggested"])):
    res = scenario(label, pick)
    print(f"\n=== {label}: {res['gates']} non-negotiables ===")
    for name, v in res["vendors"].items():
        unconf = [x for x in v["risks"] if x.startswith("Not yet confirmed")]
        print(f"{name}: score {v['score']}, {len(v['risks'])} risk lines ({len(unconf)} 'not yet confirmed')")
        for x in v["cons"]:
            print("   CON:", x[:130])
        for x in v["risks"][:3]:
            print("   -", x[:110])
