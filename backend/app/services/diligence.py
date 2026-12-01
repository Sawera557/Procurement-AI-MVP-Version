"""Supplier due-diligence screen. Fast, offline and explainable: every check says what it looked at and why it passed or not.

This is a first screen for the manager, not a legal sanctions check: country and watch-list matching use GMT's own configured lists
(BLOCKED_COUNTRIES, REVIEW_COUNTRIES, WATCHLIST_NAMES) and the approved-supplier list; the registry check uses Companies House data
when it has been fetched. Anything not known is reported as unknown, never as a pass."""
import re
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..integrations.companies_house import _norm
from ..models import ApprovedSupplier, Vendor

TLD_COUNTRY = {"ru": "russia", "by": "belarus", "ir": "iran", "kp": "north korea", "sy": "syria", "cu": "cuba", "mm": "myanmar",
               "cn": "china", "tr": "turkey", "ae": "united arab emirates", "in": "india", "pk": "pakistan"}
RANK = {"pass": 0, "unknown": 1, "warn": 2, "fail": 3}


def _csv(s: str) -> list[str]:
    return [x.strip().lower() for x in (s or "").split(",") if x.strip()]


def domain_of(site_or_email: str) -> str:
    s = (site_or_email or "").strip().lower()
    if "@" in s and "//" not in s:
        s = s.split("@", 1)[1]
    host = urlparse(s if "//" in s else "//" + s).netloc or s
    return host.removeprefix("www.").split(":")[0]


def match_approved(db: Session, v: Vendor) -> ApprovedSupplier | None:
    """An approved supplier matches on web/e-mail domain, or on a normalised company name."""
    doms = {d for d in (domain_of(v.website), domain_of(v.email), *(domain_of(c.get("email", "")) for c in v.contacts or [])) if d}
    name = _norm(v.name or "")
    for a in db.scalars(select(ApprovedSupplier)):
        if (a.domain and a.domain in doms) or (name and _norm(a.name) == name):
            return a
    return None


def screen(db: Session, v: Vendor, quoted_certs: list | None = None) -> dict:
    s = get_settings()
    checks: list[dict] = []

    def add(code, label, result, detail):
        checks.append({"code": code, "label": label, "result": result, "detail": detail})

    ap = match_approved(db, v)
    add("approved_list", "GMT approved supplier", "pass" if ap else "unknown",
        f"On the approved list{(': ' + ap.notes) if ap.notes else ''}" if ap else "Not on GMT's approved supplier list")

    where = " ".join(filter(None, [v.country, v.address])).lower()
    tld = domain_of(v.website).rsplit(".", 1)[-1] if v.website else ""
    guess = TLD_COUNTRY.get(tld, "")
    hit_block = next((c for c in _csv(s.blocked_countries) if c in where or c == guess), None)
    hit_rev = next((c for c in _csv(s.review_countries) if c in where or c == guess), None)
    if hit_block:
        add("country", "Country risk", "fail", f"Linked to {hit_block.title()}, on GMT's blocked list ({'address' if hit_block in where else 'web domain'})")
    elif hit_rev:
        add("country", "Country risk", "warn", f"Linked to {hit_rev.title()}: allowed, but needs a human look")
    elif where or guess:
        add("country", "Country risk", "pass", "No blocked or review country found in the address or web domain")
    else:
        add("country", "Country risk", "unknown", "No country or address on record")

    vname = _norm(v.name or "")
    wl = [w for w in _csv(s.watchlist_names) if _norm(w) and re.search(rf"\b{re.escape(_norm(w))}\b", vname)]
    add("watchlist", "GMT watch list", "fail" if wl else "pass", f"Name matches GMT's watch list entry '{wl[0]}'" if wl else "No match on GMT's watch list")

    ch = (v.profile or {}).get("companies_house") or {}
    if ch and float(ch.get("match") or 0) >= 0.9:
        flags = ch.get("risk_flags") or []
        if ch.get("status") not in ("active", None, ""):
            add("registry", "Company registry", "fail", f"Companies House status: {ch.get('status')}")
        elif flags:
            add("registry", "Company registry", "warn", "; ".join(map(str, flags)))
        else:
            add("registry", "Company registry", "pass", f"Active at Companies House (no. {ch.get('company_number', '')})")
    else:
        add("registry", "Company registry", "unknown", "No verified registry record (non-UK company or not checked yet)")

    base = _csv(s.baseline_certifications)
    if base:
        if quoted_certs:
            have = " ".join(map(str, quoted_certs)).lower()
            ok = [b for b in base if b in have]
            add("certifications", "Baseline certifications", "pass" if ok else "warn",
                f"Quote lists: {', '.join(ok)}" if ok else f"Quote lists none of GMT's baseline certifications ({', '.join(base)})")
        else:
            add("certifications", "Baseline certifications", "unknown", "No quote yet to check against " + ", ".join(base))

    worst = max(checks, key=lambda c: RANK[c["result"]])["result"]
    return {"status": {"fail": "blocked", "warn": "review"}.get(worst, "ok"), "checks": checks}
