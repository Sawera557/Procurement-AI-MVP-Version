"""Vendor list import, discovery (Google Search / Maps) and Apollo enrichment, with evidence storage."""
import csv
import io
import re
from difflib import SequenceMatcher

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from .. import audit, llm
from ..integrations import companies_house, discovery, find_tender, reevol
from ..models import Document, Project, Requirement, Vendor, VendorEvidence
from . import vendor_quality as vq

HEADER_MAP = {
    "name": ["name", "vendor", "vendor name", "company", "company name", "supplier", "supplier name"],
    "website": ["website", "url", "web", "domain", "site"],
    "email": ["email", "e-mail", "contact email", "email address"],
    "phone": ["phone", "telephone", "tel", "mobile", "contact number"],
    "address": ["address", "location", "city", "country"],
    "previous": ["previous", "previous gmt relationship", "existing", "relationship", "past vendor", "worked with gmt",
                 "previous business", "existing vendor"],
    "notes": ["notes", "comment", "comments", "remarks", "relationship notes"],
}
LISTICLE = re.compile(r"^\s*(top\s+)?\d+\+?\s|\b(best|top)\b.{0,25}\b(manufacturers|suppliers|companies|brands)\b|\b(directory|list of|market (size|report))\b|\b(manufacturers|suppliers|distributors) in\b", re.I)
DENY_DOMAINS = {"company-information.service.gov.uk", "opencorporates.com", "endole.co.uk", "companycheck.co.uk", "dnb.com", "zoominfo.com", "metoree.com", "worldmanufactures.com", "expertmarketresearch.com", "ypages.pk", "yellowpages.com", "yelp.com", "mordorintelligence.com", "grandviewresearch.com", "marketsandmarkets.com", "directindustry.com", "alibaba.com", "indiamart.com", "thomasnet.com", "made-in-china.com", "ebay.com", "reddit.com", "quora.com", "globalspec.com", "pinterest.com", "wikipedia.org", "youtube.com", "facebook.com", "linkedin.com", "twitter.com", "x.com", "amazon.com",
                "reddit.com", "quora.com", "instagram.com", "pinterest.com", "indeed.com", "glassdoor.com"}
TRUE = {"yes", "y", "true", "1", "x", "existing", "previous", "✓"}


def _col(header: list[str], key: str) -> int | None:
    h = [c.strip().lower() for c in header]
    for alias in HEADER_MAP[key]:
        if alias in h:
            return h.index(alias)
    return None


def _rows(text: str) -> list[list[str]]:
    lines = [l for l in text.splitlines() if l.strip() and not l.startswith("## Sheet")]
    if not lines:
        return []
    delim = "\t" if lines[0].count("\t") >= lines[0].count(",") and "\t" in lines[0] else ","
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)]


def _exists(db: Session, project_id: int, name: str, website: str, email: str) -> Vendor | None:
    dom = discovery.domain_of(website)
    for v in db.scalars(select(Vendor).where(Vendor.project_id == project_id)):
        if v.name.strip().lower() == name.strip().lower():
            return v
        if dom and discovery.domain_of(v.website) == dom:
            return v
        if email and v.email.lower() == email.lower():
            return v
    return None


def import_vendor_list(db: Session, project: Project, doc: Document) -> dict:
    rows = _rows(doc.text)
    if len(rows) < 2:
        return {"added": 0, "skipped": 0, "error": "No rows found, expected a header row plus vendors."}
    header = rows[0]
    idx = {k: _col(header, k) for k in HEADER_MAP}
    if idx["name"] is None:
        idx["name"] = 0  # assume first column
    added = skipped = 0
    for r in rows[1:]:
        def g(k):
            i = idx.get(k)
            return r[i].strip() if i is not None and i < len(r) else ""

        name = g("name")
        if not name:
            continue
        website, email = g("website"), g("email")
        if _exists(db, project.id, name, website, email):
            skipped += 1
            continue
        v = Vendor(project_id=project.id, name=name, website=website, email=email, phone=g("phone"),
                   address=g("address"), source="upload", relationship_notes=g("notes"),
                   previous_gmt_relationship=g("previous").lower() in TRUE)
        db.add(v)
        db.flush()
        db.add(VendorEvidence(vendor_id=v.id, kind="upload", title=f"Uploaded vendor list: {doc.filename}",
                              snippet=" | ".join(x for x in r if x)[:500]))
        added += 1
    audit.log(db, "manager", "vendor_list_imported", project.id, "document", doc.id, added=added, skipped=skipped)
    return {"added": added, "skipped": skipped}


