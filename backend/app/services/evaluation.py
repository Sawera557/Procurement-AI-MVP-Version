"""Vendor scoring & ranking. Preliminary (evidence-based) until quotations arrive, then quote-based."""
import hashlib
import re
import statistics
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..models import Project, Requirement, Vendor
from . import diligence, vendor_quality
from .compliance import evaluate_vendor_compliance, merged_response_data, price_gbp

WEIGHTS = {"technical": 0.30, "cost": 0.25, "delivery": 0.15, "reputation": 0.20, "relationship": 0.10}
FACTORS_LABELS = {"technical": "Technical fit", "cost": "Cost", "delivery": "Delivery", "reputation": "Reputation", "relationship": "Relationship"}
PRESETS = {  # one-click priorities for the manager; each sums to 1.0
    "balanced": {"label": "Balanced", **WEIGHTS},
    "lowest_price": {"label": "Lowest price", "technical": 0.25, "cost": 0.45, "delivery": 0.10, "reputation": 0.15, "relationship": 0.05},
    "fastest_delivery": {"label": "Fastest delivery", "technical": 0.25, "cost": 0.15, "delivery": 0.40, "reputation": 0.15, "relationship": 0.05},
    "lowest_risk": {"label": "Lowest risk", "technical": 0.35, "cost": 0.10, "delivery": 0.10, "reputation": 0.30, "relationship": 0.15},
}


CERT_CAP_FLOOR = 60.0  # nothing confirmed; each confirmed certificate raises the ceiling until every one is confirmed (then there is no cap)


def certificate_cap(compliance: dict) -> tuple[float | None, int, int]:
    """(cap, open, total) for the mandatory certificates in a supplier's compliance results. The ceiling rises with every confirmed certificate:
    none confirmed = 60, half confirmed = 80, all confirmed = no cap, so a supplier that confirmed most of them is not held level with one that confirmed none.
    A requirement that names several standards counts by the share the quote lists (1 of 3 listed = a third), because listing some is better than listing none;
    it still shows as not confirmed until the supplier answers for the whole requirement."""
    certs = [c for c in compliance.values() if c.get("category") == "certification"]
    open_ = sum(1 for c in certs if c["result"] == "unknown")
    if not certs or not open_:
        return None, 0, len(certs)
    credit = sum(1.0 if c["result"] == "pass" else float(c.get("partial") or 0) if c["result"] == "unknown" else 0.0 for c in certs)
    return round(CERT_CAP_FLOOR + (100 - CERT_CAP_FLOOR) * credit / len(certs), 1), open_, len(certs)


def weights_for(project: Project) -> dict[str, float]:
    """The purchase's own priorities (normalised to sum to 1), or the defaults."""
    w = {k: float((project.score_weights or {}).get(k, 0) or 0) for k in WEIGHTS}
    total = sum(w.values())
    return {k: v / total for k, v in w.items()} if total > 0 else dict(WEIGHTS)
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


def _registry_reputation(v: Vendor) -> tuple[float, str, list[str]] | None:
    """Reputation from SOURCED facts only (Companies House record, Find a Tender awards). No model opinion, no sentiment guess:
    public review pages are counted and flagged for the manager to read, not scored."""
    ch = (v.profile or {}).get("companies_house") or {}
    if not ch or float(ch.get("match") or 0) < 0.9:
        return None
    today = datetime.now(timezone.utc).date()
    score, parts = 40.0, []
    if ch.get("status") == "active":
        score += 10
        parts.append("Companies House: active")
    else:
        return 15.0, (f"Companies House status: {ch.get('status')} (no age or accounts credit; the registry match is by name and may be "
                      "a different company: verify)"), ["trading status"]
    try:
        years = (today - datetime.strptime(ch["created"], "%Y-%m-%d").date()).days / 365.25
        score += 5 if years >= 20 else 3 if years >= 10 else 2 if years >= 3 else 0  # age is a weak signal: it must not outweigh relevance
        parts.append(f"incorporated {ch['created']} ({years:.0f} years)")
    except (KeyError, ValueError, TypeError):
        pass
    try:
        if (today - datetime.strptime(ch["last_accounts"], "%Y-%m-%d").date()).days <= 730:
            score += 3
            parts.append(f"accounts filed up to {ch['last_accounts']}")
    except (KeyError, ValueError, TypeError):
        pass
    flags = ch.get("risk_flags") or []
    if flags:
        score -= min(20, 10 * len(flags))
        parts.append("registry risk flags: " + ", ".join(map(str, flags)))
    awards = sum(1 for e in v.evidence if e.kind == "tender_award")
    if awards:
        score += min(3, awards)
        parts.append(f"{awards} public contract award(s) on record")
    pages = sum(1 for e in v.evidence if e.kind == "reputation")
    if pages:
        parts.append(f"{pages} public review/complaint page(s) found: content NOT scored, please read them")
    return round(min(60.0, max(0.0, score)), 1), "; ".join(parts), ["customer reviews / references"]


