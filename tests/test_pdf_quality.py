"""Tests for rule-based PDF/OCR quality evaluation."""

import copy
import unittest

from document_converter.pdf.page_merger import (
    MergedDocument,
    MergedPage,
    merge_page_results,
)
from document_converter.pdf.page_router import PageResult
from document_converter.pdf.quality import (
    EMPTY_OUTPUT_POOR_THRESHOLD,
    REPLACEMENT_CHAR_POOR_THRESHOLD,
    REPLACEMENT_CHAR_WARNING_THRESHOLD,
    REPETITION_WARNING_THRESHOLD,
    QualityReport,
    evaluate_quality,
)


class TestPdfQualityEvaluator(unittest.TestCase):
    def test_empty_input_yields_unknown(self):
        report = evaluate_quality(MergedDocument())

        self.assertIsInstance(report, QualityReport)
        self.assertEqual(report.status, "unknown")
        self.assertEqual(report.total_pages, 0)
        self.assertEqual(report.processed_pages, 0)
        self.assertEqual(report.ocr_pages, 0)
        self.assertEqual(report.failed_pages, [])
        self.assertEqual(report.metrics["page_coverage"], 0.0)

    def test_clean_ordered_native_document_is_good(self):
        doc = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Introduction to the annual report.",
                    markdown="# Introduction\n\nIntroduction to the annual report.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=2,
                    route="native",
                    engine="pypdf",
                    text="Financial summary and key milestones.",
                    markdown="Financial summary and key milestones.",
                    source_type="text_based",
                ),
            ]
        )

        report = evaluate_quality(doc)

        self.assertEqual(report.status, "good")
        self.assertEqual(report.total_pages, 2)
        self.assertEqual(report.processed_pages, 2)
        self.assertEqual(report.ocr_pages, 0)
        self.assertEqual(report.failed_pages, [])
        self.assertEqual(report.metrics["page_coverage"], 1.0)
        self.assertEqual(report.metrics["empty_output_ratio"], 0.0)
        self.assertEqual(report.metrics["replacement_char_ratio"], 0.0)
        self.assertEqual(report.metrics["repetition_ratio"], 0.0)
        self.assertEqual(report.warnings, [])

    def test_failed_page_is_recorded_and_status_is_poor(self):
        doc = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Page one content.",
                    markdown="Page one content.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=2,
                    route="ocr",
                    engine=None,
                    text="",
                    markdown="",
                    source_type="scanned",
                    error="OCR engine timed out",
                ),
            ]
        )

        report = evaluate_quality(doc)

        self.assertEqual(report.status, "poor")
        self.assertEqual(report.failed_pages, [2])
        self.assertEqual(report.ocr_pages, 1)
        self.assertEqual(report.processed_pages, 1)
        self.assertTrue(any("2" in w and "OCR engine timed out" in w for w in report.warnings))

    def test_missing_page_gap_lowers_coverage_and_marks_poor(self):
        doc = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Page one content.",
                    markdown="Page one content.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=2,
                    route="native",
                    engine="pypdf",
                    text="Page two content.",
                    markdown="Page two content.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=4,
                    route="native",
                    engine="pypdf",
                    text="Page four content.",
                    markdown="Page four content.",
                    source_type="text_based",
                ),
            ]
        )

        report = evaluate_quality(doc)

        self.assertEqual(report.status, "poor")
        self.assertAlmostEqual(report.metrics["page_coverage"], 0.75)
        self.assertTrue(any("3" in w and "missing" in w.lower() for w in report.warnings))

    def test_non_blank_empty_output_flagged_but_blank_page_not_flagged(self):
        # Blank page with empty output should stay good.
        doc_with_blank = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Cover page text.",
                    markdown="Cover page text.",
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
            ]
        )
        blank_report = evaluate_quality(doc_with_blank)
        self.assertEqual(blank_report.status, "good")
        self.assertEqual(blank_report.metrics["empty_output_ratio"], 0.0)

        # Non-blank page with empty output and no error is flagged.
        doc_with_empty = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Page one text.",
                    markdown="Page one text.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=2,
                    route="ocr",
                    engine="apple-vision",
                    text="",
                    markdown="",
                    source_type="scanned",
                ),
            ]
        )
        empty_report = evaluate_quality(doc_with_empty)
        self.assertGreaterEqual(
            empty_report.metrics["empty_output_ratio"], EMPTY_OUTPUT_POOR_THRESHOLD
        )
        self.assertEqual(empty_report.status, "poor")
        self.assertTrue(any("2" in w and "empty" in w.lower() for w in empty_report.warnings))

    def test_replacement_characters_raise_ratio_and_affect_status(self):
        # High replacement character ratio -> poor
        high_bad_text = "abc" + ("\ufffd" * 10)
        doc_high = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="ocr",
                    engine="docling",
                    text=high_bad_text,
                    markdown=high_bad_text,
                    source_type="scanned",
                )
            ]
        )
        high_report = evaluate_quality(doc_high)
        self.assertGreaterEqual(
            high_report.metrics["replacement_char_ratio"], REPLACEMENT_CHAR_POOR_THRESHOLD
        )
        self.assertEqual(high_report.status, "poor")

        # Moderate replacement character ratio -> warning
        moderate_text = ("a" * 98) + "\ufffd" + "b"
        doc_moderate = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="ocr",
                    engine="docling",
                    text=moderate_text,
                    markdown=moderate_text,
                    source_type="scanned",
                )
            ]
        )
        moderate_report = evaluate_quality(doc_moderate)
        self.assertGreaterEqual(
            moderate_report.metrics["replacement_char_ratio"],
            REPLACEMENT_CHAR_WARNING_THRESHOLD,
        )
        self.assertLess(
            moderate_report.metrics["replacement_char_ratio"],
            REPLACEMENT_CHAR_POOR_THRESHOLD,
        )
        self.assertEqual(moderate_report.status, "warning")

    def test_repeated_lines_raise_repetition_ratio_without_mutating_text(self):
        repeated_block = "\n".join(
            [
                "This clause applies to all parties under the agreement.",
                "This clause applies to all parties under the agreement.",
                "This clause applies to all parties under the agreement.",
                "Unique final line for this page.",
            ]
        )
        doc = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text=repeated_block,
                    markdown=repeated_block,
                    source_type="text_based",
                )
            ]
        )
        original_text = doc.text

        report = evaluate_quality(doc)

        self.assertGreaterEqual(
            report.metrics["repetition_ratio"], REPETITION_WARNING_THRESHOLD
        )
        self.assertEqual(report.status, "warning")
        self.assertEqual(doc.text, original_text)
        self.assertEqual(doc.pages[0].text, repeated_block)

    def test_duplicate_page_numbers_and_unknown_skipped_pages_yield_warning(self):
        doc_dup = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="First copy of page one.",
                    markdown="First copy of page one.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=1,
                    route="ocr",
                    engine="apple-vision",
                    text="Second copy of page one.",
                    markdown="Second copy of page one.",
                    source_type="scanned",
                ),
            ]
        )
        dup_report = evaluate_quality(doc_dup)
        self.assertEqual(dup_report.status, "warning")
        self.assertTrue(any("duplicate" in w.lower() for w in dup_report.warnings))

        doc_unknown = merge_page_results(
            [
                PageResult(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Normal page one.",
                    markdown="Normal page one.",
                    source_type="text_based",
                ),
                PageResult(
                    page_number=2,
                    route="skip",
                    engine=None,
                    text="",
                    markdown="",
                    warnings=["page 2: unknown_page_classification; skipped without OCR"],
                    source_type="unknown",
                ),
            ]
        )
        unknown_report = evaluate_quality(doc_unknown)
        self.assertEqual(unknown_report.status, "warning")

    def test_evaluator_does_not_mutate_merged_document(self):
        doc = MergedDocument(
            pages=[
                MergedPage(
                    page_number=1,
                    route="native",
                    engine="pypdf",
                    text="Line one\nLine two",
                    markdown="Line one\nLine two",
                    warnings=["minor note"],
                    source_type="text_based",
                ),
                MergedPage(
                    page_number=3,
                    route="ocr",
                    engine=None,
                    text="",
                    markdown="",
                    warnings=[],
                    source_type="scanned",
                    error="failed ocr",
                ),
            ],
            text="Line one\nLine two",
            markdown="Line one\nLine two",
            warnings=["missing page_number 2"],
        )
        snapshot = copy.deepcopy(doc)

        _ = evaluate_quality(doc)

        self.assertEqual(doc, snapshot)

    def test_accepts_sequence_of_page_results_via_merger(self):
        results = [
            PageResult(
                page_number=2,
                route="native",
                engine="pypdf",
                text="Second page.",
                markdown="Second page.",
                source_type="text_based",
            ),
            PageResult(
                page_number=1,
                route="native",
                engine="pypdf",
                text="First page.",
                markdown="First page.",
                source_type="text_based",
            ),
        ]

        report = evaluate_quality(results)

        self.assertEqual(report.status, "good")
        self.assertEqual(report.total_pages, 2)


if __name__ == "__main__":
    unittest.main()
