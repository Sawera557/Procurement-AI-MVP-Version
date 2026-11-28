"""UK Find a Tender (OCDS release packages): public, no API key. We read published AWARD notices and turn the awarded
suppliers into vendor candidates, with the notice as evidence. The API has no keyword search, so we page through a recent
update window and match keywords locally (cheap: no LLM involved)."""
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

log = logging.getLogger(__name__)
HOST = "www.find-tender.service.gov.uk"
BASE = f"https://{HOST}/api/1.0/ocdsReleasePackages"
STOP = {"industrial", "supplier", "suppliers", "supply", "services", "service", "plant", "unit", "new", "equipment", "project",
        "purchase", "procurement", "the", "and", "for", "with", "system", "systems", "manufacturer", "distributor"}


def stems(text: str) -> list[str]:
    """Distinctive search words: lowercase, plural 's' stripped, generic words dropped."""
    out = []
    for w in re.findall(r"[a-zA-Z]{4,}", text.lower()):
        if w in STOP:
            continue
        w = w[:-1] if w.endswith("s") and len(w) > 4 else w
        if w not in out:
            out.append(w)
    return out


def _get(client: httpx.Client, url: str, params: dict | None = None) -> dict:
    p = urlparse(url)
    if p.scheme != "https" or p.hostname != HOST:  # never follow a pagination link off the official host
        raise ValueError(f"Untrusted pagination URL: {url[:80]}")
    for attempt in range(3):
        r = client.get(url, params=params, headers={"Accept": "application/json"})
        if r.status_code in (429, 503):
            time.sleep(min(float(r.headers.get("Retry-After", 2 * (attempt + 1))), 10))
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("Find a Tender is rate limiting or unavailable")


def _text(rel: dict) -> str:
    t = rel.get("tender") or {}
    bits = [t.get("title", ""), t.get("description", ""), rel.get("description", "") or ""]
    for it in t.get("items", []) or []:
        bits += [it.get("description", "") or "", ((it.get("classification") or {}).get("description") or "")]
    for a in rel.get("awards", []) or []:
        bits += [a.get("title", "") or "", a.get("description", "") or ""]
    return " ".join(str(b) for b in bits).lower()


def _suppliers(rel: dict) -> list[dict]:
    parties = {p.get("id"): p for p in rel.get("parties", []) or []}
    buyer = (rel.get("buyer") or {}).get("name", "")
    t = rel.get("tender") or {}
    out, seen = [], set()
    for a in rel.get("awards", []) or []:
        if a.get("status") not in (None, "active", "pending"):
            continue
        val = a.get("value") or {}
        for s in a.get("suppliers", []) or []:
            party = parties.get(s.get("id")) or {}
            name = (s.get("name") or party.get("name") or "").strip()
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            cp, addr = party.get("contactPoint") or {}, party.get("address") or {}
            out.append({"name": name, "website": (party.get("details") or {}).get("url", "") or cp.get("url", ""),
                        "email": cp.get("email", "") or "", "phone": cp.get("telephone", "") or "",
                        "address": ", ".join(x for x in [addr.get("streetAddress"), addr.get("locality"), addr.get("postalCode"),
                                                         addr.get("countryName")] if x),
                        "title": t.get("title") or a.get("title") or "", "buyer": buyer,
                        "value": val.get("amount") or (a.get("value") or {}).get("amountGross"), "currency": val.get("currency", ""),
                        "date": a.get("date") or rel.get("date", ""), "notice": rel.get("id", ""), "ocid": rel.get("ocid", "")})
    return out


def search_award_suppliers(keywords: list[str], days: int = 45, max_pages: int = 12, want: int = 12, budget_s: float = 70) -> list[dict]:
    """Suppliers awarded contracts whose notice mentions any keyword. Newest updates first-come within the window."""
    keywords = [k for k in keywords if k]
    if not keywords:
        return []
    start = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT00:00:00")
    hits: list[dict] = []
    t0 = time.time()
    try:
        with httpx.Client(timeout=45) as client:
            url, params, pages = BASE, {"updatedFrom": start, "stages": "award", "limit": 100}, 0
            while url and pages < max_pages and len(hits) < want and time.time() - t0 < budget_s:
                pkg = _get(client, url, params)
                pages += 1
                for rel in pkg.get("releases", []):
                    text = _text(rel)
                    n = sum(1 for k in keywords if k in text)
                    if n:
                        for s in _suppliers(rel):
                            hits.append({**s, "matches": n})
                nxt = (pkg.get("links") or {}).get("next")
                url, params = (nxt.get("href") if isinstance(nxt, dict) else nxt), None
    except Exception as exc:
        log.warning("Find a Tender lookup stopped: %s", exc)
    hits.sort(key=lambda h: -h["matches"])
    uniq, seen = [], set()
    for h in hits:
        if h["name"].lower() not in seen:
            seen.add(h["name"].lower())
            uniq.append(h)
    return uniq[:want]


def notice_url(notice_id: str) -> str:
    return f"https://{HOST}/Notice/{notice_id}" if notice_id else ""
