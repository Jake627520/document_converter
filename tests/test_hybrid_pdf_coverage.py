"""Hybrid PDFs must not silently drop scanned pages."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from document_converter.engines.base import Engine
from document_converter.models import ConversionResult
from document_converter.pdf.hybrid_coverage import (
    convert_office_ocr_pdf,
    fill_uncovered_pdf_pages,
    uncovered_pages_warning,
)
from document_converter.pdf.page_analyzer import analyze_pdf_pages
from document_converter.pipeline import convert_one
from pdf_samples import write_scanned_pdf, write_text_pdf
from test_page_analyzer import _write_mixed_multipage_pdf


class _NativeEngine(Engine):
    name = "docling-native"

    def can_handle(self, path: Path) -> bool:
        return path.suffix.lower() == ".pdf"

    def convert(self, path: Path, image_mode: str) -> ConversionResult:
        pages = analyze_pdf_pages(path)
        isolated = path.stem.startswith("page_")
        texts = []
        for page in pages:
            number = int(path.stem.split("_", 1)[1]) if isolated else page.page_number
            if page.has_text_layer and not page.needs_ocr:
                texts.append(f"native page {number}")
            elif page.has_text_layer:
                texts.append(f"sparse page {number}")
        markdown = "\n\n".join(texts)
        return ConversionResult(
            source=path,
            engine=self.name,
            markdown=markdown or None,
            text=markdown or None,
            warnings=["native reader"],
        )


class _OcrEngine(Engine):
    name = "apple-vision"

    def __init__(self, fail_pages: set[int] | None = None, fail_all: bool = False):
        self.fail_pages = fail_pages or set()
        self.fail_all = fail_all
        self.calls: list[Path] = []

    def can_handle(self, path: Path) -> bool:
        return path.suffix.lower() == ".pdf"

    def convert(self, path: Path, image_mode: str) -> ConversionResult:
        self.calls.append(path)
        if self.fail_all:
            raise RuntimeError("OCR unavailable")
        pages = analyze_pdf_pages(path)
        page_number = pages[0].page_number if len(pages) == 1 else None
        # Isolated page PDFs are rewritten as a 1-page document, so recover the
        # original page number from the temporary filename when present.
        stem = path.stem
        if stem.startswith("page_"):
            page_number = int(stem.split("_", 1)[1])
        if page_number in self.fail_pages:
            raise RuntimeError(f"OCR failed on page {page_number}")
        if page_number is None:
            markdown = "\n\n".join(
                f"ocr page {page.page_number}" for page in pages if page.needs_ocr or not page.has_text_layer
            ) or "ocr document"
        else:
            markdown = f"ocr page {page_number}"
        return ConversionResult(
            source=path,
            engine=self.name,
            markdown=markdown,
            text=markdown,
        )


class HybridPdfCoverageTests(unittest.TestCase):
    def test_office_ocr_mixed_pdf_keeps_text_and_ocr_pages_in_order(self):
        native = _NativeEngine()
        ocr = _OcrEngine()
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "mixed.pdf", ["text", "scanned", "text"])
            result = convert_office_ocr_pdf(pdf_path, native_engine=native, ocr_engine=ocr)

        markdown = result.markdown or ""
        self.assertIn("native page 1", markdown)
        self.assertIn("ocr page 2", markdown)
        self.assertIn("native page 3", markdown)
        self.assertLess(markdown.index("native page 1"), markdown.index("ocr page 2"))
        self.assertLess(markdown.index("ocr page 2"), markdown.index("native page 3"))
        self.assertIn("apple-vision", result.engine)
        self.assertFalse(result.metadata.get("uncovered_pages"))

    def test_office_ocr_later_scanned_pages_are_not_dropped(self):
        native = _NativeEngine()
        ocr = _OcrEngine()
        with tempfile.TemporaryDirectory() as tmp_dir:
            specs = ["text"] * 10 + ["scanned"] * 2
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "long_mixed.pdf", specs)
            result = convert_office_ocr_pdf(pdf_path, native_engine=native, ocr_engine=ocr)

        markdown = result.markdown or ""
        self.assertIn("native page 1", markdown)
        self.assertIn("ocr page 11", markdown)
        self.assertIn("ocr page 12", markdown)
        self.assertLess(markdown.index("native page 10"), markdown.index("ocr page 11"))

    def test_office_ocr_pure_text_pdf_does_not_run_ocr(self):
        native = _NativeEngine()
        ocr = _OcrEngine()
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_text_pdf(Path(tmp_dir) / "text.pdf")
            result = convert_office_ocr_pdf(pdf_path, native_engine=native, ocr_engine=ocr)

        self.assertEqual(result.engine, "docling-native")
        self.assertEqual(ocr.calls, [])
        self.assertTrue(result.has_recovered_text())

    def test_office_ocr_pure_scanned_pdf_uses_ocr(self):
        native = _NativeEngine()
        ocr = _OcrEngine()
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_scanned_pdf(Path(tmp_dir) / "scan.pdf")
            result = convert_office_ocr_pdf(pdf_path, native_engine=native, ocr_engine=ocr)

        self.assertEqual(result.engine, "apple-vision")
        self.assertEqual(len(ocr.calls), 1)
        self.assertIn("ocr", result.markdown or "")

    def test_office_ocr_warns_when_scanned_pages_cannot_be_read(self):
        native = _NativeEngine()
        ocr = _OcrEngine(fail_all=True)
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "mixed.pdf", ["text", "scanned"])
            result = convert_office_ocr_pdf(pdf_path, native_engine=native, ocr_engine=ocr)

        self.assertIn("native page 1", result.markdown or "")
        self.assertTrue(result.metadata.get("incomplete_pdf_coverage"))
        self.assertIn(2, result.metadata.get("uncovered_pages") or [])
        self.assertTrue(
            any("Page 2 needs OCR" in warning or "Pages 2" in warning for warning in result.warnings),
            result.warnings,
        )

    def test_pipeline_fills_mixed_pdf_when_native_engine_succeeds(self):
        native = _NativeEngine()
        ocr = _OcrEngine()
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "mixed.pdf", ["text", "scanned", "text"])
            with mock.patch("document_converter.pipeline.choose_engine", return_value=[native]):
                with mock.patch(
                    "document_converter.pipeline._ocr_engines_for_coverage",
                    return_value=[ocr],
                ):
                    result = convert_one(pdf_path, "auto", "none")

        markdown = result.markdown or ""
        self.assertTrue("native page 1" in markdown or "Page 1:" in markdown, markdown)
        self.assertIn("ocr page 2", markdown)
        self.assertTrue("native page 3" in markdown or "Page 3:" in markdown, markdown)
        first = markdown.index("native page 1") if "native page 1" in markdown else markdown.index("Page 1:")
        third = markdown.index("native page 3") if "native page 3" in markdown else markdown.index("Page 3:")
        self.assertLess(first, markdown.index("ocr page 2"))
        self.assertLess(markdown.index("ocr page 2"), third)

    def test_pipeline_warns_when_later_scanned_pages_stay_uncovered(self):
        native = _NativeEngine()
        with tempfile.TemporaryDirectory() as tmp_dir:
            specs = ["text"] * 10 + ["scanned"] * 2
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "long_mixed.pdf", specs)
            with mock.patch("document_converter.pipeline.choose_engine", return_value=[native]):
                with mock.patch(
                    "document_converter.pipeline._ocr_engines_for_coverage",
                    return_value=[],
                ):
                    result = convert_one(pdf_path, "docling-native", "none")

        self.assertTrue(result.has_recovered_text())
        self.assertEqual(result.metadata.get("uncovered_pages"), [11, 12])
        self.assertIn(uncovered_pages_warning([11, 12]), result.warnings)

    def test_pipeline_keeps_ocr_capable_whole_document_result(self):
        sentinel = ConversionResult(
            source=Path("mixed.pdf"),
            engine="docling",
            markdown="# Covered\n\nscanned page text",
            text="Covered scanned page text",
            json_text='{"ok": true}',
        )

        class _Docling(Engine):
            name = "docling"

            def can_handle(self, path: Path) -> bool:
                return True

            def convert(self, path: Path, image_mode: str) -> ConversionResult:
                return sentinel

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = _write_mixed_multipage_pdf(Path(tmp_dir) / "mixed.pdf", ["text", "scanned"])
            with mock.patch("document_converter.pipeline.choose_engine", return_value=[_Docling()]):
                result = convert_one(pdf_path, "auto", "none")

        self.assertIs(result, sentinel)
        self.assertEqual(result.json_text, '{"ok": true}')

    def test_fill_uncovered_pages_is_a_no_op_for_text_pdfs(self):
        native = ConversionResult(
            source=Path("text.pdf"),
            engine="docling-native",
            markdown="native text",
            text="native text",
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = write_text_pdf(Path(tmp_dir) / "text.pdf")
            filled = fill_uncovered_pdf_pages(pdf_path, native, ocr_engines=[_OcrEngine()])
        self.assertIs(filled, native)


if __name__ == "__main__":
    unittest.main()
