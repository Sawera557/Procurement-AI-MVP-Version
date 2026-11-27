"""PDF uploads must become text Hermes can actually read.

Covers all three paths that previously lost a PDF:
  * the local pypdf text reader;
  * Context/Knowledge-base ingestion (document chunks + embeddings);
  * OpenAI/NVIDIA/Gemini chat payload conversion.
"""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path

from fpdf import FPDF
from pypdf import PdfWriter
import pytest

from hermes import agent, extract, ingest, pdf, storage

ROOT = Path(__file__).resolve().parents[1]


def _pdf_bytes(*pages: str) -> bytes:
    """Build a small real PDF with one text paragraph per page."""
    doc = FPDF()
    for text in pages:
        doc.add_page()
        doc.set_font("Helvetica", size=12)
        doc.multi_cell(0, 8, text)
    return bytes(doc.output())


def _blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def test_local_pdf_reader_keeps_page_numbers_and_text():
    raw = _pdf_bytes("Lease page one", "Lease page two")

    text = pdf.extract_text(raw)

    assert "Lease page one" in text
    assert "Lease page two" in text
    assert "[Page 1]" in text
    assert "[Page 2]" in text


def test_scanned_pdf_without_text_layer_is_reported_clearly():
    with pytest.raises(pdf.PdfTextError, match="no extractable text"):
        pdf.extract_text(_blank_pdf())


def test_extraction_ladder_uses_local_text_before_any_ocr_service(monkeypatch):
    def _must_not_call_ocr(*_args, **_kwargs):
        raise AssertionError("NuExtract must not be called for a text-layer PDF")

    monkeypatch.setattr(extract, "_extract_via_nuextract", _must_not_call_ocr)

    text = extract.extract_text(
        "lease.pdf",
        _pdf_bytes("Lease ends 2027-01-31"),
        "application/pdf",
    )

    assert "Lease ends 2027-01-31" in text


def test_scanned_pdf_falls_through_to_the_existing_ocr_ladder(monkeypatch):
    monkeypatch.setattr(
        extract,
        "_extract_via_nuextract",
        lambda *_args, **_kwargs: "OCR text from the scanned lease",
    )

    text = extract.extract_text("scan.pdf", _blank_pdf(), "application/pdf")

    assert text == "OCR text from the scanned lease"


def test_pdf_upload_to_context_is_chunked_and_embedded(monkeypatch):
    created: dict = {}

    monkeypatch.setattr(storage, "enabled", lambda: False)
    monkeypatch.setattr(
        ingest.docs_repo,
        "create_document",
        lambda **kwargs: created.update(kwargs),
    )
    monkeypatch.setattr(
        ingest.docs_repo,
        "add_chunks",
        lambda rows: len(rows),
    )
    monkeypatch.setattr(
        ingest.ps,
        "upsert_chunks",
        lambda _namespace, chunks: len(chunks),
    )

    result = ingest.ingest_document(
        None,
        filename="lease.pdf",
        mime="application/pdf",
        raw=_pdf_bytes("Lease ends 2027-01-31"),
    )

    assert result["chunks"] == 1
    assert result["embedded"] == 1
    assert "Lease ends 2027-01-31" in created["body_text"]
    assert "[Page 1]" in created["body_text"]


def test_openai_payload_contains_the_pdf_text_instead_of_a_cannot_read_note():
    raw = _pdf_bytes("Invoice total is 1250 dollars")
    block = {
        "type": "document",
        "title": "invoice.pdf",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.b64encode(raw).decode("ascii"),
        },
    }

    translated = agent._openai_user_block(block)

    assert translated is not None
    assert translated["type"] == "text"
    assert "Invoice total is 1250 dollars" in translated["text"]
    assert "can't read" not in translated["text"]


def test_openai_payload_uses_ocr_for_a_scanned_pdf(monkeypatch):
    extract._TEXT_CACHE.clear()
    monkeypatch.setattr(
        extract,
        "_extract_via_nuextract",
        lambda *_args, **_kwargs: "OCR text from the scanned invoice",
    )
    block = {
        "type": "document",
        "title": "scan.pdf",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.b64encode(_blank_pdf()).decode("ascii"),
        },
    }

    translated = agent._openai_user_block(block)

    assert translated is not None
    assert "OCR text from the scanned invoice" in translated["text"]
    extract._TEXT_CACHE.clear()


def test_invalid_pdf_never_breaks_openai_payload_translation():
    block = {
        "type": "document",
        "title": "broken.pdf",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.b64encode(b"not a pdf").decode("ascii"),
        },
    }

    translated = agent._openai_user_block(block)

    assert translated is not None
    assert translated["type"] == "text"
    assert "could not be extracted" in translated["text"]


def test_repeated_provider_translation_reuses_extracted_pdf_text(monkeypatch):
    extract._TEXT_CACHE.clear()
    calls = []

    def _fake_extract(filename, raw, mime):
        calls.append((filename, raw, mime))
        return "cached PDF text"

    monkeypatch.setattr(extract, "extract_text", _fake_extract)
    raw = _pdf_bytes("Cache me")
    block = {
        "type": "document",
        "title": "cached.pdf",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": base64.b64encode(raw).decode("ascii"),
        },
    }

    first = agent._openai_user_block(block)
    second = agent._openai_user_block(block)

    assert first is not None and second is not None
    assert "cached PDF text" in first["text"]
    assert "cached PDF text" in second["text"]
    assert len(calls) == 1
    extract._TEXT_CACHE.clear()


def test_context_upload_ui_allows_pdf_selection():
    template = (ROOT / "templates" / "index.html").read_text(encoding="utf-8")
    script = (ROOT / "static" / "context.js").read_text(encoding="utf-8")

    assert 'id="context-file-input" accept=".md,.markdown,.pdf' in template
    assert "Upload .md / PDF file" in template
    assert '".md,.markdown,.pdf,text/markdown,application/pdf"' in script
