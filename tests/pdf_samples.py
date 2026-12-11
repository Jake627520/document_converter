"""Synthetic PDF builders shared by the tests.

The repository .gitignore excludes ``*.pdf`` so real documents cannot be
committed by accident, which also means no PDF fixture can live in the tree.
These builders write small but structurally valid PDFs - correct cross-reference
offsets, a font resource and a real content stream - so both ``pypdf`` and the
built-in stream analyzer in ``document_converter.detector`` read them the same
way. Tests create them in a temporary directory.
"""
import base64
import zlib
from collections.abc import Sequence
from pathlib import Path

TEXT_SAMPLE = (
    "This is a digital PDF document with readable text stream content used by the converter tests."
)

DEFAULT_MIXED_CJK_EN_TEXT = "Q4 財務報表 Revenue 成長 15%，API Latency 低於 200ms。"
DEFAULT_CJK_TABLE_ROWS: tuple[tuple[str, ...], ...] = (
    ("項目", "數量", "備註"),
    ("繁體報告", "12", "已完成"),
    ("簡體資料", "8", "審核中"),
)


def _assemble(objects: list[bytes]) -> bytes:
    """Serialize numbered PDF objects with a correct xref table and trailer."""
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("ascii")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    return bytes(out)


def _page_objects(contents: bytes, resources: bytes) -> list[bytes]:
    return [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
        + resources
        + b" /Contents 4 0 R >>",
        contents,
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]


