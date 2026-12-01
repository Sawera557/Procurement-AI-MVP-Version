"""Side-by-side comparison, pros/cons/risks and a recommendation. The AI recommends; only the manager selects."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import llm
from ..models import Project, Requirement, Vendor
from .compliance import merged_response_data
from .evaluation import score_vendors


LIFETIME_YEARS = 10  # default horizon for the lifetime-cost row


def build_comparison(db: Session, project: Project) -> dict:
    ranked = [v for v in score_vendors(db, project, reshortlist=False) if v.status in ("responded", "contacted", "selected")]
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id,
                                                Requirement.non_negotiable.is_(True))).all()
    rows = []
    for v in ranked:
        d = merged_response_data(db, v.id)
        fails = [c["text"] for c in v.compliance.values() if c["result"] == "fail"]
        unknown = [c["text"] for c in v.compliance.values() if c["result"] == "unknown"]
        pros, cons, risks = [], [], []
        if v.previous_gmt_relationship:
            pros.append("Existing GMT relationship")
        if v.scores.get("cost", 0) >= 90:
            pros.append("Lowest or near-lowest price")
        if v.scores.get("delivery", 0) >= 90 and d.get("delivery_days"):
            pros.append("Fastest or near-fastest delivery")
        if d.get("certifications"):
            pros.append("Certifications: " + ", ".join(map(str, d["certifications"])))
        if v.scores.get("reputation", 0) >= 70:
            pros.append("Strong reputation evidence")
        if v.scores.get("cost", 100) < 70 and d.get("price"):
            cons.append("Price well above the lowest quote")
        if v.scores.get("delivery", 100) < 70 and d.get("delivery_days"):
            cons.append("Slower delivery than the best offer")
        cons += [f"Fails non-negotiable: {t}" for t in fails]
        risks += [f"Not yet confirmed: {t}" for t in unknown]
        risks += [f"Missing: {m}" for m in v.missing_info[:4]]
        if d.get("conditions"):
            risks.append("Vendor conditions: " + "; ".join(map(str, d["conditions"])))
        rows.append({"vendor_id": v.id, "name": v.name, "rank": v.rank, "total_score": v.total_score, "scores": v.scores,
                     "status": v.status, "price": d.get("price"), "currency": d.get("currency"),
                     "delivery_days": d.get("delivery_days"), "warranty_months": d.get("warranty_months"),
                     "certifications": d.get("certifications", []), "payment_terms": d.get("payment_terms"),
                     "validity": d.get("validity"), "compliant": not fails,
                     "annual_running_cost": d.get("annual_running_cost"), "lifetime_years": d.get("lifetime_years") or LIFETIME_YEARS,
                     "lifetime_cost": (d["price"] + (d.get("lifetime_years") or LIFETIME_YEARS) * d["annual_running_cost"]) if d.get("price") and d.get("annual_running_cost") else None,
                     "verified": bool(d.get("verified_by_manager")), "diligence": v.diligence or {},
                     "gates": {r: sum(1 for c in (v.compliance or {}).values() if c["result"] == r) for r in ("pass", "fail", "unknown")}, "sources": d.get("sources") or {}, "pros": pros, "cons": cons, "risks": risks,
                     "previous_relationship": v.previous_gmt_relationship})
    eligible = [r for r in rows if r["compliant"] and r["price"]]
    top = max(eligible, key=lambda r: r["total_score"], default=None)
    rec = {"vendor_id": top["vendor_id"] if top else None,
           "summary": (f"{top['name']} currently scores highest ({top['total_score']}) among vendors that meet all "
                       "confirmed non-negotiables. This is a recommendation only, the selection is yours.")
           if top else "No quoted vendor currently meets every non-negotiable. Consider negotiation or widening the vendor pool."}
    if top and llm.available():
        txt = llm.complete("You are a procurement analyst. Be concise and balanced; never decide for the manager.",
                           f"Write a 4-sentence recommendation summary from this comparison (JSON): {rows}\n"
                           f"Highlight the top choice {top['name']}, the runner-up, and key risks.", 500, tier="strong")
        if txt:
            rec["summary"] = txt.strip()
    return {"non_negotiables": [r.text for r in reqs], "vendors": rows, "recommendation": rec}
