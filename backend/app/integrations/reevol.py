"""Reevol Source: public supplier database (no key needed, 60 requests a minute anonymous). Used for UK suppliers only here."""
import logging

import httpx

log = logging.getLogger(__name__)
BASE = "https://source.reevol.com/api/v1"


def uk_suppliers(brief: str, limit: int = 10) -> list[dict]:
    """Semantic match restricted to the United Kingdom. Returns name, website, city and why it matched."""
    brief = (brief or "").strip()
    if len(brief) < 8:
        brief = f"{brief} supplier"
    try:
        r = httpx.post(f"{BASE}/suppliers/match", timeout=40, json={"brief": brief[:1900], "countries": ["United Kingdom"], "limit": min(limit, 25)})
        if r.status_code == 429:
            log.warning("Reevol rate limited")
            return []
        r.raise_for_status()
        out = []
        for m in r.json().get("results", []):
            if m.get("hqCountry") != "United Kingdom":
                continue
            site = ""
            try:
                pr = httpx.get(f"{BASE}/suppliers/{m['slug']}", timeout=20)
                site = ((pr.json().get("supplier") or {}).get("websitePublic") or "") if pr.status_code == 200 else ""
            except (httpx.HTTPError, ValueError) as exc:  # the profile page is optional; keep the supplier without a website
                log.debug("Reevol profile %s unavailable: %s", m.get("slug"), exc)
            if site and not site.startswith("http"):
                site = "https://" + site
            out.append({"name": (m.get("legalNameEn") or "").strip(), "website": site, "city": m.get("hqCity") or "",
                        "industry": m.get("industryPrimary") or "", "why": m.get("matchExplanation") or "", "url": m.get("url") or ""})
        return [o for o in out if len(o["name"]) > 2]
    except Exception as exc:
        log.warning("Reevol failed: %s", exc)
        return []
