"""Vendor identity and qualification.

Discovery returns web pages, not companies. This module turns a search hit into a company record: a real company name
(not a product title or a page headline), country, contact details and company type, and then decides whether the
company is technically relevant to what is being procured, with the reasons recorded so the manager can overrule.
"""
import re
from collections import Counter

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Project, Requirement, Vendor

LEGAL_SUFFIX = re.compile(r"\b(ltd|limited|plc|llp|inc|llc|gmbh|ag|a/s|aps|bv|b\.v\.|nv|sa|srl|spa|s\.p\.a|pty|corp|corporation|oy|ab)\b\.?", re.I)
PRODUCT_WORDS = re.compile(
    r"\b(series|model|pump|pumps|valve|valves|motor|motors|buy|price|prices|for sale|catalogue|catalog|datasheet|data sheet|"
    r"brochure|manual|specification|specifications|product|products|range|kit|spare|parts|centrifugal|submersible|"
    r"stainless|steel|industrial|solutions?|systems?|home|welcome|official site|official website|contact|about us)\b", re.I)
MODEL_CODE = re.compile(r"\b[A-Z]{2,}[-\s]?[A-Z]*\d+[A-Z0-9-]*\b|\b[A-Z]{4,}\b(?=\s+(series|pump|model))")
HEADLINE = re.compile(r"\b(leading|best|top|quality|trusted|your|we |the world|expert|provider of|supplier of|manufacturer of|manufacturers of)\b", re.I)
SEPARATORS = re.compile(r"\s[-|–—:·•»]\s|\s\|\s|\s{2,}")

COUNTRY_TLD = {"uk": "United Kingdom", "gb": "United Kingdom", "de": "Germany", "dk": "Denmark", "fr": "France", "it": "Italy",
               "nl": "Netherlands", "es": "Spain", "se": "Sweden", "no": "Norway", "fi": "Finland", "ie": "Ireland",
               "be": "Belgium", "ch": "Switzerland", "at": "Austria", "pl": "Poland", "us": "United States",
               "ca": "Canada", "cn": "China", "in": "India", "pk": "Pakistan", "ae": "United Arab Emirates", "jp": "Japan",
               "kr": "South Korea", "au": "Australia", "tr": "Turkey", "pt": "Portugal", "cz": "Czechia"}
COUNTRY_PHONE = [("+44", "United Kingdom"), ("+45", "Denmark"), ("+49", "Germany"), ("+33", "France"), ("+39", "Italy"),
                 ("+31", "Netherlands"), ("+34", "Spain"), ("+46", "Sweden"), ("+47", "Norway"), ("+358", "Finland"),
                 ("+353", "Ireland"), ("+32", "Belgium"), ("+41", "Switzerland"), ("+43", "Austria"), ("+48", "Poland"),
                 ("+1", "United States / Canada"), ("+86", "China"), ("+91", "India"), ("+92", "Pakistan"),
                 ("+971", "United Arab Emirates"), ("+81", "Japan"), ("+61", "Australia")]
COUNTRY_ALIASES = {"England": "United Kingdom", "Scotland": "United Kingdom", "Wales": "United Kingdom",
                   "Northern Ireland": "United Kingdom", "USA": "United States", "UAE": "United Arab Emirates"}
COUNTRY_NAMES = sorted(set(COUNTRY_TLD.values()) | set(COUNTRY_ALIASES), key=len, reverse=True)
UK_POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2})\b")
PHONE = re.compile(r"(?<![\d/])(\+\d{1,3}[\s().-]?(?:\(0\)[\s.-]?)?\d{1,5}(?:[\s.-]?\d{2,5}){2,4}|\(?0\d{2,5}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4})(?![\d])")

STOP = {"operation", "operations", "maintenance", "repair", "repairs", "support", "provision", "works", "work", "scope", "commissioning",
        "testing", "inspection", "management", "full", "test", "tests", "demo", "sample", "trial", "supabase", "industrial", "supply", "supplies", "installation", "procurement", "project", "equipment", "services", "service",
        "system", "systems", "general", "plant", "unit", "units", "new", "with", "and", "the", "for", "of", "to", "in",
        "requirements", "requirement", "technical", "document", "documents", "contract", "purchase", "delivery", "item", "items"}
