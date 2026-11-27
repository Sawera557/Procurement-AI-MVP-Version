"""Local PDF text extraction.

This is the first rung of Hermes's document-extraction ladder. It reads the
text layer of a PDF in-process with ``pypdf`` — no API key, network call, OCR
service, or model provider required. Scanned/image-only PDFs have no text
layer, so they deliberately raise :class:`PdfTextError`; callers can then use
Hermes's existing OCR fallback (NuExtract) instead.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass

log = logging.getLogger("hermes.pdf")

PDF_MIME = "application/pdf"


class PdfTextError(RuntimeError):
    """Raised when a PDF cannot be opened or has no extractable text layer."""


@dataclass(frozen=True)
class PdfPage:
    """Text extracted from one PDF page (page numbers are 1-based)."""

    number: int
    text: str


def is_pdf(filename: str = "", mime: str = "") -> bool:
    """True when a filename or MIME type identifies a PDF."""
    mime = (mime or "").split(";", 1)[0].strip().lower()
    return mime == PDF_MIME or (filename or "").lower().endswith(".pdf")


def extract_pages(raw: bytes) -> list[PdfPage]:
    """Extract the text layer of a PDF, one :class:`PdfPage` per non-empty page.

    The original PDF bytes are never written to disk. Page numbers are kept so
    downstream chunks and model answers can refer to the source page.
    """
    raw = bytes(raw or b"")
    if not raw:
        raise PdfTextError("The PDF is empty.")

    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - dependency guard
        raise PdfTextError(
            "PDF text extraction requires the pypdf package."
        ) from exc

    try:
        reader = PdfReader(io.BytesIO(raw), strict=False)
    except Exception as exc:  # noqa: BLE001 - pypdf exposes several error types
        raise PdfTextError(f"Couldn't open the PDF: {exc}") from exc

    if reader.is_encrypted:
        # An empty user password is common for "owner-password only" PDFs.
        # pypdf returns a non-zero status when decryption succeeds.
        try:
            decrypted = reader.decrypt("")
        except Exception as exc:  # noqa: BLE001
            raise PdfTextError(f"Couldn't unlock the encrypted PDF: {exc}") from exc
        if not decrypted:
            raise PdfTextError("The PDF is encrypted and needs a password.")

    try:
        page_objects = list(reader.pages)
    except Exception as exc:  # noqa: BLE001 - malformed page tree
        raise PdfTextError(f"Couldn't read the PDF's page tree: {exc}") from exc

    pages: list[PdfPage] = []
    for page_number, page in enumerate(page_objects, start=1):
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001 - one bad page must not lose the rest
            log.warning("Could not extract text from PDF page %s: %s", page_number, exc)
            continue

        # Remove NULs left by malformed font encodings and trailing whitespace.
        page_text = page_text.replace("\x00", "")
        page_text = "\n".join(line.rstrip() for line in page_text.splitlines()).strip()
        if page_text:
            pages.append(PdfPage(number=page_number, text=page_text))

    return pages


def extract_text(
    raw: bytes,
    *,
    max_chars: int | None = None,
    include_page_markers: bool = True,
) -> str:
    """Return a PDF's text layer as plain text.

    ``max_chars`` caps the returned prompt-sized text. Page markers such as
    ``[Page 3]`` are included by default so citations can point back to the
    source page. Raises :class:`PdfTextError` for invalid, encrypted, or
    image-only/scanned PDFs.
    """
    pages = extract_pages(raw)
    if not pages:
        raise PdfTextError(
            "The PDF contains no extractable text; it may be a scanned document."
        )

    pieces: list[str] = []
    for page in pages:
        if include_page_markers:
            pieces.append(f"[Page {page.number}]\n{page.text}")
        else:
            pieces.append(page.text)
    text = "\n\n".join(pieces).strip()

    if max_chars is not None and max_chars > 0 and len(text) > max_chars:
        suffix = "\n\n[PDF text truncated]"
        if max_chars <= len(suffix):
            text = text[:max_chars]
        else:
            text = text[: max_chars - len(suffix)].rstrip() + suffix
    return text
