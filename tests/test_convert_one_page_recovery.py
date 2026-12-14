"""convert_one uses page recovery only after a whole-document PDF failure."""

from __future__ import annotations

import inspect
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from document_converter.engines.base import Engine, EngineError
from document_converter.models import ConversionResult
from document_converter.pdf.ocr_recovery import (
    DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
    DEFAULT_MAX_OCR_RETRIES,
)
from document_converter.pipeline import convert_one
from pdf_samples import write_corrupt_pdf, write_empty_pdf
from test_page_analyzer import _write_mixed_multipage_pdf


def _pdf_page_count(path: Path) -> int:
    try:
        import pypdf

        return len(pypdf.PdfReader(str(path)).pages)
    except Exception:
        return 0


def _page_label(path: Path) -> str:
    try:
        import pypdf

        text = pypdf.PdfReader(str(path)).pages[0].extract_text() or ""
    except Exception:
        return path.name
    return text.strip() or path.name


class _RecordingEngine(Engine):
    def __init__(
        self,
        name: str,
        *,
        fail_whole_document: bool = True,
        fail_pages: set[int] | None = None,
        fail_times_by_page: dict[int, int] | None = None,
        html: bool = False,
        json_text: str | None = None,
        message: str = "engine failed",
    ) -> None:
        self.name = name
        self.fail_whole_document = fail_whole_document
        self.fail_pages = fail_pages or set()
        self.fail_times_by_page = dict(fail_times_by_page or {})
        self.html = html
        self.json_text = json_text
        self.message = message
        self.calls: list[tuple[Path, str, int, int]] = []
        self.image_modes: list[str] = []
        self._page_attempts: dict[int, int] = {}

    def can_handle(self, path: Path) -> bool:
        return path.suffix.lower() == ".pdf"

    def convert(self, path: Path, image_mode: str) -> ConversionResult:
        pages = _pdf_page_count(path)
        page_number = 0
        if pages == 1:
            label = _page_label(path)
            for candidate in range(1, 20):
                if f"Page {candidate}:" in label:
                    page_number = candidate
                    break
            if page_number == 0:
                page_number = pages
        self.calls.append((path, image_mode, pages, page_number))
        self.image_modes.append(image_mode)
        if pages != 1:
            if self.fail_whole_document:
                raise RuntimeError(f"{self.name} whole-document: {self.message}")
            return ConversionResult(
                source=path,
                engine=self.name,
                markdown="whole document ok",
                text="whole document ok",
                html="<p>whole document ok</p>" if self.html else None,
                json_text=self.json_text,
            )

        self._page_attempts[page_number] = self._page_attempts.get(page_number, 0) + 1
        remaining_flakes = self.fail_times_by_page.get(page_number, 0)
        if self._page_attempts[page_number] <= remaining_flakes:
            raise RuntimeError(f"{self.name} page {page_number} transient")
        if page_number in self.fail_pages:
            raise RuntimeError(f"{self.name} page {page_number} failed: {self.message}")

        markdown = f"{self.name} recovered page {page_number}"
        return ConversionResult(
            source=path,
            engine=self.name,
            markdown=markdown,
            text=markdown,
            html=f"<p>{markdown}</p>" if self.html else None,
            json_text=self.json_text,
        )


class _CyclingEngines:
    """Infinite engine stream used to prove per-page fallback cannot loop."""

    def __init__(self, cutoff: int = 40) -> None:
        self.cutoff = cutoff
        self.yields = 0
        self.engines: list[_RecordingEngine] = []

    def __iter__(self):
        while True:
            self.yields += 1
            if self.yields > self.cutoff:
                raise AssertionError("convert_one page fallback looped beyond the test cutoff")
            engine = _RecordingEngine(
                f"cycle-{self.yields}",
                fail_whole_document=False,
                fail_pages=set(range(1, 20)),
                message="cycle failed",
            )
            self.engines.append(engine)
            yield engine