UNRELATED = {  # industries that signal a wrong match when the core product term is absent
    "hand tools": r"hand tools?|spanners?|screwdrivers?|tool ?kits?|power tools?",
    "retail / e-commerce": r"add to (cart|basket)|free shipping|gift cards?",
    "food / hospitality": r"restaurants?|menu|catering|takeaway",
    "garden / leisure": r"garden furniture|lawn ?mowers?|toys?",
    "recruitment / media": r"recruitment|vacancies|news and media|blog posts?",
}
TYPE_HINTS = [
    ("directory", r"\b(directory|marketplace|listing|compare suppliers|find suppliers|list of|rankings?)\b"),
    ("manufacturer", r"\b(manufactur\w+|we (design|produce|build)|our factory|oem|designs? and (manufactur|build))\b"),
    ("distributor", r"\b(distribut\w+|reseller|stockist|authori[sz]ed (dealer|partner)|supplier of|wholesale\w*)\b"),
    ("service", r"\b(installation|maintenance|repair|service engineers?|commissioning|refurbish\w*)\b"),
]


# ------------------------------------------------------------------ extraction helpers
def extract_phones(text: str) -> list[str]:
    out: list[str] = []
    for m in PHONE.finditer(text or ""):
        p = re.sub(r"\s+", " ", m.group(1)).strip(" .-")
        digits = re.sub(r"\D", "", p)
        if 9 <= len(digits) <= 14 and p not in out:
            out.append(p)
    return out


def extract_address(text: str) -> str:
    """A UK-style address ending in a postcode, if the page prints one."""
    m = UK_POSTCODE.search(text or "")
    if not m:
        return ""
    chunk = text[max(0, m.start() - 110): m.end()]
    chunk = re.split(r"[.!?]\s+(?=[A-Z])", chunk)[-1]
    return re.sub(r"\s+", " ", chunk).strip(" ,;-|")


def infer_country(address: str = "", domain: str = "", phone: str = "") -> str:
    a = address or ""
    if UK_POSTCODE.search(a):
        return "United Kingdom"
    for name in COUNTRY_NAMES:
        if re.search(rf"\b{re.escape(name)}\b", a, re.I):
            return COUNTRY_ALIASES.get(name, name)
    p = re.sub(r"[^\d+]", "", phone or "")
    for pre, country in sorted(COUNTRY_PHONE, key=lambda x: -len(x[0])):
        if p.startswith(pre):
            return country
    tld = (domain or "").rsplit(".", 1)[-1].lower()
    return COUNTRY_TLD.get(tld, "") if (domain or "").count(".") else ""


def classify_company_type(text: str) -> str:
    t = (text or "").lower()
    for kind, rx in TYPE_HINTS:
        if re.search(rx, t, re.I):
            return kind
    return "unknown"


# ------------------------------------------------------------------ company name
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def product_like(seg: str) -> bool:
    """Product titles ('ESLHT Series Pump', 'Centrifugal Pumps | Buy Online') are not company names."""
    if LEGAL_SUFFIX.search(seg):
        return False
    return bool(MODEL_CODE.search(seg)) or bool(PRODUCT_WORDS.search(seg)) or len(seg.split()) > 6 or bool(HEADLINE.search(seg))


