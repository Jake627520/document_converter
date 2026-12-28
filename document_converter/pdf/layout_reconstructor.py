"""Heuristic layout reconstruction for model-free OCR line observations.

This module is pure Python and cross-platform. It does not call Apple Vision
or any layout model. Callers pass recognized lines with normalized bounding
boxes ``(text, x, y, width, height)`` in top-left origin coordinates.

Reconstruction is conservative:

- two-column reading order is used only when a vertical gutter clearly
  separates left and right blocks; full-width titles and footers stay in
  vertical order
- headings are promoted only for short standalone lines whose height is
  meaningfully above the median body line
- Markdown tables are emitted only when at least two consecutive rows share
  aligned column anchors; ambiguous geometry falls back to paragraphs
"""

from __future__ import annotations

import re
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

PARAGRAPH_GAP = 0.75
FULL_WIDTH_RATIO = 0.62
COLUMN_GUTTER_MIN = 0.035
HEADING_HEIGHT_RATIO = 1.28
HEADING_H1_RATIO = 1.55
HEADING_MAX_CHARS = 80
TABLE_MAX_CELL_CHARS = 32
TABLE_ANCHOR_TOLERANCE = 0.035
MIN_HEADING_LINES = 3

_CJK = re.compile(r"[　-〿぀-ヿ㐀-䶿一-鿿가-힯豈-﫿＀-￯]")
_PAGE_NUMBER = re.compile(
    r"^(?:\d{1,4}|page\s+\d+(?:\s+of\s+\d+)?|[-–—]\s*\d+\s*[-–—])$",
    re.IGNORECASE,
)
_NOISE = re.compile(r"^[\W_]+$", re.UNICODE)


@dataclass(frozen=True)
class OcrLine:
    """One recognized line in normalized top-left page coordinates."""

    text: str
    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def bottom(self) -> float:
        return self.y + self.height

    @property
    def center_x(self) -> float:
        return self.x + (self.width / 2.0)

    @property
    def center_y(self) -> float:
        return self.y + (self.height / 2.0)


def vision_bottom_left_to_top_left(
    x: float,
    y: float,
    width: float,
    height: float,
) -> tuple[float, float, float, float]:
    """Convert a Vision bounding box from bottom-left origin to top-left.

    Vision reports ``y`` as the bottom edge of the box, measured from the
    bottom of the page. The returned ``y`` is the top edge, measured from
    the top of the page. ``x``, ``width``, and ``height`` stay normalized.
    """
    top = 1.0 - (float(y) + float(height))
    return float(x), top, float(width), float(height)


def observations_have_boxes(observations: Iterable[Any]) -> bool:
    """True when at least one observation carries a usable width and height."""
    for item in observations:
        line = coerce_observation(item)
        if line is not None and line.width > 0.0 and line.height > 0.0:
            return True
    return False


def coerce_observation(item: Any) -> OcrLine | None:
    """Accept a tuple, mapping, or object with OCR line fields."""
    if item is None:
        return None
    if isinstance(item, OcrLine):
        text = item.text.strip()
        return item if text else None
    if isinstance(item, (tuple, list)) and len(item) >= 5:
        text = str(item[0]).strip()
        if not text:
            return None
        return OcrLine(text, float(item[1]), float(item[2]), float(item[3]), float(item[4]))
    if isinstance(item, dict):
        text = str(item.get("text", "")).strip()
        if not text:
            return None
        return OcrLine(
            text,
            float(item.get("x", 0.0)),
            float(item.get("y", item.get("top", 0.0))),
            float(item.get("width", 0.0)),
            float(item.get("height", 0.0)),
        )
    text = str(getattr(item, "text", "")).strip()
    if not text:
        return None
    y = getattr(item, "y", getattr(item, "top", 0.0))
    return OcrLine(
        text,
        float(getattr(item, "x", 0.0)),
        float(y),
        float(getattr(item, "width", 0.0)),
        float(getattr(item, "height", 0.0)),
    )


def reconstruct_layout(observations: Sequence[Any]) -> list[str]:
    """Rebuild Markdown blocks from OCR observations.

    When bounding boxes are missing, lines stay in input order and only
    paragraph grouping is applied.
    """
    lines = [line for item in observations if (line := coerce_observation(item)) is not None]
    if not lines:
        return []
    if not observations_have_boxes(lines):
        return _paragraphs_in_order(lines)
    return _reconstruct_with_boxes(lines)


def reconstruct_markdown(observations: Sequence[Any]) -> str:
    """Join reconstructed blocks into a Markdown document body."""
    blocks = reconstruct_layout(observations)
    return "\n\n".join(blocks)


def _joined(left: str, right: str) -> str:
    if _CJK.match(left[-1:]) or _CJK.match(right[:1]):
        return left + right
    return left + " " + right


