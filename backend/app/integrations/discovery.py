"""Vendor sources. Keyed: Google Search / Maps (Places v1), Apollo. Keyless fallbacks: DuckDuckGo web search,
OpenStreetMap places, and public contact emails found on a vendor's own website. We never fabricate vendors.
"""
import html as _html
import logging
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)


def search_configured() -> bool:
    s = get_settings()
    return bool(s.google_api_key and s.google_cse_id)


def maps_configured() -> bool:
    return bool(get_settings().google_api_key)


def apollo_configured() -> bool:
    return bool(get_settings().apollo_api_key)


def google_search(query: str, num: int = 10, region: str = "uk") -> list[dict]:
    if not search_configured():
        return web_search(query, num, region)
    s = get_settings()
    r = httpx.get("https://www.googleapis.com/customsearch/v1", timeout=30,
                  params={"key": s.google_api_key, "cx": s.google_cse_id, "q": query, "num": min(num, 10),
                          **({"gl": "uk", "cr": "countryUK"} if region == "uk" else {})})
    if r.status_code >= 400:
        log.warning("Google search failed: %s", r.text[:200])
        return []
    return [{"title": i.get("title", ""), "link": i.get("link", ""), "snippet": i.get("snippet", "")}
            for i in r.json().get("items", [])]


def google_maps(query: str, num: int = 10) -> list[dict]:
    if not maps_configured():
        return osm_places(query, num)
    s = get_settings()
    r = httpx.post("https://places.googleapis.com/v1/places:searchText", timeout=30,
                   headers={"X-Goog-Api-Key": s.google_api_key,
                            "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,"
                                                "places.internationalPhoneNumber,places.websiteUri,places.rating,"
                                                "places.userRatingCount,places.googleMapsUri"},
                   json={"textQuery": query, "pageSize": min(num, 20), "regionCode": "GB"})
    if r.status_code >= 400:
        log.warning("Google Maps failed: %s", r.text[:200])
        return []
    out = []
    for p in r.json().get("places", []):
        out.append({"name": p.get("displayName", {}).get("text", ""), "address": p.get("formattedAddress", ""),
                    "phone": p.get("internationalPhoneNumber", ""), "website": p.get("websiteUri", ""),
                    "rating": p.get("rating"), "rating_count": p.get("userRatingCount"),
                    "url": p.get("googleMapsUri", "")})
    return [p for p in out if _is_uk(p["address"])]


def domain_of(url: str) -> str:
    if not url:
        return ""
    host = urlparse(url if "//" in url else f"//{url}").netloc.lower()
    return host[4:] if host.startswith("www.") else host


def apollo_enrich(domain: str, limit: int = 3) -> dict:
    """Return {"organization": {...}, "contacts": [{name,title,email,phone}]}."""
    if not apollo_configured() or not domain:
        return {"organization": {}, "contacts": []}
    h = {"x-api-key": get_settings().apollo_api_key, "Content-Type": "application/json"}
    org: dict = {}
    contacts: list[dict] = []
    try:
        r = httpx.get("https://api.apollo.io/api/v1/organizations/enrich", headers=h, params={"domain": domain}, timeout=30)
        if r.status_code < 400:
            o = r.json().get("organization") or {}
            org = {"name": o.get("name"), "industry": o.get("industry"), "employees": o.get("estimated_num_employees"),
                   "phone": o.get("phone"), "linkedin": o.get("linkedin_url"), "founded": o.get("founded_year"),
                   "description": (o.get("short_description") or "")[:500]}
        r = httpx.post("https://api.apollo.io/api/v1/mixed_people/search", headers=h, timeout=30,
                       json={"q_organization_domains_list": [domain], "per_page": limit,
                             "person_titles": ["sales", "business development", "account manager", "procurement", "director"]})
        if r.status_code < 400:
            for p in (r.json().get("people") or [])[:limit]:
                contacts.append({"name": p.get("name"), "title": p.get("title"), "email": p.get("email"),
                                 "phone": ((p.get("phone_numbers") or [{}])[0] or {}).get("sanitized_number")})
    except Exception as exc:
        log.warning("Apollo enrichment failed for %s: %s", domain, exc)
    return {"organization": org, "contacts": [c for c in contacts if c.get("email") or c.get("phone")]}


UA = {"User-Agent": "gmt-procurement-ai/1.0 (vendor discovery)"}


def _is_uk(address: str) -> bool:
    a = (address or "").lower()
    return not a or any(k in a for k in ("united kingdom", " uk", "england", "scotland", "wales", "northern ireland"))


