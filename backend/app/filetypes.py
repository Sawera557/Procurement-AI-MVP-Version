"""Upload safety: the bytes of a file must match what its name claims. A renamed executable or script never reaches the parsers or storage."""
from pathlib import Path

# extension -> the kinds of content (see sniff) it may contain. Text-like formats are checked for binary junk instead.
ALLOWED = {
    ".pdf": {"pdf"}, ".png": {"png"}, ".jpg": {"jpeg"}, ".jpeg": {"jpeg"}, ".gif": {"gif"}, ".webp": {"webp"}, ".bmp": {"bmp"},
    ".tif": {"tiff"}, ".tiff": {"tiff"}, ".docx": {"zip"}, ".xlsx": {"zip"}, ".xlsm": {"zip"}, ".pptx": {"zip"},
}
TEXT_EXT = {".txt", ".md", ".csv", ".tsv", ".json", ".eml", ".html", ".htm"}
DANGEROUS = {".exe", ".dll", ".bat", ".cmd", ".com", ".msi", ".scr", ".js", ".vbs", ".ps1", ".sh", ".jar", ".app", ".lnk"}
MAX_BYTES = 25 * 1024 * 1024


class UnsupportedFile(ValueError):
    """The upload is not what its name says, or not a type we accept."""


def sniff(data: bytes) -> str | None:
    """The real type from the first bytes, or None if unrecognised."""
    h = data[:16]
    if h.startswith(b"%PDF"):
        return "pdf"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if h[:2] == b"BM":
        return "bmp"
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if h[:4] in (b"PK\x03\x04", b"PK\x05\x06"):
        return "zip"
    if h[:2] == b"MZ" or h[:4] == b"\x7fELF":
        return "executable"
    return None


def media_type(kind: str) -> str:
    return {"png": "image/png", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}.get(kind, "application/octet-stream")


def check_upload(filename: str, data: bytes) -> str | None:
    """Raise UnsupportedFile unless the content matches the extension. Returns the sniffed kind."""
    ext = Path(filename or "").suffix.lower()
    if len(data) > MAX_BYTES:
        raise UnsupportedFile(f"{filename}: file is larger than {MAX_BYTES // 1024 // 1024} MB")
    kind = sniff(data)
    if kind == "executable" or ext in DANGEROUS:
        raise UnsupportedFile(f"{filename}: programs and scripts cannot be uploaded")
    if ext in ALLOWED:
        if kind not in ALLOWED[ext]:
            raise UnsupportedFile(f"{filename}: the content is not a real {ext[1:].upper()} file (it looks like {kind or 'something else'})")
        return kind
    if ext in TEXT_EXT or not ext:
        if b"\x00" in data[:4096]:
            raise UnsupportedFile(f"{filename}: expected a text file but it contains binary data")
        return kind
    raise UnsupportedFile(f"{filename}: this type of file is not supported (use PDF, Word, Excel, CSV, text or an image)")
