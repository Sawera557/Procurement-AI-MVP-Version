"""Requirement extraction: NuExtract (if configured) -> Claude -> regex heuristics. Long docs go through retrieval."""
import json
import logging
import re
import threading
import time

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..config import get_settings
from ..models import Document, Project, Requirement
from .compliance import infer_constraint
from . import req_normalize, req_verify, rfq_text
from .documents import search_chunks

log = logging.getLogger(__name__)
CATEGORIES = ["technical", "budget", "delivery", "warranty", "certification", "commercial", "other"]
RETRIEVAL_QUERIES = [
    "shall must mandatory required minimum maximum specification",
    "delivery lead time schedule deadline",
    "warranty guarantee support maintenance",
    "certification ISO compliance standard approved",
    "budget price cost cap payment terms",
    "quantity capacity dimensions performance tolerance",
]
NUEXTRACT_TEMPLATE = {"requirements": [{"text": "verbatim-string", "category": "string", "label": "string", "value": "string",
                                        "unit": "string", "operator": "string", "mandatory": "string"}]}


_nx_projects: dict[str, str] = {}


def _nx_headers() -> dict:
    return {"Authorization": f"Bearer {get_settings().nuextract_api_key}"}


def _nx_project(name: str, template: dict) -> str:
    """Find (by name) or create the NuExtract structured-extraction project that holds this template."""
    if name in _nx_projects:
        return _nx_projects[name]
    base = get_settings().nuextract_base_url.rstrip("/")
    for p in httpx.get(f"{base}/api/structured-extraction", headers=_nx_headers(), timeout=30).json():
        if p.get("name") == name:
            _nx_projects[name] = p["id"]
            return p["id"]
    r = httpx.post(f"{base}/api/structured-extraction", headers=_nx_headers(), timeout=30,
                   json={"name": name, "description": "Created by GMT Procurement AI", "template": template, "instructions": ""})
    r.raise_for_status()
    _nx_projects[name] = r.json()["id"]
    return _nx_projects[name]


