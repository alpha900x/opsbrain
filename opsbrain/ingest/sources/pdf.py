"""PDF parsing: text layer first, OCR fallback for sparse pages (Sprint 5).

Never raises. Page text -> pypdf; sparse page -> render with pypdfium2 -> OCR callable.
"""

from __future__ import annotations

import io
import logging
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field

from opsbrain.config import Settings
from opsbrain.ingest.sources.gdrive import compute_content_hash
from opsbrain.models import (
    ParsedDocument,
    ParsedSection,
    Result,
    SourceFileRef,
    fail,
    ok,
)

logger = logging.getLogger(__name__)

OCR_LANG = "eng"
RENDER_DPI = 300
DEFAULT_MIN_OCR_CONFIDENCE = 80.0


@dataclass
class OcrPage:
    text: str
    avg_confidence: float  # 0..100, mean over recognised words


@dataclass
class PageInfo:
    """Per-page diagnostics (used by `cli parse-pdf`)."""

    page: int
    method: str  # "text" | "ocr" | "none"
    chars: int
    confidence: float | None = None
    warnings: list[str] = field(default_factory=list)


OcrFn = Callable[[bytes], Result[OcrPage]]


def ocr_page_tesseract(png_bytes: bytes) -> Result[OcrPage]:
    """OCR one PNG with Tesseract. Never raises; code "tesseract_failed"."""
    try:
        import pytesseract
        from PIL import Image

        with Image.open(io.BytesIO(png_bytes)) as img:
            data = pytesseract.image_to_data(
                img, lang=OCR_LANG, output_type=pytesseract.Output.DICT
            )
    except Exception as exc:  # noqa: BLE001 - boundary: must not raise
        logger.warning("tesseract failed: %s", type(exc).__name__)
        return fail("tesseract_failed", f"Tesseract OCR failed: {type(exc).__name__}")

    lines: dict[tuple[int, int, int], list[str]] = {}
    confs: list[float] = []
    for i, word in enumerate(data.get("text", [])):
        word = (word or "").strip()
        try:
            conf = float(data["conf"][i])
        except (KeyError, ValueError, IndexError):
            conf = -1.0
        if not word or conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        confs.append(conf)
    text = "\n".join(" ".join(ws) for _, ws in sorted(lines.items()))
    avg = sum(confs) / len(confs) if confs else 0.0
    return ok(OcrPage(text=text, avg_confidence=avg))


def build_ocr(settings: Settings) -> OcrFn | None:
    """OCR callable for `SourceClients.ocr`, or None (disabled / no Tesseract binary)."""
    if not settings.ocr_enabled:
        logger.info("OCR disabled by config")
        return None
    if shutil.which("tesseract") is None:
        logger.warning("Tesseract binary not found; scanned PDFs will not be OCRed")
        return None
    return ocr_page_tesseract


def _render_png(pdf, index: int) -> bytes:
    bitmap = pdf[index].render(scale=RENDER_DPI / 72)
    image = bitmap.to_pil()
    buf = io.BytesIO()
    image.convert("RGB").save(buf, format="PNG")
    return buf.getvalue()


def _collapse(text: str) -> str:
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())


def parse_pdf_with_pages(
    pdf_bytes: bytes,
    ref: SourceFileRef,
    *,
    min_chars_per_page: int = 40,
    ocr: OcrFn | None = None,
    min_ocr_confidence: float = DEFAULT_MIN_OCR_CONFIDENCE,
) -> tuple[Result[ParsedDocument], list[PageInfo]]:
    """Same as `parse_pdf` but also returns per-page diagnostics."""
    try:
        return _parse(pdf_bytes, ref, min_chars_per_page, ocr, min_ocr_confidence)
    except Exception as exc:  # noqa: BLE001 - boundary: must not raise
        logger.warning("pdf parse failed: %s", type(exc).__name__)
        return fail("pdf_parse_failed", f"Could not read PDF: {type(exc).__name__}"), []


