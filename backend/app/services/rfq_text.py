"""What vendors are allowed to read, and what the manager must confirm first.
- rfq_line(): a clean, LABELLED line for the RFQ ("Maximum no-load loss: 14 kW"), never a raw table row or a colleague's aside.
- uncertain_reason(): why a requirement must NOT go to vendors yet (hedged wording, two conflicting values, disputed or unreadable value).
These feed the RFQ drafts and the manager's clarification questions, so both always agree."""
import re

HEDGE = re.compile(r"\b(i think|i guess|not sure|need to check|to be checked|tbc|maybe|might be|probably|roughly|about|approx\w*|around|"
                   r"could be more|haven'?t cleared|not cleared|some kind of|a couple of)\b", re.I)
INTERNAL = re.compile(r"\b(internal|do not disclose|not for vendors|confidential|our budget|approved project budget|liquidated damages)\b", re.I)
GENERIC = {"", "technical requirement", "requirement", "certification", "percentage", "commercial term", "warranty", "delivery"}
DIRECTION = {">=": "minimum", "<=": "maximum"}


REFERENCE = re.compile(r"\b(reference|annex|appendix|previous project|for information only)\b", re.I)
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def uncertain_reason(r) -> str | None:
    """None when the requirement is clean enough to send; otherwise a short reason for the manager."""
    if REFERENCE.search(f"{r.label or ''} {r.text or ''}") and "references required" not in (r.text or "").lower():
        return "this looks like reference data from an annex or an old project, not a requirement for this purchase"
    issues = " ".join(r.issues or [])
    if "Conflicts with" in issues:
        return "two different values are stated"
    if "disputes" in issues or "could not confirm" in issues:
        return "the value could not be confirmed against the document"
    if HEDGE.search(r.text or "") and r.category in ("technical", "delivery", "warranty", "certification", "budget"):
        return "the author is not sure of this value"
    if r.category in ("delivery",) and not (r.value or "").strip() and not re.search(r"\d", r.text or ""):
        return "no date or lead time is given"
    return None


def _cells(text: str) -> str:
    """'| Maximum load loss | 120 kW | The manufacturer must...' -> 'Maximum load loss: 120 kW' (the label and its value, nothing else)."""
    parts = [p.strip() for p in str(text).split("|") if p.strip()]
    if len(parts) >= 2:
        return f"{parts[0]}: {parts[1]}"
    return parts[0] if parts else ""


# A price ceiling / budget is GMT's internal limit: it decides whom we shortlist, but must never be written into a vendor email.
BUDGETISH = re.compile(r"\b(budget|price|cost|spend|ceiling)\b.{0,60}\b(exceed|maximum|max|not more than|no more than|up to|under|below|limit|cap)\b|"
                       r"\b(exceed|maximum|max|not more than|no more than|up to|under|below|limit|cap)\b.{0,60}\b(budget|price|cost|spend)\b|"
                       r"\b(budget|total price|total cost)\b", re.I)


def is_internal_commercial(r) -> bool:
    return (getattr(r, "category", "") or "") == "budget" or bool(BUDGETISH.search(f"{r.label or ''} {r.text or ''}"))


def rfq_line(r) -> str | None:
    if INTERNAL.search(r.text or "") or is_internal_commercial(r) or uncertain_reason(r):
        return None
    label, value, unit = (r.label or "").strip(), (r.value or "").strip(), (r.unit or "").strip()
    if label.lower() not in GENERIC and value and not value.lower() == "required":
        if DATE.match(value):
            return f"{label}: {'no later than ' if r.operator == '<=' else ''}{value}"
        direction = DIRECTION.get(r.operator or "", "")
        return f"{label}: {direction + ' ' if direction else ''}{value}{' ' + unit if unit and unit not in value and any(ch.isdigit() for ch in value) else ''}"
    text = _cells(r.text) if "|" in (r.text or "") else re.sub(r"\s+", " ", (r.text or "").strip())
    return text or None


def rfq_lines(reqs) -> list[str]:
    seen, out = set(), []
    for r in reqs:
        line = rfq_line(r)
        key = re.sub(r"[^a-z0-9]", "", (line or "").lower())
        if line and key not in seen:
            seen.add(key)
            out.append(f"- {line}")
    return out


def describe(r) -> str:
    """One clear line for the MANAGER (unlike rfq_line it keeps uncertain rows): 'Design pressure: 70 bar' or the sentence itself."""
    label, value, unit = (r.label or "").strip(), (r.value or "").strip(), (r.unit or "").strip()
    if label.lower() not in GENERIC and value:
        if DATE.match(value):
            return f"{label}: {'no later than ' if r.operator == '<=' else ''}{value}"
        direction = DIRECTION.get(r.operator or "", "")
        return f"{label}: {direction + ' ' if direction else ''}{value}{' ' + unit if unit and unit not in value and any(ch.isdigit() for ch in value) else ''}"
    text = _cells(r.text) if "|" in (r.text or "") else re.sub(r"\s+", " ", (r.text or "").strip())
    return text[:140]
