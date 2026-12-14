"""Tests for OCR failure recovery: isolation, bounded retries, finite fallback."""

from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path

from document_converter.engines.base import Engine
from document_converter.models import ConversionResult
from document_converter.pdf.ocr_recovery import (
    DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
    DEFAULT_MAX_OCR_RETRIES,
)
from document_converter.pdf.page_merger import merge_page_results
from document_converter.pdf.page_router import PageExtraction, _extract_ocr_page, route_pdf_pages
from document_converter.pipeline import convert_one
from test_page_analyzer import _write_mixed_multipage_pdf


class _FailingEngine(Engine):
    def __init__(self, name: str, message: str = "ocr failed") -> None:
        self.name = name
        self.message = message
        self.calls = 0

    def can_handle(self, path: Path) -> bool:
        return True

    def convert(self, path: Path, image_mode: str) -> ConversionResult:
        self.calls += 1
        raise RuntimeError(self.message)


class _FlakyThenOkEngine(Engine):
    def __init__(self, name: str, fail_times: int) -> None:
        self.name = name
        self.fail_times = fail_times
        self.calls = 0

    def can_handle(self, path: Path) -> bool:
        return True

    def convert(self, path: Path, image_mode: str) -> ConversionResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise RuntimeError(f"{self.name} transient")
        return ConversionResult(
            source=path,
            engine=self.name,
            text=f"{self.name} recovered",
            markdown=f"{self.name} recovered",
        )


class _CyclingEngines:
    """Infinite engine stream used to prove fallback cannot run forever."""

    def __init__(self, cutoff: int = 40) -> None:
        self.cutoff = cutoff
        self.yields = 0
        self.engines: list[_FailingEngine] = []

    def __iter__(self):
        while True:
            self.yields += 1
            if self.yields > self.cutoff:
                raise AssertionError("OCR fallback looped beyond the test cutoff")
            engine = _FailingEngine(f"cycle-{self.yields}", "cycle failed")
            self.engines.append(engine)
            yield engine


