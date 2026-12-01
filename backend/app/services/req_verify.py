"""Extraction safety nets. Three independent checks run on every extraction, whatever produced it (NuExtract, LLM or rules):

1. exact scan   - every source line with a number+unit or a standard/certificate code must be represented in the result;
                  a line whose numbers or codes are missing is added (rule-based, so nothing is lost when a model skips it).
2. grounding    - each extracted value, number and wording must be found in the source text; otherwise the requirement is flagged.
3. LLM review   - a second model call re-reads the source against the extracted list and says correct / incorrect per item,
                  quoting the source. A correction or an added requirement is only accepted when its quote is in the source."""
import logging
import re

from .. import llm
from ..config import get_settings

log = logging.getLogger(__name__)
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_UNIT_WORDS = (r"%|nm3/h|nm³/h|m3/h|mg/nm3|kwh/nm3|bar|barg|kv|kw|mw|°\s?c|degc|kg|mm|ppm|hz|hours?|h\b|months?|years?|days?|weeks?|"
               r"v\b|vol|mpa|kpa|psi")
SPEC_LINE = re.compile(rf"\d[\d,.]*\s?[\s-]?(?:{_UNIT_WORDS})|\bquantity\b[^.\n]*\d|\b(?:IEC\s?\d+|IECEx|ATEX|PED\b|EN\s?\d{{4,}}|ISO\s?\d{{3,}}|API\s?\d+|ASME|SIL\s?\d?|CE marking)", re.I)
_STD = re.compile(r"\b(IEC\s?\d+|IECEx|ATEX|PED|EN\s?\d{4,}|ISO\s?\d{3,}|API\s?\d+|ASME|CE)\b", re.I)


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9.%]+", "", (s or "").lower())


def tokens(s: str) -> set[str]:
    """Numbers (1,200 -> 1200) and standard codes (IEC 62443 -> iec62443) in a piece of text."""
    out = {n.replace(",", "").rstrip(".") for n in _NUM.findall(s or "")}
    out |= {re.sub(r"\s+", "", m.group(0)).lower() for m in _STD.finditer(s or "")}
    return {t for t in out if t}


def _lines(text: str) -> list[str]:
    out = []
    for raw in (text or "").splitlines():
        line = re.sub(r"^\s*#+\s*", "", raw)
        line = re.sub(r"^\s*(?:[-*•●]\s*)?(?:\d+[.)]\s+)?", "", line).strip()
        for part in re.split(r";\s+(?=[A-Za-z])", line):
            if len(part) >= 8 and SPEC_LINE.search(part):
                out.append(part.strip())
    return out


def uncovered_lines(source: str, items: list[dict]) -> list[str]:
    """Source spec lines whose numbers / codes are not all present in the extracted requirements."""
    per_item = []
    for it in items:
        own = tokens(" ".join(str(it.get(k) or "") for k in ("value", "label")))
        text = str(it.get("text") or "")
        # a sentence holding several numbers ("11 kV ...; dew point -40 degC") only claims what its own value field carries
        per_item.append(own if len(SPEC_LINE.findall(text)) > 1 and own else own | tokens(text) | tokens(str(it.get("excerpt") or "")))
    missing = []
    for line in _lines(source):
        need = tokens(line)
        # one extracted requirement must carry ALL of the line's numbers and codes (a stray "72" elsewhere does not count)
        if need and not any(need <= have for have in per_item):
            missing.append(line)
    return missing


def ground(structured: list[dict], source: str, check_wording: bool = True) -> int:
    """Flag extracted values that the source text does not contain. Returns how many were flagged."""
    src_sq, src_tok, n = squash(source), tokens(source), 0
    for s in structured:
        norm = s.get("normalized") or {}
        kind = norm.get("kind")
        flags = []
        if check_wording and squash(s.get("text", "")) and squash(s["text"]) not in src_sq:
            flags.append("Wording is not a verbatim quote of the document, check it against the source")
        val = str(s.get("value") or "")
        if val and kind not in ("duration", "date", "money") and _NUM.fullmatch(val.replace(" ", "")):
            if val.replace(",", "") not in src_tok:
                flags.append(f"Value {val} was not found in the source document")
        if flags:
            s["issues"] = list(s.get("issues") or []) + [f for f in flags if f not in (s.get("issues") or [])]
            n += 1
        s.setdefault("normalized", {})
        if isinstance(s["normalized"], dict):
            s["normalized"].setdefault("verification", {"grounded": not flags})
    return n


REVIEW_SYSTEM = ("You are a meticulous technical reviewer checking an extraction against its source document. "
                 "Judge only from the document. Quote the source exactly; never paraphrase a quote. Never invent requirements.")


REVIEW_BATCH = 18  # requirements checked per model call: a long list in one call means minutes of generation, small batches run side by side


