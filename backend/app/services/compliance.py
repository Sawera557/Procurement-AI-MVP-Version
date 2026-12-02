"""Constraint inference and checking of vendor quotations against confirmed non-negotiables."""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Requirement, Vendor, VendorResponse

CERT_PATTERN = re.compile(
    r"\b(ISO\s?\d{4,5}(?::\d{4})?|CE\b|UL\b|IEC\s?\d{3,6}|IECEx|PED\b|ASME|API\s?\d+[A-Z]?|OHSAS\s?\d+|RoHS|REACH|ATEX|SOC\s?2|PCI[- ]DSS)",
    re.I)
MONEY = re.compile(r"(?:USD|US\$|\$|EUR|€|GBP|£|AED|PKR|Rs\.?)\s?([\d,]+(?:\.\d+)?)\s?(k|m|million)?", re.I)
DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*[- ]?\s*(day|week|month|year)s?", re.I)


# Indicative rates into GBP, used only to RANK quotes that arrive in different currencies. Override in code/config with
# live rates before relying on absolute values; the manager always sees the original currency.
FX_TO_GBP = {"GBP": 1.0, "USD": 0.79, "EUR": 0.85, "AED": 0.215, "PKR": 0.0028, "CHF": 0.89, "DKK": 0.114, "SEK": 0.075,
             "NOK": 0.074, "CAD": 0.58, "AUD": 0.52, "INR": 0.0094, "JPY": 0.0052, "CNY": 0.109}


def price_gbp(data: dict) -> float | None:
    """Quoted price converted to GBP for comparison; None if absent or the currency is unknown."""
    p = data.get("price")
    if not isinstance(p, (int, float)) or p <= 0:
        return None
    cur = str(data.get("currency") or "").upper() or "GBP"
    rate = FX_TO_GBP.get(cur)
    return round(p * rate, 2) if rate else None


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


def includes_counts(constraint: dict, data: dict) -> tuple[int, int] | None:
    """(listed, required) for an 'includes' constraint such as a set of certificates; None when it does not apply or the quote lists none.
    'ISO 9001:2015' counts as 'ISO 9001'."""
    if not constraint or constraint.get("op") != "includes" or "field" not in constraint:
        return None
    got, want = data.get(constraint["field"]), constraint.get("value")
    if got in (None, "", []):
        return None
    norm = lambda c: re.sub(r"[\s\-:]", "", str(c)).lower()
    have = {norm(c) for c in (got if isinstance(got, list) else [got])}
    need = {norm(c) for c in (want if isinstance(want, list) else [want])}
    return sum(1 for n in need if any(h.startswith(n) for h in have)), len(need)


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
            matched, needed = includes_counts(constraint, data)
            # A quotation's certificate list is rarely complete and "or national equivalent" cannot be matched by a code, so a missing
            # certificate is "not confirmed", never "fails": a supplier is not disqualified by what it did not mention.
            return "pass" if matched == needed else "unknown"
    except (TypeError, ValueError):
        return "unknown"
    return "unknown"


_NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def numeric_ok(constraint: dict | None, value: str) -> bool | None:
    """True/False when a stated number can be checked against a min/max constraint, None when it cannot."""
    if not constraint or constraint.get("op") not in ("min", "max"):
        return None
    m = _NUMBER.search((value or "").replace(" ", ""))
    try:
        got, want = float(m.group(0).replace(",", "")), float(constraint.get("value"))
    except (AttributeError, TypeError, ValueError):
        return None
    return got >= want if constraint["op"] == "min" else got <= want


def result_for(answer: dict, constraint: dict | None) -> str:
    """pass | fail for one recorded answer (a value that breaks a numeric limit fails even if the supplier wrote it as an answer)."""
    kind = answer.get("answer")
    if kind == "no":
        return "fail"
    if kind == "value":
        ok = numeric_ok(constraint, answer.get("value", ""))
        return "fail" if ok is False else "pass"
    return "pass" if kind == "yes" else "unknown"


def merged_response_data(db: Session, vendor_id: int) -> dict:
    """Latest non-empty value per field across the vendor's extracted responses. Gate answers merge gate by gate (a later answer for the
    same gate wins; 'clear' removes it) so the manager's correction of one gate never wipes the supplier's answers to the others."""
    rows = db.scalars(select(VendorResponse).where(VendorResponse.vendor_id == vendor_id)
                      .order_by(VendorResponse.id)).all()
    merged: dict = {}
    for r in rows:
        for k, v in (r.extracted or {}).items():
            if k == "gate_answers":
                ga = merged.setdefault("gate_answers", {})
                for rid, a in (v or {}).items():
                    if (a or {}).get("answer") == "clear":
                        ga.pop(str(rid), None)
                    elif a:
                        ga[str(rid)] = a
            elif v not in (None, "", [], {}):
                merged[k] = v
    return merged


def evaluate_vendor_compliance(db: Session, vendor: Vendor) -> dict:
    data = merged_response_data(db, vendor.id)
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == vendor.project_id,
                                                Requirement.non_negotiable.is_(True))).all()
    results = {}
    for r in reqs:
        result = check_constraint(r.constraint, data)
        answer = (data.get("gate_answers") or {}).get(str(r.id))  # the supplier's (or the manager's) explicit answer to the questionnaire wins
        if answer:
            result = result_for(answer, r.constraint)
        entry = {"text": r.text, "category": r.category, "result": result}
        counts = includes_counts(r.constraint, data) if result == "unknown" and not answer else None
        if counts and counts[0] > 0:  # some of the required standards are listed, not all: not confirmed, but not nothing either
            entry.update(partial=round(counts[0] / counts[1], 2), matched=counts[0], needed=counts[1])
        results[str(r.id)] = entry
    vendor.compliance = results
    return results


_DELIVERY_KW = re.compile(r"deliver|lead[- ]?time|lead|ship|dispatch", re.I)
_WARRANTY_KW = re.compile(r"warrant|guarantee", re.I)


def classify_duration(text: str, m: re.Match) -> str | None:
    """Is this duration about delivery or warranty? Nearest keyword before the number wins, else a short look after."""
    sentence_break = r"[.!?;]\s+|\n"
    before = re.split(sentence_break, text[max(0, m.start() - 60): m.start()])[-1]  # same sentence only
    best, kind = -1, None
    for rx, k in ((_DELIVERY_KW, "delivery"), (_WARRANTY_KW, "warranty")):
        for hit in rx.finditer(before):
            if hit.start() > best:
                best, kind = hit.start(), k
    if kind:
        return kind
    after = re.split(sentence_break, text[m.end(): m.end() + 24])[0]
    if _WARRANTY_KW.search(after):
        return "warranty"
    if _DELIVERY_KW.search(after):
        return "delivery"
    return None
