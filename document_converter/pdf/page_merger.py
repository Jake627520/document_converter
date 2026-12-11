"""Ordered page-level PDF result merger.

Merges independent per-page ``PageResult`` entries produced by
``route_pdf_pages()`` into one ordered ``MergedDocument`` while preserving
per-page provenance, blank/skipped page positions, and failure diagnostics.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from document_converter.pdf.page_analyzer import PageClassification
from document_converter.pdf.page_router import PageResult, PageRoute

DEFAULT_PAGE_SEPARATOR = "\n\n"


@dataclass
class MergedPage:
    """Single 1-based page entry in a merged document, preserving provenance."""

    page_number: int  # 1-based
    route: PageRoute
    engine: str | None = None
    text: str = ""
    markdown: str = ""
    warnings: list[str] = field(default_factory=list)
    source_type: PageClassification = "unknown"
    error: str | None = None


@dataclass
class MergedDocument:
    """Ordered whole-document view merged from independent per-page results."""

    pages: list[MergedPage] = field(default_factory=list)
    text: str = ""
    markdown: str = ""
    warnings: list[str] = field(default_factory=list)


def _append_unique(target: list[str], message: str) -> None:
    if message and message not in target:
        target.append(message)


def merge_page_results(
    results: Sequence[PageResult],
    *,
    separator: str = DEFAULT_PAGE_SEPARATOR,
) -> MergedDocument:
    """Merge independent ``PageResult`` entries into one ordered ``MergedDocument``.

    - Orders pages ascending by 1-based ``page_number`` (stable for duplicates).
    - Preserves every page entry in ``MergedDocument.pages``, including blank,
      skipped, and failed pages, without inventing text for them.
    - Records warnings for per-page errors (with 1-based page number), page
      number gaps, duplicate page numbers, and non-positive page numbers.
    - Concatenates non-empty page markdown and text in page-number order using
      ``separator`` without inserting placeholder text for empty pages.
    """
    if not results:
        return MergedDocument()

    ordered_inputs = sorted(results, key=lambda item: item.page_number)
    merged_pages: list[MergedPage] = []
    merged_warnings: list[str] = []
    text_parts: list[str] = []
    markdown_parts: list[str] = []

    counts = Counter(item.page_number for item in ordered_inputs)
    seen_duplicates: set[int] = set()
    positive_numbers: list[int] = []

    for item in ordered_inputs:
        is_empty_route = item.route == "skip" or item.error is not None
        page_text = "" if is_empty_route else item.text
        page_markdown = "" if is_empty_route else item.markdown
        page_warnings = list(item.warnings)

        merged_page = MergedPage(
            page_number=item.page_number,
            route=item.route,
            engine=item.engine,
            text=page_text,
            markdown=page_markdown,
            warnings=page_warnings,
            source_type=item.source_type,
            error=item.error,
        )
        merged_pages.append(merged_page)

        for warning in page_warnings:
            _append_unique(merged_warnings, warning)

        if item.error is not None:
            _append_unique(
                merged_warnings,
                f"page {item.page_number} ({item.route}) failed: {item.error}",
            )

        if item.page_number < 1:
            _append_unique(
                merged_warnings,
                f"invalid page_number {item.page_number} (expected >= 1)",
            )
        else:
            positive_numbers.append(item.page_number)

        if counts[item.page_number] > 1 and item.page_number not in seen_duplicates:
            seen_duplicates.add(item.page_number)
            _append_unique(
                merged_warnings,
                f"duplicate page_number {item.page_number} ({counts[item.page_number]} entries)",
            )

        if not is_empty_route:
            stripped_text = page_text.strip()
            if stripped_text:
                text_parts.append(stripped_text)
            stripped_markdown = page_markdown.strip()
            if stripped_markdown:
                markdown_parts.append(stripped_markdown)

    if positive_numbers:
        distinct_positive = sorted(set(positive_numbers))
        expected = 1
        for num in distinct_positive:
            if num > expected:
                if num - expected == 1:
                    _append_unique(merged_warnings, f"missing page_number {expected}")
                else:
                    _append_unique(
                        merged_warnings,
                        f"missing page_numbers {expected}-{num - 1}",
                    )
            expected = num + 1

    return MergedDocument(
        pages=merged_pages,
        text=separator.join(text_parts),
        markdown=separator.join(markdown_parts),
        warnings=merged_warnings,
    )