def pick_company_name(title: str, domain: str = "", site_name: str = "") -> tuple[str, str]:
    """Return (company_name, how). Prefers the title segment that agrees with the website's own domain, then legal suffixes."""
    dom_label = _norm((domain or "").removeprefix("www.").split(".")[0])
    cands = [c.strip(" -|–—:") for c in SEPARATORS.split(title or "") if c.strip(" -|–—:")]
    if site_name:
        cands.insert(0, site_name.strip())
    best, best_score = "", 0
    for c in cands:
        n = _norm(c)
        score = 0
        if dom_label and len(dom_label) >= 3 and (n == dom_label or dom_label in n or (len(n) >= 4 and n in dom_label)):
            score += 6
        if LEGAL_SUFFIX.search(c):
            score += 3
        if product_like(c):
            score -= 5
        if len(c) < 3 or len(c) > 50:
            score -= 3
        if c.lower() in ("home", "welcome", "homepage", "official site"):
            score -= 6
        if score > best_score:
            best, best_score = c, score
    if best:
        return _tidy(best, dom_label), "title/site"
    if dom_label:
        return _tidy((domain or "").removeprefix("www.").split(".")[0].replace("-", " "), dom_label), "domain"
    return (cands[0] if cands else (title or "")).strip(), "title"


def _tidy(name: str, dom_label: str) -> str:
    name = re.sub(r"\s+", " ", name).strip()
    if dom_label and _norm(name) == dom_label and name.islower():
        return name.upper() if len(name) <= 5 else name.title()  # desmi -> DESMI, acmepumps -> Acmepumps
    return name


# ------------------------------------------------------------------ qualification
def _stem(w: str) -> str:
    return w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w


def core_terms(project: Project, reqs: list[Requirement]) -> list[str]:
    """The product words a relevant supplier must mention ('pump'), from the project title, then the requirements."""
    words = [_stem(w) for w in re.findall(r"[a-z]{4,}", f"{project.name} {project.description}".lower()) if w not in STOP]
    if not words:
        counts = Counter(_stem(w) for r in reqs for w in re.findall(r"[a-z]{5,}", r.text.lower()) if w not in STOP)
        words = [w for w, _ in counts.most_common(3)]
    return list(dict.fromkeys(words))[:4]


def _corpus(v: Vendor) -> str:
    prof = v.profile or {}
    org = prof.get("organization") or {}
    return " ".join([v.name, prof.get("listing_title", ""), prof.get("site_text", ""), str(org.get("description") or ""),
                     str(org.get("industry") or ""), str(prof.get("industry") or ""),
                     " ".join(f"{e.title} {e.snippet}" for e in v.evidence)]).lower()