def uk_domain(dom: str) -> bool:
    """Drop obviously foreign country domains (.cn, .de, .in ...). .com/.co.uk/.org etc. pass."""
    tld = dom.rsplit(".", 1)[-1]
    return not (len(tld) == 2 and tld not in ("uk", "io", "co", "ai", "me", "tv"))


def web_search(query: str, num: int = 10, region: str = "uk") -> list[dict]:
    """Keyless web search via DuckDuckGo's HTML endpoint. region: uk | europe | global (no country bias)."""
    try:
        r = httpx.post("https://html.duckduckgo.com/html/", data={"q": query, "kl": "uk-en" if region == "uk" else "wt-wt"}, headers=UA,
                       timeout=20, follow_redirects=True)
        if r.status_code >= 400:
            return []
        out = []
        for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(?:.*?class="result__snippet"[^>]*>(.*?)</a>)?',
                             r.text, re.S):
            link = _html.unescape(m.group(1))
            if "uddg=" in link:
                link = unquote(parse_qs(urlparse(link).query).get("uddg", [link])[0])
            strip = lambda t: _html.unescape(re.sub(r"<[^>]+>", "", t or "")).strip()
            out.append({"title": strip(m.group(2)), "link": link, "snippet": strip(m.group(3))})
            if len(out) >= num:
                break
        return out
    except Exception as exc:
        log.warning("DuckDuckGo search failed: %s", exc)
        return []


def osm_places(query: str, num: int = 10) -> list[dict]:
    """Keyless place search via OpenStreetMap Nominatim (best for 'company in city' style queries)."""
    try:
        r = httpx.get("https://nominatim.openstreetmap.org/search", headers=UA, timeout=20,
                      params={"q": query, "format": "jsonv2", "limit": min(num, 20), "countrycodes": "gb", "extratags": 1, "addressdetails": 0})
        if r.status_code >= 400:
            return []
        out = []
        for p in r.json():
            tags = p.get("extratags") or {}
            out.append({"name": p.get("name") or p.get("display_name", "").split(",")[0], "address": p.get("display_name", ""),
                        "phone": tags.get("phone") or tags.get("contact:phone") or "",
                        "website": tags.get("website") or tags.get("contact:website") or "",
                        "rating": None, "rating_count": None,
                        "url": f"https://www.openstreetmap.org/{p.get('osm_type')}/{p.get('osm_id')}"})
        return out
    except Exception as exc:
        log.warning("OSM search failed: %s", exc)
        return []


EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
JUNK = ("abc@", "slick@", "test@", "user@", "john@", "someone@", "noreply", "no-reply", "example.", "sentry", "wixpress", ".png", ".jpg", ".svg", "your@", "name@", "email@", "domain.")


def site_contacts(domain: str) -> list[str]:
    """Publicly listed emails on the vendor's own site (home + /contact). Prefers sales/info on the vendor's domain."""
    return site_profile(domain)["emails"]


def site_profile(domain: str) -> dict:
    """What a vendor's own site says about itself: emails, phones, address, declared name and a text sample.

    Reads the home page plus /contact pages. Network failures just yield an empty profile."""
    from ..services import vendor_quality as vq

    domain = domain.removeprefix("www.")
    emails: list[str] = []
    parts: list[str] = []
    site_name = ""
    for path in ("", "/contact", "/contact-us"):
        try:
            r = httpx.get(f"https://{domain}{path}", headers=UA, timeout=12, follow_redirects=True)
            if r.status_code >= 400:
                continue
        except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
            log.debug("site fetch failed for %s%s: %s", domain, path, exc)
            continue
        raw = _html.unescape(r.text)
        if not site_name:
            m = re.search(r'og:site_name["\'][^>]*content=["\']([^"\']+)', raw, re.I)
            site_name = m.group(1).strip() if m else ""
        for e in EMAIL_RE.findall(raw):
            e = e.lower().strip(".")
            if not any(j in e for j in JUNK) and re.search(r"\.[a-z]{2,}$", e) and e not in emails:
                emails.append(e)
        body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
        title = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
        parts.append((title.group(1) if title else "") + " " + re.sub(r"<[^>]+>", " ", body))
    emails.sort(key=lambda e: (not e.endswith("@" + domain), not e.startswith(("sales", "info", "contact", "enquir"))))
    text = re.sub(r"\s+", " ", " ".join(parts)).strip()
    return {"emails": emails[:3], "phones": vq.extract_phones(text)[:3], "address": vq.extract_address(text),
            "site_name": site_name, "text": text[:4000]}
