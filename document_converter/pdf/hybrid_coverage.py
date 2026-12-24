"""Per-page coverage for mixed text-layer and scanned PDFs.

Whole-document readers that only extract a text layer silently omit scanned
pages in the same file. This module analyzes every page, OCRs the pages that
need it when an OCR engine is available, and otherwise records the uncovered
page numbers so callers cannot treat a partial conversion as complete.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from document_converter.engines.base import Engine
from document_converter.models import ConversionResult
from document_converter.pdf.page_analyzer import PageProfile, analyze_pdf_pages
from document_converter.pdf.page_merger import merge_page_results
from document_converter.pdf.page_router import (
    PageExtraction,
    _extract_native_page,
    _write_single_page_pdf,
    route_pdf_pages,
)

OCR_CAPABLE_ENGINES = frozenset({"docling", "marker", "mineru", "apple-vision"})

NativePageConverter = Callable[[Path, int], PageExtraction]
OcrPageConverter = Callable[[Path, int], PageExtraction]


def engine_covers_ocr(engine_name: str | None) -> bool:
    """True when the engine that produced a result can read scanned pages."""
    names = {part.strip() for part in str(engine_name or "").split(",") if part.strip()}
    return bool(names & OCR_CAPABLE_ENGINES)


def uncovered_pages_warning(page_numbers: Sequence[int]) -> str:
    listed = ", ".join(str(number) for number in page_numbers)
    if len(page_numbers) == 1:
        return (
            f"Page {listed} needs OCR and was not covered; "
            "the conversion is incomplete."
        )
    return (
        f"Pages {listed} need OCR and were not covered; "
        "the conversion is incomplete."
    )


def analyze_pdf_pages_safe(path: Path) -> list[PageProfile]:
    try:
        return analyze_pdf_pages(path)
    except Exception:
        return []


def pages_needing_ocr(profiles: Sequence[PageProfile]) -> list[int]:
    return [profile.page_number for profile in profiles if profile.needs_ocr]


def text_layer_pages(profiles: Sequence[PageProfile]) -> list[int]:
    return [
        profile.page_number
        for profile in profiles
        if profile.has_text_layer and not profile.needs_ocr
    ]


def _append_unique(target: list[str], message: str) -> None:
    if message and message not in target:
        target.append(message)


def _engine_page_converter(engine: Engine) -> OcrPageConverter:
    def _convert(path: Path, page_number: int) -> PageExtraction:
        with tempfile.TemporaryDirectory() as tmp_dir:
            page_pdf = Path(tmp_dir) / f"page_{page_number}.pdf"
            _write_single_page_pdf(path, page_number, page_pdf)
            from document_converter.engine_watchdog import convert_with_watchdog

            result = convert_with_watchdog(engine, page_pdf, "none")
            markdown = (result.markdown or "").strip()
            text = (result.text or markdown).strip()
            if not text and not markdown:
                raise RuntimeError(f"{engine.name} recovered no text on page {page_number}")
            return PageExtraction(
                text=text,
                markdown=markdown or text,
                engine=result.engine or engine.name,
                warnings=list(result.warnings),
            )

    return _convert


def native_page_extraction(
    path: Path,
    page_number: int,
    native_engine: Engine | None = None,
) -> PageExtraction:
    """Read one text-layer page, preferring the model-free PDF engine when given."""
    if native_engine is not None:
        try:
            return _engine_page_converter(native_engine)(path, page_number)
        except Exception:
            pass
    return _extract_native_page(path, page_number)


def convert_pdf_by_page(
    path: Path,
    *,
    profiles: Sequence[PageProfile] | None = None,
    native_engine: Engine | None = None,
    ocr_engines: Sequence[Engine] | None = None,
    native_handler: NativePageConverter | None = None,
    ocr_handler: OcrPageConverter | None = None,
) -> ConversionResult:
    """Convert a PDF page by page and merge the results in page order."""
    page_profiles = list(profiles) if profiles is not None else analyze_pdf_pages_safe(path)

    def _native(current_path: Path, page_number: int) -> PageExtraction:
        if native_handler is not None:
            return native_handler(current_path, page_number)
        return native_page_extraction(current_path, page_number, native_engine)

    page_results = route_pdf_pages(
        path,
        profiles=page_profiles or None,
        native_handler=_native,
        ocr_handler=ocr_handler,
        ocr_engines=list(ocr_engines) if ocr_engines is not None else None,
    )
    merged = merge_page_results(page_results)
    try:
        from document_converter.pdf.quality import evaluate_quality

        quality_report = evaluate_quality(merged)
    except Exception:
        quality_report = None

    engines_used: list[str] = []
    uncovered: list[int] = []
    warnings = list(merged.warnings)
    for page in merged.pages:
        if page.engine and page.engine not in engines_used:
            engines_used.append(page.engine)
        profile = next((item for item in page_profiles if item.page_number == page.page_number), None)
        needs_ocr = bool(profile.needs_ocr) if profile is not None else page.route == "ocr"
        recovered = bool((page.markdown or page.text).strip())
        if needs_ocr and (page.error is not None or not recovered):
            uncovered.append(page.page_number)

    if uncovered:
        _append_unique(warnings, uncovered_pages_warning(uncovered))

    markdown = merged.markdown or None
    text = merged.text or None
    result = ConversionResult(
        source=path,
        engine=",".join(engines_used) if engines_used else "page-coverage",
        markdown=markdown,
        text=text,
        html=None,
        json_text=None,
        warnings=warnings,
        metadata={
            "hybrid_pdf_coverage": True,
            "ocr_pages": pages_needing_ocr(page_profiles),
            "uncovered_pages": uncovered,
            "page_coverage_json": (
                "omitted; per-page conversion JSON cannot be assembled into a "
                "faithful whole-document export"
            ),
        },
    )
    if quality_report is not None:
        result.metadata["quality_report"] = {
            "status": quality_report.status,
            "total_pages": quality_report.total_pages,
            "processed_pages": quality_report.processed_pages,
            "ocr_pages": quality_report.ocr_pages,
            "failed_pages": list(quality_report.failed_pages),
            "warnings": list(quality_report.warnings),
            "metrics": dict(quality_report.metrics),
        }
    if uncovered:
        result.metadata["incomplete_pdf_coverage"] = True
    return result


def fill_uncovered_pdf_pages(
    path: Path,
    result: ConversionResult,
    *,
    ocr_engines: Sequence[Engine] | None = None,
    native_engine: Engine | None = None,
) -> ConversionResult:
    """After a successful whole-document conversion, cover mixed scanned pages.

    OCR-capable engines that already converted the whole document are left
    unchanged so Docling keeps its structure. Text-layer-only engines are
    checked against every page: uncovered ``needs_ocr`` pages are OCRed and
    merged in order when possible, otherwise the original output is kept and
    the missing page numbers are recorded as warnings.
    """
    if path.suffix.lower() != ".pdf":
        return result

    profiles = analyze_pdf_pages_safe(path)
    ocr_pages = pages_needing_ocr(profiles)
    if not ocr_pages:
        return result
    if engine_covers_ocr(result.engine):
        return result

    engines = list(ocr_engines or [])
    if engines:
        covered = convert_pdf_by_page(
            path,
            profiles=profiles,
            native_engine=native_engine,
            ocr_engines=engines,
        )
        if covered.has_recovered_text():
            for warning in result.warnings:
                _append_unique(covered.warnings, warning)
            return covered

    _append_unique(result.warnings, uncovered_pages_warning(ocr_pages))
    result.metadata["ocr_pages"] = ocr_pages
    result.metadata["uncovered_pages"] = ocr_pages
    result.metadata["incomplete_pdf_coverage"] = True
    return result


def convert_office_ocr_pdf(
    path: Path,
    *,
    native_engine: Engine,
    ocr_engine: Engine,
) -> ConversionResult:
    """Office-ocr PDF path: native text-layer pages plus OCR on scanned pages."""
    profiles = analyze_pdf_pages_safe(path)
    ocr_pages = pages_needing_ocr(profiles)
    text_pages = text_layer_pages(profiles)

    if not profiles or not ocr_pages:
        from document_converter.engine_watchdog import convert_with_watchdog

        result = convert_with_watchdog(native_engine, path, "none")
        if result.has_recovered_text():
            return result
        return convert_with_watchdog(ocr_engine, path, "none")

    if not text_pages:
        from document_converter.engine_watchdog import convert_with_watchdog

        return convert_with_watchdog(ocr_engine, path, "none")

    mixed = convert_pdf_by_page(
        path,
        profiles=profiles,
        native_engine=native_engine,
        ocr_engines=[ocr_engine],
    )
    if mixed.has_recovered_text():
        return mixed

    from document_converter.engine_watchdog import convert_with_watchdog

    native = convert_with_watchdog(native_engine, path, "none")
    if native.has_recovered_text():
        return fill_uncovered_pdf_pages(
            path,
            native,
            ocr_engines=[ocr_engine],
            native_engine=native_engine,
        )
    return convert_with_watchdog(ocr_engine, path, "none")
