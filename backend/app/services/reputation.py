"""Public reputation research for shortlisted vendors. NO model writes any of this: results are stored verbatim (title, snippet, URL) from the
search engine, and only kept when the vendor's own name appears in the result or the result is on the vendor's own domain. A vendor with
nothing relevant is recorded as "searched, nothing found", never filled in."""
import logging
import re
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..integrations import discovery
from ..models import Project, Requirement, Vendor, VendorEvidence

log = logging.getLogger(__name__)
SUFFIX = re.compile(r"\b(ltd|limited|plc|llp|inc|gmbh|co|company|uk|the|group|international)\b\.?", re.I)
QUERIES = ["{n} reviews", "{n} customer testimonials case study", "{n} complaints problems"]  # plain words: the search engine returns nothing for quoted / OR queries


def _core(name: str) -> str:
    return re.sub(r"\s+", " ", SUFFIX.sub(" ", re.sub(r"[^\w\s&.-]", " ", name))).strip().lower()


OWN_SITE_PROOF = re.compile(r"case[-_ ]?stud|testimonial|customer|reference|review|success", re.I)


def _relevant(v: Vendor, hit: dict, terms: list[str] | None = None) -> bool:
    """Keep a hit only if it is about THIS company. Rules (all must hold):
    - the vendor's own site counts only for case-study / testimonial / reference pages (a home page is not a reputation source);
    - elsewhere the vendor's name must appear in the title or snippet; a one-word name ("DMT") must also appear next to the product
      field (e.g. biogas), so an unrelated "DMT" page never matches."""
    core = _core(v.name)
    link = hit.get("link", "")
    text = f"{hit.get('title', '')} {hit.get('snippet', '')}".lower()
    dom = discovery.domain_of(v.website) if v.website else ""
    if dom and dom in discovery.domain_of(link):
        return bool(OWN_SITE_PROOF.search(link) or OWN_SITE_PROOF.search(hit.get("title", "")))
    if not core or core not in text:
        return False
    if len(core.split()) >= 2 and len(core) >= 8:
        return True
    return any(t.lower() in text for t in (terms or []))


def research_vendor(db: Session, v: Vendor, per_query: int = 6, keep: int = 6, terms: list[str] | None = None) -> dict:
    have = {e.url for e in v.evidence}
    kept, searched = [], []
    for q in QUERIES:
        query = q.format(n=_core(v.name) or v.name)
        searched.append(query)
        for hit in discovery.web_search(query, num=per_query):
            link = hit.get("link", "")
            if not link or link in have or not _relevant(v, hit, terms):
                continue
            have.add(link)
            ev = VendorEvidence(vendor_id=v.id, kind="reputation", url=link, title=hit["title"][:400], snippet=hit["snippet"][:500])
            db.add(ev)
            kept.append({"title": hit["title"], "url": link, "query": query})
            if len(kept) >= keep:
                break
        if len(kept) >= keep:
            break
    prof = dict(v.profile or {})
    prof["reputation_checked"] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "queries": searched, "kept": len(kept),
                                  "source": "DuckDuckGo web search, results stored verbatim"}
    v.profile = prof
    db.flush()
    return prof["reputation_checked"]


def research_shortlist(db: Session, project: Project) -> dict:
    """Run the public-reputation search for every shortlisted vendor (3 to 5)."""
    from .evaluation import score_vendors
    score_vendors(db, project, reshortlist=True)  # settle the 3-5 shortlist first so the research covers exactly those vendors
    vs = [v for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id)) if (v.profile or {}).get("shortlist")]
    from .vendor_quality import core_terms
    terms = core_terms(project, list(db.scalars(select(Requirement).where(Requirement.project_id == project.id))))
    out = {}
    for v in sorted(vs, key=lambda x: x.profile["shortlist"]):
        research_vendor(db, v, terms=terms)
        out[v.name] = sum(1 for e in v.evidence if e.kind == "reputation")
    audit.log(db, "ai", "reputation_researched", project.id, "project", project.id, vendors=len(vs), results=out)
    return out
