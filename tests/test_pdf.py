from __future__ import annotations

import io
import shutil
from datetime import UTC, datetime

import pytest

from opsbrain.ingest.sources import pdf as pdfmod
from opsbrain.ingest.sources.pdf import (
    ocr_page_tesseract,
    parse_pdf,
    parse_pdf_with_pages,
)
from opsbrain.models import SourceFileRef, SourceType, fail

try:
    from tests.fakes import FakeOcr
except ImportError:  # pragma: no cover
    from fakes import FakeOcr

REF = SourceFileRef(
    source=SourceType.GPDF, source_id="f1", title="Safety Form", url="https://drive.example/f1",
    modified_at=datetime(2026, 12, 1, tzinfo=UTC), mime_type="application/pdf",
)
LONG = "Forklift pre-shift inspection: check forks, chains, horn and brakes before use."


def make_pdf(pages: list[str]) -> bytes:
    """Minimal valid PDF; empty string = page with no text layer."""
    objs: list[bytes] = []
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
    font_id = 3 + 2 * n
    for i, t in enumerate(pages):
        cid = 4 + 2 * i
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {cid} 0 R "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode()
        )
        stream = f"BT /F1 12 Tf 50 700 Td ({t}) Tj ET".encode() if t else b""
        objs.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offs = []
    for i, o in enumerate(objs, 1):
        offs.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + o + b"\nendobj\n")
    x = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for o in offs:
        out.write(f"{o:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
    return out.getvalue()


def test_text_pdf_makes_no_ocr_calls():
    ocr = FakeOcr()
    r = parse_pdf(make_pdf([LONG, LONG + " Second"]), REF, ocr=ocr)
    assert r.ok and len(r.value.sections) == 2
    assert ocr.calls == 0
    s = r.value.sections[1]
    assert s.locator == "Page 2" and s.anchor_url == "https://drive.example/f1#page=2"
    assert s.heading_path == [] and "Forklift" in s.text
    assert r.value.content_hash and r.warnings == []


def test_sparse_page_is_ocred_and_only_that_page():
    ocr = FakeOcr(text="Incident report form. Date: 2026-12-01. Injury: none.", confidence=93)
    r, infos = parse_pdf_with_pages(make_pdf([LONG, ""]), REF, ocr=ocr)
    assert r.ok and ocr.calls == 1
    assert [i.method for i in infos] == ["text", "ocr"]
    assert infos[1].confidence == 93
    assert "Incident report" in r.value.sections[1].text
    assert ocr.last_png.startswith(b"\x89PNG")
    assert r.warnings == []


def test_ocr_unavailable_warns_and_keeps_text_pages():
    r = parse_pdf(make_pdf([LONG, ""]), REF, ocr=None)
    assert r.ok and len(r.value.sections) == 1
    assert any("Page 2" in w and "OCR unavailable" in w for w in r.warnings)


def test_low_confidence_warns_but_indexes():
    ocr = FakeOcr(text="smudged words here", confidence=42)
    r = parse_pdf(make_pdf([""]), REF, ocr=ocr, min_ocr_confidence=80)
    assert r.ok and len(r.value.sections) == 1
    assert any("low OCR confidence" in w and "Page 1" in w for w in r.warnings)


def test_confidence_threshold_respected():
    ocr = FakeOcr(text="clean text", confidence=85)
    assert parse_pdf(make_pdf([""]), REF, ocr=ocr, min_ocr_confidence=80).warnings == []
    assert parse_pdf(make_pdf([""]), REF, ocr=ocr, min_ocr_confidence=90).warnings != []


def test_no_text_anywhere_is_pdf_no_text():
    r = parse_pdf(make_pdf([""]), REF, ocr=FakeOcr(text="  ", confidence=0))
    assert not r.ok and r.error.code == "pdf_no_text" and r.error.retryable is False
    r2 = parse_pdf(make_pdf(["", ""]), REF, ocr=None)
    assert not r2.ok and r2.error.code == "pdf_no_text"


def test_ocr_failure_is_soft_per_page():
    ocr = FakeOcr(result=fail("tesseract_failed", "boom"))
    r = parse_pdf(make_pdf([LONG, ""]), REF, ocr=ocr)
    assert r.ok and len(r.value.sections) == 1
    assert any("OCR failed (tesseract_failed)" in w for w in r.warnings)


@pytest.mark.parametrize("data", [b"", b"not a pdf at all", b"%PDF-1.4\ngarbage"])
def test_corrupt_bytes_fail_soft(data):
    r = parse_pdf(data, REF, ocr=FakeOcr())
    assert not r.ok and r.error.code in {"pdf_parse_failed", "pdf_no_text"}
    assert r.error.retryable is False


def test_hash_changes_with_content_and_is_stable():
    a = parse_pdf(make_pdf([LONG]), REF).value.content_hash
    assert a == parse_pdf(make_pdf([LONG]), REF).value.content_hash
    assert a != parse_pdf(make_pdf([LONG + " changed"]), REF).value.content_hash


def test_min_chars_threshold_controls_ocr():
    ocr = FakeOcr(text="from ocr")
    parse_pdf(make_pdf(["short text"]), REF, min_chars_per_page=5, ocr=ocr)
    assert ocr.calls == 0
    parse_pdf(make_pdf(["short text"]), REF, min_chars_per_page=40, ocr=ocr)
    assert ocr.calls == 1


def test_sparse_native_text_kept_when_ocr_empty():
    r = parse_pdf(make_pdf(["tiny"]), REF, ocr=FakeOcr(text="", confidence=0))
    assert r.ok and r.value.sections[0].text == "tiny"
    assert any("OCR found no text" in w for w in r.warnings)


def test_build_ocr(monkeypatch):
    class S:
        ocr_enabled = False
    assert pdfmod.build_ocr(S()) is None
    S.ocr_enabled = True
    monkeypatch.setattr(pdfmod.shutil, "which", lambda _: None)
    assert pdfmod.build_ocr(S()) is None
    monkeypatch.setattr(pdfmod.shutil, "which", lambda _: "/usr/bin/tesseract")
    assert pdfmod.build_ocr(S()) is ocr_page_tesseract


def test_tesseract_wrapper_fails_soft_on_bad_png():
    r = ocr_page_tesseract(b"not a png")
    assert not r.ok and r.error.code == "tesseract_failed"


needs_tess = pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")


def _scan_image(text: str):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", (1700, 400), "white")
    try:
        font = ImageFont.load_default(size=56)
    except TypeError:  # old Pillow
        font = ImageFont.load_default()
    ImageDraw.Draw(img).text((60, 120), text, fill="black", font=font)
    return img


@needs_tess
def test_real_tesseract_on_scanned_pdf_end_to_end():
    img = _scan_image("Safety inspection form FC-104 approved")
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=200)  # image-only PDF: no text layer
    r, infos = parse_pdf_with_pages(buf.getvalue(), REF, ocr=ocr_page_tesseract)
    assert r.ok and infos[0].method == "ocr"
    low = r.value.sections[0].text.lower()
    assert "safety" in low and "inspection" in low
    assert infos[0].confidence and infos[0].confidence > 60