def _reputation(v: Vendor) -> tuple[float, str, list[str]]:
    rating, count = (v.profile or {}).get("rating"), (v.profile or {}).get("rating_count") or 0
    org = (v.profile or {}).get("organization") or {}
    reg = None if rating else _registry_reputation(v)
    if reg:
        return reg
    if rating:
        conf = min(1.0, (count or 0) / 50)
        score = (rating / 5 * 100) * (0.6 + 0.4 * conf) + 0  # few reviews pulls toward cap of 60
        return round(score, 1), f"Google rating {rating} from {count} reviews", []
    if org.get("employees") or org.get("founded"):
        return 60.0, f"Apollo: {org.get('employees', '?')} employees, founded {org.get('founded', '?')}", ["customer reviews / references"]
    if v.evidence:
        return 50.0, "Only basic web presence found", ["customer reviews / references"]
    return 40.0, "No reputation evidence", ["customer reviews / references", "track record"]


SHORTLIST_MIN, SHORTLIST_MAX = 3, 5


def pick_shortlist(ranked: list[Vendor]) -> dict[int, int]:
    """{vendor_id: position}. Qualified vendors that fail no non-negotiable come first (best score first); vendors that fail one are only
    used to reach the minimum of 3. Rejected / non-supplier pages are never shortlisted."""
    pool = [v for v in ranked if v.status != "rejected" and (v.qualification or {}).get("status") != "rejected"]
    clean = [v for v in pool if not any(c.get("result") == "fail" for c in (v.compliance or {}).values())
             and "security" not in (v.score_basis or {}) and (v.qualification or {}).get("score", 50) > 20]  # score 20 = registry says not active
    dirty = [v for v in pool if v not in clean]
    def key(v):  # stable: equal scores fall back to relevance evidence, then to who was already shortlisted, then id
        return (-v.total_score, -(v.qualification or {}).get("score", 0), 0 if (v.profile or {}).get("shortlist") else 1, v.id)

    chosen = sorted(clean, key=key)[:SHORTLIST_MAX]
    if len(chosen) < SHORTLIST_MIN:
        chosen += sorted(dirty, key=key)[:SHORTLIST_MIN - len(chosen)]
    return {v.id: i for i, v in enumerate(chosen, 1)}


