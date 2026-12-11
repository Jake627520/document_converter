#!/usr/bin/env python3
"""Check converted reading order, heading levels, and table row order.

Regenerates the synthetic layout PDFs, converts them with auto, docling, and
docling-native, and compares Markdown, plain text, and HTML against the expected
order. Exit code is 0 only when every checked case matches.

Usage:
  .venv/bin/python scripts/check_reading_order_output.py
"""

from __future__ import annotations

import re
import sys
import tempfile
import zlib
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from document_converter.pipeline import convert_one  # noqa: E402
import tests.pdf_samples as samples  # noqa: E402

ENGINES = ("auto", "docling", "docling-native")

MULTI = [
    "L1 Left column first paragraph",
    "L2 Left column second paragraph",
    "R1 Right column first paragraph",
    "R2 Right column second paragraph",
]
HEAD_MD = [
    "# Document Title H1",
    "## Section Overview H2",
    "Body paragraph under section overview.",
]
HEAD_HTML = [
    ("h1", "Document Title H1"),
    ("h2", "Section Overview H2"),
    ("p", "Body paragraph under section overview."),
]
SINGLE = [
    "P1 First single-column paragraph.",
    "P2 Second single-column paragraph.",
    "P3 Third single-column paragraph.",
]
TABLE_ROW = ["項目", "數量", "備註", "繁體報告", "12", "已完成", "簡體資料", "8", "審核中"]
MULTI_PAGE_MD = [
    "P1-L1 Page one left top",
    "P1-L2 Page one left bottom",
    "P1-R1 Page one right top",
    "P1-R2 Page one right bottom",
    "# P2-H1 Page two heading",
    "P2-B1 Page two body block",
]
MULTI_PAGE_HTML = [
    ("p", "P1-L1 Page one left top"),
    ("p", "P1-L2 Page one left bottom"),
    ("p", "P1-R1 Page one right top"),
    ("p", "P1-R2 Page one right bottom"),
    ("h1", "P2-H1 Page two heading"),
    ("p", "P2-B1 Page two body block"),
]
GLOSSARY_TOKENS = [
    "Term",
    "L1",
    "Term",
    "L2",
    "Term",
    "L3",
    "Term",
    "L4",
    "Def",
    "R1",
    "Def",
    "R2",
    "Def",
    "R3",
    "Def",
    "R4",
]


class _Blocks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self.cur: str | None = None
        self.parts: list[str] = []
        self.has_table = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self.has_table = True
        if tag in {"p", "h1", "h2", "h3", "h4", "h5", "h6", "td", "th"}:
            self.cur = tag
            self.parts = []

    def handle_endtag(self, tag: str) -> None:
        if self.cur == tag:
            text = " ".join("".join(self.parts).split())
            if text:
                self.blocks.append((tag, text))
            self.cur = None

    def handle_data(self, data: str) -> None:
        if self.cur:
            self.parts.append(data)


def _lines(text: str | None) -> list[str]:
    return [line.strip() for line in (text or "").splitlines() if line.strip()]


def _html_blocks(html: str | None) -> tuple[list[tuple[str, str]], bool]:
    parser = _Blocks()
    parser.feed(html or "")
    parser.close()
    return parser.blocks, parser.has_table


