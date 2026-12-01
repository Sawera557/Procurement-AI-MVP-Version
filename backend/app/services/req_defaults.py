"""Which requirements should start ticked as NON-NEGOTIABLE. A non-negotiable is a pass/fail gate: a supplier that misses one is marked as failing and
capped in the ranking, so ticking every "shall" in a long specification leaves nothing to compare. The suggestion is a starting point the manager
can change; every row says why it was or was not suggested."""
import re

GATE_CATEGORIES = ("technical", "warranty", "delivery", "budget")
# lines that describe the site, the feed gas or the design basis GMT gives the supplier: inputs, not something the supplier must deliver
INPUT_CUES = re.compile(r"\b(raw (?:bio)?gas|feed(?:stock)?|typical|design (?:point|basis|margin|life)|ambient|climate|about|approx\w*|"
                        r"normal cubic|expansion|reserves?|layout|definition|digestion|digestate)\b", re.I)
HAS_NUMBER = re.compile(r"\d")
GUARANTEE_CUES = re.compile(r"[≥≤<>]|\b(at least|not exceed|no more than|minimum|maximum|up to|below|above|within|guarantee\w*)\b", re.I)
TBC = re.compile(r"\[\s*(?:TBC|TBD)[^\]]*\]|\b(?:TBC|TBD)\b", re.I)


def suggest(category: str, text: str, mandatory: bool, priority: str = "", constraint: dict | None = None, issues: list | None = None,
            value: str = "") -> dict:
    """{"suggested": bool, "reason": str} for one requirement."""
    issues = issues or []
    if not mandatory:  # `mandatory` already mirrors the extracted priority; rows the manager added are mandatory with the default priority
        return {"suggested": False, "reason": "A preference or information, not a must-have in the document"}
    if TBC.search(text or "") or any(str(i).startswith("To be confirmed") for i in issues):
        return {"suggested": False, "reason": "The value is still to be confirmed by GMT, so it cannot be checked yet"}
    if category == "certification":
        return {"suggested": True, "reason": "A required standard or certificate"}
    if category not in GATE_CATEGORIES:
        return {"suggested": False, "reason": "Commercial or background wording: negotiate it rather than disqualify on it"}
    if INPUT_CUES.search(text or ""):
        return {"suggested": False, "reason": "Describes the site, the feed or the design basis, not what the supplier must deliver"}
    if category in ("delivery", "warranty", "budget") and HAS_NUMBER.search(text or ""):
        return {"suggested": True, "reason": "A hard limit that a quotation can be checked against"}
    if HAS_NUMBER.search(text or "") and (GUARANTEE_CUES.search(text or "") or (constraint or {}).get("field") or HAS_NUMBER.search(value or "")):
        return {"suggested": True, "reason": "A measurable performance limit the supplier must meet"}
    return {"suggested": False, "reason": "No measurable limit, so there is nothing to pass or fail"}


def for_requirement(r) -> dict:
    return suggest(r.category, r.text, bool(r.mandatory), r.priority or "", r.constraint, r.issues, r.value or "")