def _paragraphs_in_order(lines: Sequence[OcrLine]) -> list[str]:
    usable = [line for line in lines if line.text.strip()]
    if not usable:
        return []
    heights = [line.height for line in usable if line.height > 0.0]
    typical = statistics.median(heights) if heights else 0.02
    result = [usable[0].text.strip()]
    for previous, line in zip(usable, usable[1:]):
        gap = line.y - previous.bottom if previous.height > 0.0 else typical
        if gap > typical * PARAGRAPH_GAP or (previous.height > 0.0 and line.y < previous.y):
            result.append(line.text.strip())
        else:
            result[-1] = _joined(result[-1], line.text.strip())
    return result


def _reconstruct_with_boxes(lines: Sequence[OcrLine]) -> list[str]:
    rows = _cluster_rows(lines)
    blocks: list[str] = []
    index = 0
    while index < len(rows):
        table_end = _table_run_end(rows, index)
        if table_end is not None:
            blocks.append(_render_table(rows[index:table_end]))
            index = table_end
            continue
        run_end = index + 1
        while run_end < len(rows) and _table_run_end(rows, run_end) is None:
            run_end += 1
        flow_lines = [cell for row in rows[index:run_end] for cell in row]
        blocks.extend(_render_flow(flow_lines))
        index = run_end
    return [block for block in blocks if block.strip()]


def _cluster_rows(lines: Sequence[OcrLine]) -> list[list[OcrLine]]:
    ordered = sorted(lines, key=lambda line: (line.y, line.x, line.text))
    rows: list[list[OcrLine]] = []
    for line in ordered:
        if rows:
            anchor = rows[-1][0]
            tolerance = max(line.height, anchor.height, 0.01) * 0.6
            if abs(line.center_y - anchor.center_y) <= tolerance:
                rows[-1].append(line)
                continue
        rows.append([line])
    for row in rows:
        row.sort(key=lambda line: (line.x, line.text))
    return rows


def _non_space_len(text: str) -> int:
    return sum(1 for char in text if not char.isspace())


def _looks_like_two_column_prose(row: Sequence[OcrLine]) -> bool:
    """Wide paired columns with a gutter are body text, not a table."""
    if len(row) != 2:
        return False
    left, right = row
    gutter = right.x - left.right
    return left.width >= 0.22 and right.width >= 0.22 and gutter >= COLUMN_GUTTER_MIN


def _row_is_table_like(row: Sequence[OcrLine]) -> bool:
    if len(row) < 2:
        return False
    if _looks_like_two_column_prose(row):
        return False
    if any(_non_space_len(cell.text) > TABLE_MAX_CELL_CHARS for cell in row):
        return False
    if any(_non_space_len(cell.text) == 0 for cell in row):
        return False
    for left, right in zip(row, row[1:]):
        if right.x + 0.005 < left.right:
            return False
        if right.x - left.right < 0.012:
            return False
    return True


def _anchors_align(first: Sequence[OcrLine], second: Sequence[OcrLine]) -> bool:
    if len(first) != len(second) or len(first) < 2:
        return False
    return all(abs(a.x - b.x) <= TABLE_ANCHOR_TOLERANCE for a, b in zip(first, second))


def _column_index(cell: OcrLine, anchors: Sequence[OcrLine]) -> int | None:
    best: int | None = None
    best_dist = TABLE_ANCHOR_TOLERANCE + 1.0
    for index, anchor in enumerate(anchors):
        dist = abs(cell.x - anchor.x)
        if dist <= TABLE_ANCHOR_TOLERANCE and dist < best_dist:
            best = index
            best_dist = dist
    return best


def _row_matches_anchors(row: Sequence[OcrLine], anchors: Sequence[OcrLine], *, sparse: bool) -> bool:
    if not row or not anchors:
        return False
    if not sparse and (len(row) != len(anchors) or len(row) < 2):
        return False
    if sparse and (len(row) < 1 or len(row) > len(anchors)):
        return False
    if any(_non_space_len(cell.text) > TABLE_MAX_CELL_CHARS for cell in row):
        return False
    if any(_non_space_len(cell.text) == 0 for cell in row):
        return False
    used: set[int] = set()
    for cell in row:
        index = _column_index(cell, anchors)
        if index is None or index in used:
            return False
        used.add(index)
    if not sparse:
        return used == set(range(len(anchors)))
    return True