def add_vendor(db: Session, project: Project, **fields) -> Vendor:
    v = Vendor(project_id=project.id, source=fields.pop("source", "manual"), **fields)
    db.add(v)
    db.flush()
    audit.log(db, "manager", "vendor_added", project.id, "vendor", v.id, name=v.name)
    return v


def _scope(q: str, region: str) -> str:
    """Region wording for a search query: UK only (default), Europe, or worldwide (no suffix)."""
    if region == "uk":
        return _uk(q)
    if region == "europe":
        return q if re.search(r"\b(europe|european|eu)\b", q, re.I) else q + " Europe"
    return q


def _queries(db: Session, project: Project, region: str = "uk") -> list[str]:
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id,
                                                Requirement.category == "technical")).all()
    summary = "; ".join(r.text for r in reqs[:8]) or project.description or project.name
    if llm.available():
        res = llm.complete_json("You help procurement find suppliers.",
                                f"Project: {project.name}\nRequirements: {summary[:1500]}\n"
                                'Return {"queries":[3 concise supplier-search queries, no internal budget info]}')
        if isinstance(res, dict) and res.get("queries"):
            return [_scope(str(q), region) for q in res["queries"]][:3]
    return [_scope(f"{project.name} supplier", region), _scope(f"{project.name} manufacturer distributor", region)]


def _uk(q: str) -> str:
    return q if re.search(r"\b(uk|united kingdom|britain)\b", q, re.I) else q + " UK"


def discover_vendors(db: Session, project: Project, limit: int = 15, region: str = "uk") -> dict:
    """Google Search + Maps discovery, then Apollo enrichment. region: uk (default) | europe | global. Returns counters and any warnings."""
    region = region if region in ("uk", "europe", "global") else "uk"
    warnings = [] if region == "uk" else [f"Region '{region}': suppliers outside the UK are included; Companies House checks only apply to UK companies."]
    if not discovery.search_configured():
        warnings.append("Google Search not configured, used keyless DuckDuckGo web search instead.")
    if not discovery.maps_configured():
        warnings.append("Google Maps not configured, used keyless OpenStreetMap places instead.")
    if not discovery.apollo_configured():
        warnings.append("Apollo not configured, contacts come only from public emails on vendor websites.")
    added = 0
    for q in _queries(db, project, region):
        for p in (discovery.google_maps(q, 8) if region == "uk" else []):  # OpenStreetMap place search is UK-tuned
            if added >= limit or not p["name"] or _exists(db, project.id, p["name"], p["website"], ""):
                continue
            v = Vendor(project_id=project.id, name=p["name"], website=p["website"], phone=p["phone"],
                       address=p["address"], source="google_maps" if discovery.maps_configured() else "openstreetmap",
                       profile={"rating": p["rating"], "rating_count": p["rating_count"]})
            db.add(v)
            db.flush()
            db.add(VendorEvidence(vendor_id=v.id, kind="maps", url=p["url"], title=p["name"],
                                  snippet=f"Rating {p['rating']} ({p['rating_count']} reviews); {p['address']}"))
            added += 1
            db.commit()
        for hit in discovery.google_search(q, 8, region):
            dom = discovery.domain_of(hit["link"])
            if added >= limit or not dom or (region == "uk" and not discovery.uk_domain(dom)) or any(dom.endswith(d) for d in DENY_DOMAINS):
                continue
            if LISTICLE.search(hit["title"]):  # "Top 10 ..." / directories are not vendors
                continue
            name, _ = vq.pick_company_name(hit["title"], dom)  # a page title is not a company name (DESMI, not "ESLHT Series Pump")
            if _exists(db, project.id, name, hit["link"], ""):
                continue
            v = Vendor(project_id=project.id, name=name, website=f"https://{dom}", source="google_search" if discovery.search_configured() else "web_search",
                       profile={"listing_title": hit["title"]}, country=vq.infer_country("", dom))
            db.add(v)
            db.flush()
            db.add(VendorEvidence(vendor_id=v.id, kind="web", url=hit["link"], title=hit["title"], snippet=hit["snippet"]))
            added += 1
            db.commit()
    added += _from_reevol(db, project, max(0, limit + 8 - added), warnings)
    if region == "uk":  # Find a Tender is the UK public-contract register
        added += _from_tenders(db, project, max(0, limit + 8 - added), warnings)
    enriched = 0
    for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.source != "upload")):
        if enrich_vendor(db, v):
            enriched += 1
        db.commit()
    verified = 0
    if companies_house.configured():
        for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id, Vendor.source != "upload")):
            if verify_company(db, v):
                verified += 1
            db.commit()
    else:
        warnings.append("Companies House key not set, UK company checks skipped.")
    qualified = vq.qualify_all(db, project, force=True)
    rejected = len(db.scalars(select(Vendor.id).where(Vendor.project_id == project.id, Vendor.status == "rejected")).all())
    if rejected:
        warnings.append(f"{rejected} discovered company(ies) were screened out as not relevant, see their reasons in the Vendors tab.")
    audit.log(db, "ai", "vendors_discovered", project.id, "project", project.id, added=added, enriched=enriched, rejected=rejected)
    return {"added": added, "enriched": enriched, "verified": verified, "qualified": qualified, "rejected": rejected, "warnings": warnings}