def qualify(project: Project, reqs: list[Requirement], v: Vendor) -> dict:
    """{status: qualified|needs_review|rejected, score, reasons[], matched[]}. Deterministic and explainable."""
    corpus = _corpus(v)
    terms = core_terms(project, reqs)
    matched = [t for t in terms if t in corpus]
    reasons: list[str] = []
    ctype = v.company_type or classify_company_type(corpus)
    tech_terms = {_stem(w) for r in reqs if r.category == "technical" for w in re.findall(r"[a-z]{5,}", r.text.lower()) if w not in STOP}
    spec_hits = sorted(t for t in tech_terms if t in corpus)[:8]

    if v.source not in ("upload", "manual") and (len(v.name.strip()) < 3 or re.fullmatch(
            r"(us|uk|scribd|sciencedirect|researchgate|academia|springer|wiley|elsevier|linkedin|youtube|facebook|reddit|quora|wikipedia|store)",
            v.name.strip(), re.I)):
        return {"status": "rejected", "score": 0, "matched": matched,
                "reasons": ["This is a website or a country name, not a supplier company."]}
    if v.source not in ("upload", "manual") and re.search(r"\barchitect(?:s|ure)\b", v.name, re.I):
        return {"status": "rejected", "score": 0, "matched": matched,
                "reasons": ["The company name says it is an architecture practice, not a supplier of this equipment."]}
    if v.source not in ("upload", "manual") and re.search(
            r"open access|peer[- ]review|\bjournal\b|publisher|\bmdpi\b|university of|conference paper|architects?\b|architecture practice|interior design",
            f"{v.name} {(v.profile or {}).get('listing_title', '')} {str((v.profile or {}).get('site_text', ''))[:500]}", re.I):
        return {"status": "rejected", "score": 0, "matched": matched,
                "reasons": ["Looks like a publisher, university or architecture practice, not a supplier of this equipment."]}
    if v.source not in ("upload", "manual") and re.search(
            r"\b(marketplace|directory|handbook|guidebook|whitepaper|wikipedia|forum|jobs?|careers|news|blog)\b|^pdf\b", v.name, re.I):
        return {"status": "rejected", "score": 0, "matched": matched,
                "reasons": ["This looks like a page, directory or publication, not a supplier company."]}
    ch = (v.profile or {}).get("companies_house") or {}
    status = str(ch.get("status") or "").lower()
    if status and status != "active" and float(ch.get("match") or 0) >= 0.9:  # registry says the company is not trading
        # a registry match is by NAME, so a dissolved namesake may be a different company (e.g. a dead "SICK LIMITED" vs the real SICK):
        # never reject on it, send it to the manager to check, and keep it out of the shortlist unless the minimum needs filling
        why = (f"Companies House {ch.get('company_number', '')} ({ch.get('name', '')}): status '{status}'. This may be a different company with a "
               "similar name, or the vendor may no longer trade: verify before contacting.")
        return {"status": "needs_review", "score": 20, "matched": matched, "reasons": reasons + [why]}
    if ctype == "directory":
        return {"status": "rejected", "score": 0, "matched": matched,
                "reasons": ["This is a directory / listing site, not a supplier. Look for the companies listed on it."]}
    if v.source in ("upload", "manual"):
        reasons.append("Supplied by the manager")
        if terms and not matched and len(corpus) > 300:
            reasons.append(f"No mention of {', '.join(terms)} found in available evidence, please check")
            return {"status": "needs_review", "score": 40, "matched": matched, "reasons": reasons}
        return {"status": "qualified", "score": 70 if matched else 60, "matched": matched, "reasons": reasons}

    evidence_len = len((v.profile or {}).get("site_text", "")) + sum(len(e.snippet) for e in v.evidence)
    if terms and not matched:
        wrong = [k for k, rx in UNRELATED.items() if re.search(rx, corpus, re.I)]
        if wrong or evidence_len > 150:
            why = f"No evidence this company supplies {', '.join(terms)}"
            if wrong:
                why += f"; it appears to be in {', '.join(wrong)}"
            return {"status": "rejected", "score": 5, "matched": [], "reasons": [why]}
        return {"status": "needs_review", "score": 30, "matched": [],
                "reasons": ["Too little public information to confirm technical fit"]}
    score = 50 + 15 * len(matched) + 4 * len(spec_hits)
    if ctype in ("manufacturer", "distributor"):
        reasons.append(f"Appears to be a {ctype}")
        score += 8
    elif ctype == "service":
        reasons.append("Appears to be a service company, not a supplier of equipment")
        score -= 15
    if matched:
        reasons.append(f"Mentions {', '.join(matched)}")
    if spec_hits:
        reasons.append(f"Matches requirement terms: {', '.join(spec_hits[:5])}")
    if not v.country:
        reasons.append("Country not confirmed")
    status = "qualified" if score >= 60 else "needs_review"
    if status == "needs_review" and not reasons:
        reasons.append("Evidence is thin")
    return {"status": status, "score": min(100, score), "matched": matched, "reasons": reasons}


def qualify_all(db: Session, project: Project, *, force: bool = False) -> int:
    from ..integrations.discovery import domain_of

    reqs = list(db.scalars(select(Requirement).where(Requirement.project_id == project.id)))
    n = 0
    for v in db.scalars(select(Vendor).where(Vendor.project_id == project.id)):
        if v.qualification and not force:
            continue
        if not v.company_type:
            v.company_type = classify_company_type(_corpus(v))
        if not v.country:
            v.country = infer_country(v.address, domain_of(v.website), v.phone)
        v.qualification = qualify(project, reqs, v)
        if v.qualification["status"] == "rejected" and v.status in ("candidate", "shortlisted") and v.source not in ("upload", "manual"):
            v.status = "rejected"
        n += 1
    return n