class TestConvertOnePageRecovery(unittest.TestCase):
    def _three_page_pdf(self, tmp_dir: str) -> Path:
        return _write_mixed_multipage_pdf(
            Path(tmp_dir) / "recovery.pdf",
            ["text", "text", "text"],
        )

    def test_convert_one_public_signature_stays_three_parameters(self):
        signature = inspect.signature(convert_one)
        self.assertEqual(list(signature.parameters), ["path", "engine_name", "image_mode"])

    def test_successful_whole_document_result_is_returned_untouched(self):
        sentinel = ConversionResult(
            source=Path("ok.pdf"),
            engine="fake-ok",
            markdown="# Title\n\nL1\nL2\nR1\nR2\n\n| a | b |\n| --- | --- |\n| 1 | 2 |",
            text="Title\nL1\nL2\nR1\nR2",
            html="<h1>Title</h1>",
            json_text='{"ok": true}',
        )

        class _Ok(Engine):
            name = "fake-ok"

            def can_handle(self, path: Path) -> bool:
                return True

            def convert(self, path: Path, image_mode: str) -> ConversionResult:
                return sentinel

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            split_calls: list[tuple] = []

            def _forbid_split(*args, **kwargs):
                split_calls.append((args, kwargs))
                raise AssertionError("successful convert_one must not split PDF pages")

            with mock.patch("document_converter.pipeline.choose_engine", return_value=[_Ok()]):
                with mock.patch(
                    "document_converter.pdf.page_router._write_single_page_pdf",
                    side_effect=_forbid_split,
                ):
                    result = convert_one(pdf_path, "auto", "embedded")

            self.assertIs(result, sentinel)
            self.assertEqual(result.markdown, sentinel.markdown)
            self.assertEqual(result.html, sentinel.html)
            self.assertEqual(result.json_text, sentinel.json_text)
            self.assertEqual(split_calls, [])

    def test_one_failed_page_does_not_block_siblings(self):
        engine = _RecordingEngine(
            "page-engine",
            fail_pages={2},
            html=True,
            json_text='{"page": 1}',
            message="ocr exploded",
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch(
                "document_converter.pipeline.choose_engine",
                return_value=[engine],
            ):
                result = convert_one(pdf_path, "auto", "referenced")

        self.assertTrue(result.has_recovered_text())
        self.assertIn("recovered page 1", result.markdown or "")
        self.assertIn("recovered page 3", result.markdown or "")
        self.assertNotIn("recovered page 2", result.markdown or "")
        page1 = (result.markdown or "").index("recovered page 1")
        page3 = (result.markdown or "").index("recovered page 3")
        self.assertLess(page1, page3)
        self.assertTrue(
            any("page 2" in warning and "ocr exploded" in warning for warning in result.warnings),
            result.warnings,
        )
        self.assertIsNotNone(result.html)
        self.assertIn("<p>page-engine recovered page 1</p>", result.html or "")
        self.assertIn("<p>page-engine recovered page 3</p>", result.html or "")
        self.assertNotIn("recovered page 2", result.html or "")
        self.assertIsNone(result.json_text)
        self.assertEqual(set(engine.image_modes), {"referenced"})
        self.assertTrue(any(pages == 1 for _path, _mode, pages, _page in engine.calls))

    def test_page_retries_are_bounded_and_can_succeed(self):
        engine = _RecordingEngine(
            "flaky-page",
            fail_times_by_page={2: 1},
            message="transient",
        )
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch(
                "document_converter.pipeline.choose_engine",
                return_value=[engine],
            ):
                result = convert_one(pdf_path, "auto", "none")

        page2_calls = [call for call in engine.calls if call[3] == 2]
        self.assertEqual(len(page2_calls), 2)
        self.assertIn("recovered page 2", result.markdown or "")

        always_fail = _RecordingEngine("always-fail", fail_pages={1, 2, 3}, message="still failing")
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch(
                "document_converter.pipeline.choose_engine",
                return_value=[always_fail],
            ):
                with self.assertRaises(EngineError) as caught:
                    convert_one(pdf_path, "auto", "none")

        self.assertIn("All engines failed", str(caught.exception))
        per_page_calls = [call for call in always_fail.calls if call[2] == 1]
        self.assertGreater(len(per_page_calls), 3)
        self.assertLessEqual(
            len(per_page_calls),
            3 * (1 + DEFAULT_MAX_OCR_RETRIES) * DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
        )

    def test_fallback_cannot_loop_on_cycling_or_duplicate_engines(self):
        whole = _RecordingEngine("whole-fail", message="whole failed")
        cycling = _CyclingEngines(cutoff=40)

        def choose(name, path, profile=None):
            if _pdf_page_count(path) != 1:
                return [whole]
            return cycling

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch("document_converter.pipeline.choose_engine", side_effect=choose):
                with self.assertRaises(EngineError) as caught:
                    convert_one(pdf_path, "auto", "none")

        self.assertIn("All engines failed", str(caught.exception))
        self.assertGreater(cycling.yields, 0)
        max_yields = 3 * (DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS + 1)
        max_calls = 3 * DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS * (1 + DEFAULT_MAX_OCR_RETRIES)
        self.assertLessEqual(cycling.yields, max_yields)
        self.assertLessEqual(sum(len(engine.calls) for engine in cycling.engines), max_calls)

        first = _RecordingEngine("dup-engine", fail_pages={1, 2, 3}, message="dup failed")
        second = _RecordingEngine("other-engine", fail_pages={1, 2, 3}, message="other failed")
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)

            def choose_dups(name, path, profile=None):
                if _pdf_page_count(path) != 1:
                    return [_RecordingEngine("whole-fail", message="whole failed")]
                return [first, second, first]

            with mock.patch("document_converter.pipeline.choose_engine", side_effect=choose_dups):
                with self.assertRaises(EngineError):
                    convert_one(pdf_path, "auto", "none")

        per_page_first = [call for call in first.calls if call[2] == 1]
        per_page_second = [call for call in second.calls if call[2] == 1]
        self.assertEqual(len(per_page_first), 3 * (1 + DEFAULT_MAX_OCR_RETRIES))
        self.assertEqual(len(per_page_second), 3 * (1 + DEFAULT_MAX_OCR_RETRIES))

    def test_all_pages_failing_reraises_original_whole_document_error(self):
        engine = _RecordingEngine("dead", fail_pages={1, 2, 3}, message="page dead")
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch(
                "document_converter.pipeline.choose_engine",
                return_value=[engine],
            ):
                with self.assertRaises(EngineError) as caught:
                    convert_one(pdf_path, "auto", "none")

        message = str(caught.exception)
        self.assertIn("All engines failed", message)
        self.assertIn("dead whole-document: page dead", message)

    def test_non_pdf_success_and_failure_do_not_enter_page_recovery(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            md_path = Path(tmp_dir) / "notes.md"
            md_path.write_text("# Hello\n\nRecovered markdown.\n", encoding="utf-8")
            result = convert_one(md_path, "auto", "none")
            self.assertEqual(result.engine, "text_direct")
            self.assertIn("# Hello", result.markdown or "")

            bad = Path(tmp_dir) / "bad.txt"
            bad.write_bytes(b"\xff\xfe\x00\x01")
            recovery_calls: list[str] = []

            def _forbid_recovery(*args, **kwargs):
                recovery_calls.append("called")
                raise AssertionError("non-PDF failure must not enter PDF page recovery")

            with mock.patch(
                "document_converter.pipeline.recover_failed_pdf_via_pages",
                side_effect=_forbid_recovery,
                create=True,
            ):
                with self.assertRaises(EngineError) as caught:
                    convert_one(bad, "auto", "none")

            self.assertIn("UTF-8", str(caught.exception))
            self.assertEqual(recovery_calls, [])

    def test_forced_engine_name_is_used_on_the_per_page_path(self):
        seen: list[tuple[str, int]] = []
        engine = _RecordingEngine("forced-engine", fail_pages={2}, message="page boom")

        def choose(name, path, profile=None):
            seen.append((name, _pdf_page_count(path)))
            return [engine]

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch("document_converter.pipeline.choose_engine", side_effect=choose):
                result = convert_one(pdf_path, "docling-native", "none")

        self.assertTrue(result.has_recovered_text())
        self.assertIn("recovered page 1", result.markdown or "")
        self.assertTrue(seen)
        self.assertTrue(all(name == "docling-native" for name, _pages in seen))
        self.assertTrue(any(pages == 1 for _name, pages in seen))

    def test_page_recovery_does_not_reenter_outer_convert_one(self):
        engine = _RecordingEngine("guard-engine", fail_pages={2}, message="page boom")
        convert_calls = {"count": 0}
        real_convert = convert_one

        def wrapped_convert(path, engine_name, image_mode):
            convert_calls["count"] += 1
            if convert_calls["count"] > 1:
                raise AssertionError("page recovery re-entered convert_one")
            return real_convert(path, engine_name, image_mode)

        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch("document_converter.pipeline.choose_engine", return_value=[engine]):
                with mock.patch("document_converter.pipeline.convert_one", side_effect=wrapped_convert):
                    result = wrapped_convert(pdf_path, "auto", "none")

        self.assertEqual(convert_calls["count"], 1)
        self.assertTrue(result.has_recovered_text())
        self.assertTrue(any(pages == 1 for _path, _mode, pages, _page in engine.calls))

    def test_unsplittable_or_empty_pdf_reraises_original_engine_error(self):
        engine = _RecordingEngine("whole-only", message="cannot read pdf")
        with tempfile.TemporaryDirectory() as tmp_dir:
            corrupt = write_corrupt_pdf(Path(tmp_dir) / "corrupt.pdf")
            empty = write_empty_pdf(Path(tmp_dir) / "empty.pdf")
            with mock.patch(
                "document_converter.pipeline.choose_engine",
                return_value=[engine],
            ):
                with self.assertRaises(EngineError) as corrupt_caught:
                    convert_one(corrupt, "auto", "none")
                with self.assertRaises(EngineError) as empty_caught:
                    convert_one(empty, "auto", "none")

        self.assertIn("All engines failed", str(corrupt_caught.exception))
        self.assertIn("cannot read pdf", str(corrupt_caught.exception))
        self.assertIn("All engines failed", str(empty_caught.exception))
        self.assertIn("cannot read pdf", str(empty_caught.exception))

    def test_failed_recovery_does_not_use_native_page_router(self):
        engine = _RecordingEngine("page-engine", fail_pages={2}, message="ocr exploded")
        with tempfile.TemporaryDirectory() as tmp_dir:
            pdf_path = self._three_page_pdf(tmp_dir)
            with mock.patch(
                "document_converter.pipeline.choose_engine",
                return_value=[engine],
            ):
                with mock.patch(
                    "document_converter.pdf.page_router.route_pdf_pages",
                    side_effect=AssertionError("must not route via native page router"),
                ):
                    result = convert_one(pdf_path, "auto", "none")

        self.assertTrue(result.has_recovered_text())
        self.assertIn("recovered page 1", result.markdown or "")


if __name__ == "__main__":
    unittest.main()