def _borderless_table_pdf(path: Path) -> Path:
    """Same CJK table cells as write_cjk_table_pdf, without the drawn grid."""
    rows = samples.DEFAULT_CJK_TABLE_ROWS
    char_to_code: dict[str, str] = {}
    bfchar_lines: list[str] = []
    for row in rows:
        for cell in row:
            for ch in cell:
                if ch not in char_to_code:
                    code = f"{len(char_to_code) + 1:04X}"
                    char_to_code[ch] = code
                    bfchar_lines.append(f"<{code}> <{ord(ch):04X}>")
    cmap_stream = samples._build_tounicode_cmap(bfchar_lines)
    ops: list[str] = []
    x0, y0 = 72, 700
    col_w, row_h = 150, 28
    for r_idx, row in enumerate(rows):
        y = y0 - r_idx * row_h - 19
        for c_idx, cell in enumerate(row):
            x = x0 + c_idx * col_w + 8
            hex_str = "".join(char_to_code[ch] for ch in cell)
            ops.append(f"BT /F1 12 Tf {x} {y} Td <{hex_str}> Tj ET")
    compressed = zlib.compress(("\n".join(ops) + "\n").encode("ascii"))
    content_stream = (
        b"<< /Length "
        + str(len(compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n"
        + compressed
        + b"\nendstream"
    )
    font_desc = b"<< /Type /FontDescriptor /FontName /CustomFont /Flags 4 /Ascent 800 /Descent -200 /CapHeight 800 /ItalicAngle 0 /StemV 80 >>"
    cid_font = b"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /CustomFont /CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> /FontDescriptor 8 0 R /DW 1000 >>"
    type0_font = b"<< /Type /Font /Subtype /Type0 /BaseFont /CustomFont /Encoding /Identity-H /DescendantFonts [6 0 R] /ToUnicode 7 0 R >>"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        content_stream,
        type0_font,
        cid_font,
        cmap_stream,
        font_desc,
    ]
    path.write_bytes(samples._assemble(objects))
    return path


def _cell_sequence(lines: list[str]) -> list[str]:
    cells: list[str] = []
    for line in lines:
        if re.fullmatch(r"\|?[\s:|-]+\|?", line):
            continue
        if "|" in line:
            cells.extend(part.strip() for part in line.strip().strip("|").split("|") if part.strip())
        else:
            cells.extend(line.split())
    return cells


def main() -> int:
    failures: list[str] = []
    notes: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        pdfs = {
            "multi": samples.write_multi_column_pdf(folder / "multi.pdf"),
            "head": samples.write_heading_hierarchy_pdf(folder / "head.pdf"),
            "single": samples.write_single_column_pdf(folder / "single.pdf"),
            "ruled": samples.write_cjk_table_pdf(folder / "ruled.pdf"),
            "borderless": samples.write_cjk_borderless_table_pdf(folder / "borderless.pdf"),
            "glossary": samples.write_short_two_column_glossary_pdf(folder / "glossary.pdf"),
            "multipage": samples.write_multi_page_layout_pdf(folder / "multipage.pdf"),
        }
        for name, pdf in pdfs.items():
            for engine in ENGINES:
                result = convert_one(pdf, engine, "none")
                md = _lines(result.markdown)
                txt = _lines(getattr(result, "text", None))
                html_blocks, has_table = _html_blocks(result.html)
                html_text = [text for _, text in html_blocks]
                label = f"{name}/{engine}"

                def check(kind: str, got: object, expected: object) -> None:
                    if got != expected:
                        failures.append(f"{label} {kind}\n  expected: {expected}\n  got:      {got}")
                    else:
                        notes.append(f"OK {label} {kind}")

                if name == "multi":
                    check("markdown", md, MULTI)
                    check("text", txt, MULTI)
                    check("html", html_text, MULTI)
                elif name == "head":
                    check("markdown", md, HEAD_MD)
                    check("html", html_blocks, HEAD_HTML)
                elif name == "single":
                    check("markdown", md, SINGLE)
                    check("text", txt, SINGLE)
                    check("html", html_text, SINGLE)
                elif name == "multipage":
                    check("markdown", md, MULTI_PAGE_MD)
                    check("html", html_blocks, MULTI_PAGE_HTML)
                elif name == "glossary":
                    check("markdown tokens", (result.markdown or "").split(), GLOSSARY_TOKENS)
                    check("text tokens", (getattr(result, "text", None) or "").split(), GLOSSARY_TOKENS)
                    check("html tokens", " ".join(html_text).split(), GLOSSARY_TOKENS)
                elif name in {"ruled", "borderless"}:
                    check("markdown cells", _cell_sequence(md), TABLE_ROW)
                    check("text cells", _cell_sequence(txt), TABLE_ROW)
                    check("html cells", _cell_sequence(html_text), TABLE_ROW)
                    if name == "ruled" and engine != "docling-native" and not has_table:
                        failures.append(f"{label} html expected a <table>")

    for line in notes:
        print(line)
    if failures:
        print(f"\nFAILED {len(failures)}")
        for item in failures:
            print(item)
        return 1
    print(f"\nPASS {len(notes)} checks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
