"""Structured page-coverage and quality summaries for CLI and the workbench.

Metrics stay separate: total pages, pages with text, OCR pages, uncovered
pages, and diagnostic warnings. This module never invents an accuracy
percentage.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from document_converter.models import ConversionResult


def _engine_tokens(engine_name: str | None) -> set[str]:
    return {part.strip() for part in str(engine_name or "").split(",") if part.strip()}


def _ocr_capable(engine_name: str | None) -> bool:
    return bool(_engine_tokens(engine_name) & {"docling", "marker", "mineru", "apple-vision"})


def _quality_payload(report) -> dict[str, Any]:
    metrics = {
        key: value
        for key, value in dict(report.metrics).items()
        if "accuracy" not in key.lower()
    }
    return {
        "status": report.status,
        "total_pages": report.total_pages,
        "processed_pages": report.processed_pages,
        "ocr_pages": report.ocr_pages,
        "failed_pages": list(report.failed_pages),
        "warnings": list(report.warnings),
        "metrics": metrics,
    }


def summarize_conversion(path: Path, result: ConversionResult) -> dict[str, Any]:
    """Build a coverage summary from a conversion result and local PDF analysis."""
    warnings = [str(item) for item in result.warnings if str(item).strip()]
    summary: dict[str, Any] = {
        "source": path.name,
        "engine": result.engine,
        "total_pages": 0,
        "pages_with_text_coverage": 0,
        "ocr_pages": 0,
        "empty_or_uncovered_pages": [],
        "warnings": warnings,
        "quality": None,
    }

    metadata = result.metadata or {}
    uncovered = [int(n) for n in metadata.get("uncovered_pages") or []]
    ocr_pages = [int(n) for n in metadata.get("ocr_pages") or []]

    if path.suffix.lower() != ".pdf":
        recovered = 1 if result.has_recovered_text() else 0
        summary["total_pages"] = 1
        summary["pages_with_text_coverage"] = recovered
        summary["empty_or_uncovered_pages"] = [] if recovered else [1]
        return summary

    try:
        from document_converter.pdf.page_analyzer import analyze_pdf_pages
    except Exception:
        analyze_pdf_pages = None  # type: ignore[assignment]

    profiles = []
    if analyze_pdf_pages is not None:
        try:
            profiles = analyze_pdf_pages(path)
        except Exception:
            profiles = []

    if profiles:
        summary["total_pages"] = len(profiles)
        text_pages = [
            profile.page_number
            for profile in profiles
            if profile.has_text_layer and not profile.needs_ocr
        ]
        needing_ocr = [profile.page_number for profile in profiles if profile.needs_ocr]
        summary["ocr_pages"] = len(ocr_pages or needing_ocr)
        covered_ocr = []
        if _ocr_capable(result.engine) and result.has_recovered_text():
            covered_ocr = [n for n in needing_ocr if n not in uncovered]
        covered = sorted(set(text_pages) | set(covered_ocr))
        summary["pages_with_text_coverage"] = len(covered)
        empty = [
            profile.page_number
            for profile in profiles
            if profile.classification == "blank"
            or (
                profile.needs_ocr
                and profile.page_number not in covered_ocr
            )
            or (
                not profile.has_text_layer
                and profile.classification not in {"blank"}
                and profile.page_number not in covered
            )
        ]
        if uncovered:
            empty = sorted(set(empty) | set(uncovered))
        summary["empty_or_uncovered_pages"] = empty
    else:
        profile = metadata.get("pdf_profile")
        page_count = int(getattr(profile, "page_count", 0) or 0)
        summary["total_pages"] = page_count
        summary["ocr_pages"] = len(ocr_pages)
        summary["empty_or_uncovered_pages"] = uncovered
        if result.has_recovered_text() and page_count:
            summary["pages_with_text_coverage"] = max(page_count - len(uncovered), 0)

    quality = metadata.get("quality_report")
    if isinstance(quality, dict):
        summary["quality"] = {
            key: value
            for key, value in quality.items()
            if key != "accuracy" and "accuracy" not in str(key).lower()
        }
    elif metadata.get("hybrid_pdf_coverage"):
        try:
            from document_converter.pdf.quality import evaluate_quality
            from document_converter.pdf.page_merger import merge_page_results
            from document_converter.pdf.page_router import PageResult
        except Exception:
            evaluate_quality = None  # type: ignore[assignment]
        else:
            page_results = metadata.get("page_results")
            if isinstance(page_results, list) and page_results and isinstance(page_results[0], PageResult):
                summary["quality"] = _quality_payload(evaluate_quality(merge_page_results(page_results)))

    return summary


def attach_coverage_summary(path: Path, result: ConversionResult) -> ConversionResult:
    summary = summarize_conversion(path, result)
    result.metadata["coverage_summary"] = summary
    return result


def format_coverage_lines(summary: dict[str, Any]) -> list[str]:
    uncovered = summary.get("empty_or_uncovered_pages") or []
    uncovered_label = ", ".join(str(n) for n in uncovered) if uncovered else "none"
    lines = [
        (
            f"coverage: {summary.get('source', 'document')}: "
            f"{summary.get('total_pages', 0)} pages, "
            f"{summary.get('pages_with_text_coverage', 0)} with text/OCR coverage, "
            f"{summary.get('ocr_pages', 0)} OCR pages, "
            f"uncovered/empty: {uncovered_label}"
        )
    ]
    quality = summary.get("quality")
    if isinstance(quality, dict) and quality.get("status"):
        lines.append(
            f"quality: status={quality['status']} "
            f"processed={quality.get('processed_pages', 0)} "
            f"failed={quality.get('failed_pages') or []}"
        )
    return lines
