"""Document ingestion: parsing (PDF/Excel/CSV/text/images with OCR), chunking (LlamaIndex) and retrieval."""
import io
import logging
import math
import re
from collections import Counter
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import audit
from ..models import DocChunk, Document, Project
from . import storage
from .. import filetypes

log = logging.getLogger(__name__)
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".eml"}
IMG_EXT = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}


def _ocr_image_bytes(data: bytes) -> str:
    """Photos and scans: a vision model first (reads tables, stamps and handwriting-like fonts far better), local Tesseract as the fallback."""
    from .. import vision
    text = vision.read_image(data)
    if text:
        return text
    try:
        import pytesseract
        from PIL import Image

        return pytesseract.image_to_string(Image.open(io.BytesIO(data)))
    except Exception as exc:  # tesseract not installed
        log.info("OCR unavailable: %s", exc)
        return ""


def parse_bytes(filename: str, data: bytes) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".pdf":
        import fitz  # PyMuPDF

        parts = []
        with fitz.open(stream=data, filetype="pdf") as pdf:
            for i, page in enumerate(pdf):
                txt = page.get_text("text").strip()
                if len(txt) < 20:  # scanned page -> OCR
                    try:
                        txt = _ocr_image_bytes(page.get_pixmap(dpi=200).tobytes("png")) or txt
                    except Exception as exc:  # fitz raises RuntimeError and others; keep whatever text the page had
                        log.warning("OCR of PDF page %d failed: %s", i + 1, exc)
                parts.append(f"[page {i + 1}]\n{txt}")
        return "\n\n".join(parts)
    if ext in (".xlsx", ".xlsm"):
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        out = []
        for ws in wb.worksheets:
            out.append(f"## Sheet: {ws.title}")
            for row in ws.iter_rows(values_only=True):
                if any(c not in (None, "") for c in row):
                    out.append("\t".join("" if c is None else str(c) for c in row))
        return "\n".join(out)
    if ext in IMG_EXT:
        return _ocr_image_bytes(data)
    if ext == ".docx":
        try:
            import zipfile
            from xml.etree import ElementTree as ET

            with zipfile.ZipFile(io.BytesIO(data)) as z:
                root = ET.fromstring(z.read("word/document.xml"))
            ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
            return "\n".join("".join(t.text or "" for t in p.iter(f"{ns}t")) for p in root.iter(f"{ns}p"))
        except Exception as exc:
            log.warning("docx parse failed: %s", exc)
    return data.decode("utf-8", "replace")


def rows_to_text(rows: list[list]) -> str:
    return "\n".join("\t".join(str(c) for c in r) for r in rows)


def chunk_text(text: str, size: int = 1200, overlap: int = 150) -> list[str]:
    try:  # LlamaIndex sentence-aware splitter for long documents
        from llama_index.core.node_parser import SentenceSplitter

        return [c for c in SentenceSplitter(chunk_size=size // 4, chunk_overlap=overlap // 4).split_text(text) if c.strip()]
    except Exception:
        out, i = [], 0
        while i < len(text):
            out.append(text[i:i + size])
            i += size - overlap
        return [c for c in out if c.strip()]


def store_document(db: Session, project: Project, filename: str, data: bytes, kind: str = "technical",
                   source: str = "upload", vendor_id: int | None = None, text: str | None = None) -> Document:
    if text is None:
        filetypes.check_upload(filename, data)  # the bytes must be what the name says; raises UnsupportedFile (HTTP 400)
    stored = storage.save(project.id, filename, data)
    body = text if text is not None else parse_bytes(filename, data)
    doc = Document(project_id=project.id, filename=filename, kind=kind, source=source, vendor_id=vendor_id,
                   path=stored["path"], drive_file_id=stored["drive_file_id"],
                   drive_link=stored["drive_link"], text=body, confidential=kind in ("technical", "contract"))
    db.add(doc)
    db.flush()
    index_document(db, doc)
    audit.log(db, "manager" if source == "upload" else "system", "document_uploaded", project.id, "document", doc.id,
              filename=filename, kind=kind, chars=len(body))
    return doc


def index_document(db: Session, doc: Document) -> None:
    for i, c in enumerate(chunk_text(doc.text or "")):
        db.add(DocChunk(document_id=doc.id, project_id=doc.project_id, idx=i, text=c))
    db.flush()


_tok = re.compile(r"[a-z0-9][a-z0-9\-\.]{1,}")


def _terms(s: str) -> list[str]:
    return _tok.findall(s.lower())


def search_chunks(db: Session, project_id: int, query: str, k: int = 6, document_ids: list[int] | None = None) -> list[DocChunk]:
    """BM25 retrieval over stored chunks (embedding/pgvector can replace this without changing callers)."""
    q = select(DocChunk).where(DocChunk.project_id == project_id)
    if document_ids:
        q = q.where(DocChunk.document_id.in_(document_ids))
    chunks = db.scalars(q).all()
    if not chunks:
        return []
    qt = set(_terms(query))
    docs = [Counter(_terms(c.text)) for c in chunks]
    n = len(chunks)
    avg = sum(sum(d.values()) for d in docs) / n or 1
    df = Counter(t for d in docs for t in set(d) if t in qt)
    scored = []
    for c, d in zip(chunks, docs):
        ln = sum(d.values()) or 1
        s = 0.0
        for t in qt:
            if t in d:
                idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
                s += idf * d[t] * 2.2 / (d[t] + 1.2 * (0.25 + 0.75 * ln / avg))
        scored.append((s, c))
    scored.sort(key=lambda x: -x[0])
    return [c for s, c in scored[:k] if s > 0]
