"""P2: subprocess isolation, speed/fidelity modes, frontmatter, and stdio MCP."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from document_converter.conversion_control import conversion_scope
from document_converter.engines.base import EngineError
from document_converter.engines.docling_engine import DoclingEngine
from document_converter.frontmatter import conversion_frontmatter, prepend_frontmatter, yaml_scalar
from document_converter.models import ConversionResult
from document_converter.pipeline import choose_engine
from document_converter.writer import write_result
from pdf_samples import write_text_pdf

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


def _hang_command(pid_path: Path) -> list[str]:
    script = (
        "import os, time, pathlib; "
        f"pathlib.Path({str(pid_path)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
        "time.sleep(30)"
    )
    return [sys.executable, "-c", script]


def _pid_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class SubprocessIsolationTests(unittest.TestCase):
    def test_timeout_kills_the_worker_process(self):
        from document_converter.engine_isolation import run_isolated_conversion

        with tempfile.TemporaryDirectory() as tmp:
            pid_path = Path(tmp) / "worker.pid"
            with conversion_scope(timeout_seconds=0.4):
                with self.assertRaisesRegex(EngineError, "timed out"):
                    run_isolated_conversion(
                        "docling",
                        Path(tmp) / "missing.pdf",
                        "none",
                        timeout_seconds=0.4,
                        command=_hang_command(pid_path),
                    )
            deadline = time.time() + 2
            pid = None
            while time.time() < deadline:
                if pid_path.is_file():
                    pid = int(pid_path.read_text(encoding="utf-8"))
                    break
                time.sleep(0.05)
            self.assertIsNotNone(pid)
            self.assertFalse(_pid_is_running(pid))

    def test_cancel_kills_the_worker_process(self):
        from document_converter.engine_isolation import run_isolated_conversion

        event = threading.Event()
        with tempfile.TemporaryDirectory() as tmp:
            pid_path = Path(tmp) / "worker.pid"

            def cancel_later():
                deadline = time.time() + 2
                while time.time() < deadline and not pid_path.is_file():
                    time.sleep(0.05)
                event.set()

            thread = threading.Thread(target=cancel_later)
            thread.start()
            with conversion_scope(cancel_event=event, timeout_seconds=5):
                with self.assertRaisesRegex(EngineError, "cancelled"):
                    run_isolated_conversion(
                        "docling",
                        Path(tmp) / "missing.pdf",
                        "none",
                        timeout_seconds=5,
                        command=_hang_command(pid_path),
                    )
            thread.join(timeout=2)
            pid = int(pid_path.read_text(encoding="utf-8"))
            self.assertFalse(_pid_is_running(pid))

    def test_frozen_apps_fall_back_to_the_thread_runner(self):
        from document_converter.engine_watchdog import convert_with_watchdog

        engine = DoclingEngine()
        seen = {"convert": 0}

        def fake_convert(path, image_mode):
            seen["convert"] += 1
            return ConversionResult(source=path, engine="docling", markdown="ok", text="ok")

        with patch("document_converter.engine_isolation.is_frozen_app", return_value=True), patch.object(
            engine, "convert", side_effect=fake_convert
        ), patch("document_converter.engine_isolation.subprocess.Popen") as popen:
            result = convert_with_watchdog(engine, Path("notes.md"), "none")
        self.assertEqual(result.markdown, "ok")
        self.assertEqual(seen["convert"], 1)
        popen.assert_not_called()

    def test_unfrozen_real_docling_engine_is_isolated(self):
        from document_converter.engine_isolation import should_isolate

        engine = DoclingEngine()
        with patch("document_converter.engine_isolation.is_frozen_app", return_value=False), patch.dict(
            os.environ, {"DOCUMENT_CONVERTER_ISOLATE_ENGINES": "1"}
        ):
            self.assertTrue(should_isolate(engine))
        with patch("document_converter.engine_isolation.is_frozen_app", return_value=True):
            self.assertFalse(should_isolate(engine))

    def test_worker_roundtrip_reports_missing_docling_or_converts(self):
        from document_converter.engine_isolation import run_isolated_conversion

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# Title\n", encoding="utf-8")
            try:
                result = run_isolated_conversion("docling", source, "none", timeout_seconds=30)
            except EngineError as exc:
                self.assertTrue(str(exc))
            else:
                self.assertEqual(result.engine, "docling")
                self.assertTrue(result.markdown)


class ModeRoutingTests(unittest.TestCase):
    def test_balanced_auto_pdf_chain_is_unchanged(self):
        from document_converter.detector import PdfProfile

        profile = PdfProfile(path=Path("sample.pdf"), has_text_layer=True, is_scanned=False)
        names = [engine.name for engine in choose_engine("auto", Path("sample.pdf"), profile=profile)]
        self.assertEqual(names[0], "docling")
        self.assertEqual(names[-1], "docling-native")

    def test_fast_prefers_native_pdf_and_office_readers(self):
        from document_converter.detector import PdfProfile

        profile = PdfProfile(path=Path("sample.pdf"), has_text_layer=True, is_scanned=False)
        pdf = [engine.name for engine in choose_engine("auto", Path("sample.pdf"), profile=profile, mode="fast")]
        self.assertEqual(pdf[0], "docling-native")
        self.assertNotIn("marker", pdf)
        office = [engine.name for engine in choose_engine("auto", Path("report.docx"), mode="fast")]
        self.assertEqual(office[0], "docling-office")

    def test_high_fidelity_prefers_marker_and_mineru_for_pdf(self):
        from document_converter.detector import PdfProfile

        profile = PdfProfile(path=Path("sample.pdf"), has_text_layer=True, is_scanned=False)
        names = [
            engine.name
            for engine in choose_engine("auto", Path("sample.pdf"), profile=profile, mode="high-fidelity")
        ]
        self.assertEqual(names[:3], ["marker", "mineru", "docling"])

    def test_explicit_engine_overrides_mode(self):
        names = [engine.name for engine in choose_engine("docling-native", Path("sample.pdf"), mode="high-fidelity")]
        self.assertEqual(names, ["docling-native"])

    def test_fast_scanned_pdf_uses_minimal_ocr_fallback(self):
        from document_converter.detector import PdfProfile

        profile = PdfProfile(path=Path("scanned.pdf"), has_text_layer=False, is_scanned=True)
        names = [engine.name for engine in choose_engine("auto", Path("scanned.pdf"), profile=profile, mode="fast")]
        self.assertEqual(names[0], "apple-vision")
        self.assertNotIn("marker", names)
        self.assertNotIn("mineru", names)


class FrontmatterAndObsidianTests(unittest.TestCase):
    def test_yaml_escaping_quotes_special_filenames(self):
        self.assertEqual(yaml_scalar("plain"), "plain")
        rendered = yaml_scalar('report: "final".pdf')
        self.assertTrue(rendered.startswith('"'))
        self.assertIn('\\"', rendered)
        data = conversion_frontmatter(
            source_name='weird: name.pdf',
            mode="balanced",
            engine="text_direct",
            coverage={
                "total_pages": 1,
                "pages_with_text_coverage": 1,
                "ocr_pages": 0,
                "empty_or_uncovered_pages": [],
            },
            warnings=["check: this"],
        )
        markdown = prepend_frontmatter("# Title\n", data)
        self.assertTrue(markdown.startswith("---\n"))
        self.assertIn("source:", markdown)
        self.assertNotIn("accuracy", markdown.lower())
        self.assertIn("total_pages:", markdown)
        self.assertIn("pages_with_text_coverage:", markdown)

    def test_obsidian_frontmatter_and_deterministic_assets_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "note.md"
            source.write_text("# Note\n", encoding="utf-8")
            result = ConversionResult(
                source=source,
                engine="text_direct",
                markdown="![pic](assets/pic.png)\n",
                text="pic\n",
                assets={"assets/pic.png": b"png-bytes"},
                warnings=["keep me"],
                metadata={
                    "coverage_summary": {
                        "source": "note.md",
                        "engine": "text_direct",
                        "total_pages": 1,
                        "pages_with_text_coverage": 1,
                        "ocr_pages": 0,
                        "empty_or_uncovered_pages": [],
                        "warnings": ["keep me"],
                    }
                },
            )
            write_result(
                result,
                root / "out",
                ["md"],
                image_mode="referenced",
                frontmatter=True,
                obsidian=True,
                mode="fast",
            )
            written = (root / "out" / "note.md").read_text(encoding="utf-8")
            self.assertTrue(written.startswith("---\n"))
            self.assertIn("mode: fast", written)
            self.assertIn("assets_dir: note_assets", written)
            self.assertTrue((root / "out" / "note_assets" / "assets" / "pic.png").is_file())
            self.assertIn("note_assets/assets/pic.png", written)


class McpServerTests(unittest.TestCase):
    def test_initialize_list_and_call_tools(self):
        from document_converter.mcp_server import handle_rpc

        init = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "document-converter")
        listed = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        self.assertEqual(names, {"inspect_document", "convert_document", "list_engines"})

        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# Hello MCP\n", encoding="utf-8")
            converted = handle_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "convert_document",
                        "arguments": {"path": str(source), "engine": "text_direct", "frontmatter": True},
                    },
                }
            )
            self.assertFalse(converted["result"].get("isError"), converted)
            payload = converted["result"]["structuredContent"]
            self.assertIn("Hello MCP", payload["markdown"])
            self.assertTrue(payload["markdown"].startswith("---\n"))
            self.assertNotIn("accuracy", json.dumps(payload).lower())

            pdf = write_text_pdf(Path(tmp) / "sample.pdf")
            inspected = handle_rpc(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "inspect_document", "arguments": {"path": str(pdf)}},
                }
            )
            report = inspected["result"]["structuredContent"]["files"][0]
            self.assertEqual(report["classification"], "text_based")

    def test_mcp_rejects_remote_urls(self):
        from document_converter.mcp_server import handle_rpc

        response = handle_rpc(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "inspect_document",
                    "arguments": {"path": "https://example.invalid/secret.pdf"},
                },
            }
        )
        self.assertTrue(response["result"]["isError"])
        self.assertIn("local", response["result"]["structuredContent"]["error"].lower())

    def test_windows_drive_paths_are_not_rejected_as_uris(self):
        from document_converter.mcp_server import resolve_local_path

        for raw in (r"C:\Users\alice\notes.md", "D:/docs/notes.md"):
            with self.subTest(path=raw):
                try:
                    resolve_local_path(raw)
                except ValueError as exc:
                    self.fail(f"Windows drive path was rejected as a URI: {raw!r}: {exc}")
                except FileNotFoundError:
                    # The scheme check passed; the path is simply absent on this host.
                    pass

    def test_real_uri_schemes_are_rejected(self):
        from document_converter.mcp_server import resolve_local_path

        for raw in (
            "https://example.com/a.pdf",
            "http://example.com/a.pdf",
            "file:///tmp/a.pdf",
            "ftp://example.com/a.pdf",
            "mailto:user@example.com",
            "data:text/plain,hello",
        ):
            with self.subTest(path=raw):
                with self.assertRaisesRegex(ValueError, "URI schemes|local filesystem"):
                    resolve_local_path(raw)

    def test_stdio_framing_roundtrip(self):
        from document_converter.mcp_server import serve

        request = {"jsonrpc": "2.0", "id": 9, "method": "tools/list"}
        body = json.dumps(request).encode("utf-8")
        framed = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
        stdin = BytesIO(framed)
        stdout = BytesIO()
        serve(stdin=stdin, stdout=stdout)
        raw = stdout.getvalue()
        self.assertIn(b"Content-Length:", raw)
        payload = json.loads(raw.split(b"\r\n\r\n", 1)[1].decode("utf-8"))
        names = {tool["name"] for tool in payload["result"]["tools"]}
        self.assertIn("convert_document", names)


@unittest.skipUnless(HAS_TYPER, "typer not installed")
class CliP2Tests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner(env=_CLI_ENV)

    def test_help_lists_mode_frontmatter_obsidian_and_mcp(self):
        convert_help = plain_cli_output(self.runner.invoke(app, ["convert", "--help"]).output)
        self.assertIn("--mode", convert_help)
        self.assertIn("--frontmatter", convert_help)
        self.assertIn("--obsidian", convert_help)
        root_help = plain_cli_output(self.runner.invoke(app, ["--help"]).output)
        self.assertIn("mcp", root_help)

    def test_convert_writes_frontmatter(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# Title\n\nBody\n", encoding="utf-8")
            result = self.runner.invoke(
                app,
                [
                    "convert",
                    str(source),
                    "--engine",
                    "text_direct",
                    "--frontmatter",
                    "--mode",
                    "fast",
                    "-o",
                    str(Path(tmp) / "out"),
                ],
            )
            output = plain_cli_output(result.output)
            self.assertEqual(result.exit_code, 0, output)
            written = (Path(tmp) / "out" / "notes.md").read_text(encoding="utf-8")
        self.assertTrue(written.startswith("---\n"))
        self.assertIn("mode: fast", written)
        self.assertIn("engine: text_direct", written)
        self.assertNotIn("accuracy", written.lower())

    def test_unknown_mode_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# Title\n", encoding="utf-8")
            result = self.runner.invoke(app, ["convert", str(source), "--mode", "turbo"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("fast, balanced, or high-fidelity", plain_cli_output(result.output))


@unittest.skipUnless(HAS_WEB, "install the optional web extra to run web tests")
class WorkbenchModeTests(unittest.TestCase):
    def test_source_workbench_offers_mode_selector(self):
        with patch.object(web_app, "release_profile", return_value=None):
            page = web_app.base_page("en")
        self.assertIn('name="mode"', page)
        self.assertIn("high-fidelity", page)
        self.assertIn("Conversion mode", page)


if __name__ == "__main__":
    unittest.main()
