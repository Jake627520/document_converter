"""Rule-based PDF layout, reading-order, heading, and table validation.

Provides offline, deterministic, geometry-aware validation for:
- Multi-column page detection
- Reading-order reconstruction (column-major left-to-right, top-to-bottom)
- Heading hierarchy validation (non-mutating)
- Table structure validation (headers, row/column consistency, cell text)
- Page-to-block correspondence verification
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
import html as html_lib
from html.parser import HTMLParser
from pathlib import Path
import re
from typing import Literal

BlockRole = Literal["paragraph", "heading", "table", "cell", "other"]
CoordinateOrigin = Literal["top_left", "bottom_left"]


@dataclass(frozen=True)
class BoundingBox:
    """Axis-aligned bounding box for a layout block."""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass(frozen=True)
class LayoutBlock:
    """Single positioned or structured content block belonging to a 1-based page."""

    block_id: str
    page_number: int  # 1-based
    text: str
    role: BlockRole = "paragraph"
    bbox: BoundingBox | None = None
    column_index: int | None = None
    heading_level: int | None = None
    table_id: str | None = None
    row_index: int | None = None
    col_index: int | None = None
    coordinate_origin: CoordinateOrigin | None = None


@dataclass(frozen=True)
class TableStructure:
    """Structured representation of a table on a 1-based PDF page."""

    table_id: str
    page_number: int  # 1-based
    headers: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    expected_rows: int | None = None
    expected_cols: int | None = None


@dataclass
class ColumnLayoutAnalysis:
    """Column-detection summary for a single 1-based page."""

    page_number: int
    column_count: int
    is_multi_column: bool
    column_assignments: dict[str, int] = field(default_factory=dict)


@dataclass
class HeadingValidationResult:
    """Result of validating heading hierarchy across ordered blocks."""

    valid: bool
    headings: list[LayoutBlock] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)


@dataclass
class TableValidationResult:
    """Result of validating a single table's structure."""

    table_id: str
    page_number: int
    valid: bool
    row_count: int
    col_count: int
    has_header: bool
    issues: list[str] = field(default_factory=list)


@dataclass
class PageBlockCorrespondence:
    """Verification that every block maps cleanly to a valid 1-based page."""

    page_to_block_ids: dict[int, list[str]] = field(default_factory=dict)
    block_to_page: dict[str, int] = field(default_factory=dict)
    valid: bool = True
    issues: list[str] = field(default_factory=list)


@dataclass
class LayoutValidationReport:
    """Combined layout, reading-order, heading, table, and correspondence report."""

    ordered_blocks: list[LayoutBlock] = field(default_factory=list)
    columns_by_page: dict[int, ColumnLayoutAnalysis] = field(default_factory=dict)
    heading_validation: HeadingValidationResult = field(
        default_factory=lambda: HeadingValidationResult(valid=True)
    )
    table_validations: list[TableValidationResult] = field(default_factory=list)
    correspondence: PageBlockCorrespondence = field(
        default_factory=PageBlockCorrespondence
    )
    warnings: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)


def extract_pdf_layout_blocks(path: Path) -> list[LayoutBlock]:
    """Extract positioned text blocks from a digital PDF using ``pypdf``.

    Returns blocks in PDF bottom-left coordinate space (``y`` increases upward).
    Font sizes >= 18pt are tagged as heading level 1 and >= 15pt as level 2
    when present; smaller text defaults to ``paragraph``.
    """
    import pypdf

    reader = pypdf.PdfReader(str(Path(path)))
    blocks: list[LayoutBlock] = []

    for page_index, page in enumerate(reader.pages, start=1):
        raw_items: list[tuple[str, float, float, float]] = []

        def _visitor(text: str, _cm, tm, _font_dict, font_size: float) -> None:
            cleaned = text.strip()
            if not cleaned:
                return
            x = float(tm[4]) if tm and len(tm) >= 6 else 0.0
            y = float(tm[5]) if tm and len(tm) >= 6 else 0.0
            size = float(font_size) if font_size else 12.0
            raw_items.append((cleaned, x, y, size))

        page.extract_text(visitor_text=_visitor)

        for item_index, (cleaned, x, y, size) in enumerate(raw_items, start=1):
            est_width = max(size * 0.5 * len(cleaned), size)
            role: BlockRole = "paragraph"
            heading_level: int | None = None
            if size >= 18.0:
                role = "heading"
                heading_level = 1
            elif size >= 15.0:
                role = "heading"
                heading_level = 2

            blocks.append(
                LayoutBlock(
                    block_id=f"p{page_index}-b{item_index}",
                    page_number=page_index,
                    text=cleaned,
                    role=role,
                    bbox=BoundingBox(x0=x, y0=y, x1=x + est_width, y1=y + size),
                    heading_level=heading_level,
                    coordinate_origin="bottom_left",
                )
            )

    return blocks