def score_vendors(db: Session, project: Project, reshortlist: bool = True) -> list[Vendor]:
    vendor_quality.qualify_all(db, project)  # irrelevant companies (hand tools for pumps, directories) never reach the shortlist
    vendors = db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.status != "rejected")).all()
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id)).all()
    datas = {v.id: merged_response_data(db, v.id) for v in vendors}
    gbp = {vid: price_gbp(d) for vid, d in datas.items()}
    # Lifetime cost: when every quoted supplier has told us its running cost, rank on price + running cost over the horizon (like for like).
    quoted = [vid for vid, g in gbp.items() if g]
    lifetime_mode = len(quoted) >= 2 and all(isinstance(datas[vid].get("annual_running_cost"), (int, float)) for vid in quoted)
    if lifetime_mode:
        for vid in quoted:
            d = datas[vid]
            years = d.get("lifetime_years") or 10
            gbp[vid] = round(gbp[vid] * (1 + years * d["annual_running_cost"] / d["price"]), 2)
    prices = [p for p in gbp.values() if p]
    # an implausibly low quote must not set the benchmark everyone else is scored against
    med = statistics.median(prices) if len(prices) >= 3 else None
    # quotes that cannot be trusted are neither rewarded nor used as the benchmark: implausibly low prices, and replies that try to instruct the AI
    why_untrusted: dict[int, str] = {}
    for vid, p in gbp.items():
        if p and med and p < 0.5 * med:
            why_untrusted[vid] = "price is less than half the median quote (scope or unit error?)"
    for vid, d in datas.items():
        if d.get("injection_suspected"):
            why_untrusted[vid] = "the reply tried to instruct the AI"
    ref_prices = [p for vid, p in gbp.items() if p and vid not in why_untrusted] or prices
    days = [d["delivery_days"] for vid, d in datas.items() if vid not in why_untrusted and isinstance(d.get("delivery_days"), (int, float))
            and d["delivery_days"] > 0]

    for v in vendors:
        d = datas[v.id]
        missing: list[str] = []
        basis: dict = {}
        t, t_reason, t_missing = _technical(db, project, v, reqs, d)
        q = v.qualification or {}
        if not d.get("price") and v.source not in ("upload", "manual") and q.get("status") in ("qualified", "needs_review"):
            # before any quote the only evidence of fit is how closely the vendor's public pages match the product: blend that in
            rel = 40 + 0.5 * (min(100, q.get("score", 50)) - 50)
            t = round((t + rel) / 2, 1)
            t_reason += f"; public-page relevance {q.get('score')}/100 blended in (preliminary)"
        basis["technical"] = t_reason
        missing += t_missing
        if gbp.get(v.id) and v.id in why_untrusted:
            cost = 40.0
            basis["cost"] = (f"Quoted {d['price']:,.0f} {d.get('currency', '')} (~£{gbp[v.id]:,.0f}) but NOT rewarded: {why_untrusted[v.id]}. "
                             "Verify before relying on it")
            missing.append(f"verify quote: {why_untrusted[v.id]}")
        elif gbp.get(v.id) and ref_prices:
            cost = min(100.0, 100 * min(ref_prices) / gbp[v.id])
            basis["cost"] = (f"Quoted {d['price']:,.0f} {d.get('currency', '')} (~£{gbp[v.id]:,.0f}) vs lowest comparable "
                             f"£{min(ref_prices):,.0f}")
            if med and gbp[v.id] < 0.5 * med:
                missing.append("verify price: less than half the median quote (scope or unit error?)")
            if d.get("price_confidence") == "low":
                missing.append("verify price: could not confirm which figure is the total")
        elif d.get("price") and not gbp.get(v.id):
            cost = 50.0
            basis["cost"] = f"Unknown currency {d.get('currency')!r}: cannot compare"
            missing.append("price in a recognised currency")
        else:
            cost = 50.0
            basis["cost"] = "No quotation yet (neutral score)"
            missing.append("pricing / quotation")
            if v.status == "contacted":
                cost = 35.0  # asked and not answered is a risk signal, not a neutral
                basis["cost"] = "Contacted but no quotation received (penalised)"
        if v.id in why_untrusted and isinstance(d.get("delivery_days"), (int, float)):
            deliv = 50.0
            basis["delivery"] = f"Quoted {d['delivery_days']:.0f} days, neutral score: quote unverified ({why_untrusted[v.id]})"
        elif isinstance(d.get("delivery_days"), (int, float)) and d["delivery_days"] > 0 and days:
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
        approved = diligence.match_approved(db, v)
        rel = 100.0 if (v.previous_gmt_relationship or approved) else 40.0
        basis["relationship"] = ("Previous GMT business relationship. " + v.relationship_notes) if v.previous_gmt_relationship \
            else "On GMT's approved supplier list" if approved else "No previous GMT relationship recorded"
        if not v.email and not any(c.get("email") for c in v.contacts or []):
            missing.append("contact email")

        if lifetime_mode and basis.get("cost") and gbp.get(v.id):
            basis["cost"] = "Scored on lifetime cost (price plus running costs over the comparison period). " + basis["cost"]
        basis["level"] = "quoted" if d.get("price") else "preliminary"  # preliminary = public evidence only, no quotation yet
        scores = {"technical": t, "cost": round(cost, 1), "delivery": round(deliv, 1),
                  "reputation": rep, "relationship": rel}
        total = sum(scores[k] * w for k, w in weights_for(project).items())
        dd = diligence.screen(db, v, d.get("certifications"))
        v.diligence = dd
        if dd["status"] == "blocked":  # sanctions / watch-list / registry failure: never ranks well, and the manager is told why
            total = min(total, 40.0)
            basis["diligence"] = "Due diligence BLOCKED: " + "; ".join(c["detail"] for c in dd["checks"] if c["result"] == "fail")
            missing.append("due diligence: blocked, see checks")
        elif dd["status"] == "review":
            basis["diligence"] = "Due diligence needs a look: " + "; ".join(c["detail"] for c in dd["checks"] if c["result"] == "warn")
        comp = evaluate_vendor_compliance(db, v)
        fails = [c["text"] for c in comp.values() if c["result"] == "fail"]
        if fails:
            total = min(total, 40.0)  # non-negotiable breach caps the score; the manager still decides
            basis["compliance"] = "Fails non-negotiable(s): " + "; ".join(fails)
        if d.get("injection_suspected"):
            total = min(total, 40.0)
            basis["security"] = "Reply contained instructions aimed at the AI (ignored). Review this vendor manually"
            missing.append("manual review: reply tried to instruct the AI")
        cap, n_open, n_cert = certificate_cap(comp)
        if cap is not None and v.status in ("responded",) and not fails:
            total = min(total, cap)  # a supplier that has not confirmed a mandatory certificate cannot outrank one that confirmed all of theirs
            basis["certifications"] = f"{n_open} of {n_cert} mandatory certificate(s) not confirmed in the reply (score held at {cap:.0f} until they are)"
        unknown = [c["text"][:70] for c in comp.values() if c["result"] == "unknown"]
        if unknown and v.status in ("responded",):
            missing.append(f"confirmation of {len(unknown)} non-negotiable requirement{'s' if len(unknown) > 1 else ''} (listed under Not yet confirmed)"
                           if len(unknown) > 3 else "confirmation of: " + "; ".join(unknown))
        if "_tech" in (v.score_basis or {}):
            basis["_tech"] = v.score_basis["_tech"]
        v.scores, v.score_basis, v.total_score = scores, basis, round(total, 1)
        v.missing_info = sorted(set(missing))

    ranked = sorted(vendors, key=lambda x: -x.total_score)
    for i, v in enumerate(ranked, 1):
        v.rank = i
    short = pick_shortlist(ranked)  # always 3-5 vendors (fewer only if fewer qualified vendors exist)
    for v in ranked:
        prof = dict(v.profile or {})
        if v.id in short:
            prof["shortlist"] = short[v.id]
        else:
            prof.pop("shortlist", None)
        v.profile = prof
        if reshortlist and v.status in ("candidate", "shortlisted"):
            v.status = "shortlisted" if v.id in short else "candidate"
    for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.status == "rejected")):  # a rejected vendor loses a stale shortlist flag
        if (v.profile or {}).get("shortlist"):
            v.profile = {k: x for k, x in v.profile.items() if k != "shortlist"}
    audit.log(db, "ai", "vendors_scored", project.id, "project", project.id, vendors=len(ranked), reshortlist=reshortlist)
    db.flush()
    return ranked
