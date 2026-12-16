"""Offline unit tests for Issue #7: reading order and layout validation."""

import copy
import re
import tempfile
import unittest
from pathlib import Path

from document_converter.pdf import (
    BoundingBox,
    LayoutBlock,
    PageResult,
    TableStructure,
    analyze_page_columns,
    build_table_from_blocks,
    detect_reading_order,
    evaluate_quality,
    extract_pdf_layout_blocks,
    merge_page_results,
    refine_pdf_html,
    refine_pdf_markdown,
    render_layout_blocks_html,
    render_layout_blocks_markdown,
    validate_heading_hierarchy,
    validate_layout,
    validate_page_block_correspondence,
    validate_table_structure,
    validate_tables,
)
from document_converter.pdf.layout import (
    _any_page_has_borderless_table,
    _page_has_borderless_table_grid,
)
from tests.pdf_samples import (
    write_cjk_borderless_table_pdf,
    write_cjk_table_pdf,
    write_heading_hierarchy_pdf,
    write_multi_column_pdf,
    write_multi_page_layout_pdf,
    write_scanned_pdf,
    write_short_two_column_glossary_pdf,
    write_single_column_pdf,
)


class TestMultiColumnAndReadingOrder(unittest.TestCase):
    def test_synthetic_multi_column_pdf_recovers_column_major_reading_order(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_multi_column_pdf(Path(tmp_dir) / "two_col.pdf")
            extracted = extract_pdf_layout_blocks(pdf_path)

        # Raw stream order in the synthetic PDF is interleaved across columns.
        stream_markers = [block.text.split()[0] for block in extracted]
        self.assertEqual(stream_markers, ["L1", "R1", "L2", "R2"])

        columns = analyze_page_columns(extracted)
        self.assertIn(1, columns)
        self.assertTrue(columns[1].is_multi_column)
        self.assertEqual(columns[1].column_count, 2)

        # Extracted PDF blocks carry their bottom-left origin, so default
        # detect_reading_order() recovers column-major order without reversing y.
        self.assertTrue(all(b.coordinate_origin == "bottom_left" for b in extracted))
        ordered_default = detect_reading_order(extracted)
        self.assertEqual(
            [block.text.split()[0] for block in ordered_default],
            ["L1", "L2", "R1", "R2"],
        )

        ordered = detect_reading_order(extracted, coordinate_origin="bottom_left")
        ordered_markers = [block.text.split()[0] for block in ordered]
        self.assertEqual(ordered_markers, ["L1", "L2", "R1", "R2"])

    def test_top_left_geometry_and_explicit_column_index(self):
        blocks = [
            LayoutBlock(
                block_id="r2",
                page_number=1,
                text="R2",
                bbox=BoundingBox(320, 200, 520, 220),
            ),
            LayoutBlock(
                block_id="l2",
                page_number=1,
                text="L2",
                bbox=BoundingBox(50, 200, 250, 220),
            ),
            LayoutBlock(
                block_id="r1",
                page_number=1,
                text="R1",
                bbox=BoundingBox(320, 100, 520, 120),
            ),
            LayoutBlock(
                block_id="l1",
                page_number=1,
                text="L1",
                bbox=BoundingBox(50, 100, 250, 120),
            ),
        ]
        ordered = detect_reading_order(blocks, coordinate_origin="top_left")
        self.assertEqual([b.text for b in ordered], ["L1", "L2", "R1", "R2"])

        # Explicit column_index without bboxes preserves column order and relative order.
        explicit = [
            LayoutBlock(block_id="b1", page_number=1, text="R1", column_index=1),
            LayoutBlock(block_id="b2", page_number=1, text="L1", column_index=0),
            LayoutBlock(block_id="b3", page_number=1, text="R2", column_index=1),
            LayoutBlock(block_id="b4", page_number=1, text="L2", column_index=0),
        ]
        cols = analyze_page_columns(explicit)
        self.assertTrue(cols[1].is_multi_column)
        self.assertEqual(cols[1].column_count, 2)
        ordered_explicit = detect_reading_order(explicit)
        self.assertEqual([b.text for b in ordered_explicit], ["L1", "L2", "R1", "R2"])

    def test_single_column_and_empty_inputs(self):
        self.assertEqual(detect_reading_order([]), [])
        unpositioned = [
            LayoutBlock(block_id="u1", page_number=1, text="First"),
            LayoutBlock(block_id="u2", page_number=1, text="Second"),
        ]
        cols = analyze_page_columns(unpositioned)
        self.assertFalse(cols[1].is_multi_column)
        self.assertEqual(cols[1].column_count, 1)

        box = BoundingBox(10.0, 20.0, 110.0, 70.0)
        self.assertEqual(box.width, 100.0)
        self.assertEqual(box.height, 50.0)
        self.assertEqual(box.center_x, 60.0)
        self.assertEqual(box.center_y, 45.0)


class TestHeadingHierarchyValidation(unittest.TestCase):
    def test_valid_heading_hierarchy_from_synthetic_pdf(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_heading_hierarchy_pdf(
                Path(tmp_dir) / "valid_headings.pdf", valid=True
            )
            blocks = extract_pdf_layout_blocks(pdf_path)

        ordered = detect_reading_order(blocks, coordinate_origin="bottom_left")
        result = validate_heading_hierarchy(ordered)
        self.assertTrue(result.valid)
        self.assertEqual(result.issues, [])
        self.assertEqual([h.heading_level for h in result.headings], [1, 2])

    def test_invalid_heading_hierarchy_from_synthetic_pdf(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_heading_hierarchy_pdf(
                Path(tmp_dir) / "invalid_headings.pdf", valid=False
            )
            blocks = extract_pdf_layout_blocks(pdf_path)

        ordered = detect_reading_order(blocks, coordinate_origin="bottom_left")
        result = validate_heading_hierarchy(ordered)
        self.assertFalse(result.valid)
        self.assertTrue(any("starts at H2" in issue for issue in result.issues))

    def test_skipped_heading_level_and_invalid_levels_detected_without_mutation(self):
        blocks = [
            LayoutBlock(block_id="h1", page_number=1, text="Main", role="heading", heading_level=1),
            LayoutBlock(block_id="h3", page_number=1, text="Skipped", role="heading", heading_level=3),
            LayoutBlock(block_id="h2", page_number=1, text="Back to H2", role="heading", heading_level=2),
            LayoutBlock(block_id="bad", page_number=1, text=" ", role="heading", heading_level=9),
        ]
        snapshot = copy.deepcopy(blocks)

        result = validate_heading_hierarchy(blocks)

        self.assertFalse(result.valid)
        self.assertTrue(any("skipped heading level from H1 to H3" in i for i in result.issues))
        self.assertTrue(any("empty heading text" in i for i in result.issues))
        self.assertTrue(any("invalid heading level 9" in i for i in result.issues))
        self.assertEqual(blocks, snapshot)


class TestTableStructureValidation(unittest.TestCase):
    def test_valid_table_structure(self):
        table = TableStructure(
            table_id="t1",
            page_number=1,
            headers=("Item", "Qty", "Status"),
            rows=(
                ("Report A", "12", "Done"),
                ("Report B", "8", "Review"),
            ),
            expected_rows=2,
            expected_cols=3,
        )
        result = validate_table_structure(table)
        self.assertTrue(result.valid)
        self.assertTrue(result.has_header)
        self.assertEqual(result.row_count, 2)
        self.assertEqual(result.col_count, 3)
        self.assertEqual(result.issues, [])

    def test_build_table_from_cell_blocks_and_validate(self):
        cell_blocks = [
            LayoutBlock(block_id="c00", page_number=1, text="Metric", role="cell", table_id="t_cells", row_index=0, col_index=0),
            LayoutBlock(block_id="c01", page_number=1, text="Value", role="cell", table_id="t_cells", row_index=0, col_index=1),
            LayoutBlock(block_id="c10", page_number=1, text="Latency", role="cell", table_id="t_cells", row_index=1, col_index=0),
            LayoutBlock(block_id="c11", page_number=1, text="120ms", role="cell", table_id="t_cells", row_index=1, col_index=1),
        ]
        table = build_table_from_blocks("t_cells", 1, cell_blocks, first_row_is_header=True)
        self.assertEqual(table.headers, ("Metric", "Value"))
        self.assertEqual(table.rows, (("Latency", "120ms"),))

        result = validate_table_structure(table)
        self.assertTrue(result.valid)
        self.assertEqual(result.row_count, 1)
        self.assertEqual(result.col_count, 2)

        no_header_table = build_table_from_blocks("t_cells", 1, cell_blocks, first_row_is_header=False)
        self.assertEqual(no_header_table.headers, ())
        self.assertEqual(len(no_header_table.rows), 2)

        empty_table = build_table_from_blocks("missing", 1, cell_blocks)
        self.assertEqual(empty_table.rows, ())

    def test_invalid_table_structures_flagged(self):
        broken_tables = [
            TableStructure(
                table_id="t_ragged",
                page_number=0,
                headers=("Col1", ""),
                rows=(("A",), ("", "")),
                expected_rows=3,
                expected_cols=3,
            ),
            TableStructure(
                table_id="t_empty",
                page_number=1,
                headers=(),
                rows=(),
            ),
        ]
        results = validate_tables(broken_tables)
        self.assertEqual(len(results), 2)

        ragged = results[0]
        self.assertFalse(ragged.valid)
        self.assertTrue(any("invalid page_number" in i for i in ragged.issues))
        self.assertTrue(any("empty header cell" in i for i in ragged.issues))
        self.assertTrue(any("expected 3 row(s)" in i for i in ragged.issues))
        self.assertTrue(any("expected 3 column(s)" in i for i in ragged.issues))
        self.assertTrue(any("row 0 has 1 column(s)" in i for i in ragged.issues))
        self.assertTrue(any("row 1 is completely empty" in i for i in ragged.issues))

        empty = results[1]
        self.assertFalse(empty.valid)
        self.assertTrue(any("missing headers" in i for i in empty.issues))
        self.assertTrue(any("no data rows" in i for i in empty.issues))


class TestPageBlockCorrespondenceAndQualityIntegration(unittest.TestCase):
    def test_multi_page_synthetic_pdf_preserves_page_block_correspondence(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_multi_page_layout_pdf(Path(tmp_dir) / "multi_page.pdf")
            blocks = extract_pdf_layout_blocks(pdf_path)

        # Default coordinate_origin=None respects extracted PDF blocks' bottom-left origin.
        report = validate_layout(
            blocks,
            valid_page_numbers=[1, 2],
        )

        self.assertTrue(report.correspondence.valid)
        self.assertEqual(report.warnings, [])
        self.assertTrue(report.columns_by_page[1].is_multi_column)
        self.assertFalse(report.columns_by_page[2].is_multi_column)

        page1_texts = [b.text.split()[0] for b in report.ordered_blocks if b.page_number == 1]
        page2_texts = [b.text.split()[0] for b in report.ordered_blocks if b.page_number == 2]
        self.assertEqual(page1_texts, ["P1-L1", "P1-L2", "P1-R1", "P1-R2"])
        self.assertEqual(page2_texts, ["P2-H1", "P2-B1"])

        # Blocks from page 2 must not be attributed to page 1.
        for block_id in report.correspondence.page_to_block_ids[2]:
            self.assertEqual(report.correspondence.block_to_page[block_id], 2)
            self.assertNotIn(block_id, report.correspondence.page_to_block_ids[1])

    def test_correspondence_detects_unknown_invalid_and_duplicate_blocks(self):
        blocks = [
            LayoutBlock(block_id="dup", page_number=1, text="A"),
            LayoutBlock(block_id="dup", page_number=2, text="B"),
            LayoutBlock(block_id="bad_page", page_number=0, text="C"),
            LayoutBlock(block_id="unknown_page", page_number=5, text="D"),
        ]
        corr = validate_page_block_correspondence(blocks, valid_page_numbers=[1, 2])
        self.assertFalse(corr.valid)
        self.assertTrue(any("duplicate block_id dup" in i for i in corr.issues))
        self.assertTrue(any("invalid page_number 0" in i for i in corr.issues))
        self.assertTrue(any("unknown page_number 5" in i for i in corr.issues))

    def test_evaluate_quality_integrates_layout_checks_without_mutating_document(self):
        doc = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Page one content.",
                    markdown="# Title\n\nPage one content.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=2,
                    route="native",
                    engine="pypdf",
                    text="Page two content.",
                    markdown="## Section\n\nPage two content.",
                    source_type="text_based",
                ),
            ]
        )
        snapshot = copy.deepcopy(doc)

        valid_blocks = [
            LayoutBlock(block_id="p1-h1", page_number=1, text="Title", role="heading", heading_level=1),
            LayoutBlock(block_id="p2-h2", page_number=2, text="Section", role="heading", heading_level=2),
        ]
        valid_tables = [
            TableStructure(
                table_id="t1",
                page_number=1,
                headers=("Name", "Count"),
                rows=(("Alpha", "3"),),
            )
        ]

        good_report = evaluate_quality(doc, layout_blocks=valid_blocks, tables=valid_tables)
        self.assertEqual(good_report.status, "good")
        self.assertEqual(good_report.metrics["layout_heading_issues"], 0.0)
        self.assertEqual(good_report.metrics["layout_table_issues"], 0.0)
        self.assertEqual(good_report.metrics["layout_correspondence_issues"], 0.0)

        bad_blocks = [
            LayoutBlock(block_id="p1-h2", page_number=1, text="Bad Start", role="heading", heading_level=2),
            LayoutBlock(block_id="p9-b1", page_number=9, text="Ghost page", role="paragraph"),
        ]
        warn_report = evaluate_quality(doc, layout_blocks=bad_blocks)
        self.assertEqual(warn_report.status, "warning")
        self.assertGreater(warn_report.metrics["layout_heading_issues"], 0.0)
        self.assertGreater(warn_report.metrics["layout_correspondence_issues"], 0.0)
        self.assertTrue(any("heading:" in w for w in warn_report.warnings))
        self.assertTrue(any("correspondence:" in w for w in warn_report.warnings))
        self.assertEqual(doc, snapshot)


class TestLayoutMarkdownRefinement(unittest.TestCase):
    def test_render_layout_blocks_markdown_emits_headings_and_paragraphs(self):
        blocks = [
            LayoutBlock(block_id="h1", page_number=1, text="Title", role="heading", heading_level=1),
            LayoutBlock(block_id="h2", page_number=1, text="Sub", role="heading", heading_level=2),
            LayoutBlock(block_id="empty", page_number=1, text="   ", role="paragraph"),
            LayoutBlock(block_id="p1", page_number=1, text="Body text.", role="paragraph"),
        ]
        self.assertEqual(
            render_layout_blocks_markdown(blocks),
            "# Title\n\n## Sub\n\nBody text.",
        )

    def test_refine_pdf_markdown_preserves_tables_images_and_ocr_output(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            multi = write_multi_column_pdf(tmp / "multi.pdf")
            table_md = "| A | B |\n|---|---|\n| L1 Left column first paragraph | R1 Right column first paragraph |\n| L2 Left column second paragraph | R2 Right column second paragraph |"
            self.assertEqual(refine_pdf_markdown(multi, table_md), table_md)

            image_md = "![diagram](assets/fig1.png)\n\nL1 Left column first paragraph R1 Right column first paragraph L2 Left column second paragraph R2 Right column second paragraph"
            self.assertEqual(refine_pdf_markdown(multi, image_md), image_md)

            scanned = write_scanned_pdf(tmp / "scan.pdf")
            ocr_md = "OCR recovered text from scanned page."
            self.assertEqual(refine_pdf_markdown(scanned, ocr_md), ocr_md)

            single = write_single_column_pdf(tmp / "single.pdf")
            single_md = "P1 First single-column paragraph.\n\nP2 Second single-column paragraph.\n\nP3 Third single-column paragraph."
            self.assertEqual(refine_pdf_markdown(single, single_md), single_md)

            # Non-PDF or missing path returns input unchanged.
            self.assertEqual(refine_pdf_markdown(tmp / "missing.pdf", "hello"), "hello")
            self.assertEqual(refine_pdf_markdown(tmp / "note.txt", "hello"), "hello")

    def test_refine_pdf_markdown_restores_heading_levels_without_touching_code_fences(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_heading_hierarchy_pdf(Path(tmp_dir) / "headings.pdf", valid=True)
            docling_md = (
                "## Document Title H1\n\n"
                "```\n"
                "Section Overview H2\n"
                "```\n\n"
                "### Section Overview H2\n\n"
                "Body paragraph under section overview.\n"
            )
            refined = refine_pdf_markdown(pdf_path, docling_md)

        expected = (
            "# Document Title H1\n\n"
            "```\n"
            "Section Overview H2\n"
            "```\n\n"
            "## Section Overview H2\n\n"
            "Body paragraph under section overview.\n"
        )
        self.assertEqual(refined, expected)

    def test_refine_pdf_markdown_skips_column_rebuild_for_ruled_table_without_md_table(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_table_pdf(Path(tmp_dir) / "cjk_table.pdf")
            row_order_md = "\n\n".join(
                [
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
            )
            refined = refine_pdf_markdown(pdf_path, row_order_md)

        self.assertEqual(refined, row_order_md)


class TestLayoutHtmlRefinement(unittest.TestCase):
    def test_render_layout_blocks_html_escapes_and_emits_headings_and_paragraphs(self):
        blocks = [
            LayoutBlock(block_id="h1", page_number=1, text="Title & <Main>", role="heading", heading_level=1),
            LayoutBlock(block_id="h2", page_number=1, text="Sub", role="heading", heading_level=2),
            LayoutBlock(block_id="empty", page_number=1, text="   ", role="paragraph"),
            LayoutBlock(block_id="p1", page_number=1, text='Body "text" > 0', role="paragraph"),
        ]
        self.assertEqual(
            render_layout_blocks_html(blocks),
            "<h1>Title &amp; &lt;Main&gt;</h1>\n<h2>Sub</h2>\n<p>Body &quot;text&quot; &gt; 0</p>",
        )

    def test_refine_pdf_html_preserves_tables_images_figures_ocr_and_none(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            multi = write_multi_column_pdf(tmp / "multi.pdf")

            self.assertIsNone(refine_pdf_html(multi, None))
            self.assertEqual(refine_pdf_html(multi, ""), "")

            table_html = (
                "<!DOCTYPE html><html><head><style>table{width:100%}</style></head>"
                "<body><table><tr><td>L1 Left column first paragraph</td>"
                "<td>R1 Right column first paragraph</td></tr>"
                "<tr><td>L2 Left column second paragraph</td>"
                "<td>R2 Right column second paragraph</td></tr></table></body></html>"
            )
            self.assertEqual(refine_pdf_html(multi, table_html), table_html)

            img_html = (
                "<!DOCTYPE html><html><body><img src='assets/fig1.png'/>"
                "<p>L1 Left column first paragraph R1 Right column first paragraph</p>"
                "<p>L2 Left column second paragraph R2 Right column second paragraph</p>"
                "</body></html>"
            )
            self.assertEqual(refine_pdf_html(multi, img_html), img_html)

            fig_html = (
                "<!DOCTYPE html><html><body><figure><figcaption>Fig 1</figcaption></figure>"
                "<p>L1 Left column first paragraph R1 Right column first paragraph</p>"
                "<p>L2 Left column second paragraph R2 Right column second paragraph</p>"
                "</body></html>"
            )
            self.assertEqual(refine_pdf_html(multi, fig_html), fig_html)

            scanned = write_scanned_pdf(tmp / "scan.pdf")
            ocr_html = "<!DOCTYPE html><html><body><p>OCR recovered text from scanned page.</p></body></html>"
            self.assertEqual(refine_pdf_html(scanned, ocr_html), ocr_html)

            single = write_single_column_pdf(tmp / "single.pdf")
            single_html = (
                "<!DOCTYPE html><html><body><div class='page'>"
                "<p>P1 First single-column paragraph.</p>"
                "<p>P2 Second single-column paragraph.</p>"
                "<p>P3 Third single-column paragraph.</p>"
                "</div></body></html>"
            )
            self.assertEqual(refine_pdf_html(single, single_html), single_html)

            self.assertEqual(refine_pdf_html(tmp / "missing.pdf", "<p>hello</p>"), "<p>hello</p>")
            self.assertEqual(refine_pdf_html(tmp / "note.txt", "<p>hello</p>"), "<p>hello</p>")

    def test_refine_pdf_html_reconstructs_multi_column_preserving_shell(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            multi = write_multi_column_pdf(Path(tmp_dir) / "multi.pdf")
            docling_html = (
                "<!DOCTYPE html>\n<html>\n<head>\n<style>table { width: 100%; } img { max-width: 100%; }</style>\n</head>\n"
                "<body>\n<div class='page'>\n"
                "<p>L1 Left column first paragraph R1 Right column first paragraph</p>\n"
                "<p>L2 Left column second paragraph R2 Right column second paragraph</p>\n"
                "</div>\n</body>\n</html>"
            )
            refined = refine_pdf_html(multi, docling_html)

        self.assertIsNotNone(refined)
        assert refined is not None
        self.assertTrue(refined.startswith("<!DOCTYPE html>\n<html>\n<head>"))
        self.assertIn("<style>table { width: 100%; } img { max-width: 100%; }</style>", refined)
        self.assertIn("<div class='page'>", refined)
        expected_body = (
            "<p>L1 Left column first paragraph</p>\n"
            "<p>L2 Left column second paragraph</p>\n"
            "<p>R1 Right column first paragraph</p>\n"
            "<p>R2 Right column second paragraph</p>"
        )
        self.assertIn(expected_body, refined)

    def test_refine_pdf_html_restores_headings_preserving_attrs_and_pre_blocks(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_heading_hierarchy_pdf(Path(tmp_dir) / "headings.pdf", valid=True)
            docling_html = (
                "<!DOCTYPE html><html><head><title>Document Title H1</title></head>"
                "<body><div class='page'>"
                '<h2 class="title" id="t1">Document Title H1</h2>'
                "<pre><p>Section Overview H2</p></pre>"
                "<p>Section Overview H2</p>"
                "<p>Body paragraph under section overview.</p>"
                "</div></body></html>"
            )
            refined = refine_pdf_html(pdf_path, docling_html)

        expected = (
            "<!DOCTYPE html><html><head><title>Document Title H1</title></head>"
            "<body><div class='page'>"
            '<h1 class="title" id="t1">Document Title H1</h1>'
            "<pre><p>Section Overview H2</p></pre>"
            "<h2>Section Overview H2</h2>"
            "<p>Body paragraph under section overview.</p>"
            "</div></body></html>"
        )
        self.assertEqual(refined, expected)

    def test_refine_pdf_html_skips_column_rebuild_for_ruled_table_without_table_tag(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_table_pdf(Path(tmp_dir) / "cjk_table.pdf")
            row_order_html = (
                "<!DOCTYPE html><html><body><div class='page'>"
                "<p>項目</p><p>數量</p><p>備註</p>"
                "<p>繁體報告</p><p>12</p><p>已完成</p>"
                "<p>簡體資料</p><p>8</p><p>審核中</p>"
                "</div></body></html>"
            )
            refined = refine_pdf_html(pdf_path, row_order_html)

        self.assertEqual(refined, row_order_html)


class TestBorderlessTableDetection(unittest.TestCase):
    def test_borderless_table_detected_and_multi_column_prose_not_detected(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            borderless = write_cjk_borderless_table_pdf(tmp / "borderless.pdf")
            multi = write_multi_column_pdf(tmp / "multi.pdf")
            multi_page = write_multi_page_layout_pdf(tmp / "multi_page.pdf")

            borderless_blocks = extract_pdf_layout_blocks(borderless)
            multi_blocks = extract_pdf_layout_blocks(multi)
            multi_page_blocks = extract_pdf_layout_blocks(multi_page)

        self.assertTrue(_page_has_borderless_table_grid(borderless_blocks))
        self.assertTrue(_any_page_has_borderless_table(borderless_blocks, [1]))

        self.assertFalse(_page_has_borderless_table_grid(multi_blocks))
        self.assertFalse(_any_page_has_borderless_table(multi_blocks, [1]))

        page1_blocks = [b for b in multi_page_blocks if b.page_number == 1]
        self.assertFalse(_page_has_borderless_table_grid(page1_blocks))
        self.assertFalse(_any_page_has_borderless_table(multi_page_blocks, [1]))

    def test_refine_skips_column_rebuild_for_borderless_table(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_cjk_borderless_table_pdf(Path(tmp_dir) / "borderless.pdf")
            row_order_md = "項目 數量 備註 繁體報告 12 已完成 簡體資料 8 審核中"
            row_order_html = (
                "<!DOCTYPE html><html><body><div class='page'>"
                "<p>項目 數量 備註 繁體報告 12 已完成 簡體資料 8 審核中</p>"
                "</div></body></html>"
            )
            self.assertEqual(refine_pdf_markdown(pdf_path, row_order_md), row_order_md)
            self.assertEqual(refine_pdf_html(pdf_path, row_order_html), row_order_html)

    def test_short_two_column_glossary_not_detected_as_borderless_table(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp = Path(tmp_dir)
            glossary = write_short_two_column_glossary_pdf(tmp / "glossary.pdf")
            compact_two_col = write_short_two_column_glossary_pdf(
                tmp / "compact_two_col.pdf", right_x=200.0
            )
            glossary_blocks = extract_pdf_layout_blocks(glossary)
            compact_blocks = extract_pdf_layout_blocks(compact_two_col)

            self.assertFalse(_page_has_borderless_table_grid(glossary_blocks))
            self.assertFalse(_any_page_has_borderless_table(glossary_blocks, [1]))
            # Compact glossary at x=200 is now read in glossary column order.
            self.assertFalse(_page_has_borderless_table_grid(compact_blocks))

            row_order_md = "Term L1 Def R1 Term L2 Def R2 Term L3 Def R3 Term L4 Def R4"
            refined_md = refine_pdf_markdown(glossary, row_order_md)
            self.assertEqual(
                refined_md.split(),
                [
                    "Term", "L1", "Term", "L2", "Term", "L3", "Term", "L4",
                    "Def", "R1", "Def", "R2", "Def", "R3", "Def", "R4",
                ],
            )

    def test_compact_two_column_glossary_uses_column_order(self):
        column_order = [
            "Term", "L1", "Term", "L2", "Term", "L3", "Term", "L4",
            "Def", "R1", "Def", "R2", "Def", "R3", "Def", "R4",
        ]
        row_order = "Term L1 Def R1 Term L2 Def R2 Term L3 Def R3 Term L4 Def R4"
        row_order_html = (
            "<!DOCTYPE html><html><body><div class='page'>"
            f"<p>{row_order}</p>"
            "</div></body></html>"
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            compact = write_short_two_column_glossary_pdf(
                Path(tmp_dir) / "compact_glossary.pdf", right_x=200.0
            )
            compact_blocks = extract_pdf_layout_blocks(compact)

            with self.subTest("borderless detection"):
                self.assertFalse(_page_has_borderless_table_grid(compact_blocks))
                self.assertFalse(_any_page_has_borderless_table(compact_blocks, [1]))

            with self.subTest("markdown"):
                refined_md = refine_pdf_markdown(compact, row_order)
                self.assertEqual(refined_md.split(), column_order)

            with self.subTest("html"):
                refined_html = refine_pdf_html(compact, row_order_html)
                self.assertIsNotNone(refined_html)
                assert refined_html is not None
                html_tokens = re.sub(r"<[^>]+>", " ", refined_html).split()
                self.assertEqual(html_tokens, column_order)


if __name__ == "__main__":
    unittest.main()
