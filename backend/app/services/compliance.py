"""Constraint inference and checking of vendor quotations against confirmed non-negotiables."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Requirement, Vendor, VendorResponse

CERT_PATTERN = re.compile(
    r"\b(ISO\s?\d{4,5}(?::\d{4})?|CE\b|UL\b|IEC\s?\d{3,6}|ASME|API\s?\d+[A-Z]?|OHSAS\s?\d+|RoHS|REACH|ATEX|SOC\s?2|PCI[- ]DSS)",
    re.I)
MONEY = re.compile(r"(?:USD|US\$|\$|EUR|€|GBP|£|AED|PKR|Rs\.?)\s?([\d,]+(?:\.\d+)?)\s?(k|m|million)?", re.I)
DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*[- ]?\s*(day|week|month|year)s?", re.I)


def _to_days(n: float, unit: str) -> int:
    return int(n * {"day": 1, "week": 7, "month": 30, "year": 365}[unit.lower()])


def _to_months(n: float, unit: str) -> int:
    return int(n * {"day": 1 / 30, "week": 1 / 4.3, "month": 1, "year": 12}[unit.lower()])


def infer_constraint(text: str, category: str) -> dict:
    t = text or ""
    if category == "delivery":
        m = DURATION.search(t)
        if m:
            return {"field": "delivery_days", "op": "max", "value": _to_days(float(m.group(1)), m.group(2))}
    if category == "warranty":
        m = DURATION.search(t)
        if m:
            return {"field": "warranty_months", "op": "min", "value": _to_months(float(m.group(1)), m.group(2))}
    if category == "certification":
        certs = sorted({re.sub(r"\s+", " ", c.strip()) for c in CERT_PATTERN.findall(t)})
        if certs:
            return {"field": "certifications", "op": "includes", "value": certs}
    if category == "budget":
        m = MONEY.search(t)
        if m:
            v = float(m.group(1).replace(",", ""))
            mult = {"k": 1e3, "m": 1e6, "million": 1e6}.get((m.group(2) or "").lower(), 1)
            return {"field": "price", "op": "max", "value": v * mult}
    return {}


def check_constraint(constraint: dict, data: dict) -> str:
    """Return 'pass' | 'fail' | 'unknown'."""
    if not constraint or "field" not in constraint:
        return "unknown"
    got = data.get(constraint["field"])
    op, want = constraint.get("op"), constraint.get("value")
    if got in (None, "", []):
        return "unknown"
    try:
        if op == "max":
            return "pass" if float(got) <= float(want) else "fail"
        if op == "min":
            return "pass" if float(got) >= float(want) else "fail"
        if op == "includes":
            have = {re.sub(r"[\s\-:]", "", str(c)).lower() for c in (got if isinstance(got, list) else [got])}
            need = {re.sub(r"[\s\-:]", "", str(c)).lower() for c in (want if isinstance(want, list) else [want])}
            # "ISO 9001:2015" satisfies "ISO 9001"
            ok = all(any(h.startswith(n) for h in have) for n in need)
            return "pass" if ok else "fail"
    except (TypeError, ValueError):
        return "unknown"
    return "unknown"


def merged_response_data(db: Session, vendor_id: int) -> dict:
    """Latest non-empty value per field across the vendor's extracted responses."""
    rows = db.scalars(select(VendorResponse).where(VendorResponse.vendor_id == vendor_id)
                      .order_by(VendorResponse.id)).all()
    merged: dict = {}
    for r in rows:
        for k, v in (r.extracted or {}).items():
            if v not in (None, "", [], {}):
                merged[k] = v
    return merged


def evaluate_vendor_compliance(db: Session, vendor: Vendor) -> dict:
    data = merged_response_data(db, vendor.id)
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == vendor.project_id,
                                                Requirement.non_negotiable.is_(True))).all()
    results = {}
    for r in reqs:
        results[str(r.id)] = {"text": r.text, "category": r.category, "result": check_constraint(r.constraint, data)}
    vendor.compliance = results
    return results


_DELIVERY_KW = re.compile(r"deliver|lead[- ]?time|lead|ship|dispatch", re.I)
_WARRANTY_KW = re.compile(r"warrant|guarantee", re.I)


def classify_duration(text: str, m: re.Match) -> str | None:
    """Is this duration about delivery or warranty? Nearest keyword before the number wins, else a short look after."""
    before = text[max(0, m.start() - 45): m.start()]
    best, kind = -1, None
    for rx, k in ((_DELIVERY_KW, "delivery"), (_WARRANTY_KW, "warranty")):
        for hit in rx.finditer(before):
            if hit.start() > best:
                best, kind = hit.start(), k
    if kind:
        return kind
    after = text[m.end(): m.end() + 18]
    if _WARRANTY_KW.search(after):
        return "warranty"
    if _DELIVERY_KW.search(after):
        return "delivery"
    return None
