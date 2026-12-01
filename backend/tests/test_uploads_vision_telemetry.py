"""Upload type checks, vision reading of photos/scans, and AI-call telemetry."""
import io
import struct
import zlib

import pytest

from app import filetypes, llm, vision
from app.config import get_settings


def _png(w=4, h=4) -> bytes:
    raw = b"".join(b"\x00" + b"\xff\xff\xff" * w for _ in range(h))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def test_sniff_and_check_upload_rules():
    assert filetypes.sniff(_png()) == "png" and filetypes.sniff(b"%PDF-1.7 ...") == "pdf" and filetypes.sniff(b"MZ\x90\x00") == "executable"
    assert filetypes.check_upload("quote.png", _png()) == "png"
    assert filetypes.check_upload("notes.txt", b"hello") is None
    for name, data, msg in [("invoice.pdf", b"MZ\x90\x00\x03", "programs"), ("quote.pdf", b"not a pdf", "not a real PDF"), ("photo.png", b"%PDF-1.4", "not a real PNG"),
                            ("setup.exe", b"anything", "programs"), ("data.csv", b"a,b\x00c", "binary"), ("thing.xyz", b"abc", "not supported"),
                            ("big.pdf", b"%PDF" + b"0" * (filetypes.MAX_BYTES + 1), "larger than")]:
        with pytest.raises(filetypes.UnsupportedFile, match=msg):
            filetypes.check_upload(name, data)


def test_api_refuses_a_renamed_program_and_accepts_a_real_image(client):
    p = client.post("/api/projects", json={"name": "Uploads"}).json()
    bad = client.post(f"/api/projects/{p['id']}/documents", files={"file": ("spec.pdf", io.BytesIO(b"MZ\x90\x00 fake"), "application/pdf")}, data={"kind": "technical"})
    assert bad.status_code == 400 and "programs" in bad.json()["detail"]
    ok = client.post(f"/api/projects/{p['id']}/documents", files={"file": ("photo.png", io.BytesIO(_png()), "image/png")}, data={"kind": "technical"})
    assert ok.status_code == 200
    assert client.get(f"/api/projects/{p['id']}/documents").json()  # stored


def test_vision_reads_a_photo_and_records_the_call(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "anthropic_api_key", "test-key")
    monkeypatch.setattr(vision, "_anthropic", lambda data, mt: "Item | Price\nPump A | GBP 1,200\n")
    before = llm.usage_summary()["providers"].get("vision:anthropic", {}).get("calls", 0)
    assert vision.read_image(_png()) == "Item | Price\nPump A | GBP 1,200"
    assert llm.usage_summary()["providers"]["vision:anthropic"]["calls"] == before + 1


def test_vision_falls_back_and_never_runs_on_non_images(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "anthropic_api_key", "test-key")
    monkeypatch.setattr(s, "gemini_api_key", "g-key")
    def boom(data, mt):
        raise RuntimeError("down")
    monkeypatch.setattr(vision, "_anthropic", boom)
    monkeypatch.setattr(vision, "_gemini", lambda data, mt: "from gemini")
    assert vision.read_image(_png()) == "from gemini"
    monkeypatch.setattr(vision, "_gemini", boom)
    assert vision.read_image(_png()) == ""  # every provider failed: caller falls back to local OCR
    assert vision.read_image(b"%PDF-1.4 not an image") == ""


def test_scanned_image_text_flows_into_the_document(client, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "anthropic_api_key", "test-key")
    monkeypatch.setattr(vision, "_anthropic", lambda data, mt: "Biomethane compressor, 16 bar outlet")
    p = client.post("/api/projects", json={"name": "Scanned"}).json()
    client.post(f"/api/projects/{p['id']}/documents", files={"file": ("scan.png", io.BytesIO(_png()), "image/png")}, data={"kind": "technical"})
    from app.db import session_scope
    from app.models import Document
    with session_scope() as db:
        assert "16 bar outlet" in db.query(Document).filter_by(project_id=p["id"]).one().text


def test_ai_usage_endpoint_reports_without_prompt_text(client, monkeypatch):
    t0 = llm.now()
    llm.record("anthropic", "text", t0, 1200, 300, True, 250, 80)
    llm.record("nvidia:model-x", "text", t0, 900, 0, False)
    r = client.get("/api/ai/usage").json()
    assert r["calls"] >= 2 and r["providers"]["anthropic"]["tokens_in"] >= 250 and r["providers"]["nvidia:model-x"]["failed"] >= 1
    assert "avg_seconds" in r["providers"]["anthropic"]
