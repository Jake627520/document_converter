"""P1: coverage summaries, full-page inspect, workbench lifecycle, bounds, timeouts."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from document_converter.coverage import format_coverage_lines, summarize_conversion
from document_converter.detector import inspect_pdf, _inspect_builtin
from document_converter.engines.base import EngineError
from document_converter.engines.docling_engine import DoclingEngine
from document_converter.limits import ResourceLimitError, check_input_bounds
from document_converter.models import ConversionResult
from pdf_samples import write_text_pdf
from test_page_analyzer import _write_mixed_multipage_pdf

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CLI_ENV = {"NO_COLOR": "1", "TERM": "dumb", "FORCE_COLOR": "0"}


def plain_cli_output(text: str) -> str:
    return _ANSI_ESCAPE.sub("", text or "")


try:
    from typer.testing import CliRunner
    from document_converter.cli import app

    HAS_TYPER = True
except ImportError:
    HAS_TYPER = False

try:
    from fastapi.testclient import TestClient
    from document_converter import web_app

    HAS_WEB = True
except ImportError:
    TestClient = None
    web_app = None
    HAS_WEB = False


class CoverageSummaryTests(unittest.TestCase):
    def test_summary_keeps_metrics_separate_and_has_no_accuracy_percentage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_text_pdf(Path(tmp) / "sample.pdf")
            result = ConversionResult(
                source=path,
                engine="text_direct",
                markdown="hello",
                text="hello",
                warnings=["check the output"],
            )
            summary = summarize_conversion(path, result)
        self.assertIn("total_pages", summary)
        self.assertIn("pages_with_text_coverage", summary)
        self.assertIn("ocr_pages", summary)
        self.assertIn("empty_or_uncovered_pages", summary)
        self.assertIn("warnings", summary)
        blob = json.dumps(summary).lower()
        self.assertNotIn("accuracy", blob)
        self.assertNotIn("%", "".join(format_coverage_lines(summary)))

    def test_mixed_pdf_inspect_detects_later_scanned_pages(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_mixed_multipage_pdf(Path(tmp) / "mixed.pdf", ["text"] * 10 + ["scanned"] * 2)
            profile = inspect_pdf(path)
        self.assertEqual(profile.page_count, 12)
        self.assertEqual(profile.classification, "hybrid")
        self.assertEqual(profile.details.get("ocr_pages"), [11, 12])
        self.assertEqual(profile.details.get("sampled_pages"), 12)

    def test_builtin_inspect_does_not_require_path_read_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = write_text_pdf(Path(tmp) / "sample.pdf")
            with patch.object(Path, "read_bytes", side_effect=AssertionError("read_bytes")):
                profile = _inspect_builtin(path, 10)
        self.assertEqual(profile.classification, "text_based")
        self.assertGreater(profile.total_chars, 0)


@unittest.skipUnless(HAS_TYPER, "typer not installed")
class CliP1Tests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner(env=_CLI_ENV)

    def test_convert_prints_coverage_summary_without_accuracy(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# Title\n\nBody\n", encoding="utf-8")
            result = self.runner.invoke(
                app,
                ["convert", str(source), "--engine", "text_direct", "-o", str(Path(tmp) / "out")],
            )
        output = plain_cli_output(result.output)
        self.assertEqual(result.exit_code, 0, output)
        self.assertIn("coverage:", output)
        self.assertIn("pages", output)
        self.assertNotIn("accuracy", output.lower())

    def test_convert_json_report_is_structured(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# Title\n", encoding="utf-8")
            result = self.runner.invoke(
                app,
                [
                    "convert",
                    str(source),
                    "--engine",
                    "text_direct",
                    "--report",
                    "json",
                    "-o",
                    str(Path(tmp) / "out"),
                ],
            )
        output = plain_cli_output(result.output)
        self.assertEqual(result.exit_code, 0, output)
        self.assertIn('"total_pages"', output)
        self.assertIn('"pages_with_text_coverage"', output)
        self.assertNotIn("accuracy", output.lower())

    def test_inspect_help_and_full_page_mixed_pdf(self):
        help_result = self.runner.invoke(app, ["inspect", "--help"])
        help_output = plain_cli_output(help_result.output)
        self.assertEqual(help_result.exit_code, 0, help_output)
        self.assertIn("--max-pages", help_output)
        with tempfile.TemporaryDirectory() as tmp:
            path = _write_mixed_multipage_pdf(Path(tmp) / "mixed.pdf", ["text"] * 10 + ["scanned"])
            result = self.runner.invoke(app, ["inspect", str(path)])
        output = plain_cli_output(result.output)
        self.assertEqual(result.exit_code, 0, output)
        self.assertIn("hybrid", output)

    def test_max_pages_rejects_huge_pdf_without_breaking_small_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            small = write_text_pdf(Path(tmp) / "small.pdf")
            ok = self.runner.invoke(app, ["inspect", str(small), "--max-pages", "5"])
            self.assertEqual(ok.exit_code, 0, plain_cli_output(ok.output))
            mixed = _write_mixed_multipage_pdf(Path(tmp) / "many.pdf", ["text"] * 3)
            blocked = self.runner.invoke(app, ["inspect", str(mixed), "--max-pages", "2"])
        output = plain_cli_output(blocked.output)
        self.assertIn("ERROR", output)
        self.assertIn("page", output.lower())

    def test_convert_help_lists_timeout_and_bounds(self):
        result = self.runner.invoke(app, ["convert", "--help"])
        output = plain_cli_output(result.output)
        self.assertEqual(result.exit_code, 0, output)
        self.assertIn("--timeout", output)
        self.assertIn("--max-pages", output)
        self.assertIn("--max-file-size-mb", output)
        self.assertIn("--report", output)


class EngineGuardAndTimeoutTests(unittest.TestCase):
    def test_docling_can_handle_rejects_unsupported_suffix(self):
        engine = DoclingEngine()
        self.assertTrue(engine.can_handle(Path("paper.pdf")))
        self.assertTrue(engine.can_handle(Path("notes.md")))
        self.assertFalse(engine.can_handle(Path("payload.exe")))

    def test_watchdog_times_out_a_hung_in_process_call(self):
        from document_converter.conversion_control import conversion_scope
        from document_converter.engine_watchdog import run_with_timeout

        def hang():
            time.sleep(2)
            return "done"

        with conversion_scope(timeout_seconds=0.2):
            with self.assertRaisesRegex(EngineError, "timed out"):
                run_with_timeout(hang, label="docling", timeout_seconds=0.2)

    def test_version_matches_package_metadata(self):
        import document_converter

        self.assertEqual(document_converter.__version__, "0.2.0")

    def test_file_size_bound_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.md"
            path.write_text("hello", encoding="utf-8")
            check_input_bounds(path, max_pages=10, max_file_size_mb=1)
            with self.assertRaises(ResourceLimitError):
                check_input_bounds(path, max_pages=10, max_file_size_mb=0.000001)


@unittest.skipUnless(HAS_WEB, "install the optional web extra to run web tests")
class WorkbenchP1Tests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(web_app.app, headers={"host": "127.0.0.1"})

    def test_health_stays_available(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(response.json()["max_active_requests"], 2)

    def test_convert_runs_off_the_event_loop_and_returns_coverage(self):
        seen = {}

        def slow_convert(path, engine_name, image_mode, cancel_event=None):
            seen["thread"] = True
            time.sleep(0.05)
            return ConversionResult(
                source=path,
                engine="text_direct",
                markdown="hello\n",
                text="hello\n",
                metadata={
                    "coverage_summary": {
                        "source": "notes.md",
                        "engine": "text_direct",
                        "total_pages": 1,
                        "pages_with_text_coverage": 1,
                        "ocr_pages": 0,
                        "empty_or_uncovered_pages": [],
                        "warnings": [],
                        "quality": None,
                    }
                },
            )

        with patch.object(web_app, "convert_one", side_effect=slow_convert):
            convert = self.client.post(
                "/convert",
                data={"target": "md"},
                files={"files": ("notes.md", b"hello", "text/markdown")},
            )
            health = self.client.get("/health")
        self.assertEqual(convert.status_code, 200)
        self.assertEqual(health.status_code, 200)
        self.assertIn("x-conversion-coverage", convert.headers)
        self.assertTrue(seen.get("thread"))

    def test_cancel_endpoint_sets_job_event(self):
        event = web_app._register_job("job-1")
        response = self.client.post("/cancel", data={"job_id": "job-1"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["cancelled"])
        self.assertTrue(event.is_set())
        web_app._drop_job("job-1")

    def test_quit_is_local_post_and_page_explains_lifecycle(self):
        called = {"n": 0}
        web_app.set_shutdown_callback(lambda: called.__setitem__("n", called["n"] + 1))
        try:
            denied = self.client.post("/quit", headers={"host": "evil.example"})
            self.assertEqual(denied.status_code, 400)
            cross = self.client.post(
                "/quit",
                headers={"sec-fetch-site": "cross-site", "origin": "https://attacker.example"},
            )
            self.assertEqual(cross.status_code, 403)
            ok = self.client.post("/quit")
            self.assertEqual(ok.status_code, 200)
            self.assertEqual(called["n"], 1)
        finally:
            web_app.set_shutdown_callback(None)
        page = self.client.get("/?lang=en").text
        self.assertIn("Quit local server", page)
        self.assertIn("Closing this tab does not stop the local server", page)
        self.assertIn("/cancel", page)
        self.assertIn("coverage_heading", page)

    def test_cancel_and_quit_keep_origin_checks(self):
        response = self.client.post(
            "/cancel",
            data={"job_id": "missing"},
            headers={"origin": "https://attacker.example"},
        )
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