def _table_run_end(rows: Sequence[Sequence[OcrLine]], start: int) -> int | None:
    if start + 1 >= len(rows):
        return None
    if not _row_is_table_like(rows[start]) or not _row_is_table_like(rows[start + 1]):
        return None
    if not _anchors_align(rows[start], rows[start + 1]):
        return None
    anchors = rows[start]
    end = start + 2
    while end < len(rows) and (
        (_row_is_table_like(rows[end]) and _anchors_align(anchors, rows[end]))
        or _row_matches_anchors(rows[end], anchors, sparse=True)
    ):
        end += 1
    return end


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _render_table(rows: Sequence[Sequence[OcrLine]]) -> str:
    anchors = rows[0]
    width = max(len(anchors), max(len(row) for row in rows))
    rendered: list[str] = []
    for row_index, row in enumerate(rows):
        cells = [""] * width
        if row_index == 0 or len(row) == width:
            for index, cell in enumerate(row):
                if index < width:
                    cells[index] = _escape_cell(cell.text)
        else:
            for cell in row:
                index = _column_index(cell, anchors)
                if index is None:
                    continue
                cells[index] = _escape_cell(cell.text)
        rendered.append("| " + " | ".join(cells) + " |")
        if row_index == 0:
            rendered.append("| " + " | ".join("---" for _ in range(width)) + " |")
    return "\n".join(rendered)


def _is_full_width(line: OcrLine) -> bool:
    if line.width >= FULL_WIDTH_RATIO:
        return True
    return line.x <= 0.22 and line.right >= 0.78


def _two_column_split(lines: Sequence[OcrLine]) -> float | None:
    body = [line for line in lines if not _is_full_width(line)]
    if len(body) < 4:
        return None
    left = [line for line in body if line.center_x < 0.5]
    right = [line for line in body if line.center_x >= 0.5]
    if len(left) < 2 or len(right) < 2:
        return None
    gutter = min(line.x for line in right) - max(line.right for line in left)
    if gutter < COLUMN_GUTTER_MIN:
        return None
    left_ok = sum(1 for line in left if line.right <= 0.52) >= max(2, int(0.7 * len(left)))
    right_ok = sum(1 for line in right if line.x >= 0.48) >= max(2, int(0.7 * len(right)))
    if not (left_ok and right_ok):
        return None
    return (max(line.right for line in left) + min(line.x for line in right)) / 2.0


def _order_reading(lines: Sequence[OcrLine]) -> list[OcrLine]:
    split = _two_column_split(lines)
    if split is None:
        return sorted(lines, key=lambda line: (line.y, line.x, line.text))

    ordered = sorted(lines, key=lambda line: (line.y, line.x, line.text))
    result: list[OcrLine] = []
    index = 0
    while index < len(ordered):
        if _is_full_width(ordered[index]):
            result.append(ordered[index])
            index += 1
            continue
        band: list[OcrLine] = []
        while index < len(ordered) and not _is_full_width(ordered[index]):
            band.append(ordered[index])
            index += 1
        left = sorted(
            [line for line in band if line.center_x < split],
            key=lambda line: (line.y, line.x),
        )
        right = sorted(
            [line for line in band if line.center_x >= split],
            key=lambda line: (line.y, line.x),
        )
        result.extend(left)
        result.extend(right)
    return result


def _is_page_number(text: str) -> bool:
    return bool(_PAGE_NUMBER.match(text.strip()))


def _heading_level(line: OcrLine, median_height: float, line_count: int) -> int | None:
    text = line.text.strip()
    if line_count < MIN_HEADING_LINES or median_height <= 0.0:
        return None
    if _is_page_number(text) or _NOISE.match(text):
        return None
    if len(text) < 2 or len(text) > HEADING_MAX_CHARS:
        return None
    if line.height < median_height * HEADING_HEIGHT_RATIO:
        return None
    if line.height >= median_height * HEADING_H1_RATIO:
        return 1
    return 2


def _render_flow(lines: Sequence[OcrLine]) -> list[str]:
    ordered = _order_reading(lines)
    if not ordered:
        return []
    heights = [line.height for line in ordered if line.height > 0.0]
    median_height = statistics.median(heights) if heights else 0.02
    blocks: list[str] = []
    paragraph: list[OcrLine] = []

    def flush() -> None:
        if not paragraph:
            return
        text = paragraph[0].text.strip()
        for previous, line in zip(paragraph, paragraph[1:]):
            text = _joined(text, line.text.strip())
        if text:
            blocks.append(text)
        paragraph.clear()

    for line in ordered:
        level = _heading_level(line, median_height, len(ordered))
        if level is not None:
            flush()
            blocks.append(f"{'#' * level} {line.text.strip()}")
            continue
        if paragraph:
            previous = paragraph[-1]
            gap = line.y - previous.bottom
            moved_up = line.y + 0.002 < previous.y
            jumped_column = abs(line.center_x - previous.center_x) > 0.25
            if gap > median_height * PARAGRAPH_GAP or moved_up or jumped_column:
                flush()
        paragraph.append(line)
    flush()
    return blocks