def llm_review(source: str, structured: list[dict]) -> dict:
    """Second-pass review. Mutates `structured` (flags / corrections) and returns {status, confirmed, corrected, disputed, added: [...]}.
    A long list is checked in batches at the same time; only the first batch is asked for requirements the list is missing."""
    if len(structured) <= REVIEW_BATCH:
        return _review_one(source, structured)
    import threading
    from concurrent.futures import ThreadPoolExecutor, wait
    batches = [structured[i:i + REVIEW_BATCH] for i in range(0, len(structured), REVIEW_BATCH)]
    cancelled = threading.Event()
    ex = ThreadPoolExecutor(max_workers=min(len(batches), 4))
    futs = [ex.submit(_review_one, source, b, i == 0, cancelled) for i, b in enumerate(batches)]
    done, late = wait(futs, timeout=get_settings().review_budget_seconds)
    cancelled.set()  # batches still running must not touch the list any more
    ex.shutdown(wait=False, cancel_futures=True)
    reports = [f.result() for f in done if not f.exception()]
    total = {"status": "failed" if not late else "timeout", "confirmed": 0, "corrected": 0, "disputed": 0, "added": []}
    for r in reports:
        if r["status"] == "done" and total["status"] == "failed":
            total["status"] = "done"
        for k in ("confirmed", "corrected", "disputed", "unverified"):
            if r.get(k):
                total[k] = total.get(k, 0) + r[k]
        total["added"] += r["added"]
    return total


def _review_one(source: str, structured: list[dict], ask_missing: bool = True, cancelled=None) -> dict:
    report = {"status": "skipped", "confirmed": 0, "corrected": 0, "disputed": 0, "added": []}
    if not structured or not llm.available():
        return report
    listing = [{"id": i, "label": s["label"], "value": s["value"], "unit": s["unit"], "operator": s["operator"],
                "priority": s["priority"], "text": s["text"]} for i, s in enumerate(structured)]
    res = llm.complete_json(
        REVIEW_SYSTEM,
        "Check each extracted requirement against the DOCUMENT. For every id answer whether label, value, unit, operator "
        "(>= minimum, <= maximum, = exact) and priority (mandatory|preferred|info) are right. "
        + ("Then list requirements with a number, unit, standard or certificate that the document states but the list lacks.\n"
           if ask_missing else 'Return an empty "missing" list.\n') +
        "Return JSON: {\"verdicts\":[{\"id\":int,\"status\":\"correct\"|\"incorrect\",\"evidence\":str (exact quote from the document),"
        "\"fix\":{\"label\":str,\"value\":str,\"unit\":str,\"operator\":str,\"priority\":str}|null,\"reason\":str}],"
        "\"missing\":[{\"text\":str (exact sentence from the document),\"category\":str,\"label\":str,\"value\":str,\"unit\":str,"
        "\"operator\":str,\"priority\":str}]}\n\nEXTRACTED:\n" + __import__("json").dumps(listing, ensure_ascii=False)
        + "\n\nDOCUMENT:\n" + source[:30000], tier="strong")
    if cancelled is not None and cancelled.is_set():  # the time box ended while we waited for the model: leave the list as it is
        report["status"] = "skipped"
        return report
    if not isinstance(res, dict):
        report["status"] = "failed"
        return report
    src_sq = squash(source)
    seen = set()
    for v in res.get("verdicts") or []:
        try:
            i = int(v.get("id"))
        except (TypeError, ValueError):
            continue
        if not 0 <= i < len(structured) or i in seen:
            continue
        seen.add(i)
        s = structured[i]
        norm = s.setdefault("normalized", {})
        ver = norm.setdefault("verification", {}) if isinstance(norm, dict) else {}
        quoted = squash(str(v.get("evidence") or "")) and squash(str(v.get("evidence"))) in src_sq
        if v.get("status") == "correct" and quoted:
            ver.update(by="llm", status="confirmed")
            report["confirmed"] += 1
            continue
        fix = v.get("fix") if isinstance(v.get("fix"), dict) else None
        if v.get("status") == "incorrect" and fix and quoted and tokens(str(fix.get("value") or "")) <= tokens(str(v.get("evidence"))) | {""}:
            was = f"{s['value']} {s['unit']}".strip()
            for k in ("label", "value", "unit", "operator", "priority"):
                if fix.get(k) not in (None, ""):
                    s[k] = str(fix[k])
            s["issues"] = list(s.get("issues") or []) + [f"Corrected by reviewer (was '{was}'): {str(v.get('reason') or '')[:120]}"]
            ver.update(by="llm", status="corrected")
            report["corrected"] += 1
        elif v.get("status") == "correct":  # said correct but its evidence is not a verbatim quote: unverified, not wrong
            s["issues"] = list(s.get("issues") or []) + ["Reviewer agreed but its quote was not found in the source: check manually"]
            ver.update(by="llm", status="unverified")
            report["unverified"] = report.get("unverified", 0) + 1
        else:
            why = str(v.get("reason") or "no reason given")
            s["issues"] = list(s.get("issues") or []) + [f"Reviewer disputes this value: {why[:140]}"]
            ver.update(by="llm", status="disputed")
            report["disputed"] += 1
    for m in res.get("missing") or []:
        text = str(m.get("text") or "").strip()
        if text and squash(text) in src_sq and tokens(text):
            report["added"].append(m)
    report["status"] = "done"
    return report