def analyze_page_columns(
    blocks: Sequence[LayoutBlock],
    *,
    column_gap_threshold: float = 24.0,
) -> dict[int, ColumnLayoutAnalysis]:
    """Detect single- or multi-column layout per 1-based page.

    Uses explicit ``column_index`` values when present on all blocks of a page;
    otherwise clusters blocks horizontally from their ``bbox.x0``/``bbox.x1``
    intervals using ``column_gap_threshold``.
    """
    by_page: dict[int, list[LayoutBlock]] = defaultdict(list)
    for block in blocks:
        by_page[block.page_number].append(block)

    analyses: dict[int, ColumnLayoutAnalysis] = {}
    for page_number in sorted(by_page):
        page_blocks = by_page[page_number]

        if all(block.column_index is not None for block in page_blocks):
            raw_cols = sorted({int(block.column_index) for block in page_blocks if block.column_index is not None})
            col_remap = {col: idx for idx, col in enumerate(raw_cols)}
            assignments = {
                block.block_id: col_remap[int(block.column_index)]
                for block in page_blocks
                if block.column_index is not None
            }
            col_count = len(raw_cols)
            analyses[page_number] = ColumnLayoutAnalysis(
                page_number=page_number,
                column_count=col_count,
                is_multi_column=col_count > 1,
                column_assignments=assignments,
            )
            continue

        positioned = [block for block in page_blocks if block.bbox is not None]
        if not positioned:
            assignments = {block.block_id: 0 for block in page_blocks}
            analyses[page_number] = ColumnLayoutAnalysis(
                page_number=page_number,
                column_count=1 if page_blocks else 0,
                is_multi_column=False,
                column_assignments=assignments,
            )
            continue

        # Sort positioned blocks by x0 and group into non-overlapping horizontal bands.
        sorted_by_x = sorted(positioned, key=lambda b: (b.bbox.x0, b.bbox.x1))  # type: ignore[union-attr]
        bands: list[list[LayoutBlock]] = []
        band_max_x1: list[float] = []

        for block in sorted_by_x:
            assert block.bbox is not None
            if not bands:
                bands.append([block])
                band_max_x1.append(block.bbox.x1)
                continue

            if block.bbox.x0 - band_max_x1[-1] >= column_gap_threshold:
                bands.append([block])
                band_max_x1.append(block.bbox.x1)
            else:
                bands[-1].append(block)
                band_max_x1[-1] = max(band_max_x1[-1], block.bbox.x1)

        assignments = {}
        for col_idx, band in enumerate(bands):
            for block in band:
                assignments[block.block_id] = col_idx
        for block in page_blocks:
            if block.block_id not in assignments:
                assignments[block.block_id] = (
                    int(block.column_index) if block.column_index is not None else 0
                )

        col_count = len(bands)
        analyses[page_number] = ColumnLayoutAnalysis(
            page_number=page_number,
            column_count=col_count,
            is_multi_column=col_count > 1,
            column_assignments=assignments,
        )

    return analyses


def detect_reading_order(
    blocks: Sequence[LayoutBlock],
    *,
    coordinate_origin: CoordinateOrigin | None = None,
    column_gap_threshold: float = 24.0,
) -> list[LayoutBlock]:
    """Return blocks in deterministic reading order without mutating inputs.

    Order:
    1. Ascending 1-based ``page_number``.
    2. Within each page, ascending column index (left-to-right).
    3. Within each column, top-to-bottom (ascending ``y0`` for ``top_left``;
       descending ``y0`` for ``bottom_left``), then left-to-right ``x0``.

    When ``coordinate_origin`` is ``None`` (the default), each block's own
    ``coordinate_origin`` is respected, falling back to ``"top_left"``.
    Passing an explicit ``coordinate_origin`` overrides per-block metadata.
    """
    if not blocks:
        return []

    columns_by_page = analyze_page_columns(
        blocks, column_gap_threshold=column_gap_threshold
    )
    indexed_blocks = list(enumerate(blocks))

    def _sort_key(item: tuple[int, LayoutBlock]) -> tuple[int, int, int, float, float, int]:
        orig_idx, block = item
        page_analysis = columns_by_page.get(block.page_number)
        col_idx = (
            page_analysis.column_assignments.get(block.block_id, 0)
            if page_analysis is not None
            else 0
        )
        if block.bbox is None:
            return (block.page_number, col_idx, 1, 0.0, 0.0, orig_idx)
        effective_origin = (
            coordinate_origin
            if coordinate_origin is not None
            else (block.coordinate_origin or "top_left")
        )
        y_key = block.bbox.y0 if effective_origin == "top_left" else -block.bbox.y0
        return (block.page_number, col_idx, 0, y_key, block.bbox.x0, orig_idx)

    return [block for _, block in sorted(indexed_blocks, key=_sort_key)]


