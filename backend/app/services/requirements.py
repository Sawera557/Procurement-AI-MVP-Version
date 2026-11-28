"""Requirement extraction: NuExtract (if configured) -> Claude -> regex heuristics. Long docs go through retrieval."""
import json
import logging
import re
import time

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import audit, llm
from ..config import get_settings
from ..models import Document, Project, Requirement
from .compliance import infer_constraint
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
NUEXTRACT_TEMPLATE = {"requirements": [{"text": "verbatim-string", "category": "string", "mandatory": "string"}]}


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
    ("certification", re.compile(r"\b(ISO\s?\d{4,5}|CE\b|UL\b|IEC\s?\d+|ATEX|RoHS|certif)", re.I)),
    ("warranty", re.compile(r"\b(warrant|guarantee)", re.I)),
    ("delivery", re.compile(r"\b(lead[- ]?time|deliver\w* (within|by|before|no later)|(delivery|shipping) (date|schedule|time|deadline|period)|within \d+ (days|weeks|months))", re.I)),
    ("budget", re.compile(r"\b(budget|price cap|not exceed|maximum price|cost limit)", re.I)),
    ("commercial", re.compile(r"\b(payment terms|incoterm|penalt|liquidated|invoice)", re.I)),
]
MANDATORY = re.compile(r"\b(shall|must|required|mandatory|minimum|at least|not exceed|no more than|essential)\b", re.I)


def heuristic_extract(text: str) -> list[dict]:
    out, seen = [], set()
    for line in re.split(r"(?<=[.;])\s+|\n+", text):
        line = line.strip(" -•\t")
        if len(line) < 15 or len(line) > 400 or line.lower() in seen:
            continue
        is_m = bool(MANDATORY.search(line))
        cat = next((c for c, rx in HEURISTIC_RULES if rx.search(line)), None)
        if not (is_m or cat):
            continue
        seen.add(line.lower())
        out.append({"text": line, "category": cat or "technical", "mandatory": is_m})
    return out[:60]


def extract_requirements(db: Session, project: Project) -> list[Requirement]:
    docs = db.scalars(select(Document).where(Document.project_id == project.id, Document.kind == "technical")).all()
    docs = [d for d in docs if d.text.strip()]
    if not docs:
        return []
    context, single_doc = _context_for(db, project, docs)
    items: list[dict] | None = None
    method = "heuristic"

    nx = nuextract(context[:12000], NUEXTRACT_TEMPLATE)
    if nx and nx.get("requirements"):
        items, method = nx["requirements"], "nuextract"
    if not items and llm.available():
        res = llm.complete_json(
            "You extract procurement requirements from technical documents for GMT. Be faithful to the text; never invent.",
            f"Extract every requirement. Return JSON: {{\"requirements\":[{{\"text\":str,\"category\":one of {CATEGORIES},"
            f"\"mandatory\":bool (true if the document says must/shall/required/minimum/maximum),\"excerpt\":str (<=200 chars verbatim)}}]}}\n\n"
            f"DOCUMENT:\n{context}")
        if isinstance(res, dict) and res.get("requirements"):
            items, method = res["requirements"], "claude"
    if not items:
        items = heuristic_extract(context)

    # keep manager-confirmed rows, replace the rest
    db.execute(delete(Requirement).where(Requirement.project_id == project.id, Requirement.confirmed.is_(False)))
    created = []
    for it in items:
        text = str(it.get("text", "")).strip()
        if not text:
            continue
        cat = str(it.get("category") or "").lower()
        cat = cat if cat in CATEGORIES else "technical"
        if cat in ("technical", "other"):  # model labels are loose: let the keyword rules sharpen them
            cat = next((c for c, rx in HEURISTIC_RULES if rx.search(text)), cat)
        mand = it.get("mandatory") in (True, "true", "True", "yes", 1) or bool(MANDATORY.search(text))
        r = Requirement(project_id=project.id, category=cat, text=text, mandatory=mand,
                        constraint=infer_constraint(text, cat), source_document_id=single_doc,
                        source_excerpt=str(it.get("excerpt", ""))[:300])
        db.add(r)
        created.append(r)
    audit.log(db, "ai", "requirements_extracted", project.id, "project", project.id, method=method, count=len(created))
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
    for need, label in [("budget", "budget ceiling"), ("delivery", "delivery deadline"), ("warranty", "minimum warranty"),
                        ("certification", "required certifications")]:
        if need not in cats:
            qs.append(f"The documents do not state a {label}. Is there one that is non-negotiable?")
    if project.nda_required is None:
        qs.append("Is an NDA required before we share technical documents with vendors?")
    if project.nda_required and not project.nda_signed:
        qs.append("Has the NDA template been agreed/signed? (Documents stay locked until it is.)")
    if not project.requirements_confirmed:
        qs.append("Which of the extracted mandatory requirements are non-negotiable?")
        qs.append("Which information may be shared with vendors (specs, quantities, delivery location, timeline)?")
    return qs