def _content_stream(text: str) -> bytes:
    body = f"BT /F1 12 Tf 72 712 Td ({text}) Tj ET\n".encode("latin1")
    compressed = zlib.compress(body)
    return (
        b"<< /Length "
        + str(len(compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n"
        + compressed
        + b"\nendstream"
    )


def _ascii85_content_stream(text: str) -> bytes:
    """A content stream encoded the way several generators emit it.

    ASCII85 wrapping Flate, and `endstream` directly after the payload with no
    separating end-of-line, which is what the built-in analyzer has to tolerate.
    """
    body = f"BT /F1 12 Tf 72 712 Td ({text}) Tj ET\n".encode("latin1")
    payload = base64.a85encode(zlib.compress(body), adobe=True)[2:]  # drop the leading <~
    return (
        b"<< /Length "
        + str(len(payload)).encode("ascii")
        + b" /Filter [/ASCII85Decode /FlateDecode] >>\nstream\n"
        + payload
        + b"endstream"
    )


def write_text_pdf(path: Path, text: str = TEXT_SAMPLE) -> Path:
    """A single-page PDF whose text layer any analyzer can read."""
    path.write_bytes(_assemble(_page_objects(_content_stream(text), b"<< /Font << /F1 5 0 R >> >>")))
    return path


def write_ascii85_text_pdf(path: Path, text: str = TEXT_SAMPLE) -> Path:
    """A text PDF using ASCII85+Flate and no EOL before `endstream`."""
    path.write_bytes(
        _assemble(_page_objects(_ascii85_content_stream(text), b"<< /Font << /F1 5 0 R >> >>"))
    )
    return path


def write_scanned_pdf(path: Path) -> Path:
    """A single-page PDF holding only an image XObject and no text operator."""
    image_data = zlib.compress(b"\x00" * 300)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
        b"<< /XObject << /Im1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length 32 >>\nstream\nq 612 0 0 792 0 0 cm /Im1 Do Q\nendstream",
        b"<< /Type /XObject /Subtype /Image /Width 10 /Height 10 /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Length " + str(len(image_data)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n" + image_data + b"\nendstream",
    ]
    path.write_bytes(_assemble(objects))
    return path


def _build_tounicode_cmap(bfchar_lines: list[str]) -> bytes:
    """Build a Flate-compressed ToUnicode CMap stream (chunked by 100 entries per PDF spec)."""
    chunks: list[bytes] = []
    for start in range(0, len(bfchar_lines), 100):
        batch = bfchar_lines[start : start + 100]
        chunks.append(
            f"{len(batch)} beginbfchar\n".encode("ascii")
            + "\n".join(batch).encode("ascii")
            + b"\nendbfchar\n"
        )
    cmap_body = (
        b"/CIDInit /ProcSet findresource begin\n"
        b"12 dict begin\n"
        b"begincmap\n"
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        b"/CMapName /Custom-ToUnicode def\n"
        b"/CMapType 2 def\n"
        b"1 begincodespacerange\n"
        b"<0000> <FFFF>\n"
        b"endcodespacerange\n"
        + b"".join(chunks)
        + b"endcmap\n"
        b"CMapName currentdict /CMap defineresource pop\n"
        b"end\n"
        b"end\n"
    )
    cmap_compressed = zlib.compress(cmap_body)
    return (
        b"<< /Length " + str(len(cmap_compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n" + cmap_compressed + b"\nendstream"
    )


def build_cjk_pdf_bytes(text: str) -> bytes:
    """Build a minimal valid Type0 PDF with ToUnicode CMap mapping hex codes to Unicode."""
    code_units = [f"{i+1:04X}" for i in range(len(text))]
    unicode_units = [f"{ord(c):04X}" for c in text]

    bfchar_lines = [f"<{c}> <{u}>" for c, u in zip(code_units, unicode_units)]
    cmap_stream = _build_tounicode_cmap(bfchar_lines)

    hex_str = "".join(code_units)
    content_body = f"BT /F1 12 Tf 72 712 Td <{hex_str}> Tj ET\n".encode("ascii")
    content_compressed = zlib.compress(content_body)
    content_stream = (
        b"<< /Length " + str(len(content_compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n" + content_compressed + b"\nendstream"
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
    return _assemble(objects)


def build_cjk_table_pdf_bytes(
    rows: Sequence[Sequence[str]] = DEFAULT_CJK_TABLE_ROWS,
    *,
    draw_grid: bool = True,
) -> bytes:
    """Build a minimal valid Type0 PDF containing a CJK table (with or without grid lines)."""
    char_to_code: dict[str, str] = {}
    bfchar_lines: list[str] = []
    for row in rows:
        for cell in row:
            for ch in cell:
                if ch not in char_to_code:
                    code = f"{len(char_to_code) + 1:04X}"
                    char_to_code[ch] = code
                    bfchar_lines.append(f"<{code}> <{ord(ch):04X}>")

    cmap_stream = _build_tounicode_cmap(bfchar_lines)

    ops: list[str] = []
    x0, y0 = 72, 700
    col_w, row_h = 150, 28
    num_rows = len(rows)
    num_cols = max((len(r) for r in rows), default=0)
    if draw_grid:
        ops.append("0.5 w")
        for r in range(num_rows + 1):
            y = y0 - r * row_h
            ops.append(f"{x0} {y} m {x0 + num_cols * col_w} {y} l S")
        for c in range(num_cols + 1):
            x = x0 + c * col_w
            ops.append(f"{x} {y0} m {x} {y0 - num_rows * row_h} l S")

    for r_idx, row in enumerate(rows):
        y = y0 - r_idx * row_h - 19
        for c_idx, cell in enumerate(row):
            x = x0 + c_idx * col_w + 8
            hex_str = "".join(char_to_code[ch] for ch in cell)
            ops.append(f"BT /F1 12 Tf {x} {y} Td <{hex_str}> Tj ET")

    content_body = ("\n".join(ops) + "\n").encode("ascii")
    content_compressed = zlib.compress(content_body)
    content_stream = (
        b"<< /Length " + str(len(content_compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n" + content_compressed + b"\nendstream"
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
    return _assemble(objects)


def write_cjk_pdf(path: Path, text: str) -> Path:
    path.write_bytes(build_cjk_pdf_bytes(text))
    return path


def write_traditional_chinese_pdf(path: Path, text: str = "這是一份繁體中文數位文件測試內容。") -> Path:
    return write_cjk_pdf(path, text)


def write_simplified_chinese_pdf(path: Path, text: str = "这是一份简体中文数字文档测试内容。") -> Path:
    return write_cjk_pdf(path, text)


def write_mixed_cjk_english_pdf(path: Path, text: str = DEFAULT_MIXED_CJK_EN_TEXT) -> Path:
    return write_cjk_pdf(path, text)


def write_cjk_table_pdf(
    path: Path, rows: Sequence[Sequence[str]] = DEFAULT_CJK_TABLE_ROWS
) -> Path:
    path.write_bytes(build_cjk_table_pdf_bytes(rows, draw_grid=True))
    return path


def write_cjk_borderless_table_pdf(
    path: Path, rows: Sequence[Sequence[str]] = DEFAULT_CJK_TABLE_ROWS
) -> Path:
    path.write_bytes(build_cjk_table_pdf_bytes(rows, draw_grid=False))
    return path


def write_japanese_pdf(path: Path, text: str = "これは日本語テストドキュメントのテキストです。") -> Path:
    return write_cjk_pdf(path, text)


def write_korean_pdf(path: Path, text: str = "이것은 한국어 테스트 문서의 텍스트 내용입니다.") -> Path:
    return write_cjk_pdf(path, text)


def write_sparse_text_with_image_pdf(path: Path, text: str = "1") -> Path:
    """A scanned page containing an image and only a stray character or page number."""
    image_data = zlib.compress(b"\x00" * 300)
    body = f"q 612 0 0 792 0 0 cm /Im1 Do Q\nBT /F1 10 Tf 72 72 Td ({text}) Tj ET\n".encode("latin1")
    content_compressed = zlib.compress(body)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
        b"<< /XObject << /Im1 5 0 R >> /Font << /F1 6 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content_compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n" + content_compressed + b"\nendstream",
        b"<< /Type /XObject /Subtype /Image /Width 10 /Height 10 /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Length " + str(len(image_data)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n" + image_data + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    path.write_bytes(_assemble(objects))
    return path


def write_corrupt_pdf(path: Path) -> Path:
    path.write_bytes(b"%PDF-1.4\ncorrupted stream bytes truncated\x00\xff")
    return path


def write_empty_pdf(path: Path) -> Path:
    path.write_bytes(b"")
    return path


def _positioned_content_stream(items: Sequence[tuple[float, float, float, str]]) -> bytes:
    """Build a Flate-compressed content stream from (x, y, font_size, text) items."""
    ops = [
        f"BT /F1 {size:g} Tf {x:g} {y:g} Td ({text}) Tj ET"
        for x, y, size, text in items
    ]
    body = ("\n".join(ops) + "\n").encode("latin1")
    compressed = zlib.compress(body)
    return (
        b"<< /Length "
        + str(len(compressed)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n"
        + compressed
        + b"\nendstream"
    )


def _multi_page_objects(page_streams: Sequence[bytes]) -> list[bytes]:
    """Assemble a multi-page PDF with shared Type1 Helvetica font."""
    # Object 1: Catalog, Object 2: Pages, Object 3: Font
    # For each page i: Page object = 4 + 2*i, Content stream = 5 + 2*i
    num_pages = len(page_streams)
    kids_refs = " ".join(f"{4 + 2 * i} 0 R" for i in range(num_pages)).encode("ascii")
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [" + kids_refs + b"] /Count "
        + str(num_pages).encode("ascii")
        + b" >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for i, stream in enumerate(page_streams):
        content_obj_num = 5 + 2 * i
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents "
            + str(content_obj_num).encode("ascii")
            + b" 0 R >>"
        )
        objects.append(stream)
    return objects


def write_multi_column_pdf(path: Path) -> Path:
    """A 1-page two-column PDF emitting blocks interleaved (L1, R1, L2, R2) in stream order."""
    items = [
        (72, 700, 12, "L1 Left column first paragraph"),
        (330, 700, 12, "R1 Right column first paragraph"),
        (72, 650, 12, "L2 Left column second paragraph"),
        (330, 650, 12, "R2 Right column second paragraph"),
    ]
    path.write_bytes(
        _assemble(
            _page_objects(
                _positioned_content_stream(items),
                b"<< /Font << /F1 5 0 R >> >>",
            )
        )
    )
    return path


def write_heading_hierarchy_pdf(path: Path, *, valid: bool = True) -> Path:
    """A 1-page PDF with heading font sizes (20pt=H1, 16pt=H2, 12pt=body)."""
    if valid:
        items = [
            (72, 720, 20, "Document Title H1"),
            (72, 680, 16, "Section Overview H2"),
            (72, 650, 12, "Body paragraph under section overview."),
        ]
    else:
        items = [
            (72, 720, 16, "Orphan Subheading H2"),
            (72, 680, 20, "Late Main Title H1"),
            (72, 650, 12, "Body paragraph after late title."),
        ]
    path.write_bytes(
        _assemble(
            _page_objects(
                _positioned_content_stream(items),
                b"<< /Font << /F1 5 0 R >> >>",
            )
        )
    )
    return path


def write_multi_page_layout_pdf(path: Path) -> Path:
    """A 2-page PDF: page 1 has two columns, page 2 has single-column blocks."""
    page1_stream = _positioned_content_stream(
        [
            (72, 700, 12, "P1-L1 Page one left top"),
            (330, 700, 12, "P1-R1 Page one right top"),
            (72, 650, 12, "P1-L2 Page one left bottom"),
            (330, 650, 12, "P1-R2 Page one right bottom"),
        ]
    )
    page2_stream = _positioned_content_stream(
        [
            (72, 700, 20, "P2-H1 Page two heading"),
            (72, 660, 12, "P2-B1 Page two body block"),
        ]
    )
    path.write_bytes(_assemble(_multi_page_objects([page1_stream, page2_stream])))
    return path


def write_single_column_pdf(path: Path) -> Path:
    """A 1-page upright single-column PDF with three ordered paragraphs."""
    items = [
        (72, 700, 12, "P1 First single-column paragraph."),
        (72, 660, 12, "P2 Second single-column paragraph."),
        (72, 620, 12, "P3 Third single-column paragraph."),
    ]
    path.write_bytes(
        _assemble(
            _page_objects(
                _positioned_content_stream(items),
                b"<< /Font << /F1 5 0 R >> >>",
            )
        )
    )
    return path


def write_short_two_column_glossary_pdf(
    path: Path,
    *,
    spacing: float = 30.0,
    right_x: float = 330.0,
) -> Path:
    """A 1-page two-column short word list/glossary with a wide page-column gutter."""
    items: list[tuple[float, float, float, str]] = []
    for i in range(4):
        y = 700.0 - i * spacing
        items.append((72.0, y, 12.0, f"Term L{i + 1}"))
        items.append((right_x, y, 12.0, f"Def R{i + 1}"))
    path.write_bytes(
        _assemble(
            _page_objects(
                _positioned_content_stream(items),
                b"<< /Font << /F1 5 0 R >> >>",
            )
        )
    )
    return path