def validate_heading_hierarchy(
    blocks: Sequence[LayoutBlock],
) -> HeadingValidationResult:
    """Validate heading hierarchy on ordered blocks without mutating text.

    Rules:
    - Heading levels must be integers in ``1..6``.
    - Heading text must be non-empty.
    - The first heading should start at level 1 (H1).
    - Heading levels must not skip levels when descending (e.g. H1 -> H3).
    """
    headings = [block for block in blocks if block.role == "heading"]
    issues: list[str] = []
    prev_level: int | None = None

    for heading in headings:
        if not heading.text.strip():
            issues.append(
                f"empty heading text on page {heading.page_number} (block {heading.block_id})"
            )

        level = heading.heading_level
        if level is None or level < 1 or level > 6:
            issues.append(
                f"invalid heading level {level!r} on page {heading.page_number} "
                f"(block {heading.block_id})"
            )
            continue

        if prev_level is None:
            if level > 1:
                issues.append(
                    f"first heading starts at H{level} instead of H1 on page "
                    f"{heading.page_number} (block {heading.block_id})"
                )
        elif level > prev_level + 1:
            issues.append(
                f"skipped heading level from H{prev_level} to H{level} on page "
                f"{heading.page_number} (block {heading.block_id})"
            )

        prev_level = level

    return HeadingValidationResult(
        valid=not issues,
        headings=headings,
        issues=issues,
    )


def build_table_from_blocks(
    table_id: str,
    page_number: int,
    blocks: Sequence[LayoutBlock],
    *,
    first_row_is_header: bool = True,
) -> TableStructure:
    """Assemble a ``TableStructure`` from cell ``LayoutBlock`` entries."""
    cells = [
        block
        for block in blocks
        if block.role == "cell"
        and block.table_id == table_id
        and block.page_number == page_number
        and block.row_index is not None
        and block.col_index is not None
    ]
    if not cells:
        return TableStructure(table_id=table_id, page_number=page_number)

    max_row = max(int(cell.row_index) for cell in cells if cell.row_index is not None)
    max_col = max(int(cell.col_index) for cell in cells if cell.col_index is not None)
    grid: list[list[str]] = [["" for _ in range(max_col + 1)] for _ in range(max_row + 1)]
    for cell in cells:
        assert cell.row_index is not None and cell.col_index is not None
        grid[cell.row_index][cell.col_index] = cell.text.strip()

    if first_row_is_header and grid:
        headers = tuple(grid[0])
        rows = tuple(tuple(row) for row in grid[1:])
    else:
        headers = ()
        rows = tuple(tuple(row) for row in grid)

    return TableStructure(
        table_id=table_id,
        page_number=page_number,
        headers=headers,
        rows=rows,
    )


def validate_table_structure(table: TableStructure) -> TableValidationResult:
    """Validate a table's header presence, row/column consistency, and cell text."""
    issues: list[str] = []

    if table.page_number < 1:
        issues.append(
            f"table {table.table_id}: invalid page_number {table.page_number} (expected >= 1)"
        )

    has_header = bool(table.headers) and all(cell.strip() for cell in table.headers)
    if not table.headers:
        issues.append(f"table {table.table_id} (page {table.page_number}): missing headers")
    elif not has_header:
        issues.append(
            f"table {table.table_id} (page {table.page_number}): empty header cell(s)"
        )

    row_count = len(table.rows)
    if row_count == 0:
        issues.append(f"table {table.table_id} (page {table.page_number}): no data rows")

    col_count = (
        len(table.headers)
        if table.headers
        else (len(table.rows[0]) if table.rows else 0)
    )

    if table.expected_rows is not None and row_count != table.expected_rows:
        issues.append(
            f"table {table.table_id} (page {table.page_number}): expected "
            f"{table.expected_rows} row(s), got {row_count}"
        )

    if table.expected_cols is not None and col_count != table.expected_cols:
        issues.append(
            f"table {table.table_id} (page {table.page_number}): expected "
            f"{table.expected_cols} column(s), got {col_count}"
        )

    for row_idx, row in enumerate(table.rows):
        if len(row) != col_count:
            issues.append(
                f"table {table.table_id} (page {table.page_number}): row {row_idx} "
                f"has {len(row)} column(s), expected {col_count}"
            )
        if row and all(not cell.strip() for cell in row):
            issues.append(
                f"table {table.table_id} (page {table.page_number}): row {row_idx} is completely empty"
            )

    return TableValidationResult(
        table_id=table.table_id,
        page_number=table.page_number,
        valid=not issues,
        row_count=row_count,
        col_count=col_count,
        has_header=has_header,
        issues=issues,
    )