def _find_site(name: str) -> str:
    """Best-effort website for a supplier known only by name (marked as unverified in the evidence)."""
    key = (re.findall(r"[a-z]{4,}", name.lower()) or [""])[0]
    for hit in discovery.web_search(f"{name} UK", 5):
        dom = discovery.domain_of(hit["link"])
        if dom and key and key in (dom + " " + hit["title"].lower()) and not any(dom.endswith(d) for d in DENY_DOMAINS):
            return f"https://{dom}"
    return ""


def _from_reevol(db: Session, project: Project, room: int, warnings: list) -> int:
    """Reevol Source supplier database, United Kingdom suppliers only (public, no key)."""
    if not get_settings().reevol_enabled or room <= 0:
        return 0
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id, Requirement.category == "technical")).all()[:3]
    brief = f"{project.name}. " + "; ".join(r.text[:120] for r in reqs)
    added = 0
    for h in reevol.uk_suppliers(brief, min(room, 10)):
        if _exists(db, project.id, h["name"], h["website"], ""):
            continue
        v = Vendor(project_id=project.id, name=h["name"], website=h["website"], address=f"{h['city']}, United Kingdom".strip(", "),
                   source="reevol", profile={"industry": h["industry"]})
        db.add(v)
        db.flush()
        db.add(VendorEvidence(vendor_id=v.id, kind="directory", url=h["url"], title=f"Reevol Source: {h['name']}", snippet=(h["why"] or h["industry"])[:300]))
        added += 1
        db.commit()
    if not added:
        warnings.append("Reevol: no UK matches for this item.")
    return added


def _from_tenders(db: Session, project: Project, room: int, warnings: list) -> int:
    """UK Find a Tender award notices: suppliers that recently won contracts for similar goods (public data, no key)."""
    if not get_settings().find_tender_enabled or room <= 0:
        return 0
    words = find_tender.stems(project.name)
    for r in db.scalars(select(Requirement).where(Requirement.project_id == project.id, Requirement.category == "technical")).all()[:3]:
        words += [w for w in find_tender.stems(r.text) if w not in words][:2]
    hits = find_tender.search_award_suppliers(words[:6], days=get_settings().find_tender_days, want=room)
    if not hits:
        warnings.append("Find a Tender: no matching recent award notices.")
        return 0
    added = 0
    for h in hits:
        if _exists(db, project.id, h["name"], h["website"], h["email"]):
            continue
        site, guessed = h["website"], False
        if not site:
            site, guessed = _find_site(h["name"]), True
        v = Vendor(project_id=project.id, name=h["name"], website=site, email=h["email"], phone=h["phone"], address=h["address"],
                   source="find_a_tender", profile={"won_contracts": 1})
        db.add(v)
        db.flush()
        val = f", value {h['currency']} {h['value']:,.0f}" if isinstance(h.get("value"), (int, float)) else ""
        db.add(VendorEvidence(vendor_id=v.id, kind="tender_award", url=find_tender.notice_url(h["notice"]), title=f"Awarded: {h['title'][:140]}",
                              snippet=f"Won by {h['name']} from {h['buyer']} on {str(h['date'])[:10]}{val}. Notice {h['notice']}."))
        if guessed and site:
            db.add(VendorEvidence(vendor_id=v.id, kind="web", url=site, title="Website found by web search", snippet="Not confirmed. Please verify before contacting."))
        added += 1
        db.commit()
    return added


