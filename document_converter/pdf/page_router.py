"""Page-level PDF routing built on top of page_analyzer.

Routes each page independently to native text extraction, whole-page OCR, or
skip, returning one PageResult per page without merging them into a single
document.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from document_converter.engines.apple_vision_engine import AppleVisionOcrEngine
from document_converter.engines.base import Engine
from document_converter.engines.docling_engine import DoclingEngine
from document_converter.pdf.ocr_recovery import (
    DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
    DEFAULT_MAX_OCR_RETRIES,
    iter_fallback_engines,
    recover_ocr_page,
    run_with_retries,
    validate_max_fallback_attempts,
    validate_max_ocr_retries,
)
from document_converter.pdf.page_analyzer import (
    PageClassification,
    PageProfile,
    analyze_pdf_pages,
)

PageRoute = Literal["native", "ocr", "skip"]


@dataclass
class PageExtraction:
    """Output returned by a single-page native or OCR handler."""

    text: str = ""
    markdown: str = ""
    engine: str = ""
    warnings: list[str] = field(default_factory=list)


@dataclass
class PageResult:
    """Independent intermediate result for a single 1-based PDF page."""

    page_number: int  # 1-based
    route: PageRoute
    engine: str | None = None
    text: str = ""
    markdown: str = ""
    warnings: list[str] = field(default_factory=list)
    source_type: PageClassification = "unknown"
    error: str | None = None


PageHandler = Callable[[Path, int], PageExtraction]


def plan_page_route(profile: PageProfile) -> PageRoute:
    """Decide how a single analyzed PDF page should be processed."""
    if profile.classification == "text_based":
        return "native"
    if profile.classification in ("scanned", "hybrid"):
        return "ocr"
    # Both "blank" and "unknown" are skipped without OCR.
    return "skip"


def _extract_native_page(path: Path, page_number: int) -> PageExtraction:
    """Extract native text from a single 1-based PDF page using local libraries."""
    try:
        import pypdf
    except ImportError:
        pypdf = None

    if pypdf is not None:
        reader = pypdf.PdfReader(str(path))
        if page_number < 1 or page_number > len(reader.pages):
            raise IndexError(f"Page {page_number} out of range (1..{len(reader.pages)})")
        text = (reader.pages[page_number - 1].extract_text() or "").strip()
        return PageExtraction(text=text, markdown=text, engine="pypdf")

    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is not None:
        with fitz.open(str(path)) as doc:
            if page_number < 1 or page_number > len(doc):
                raise IndexError(f"Page {page_number} out of range (1..{len(doc)})")
            text = (doc[page_number - 1].get_text() or "").strip()
            return PageExtraction(text=text, markdown=text, engine="pymupdf")

    try:
        import pypdfium2
    except ImportError:
        pypdfium2 = None

    if pypdfium2 is not None:
        document = pypdfium2.PdfDocument(str(path))
        try:
            if page_number < 1 or page_number > len(document):
                raise IndexError(f"Page {page_number} out of range (1..{len(document)})")
            page = document[page_number - 1]
            try:
                textpage = page.get_textpage()
                try:
                    text = (textpage.get_text_bounded() or "").strip()
                finally:
                    textpage.close()
            finally:
                page.close()
            return PageExtraction(text=text, markdown=text, engine="pypdfium2")
        finally:
            document.close()

    raise RuntimeError(
        "No local native PDF text extractor available; install pypdf, pymupdf, or pypdfium2."
    )


def _write_single_page_pdf(source: Path, page_number: int, destination: Path) -> None:
    """Write a single 1-based page from ``source`` to ``destination``."""
    try:
        import pypdf
    except ImportError:
        pypdf = None

    if pypdf is not None:
        reader = pypdf.PdfReader(str(source))
        if page_number < 1 or page_number > len(reader.pages):
            raise IndexError(f"Page {page_number} out of range (1..{len(reader.pages)})")
        writer = pypdf.PdfWriter()
        writer.add_page(reader.pages[page_number - 1])
        with destination.open("wb") as handle:
            writer.write(handle)
        return

    try:
        import fitz
    except ImportError:
        fitz = None

    if fitz is not None:
        with fitz.open(str(source)) as src_doc:
            if page_number < 1 or page_number > len(src_doc):
                raise IndexError(f"Page {page_number} out of range (1..{len(src_doc)})")
            out_doc = fitz.open()
            try:
                out_doc.insert_pdf(src_doc, from_page=page_number - 1, to_page=page_number - 1)
                out_doc.save(str(destination))
            finally:
                out_doc.close()
        return

    try:
        import pypdfium2
    except ImportError:
        pypdfium2 = None

    if pypdfium2 is not None:
        source_doc = pypdfium2.PdfDocument(str(source))
        try:
            if page_number < 1 or page_number > len(source_doc):
                raise IndexError(f"Page {page_number} out of range (1..{len(source_doc)})")
            destination_doc = pypdfium2.PdfDocument.new()
            try:
                destination_doc.import_pages(source_doc, pages=[page_number - 1])
                destination_doc.save(str(destination))
            finally:
                destination_doc.close()
        finally:
            source_doc.close()
        return

    raise RuntimeError(
        "Cannot isolate single PDF page for OCR; install pypdf, pymupdf, or pypdfium2."
    )


def _default_local_ocr_engines() -> list[Engine]:
    """Return local OCR-capable engines already present in document_converter/engines/."""
    return [AppleVisionOcrEngine(), DoclingEngine()]


def _extract_ocr_page(
    path: Path,
    page_number: int,
    engines: Sequence[Engine] | None = None,
    *,
    max_ocr_retries: int = DEFAULT_MAX_OCR_RETRIES,
    max_fallback_attempts: int = DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
    retry_warnings: list[str] | None = None,
) -> PageExtraction:
    """Run whole-page OCR on a single 1-based PDF page using available local engines.

    Each engine is retried up to ``max_ocr_retries`` extra times. Fallback then
    tries the next unseen engine name and stops at ``max_fallback_attempts``.
    """
    retries = validate_max_ocr_retries(max_ocr_retries)
    fallback_attempts = validate_max_fallback_attempts(max_fallback_attempts)
    candidates = engines if engines is not None else _default_local_ocr_engines()
    errors: list[str] = []
    warnings_out = retry_warnings if retry_warnings is not None else []

    with tempfile.TemporaryDirectory() as tmp_dir:
        page_pdf = Path(tmp_dir) / f"page_{page_number}.pdf"
        _write_single_page_pdf(path, page_number, page_pdf)

        for engine in iter_fallback_engines(candidates, max_attempts=fallback_attempts):
            if not engine.can_handle(page_pdf):
                continue

            def _convert_once(current: Engine = engine) -> PageExtraction:
                result = current.convert(page_pdf, "none")
                markdown = (result.markdown or "").strip()
                text = (result.text or markdown).strip()
                return PageExtraction(
                    text=text,
                    markdown=markdown,
                    engine=result.engine,
                    warnings=list(result.warnings),
                )

            def _on_retry(
                retry_number: int,
                max_retries: int,
                exc: Exception,
                current: Engine = engine,
            ) -> None:
                warnings_out.append(
                    f"page {page_number} (ocr) retry {retry_number}/{max_retries}: "
                    f"{current.name}: {exc}"
                )

            try:
                extracted = run_with_retries(
                    _convert_once,
                    max_retries=retries,
                    on_retry=_on_retry,
                )
                if retry_warnings is None:
                    extracted.warnings = warnings_out + extracted.warnings
                return extracted
            except Exception as exc:
                errors.append(f"{engine.name}: {exc}")

    detail = "; ".join(errors) if errors else "no local OCR engine available"
    raise RuntimeError(f"OCR unavailable for page {page_number}: {detail}")


def route_pdf_pages(
    path: Path,
    *,
    profiles: Sequence[PageProfile] | None = None,
    native_handler: PageHandler | None = None,
    ocr_handler: PageHandler | None = None,
    ocr_engines: Sequence[Engine] | None = None,
    max_ocr_retries: int = DEFAULT_MAX_OCR_RETRIES,
    max_ocr_fallback_attempts: int = DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
) -> list[PageResult]:
    """Route every page of a PDF independently and return per-page PageResult entries.

    - ``text_based`` -> native text extraction (never sent to OCR)
    - ``scanned`` -> whole-page OCR
    - ``hybrid`` -> whole-page OCR
    - ``blank`` -> skipped, preserving 1-based page number with empty content
    - ``unknown`` -> skipped with a warning, never treated as scanned

    One page failing does not stop the remaining pages; the failure is recorded
    in that page's ``error`` and ``warnings`` with its 1-based page number.
    OCR pages retry transient handler failures up to ``max_ocr_retries`` extra
    times. Engine fallback is finite: each engine name is tried once, and the
    walk stops at ``max_ocr_fallback_attempts``.
    """
    path = Path(path)
    page_profiles = list(profiles) if profiles is not None else analyze_pdf_pages(path)
    native_fn = native_handler or _extract_native_page
    retries = validate_max_ocr_retries(max_ocr_retries)
    fallback_attempts = validate_max_fallback_attempts(max_ocr_fallback_attempts)

    results: list[PageResult] = []
    total_pages = len(page_profiles)
    try:
        from document_converter.conversion_control import report_progress
    except Exception:
        report_progress = None  # type: ignore[assignment]

    for profile in page_profiles:
        if report_progress is not None:
            report_progress(
                stage="pdf-pages",
                current_page=profile.page_number,
                total_pages=total_pages,
            )
        route = plan_page_route(profile)
        warnings = list(profile.warnings)

        if route == "skip":
            if profile.classification == "unknown":
                warnings.append(
                    f"page {profile.page_number}: unknown_page_classification; skipped without OCR"
                )
            results.append(
                PageResult(
                    page_number=profile.page_number,
                    route="skip",
                    engine=None,
                    text="",
                    markdown="",
                    warnings=warnings,
                    source_type=profile.classification,
                )
            )
            continue

        retry_warnings: list[str] = []
        try:
            if route == "ocr":
                extracted = recover_ocr_page(
                    path,
                    profile.page_number,
                    ocr_handler=ocr_handler,
                    engines=ocr_engines,
                    max_ocr_retries=retries,
                    max_fallback_attempts=fallback_attempts,
                    warnings=retry_warnings,
                )
                warnings.extend(retry_warnings)
            else:
                extracted = native_fn(path, profile.page_number)
            warnings.extend(extracted.warnings)
            results.append(
                PageResult(
                    page_number=profile.page_number,
                    route=route,
                    engine=extracted.engine or None,
                    text=extracted.text,
                    markdown=extracted.markdown,
                    warnings=warnings,
                    source_type=profile.classification,
                )
            )
        except Exception as exc:
            for warning in retry_warnings:
                if warning not in warnings:
                    warnings.append(warning)
            warnings.append(f"page {profile.page_number} ({route}) failed: {exc}")
            results.append(
                PageResult(
                    page_number=profile.page_number,
                    route=route,
                    engine=None,
                    text="",
                    markdown="",
                    warnings=warnings,
                    source_type=profile.classification,
                    error=str(exc),
                )
            )

    return results
