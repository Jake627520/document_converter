"""Rule-based diagnostic quality evaluator for merged PDF page results.

Inspects an already-merged ``MergedDocument`` (or a sequence of ``PageResult``
converted via ``merge_page_results()``) and returns a non-destructive
``QualityReport``.

This evaluator is strictly rule-based:
- It does not use an AI model or external APIs.
- It does not compute CER, WER, or an "accuracy percentage".
- It does not modify the input document, its pages, or any source PDF.
- Layout validation: reading-order analysis (e.g. multi-column layout order),
  heading-hierarchy validation, table-structure validation, and page-to-block
  correspondence checks run when ``layout_blocks`` and/or ``tables`` are
  provided to ``evaluate_quality()`` (or directly via
  ``document_converter.pdf.layout.validate_layout()``). When layout geometry is
  not supplied, those checks are omitted rather than inventing geometry.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from document_converter.pdf.layout import (
    CoordinateOrigin,
    LayoutBlock,
    TableStructure,
    validate_layout,
)
from document_converter.pdf.page_merger import MergedDocument, merge_page_results
from document_converter.pdf.page_router import PageResult

QualityStatus = Literal["good", "warning", "poor", "unknown"]

# Explicit, documented rule-based thresholds.
REPLACEMENT_CHAR_WARNING_THRESHOLD: float = 0.005
REPLACEMENT_CHAR_POOR_THRESHOLD: float = 0.05
EMPTY_OUTPUT_POOR_THRESHOLD: float = 0.25
REPETITION_WARNING_THRESHOLD: float = 0.30
MIN_NON_TRIVIAL_LINE_LENGTH: int = 8


@dataclass
class QualityReport:
    """Diagnostic quality summary for a merged PDF conversion result."""

    total_pages: int
    processed_pages: int
    ocr_pages: int
    failed_pages: list[int] = field(default_factory=list)  # 1-based page numbers
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    status: QualityStatus = "unknown"


def _append_unique(target: list[str], message: str) -> None:
    if message and message not in target:
        target.append(message)


def evaluate_quality(
    document: MergedDocument | Sequence[PageResult],
    *,
    layout_blocks: Sequence[LayoutBlock] | None = None,
    tables: Sequence[TableStructure] | None = None,
    coordinate_origin: CoordinateOrigin | None = None,
) -> QualityReport:
    """Evaluate a ``MergedDocument`` using rule-based diagnostic checks.

    If a sequence of ``PageResult`` is provided, it is converted via the
    existing ``merge_page_results()`` function without reimplementing merging.
    When ``layout_blocks`` and/or ``tables`` are provided, reading-order,
    heading-hierarchy, table-structure, and page-to-block correspondence checks
    are also included in the report.
    Never mutates ``document`` and never raises on poor/warning quality.
    """
    merged = (
        document
        if isinstance(document, MergedDocument)
        else merge_page_results(document)
    )

    if not merged.pages:
        return QualityReport(
            total_pages=0,
            processed_pages=0,
            ocr_pages=0,
            failed_pages=[],
            warnings=list(merged.warnings),
            metrics={
                "page_coverage": 0.0,
                "empty_output_pages": 0.0,
                "empty_output_ratio": 0.0,
                "replacement_char_ratio": 0.0,
                "repetition_ratio": 0.0,
            },
            status="unknown",
        )

    warnings: list[str] = []
    for warning in merged.warnings:
        _append_unique(warnings, warning)

    total_pages = len(merged.pages)
    ocr_pages = sum(1 for page in merged.pages if page.route == "ocr")
    processed_pages = sum(
        1
        for page in merged.pages
        if page.route in ("native", "ocr") and page.error is None
    )
    failed_pages = sorted(
        page.page_number for page in merged.pages if page.error is not None
    )

    # 1. Page coverage and gap / duplicate detection.
    positive_numbers = [page.page_number for page in merged.pages if page.page_number >= 1]
    invalid_numbers = [page.page_number for page in merged.pages if page.page_number < 1]
    page_counts = Counter(page.page_number for page in merged.pages)
    duplicate_numbers = sorted(num for num, count in page_counts.items() if count > 1)

    missing_pages: list[int] = []
    if positive_numbers:
        expected_span = max(positive_numbers)
        present_set = set(positive_numbers)
        missing_pages = [n for n in range(1, expected_span + 1) if n not in present_set]
        page_coverage = len(present_set) / expected_span
    else:
        page_coverage = 0.0

    if missing_pages and not any("missing page_number" in w for w in warnings):
        missing_label = ", ".join(str(n) for n in missing_pages)
        _append_unique(warnings, f"missing page_number(s): {missing_label}")

    if invalid_numbers and not any("invalid page_number" in w for w in warnings):
        invalid_label = ", ".join(str(n) for n in invalid_numbers)
        _append_unique(warnings, f"invalid page_number(s): {invalid_label}")

    for dup in duplicate_numbers:
        if not any(f"duplicate page_number {dup}" in w for w in warnings):
            _append_unique(
                warnings,
                f"duplicate page_number {dup} ({page_counts[dup]} entries)",
            )

    for page in merged.pages:
        if page.error is not None:
            if not any(
                f"page {page.page_number}" in w and page.error in w for w in warnings
            ):
                _append_unique(
                    warnings,
                    f"page {page.page_number} ({page.route}) failed: {page.error}",
                )

    # 2. Empty-output risk (non-blank, non-skipped, non-failed pages with empty output).
    empty_output_page_numbers = [
        page.page_number
        for page in merged.pages
        if page.route != "skip"
        and page.error is None
        and page.source_type != "blank"
        and not page.text.strip()
        and not page.markdown.strip()
    ]
    non_blank_pages = [page for page in merged.pages if page.source_type != "blank"]
    empty_output_ratio = (
        len(empty_output_page_numbers) / len(non_blank_pages)
        if non_blank_pages
        else 0.0
    )
    if empty_output_page_numbers:
        pages_label = ", ".join(str(n) for n in empty_output_page_numbers)
        _append_unique(
            warnings,
            f"empty output on non-blank page(s): {pages_label}",
        )

    unknown_skipped_pages = [
        page.page_number
        for page in merged.pages
        if page.route == "skip" and page.source_type == "unknown"
    ]
    for page_num in unknown_skipped_pages:
        if not any(
            f"page {page_num}" in w and "unknown" in w.lower() for w in warnings
        ):
            _append_unique(
                warnings,
                f"page {page_num}: unknown_page_classification; skipped without OCR",
            )

    # 3. Replacement-character ratio (U+FFFD in concatenated page texts).
    combined_page_text = "".join(page.text for page in merged.pages)
    if combined_page_text:
        replacement_char_ratio = combined_page_text.count("\ufffd") / len(
            combined_page_text
        )
    else:
        replacement_char_ratio = 0.0

    if replacement_char_ratio >= REPLACEMENT_CHAR_WARNING_THRESHOLD:
        _append_unique(
            warnings,
            f"elevated Unicode replacement-character ratio: {replacement_char_ratio:.3f}",
        )

    # 4. Repetition ratio (repeated non-trivial lines across page texts).
    non_trivial_lines: list[str] = []
    for page in merged.pages:
        for raw_line in page.text.splitlines():
            stripped = raw_line.strip()
            if len(stripped) >= MIN_NON_TRIVIAL_LINE_LENGTH:
                non_trivial_lines.append(stripped)

    if non_trivial_lines:
        line_counts = Counter(non_trivial_lines)
        repeated_lines = sum(count - 1 for count in line_counts.values() if count > 1)
        repetition_ratio = repeated_lines / len(non_trivial_lines)
    else:
        repetition_ratio = 0.0

    if repetition_ratio >= REPETITION_WARNING_THRESHOLD:
        _append_unique(
            warnings,
            f"high repeated-line ratio: {repetition_ratio:.3f} (text left unchanged)",
        )

    # 5. Optional layout, heading, table, and page-block correspondence checks.
    layout_has_issues = False
    layout_metrics: dict[str, float] = {}
    if layout_blocks is not None or tables is not None:
        layout_report = validate_layout(
            layout_blocks or (),
            tables=tables or (),
            coordinate_origin=coordinate_origin,
            valid_page_numbers=[page.page_number for page in merged.pages],
        )
        for warning in layout_report.warnings:
            _append_unique(warnings, warning)
        layout_metrics = {
            "layout_multi_column_pages": layout_report.metrics["multi_column_pages"],
            "layout_heading_issues": layout_report.metrics["heading_issues"],
            "layout_table_issues": layout_report.metrics["table_issues"],
            "layout_correspondence_issues": layout_report.metrics[
                "correspondence_issues"
            ],
        }
        layout_has_issues = bool(layout_report.warnings)

    # 6. Status decision.
    is_poor = (
        bool(failed_pages)
        or page_coverage < 1.0
        or bool(invalid_numbers)
        or empty_output_ratio >= EMPTY_OUTPUT_POOR_THRESHOLD
        or replacement_char_ratio >= REPLACEMENT_CHAR_POOR_THRESHOLD
    )
    is_warning = (
        bool(duplicate_numbers)
        or bool(unknown_skipped_pages)
        or bool(empty_output_page_numbers)
        or replacement_char_ratio >= REPLACEMENT_CHAR_WARNING_THRESHOLD
        or repetition_ratio >= REPETITION_WARNING_THRESHOLD
        or layout_has_issues
    )

    if is_poor:
        status: QualityStatus = "poor"
    elif is_warning:
        status = "warning"
    else:
        status = "good"

    metrics = {
        "page_coverage": page_coverage,
        "empty_output_pages": float(len(empty_output_page_numbers)),
        "empty_output_ratio": empty_output_ratio,
        "replacement_char_ratio": replacement_char_ratio,
        "repetition_ratio": repetition_ratio,
        **layout_metrics,
    }

    return QualityReport(
        total_pages=total_pages,
        processed_pages=processed_pages,
        ocr_pages=ocr_pages,
        failed_pages=failed_pages,
        warnings=warnings,
        metrics=metrics,
        status=status,
    )
