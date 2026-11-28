"""Vendor scoring & ranking. Preliminary (evidence-based) until quotations arrive, then quote-based."""
import hashlib
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..models import Project, Requirement, Vendor
from .compliance import evaluate_vendor_compliance, merged_response_data

WEIGHTS = {"technical": 0.30, "cost": 0.25, "delivery": 0.15, "reputation": 0.20, "relationship": 0.10}
_word = re.compile(r"[a-z0-9]{4,}")


def _technical(db: Session, project: Project, v: Vendor, reqs: list[Requirement], data: dict) -> tuple[float, str, list[str]]:
    corpus = " ".join([v.name, v.website, str(v.profile), " ".join(e.snippet + " " + e.title for e in v.evidence)]).lower()
    missing: list[str] = []
    tech = [r for r in reqs if r.category in ("technical", "certification")]
    if llm.available() and len(corpus) > 80:
        key = hashlib.sha1((corpus + str(data) + "|".join(r.text for r in tech)).encode()).hexdigest()
        cached = (v.score_basis or {}).get("_tech")
        if cached and cached.get("key") == key:  # evidence unchanged: do not pay for another LLM call
            return cached["score"], cached["reason"], cached["missing"]
        res = llm.complete_json(
            "You score supplier technical fit 0-100 strictly from the evidence given. If evidence is thin, score near 40-50 and say what is missing.",
            f"Requirements:\n" + "\n".join(f"- {r.text}" for r in tech[:15]) +
            f"\n\nVendor: {v.name}\nEvidence:\n{corpus[:3000]}\nQuote data: {data}\n"
            'Return {"score":number,"reason":str,"missing":[str]}')
        if isinstance(res, dict) and isinstance(res.get("score"), (int, float)):
            out = (float(max(0, min(100, res["score"]))), str(res.get("reason", "")), [str(m) for m in res.get("missing", [])])
            v.score_basis = {**(v.score_basis or {}), "_tech": {"key": key, "score": out[0], "reason": out[1], "missing": out[2]}}
            return out
    # heuristic: overlap of requirement keywords with vendor evidence
    terms = {w for r in tech for w in _word.findall(r.text.lower())}
    hits = sum(1 for t in terms if t in corpus)
    ratio = hits / len(terms) if terms else 0
    if len(corpus) < 80:
        missing.append("technical capability evidence")
    score = 35 + 55 * min(1.0, ratio * 2) if terms else 45
    reason = f"{hits}/{len(terms)} requirement keywords found in public evidence" if terms else "no technical requirements to compare"
    if data.get("certifications"):
        score = min(100, score + 5 * len(data["certifications"]))
        reason += f"; certifications offered: {', '.join(map(str, data['certifications']))}"
    return round(score, 1), reason, missing


def _reputation(v: Vendor) -> tuple[float, str, list[str]]:
    rating, count = (v.profile or {}).get("rating"), (v.profile or {}).get("rating_count") or 0
    org = (v.profile or {}).get("organization") or {}
    if rating:
        conf = min(1.0, (count or 0) / 50)
        score = (rating / 5 * 100) * (0.6 + 0.4 * conf) + 0  # few reviews pulls toward cap of 60
        return round(score, 1), f"Google rating {rating} from {count} reviews", []
    if org.get("employees") or org.get("founded"):
        return 60.0, f"Apollo: {org.get('employees', '?')} employees, founded {org.get('founded', '?')}", ["customer reviews / references"]
    if v.evidence:
        return 50.0, "Only basic web presence found", ["customer reviews / references"]
    return 40.0, "No reputation evidence", ["customer reviews / references", "track record"]


def score_vendors(db: Session, project: Project, reshortlist: bool = True) -> list[Vendor]:
    vendors = db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.status != "rejected")).all()
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id)).all()
    datas = {v.id: merged_response_data(db, v.id) for v in vendors}
    prices = [d["price"] for d in datas.values() if isinstance(d.get("price"), (int, float)) and d["price"] > 0]
    days = [d["delivery_days"] for d in datas.values() if isinstance(d.get("delivery_days"), (int, float)) and d["delivery_days"] > 0]

    for v in vendors:
        d = datas[v.id]
        missing: list[str] = []
        basis: dict = {}
        t, t_reason, t_missing = _technical(db, project, v, reqs, d)
        basis["technical"] = t_reason
        missing += t_missing
        if isinstance(d.get("price"), (int, float)) and d["price"] > 0 and prices:
            cost = 100 * min(prices) / d["price"]
            basis["cost"] = f"Quoted {d['price']:,.0f} {d.get('currency', '')} vs lowest {min(prices):,.0f}"
        else:
            cost = 50.0
            basis["cost"] = "No quotation yet (neutral score)"
            missing.append("pricing / quotation")
        if isinstance(d.get("delivery_days"), (int, float)) and d["delivery_days"] > 0 and days:
            deliv = 100 * min(days) / d["delivery_days"]
            basis["delivery"] = f"{d['delivery_days']} days vs fastest {min(days)}"
        else:
            deliv = 50.0
            basis["delivery"] = "No delivery commitment yet (neutral score)"
            missing.append("delivery timeline")
        if "warranty_months" not in d and v.status in ("responded",):
            missing.append("warranty terms")
        if "certifications" not in d and v.status in ("responded",):
            missing.append("certifications")
        rep, rep_reason, rep_missing = _reputation(v)
        basis["reputation"] = rep_reason
        missing += rep_missing
        rel = 100.0 if v.previous_gmt_relationship else 40.0
        basis["relationship"] = ("Previous GMT business relationship. " + v.relationship_notes) if v.previous_gmt_relationship \
            else "No previous GMT relationship recorded"
        if not v.email and not any(c.get("email") for c in v.contacts or []):
            missing.append("contact email")

        scores = {"technical": t, "cost": round(cost, 1), "delivery": round(deliv, 1),
                  "reputation": rep, "relationship": rel}
        total = sum(scores[k] * w for k, w in WEIGHTS.items())
        comp = evaluate_vendor_compliance(db, v)
        fails = [c["text"] for c in comp.values() if c["result"] == "fail"]
        if fails:
            total = min(total, 40.0)  # non-negotiable breach caps the score; the manager still decides
            basis["compliance"] = "Fails non-negotiable(s): " + "; ".join(fails)
        unknown = [c["text"] for c in comp.values() if c["result"] == "unknown"]
        if unknown and v.status in ("responded",):
            missing.append("confirmation of: " + "; ".join(unknown[:3]))
        if "_tech" in (v.score_basis or {}):
            basis["_tech"] = v.score_basis["_tech"]
        v.scores, v.score_basis, v.total_score = scores, basis, round(total, 1)
        v.missing_info = sorted(set(missing))

    ranked = sorted(vendors, key=lambda x: -x.total_score)
    for i, v in enumerate(ranked, 1):
        v.rank = i
    if reshortlist:
        keep = min(5, len(ranked))
        threshold = (ranked[keep - 1].total_score * 0.85) if ranked else 0
        n = keep + sum(1 for v in ranked[keep:10] if v.total_score >= threshold)
        for i, v in enumerate(ranked):
            if v.status in ("candidate", "shortlisted"):
                v.status = "shortlisted" if i < n else "candidate"
    audit.log(db, "ai", "vendors_scored", project.id, "project", project.id, vendors=len(ranked), reshortlist=reshortlist)
    db.flush()
    return ranked
