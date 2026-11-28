"""UK Companies House (official register). Verifies a vendor is a real, active UK company and adds officers, owners,
filing and insolvency facts. Basic auth: API key as username, empty password. Limit about 600 requests per 5 minutes."""
import logging
import re
import time
from difflib import SequenceMatcher

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)
BASE = "https://api.company-information.service.gov.uk"
NOISE = re.compile(r"\b(limited|ltd|plc|llp|uk|u\.k\.|group|holdings|company|co|the|and|&|t/a)\b", re.I)


def configured() -> bool:
    return bool(get_settings().company_info_api)


def _get(path: str, params: dict | None = None) -> dict | None:
    for attempt in range(3):
        try:
            r = httpx.get(BASE + path, params=params, auth=(get_settings().company_info_api, ""), timeout=20)
        except Exception as exc:
            log.warning("Companies House %s failed: %s", path, exc)
            return None
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(2 * (attempt + 1))
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code in (401, 403):
            log.warning("Companies House rejected the API key (%s)", r.status_code)
        return None
    return None


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", NOISE.sub(" ", re.sub(r"[^a-z0-9& ]", " ", name.lower()))).strip()


def find_company(name: str) -> dict | None:
    """Best search hit, accepted only if the names are close (we never attach a record to a weak match)."""
    data = _get("/search/companies", {"q": name, "items_per_page": 8})
    best, score = None, 0.0
    for it in (data or {}).get("items", []):
        s = SequenceMatcher(None, _norm(name), _norm(it.get("title", ""))).ratio()
        if _norm(name) and _norm(name) == _norm(it.get("title", "")):
            s = 1.0
        s += 0.001 if it.get("company_status") == "active" else 0  # on a tie prefer a live company
        if s > score:
            best, score = it, s
    return {**best, "match": round(min(score, 1.0), 2)} if best and score >= 0.82 else None


def enrich(name: str) -> dict | None:
    hit = find_company(name)
    if not hit:
        return None
    num = hit["company_number"]
    prof = _get(f"/company/{num}") or {}
    officers = (_get(f"/company/{num}/officers", {"items_per_page": 20}) or {}).get("items", [])
    psc = (_get(f"/company/{num}/persons-with-significant-control", {"items_per_page": 10}) or {}).get("items", [])
    status = prof.get("company_status") or hit.get("company_status") or ""
    flags = []
    if status and status != "active":
        flags.append(f"Company status is {status.replace('-', ' ')}. Check this is the right company")
    if prof.get("has_insolvency_history"):
        flags.append("Has insolvency history")
    if prof.get("has_charges"):
        flags.append("Has registered charges (not necessarily a problem)")
    acc = prof.get("accounts") or {}
    if acc.get("overdue"):
        flags.append("Accounts overdue")
    if (prof.get("confirmation_statement") or {}).get("overdue"):
        flags.append("Confirmation statement overdue")
    addr = prof.get("registered_office_address") or {}
    return {
        "company_number": num, "name": prof.get("company_name") or hit.get("title"), "match": hit["match"],
        "status": status, "type": prof.get("type"), "created": prof.get("date_of_creation"),
        "sic_codes": prof.get("sic_codes") or [],
        "address": ", ".join(str(addr[k]) for k in ("address_line_1", "address_line_2", "locality", "region", "postal_code") if addr.get(k)),
        "directors": [{"name": o.get("name"), "role": o.get("officer_role"), "since": o.get("appointed_on")}
                      for o in officers if not o.get("resigned_on")][:8],
        "owners": [{"name": p.get("name"), "control": p.get("natures_of_control", [])[:3]} for p in psc if not p.get("ceased_on")][:5],
        "last_accounts": (acc.get("last_accounts") or {}).get("made_up_to"),
        "risk_flags": flags,
        "url": f"https://find-and-update.company-information.service.gov.uk/company/{num}",
    }
