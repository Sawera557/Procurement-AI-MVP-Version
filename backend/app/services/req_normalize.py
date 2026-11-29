"""Structured requirement extraction helpers: label, value, unit, operator and priority for every requirement.

A bare extracted value ("3 Units", "500000", "30 Dec 2026", "Minimum 10 bar") means nothing on its own. This module turns
each raw requirement into {label, value, unit, operator, priority, normalized, issues} using deterministic rules (so it
works with no LLM), merges in whatever labelled fields an LLM supplied, de-duplicates, and validates the result so the
manager sees exactly what is unclear instead of a bare number.
"""
import re
from datetime import date, datetime, timezone

PRIORITIES = ("mandatory", "preferred", "info")
OPERATORS = (">=", "<=", "=", "")

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_NUM = r"\d[\d,]*(?:\.\d+)?"
_SNUM = r"(?<![\w.])[-+−]?\d[\d,]*(?:\.\d+)?"  # signed: "-20 degC" keeps its minus

_DATE_DMY_TEXT = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
_DATE_MDY_TEXT = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DATE_SLASH = re.compile(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b")

_CURRENCY = [("GBP", r"GBP|£|pounds?"), ("USD", r"USD|US\$|\$|dollars?"), ("EUR", r"EUR|€|euros?"),
             ("AED", r"AED|dirhams?"), ("PKR", r"PKR|Rs\.?|rupees?")]
_MONEY = re.compile(rf"(?P<pre>GBP|£|USD|US\$|\$|EUR|€|AED|PKR|Rs\.?)?\s?(?P<num>{_NUM})\s?(?P<mult>k|m|million|thousand)?\s?"
                    r"(?P<post>GBP|USD|EUR|AED|PKR|pounds?|dollars?|euros?)?", re.I)

# unit -> (label, canonical unit)
_L, _R = r"(?<![A-Za-z])", r"(?![A-Za-z])"
_UNITS: list[tuple[re.Pattern, str, str]] = [
    (re.compile(r"(kwh/nm3|kwh/nm³)", re.I), "Specific energy use", "kWh/Nm3"),
    (re.compile(r"(mg/nm3|mg/nm³)", re.I), "Concentration", "mg/Nm3"),
    (re.compile(r"(nm3/h|nm³/h)", re.I), "Flow rate", "Nm3/h"),
    (re.compile(_L + r"(kv|kilovolts?)" + _R, re.I), "Voltage", "kV"),
    (re.compile(r"(m3/h(?:our|r)?|m\u00b3/h(?:our|r)?|cubic metres? per hour)", re.I), "Flow rate", "m3/h"),
    (re.compile(r"(l/s|l/min|lpm|litres? per (?:second|minute))", re.I), "Flow rate", "l/min"),
    (re.compile(_L + r"(bara|barg|bar|psi|mpa|kpa)" + _R, re.I), "Operating pressure", "bar"),
    (re.compile(r"(\u00b0\s?c|deg(?:rees)?\s?c" + _R + r"|celsius)", re.I), "Operating temperature", "\u00b0C"),
    (re.compile(_L + r"(kw|kilowatts?)" + _R, re.I), "Power", "kW"),
    (re.compile(_L + r"(hp|horsepower)" + _R, re.I), "Power", "hp"),
    (re.compile(_L + r"(rpm)" + _R, re.I), "Rotational speed", "rpm"),
    (re.compile(_L + r"(volts?|v)" + _R, re.I), "Voltage", "V"),
    (re.compile(_L + r"(hz)" + _R, re.I), "Frequency", "Hz"),
    (re.compile(_L + r"(mm|millimet(?:er|re)s?)" + _R, re.I), "Dimension", "mm"),
    (re.compile(_L + r"(kg|kilograms?)" + _R, re.I), "Weight", "kg"),
    (re.compile(_L + r"(db\(a\)|dba|db)" + _R, re.I), "Noise level", "dB(A)"),
    (re.compile(_L + r"(metres?|meters?)" + _R, re.I), "Length", "m"),
    (re.compile(r"((?:vol|wt|mol)?\s?%)", re.I), "Percentage", "%"),
]
_QTY = re.compile(rf"(?P<n>{_NUM})\s*(?P<u>units?|pcs?|pieces?|sets?|nos\.?|items?|pumps?|lots?)\b", re.I)
_QTY_LEAD = re.compile(rf"\b(?:quantity|qty|supply of|supply|provide|deliver|order of|total of)\s*(?:of|:)?\s*(?P<n>{_NUM})\b", re.I)
_DURATION = re.compile(r"(\d+(?:\.\d+)?)\s*[- ]?\s*(day|week|month|year)s?", re.I)
_MATERIAL = re.compile(
    r"\b(stainless[\s-]*steel|ss|aisi|duplex|super duplex|cast iron|ductile iron|bronze|carbon steel|hastelloy|titanium|"
    r"polypropylene|pvdf|ptfe|aluminium|aluminum|brass)\b[\s\-:]*((?:grade\s*)?\d{2,4}[a-z]?)?", re.I)
_CERT = re.compile(r"\b(ISO\s?\d{4,5}(?::\d{4})?|CE\b|UL\b|IEC\s?\d{3,6}|IECEx|PED\b|EN\s?\d{4,6}(?:-\d)?|ASME|API\s?\d+[A-Z]?|ATEX|RoHS|REACH)", re.I)

_MIN_WORDS = re.compile(r"\b(minimum|min\.?|at least|no less than|not less than|greater than|more than|above|over)\b|≥|>=", re.I)
_MAX_WORDS = re.compile(r"\b(maximum|max\.?|at most|up to|no more than|not more than|not exceed|must not exceed|"
                        r"less than|below|under|within|by)\b|≤|<=", re.I)
_EXACT_WORDS = re.compile(r"\b(exactly|equal to|of)\b", re.I)
_MANDATORY = re.compile(r"\b(shall|must|required|mandatory|essential|minimum|maximum|below|within\s+\d+|at least|not exceed|no more than|no less than)\b", re.I)
_PREFERRED = re.compile(r"\b(should|preferred|preferably|ideally|desirable|nice to have|optional|may)\b", re.I)


# --------------------------------------------------------------------------- small parsers
def _num(s: str) -> float:
    return float(s.replace(",", ""))


def parse_date(text: str) -> str | None:
    """First calendar date in the text as ISO yyyy-mm-dd, or None."""
    m = _DATE_ISO.search(text)
    if m:
        return _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _DATE_DMY_TEXT.search(text)
    if m and m.group(2)[:3].lower() in _MONTHS:
        return _safe_date(int(m.group(3)), _MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
    m = _DATE_MDY_TEXT.search(text)
    if m and m.group(1)[:3].lower() in _MONTHS:
        return _safe_date(int(m.group(3)), _MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    m = _DATE_SLASH.search(text)
    if m:  # day-first (UK)
        return _safe_date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def _safe_date(y: int, mth: int, d: int) -> str | None:
    try:
        return date(y, mth, d).isoformat()
    except ValueError:
        return None


def parse_money(text: str) -> dict | None:
    """{amount, currency|None} for the first plausible monetary figure."""
    best = None
    for m in _MONEY.finditer(text):
        raw = m.group("num")
        if not raw:
            continue
        has_cur = bool(m.group("pre") or m.group("post"))
        mult = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6}.get((m.group("mult") or "").lower(), 1)
        amount = _num(raw) * mult
        if not has_cur and amount < 1000:  # bare small numbers are quantities / specs, not money
            continue
        cur = None
        token = (m.group("pre") or m.group("post") or "")
        for code, rx in _CURRENCY:
            if re.fullmatch(rx, token, re.I):
                cur = code
                break
        cand = {"amount": amount, "currency": cur}
        if has_cur:
            return cand
        best = best or cand
    return best


def normalise_material(text: str) -> str | None:
    m = _MATERIAL.search(text)
    if not m:
        return None
    base = re.sub(r"[\s-]+", " ", m.group(1).lower()).strip()
    base = {"ss": "stainless steel", "aisi": "stainless steel"}.get(base, base)
    grade = (m.group(2) or "").lower().replace("grade", "").strip()
    return (base.capitalize() + (f" {grade.upper()}" if grade else "")).strip()


_NOT_MAX = re.compile(r"\b(?:not|no|never)\s+(?:to\s+)?(?:be\s+)?(?:more|greater|higher|larger|exceed|over|above)\b|\bmust not exceed\b|\bup to\b", re.I)
_NOT_MIN = re.compile(r"\b(?:not|no|never)\s+(?:to\s+)?(?:be\s+)?(?:fall|drop|go)?\s*(?:less|lower|fewer|below|under)\b|\bat least\b", re.I)


def _operator(text: str) -> str:
    if _NOT_MAX.search(text):
        return "<="
    if _NOT_MIN.search(text):
        return ">="
    if _MIN_WORDS.search(text):
        return ">="
    if _MAX_WORDS.search(text):
        return "<="
    return "="


def _priority(text: str, mandatory_hint) -> str:
    if re.search(r"\b(shall|must)\b", text, re.I):
        return "mandatory"
    if _PREFERRED.search(text):
        return "preferred"
    if mandatory_hint in (True, "true", "True", "yes", 1) or _MANDATORY.search(text):
        return "mandatory"
    return "info"


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


# --------------------------------------------------------------------------- per-item structuring
def structure(text: str, category: str = "technical", hint: dict | None = None) -> dict:
    """Return {label, value, unit, operator, priority, normalized, issues} for one requirement sentence.

    `hint` carries labelled fields from an LLM / NuExtract; they win over the rules when present."""
    hint = hint or {}
    t = text.strip()
    pm = re.match(r"^([A-Za-z][A-Za-z /()-]{2,40}):\s*(.+)$", t)  # "Delivery deadline: 30 Dec 2026"
    prefix_label = pm.group(1).strip() if pm else ""
    label = str(hint.get("label") or "").strip() or (prefix_label if len(prefix_label.split()) <= 6 else "")
    value = str(hint.get("value") or "").strip()
    unit = str(hint.get("unit") or "").strip()
    operator = str(hint.get("operator") or "").strip()
    norm: dict = {}
    operator = operator if operator in OPERATORS else ""

    money = parse_money(t) if category in ("budget", "commercial") or re.search(r"\b(budget|price|cost|value|£|\$|€)\b", t, re.I) else None
    deadline = parse_date(t)
    material = normalise_material(t)
    dur = _DURATION.search(t)
    qty = _QTY.search(t) or (_QTY_LEAD.search(t) if re.search(r"\b(quantity|qty|supply|units?)\b", t, re.I) else None)

    if category == "budget" and money:
        label = label or "Budget ceiling"
        value = value or f"{money['amount']:.0f}"
        unit = unit or (money["currency"] or "")
        operator = operator or "<="
        norm = {"kind": "money", "amount": money["amount"], "currency": money["currency"]}
    elif deadline and (category in ("delivery", "other", "commercial") or re.search(r"deadline|deliver|complet|by\b|before|no later", t, re.I)):
        label = label or ("Delivery deadline" if category == "delivery" or re.search(r"deliver", t, re.I) else "Deadline")
        value = value or deadline
        operator = operator or "<="
        norm = {"kind": "date", "date": deadline}
    elif category == "delivery" and dur:
        n, u = float(dur.group(1)), dur.group(2).lower()
        days = int(n * {"day": 1, "week": 7, "month": 30, "year": 365}[u])
        label = label or "Delivery lead time"
        value = value or str(days)
        unit = unit or "days"
        operator = operator or "<="
        norm = {"kind": "duration", "days": days}
    elif category == "warranty" and dur:
        n, u = float(dur.group(1)), dur.group(2).lower()
        months = round(n * {"day": 1 / 30, "week": 1 / 4.3, "month": 1, "year": 12}[u])
        label = label or "Warranty period"
        value = value or str(months)
        unit = unit or "months"
        operator = operator or ">="
        norm = {"kind": "duration", "months": months}
    elif category == "certification" or (_CERT.search(t) and not _units_hit(t)):
        certs = sorted({re.sub(r"\s+", " ", c.strip()) for c in _CERT.findall(t)})
        if certs:
            label = label or "Certification"
            value = value or ", ".join(certs)
            norm = {"kind": "certifications", "values": certs}
    elif qty and not _units_hit(t):
        label = label or "Quantity"
        value = value or str(int(_num(qty.group("n"))) if _num(qty.group("n")).is_integer() else _num(qty.group("n")))
        unit = unit or re.sub(r"s$", "", qty.groupdict().get("u") or "unit").lower() + ("s" if _num(qty.group("n")) != 1 else "")
        norm = {"kind": "quantity", "amount": _num(qty.group("n"))}
    else:
        u = _units_hit(t)
        if u:
            ulabel, ucanon, m = u
            before = t[:m.start()]
            nums = re.findall(_SNUM, before[-30:])
            if nums:
                n = _num(nums[-1].replace("−", "-").lstrip("+"))
                rng = _range_before(t, m)
                if ucanon == "bar":
                    n = _pressure_to_bar(n, m.group(0))
                if not label and ulabel in ("Percentage", "Length", "Dimension"):
                    ph = re.match(r"^(?:minimum|maximum|min\.?|max\.?)?\s*([A-Za-z][A-Za-z ]{3,40}?)\s+(?:should|must|shall|of|is|at)\b", t, re.I)
                    label = ph.group(1).strip().capitalize() if ph else ""
                if not label:  # "CH4 minimum 96 vol%" -> label "CH4"
                    lm = re.match(r"^([A-Za-z][A-Za-z0-9 ]{1,45}?)\s+(?:minimum|maximum|min\.?|max\.?|at least|up to)\b", t, re.I)
                    label = re.sub(r"\s+(?:of|is|are|at|be|must|should|shall|to|with)$", "", lm.group(1).strip(), flags=re.I) if lm else ""
                label = label or ulabel
                value = value or (str(int(n)) if float(n).is_integer() else f"{n:g}")
                unit = unit or ucanon
                operator = operator or _operator(t)
                norm = {"kind": "measurement", "amount": n, "unit": ucanon}
                if rng:  # a stated range: keep both ends, no single-value constraint
                    value = f"{rng[0]:g} to {rng[1]:g}"
                    operator = ""
                    norm = {"kind": "range", "low": rng[0], "high": rng[1], "unit": ucanon}
        if not norm and material:
            label = label or "Material"
            value = value or material
            operator = operator or "="
            norm = {"kind": "material", "value": material}

    if not norm and pm and prefix_label == label:  # "Rated Flow: 100 m3/hour" style rows keep the document's own label
        rest = pm.group(2).strip()
        mm = re.match(rf"^(?:(?P<w>minimum|min\.?|maximum|max\.?|up to|at least)\s+)?(?P<n>{_NUM})\s*(?P<u>[^\d\s;,][^\s;,]*)?", rest, re.I)
        if mm:
            n = _num(mm.group("n"))
            value = value or (str(int(n)) if n.is_integer() else f"{n:g}")
            unit = unit or (mm.group("u") or "").rstrip(".")
            w = (mm.group("w") or "").lower()
            operator = operator or (">=" if w.startswith(("min", "at least")) else "<=" if w.startswith(("max", "up to")) else _operator(rest) if _operator(rest) != "=" else "")
            norm = {"kind": "measurement", "amount": n, "unit": unit}
        else:
            value = value or rest
            if re.search(r"\b(or higher|or above|or better|minimum)\b", rest, re.I):
                operator = operator or ">="
                value = re.sub(r"\s*\b(or higher|or above|or better|minimum)\b", "", value, flags=re.I).strip()
            norm = {"kind": "text", "value": rest}
    if material and not norm:
        norm = {"kind": "material", "value": material}
        label, value = label or "Material", value or material
    if not label and prefix_label:
        label = prefix_label[:1].upper() + prefix_label[1:]
    if not label:
        label = {"technical": "Technical requirement", "budget": "Budget", "delivery": "Delivery", "warranty": "Warranty",
                 "certification": "Certification", "commercial": "Commercial term"}.get(category, "Requirement")
        generic = True
    else:
        generic = False

    pr = hint.get("priority") if hint.get("priority") in PRIORITIES else _priority(t, hint.get("mandatory"))
    if pr == "info" and norm.get("kind") == "date":
        pr = "mandatory"  # a stated deadline is a commitment, not background information
    issues = validate_one({"label": label, "value": value, "unit": unit, "operator": operator, "norm": norm,
                           "category": category, "generic": generic, "text": t})
    return {"label": label, "value": value, "unit": unit, "operator": operator, "priority": pr, "normalized": norm, "issues": issues}


def _pressure_to_bar(n: float, raw: str) -> float:
    r = raw.lower()
    if "psi" in r:
        return round(n * 0.0689476, 3)
    if "mpa" in r:
        return n * 10
    if "kpa" in r:
        return n / 100
    return n


def _units_hit(t: str):
    """The unit that has a number right before it and comes FIRST in the sentence ("-8 degC at 70 bar" is a temperature)."""
    best = None
    for rx, label, canon in _UNITS:
        m = rx.search(t)
        if m and re.search(_NUM + r"\s*" + re.escape(m.group(0)), t, re.I) and (best is None or m.start() < best[2].start()):
            best = (label, canon, m)
    return best


def _range_before(t: str, m) -> tuple[float, float] | None:
    """"52 to 62 vol%" / "-20 degC to +40 degC": both ends of a stated range around the first unit hit."""
    seg = t[max(0, m.start() - 40): m.end() + 24]
    r = re.search(rf"({_SNUM})\s*(?:{re.escape(m.group(0))})?\s*(?:to|–|—|-)\s*({_SNUM})", seg, re.I)
    if not r:
        return None
    lo, hi = _num(r.group(1).replace("−", "-")), _num(r.group(2).replace("−", "-"))
    return (lo, hi) if lo is not None and hi is not None and lo < hi else None


def validate_one(s: dict) -> list[str]:
    """Why a manager cannot trust this requirement yet."""
    issues: list[str] = []
    norm, cat = s["norm"], s["category"]
    if s.get("generic") and not norm and len(s.get("text", "").split()) <= 4:
        issues.append("Label unclear: could not tell what this value refers to")
    kind = norm.get("kind")
    if kind == "money" and not norm.get("currency"):
        issues.append("Currency missing: state GBP, USD, EUR, ...")
    if cat == "budget" and not norm:
        issues.append("Budget amount not found in the text")
    if kind == "measurement" and not s.get("unit"):
        issues.append("Unit missing")
    if kind == "date":
        try:
            if date.fromisoformat(norm["date"]) < datetime.now(timezone.utc).date():
                issues.append("Deadline is in the past")
        except ValueError:
            issues.append("Date could not be read")
    if kind in ("measurement", "money", "duration") and not s.get("operator") and kind != "duration":
        issues.append("Not clear whether this is a minimum, a maximum or an exact value")
    return issues


# --------------------------------------------------------------------------- collection level
def dedupe_key(label: str, value: str, unit: str, text: str) -> str:
    base = f"{_slug(label)}|{_slug(value)}|{_slug(unit)}" if value else _slug(text)
    return base


def _material_family(r: dict) -> str | None:
    return r["normalized"].get("value") if r.get("normalized", {}).get("kind") == "material" else None


def _canon_unit(u: str) -> str:
    return re.sub(r"^(?:vol|wt|mol)\s*", "", re.sub(r"\(g\)|\(a\)", "", (u or "").lower())).strip()


def _label_words(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", s.lower()) if w not in ("with", "that", "from", "this", "shall", "must", "maximum", "minimum")}


def dedupe_and_validate(items: list[dict]) -> list[dict]:
    """Merge duplicates (same label+value, or the same material written differently) and flag conflicting values."""
    out: list[dict] = []
    seen: dict[str, dict] = {}
    for it in items:
        key = dedupe_key(it["label"], it["value"], it["unit"], it["text"])
        mat = _material_family(it)
        if mat:
            generic = _slug(it["label"]) == "material"
            key = f"material|{_slug(mat)}" if generic else f"material|{_slug(it['label'])}|{_slug(mat)}"
            if generic and any(k.startswith("material|") and k.endswith(_slug(mat)) for k in seen):
                key = next(k for k in seen if k.startswith("material|") and k.endswith(_slug(mat)))
        if key not in seen and it["value"] and it["normalized"].get("kind") in ("measurement", "range", "quantity"):
            # same number + unit family under a differently worded label ("content range" vs "content"): one requirement
            cu, words = _canon_unit(it["unit"]), _label_words(it["label"] + " " + it["text"][:60])
            for k, other in seen.items():
                if (other["value"] == it["value"] and _canon_unit(other["unit"]) == cu and other["normalized"].get("kind") == it["normalized"].get("kind")
                        and words & _label_words(other["label"] + " " + other["text"][:60])):
                    key = k
                    break
        if key in seen:
            keep = seen[key]
            keep["duplicates"] = keep.get("duplicates", 0) + 1
            if it["priority"] == "mandatory":  # the strongest wording wins
                keep["priority"] = "mandatory"
            if len(it["text"]) > len(keep["text"]):
                keep["text"] = it["text"]
            continue
        seen[key] = it
        out.append(it)
    by_label: dict[str, list[dict]] = {}
    for it in out:
        if it["normalized"].get("kind") in ("measurement", "money", "date"):
            by_label.setdefault(_slug(it["label"]), []).append(it)
    for group in by_label.values():
        vals = sorted({f"{g['value']} {g['unit']}".strip() for g in group})
        if len({(g["value"], g["unit"], g["operator"]) for g in group}) > 1:
            for g in group:
                g["issues"] = list(g["issues"]) + [f"Conflicts with another '{g['label']}' value ({' vs '.join(vals)}), confirm which applies"]
    # same quantity under the same name but different numbers ("Design pressure" 70 bar vs "Design pressure (reference)" 100 bar). Only rows with
    # DIFFERENT source sentences count, and min/max pairs of one range ("-20 to +60") never conflict with each other.
    def base(label):
        return re.sub(r"\s*\([^)]*\)", "", label or "").strip().lower()
    groups: dict[tuple, list[dict]] = {}
    for it in out:
        lab = base(it["label"])
        if it["normalized"].get("kind") in ("measurement", "range") and it["value"] and lab and not re.search(r"\b(min|max|minimum|maximum)\b", lab):
            groups.setdefault((lab, _slug(it["unit"])), []).append(it)
    for (lab, _), group in groups.items():
        if len({re.sub(r"\W+", "", g["text"].lower()) for g in group}) < 2:
            continue
        vals = sorted({g["value"] for g in group})
        if len(vals) > 1:
            for it in group:
                msg = f"Conflicts with another '{lab}' value ({' vs '.join(vals)}), confirm which applies"
                if msg not in it["issues"] and not any(i.startswith("Conflicts with another") for i in it["issues"]):
                    it["issues"] = list(it["issues"]) + [msg]
    return out


def constraint_for(s: dict) -> dict:
    """A machine-checkable constraint for the quote comparison, when the value is numeric and the direction is clear."""
    n = s["normalized"]
    kind = n.get("kind")
    if kind == "measurement" and s["operator"] in (">=", "<="):
        return {"field": _slug(s["label"]) + "_" + _slug(n["unit"]), "op": "min" if s["operator"] == ">=" else "max", "value": n["amount"]}
    if kind == "quantity":
        return {"field": "quantity", "op": "min", "value": n["amount"]}
    return {}