def nuextract(text: str, template: dict, name: str = "gmt-procurement-requirements") -> dict | None:
    """NuExtract structured extraction: cloud platform (NUEXTRACT_API_KEY) or a self-hosted OpenAI-compatible endpoint."""
    s = get_settings()
    if s.nuextract_api_key and s.nuextract_base_url:
        try:
            base = s.nuextract_base_url.rstrip("/")
            pid = _nx_project(name, template)
            r = httpx.post(f"{base}/api/structured-extraction/{pid}/jobs/text", headers=_nx_headers(), timeout=60, json={"text": text})
            r.raise_for_status()
            job = r.json()["jobId"]
            for _ in range(60):
                st = httpx.get(f"{base}/api/jobs/{job}/status", headers=_nx_headers(), timeout=30).json()
                if st.get("status") == "completed":
                    res = httpx.get(f"{base}/api/structured-extraction/jobs/{job}", headers=_nx_headers(), timeout=30).json()
                    return res.get("result")
                if st.get("status") in ("failed", "cancelled", "error"):
                    return None
                time.sleep(1.5)
        except Exception as exc:
            log.warning("NuExtract cloud failed: %s", str(exc)[:200])
        return None
    if not s.nuextract_url:
        return None
    prompt = "<|input|>\n### Template:\n" + json.dumps(template, indent=4) + "\n### Text:\n" + text + "\n\n<|output|>"
    try:
        headers = {"Authorization": f"Bearer {s.nuextract_api_key}"} if s.nuextract_api_key else {}
        r = httpx.post(s.nuextract_url.rstrip("/") + "/chat/completions", headers=headers, timeout=120,
                       json={"model": s.nuextract_model, "temperature": 0, "max_tokens": 2000,
                             "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return llm.parse_json(r.json()["choices"][0]["message"]["content"])
    except Exception as exc:
        log.warning("NuExtract failed: %s", exc)
        return None


def _context_for(db: Session, project: Project, docs: list[Document], limit: int = 30000) -> tuple[str, int | None]:
    total = sum(len(d.text) for d in docs)
    if total <= limit:
        return "\n\n".join(f"### {d.filename}\n{d.text}" for d in docs), (docs[0].id if len(docs) == 1 else None)
    seen, parts = set(), []
    for q in RETRIEVAL_QUERIES:
        for c in search_chunks(db, project.id, q, k=6, document_ids=[d.id for d in docs]):
            if c.id not in seen:
                seen.add(c.id)
                parts.append((c.document_id, c.idx, c.text))
    parts.sort()
    return "\n---\n".join(p[2] for p in parts)[:limit], None


HEURISTIC_RULES = [
    ("certification", re.compile(r"\b(ISO\s?\d{4,5}|CE\b|UL\b|IEC\s?\d+|IECEx|PED\b|EN\s?\d{4,}|ATEX|RoHS|certif)", re.I)),
    ("warranty", re.compile(r"\b(warrant|guarantee|defects? liability)", re.I)),
    ("delivery", re.compile(r"\b(lead[- ]?time|deliver\w* (within|by|before|no later)|(delivery|shipping) (date|schedule|time|deadline|period)|within \d+ (days|weeks|months))", re.I)),
    ("budget", re.compile(r"\b(budget|price cap|maximum price|cost limit|cost ceiling|not exceed\s+(?:£|\$|€|gbp|usd|eur))", re.I)),
    ("commercial", re.compile(r"\b(payment terms|incoterm|penalt|liquidated|invoice|liability|indemnit|service credit|indexation|termination|"
                              r"contract term|prices? to be firm)", re.I)),
]
MANDATORY = re.compile(r"\b(shall|must|required|mandatory|minimum|maximum|below|within\s+\d+|at least|not exceed|no more than|essential)\b", re.I)


_SECTION = re.compile(r"^\d+\.\s+[A-Z][A-Za-z ,&/-]+$")
_TABLE_HDR = {"parameter", "requirement", "specification", "component", "required material", "item", "description"}
_BULLET = re.compile(r"^\s*(?:[\u25cf\u2022\u25aa\-*]|\d+[.)])\s*")


def _clean(line: str) -> str:
    return re.sub(r"^#+\s*", "", re.sub(r"[\u200b\u00a0]", " ", line).strip())  # markdown "## 2. Scope" -> "2. Scope"


def _sentences(par: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.;])\s+(?=[A-Z])", par) if x.strip()]


def heuristic_extract(text: str) -> list[dict]:
    """No-LLM fallback. Understands key/value tables ("Quantity" / "3 Units"), bullet lists under a lead-in line
    ("The supplier must provide:") and section headings, so values keep their labels."""
    # a spec typed as one paragraph ("1. The pump shall ... 2. Delivery must ...") is split into its numbered items first
    text = re.sub(r"(?<=[.;:!?])[ \t]+(?=\d{1,2}[.)][ \t]+[A-Z])", "\n", text)
    lines = [_clean(l) for l in text.splitlines()]
    lines = [l for l in lines if l]
    out, seen = [], set()

    def add(txt: str, cat: str | None, mandatory: bool, locked: bool = False):
        key = txt.lower()
        if key in seen or len(txt) < 6:
            return
        seen.add(key)
        item = {"text": txt, "mandatory": mandatory}
        if cat:
            item["category"] = cat
            item["category_locked"] = locked
        out.append(item)

    i, table, leadin = 0, False, None  # leadin = (prefix label | None, priority_hint)
    while i < len(lines):
        raw = lines[i]
        if _SECTION.match(raw):
            table, leadin = False, None
            i += 1
            continue
        if raw.lower() in _TABLE_HDR:
            table = True
            i += 1
            continue
        if table:
            val = lines[i + 1] if i + 1 < len(lines) else ""
            if (val and not _SECTION.match(val) and val.lower() not in _TABLE_HDR and len(raw) <= 45 and not raw.endswith(".")):
                cat = next((c for c, rx in HEURISTIC_RULES if rx.search(f"{raw} {val}")), "technical")
                add(f"{raw}: {val}", cat, True)
                i += 2
                continue
            table = False
        bullet = bool(_BULLET.match(raw))
        body = _BULLET.sub("", raw).strip()
        par = body
        if not bullet:  # join wrapped lines of one paragraph
            while (i + 1 < len(lines) and not re.search(r"[.:;]$", par) and not _BULLET.match(lines[i + 1])
                   and not _SECTION.match(lines[i + 1]) and lines[i + 1].lower() not in _TABLE_HDR):
                i += 1
                par += " " + lines[i]
        i += 1
        if not bullet and par.endswith(":"):  # lead-in to a list: items inherit its wording
            lead = par.rstrip(":")
            label = "Required documentation" if re.search(r"\b(provide|submit|supply)\b", lead, re.I) else \
                    "Supplier must confirm" if re.search(r"\bconfirm\b", lead, re.I) else None
            leadin = (label, "should" if re.search(r"\bshould\b", lead, re.I) and not re.search(r"\b(must|shall)\b", lead, re.I) else "must")
            continue
        parts = [x.strip() for x in re.split(r";\s+(?=[A-Za-z])", body)] if bullet and not leadin else [body]
        for sent in (parts if bullet else _sentences(par)):
            if len(sent) < 15 or len(sent) > 400:
                continue
            if (not (bullet and leadin) and len(sent.split()) <= 4 and not re.search(r"\d|:", sent)
                    and not MANDATORY.search(sent) and not any(rx.search(sent) for _, rx in HEURISTIC_RULES)):  # a heading, not a requirement
                continue
            is_m = bool(MANDATORY.search(sent))
            cat = next((c for c, rx in HEURISTIC_RULES if rx.search(sent)), None)
            if bullet and leadin:
                label, hint = leadin
                if label:
                    add(f"{label}: {sent.rstrip('.')}", "other", True, locked=True)
                else:
                    add(sent if hint == "must" else f"{sent} (should)", cat or "technical", hint == "must")
                continue
            spec = bool(req_verify.SPEC_LINE.search(sent))  # exact keywords: any number+unit or standard code is a requirement
            if is_m or cat or spec:
                add(sent, cat or "technical", is_m)
        if not bullet:
            leadin = None
    return out[:80]


EXTRACT_SYSTEM = (
    "You extract procurement requirements from technical documents for GMT. Be faithful to the text; never invent. "
    "Every requirement must be LABELLED: say what the value is (e.g. Quantity, Delivery deadline, Budget ceiling, Operating pressure, "
    "Material), never return a bare number or date. A table row 'Parameter | Value' is ONE requirement whose label is the parameter "
    "and whose value is the cell, never the whole row.")
EXTRACT_PROMPT = (
    "Extract every requirement once (merge duplicates). Return JSON: "
    '{"requirements":[{"text":str (the full sentence or table row, verbatim),"category":one of {categories},"label":str (what this is),'
    '"value":str (number, date as YYYY-MM-DD, or text),"unit":str (m3/h, bar, days, GBP ... or ""),'
    '"operator":one of ">=","<=","=" (">=" for minimum / at least / not below / not less than / not fall below; '
    '"<=" for maximum / not more than / not exceed / up to; "=" for exact),'
    '"priority":one of mandatory|preferred|info (must/shall/minimum = mandatory, should/ideally = preferred),'
    '"excerpt":str (<=200 chars verbatim)}]}\n'
    'Rules: liability caps, payment terms, penalties, indexation and termination are category "commercial", never "budget" '
    "(budget = the buyer's own spending limit). Give each separately stated number its own entry. Keep the author's uncertainty "
    "in the text; never turn 'about 500' or 'I think zone 2' into a firm value." + "\n\nDOCUMENT:\n")


_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


TBC = re.compile(r"\[\s*(?:TBC|TBD)[^\]]*\]|\b(?:TBC|TBD)\b", re.I)
TBC_ISSUE = "To be confirmed by GMT: the document leaves this value open"


CHUNK_CHARS = 6000  # a section of a long specification is read in one call; sections are read at the same time


def split_sections(text: str, size: int | None = None) -> list[str]:
    """Pieces of about `size` characters cut at a heading or a blank line (never mid-sentence), so each can be read on its own."""
    size = size or CHUNK_CHARS
    if len(text) <= size * 1.3:
        return [text]
    pieces, cur = [], []
    n = 0
    for line in text.split("\n"):
        heading = bool(_SECTION.match(line.strip())) or line.startswith("#")
        if cur and ((n >= size and (heading or not line.strip())) or n >= size * 1.5):
            pieces.append("\n".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += len(line) + 1
    if cur:
        pieces.append("\n".join(cur))
    return [p for p in pieces if p.strip()]


def llm_extract(context: str) -> list[dict] | None:
    """Requirements read by the LLM. A long document is split into sections that are read concurrently, so the wait is that of the
    slowest section, not of the whole document. A section no model could read falls back to the rule-based reader."""
    from concurrent.futures import ThreadPoolExecutor, wait
    prompt = EXTRACT_PROMPT.replace("{categories}", str(CATEGORIES))

    def one(part: str):
        res = llm.complete_json(EXTRACT_SYSTEM, prompt + part, tier="strong")
        return res["requirements"] if isinstance(res, dict) and res.get("requirements") else None

    parts = split_sections(context)
    ex = ThreadPoolExecutor(max_workers=min(len(parts), 4))
    futs = [ex.submit(one, p) for p in parts]
    wait(futs, timeout=get_settings().read_budget_seconds)
    ex.shutdown(wait=False, cancel_futures=True)  # a model still thinking is abandoned; its section goes to the rule-based reader
    got = [f.result() if f.done() and not f.exception() else None for f in futs]
    if not any(got):
        return None
    if not all(got):
        log.warning("%d of %d sections were not read by a model in time; the rule-based reader covered them", got.count(None), len(parts))
    items: list[dict] = []
    for part, g in zip(parts, got):
        items += g if g else heuristic_extract(part)
    return items


def drop_exact_duplicates(items: list[dict]) -> list[dict]:
    """The same sentence twice (a heading and its summary, or a scan-added copy) is one requirement; the first wording is kept."""
    seen, out = set(), []
    for s in items:
        key = re.sub(r"\W+", " ", s["text"].lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
    return out


def extract_requirements(db: Session, project: Project) -> list[Requirement]:
    """One extraction per project at a time. An email with a spec plus a cover note starts the workflow twice at once; without this both runs
    inserted their rows and the manager saw every requirement two to four times."""
    with _locks_guard:
        lock = _locks.setdefault(project.id, threading.Lock())
    with lock:
        db.expire_all()  # see rows another run committed while we waited
        created = _extract_requirements(db, project)
        db.commit()  # commit before releasing the lock so the next run replaces these rows instead of adding to them
        return created


def _extract_requirements(db: Session, project: Project) -> list[Requirement]:
    docs = db.scalars(select(Document).where(Document.project_id == project.id, Document.kind == "technical")).all()
    docs = [d for d in docs if d.text.strip()]
    if not docs:
        return []
    context, single_doc = _context_for(db, project, docs)
    items: list[dict] | None = None
    method = "heuristic"

    if llm.available():  # the LLM labels, units and directions far better than the text extractor, so it goes first
        items = llm_extract(context)
        if items:
            method = "llm"
    if not items:  # fallback 1: NuExtract (verbatim text, weak structure)
        nx = nuextract(context[:12000], NUEXTRACT_TEMPLATE)
        if nx and nx.get("requirements"):
            items, method = nx["requirements"], "nuextract"
    if not items:  # fallback 2: rules
        items = heuristic_extract(context)

    # Safety net 1, exact scan: any source line with a number+unit or standard code that the result lacks is added by rules
    added_exact = 0
    gaps = req_verify.uncovered_lines(context, items)
    if gaps:
        for h in heuristic_extract("\n".join(gaps)):
            items.append(h)
            added_exact += 1
        for line in gaps:  # a line the rules could not split into a requirement is still kept verbatim
            if not any(req_verify.tokens(line) <= req_verify.tokens(str(i.get("text", ""))) for i in items):
                items.append({"text": line if len(line) >= 6 else line + " ", "mandatory": False, "category": "technical"})
                added_exact += 1

    # structure -> de-duplicate -> validate, then keep manager-confirmed rows and replace the rest
    structured = []
    for it in items:
        text = str(it.get("text", "")).strip()
        if not text:
            continue
        cat = str(it.get("category") or "").lower()
        cat = cat if cat in CATEGORIES else "technical"
        if cat in ("technical", "other") and not it.get("category_locked"):  # model labels are loose: let the keyword rules sharpen them
            cat = next((c for c, rx in HEURISTIC_RULES if rx.search(text)), cat)
        s = req_normalize.structure(text, cat, it)
        if s["unit"] in ("days", "months", "years", "weeks") and (not any(ch.isdigit() for ch in str(s["value"]))
                                                                  or re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(s["value"]))):
            s["unit"] = ""  # "summer", "a year or two" and a calendar date are not a number of days
        structured.append({**s, "text": text, "category": cat, "excerpt": str(it.get("excerpt", ""))[:300]})
    # Safety net 3, LLM review (accepted only with a verbatim source quote); its additions go through the same structuring
    review = req_verify.llm_review(context, structured)
    for m in review["added"]:
        text = str(m.get("text", "")).strip()
        cat = str(m.get("category") or "").lower()
        cat = cat if cat in CATEGORIES else "technical"
        s = req_normalize.structure(text, cat, m)
        s["normalized"] = {**(s["normalized"] or {}), "verification": {"by": "llm", "status": "added"}}
        structured.append({**s, "text": text, "category": cat, "excerpt": text[:300]})
    structured = req_normalize.dedupe_and_validate(structured)
    structured = drop_exact_duplicates(structured)
    for s in structured:  # the document itself says this value is not decided yet: the manager must supply it before suppliers can quote
        if TBC.search(s["text"]) and TBC_ISSUE not in s["issues"]:
            s["issues"] = [*s["issues"], TBC_ISSUE]
    # Safety net 2, grounding: every wording / number must exist in the source text
    flagged = req_verify.ground(structured, context, check_wording=method.split("+")[0] in ("llm", "nuextract"))
    method += f"+scan({added_exact})+review({review['status']})"

    db.execute(delete(Requirement).where(Requirement.project_id == project.id, Requirement.confirmed.is_(False)))
    created = []
    for s in structured:
        constraint = infer_constraint(s["text"], s["category"]) or req_normalize.constraint_for(s)
        r = Requirement(project_id=project.id, category=s["category"], text=s["text"], mandatory=s["priority"] == "mandatory",
                        constraint=constraint, source_document_id=single_doc, source_excerpt=s["excerpt"],
                        label=str(s["label"] or "")[:120], value=str(s["value"] or "")[:200], unit=str(s["unit"] or "")[:40],
                        operator=s["operator"] if s["operator"] in (">=", "<=", "=") else "", priority=str(s["priority"] or "info")[:12],
                        normalized=s["normalized"], issues=s["issues"])
        db.add(r)
        created.append(r)
    audit.log(db, "ai", "requirements_extracted", project.id, "project", project.id, method=method, count=len(created), grounding_flags=flagged,
              review={k: v for k, v in review.items() if k != "added"} | {"added": len(review["added"])})
    db.flush()
    return created


def default_shareable() -> dict:
    return {"company_name": True, "technical_specs": False, "quantities": False, "delivery_location": False,
            "timeline": False, "budget": False, "competing_quotes": False}


def sanitize_shareable(d: dict) -> dict:
    out = {**default_shareable(), **{k: bool(v) for k, v in (d or {}).items()}}
    out["budget"] = False  # guardrail: internal budgets and competing quotes are never shareable
    out["competing_quotes"] = False
    return out


def open_questions(db: Session, project: Project) -> list[str]:
    qs = []
    reqs = db.scalars(select(Requirement).where(Requirement.project_id == project.id)).all()
    cats = {r.category for r in reqs}
    # a requirement counts for a topic by what it SAYS, not only by the category a reader gave it (a "Delivery deadline" filed as technical
    # must not make us ask whether a delivery deadline exists)
    topic = {"delivery": re.compile(r"deliver|lead[- ]?time|on site by|mobilis", re.I), "warranty": re.compile(r"warrant|defects? liability", re.I),
             "certification": re.compile(r"certif|\biso\s?\d|\bce\b|atex|\biec\b|\bmid\b|oiml", re.I), "budget": re.compile(r"budget", re.I)}
    for need, label in [("budget", "budget ceiling"), ("delivery", "delivery deadline"), ("warranty", "minimum warranty"),
                        ("certification", "required certifications")]:
        if need not in cats and not any(topic[need].search(f"{r.label} {r.text}") and (r.value or r.category == need) for r in reqs):
            qs.append(f"The documents do not state a {label}. Is there one that is non-negotiable?")
    # specific questions, built from what the document itself left unclear (these rows are also kept out of the RFQ until answered)
    asked: set[str] = set()
    for r in reqs:
        why = rfq_text.uncertain_reason(r)
        key = re.sub(r"\W+", "", (r.text or "").lower())
        if why and key in asked:  # one question per sentence, even when it produced several rows
            continue
        if why:
            asked.add(key)
            qs.append(f"Confirm before we contact vendors: {r.label or r.category}: \"{re.sub(chr(32) + '+', chr(32), r.text or '')[:110]}\" ({why}). What is the firm requirement?")
    conflicts = [r for r in reqs if any("Conflicts with" in i for i in (r.issues or []))]
    if conflicts:
        names = sorted({r.label for r in conflicts if r.label})[:4]
        qs.append("The document gives different values for: " + ", ".join(names) + ". Which one applies?")
    if project.nda_required is None:
        qs.append("Is an NDA required before we share technical documents with vendors?")
    if project.nda_required and not project.nda_signed:
        qs.append("Has the NDA template been agreed/signed? (Documents stay locked until it is.)")
    if not project.requirements_confirmed:
        qs.append("Which of the extracted mandatory requirements are non-negotiable?")
        qs.append("Which information may be shared with vendors (specs, quantities, delivery location, timeline)?")
    return qs
