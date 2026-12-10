"""Tests for page-level PDF routing."""

import tempfile
import unittest
from pathlib import Path

from document_converter.detector import PdfProfile, inspect_pdf
from document_converter.pdf.page_analyzer import PageProfile
from document_converter.pdf.page_router import (
    PageExtraction,
    PageResult,
    plan_page_route,
    route_pdf_pages,
)
from pdf_samples import (
    write_scanned_pdf,
    write_sparse_text_with_image_pdf,
    write_text_pdf,
)
from test_page_analyzer import _write_blank_pdf, _write_mixed_multipage_pdf


class TestPageRouter(unittest.TestCase):
    def test_plan_page_route_for_all_classifications(self):
        self.assertEqual(plan_page_route(PageProfile(page_number=1, classification="text_based")), "native")
        self.assertEqual(plan_page_route(PageProfile(page_number=2, classification="scanned")), "ocr")
        self.assertEqual(plan_page_route(PageProfile(page_number=3, classification="hybrid")), "ocr")
        self.assertEqual(plan_page_route(PageProfile(page_number=4, classification="blank")), "skip")
        self.assertEqual(plan_page_route(PageProfile(page_number=5, classification="unknown")), "skip")

    def test_text_pages_routed_to_native_and_not_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_text_pdf(Path(tmp_dir) / "text.pdf")
            ocr_calls: list[int] = []

            def fake_ocr(path: Path, page_number: int) -> PageExtraction:
                ocr_calls.append(page_number)
                return PageExtraction(text="ocr text", markdown="ocr text", engine="fake-ocr")

            results = route_pdf_pages(pdf_path, ocr_handler=fake_ocr)

            self.assertEqual(len(results), 1)
            res = results[0]
            self.assertIsInstance(res, PageResult)
            self.assertEqual(res.page_number, 1)
            self.assertEqual(res.route, "native")
            self.assertEqual(res.source_type, "text_based")
            self.assertIsNotNone(res.engine)
            self.assertIn("digital PDF document", res.text)
            self.assertIn("digital PDF document", res.markdown)
            self.assertEqual(ocr_calls, [])

    def test_scanned_page_routed_to_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_scanned_pdf(Path(tmp_dir) / "scanned.pdf")
            native_calls: list[int] = []
            ocr_calls: list[int] = []

            def fake_native(path: Path, page_number: int) -> PageExtraction:
                native_calls.append(page_number)
                return PageExtraction(text="native", markdown="native", engine="fake-native")

            def fake_ocr(path: Path, page_number: int) -> PageExtraction:
                ocr_calls.append(page_number)
                return PageExtraction(
                    text="Recovered scan text",
                    markdown="Recovered scan text",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(
                pdf_path,
                native_handler=fake_native,
                ocr_handler=fake_ocr,
            )

            self.assertEqual(len(results), 1)
            res = results[0]
            self.assertEqual(res.page_number, 1)
            self.assertEqual(res.route, "ocr")
            self.assertEqual(res.source_type, "scanned")
            self.assertEqual(res.engine, "fake-ocr")
            self.assertEqual(res.text, "Recovered scan text")
            self.assertEqual(res.markdown, "Recovered scan text")
            self.assertEqual(native_calls, [])
            self.assertEqual(ocr_calls, [1])

    def test_hybrid_page_routed_to_whole_page_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_sparse_text_with_image_pdf(
                Path(tmp_dir) / "hybrid.pdf",
                text="Figure 1 caption",
            )
            ocr_calls: list[int] = []

            def fake_ocr(path: Path, page_number: int) -> PageExtraction:
                ocr_calls.append(page_number)
                return PageExtraction(
                    text="Full page OCR text",
                    markdown="Full page OCR text",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(pdf_path, ocr_handler=fake_ocr)

            self.assertEqual(len(results), 1)
            res = results[0]
            self.assertEqual(res.page_number, 1)
            self.assertEqual(res.route, "ocr")
            self.assertEqual(res.source_type, "hybrid")
            self.assertEqual(res.engine, "fake-ocr")
            self.assertEqual(ocr_calls, [1])

    def test_long_mixed_pdf_first_10_text_later_scanned_routes_later_pages_to_ocr(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            specs = ["text"] * 10 + ["scanned"] * 4
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "long_mixed.pdf", specs)
            ocr_calls: list[int] = []

            def fake_ocr(path: Path, page_number: int) -> PageExtraction:
                ocr_calls.append(page_number)
                return PageExtraction(
                    text=f"OCR page {page_number}",
                    markdown=f"OCR page {page_number}",
                    engine="fake-ocr",
                )

            # Document-level inspect_pdf() still reports text_based (unchanged).
            doc_profile = inspect_pdf(pdf_path)
            self.assertIsInstance(doc_profile, PdfProfile)
            self.assertEqual(doc_profile.classification, "text_based")

            results = route_pdf_pages(pdf_path, ocr_handler=fake_ocr)

            self.assertEqual(len(results), 14)
            self.assertEqual([r.page_number for r in results], list(range(1, 15)))
            self.assertEqual(ocr_calls, [11, 12, 13, 14])

            for res in results[:10]:
                self.assertEqual(res.route, "native")
                self.assertEqual(res.source_type, "text_based")
                self.assertIn(f"Page {res.page_number}:", res.text)

            for res in results[10:]:
                self.assertEqual(res.route, "ocr")
                self.assertEqual(res.source_type, "scanned")
                self.assertEqual(res.engine, "fake-ocr")
                self.assertEqual(res.text, f"OCR page {res.page_number}")

    def test_blank_pages_keep_position_and_are_not_ocrd(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(
                Path(tmp_dir) / "with_blank.pdf",
                ["text", "blank", "scanned"],
            )
            ocr_calls: list[int] = []

            def fake_ocr(path: Path, page_number: int) -> PageExtraction:
                ocr_calls.append(page_number)
                return PageExtraction(text="scanned", markdown="scanned", engine="fake-ocr")

            results = route_pdf_pages(pdf_path, ocr_handler=fake_ocr)

            self.assertEqual([r.page_number for r in results], [1, 2, 3])
            self.assertEqual(ocr_calls, [3])

            blank = results[1]
            self.assertEqual(blank.page_number, 2)
            self.assertEqual(blank.route, "skip")
            self.assertEqual(blank.source_type, "blank")
            self.assertIsNone(blank.engine)
            self.assertEqual(blank.text, "")
            self.assertEqual(blank.markdown, "")

    def test_unknown_page_is_not_treated_as_scanned_and_records_warning(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_blank_pdf(Path(tmp_dir) / "dummy.pdf")
            ocr_calls: list[int] = []

            def fake_ocr(path: Path, page_number: int) -> PageExtraction:
                ocr_calls.append(page_number)
                return PageExtraction(text="ocr", markdown="ocr", engine="fake-ocr")

            profiles = [
                PageProfile(
                    page_number=1,
                    classification="unknown",
                    warnings=["text_extraction_error: simulated"],
                )
            ]
            results = route_pdf_pages(pdf_path, profiles=profiles, ocr_handler=fake_ocr)

            self.assertEqual(len(results), 1)
            res = results[0]
            self.assertEqual(res.page_number, 1)
            self.assertEqual(res.route, "skip")
            self.assertEqual(res.source_type, "unknown")
            self.assertEqual(ocr_calls, [])
            self.assertEqual(res.text, "")
            self.assertEqual(res.markdown, "")
            self.assertTrue(any("unknown" in w.lower() for w in res.warnings))
            self.assertIn("text_extraction_error: simulated", res.warnings)

    def test_single_page_failure_does_not_stop_other_pages(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(
                Path(tmp_dir) / "partial_fail.pdf",
                ["text", "scanned", "scanned"],
            )

            def flaky_ocr(path: Path, page_number: int) -> PageExtraction:
                if page_number == 2:
                    raise RuntimeError("OCR engine crashed")
                return PageExtraction(
                    text=f"OCR ok {page_number}",
                    markdown=f"OCR ok {page_number}",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(pdf_path, ocr_handler=flaky_ocr)

            self.assertEqual(len(results), 3)
            self.assertEqual([r.page_number for r in results], [1, 2, 3])

            # Page 1 succeeded natively.
            self.assertEqual(results[0].route, "native")
            self.assertIsNone(results[0].error)
            self.assertIn("Page 1:", results[0].text)

            # Page 2 failed and recorded its 1-based page number.
            self.assertEqual(results[1].route, "ocr")
            self.assertIsNotNone(results[1].error)
            self.assertIn("OCR engine crashed", results[1].error)
            self.assertTrue(any("2" in w for w in results[1].warnings))

            # Page 3 still succeeded.
            self.assertEqual(results[2].route, "ocr")
            self.assertIsNone(results[2].error)
            self.assertEqual(results[2].text, "OCR ok 3")


if __name__ == "__main__":
    unittest.main()
