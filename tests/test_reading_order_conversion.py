"""End-to-end PDF conversion tests for reading order and heading hierarchy (Issue #7)."""
from __future__ import annotations

from html.parser import HTMLParser
import tempfile
import unittest
from pathlib import Path

from document_converter.pipeline import convert_one
from tests.pdf_samples import (
    write_cjk_borderless_table_pdf,
    write_cjk_table_pdf,
    write_heading_hierarchy_pdf,
    write_multi_column_pdf,
    write_multi_page_layout_pdf,
    write_short_two_column_glossary_pdf,
    write_single_column_pdf,
)


class _BodyBlockParser(HTMLParser):
    """Collect (tag, normalized_text) pairs for <p> and <h1..h6> inside <body>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._in_body = False
        self._skip_depth = 0
        self._current_tag: str | None = None
        self._current_parts: list[str] = []
        self.blocks: list[tuple[str, str]] = []
        self.body_text_parts: list[str] = []
        self.has_table = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower == "body":
            self._in_body = True
            return
        if not self._in_body:
            return
        if lower in {"style", "script"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        if lower == "table":
            self.has_table = True
        if lower in {"p", "h1", "h2", "h3", "h4", "h5", "h6"}:
            self._current_tag = lower
            self._current_parts = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower == "body":
            self._in_body = False
            return
        if not self._in_body:
            return
        if lower in {"style", "script"} and self._skip_depth > 0:
            self._skip_depth -= 1
            return
        if self._current_tag == lower:
            text = " ".join("".join(self._current_parts).split())
            if text:
                self.blocks.append((lower, text))
            self._current_tag = None
            self._current_parts = []

    def handle_data(self, data: str) -> None:
        if not self._in_body or self._skip_depth > 0:
            return
        self.body_text_parts.append(data)
        if self._current_tag is not None:
            self._current_parts.append(data)


def _parse_html_body(html_text: str) -> _BodyBlockParser:
    parser = _BodyBlockParser()
    parser.feed(html_text)
    parser.close()
    return parser


def _docling_available() -> bool:
    try:
        import docling.document_converter  # noqa: F401
        return True
    except Exception:
        return False


def _docling_native_available() -> bool:
    try:
        import docling.pipeline.native_pdf_pipeline  # noqa: F401
        import docling_parse  # noqa: F401
        return True
    except Exception:
        return False


class TestPdfConversionReadingOrderAndHeadings(unittest.TestCase):
    def _assert_column_major_multi_column(self, markdown: str, text: str) -> None:
        lines = [line.strip() for line in markdown.splitlines() if line.strip()]
        self.assertEqual(
            lines,
            [
                "L1 Left column first paragraph",
                "L2 Left column second paragraph",
                "R1 Right column first paragraph",
                "R2 Right column second paragraph",
            ],
        )
        # Left and right column text must never be joined on the same line.
        for line in lines:
            self.assertFalse("L1" in line and "R1" in line, line)
            self.assertFalse("L2" in line and "R2" in line, line)

        text_lines = [line.strip() for line in text.splitlines() if line.strip()]
        self.assertEqual(text_lines, lines)

    def _assert_column_major_multi_column_html(self, html_text: str) -> None:
        self.assertIn("<!DOCTYPE html>", html_text)
        self.assertIn("<div class='page'>", html_text)
        parsed = _parse_html_body(html_text)
        self.assertEqual(
            parsed.blocks,
            [
                ("p", "L1 Left column first paragraph"),
                ("p", "L2 Left column second paragraph"),
                ("p", "R1 Right column first paragraph"),
                ("p", "R2 Right column second paragraph"),
            ],
        )
        for _tag, text in parsed.blocks:
            self.assertFalse("L1" in text and "R1" in text, text)
            self.assertFalse("L2" in text and "R2" in text, text)

    def _assert_heading_hierarchy_markdown(self, markdown: str) -> None:
        lines = [line.strip() for line in markdown.splitlines() if line.strip()]
        self.assertEqual(
            lines,
            [
                "# Document Title H1",
                "## Section Overview H2",
                "Body paragraph under section overview.",
            ],
        )

    def _assert_heading_hierarchy_html(self, html_text: str) -> None:
        parsed = _parse_html_body(html_text)
        self.assertEqual(
            parsed.blocks,
            [
                ("h1", "Document Title H1"),
                ("h2", "Section Overview H2"),
                ("p", "Body paragraph under section overview."),
            ],
        )
        self.assertIn("<h1>Document Title H1</h1>", html_text)
        self.assertIn("<h2>Section Overview H2</h2>", html_text)

    def _assert_single_column_order(self, markdown: str) -> None:
        p1 = markdown.index("P1 First single-column paragraph.")
        p2 = markdown.index("P2 Second single-column paragraph.")
        p3 = markdown.index("P3 Third single-column paragraph.")
        self.assertLess(p1, p2)
        self.assertLess(p2, p3)

    def _assert_single_column_order_html(self, html_text: str) -> None:
        body_text = " ".join(_parse_html_body(html_text).body_text_parts)
        p1 = body_text.index("P1 First single-column paragraph.")
        p2 = body_text.index("P2 Second single-column paragraph.")
        p3 = body_text.index("P3 Third single-column paragraph.")
        self.assertLess(p1, p2)
        self.assertLess(p2, p3)

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_multi_column_pdf_conversion_via_auto_and_docling(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_multi_column_pdf(Path(tmp_dir) / "two_col.pdf")
            for engine_name in ("auto", "docling"):
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    self.assertIsNotNone(result.markdown)
                    self.assertIsNotNone(result.text)
                    self.assertIsNotNone(result.html)
                    self._assert_column_major_multi_column(
                        result.markdown or "", result.text or ""
                    )
                    self._assert_column_major_multi_column_html(result.html or "")

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_multi_column_pdf_conversion_via_docling_native(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_multi_column_pdf(Path(tmp_dir) / "two_col.pdf")
            result = convert_one(pdf_path, "docling-native", "none")
        self.assertIsNotNone(result.markdown)
        self.assertIsNotNone(result.text)
        self.assertIsNotNone(result.html)
        self._assert_column_major_multi_column(
            result.markdown or "", result.text or ""
        )
        self._assert_column_major_multi_column_html(result.html or "")

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_valid_heading_hierarchy_conversion_via_auto_and_docling(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_heading_hierarchy_pdf(
                Path(tmp_dir) / "headings.pdf", valid=True
            )
            for engine_name in ("auto", "docling"):
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    self._assert_heading_hierarchy_markdown(result.markdown or "")
                    self._assert_heading_hierarchy_html(result.html or "")

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_valid_heading_hierarchy_conversion_via_docling_native(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_heading_hierarchy_pdf(
                Path(tmp_dir) / "headings.pdf", valid=True
            )
            result = convert_one(pdf_path, "docling-native", "none")
        self._assert_heading_hierarchy_markdown(result.markdown or "")
        self._assert_heading_hierarchy_html(result.html or "")

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_multi_page_layout_conversion_preserves_columns_and_headings(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_multi_page_layout_pdf(Path(tmp_dir) / "multi_page.pdf")
            engines = ["docling"]
            if _docling_native_available():
                engines.append("docling-native")
            for engine_name in engines:
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    lines = [
                        line.strip()
                        for line in (result.markdown or "").splitlines()
                        if line.strip()
                    ]
                    self.assertEqual(
                        lines,
                        [
                            "P1-L1 Page one left top",
                            "P1-L2 Page one left bottom",
                            "P1-R1 Page one right top",
                            "P1-R2 Page one right bottom",
                            "# P2-H1 Page two heading",
                            "P2-B1 Page two body block",
                        ],
                    )
                    parsed = _parse_html_body(result.html or "")
                    self.assertEqual(
                        parsed.blocks,
                        [
                            ("p", "P1-L1 Page one left top"),
                            ("p", "P1-L2 Page one left bottom"),
                            ("p", "P1-R1 Page one right top"),
                            ("p", "P1-R2 Page one right bottom"),
                            ("h1", "P2-H1 Page two heading"),
                            ("p", "P2-B1 Page two body block"),
                        ],
                    )

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_single_column_upright_pdf_not_reordered(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_single_column_pdf(Path(tmp_dir) / "single_col.pdf")
            for engine_name in ("auto", "docling-native"):
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    self._assert_single_column_order(result.markdown or "")
                    self._assert_single_column_order_html(result.html or "")

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_cjk_table_markdown_not_flattened_by_layout_refinement(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_table_pdf(Path(tmp_dir) / "cjk_table.pdf")
            result = convert_one(pdf_path, "docling", "none")
        md = result.markdown or ""
        self.assertIn("| 項目", md)
        self.assertIn("| 繁體報告", md)
        self.assertIn("| 簡體資料", md)

        html_text = result.html or ""
        parsed = _parse_html_body(html_text)
        self.assertTrue(parsed.has_table, "expected <table> in CJK table HTML")
        body_text = " ".join(parsed.body_text_parts)
        self.assertIn("項目", body_text)
        self.assertIn("繁體報告", body_text)
        self.assertIn("簡體資料", body_text)

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_cjk_table_html_preserves_row_order_via_docling_native(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_table_pdf(Path(tmp_dir) / "cjk_table.pdf")
            result = convert_one(pdf_path, "docling-native", "none")

        html_text = result.html or ""
        parsed = _parse_html_body(html_text)
        expected_cells = [
            "項目",
            "數量",
            "備註",
            "繁體報告",
            "12",
            "已完成",
            "簡體資料",
            "8",
            "審核中",
        ]
        self.assertEqual([text for _tag, text in parsed.blocks], expected_cells)

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_cjk_table_markdown_and_text_preserve_row_order_via_docling_native(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_table_pdf(Path(tmp_dir) / "cjk_table.pdf")
            result = convert_one(pdf_path, "docling-native", "none")

        expected_cells = [
            "項目",
            "數量",
            "備註",
            "繁體報告",
            "12",
            "已完成",
            "簡體資料",
            "8",
            "審核中",
        ]
        md_lines = [line.strip() for line in (result.markdown or "").splitlines() if line.strip()]
        text_lines = [line.strip() for line in (result.text or "").splitlines() if line.strip()]
        self.assertEqual(md_lines, expected_cells)
        self.assertEqual(text_lines, expected_cells)

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_borderless_cjk_table_preserves_row_order_across_engines(self):
        expected_cells = [
            "項目",
            "數量",
            "備註",
            "繁體報告",
            "12",
            "已完成",
            "簡體資料",
            "8",
            "審核中",
        ]
        engines = ["auto", "docling"]
        if _docling_native_available():
            engines.append("docling-native")

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_borderless_table_pdf(Path(tmp_dir) / "borderless_table.pdf")
            for engine_name in engines:
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    md_cells = (result.markdown or "").split()
                    text_cells = (result.text or "").split()
                    parsed = _parse_html_body(result.html or "")
                    html_cells = " ".join(text for _tag, text in parsed.blocks).split()

                    self.assertEqual(md_cells, expected_cells)
                    self.assertEqual(text_cells, expected_cells)
                    self.assertEqual(html_cells, expected_cells)

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_short_two_column_glossary_preserves_column_order_across_engines(self):
        expected_tokens = [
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
        engines = ["auto", "docling"]
        if _docling_native_available():
            engines.append("docling-native")

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_short_two_column_glossary_pdf(
                Path(tmp_dir) / "glossary.pdf"
            )
            for engine_name in engines:
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    md_tokens = (result.markdown or "").split()
                    text_tokens = (result.text or "").split()
                    parsed = _parse_html_body(result.html or "")
                    html_tokens = " ".join(text for _tag, text in parsed.blocks).split()

                    self.assertEqual(md_tokens, expected_tokens)
                    self.assertEqual(text_tokens, expected_tokens)
                    self.assertEqual(html_tokens, expected_tokens)

    @unittest.skipUnless(_docling_available(), "docling is not installed")
    def test_compact_two_column_glossary_preserves_column_order_across_engines(self):
        expected_tokens = [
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
        engines = ["auto", "docling"]
        if _docling_native_available():
            engines.append("docling-native")

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_short_two_column_glossary_pdf(
                Path(tmp_dir) / "compact_glossary.pdf", right_x=200.0
            )
            for engine_name in engines:
                with self.subTest(engine=engine_name):
                    result = convert_one(pdf_path, engine_name, "none")
                    md_tokens = (result.markdown or "").split()
                    text_tokens = (result.text or "").split()
                    parsed = _parse_html_body(result.html or "")
                    html_tokens = " ".join(parsed.body_text_parts).split()

                    self.assertEqual(md_tokens, expected_tokens)
                    self.assertEqual(text_tokens, expected_tokens)
                    self.assertEqual(html_tokens, expected_tokens)


if __name__ == "__main__":
    unittest.main()