def validate_tables(
    tables: Sequence[TableStructure],
) -> list[TableValidationResult]:
    """Validate a sequence of ``TableStructure`` entries independently."""
    return [validate_table_structure(table) for table in tables]


def validate_page_block_correspondence(
    blocks: Sequence[LayoutBlock],
    *,
    valid_page_numbers: Sequence[int] | None = None,
) -> PageBlockCorrespondence:
    """Verify page-to-block correspondence and uniqueness of block IDs."""
    page_to_block_ids: dict[int, list[str]] = defaultdict(list)
    block_to_page: dict[str, int] = {}
    issues: list[str] = []

    valid_pages_set = set(valid_page_numbers) if valid_page_numbers is not None else None
    id_counts = Counter(block.block_id for block in blocks)
    reported_dups: set[str] = set()

    for block in blocks:
        if block.page_number < 1:
            issues.append(
                f"block {block.block_id} has invalid page_number {block.page_number}"
            )
        if valid_pages_set is not None and block.page_number not in valid_pages_set:
            issues.append(
                f"block {block.block_id} references unknown page_number {block.page_number}"
            )
        if id_counts[block.block_id] > 1 and block.block_id not in reported_dups:
            reported_dups.add(block.block_id)
            issues.append(
                f"duplicate block_id {block.block_id} ({id_counts[block.block_id]} entries)"
            )

        page_to_block_ids[block.page_number].append(block.block_id)
        if block.block_id not in block_to_page:
            block_to_page[block.block_id] = block.page_number

    return PageBlockCorrespondence(
        page_to_block_ids=dict(sorted(page_to_block_ids.items())),
        block_to_page=block_to_page,
        valid=not issues,
        issues=issues,
    )


def validate_layout(
    blocks: Sequence[LayoutBlock],
    *,
    tables: Sequence[TableStructure] = (),
    coordinate_origin: CoordinateOrigin | None = None,
    column_gap_threshold: float = 24.0,
    valid_page_numbers: Sequence[int] | None = None,
) -> LayoutValidationReport:
    """Run reading-order, column, heading, table, and page-correspondence checks."""
    ordered = detect_reading_order(
        blocks,
        coordinate_origin=coordinate_origin,
        column_gap_threshold=column_gap_threshold,
    )
    columns_by_page = analyze_page_columns(
        ordered, column_gap_threshold=column_gap_threshold
    )
    heading_validation = validate_heading_hierarchy(ordered)
    table_validations = validate_tables(tables)
    correspondence = validate_page_block_correspondence(
        ordered, valid_page_numbers=valid_page_numbers
    )

    warnings: list[str] = []
    for issue in heading_validation.issues:
        warnings.append(f"heading: {issue}")
    for table_result in table_validations:
        for issue in table_result.issues:
            warnings.append(f"table: {issue}")
    for issue in correspondence.issues:
        warnings.append(f"correspondence: {issue}")

    multi_column_pages = sum(
        1 for analysis in columns_by_page.values() if analysis.is_multi_column
    )
    table_issue_count = sum(len(result.issues) for result in table_validations)

    return LayoutValidationReport(
        ordered_blocks=ordered,
        columns_by_page=columns_by_page,
        heading_validation=heading_validation,
        table_validations=table_validations,
        correspondence=correspondence,
        warnings=warnings,
        metrics={
            "total_blocks": float(len(ordered)),
            "multi_column_pages": float(multi_column_pages),
            "heading_issues": float(len(heading_validation.issues)),
            "total_tables": float(len(table_validations)),
            "table_issues": float(table_issue_count),
            "correspondence_issues": float(len(correspondence.issues)),
        },
    )


_TABLE_SEPARATOR_RE = re.compile(
    r"^\s*\|?(?:\s*:?-{3,}:?\s*\|)+\s*:?-{3,}:?\s*\|?\s*$"
)
_ATX_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