def parse_pdf(
    pdf_bytes: bytes,
    ref: SourceFileRef,
    *,
    min_chars_per_page: int = 40,
    ocr: OcrFn | None = None,
    min_ocr_confidence: float = DEFAULT_MIN_OCR_CONFIDENCE,
) -> Result[ParsedDocument]:
    return parse_pdf_with_pages(
        pdf_bytes,
        ref,
        min_chars_per_page=min_chars_per_page,
        ocr=ocr,
        min_ocr_confidence=min_ocr_confidence,
    )[0]


def _parse(pdf_bytes, ref, min_chars, ocr, min_conf):
    from pypdf import PdfReader

    if not pdf_bytes:
        return fail("pdf_parse_failed", "Empty PDF file"), []
    reader = PdfReader(io.BytesIO(pdf_bytes))
    if reader.is_encrypted and not reader.decrypt(""):
        return fail("pdf_parse_failed", "PDF is password protected"), []
    n_pages = len(reader.pages)
    if n_pages == 0:
        return fail("pdf_no_text", "PDF has no pages"), []

    pdfium_holder: list = [None]  # pdfium doc, opened lazily if some page needs OCR
    sections: list[ParsedSection] = []
    infos: list[PageInfo] = []
    warnings: list[str] = []

    for i in range(n_pages):
        n = i + 1
        try:
            raw = reader.pages[i].extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            logger.warning("pdf page %d text extraction failed: %s", n, type(exc).__name__)
            raw = ""
        text = _collapse(raw)
        info = PageInfo(page=n, method="none", chars=0)

        if len(text) >= min_chars:
            info.method, info.chars = "text", len(text)
        else:
            text = _ocr_page(pdf_bytes, i, n, text, ocr, min_conf, info, pdfium_holder)
        if text:
            info.chars = len(text)
            if info.method == "none":
                info.method = "text"  # sparse native text kept (OCR unavailable/failed)
            sections.append(
                ParsedSection(
                    heading_path=[],
                    text=text,
                    anchor_url=f"{ref.url}#page={n}",
                    locator=f"Page {n}",
                )
            )
        warnings.extend(f"Page {n}: {w}" for w in info.warnings)
        infos.append(info)

    if not sections:
        warnings.append("No extractable text on any page")
        return fail("pdf_no_text", "PDF contains no readable text", warnings=warnings), infos
    return ok(
        ParsedDocument(
            ref=ref,
            sections=sections,
            content_hash=compute_content_hash(sections),
            warnings=warnings,
        ),
        warnings,
    ), infos


def _ocr_page(pdf_bytes, index, n, sparse_text, ocr, min_conf, info, holder) -> str:
    """OCR one sparse page. Returns best text; records warnings on `info`."""
    if ocr is None:
        info.warnings.append("sparse text and OCR unavailable (scanned page may be missing)")
        return sparse_text
    try:
        if holder[0] is None:
            import pypdfium2

            holder[0] = pypdfium2.PdfDocument(pdf_bytes)
        png = _render_png(holder[0], index)
    except Exception as exc:  # noqa: BLE001
        logger.warning("pdf page %d render failed: %s", n, type(exc).__name__)
        info.warnings.append("could not render page for OCR")
        return sparse_text
    res = ocr(png)
    if not res.ok or res.value is None:
        info.warnings.append(f"OCR failed ({res.error.code if res.error else 'unknown'})")
        return sparse_text
    text = _collapse(res.value.text)
    conf = float(res.value.avg_confidence)
    info.method, info.confidence = "ocr", conf
    if not text:
        info.warnings.append("OCR found no text (blank or illegible scan)")
        return sparse_text
    if conf < min_conf:
        info.warnings.append(
            f"low OCR confidence {conf:.0f} (< {min_conf:.0f}); scan may be illegible"
        )
    # prefer OCR unless the native sparse text is somehow longer
    return text if len(text) >= len(sparse_text) else sparse_text