def verify_company(db: Session, v: Vendor) -> bool:
    """Match the vendor to the official UK register and attach profile, directors, owners and risk flags."""
    if (v.profile or {}).get("companies_house") is not None or not companies_house.configured():
        return False
    info = companies_house.enrich(v.name)
    if info and v.source in ("web_search", "google_search", "google_maps", "openstreetmap"):
        # page titles make poor company names, so a match must also agree with the website's own domain
        dom = re.sub(r"[^a-z0-9]", "", discovery.domain_of(v.website).split(".")[0])
        reg = re.sub(r"[^a-z0-9]", "", companies_house._norm(info["name"]))
        if not dom or not reg or (dom not in reg and reg not in dom and SequenceMatcher(None, dom, reg).ratio() < 0.8):
            info = None
    prof = dict(v.profile or {})
    prof["companies_house"] = info or {}  # {} means searched, no confident match
    v.profile = prof
    if not info:
        return False
    if not v.address:
        v.address = info["address"][:400]
    v.legal_name = info["name"] or v.legal_name
    v.country = "United Kingdom"
    if not v.company_type:
        v.company_type = "unknown"
    names = ", ".join(d["name"] for d in info["directors"][:3])
    db.add(VendorEvidence(vendor_id=v.id, kind="companies_house", url=info["url"], title=f"Companies House {info['company_number']}: {info['name']}",
                          snippet=f"{info['status'].capitalize()}, incorporated {info['created'] or 'unknown'}. Directors: {names or 'none listed'}."
                                  + (f" Flags: {'; '.join(info['risk_flags'])}." if info["risk_flags"] else "")))
    return True


def enrich_vendor(db: Session, v: Vendor) -> bool:
    """Fill identity and contact gaps (name, phone, address, country, type, emails) from Apollo and the vendor's own site."""
    dom = discovery.domain_of(v.website)
    if not dom:
        return False
    changed = False
    prof = dict(v.profile or {})
    if not v.contacts or not prof.get("site_text"):
        res = discovery.apollo_enrich(dom) if not v.contacts else {"organization": {}, "contacts": []}
        site = discovery.site_profile(dom)  # one fetch serves emails, phones, address, name and the relevance text
        if site["text"]:
            prof["site_text"] = site["text"]
            if site["site_name"]:
                prof["site_name"] = site["site_name"]
            changed = True
        if res["contacts"] or res["organization"]:
            v.contacts = res["contacts"]
            prof["organization"] = res["organization"]
            if not v.email and res["contacts"]:
                v.email = next((c["email"] for c in res["contacts"] if c.get("email")), "")
            v.phone = v.phone or res["organization"].get("phone") or next((c["phone"] for c in res["contacts"] if c.get("phone")), "") or ""
            db.add(VendorEvidence(vendor_id=v.id, kind="apollo", url=res["organization"].get("linkedin") or "",
                                  title="Apollo enrichment", snippet=str(res["organization"].get("description") or "")[:500]))
            changed = True
        elif site["emails"]:  # keyless fallback: emails the vendor publishes itself
            v.contacts = [{"name": None, "title": "published on website", "email": e, "phone": None} for e in site["emails"]]
            v.email = v.email or site["emails"][0]
            db.add(VendorEvidence(vendor_id=v.id, kind="web", url=f"https://{dom}", title="Public contact email", snippet=", ".join(site["emails"])))
            changed = True
        if site["phones"] and not v.phone:
            v.phone, changed = site["phones"][0], True
        if site["address"] and not v.address:
            v.address, changed = site["address"][:400], True
    if not v.country:
        v.country = vq.infer_country(v.address, dom, v.phone)
        changed = changed or bool(v.country)
    v.profile = prof
    return changed
