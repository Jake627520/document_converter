"""Tests for page-level PDF analysis."""

import builtins
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from document_converter.detector import PdfProfile, inspect_pdf
from document_converter.pdf.page_analyzer import PageProfile, analyze_pdf_pages
from pdf_samples import (
    _assemble,
    write_corrupt_pdf,
    write_empty_pdf,
    write_scanned_pdf,
    write_sparse_text_with_image_pdf,
    write_text_pdf,
    write_traditional_chinese_pdf,
)


def _write_blank_pdf(path: Path) -> Path:
    """A single-page PDF with an empty content stream and no images."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << >> /Contents 4 0 R >>",
        b"<< /Length 0 >>\nstream\n\nendstream",
    ]
    path.write_bytes(_assemble(objects))
    return path


def _write_mixed_multipage_pdf(path: Path, page_specs: list[str]) -> Path:
    """Build a multi-page synthetic PDF.

    Each entry in ``page_specs`` is one of:
    - ``"text"``: digital text page
    - ``"scanned"``: image-only page
    - ``"blank"``: empty page with no text and no images
    - ``"hybrid"``: sparse text (15 chars) + image
    """
    # Object 1: Catalog, Object 2: Pages, Object 3: Font, Object 4: Image XObject
    image_data = zlib.compress(b"\x00" * 300)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",  # placeholder for /Pages
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /XObject /Subtype /Image /Width 10 /Height 10 /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Length "
        + str(len(image_data)).encode("ascii")
        + b" /Filter /FlateDecode >>\nstream\n"
        + image_data
        + b"\nendstream",
    ]

    page_obj_nums: list[int] = []
    for idx, kind in enumerate(page_specs, start=1):
        page_num = len(objects) + 1
        content_num = page_num + 1
        page_obj_nums.append(page_num)

        if kind == "text":
            body = (
                f"BT /F1 12 Tf 72 712 Td (Page {idx}: This is a digital text page with enough content.) Tj ET\n"
            ).encode("latin1")
            compressed = zlib.compress(body)
            content_obj = (
                b"<< /Length "
                + str(len(compressed)).encode("ascii")
                + b" /Filter /FlateDecode >>\nstream\n"
                + compressed
                + b"\nendstream"
            )
            resources = b"<< /Font << /F1 3 0 R >> >>"
        elif kind == "scanned":
            body = b"q 612 0 0 792 0 0 cm /Im1 Do Q\n"
            content_obj = (
                b"<< /Length "
                + str(len(body)).encode("ascii")
                + b" >>\nstream\n"
                + body
                + b"\nendstream"
            )
            resources = b"<< /XObject << /Im1 4 0 R >> >>"
        elif kind == "blank":
            content_obj = b"<< /Length 0 >>\nstream\n\nendstream"
            resources = b"<< >>"
        elif kind == "hybrid":
            body = b"q 612 0 0 792 0 0 cm /Im1 Do Q\nBT /F1 12 Tf 72 72 Td (Figure 1 caption) Tj ET\n"
            compressed = zlib.compress(body)
            content_obj = (
                b"<< /Length "
                + str(len(compressed)).encode("ascii")
                + b" /Filter /FlateDecode >>\nstream\n"
                + compressed
                + b"\nendstream"
            )
            resources = b"<< /Font << /F1 3 0 R >> /XObject << /Im1 4 0 R >> >>"
        else:
            raise ValueError(f"Unknown page kind: {kind}")

        page_obj = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources "
            + resources
            + f" /Contents {content_num} 0 R >>".encode("ascii")
        )
        objects.append(page_obj)
        objects.append(content_obj)

    kids = " ".join(f"{num} 0 R" for num in page_obj_nums)
    objects[1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_obj_nums)} >>".encode("ascii")
    path.write_bytes(_assemble(objects))
    return path


class TestPageAnalyzer(unittest.TestCase):
    def test_first_10_text_later_scanned_reports_all_pages(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            specs = ["text"] * 10 + ["scanned"] * 4
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "long_mixed.pdf", specs)

            pages = analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 14)
            self.assertEqual([p.page_number for p in pages], list(range(1, 15)))

            for page in pages[:10]:
                self.assertEqual(page.classification, "text_based")
                self.assertTrue(page.has_text_layer)
                self.assertFalse(page.has_images)
                self.assertFalse(page.needs_ocr)

            for page in pages[10:]:
                self.assertEqual(page.classification, "scanned")
                self.assertFalse(page.has_text_layer)
                self.assertTrue(page.has_images)
                self.assertTrue(page.needs_ocr)

            # inspect_pdf() now analyzes every page, so later scans change the class.
            doc_profile = inspect_pdf(pdf_path)
            self.assertIsInstance(doc_profile, PdfProfile)
            self.assertEqual(doc_profile.page_count, 14)
            self.assertEqual(doc_profile.classification, "hybrid")
            self.assertTrue(doc_profile.is_scanned)
            self.assertEqual(doc_profile.details.get("ocr_pages"), [11, 12, 13, 14])

    def test_pypdfium2_analyzer_classifies_mixed_pages_when_pypdf_is_absent(self):
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            self.skipTest("pypdfium2 is not installed")
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "mixed.pdf", ["text", "scanned"])
            with mock.patch.dict("sys.modules", {"pypdf": None, "fitz": None}):
                with mock.patch(
                    "document_converter.pdf.page_analyzer._analyze_with_pypdf",
                    side_effect=AssertionError("pypdf should not be used"),
                ):
                    # Force the pypdfium2 path by making pypdf import fail.
                    import document_converter.pdf.page_analyzer as analyzer

                    original_import = __import__

                    def fake_import(name, *args, **kwargs):
                        if name in {"pypdf", "fitz"}:
                            raise ImportError(name)
                        return original_import(name, *args, **kwargs)

                    with mock.patch("builtins.__import__", side_effect=fake_import):
                        pages = analyzer.analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 2)
            self.assertEqual(pages[0].classification, "text_based")
            self.assertTrue(pages[1].needs_ocr)

    def test_text_page(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_text_pdf(Path(tmp_dir) / "text.pdf")
            pages = analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 1)
            page = pages[0]
            self.assertIsInstance(page, PageProfile)
            self.assertEqual(page.page_number, 1)
            self.assertEqual(page.classification, "text_based")
            self.assertTrue(page.has_text_layer)
            self.assertFalse(page.has_images)
            self.assertFalse(page.needs_ocr)
            self.assertGreater(page.text_chars, 20)
            self.assertGreaterEqual(page.effective_chars, 25.0)
            self.assertEqual(page.warnings, [])

    def test_cjk_text_page_uses_effective_chars(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_traditional_chinese_pdf(Path(tmp_dir) / "tc.pdf")
            pages = analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 1)
            page = pages[0]
            self.assertEqual(page.classification, "text_based")
            self.assertTrue(page.has_text_layer)
            self.assertFalse(page.needs_ocr)
            self.assertGreater(page.effective_chars, page.text_chars)

    def test_scanned_page(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_scanned_pdf(Path(tmp_dir) / "scanned.pdf")
            pages = analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 1)
            page = pages[0]
            self.assertEqual(page.page_number, 1)
            self.assertEqual(page.classification, "scanned")
            self.assertFalse(page.has_text_layer)
            self.assertTrue(page.has_images)
            self.assertTrue(page.needs_ocr)
            self.assertEqual(page.text_chars, 0)

    def test_hybrid_page(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_sparse_text_with_image_pdf(
                Path(tmp_dir) / "hybrid.pdf",
                text="Figure 1 caption",
            )
            pages = analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 1)
            page = pages[0]
            self.assertEqual(page.classification, "hybrid")
            self.assertTrue(page.has_text_layer)
            self.assertTrue(page.has_images)
            self.assertTrue(page.needs_ocr)

    def test_blank_page_distinct_from_unknown_and_scanned(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_blank_pdf(Path(tmp_dir) / "blank.pdf")
            pages = analyze_pdf_pages(pdf_path)
            self.assertEqual(len(pages), 1)
            page = pages[0]
            self.assertEqual(page.page_number, 1)
            self.assertEqual(page.classification, "blank")
            self.assertFalse(page.has_text_layer)
            self.assertFalse(page.has_images)
            self.assertFalse(page.needs_ocr)
            self.assertEqual(page.text_chars, 0)
            self.assertEqual(page.effective_chars, 0.0)
            self.assertEqual(page.warnings, [])

    def test_corrupted_empty_and_missing_pdf(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            empty_path = write_empty_pdf(Path(tmp_dir) / "empty.pdf")
            corrupt_path = write_corrupt_pdf(Path(tmp_dir) / "corrupt.pdf")
            missing_path = Path(tmp_dir) / "missing.pdf"

            self.assertEqual(analyze_pdf_pages(empty_path), [])
            self.assertEqual(analyze_pdf_pages(corrupt_path), [])
            self.assertEqual(analyze_pdf_pages(missing_path), [])

            # inspect_pdf() remains unchanged for empty and corrupt files.
            self.assertEqual(inspect_pdf(empty_path).classification, "unknown")
            self.assertEqual(inspect_pdf(corrupt_path).classification, "unknown")

    def test_fallback_when_optional_libraries_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "two_pages.pdf", ["text", "scanned"])
            real_import = builtins.__import__

            def fake_import(name, *args, **kwargs):
                if name in ("pypdf", "fitz", "pypdfium2"):
                    raise ImportError(f"Simulated missing {name}")
                return real_import(name, *args, **kwargs)

            with mock.patch("builtins.__import__", side_effect=fake_import):
                pages = analyze_pdf_pages(pdf_path)

            self.assertEqual(len(pages), 2)
            self.assertEqual([p.page_number for p in pages], [1, 2])
            for page in pages:
                self.assertEqual(page.classification, "unknown")
                self.assertFalse(page.needs_ocr)
                self.assertIsNone(page.image_coverage)
                self.assertTrue(len(page.warnings) > 0)


if __name__ == "__main__":
    unittest.main()