class TestOcrFailureRecovery(unittest.TestCase):
    def _mixed_pdf(self, tmp_dir: str) -> Path:
        return _write_mixed_multipage_pdf(
            Path(tmp_dir) / "ocr_recovery.pdf",
            ["text", "scanned", "scanned"],
        )

    def test_one_failing_page_does_not_stop_siblings_and_keeps_reason(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)

            def flaky_ocr(path: Path, page_number: int) -> PageExtraction:
                if page_number == 2:
                    raise RuntimeError("OCR engine crashed")
                return PageExtraction(
                    text=f"OCR ok {page_number}",
                    markdown=f"OCR ok {page_number}",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(pdf_path, ocr_handler=flaky_ocr)

            self.assertEqual([item.page_number for item in results], [1, 2, 3])
            self.assertIsNone(results[0].error)
            self.assertIn("Page 1:", results[0].text)

            failed = results[1]
            self.assertEqual(failed.page_number, 2)
            self.assertEqual(failed.route, "ocr")
            self.assertIsNotNone(failed.error)
            self.assertIn("OCR engine crashed", failed.error or "")
            self.assertTrue(any("2" in warning for warning in failed.warnings))

            self.assertIsNone(results[2].error)
            self.assertEqual(results[2].text, "OCR ok 3")

            merged = merge_page_results(results)
            self.assertTrue(
                any("2" in warning and "OCR engine crashed" in warning for warning in merged.warnings)
            )
            self.assertIn("Page 1:", merged.text)
            self.assertIn("OCR ok 3", merged.text)

    def test_transient_ocr_failure_is_retried_then_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)
            calls: list[int] = []

            def fail_once_then_ok(path: Path, page_number: int) -> PageExtraction:
                calls.append(page_number)
                if page_number == 2 and calls.count(2) == 1:
                    raise RuntimeError("transient OCR glitch")
                return PageExtraction(
                    text=f"OCR recovered {page_number}",
                    markdown=f"OCR recovered {page_number}",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(pdf_path, ocr_handler=fail_once_then_ok)

            self.assertEqual(calls.count(2), 2)
            self.assertEqual(calls.count(3), 1)
            self.assertIsNone(results[1].error)
            self.assertEqual(results[1].text, "OCR recovered 2")
            self.assertEqual(results[2].text, "OCR recovered 3")
            self.assertTrue(any("retry" in warning.lower() for warning in results[1].warnings))

    def test_retries_stop_at_configured_max_and_siblings_still_succeed(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)
            calls: list[int] = []
            max_ocr_retries = 1

            def always_fail_page_2(path: Path, page_number: int) -> PageExtraction:
                calls.append(page_number)
                if page_number == 2:
                    raise RuntimeError("OCR still failing")
                return PageExtraction(
                    text=f"OCR ok {page_number}",
                    markdown=f"OCR ok {page_number}",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(
                pdf_path,
                ocr_handler=always_fail_page_2,
                max_ocr_retries=max_ocr_retries,
            )

            self.assertEqual(calls.count(2), max_ocr_retries + 1)
            self.assertEqual(calls.count(3), 1)
            self.assertIsNotNone(results[1].error)
            self.assertIn("OCR still failing", results[1].error or "")
            self.assertIsNone(results[2].error)
            self.assertEqual(results[2].text, "OCR ok 3")

            merged = merge_page_results(results)
            self.assertTrue(
                any("2" in warning and "OCR still failing" in warning for warning in merged.warnings)
            )
            self.assertIn("OCR ok 3", merged.text)

    def test_default_retry_budget_is_bounded_after_exhaustion(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)
            calls: list[int] = []

            def always_fail(path: Path, page_number: int) -> PageExtraction:
                calls.append(page_number)
                if page_number == 2:
                    raise RuntimeError("persistent OCR failure")
                return PageExtraction(
                    text=f"OCR ok {page_number}",
                    markdown=f"OCR ok {page_number}",
                    engine="fake-ocr",
                )

            results = route_pdf_pages(pdf_path, ocr_handler=always_fail)

            self.assertGreater(calls.count(2), 1)
            self.assertLessEqual(calls.count(2), 8)
            self.assertEqual(calls.count(3), 1)
            self.assertIn("persistent OCR failure", results[1].error or "")
            self.assertEqual(results[2].text, "OCR ok 3")

    def test_cycling_fallback_engines_are_cut_off_without_hanging(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)
            cycling = _CyclingEngines(cutoff=40)

            results = route_pdf_pages(pdf_path, ocr_engines=cycling)

            ocr_pages = 2
            # The fallback iterator may consume one extra item after the attempt cap.
            max_yields = ocr_pages * (DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS + 1)
            max_calls = (
                ocr_pages
                * DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS
                * (1 + DEFAULT_MAX_OCR_RETRIES)
            )
            self.assertGreater(cycling.yields, 0)
            self.assertLessEqual(cycling.yields, max_yields)
            self.assertLessEqual(sum(engine.calls for engine in cycling.engines), max_calls)
            failed = [item for item in results if item.route == "ocr"]
            self.assertTrue(failed)
            self.assertTrue(all(item.error for item in failed))
            self.assertIsNone(results[0].error)

    def test_duplicate_fallback_engines_are_not_revisited(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)
            first = _FailingEngine("engine-a", "a failed")
            second = _FailingEngine("engine-b", "b failed")

            with self.assertRaises(RuntimeError) as caught:
                _extract_ocr_page(
                    pdf_path,
                    2,
                    engines=[first, second, first],
                    max_ocr_retries=0,
                )

            self.assertIn("a failed", str(caught.exception))
            self.assertIn("b failed", str(caught.exception))
            self.assertEqual(first.calls, 1)
            self.assertEqual(second.calls, 1)

    def test_engine_that_fails_then_succeeds_is_retried_within_budget(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._mixed_pdf(tmp_dir)
            engine = _FlakyThenOkEngine("flaky-ocr", fail_times=1)

            extracted = _extract_ocr_page(pdf_path, 2, engines=[engine], max_ocr_retries=2)

            self.assertEqual(engine.calls, 2)
            self.assertEqual(extracted.engine, "flaky-ocr")
            self.assertEqual(extracted.text, "flaky-ocr recovered")

    def test_route_pdf_pages_keeps_existing_keyword_api(self):
        signature = inspect.signature(route_pdf_pages)
        for name in ("profiles", "native_handler", "ocr_handler", "ocr_engines"):
            self.assertIn(name, signature.parameters)
            self.assertEqual(signature.parameters[name].kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIn("max_ocr_retries", signature.parameters)
        self.assertEqual(
            signature.parameters["max_ocr_retries"].kind,
            inspect.Parameter.KEYWORD_ONLY,
        )

    def test_convert_one_remains_whole_document_and_compatible(self):
        signature = inspect.signature(convert_one)
        self.assertEqual(list(signature.parameters), ["path", "engine_name", "image_mode"])
        # Failure-only page recovery is covered in test_convert_one_page_recovery.py.
        # Successful convert_one must still return the whole-document engine result.


if __name__ == "__main__":
    unittest.main()
