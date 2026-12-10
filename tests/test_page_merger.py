"""Tests for ordered page-level PDF result merging."""

import unittest

from document_converter.pdf.page_merger import (
    MergedDocument,
    MergedPage,
    merge_page_results,
)
from document_converter.pdf.page_router import PageResult


class TestPageMerger(unittest.TestCase):
    def test_empty_input_returns_empty_merged_document(self):
        merged = merge_page_results([])

        self.assertIsInstance(merged, MergedDocument)
        self.assertEqual(merged.pages, [])
        self.assertEqual(merged.text, "")
        self.assertEqual(merged.markdown, "")
        self.assertEqual(merged.warnings, [])

    def test_out_of_order_pages_are_merged_in_ascending_page_number_order(self):
        results = [
            PageResult(
                page_number=3,
                route="native",
                engine="pypdf",
                text="Third page text",
                markdown="Third page markdown",
                source_type="text_based",
            ),
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="First page text",
                markdown="First page markdown",
                source_type="text_based",
            ),
            PageResult(
                page_number=2,
                route="ocr",
                engine="apple-vision",
                text="Second page text",
                markdown="Second page markdown",
                source_type="scanned",
            ),
        ]

        merged = merge_page_results(results)

        self.assertEqual([p.page_number for p in merged.pages], [1, 2, 3])
        self.assertTrue(all(isinstance(p, MergedPage) for p in merged.pages))
        self.assertEqual(
            merged.markdown,
            "First page markdown\n\nSecond page markdown\n\nThird page markdown",
        )
        self.assertEqual(
            merged.text,
            "First page text\n\nSecond page text\n\nThird page text",
        )
        self.assertEqual(merged.warnings, [])

    def test_blank_and_skipped_pages_stay_in_page_list_without_invented_text(self):
        results = [
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="Page one",
                markdown="# Page one",
                source_type="text_based",
            ),
            PageResult(
                page_number=2,
                route="skip",
                engine=None,
                text="",
                markdown="",
                source_type="blank",
            ),
            PageResult(
                page_number=3,
                route="skip",
                engine=None,
                text="",
                markdown="",
                warnings=["page 3: unknown_page_classification; skipped without OCR"],
                source_type="unknown",
            ),
            PageResult(
                page_number=4,
                route="ocr",
                engine="docling",
                text="Page four",
                markdown="Page four",
                source_type="scanned",
            ),
        ]

        merged = merge_page_results(results)

        self.assertEqual([p.page_number for p in merged.pages], [1, 2, 3, 4])
        self.assertEqual(merged.pages[1].route, "skip")
        self.assertEqual(merged.pages[1].source_type, "blank")
        self.assertEqual(merged.pages[1].text, "")
        self.assertEqual(merged.pages[1].markdown, "")
        self.assertEqual(merged.pages[2].route, "skip")
        self.assertEqual(merged.pages[2].source_type, "unknown")
        self.assertEqual(merged.pages[2].text, "")
        self.assertEqual(merged.pages[2].markdown, "")

        # No placeholder text inserted for empty/skipped pages.
        self.assertEqual(merged.markdown, "# Page one\n\nPage four")
        self.assertEqual(merged.text, "Page one\n\nPage four")
        self.assertTrue(any("unknown_page_classification" in w for w in merged.warnings))

    def test_failed_page_is_recorded_with_page_number_and_later_pages_still_merge(self):
        results = [
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="Page one",
                markdown="Page one",
                source_type="text_based",
            ),
            PageResult(
                page_number=2,
                route="ocr",
                engine=None,
                text="",
                markdown="",
                warnings=[],
                source_type="scanned",
                error="OCR engine crashed",
            ),
            PageResult(
                page_number=3,
                route="ocr",
                engine="apple-vision",
                text="Page three",
                markdown="Page three",
                source_type="scanned",
            ),
        ]

        merged = merge_page_results(results)

        self.assertEqual([p.page_number for p in merged.pages], [1, 2, 3])
        self.assertEqual(merged.pages[1].error, "OCR engine crashed")
        self.assertEqual(merged.pages[1].text, "")
        self.assertEqual(merged.pages[1].markdown, "")
        self.assertEqual(merged.markdown, "Page one\n\nPage three")
        self.assertEqual(merged.text, "Page one\n\nPage three")
        self.assertTrue(
            any("2" in w and "OCR engine crashed" in w for w in merged.warnings)
        )

    def test_mixed_native_and_ocr_content_preserves_order_and_provenance(self):
        results = [
            PageResult(
                page_number=2,
                route="ocr",
                engine="apple-vision",
                text="OCR table content",
                markdown="| Col A | Col B |\n| --- | --- |\n| 1 | 2 |",
                warnings=["ocr_low_confidence"],
                source_type="hybrid",
            ),
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="Native heading",
                markdown="# Native heading",
                source_type="text_based",
            ),
            PageResult(
                page_number=3,
                route="native",
                engine="pymupdf",
                text="Native conclusion",
                markdown="Native conclusion",
                source_type="text_based",
            ),
        ]

        merged = merge_page_results(results)

        self.assertEqual([p.page_number for p in merged.pages], [1, 2, 3])
        self.assertEqual(
            merged.markdown,
            "# Native heading\n\n| Col A | Col B |\n| --- | --- |\n| 1 | 2 |\n\nNative conclusion",
        )
        self.assertEqual(
            merged.text,
            "Native heading\n\nOCR table content\n\nNative conclusion",
        )

        # Provenance preserved per page.
        self.assertEqual(merged.pages[0].route, "native")
        self.assertEqual(merged.pages[0].engine, "pypdf")
        self.assertEqual(merged.pages[0].source_type, "text_based")
        self.assertEqual(merged.pages[1].route, "ocr")
        self.assertEqual(merged.pages[1].engine, "apple-vision")
        self.assertEqual(merged.pages[1].source_type, "hybrid")
        self.assertEqual(merged.pages[1].warnings, ["ocr_low_confidence"])
        self.assertEqual(merged.pages[2].engine, "pymupdf")

    def test_gap_in_page_numbers_records_warning_and_does_not_invent_page(self):
        results = [
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="Page 1",
                markdown="Page 1",
                source_type="text_based",
            ),
            PageResult(
                page_number=3,
                route="native",
                engine="pypdf",
                text="Page 3",
                markdown="Page 3",
                source_type="text_based",
            ),
        ]

        merged = merge_page_results(results)

        self.assertEqual([p.page_number for p in merged.pages], [1, 3])
        self.assertEqual(merged.markdown, "Page 1\n\nPage 3")
        self.assertTrue(any("2" in w and "missing" in w.lower() for w in merged.warnings))

    def test_duplicate_page_numbers_record_warning(self):
        results = [
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="Page 1 first",
                markdown="Page 1 first",
                source_type="text_based",
            ),
            PageResult(
                page_number=1,
                route="ocr",
                engine="apple-vision",
                text="Page 1 duplicate",
                markdown="Page 1 duplicate",
                source_type="scanned",
            ),
        ]

        merged = merge_page_results(results)

        self.assertEqual([p.page_number for p in merged.pages], [1, 1])
        self.assertTrue(
            any("duplicate" in w.lower() and "1" in w for w in merged.warnings)
        )


if __name__ == "__main__":
    unittest.main()