def _non_whitespace_len(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


def _has_markdown_table(markdown: str) -> bool:
    lines = markdown.splitlines()
    for idx in range(len(lines) - 1):
        if "|" in lines[idx] and _TABLE_SEPARATOR_RE.match(lines[idx + 1]):
            return True
    return False


def _has_markdown_images(markdown: str) -> bool:
    return bool(_MD_IMAGE_RE.search(markdown) or "<!-- image -->" in markdown)


def _plain_char_count(markdown: str) -> int:
    stripped = _HTML_COMMENT_RE.sub("", markdown)
    lines: list[str] = []
    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        m = _ATX_HEADING_RE.match(line)
        if m:
            line = m.group(2)
        lines.append(line)
    return _non_whitespace_len(" ".join(lines))


def render_layout_blocks_markdown(blocks: Sequence[LayoutBlock]) -> str:
    """Render ordered ``LayoutBlock`` items into Markdown paragraphs and headings."""
    parts: list[str] = []
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        if (
            block.role == "heading"
            and block.heading_level is not None
            and 1 <= block.heading_level <= 6
        ):
            parts.append(f"{'#' * block.heading_level} {text}")
        else:
            parts.append(text)
    return "\n\n".join(parts)


def _apply_heading_hierarchy_to_markdown(
    markdown: str,
    ordered_blocks: Sequence[LayoutBlock],
) -> str:
    """Update Markdown ATX heading levels to match PDF font-size heading blocks."""
    headings = [
        block
        for block in ordered_blocks
        if block.role == "heading"
        and block.heading_level is not None
        and 1 <= block.heading_level <= 6
        and block.text.strip()
    ]
    if not headings:
        return markdown

    out_lines: list[str] = []
    heading_idx = 0
    fence: tuple[str, int] | None = None

    for raw_line in markdown.splitlines():
        marker = _FENCE_RE.match(raw_line)
        if fence:
            out_lines.append(raw_line)
            if (
                marker
                and marker.group(1)[0] == fence[0]
                and len(marker.group(1)) >= fence[1]
                and not raw_line[marker.end() :].strip()
            ):
                fence = None
            continue
        if marker:
            fence = (marker.group(1)[0], len(marker.group(1)))
            out_lines.append(raw_line)
            continue

        stripped = raw_line.strip()
        if not stripped or heading_idx >= len(headings) or stripped.startswith("|"):
            out_lines.append(raw_line)
            continue

        match = _ATX_HEADING_RE.match(stripped)
        candidate = match.group(2).strip() if match else stripped
        expected = headings[heading_idx]
        if _normalize_whitespace(candidate) == _normalize_whitespace(expected.text):
            assert expected.heading_level is not None
            out_lines.append(f"{'#' * expected.heading_level} {candidate}")
            heading_idx += 1
        else:
            out_lines.append(raw_line)

    result = "\n".join(out_lines)
    if markdown.endswith("\n") and not result.endswith("\n"):
        result += "\n"
    return result


def refine_pdf_markdown(
    path: Path,
    markdown: str,
    *,
    column_gap_threshold: float = 24.0,
) -> str:
    """Refine digital PDF Markdown using geometry-derived reading order and headings.

    Conservative by design:
    - Returns ``markdown`` unchanged for non-PDFs, missing files, scanned/OCR PDFs
      where the digital text layer does not cover the converted output, and
      single-column PDFs without font-size headings.
    - Reconstructs column-major Markdown for multi-column digital PDFs unless the
      converted Markdown already contains tables or images, or any multi-column
      page draws vector ruling lines/rectangles.
    - Restores ATX heading levels (``#``, ``##``, ...) from PDF font-size blocks
      on single-column digital PDFs without disturbing surrounding content.
    """
    if not markdown or path.suffix.lower() != ".pdf" or not path.is_file():
        return markdown

    try:
        blocks = extract_pdf_layout_blocks(path)
    except Exception:
        return markdown

    if not blocks:
        return markdown

    extracted_chars = sum(_non_whitespace_len(block.text) for block in blocks)
    md_chars = _plain_char_count(markdown)
    if extracted_chars == 0 or (md_chars > 0 and extracted_chars < 0.7 * md_chars):
        return markdown

    ordered = detect_reading_order(blocks, column_gap_threshold=column_gap_threshold)
    columns_by_page = analyze_page_columns(
        ordered, column_gap_threshold=column_gap_threshold
    )
    multi_column_pages = [
        page_num
        for page_num, analysis in columns_by_page.items()
        if analysis.is_multi_column
    ]
    has_multi_column = bool(multi_column_pages)
    has_headings = any(
        block.role == "heading" and block.heading_level is not None
        for block in ordered
    )

    if (
        has_multi_column
        and not _has_markdown_table(markdown)
        and not _has_markdown_images(markdown)
        and not _any_page_has_vector_rules(path, multi_column_pages)
        and not _any_page_has_borderless_table(ordered, multi_column_pages)
    ):
        return render_layout_blocks_markdown(ordered)

    if has_headings:
        return _apply_heading_hierarchy_to_markdown(markdown, ordered)

    return markdown


_HTML_SKIP_TEXT_TAGS = frozenset({"head", "style", "script", "noscript", "template"})
_HTML_MEDIA_OR_TABLE_TAGS = frozenset({"table", "img", "figure"})
_HTML_BODY_RE = re.compile(
    r"(<body\b[^>]*>)(.*?)(</body\s*>)",
    re.IGNORECASE | re.DOTALL,
)
_HTML_PAGE_DIV_RE = re.compile(
    r"^\s*(<div\b[^>]*\bclass\s*=\s*(?:'[^']*\bpage\b[^']*'|\"[^\"]*\bpage\b[^\"]*\")[^>]*>)(.*)(</div\s*>)\s*$",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_HTML_HEADING_OR_PARA_RE = re.compile(
    r"<!--.*?-->"
    r"|<pre\b[^>]*>.*?</pre\s*>"
    r"|<script\b[^>]*>.*?</script\s*>"
    r"|<style\b[^>]*>.*?</style\s*>"
    r"|<(?P<tag>h[1-6]|p)(?P<attrs>(?:\s+(?:[^>\"']|\"[^\"]*\"|'[^']*')*)?)>(?P<inner>.*?)</(?P=tag)\s*>",
    re.IGNORECASE | re.DOTALL,
)


class _HtmlInspector(HTMLParser):
    """Extract visible text length and detect table/image/figure tags in HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.text_parts: list[str] = []
        self.has_table_or_media = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in _HTML_SKIP_TEXT_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and lower in _HTML_MEDIA_OR_TABLE_TAGS:
            self.has_table_or_media = True

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if self._skip_depth == 0 and lower in _HTML_MEDIA_OR_TABLE_TAGS:
            self.has_table_or_media = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in _HTML_SKIP_TEXT_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.text_parts.append(data)


def _inspect_html(html_text: str) -> tuple[int, bool]:
    parser = _HtmlInspector()
    parser.feed(html_text)
    parser.close()
    visible_chars = _non_whitespace_len(" ".join(parser.text_parts))
    return visible_chars, parser.has_table_or_media


def render_layout_blocks_html(blocks: Sequence[LayoutBlock]) -> str:
    """Render ordered ``LayoutBlock`` items into HTML ``<p>`` and ``<hN>`` elements."""
    parts: list[str] = []
    for block in blocks:
        text = block.text.strip()
        if not text:
            continue
        escaped = html_lib.escape(text)
        if (
            block.role == "heading"
            and block.heading_level is not None
            and 1 <= block.heading_level <= 6
        ):
            parts.append(f"<h{block.heading_level}>{escaped}</h{block.heading_level}>")
        else:
            parts.append(f"<p>{escaped}</p>")
    return "\n".join(parts)


def _replace_html_body(html_text: str, rendered_blocks: str) -> str:
    """Replace the inner body content while preserving Docling's HTML shell."""
    body_match = _HTML_BODY_RE.search(html_text)
    if body_match:
        open_body, inner, close_body = (
            body_match.group(1),
            body_match.group(2),
            body_match.group(3),
        )
        page_match = _HTML_PAGE_DIV_RE.match(inner)
        if page_match:
            new_inner = (
                f"\n{page_match.group(1)}\n{rendered_blocks}\n{page_match.group(3)}\n"
            )
        else:
            new_inner = f"\n{rendered_blocks}\n"
        return (
            html_text[: body_match.start()]
            + open_body
            + new_inner
            + close_body
            + html_text[body_match.end() :]
        )

    page_match = _HTML_PAGE_DIV_RE.match(html_text)
    if page_match:
        return f"{page_match.group(1)}\n{rendered_blocks}\n{page_match.group(3)}"
    return rendered_blocks


def _apply_heading_hierarchy_to_html(
    html_text: str,
    ordered_blocks: Sequence[LayoutBlock],
) -> str:
    """Update HTML heading levels (and promote matching ``<p>`` headings) in place."""
    headings = [
        block
        for block in ordered_blocks
        if block.role == "heading"
        and block.heading_level is not None
        and 1 <= block.heading_level <= 6
        and block.text.strip()
    ]
    if not headings:
        return html_text

    heading_idx = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal heading_idx
        tag = match.group("tag")
        if tag is None or heading_idx >= len(headings):
            return match.group(0)

        inner = match.group("inner")
        plain = html_lib.unescape(_HTML_TAG_STRIP_RE.sub("", inner))
        expected = headings[heading_idx]
        if _normalize_whitespace(plain) == _normalize_whitespace(expected.text):
            assert expected.heading_level is not None
            attrs = match.group("attrs") or ""
            heading_idx += 1
            return (
                f"<h{expected.heading_level}{attrs}>{inner}</h{expected.heading_level}>"
            )
        return match.group(0)

    body_match = _HTML_BODY_RE.search(html_text)
    if body_match:
        updated_inner = _HTML_HEADING_OR_PARA_RE.sub(_replace, body_match.group(2))
        return (
            html_text[: body_match.start(2)]
            + updated_inner
            + html_text[body_match.end(2) :]
        )

    return _HTML_HEADING_OR_PARA_RE.sub(_replace, html_text)


_PDF_PATH_CONSTRUCT_OPS = frozenset({b"l", b"re"})
_PDF_PATH_PAINT_OPS = frozenset(
    {b"S", b"s", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}
)


def _any_page_has_vector_rules(path: Path, page_numbers: Sequence[int]) -> bool:
    """Return True if any given 1-based PDF page paints vector lines or rectangles.

    Uses ``pypdf``'s ``ContentStream`` parser so operators inside text strings,
    comments, and inline images are ignored. On any parse error, returns ``True``
    conservatively so ruled tables are not reordered.
    """
    if not page_numbers:
        return False

    try:
        import pypdf
        from pypdf.generic import ContentStream

        reader = pypdf.PdfReader(str(Path(path)))
        for page_number in page_numbers:
            if page_number < 1 or page_number > len(reader.pages):
                continue
            page = reader.pages[page_number - 1]
            contents = page.get_contents()
            if contents is None:
                continue
            stream = ContentStream(contents, reader)
            has_path = False
            for _operands, operator in stream.operations:
                if operator in _PDF_PATH_CONSTRUCT_OPS:
                    has_path = True
                elif operator in _PDF_PATH_PAINT_OPS:
                    if has_path:
                        return True
                elif operator == b"n":
                    has_path = False
    except Exception:
        return True

    return False


_BORDERLESS_TABLE_MAX_CELL_CHARS = 15
_BORDERLESS_TABLE_X_TOLERANCE = 5.0
_BORDERLESS_TABLE_TWO_COL_MAX_GAP_RATIO = 12.0


def _count_aligned_x0(
    xs_a: Sequence[float],
    xs_b: Sequence[float],
    tolerance: float = _BORDERLESS_TABLE_X_TOLERANCE,
) -> int:
    """Count one-to-one matches between two sorted sequences of x0 coordinates."""
    i = 0
    j = 0
    matches = 0
    while i < len(xs_a) and j < len(xs_b):
        diff = xs_a[i] - xs_b[j]
        if abs(diff) <= tolerance:
            matches += 1
            i += 1
            j += 1
        elif diff < 0:
            i += 1
        else:
            j += 1
    return matches


def _page_has_borderless_table_grid(
    blocks_on_page: Sequence[LayoutBlock],
    *,
    max_cell_chars: int = _BORDERLESS_TABLE_MAX_CELL_CHARS,
    x_tolerance: float = _BORDERLESS_TABLE_X_TOLERANCE,
    two_col_max_gap_ratio: float = _BORDERLESS_TABLE_TWO_COL_MAX_GAP_RATIO,
) -> bool:
    """Return True if positioned blocks on a page form a borderless table grid.

    Groups blocks into horizontal rows by ``bbox.y0`` (within half the block
    height). A row is table-like when it has at least 2 horizontally separated
    short cells (<= ``max_cell_chars`` non-whitespace characters). Returns True
    when at least 2 table-like rows share either:
    - at least 3 aligned left edges (``x0`` within ``x_tolerance``), or
    - exactly 2 aligned left edges AND both rows have a modest within-row
      horizontal gap (``next.x0 - prev.x1 <= two_col_max_gap_ratio * height``),
      separating compact 2-column tables from two-column word lists/glossaries
      separated by a wide page-column gutter.

    Limitation: a 2-column borderless table with a very wide horizontal gap
    between columns (> ``two_col_max_gap_ratio`` times font height, e.g. >144pt
    at 12pt) is treated as two text columns and read column-major.
    """
    positioned = [
        block
        for block in blocks_on_page
        if block.bbox is not None and block.text.strip()
    ]
    if len(positioned) < 4:
        return False

    sorted_by_y = sorted(positioned, key=lambda b: b.bbox.y0)  # type: ignore[union-attr]
    rows: list[list[LayoutBlock]] = []
    row_y_anchors: list[float] = []
    row_y_tols: list[float] = []

    for block in sorted_by_y:
        assert block.bbox is not None
        block_tol = max(block.bbox.height * 0.5, 4.0)
        if not rows or abs(block.bbox.y0 - row_y_anchors[-1]) > max(row_y_tols[-1], block_tol):
            rows.append([block])
            row_y_anchors.append(block.bbox.y0)
            row_y_tols.append(block_tol)
        else:
            rows[-1].append(block)

    table_like_rows: list[tuple[list[float], float, float]] = []
    for row in rows:
        if len(row) < 2:
            continue
        row_sorted = sorted(row, key=lambda b: b.bbox.x0)  # type: ignore[union-attr]
        if not all(_non_whitespace_len(b.text) <= max_cell_chars for b in row_sorted):
            continue
        gaps = [
            row_sorted[idx + 1].bbox.x0 - row_sorted[idx].bbox.x1  # type: ignore[union-attr]
            for idx in range(len(row_sorted) - 1)
        ]
        if any(gap < 0.0 for gap in gaps):
            continue
        font_height = max((b.bbox.height for b in row_sorted), default=0.0)  # type: ignore[union-attr]
        if font_height <= 0.0:
            font_height = 12.0
        table_like_rows.append(
            ([b.bbox.x0 for b in row_sorted], max(gaps), font_height)  # type: ignore[union-attr]
        )

    if len(table_like_rows) < 2:
        return False

    for i in range(len(table_like_rows)):
        xs_i, max_gap_i, height_i = table_like_rows[i]
        for j in range(i + 1, len(table_like_rows)):
            xs_j, max_gap_j, height_j = table_like_rows[j]
            aligned = _count_aligned_x0(xs_i, xs_j, x_tolerance)
            if aligned >= 3:
                return True
            if (
                aligned == 2
                and max_gap_i <= two_col_max_gap_ratio * height_i
                and max_gap_j <= two_col_max_gap_ratio * height_j
            ):
                return True

    return False


def _any_page_has_borderless_table(
    blocks: Sequence[LayoutBlock],
    page_numbers: Sequence[int],
) -> bool:
    """Return True if any given 1-based page has a borderless table grid."""
    if not page_numbers:
        return False
    target_pages = set(page_numbers)
    by_page: dict[int, list[LayoutBlock]] = defaultdict(list)
    for block in blocks:
        if block.page_number in target_pages:
            by_page[block.page_number].append(block)
    return any(
        _page_has_borderless_table_grid(by_page[page_num])
        for page_num in page_numbers
        if page_num in by_page
    )


def refine_pdf_html(
    path: Path,
    html_text: str | None,
    *,
    column_gap_threshold: float = 24.0,
) -> str | None:
    """Refine digital PDF HTML using geometry-derived reading order and headings.

    Conservative by design:
    - Returns ``html_text`` unchanged for ``None``/empty input, non-PDFs, missing
      files, scanned/OCR PDFs where the digital text layer does not cover the
      converted output, and single-column PDFs without font-size headings.
    - Reconstructs column-major HTML body elements for multi-column digital PDFs
      unless the converted HTML already contains tables or images/figures, or
      any multi-column page draws vector ruling lines/rectangles.
    - Restores heading tags (``<h1>``, ``<h2>``, ...) from PDF font-size blocks
      on single-column digital PDFs without disturbing surrounding content.
    """
    if not html_text or path.suffix.lower() != ".pdf" or not path.is_file():
        return html_text

    try:
        blocks = extract_pdf_layout_blocks(path)
    except Exception:
        return html_text

    if not blocks:
        return html_text

    extracted_chars = sum(_non_whitespace_len(block.text) for block in blocks)
    html_chars, has_table_or_media = _inspect_html(html_text)
    if extracted_chars == 0 or (html_chars > 0 and extracted_chars < 0.7 * html_chars):
        return html_text

    ordered = detect_reading_order(blocks, column_gap_threshold=column_gap_threshold)
    columns_by_page = analyze_page_columns(
        ordered, column_gap_threshold=column_gap_threshold
    )
    multi_column_pages = [
        page_num
        for page_num, analysis in columns_by_page.items()
        if analysis.is_multi_column
    ]
    has_multi_column = bool(multi_column_pages)
    has_headings = any(
        block.role == "heading" and block.heading_level is not None
        for block in ordered
    )

    if (
        has_multi_column
        and not has_table_or_media
        and not _any_page_has_vector_rules(path, multi_column_pages)
        and not _any_page_has_borderless_table(ordered, multi_column_pages)
    ):
        rendered = render_layout_blocks_html(ordered)
        return _replace_html_body(html_text, rendered)

    if has_headings:
        return _apply_heading_hierarchy_to_html(html_text, ordered)

    return html_text
