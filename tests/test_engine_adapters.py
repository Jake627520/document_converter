"""Adapter contracts using local stubs; no optional engines or models are loaded."""
import json
from pathlib import Path, PureWindowsPath
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from document_converter.engines.base import EngineError
from document_converter.engines.command_engine import (
    ENGINE_TIMEOUT_SECONDS,
    MarkerEngine,
    MinerUEngine,
)
from document_converter.engines.docling_engine import DoclingEngine
from document_converter.engines.docling_native_engine import DoclingNativePdfEngine
from document_converter.engines.docling_office_engine import DoclingOfficeEngine


class CommandAdapterTests(unittest.TestCase):
    def test_missing_optional_executable_fails_before_starting_process(self):
        with patch("document_converter.engines.command_engine.shutil.which", return_value=None), patch(
            "document_converter.engines.command_engine.subprocess.run"
        ) as run:
            for engine in (MarkerEngine(), MinerUEngine()):
                with self.subTest(engine=engine.name), self.assertRaisesRegex(EngineError, "CLI not found"):
                    engine.convert(Path("missing.pdf"), "none")
            run.assert_not_called()

    def test_input_capabilities_match_document_types(self):
        self.assertTrue(MarkerEngine().can_handle(Path("paper.PDF")))
        self.assertFalse(MarkerEngine().can_handle(Path("notes.txt")))
        self.assertTrue(MinerUEngine().can_handle(Path("scan.PNG")))
        self.assertFalse(MinerUEngine().can_handle(Path("notes.md")))

    def test_shell_metacharacters_remain_one_argument_and_output_is_read(self):
        for engine in (MarkerEngine(), MinerUEngine()):
            with self.subTest(engine=engine.name), tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / "paper ; $(touch unwanted).pdf"
                source.write_bytes(b"synthetic input")

                def invoke(argv, **kwargs):
                    self.assertIsInstance(argv, list)
                    self.assertIn(str(source), argv)
                    self.assertFalse(kwargs.get("shell", False))
                    self.assertTrue(kwargs["check"])
                    self.assertEqual(kwargs.get("timeout"), ENGINE_TIMEOUT_SECONDS)
                    if engine.name == "marker":
                        output = Path(argv[argv.index("--output_dir") + 1]) / "paper.md"
                    else:
                        output = Path(argv[argv.index("-o") + 1])
                    self.assertFalse(
                        output.resolve().is_relative_to(source.parent.resolve()),
                        f"{engine.name} wrote output beside the source: {output}",
                    )
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text("# Converted\n\n本機內容\n", encoding="utf-8")
                    return subprocess.CompletedProcess(argv, 0)

                with patch("document_converter.engines.command_engine.shutil.which", return_value="/stub/engine"), patch(
                    "document_converter.engines.command_engine.subprocess.run", side_effect=invoke
                ) as run:
                    result = engine.convert(source, "none")
                run.assert_called_once()
                self.assertEqual(result.source, source)
                self.assertEqual(result.engine, engine.name)
                self.assertEqual(result.markdown, "# Converted\n\n本機內容\n")
                self.assertEqual(result.text, result.markdown)
                self.assertIsNone(result.html)
                self.assertTrue(result.warnings)
                self.assertFalse((Path(tmp) / "unwanted").exists())
                self.assertFalse((source.parent / ".document-converter-marker").exists())
                self.assertFalse((source.parent / ".document-converter-mineru").exists())

    def test_subprocess_run_receives_the_engine_timeout(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "document_converter.engines.command_engine.shutil.which", return_value="/stub/engine"
        ), patch("document_converter.engines.command_engine.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess(["stub"], 0)
            for engine in (MarkerEngine(), MinerUEngine()):
                with self.subTest(engine=engine.name):
                    with self.assertRaisesRegex(EngineError, "Markdown output"):
                        engine.convert(Path(tmp) / "paper.pdf", "none")
                    self.assertTrue(run.called)
                    self.assertEqual(run.call_args.kwargs.get("timeout"), ENGINE_TIMEOUT_SECONDS)

    def test_cli_timeout_is_reported_as_an_engine_error(self):
        expired = subprocess.TimeoutExpired(cmd=["stub"], timeout=ENGINE_TIMEOUT_SECONDS)
        with tempfile.TemporaryDirectory() as tmp, patch(
            "document_converter.engines.command_engine.shutil.which", return_value="/stub/engine"
        ), patch("document_converter.engines.command_engine.subprocess.run", side_effect=expired):
            for engine in (MarkerEngine(), MinerUEngine()):
                with self.subTest(engine=engine.name), self.assertRaisesRegex(
                    EngineError, r"timeout|timed out"
                ):
                    engine.convert(Path(tmp) / "paper.pdf", "none")

    def test_failed_cli_reports_stderr_as_engine_error(self):
        failure = subprocess.CalledProcessError(2, ["stub"], stderr="cannot parse document")
        with tempfile.TemporaryDirectory() as tmp, patch(
            "document_converter.engines.command_engine.shutil.which", return_value="/stub/engine"
        ), patch("document_converter.engines.command_engine.subprocess.run", side_effect=failure):
            for engine in (MarkerEngine(), MinerUEngine()):
                with self.subTest(engine=engine.name), self.assertRaisesRegex(EngineError, "cannot parse document"):
                    engine.convert(Path(tmp) / "paper.pdf", "none")

    def test_successful_cli_without_output_is_not_a_successful_conversion(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
            "document_converter.engines.command_engine.shutil.which", return_value="/stub/engine",
        ), patch("document_converter.engines.command_engine.subprocess.run"):
            for engine in (MarkerEngine(), MinerUEngine()):
                with self.subTest(engine=engine.name), self.assertRaisesRegex(EngineError, "Markdown output"):
                    engine.convert(Path(tmp) / "paper.pdf", "none")


class MinerUCommandTests(unittest.TestCase):
    """MinerU 4.x parses with `mineru-kit parse`, on this machine.

    The adapter used to run `mineru kit parse`. MinerU 4.x's `mineru` command
    has no `kit` subcommand, so every conversion failed before the
    `mineru-kit` fallback could be reached; and every `mineru` subcommand
    prepares MinerU's usage telemetry first.
    """

    @staticmethod
    def only(*installed):
        return lambda name: f"/stub/{name}" if name in installed else None

    def test_parses_with_mineru_kit_and_no_remote_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "scan.pdf"
            source.write_bytes(b"synthetic input")
            seen = []

            def invoke(argv, **kwargs):
                seen.append(argv)
                self.assertEqual(kwargs.get("timeout"), ENGINE_TIMEOUT_SECONDS)
                output = Path(argv[argv.index("-o") + 1])
                self.assertNotEqual(output.parent, source.parent / ".document-converter-mineru")
                self.assertFalse(
                    output.resolve().is_relative_to(source.parent.resolve()),
                    f"MinerU output stayed beside the source: {output}",
                )
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text("# Scan\n", encoding="utf-8")
                return subprocess.CompletedProcess(argv, 0)

            with patch("document_converter.engines.command_engine.shutil.which", side_effect=self.only("mineru", "mineru-kit")), patch(
                "document_converter.engines.command_engine.subprocess.run", side_effect=invoke
            ):
                result = MinerUEngine().convert(source, "none")

        self.assertEqual(len(seen), 1)
        output = Path(seen[0][seen[0].index("-o") + 1])
        self.assertEqual(
            seen,
            [["/stub/mineru-kit", "parse", str(source), "-o", str(output), "--tier", "standard"]],
        )
        self.assertNotEqual(output.parent, Path(tmp) / ".document-converter-mineru")
        self.assertFalse((Path(tmp) / ".document-converter-mineru").exists())
        for option in ("--remote", "--remote-url", "--api-key"):
            self.assertNotIn(option, seen[0])
        self.assertEqual(result.markdown, "# Scan\n")

    def test_the_mineru_command_alone_is_not_an_install(self):
        with patch("document_converter.engines.command_engine.shutil.which", side_effect=self.only("mineru")), patch(
            "document_converter.engines.command_engine.subprocess.run"
        ) as run:
            with self.assertRaisesRegex(EngineError, "provides mineru-kit"):
                MinerUEngine().convert(Path("scan.pdf"), "none")
        run.assert_not_called()


class DoclingAdapterTests(unittest.TestCase):
    def convert_with_document(self, document, mode="none"):
        converter = Mock()
        converter.convert.return_value = SimpleNamespace(document=document)
        factory = Mock(return_value=converter)
        module = SimpleNamespace(DocumentConverter=factory)
        with patch.dict(sys.modules, {"docling": SimpleNamespace(), "docling.document_converter": module}):
            result = DoclingEngine().convert(Path("paper.pdf"), mode)
        converter.convert.assert_called_once_with("paper.pdf")
        return result

    def test_missing_docling_is_reported_without_loading_an_engine(self):
        with patch.dict(sys.modules, {"docling": None, "docling.document_converter": None}):
            with self.assertRaisesRegex(EngineError, "Docling is not installed"):
                DoclingEngine().convert(Path("paper.pdf"), "none")

    def test_docling_pipeline_stays_on_cpu_with_rapidocr_onnx(self):
        try:
            from docling.datamodel.pipeline_options import RapidOcrOptions
            from document_converter.engines.docling_engine import _cpu_pipeline_options
        except Exception:
            self.skipTest("Docling is not installed")
        options = _cpu_pipeline_options()
        self.assertEqual(str(options.accelerator_options.device), "cpu")
        try:
            import onnxruntime  # noqa: F401
        except Exception:
            self.skipTest("onnxruntime is not installed")
        self.assertIsInstance(options.ocr_options, RapidOcrOptions)
        self.assertEqual(options.ocr_options.backend, "onnxruntime")

    def test_document_serialization_preserves_unicode_and_plain_text(self):
        document = SimpleNamespace(
            export_to_markdown=lambda: "## Title\n\n- 項目\n```python\nprint(1)\n```\n",
            export_to_dict=lambda: {"title": "本機文件"},
        )
        result = self.convert_with_document(document)
        self.assertEqual(json.loads(result.json_text), {"title": "本機文件"})
        self.assertEqual(result.text, "Title\n\n項目\nprint(1)\n")
        self.assertEqual(result.assets, {})
        self.assertIsNone(result.html)
        self.assertEqual(result.engine, "docling")

    def test_referenced_assets_from_both_serializers_are_preserved(self):
        document = SimpleNamespace(
            export_to_markdown_with_images=lambda mode, directory: (
                "![image](assets/md.png)", [(Path("assets/md.png"), b"markdown image")]
            ),
            export_to_html_with_images=lambda mode, directory: (
                '<img src="assets/html.png">', [(Path("assets/html.png"), b"html image")]
            ),
            export_to_dict=lambda: {},
        )
        result = self.convert_with_document(document, "referenced")
        self.assertEqual(result.assets, {"assets/md.png": b"markdown image", "assets/html.png": b"html image"})
        self.assertEqual(result.html, '<img src="assets/html.png">')

    def test_asset_names_use_forward_slashes_from_a_windows_path(self):
        # On Windows, Docling hands back WindowsPath objects; str() would give
        # assets\md.png, which no Markdown or HTML reference matches.
        document = SimpleNamespace(
            export_to_markdown_with_images=lambda mode, directory: (
                "![image](assets/md.png)", [(PureWindowsPath("assets\\md.png"), b"markdown image")]
            ),
            export_to_dict=lambda: {},
        )
        result = self.convert_with_document(document, "referenced")
        self.assertEqual(result.assets, {"assets/md.png": b"markdown image"})

    def test_html_entities_from_the_markdown_serializer_are_undone(self):
        """Docling escapes the document's own text when it serializes Markdown.

        The document model holds that text unescaped, so the entities belong to
        the serializer, not to the document, and neither Markdown nor plain text
        may carry them: a spec sheet reading "Inbound & Outbound" must not be
        written out as "Inbound &amp; Outbound".
        """
        document = SimpleNamespace(
            export_to_markdown=lambda: '## A &amp; B\n\n5 &lt; 6 &gt; 4, said &quot;hi&quot;\n',
            export_to_dict=lambda: {"text": 'A & B, 5 < 6, said "hi"'},
        )
        result = self.convert_with_document(document)
        self.assertEqual(result.markdown, '## A & B\n\n5 < 6 > 4, said "hi"\n')
        self.assertEqual(result.text, 'A & B\n\n5 < 6 > 4, said "hi"\n')

    def test_exactly_one_level_is_undone_so_a_written_out_entity_survives(self):
        """A document whose own text reads "&amp;" is exported doubly escaped."""
        document = SimpleNamespace(
            export_to_markdown=lambda: "write &amp;amp; for an ampersand\n",
            export_to_dict=lambda: {},
        )
        result = self.convert_with_document(document)
        self.assertEqual(result.markdown, "write &amp; for an ampersand\n")

    def test_engine_html_keeps_the_entities_that_belong_there(self):
        document = SimpleNamespace(
            export_to_markdown=lambda: "A &amp; B\n",
            export_to_html=lambda: "<p>A &amp; B</p>",
            export_to_dict=lambda: {},
        )
        result = self.convert_with_document(document)
        self.assertEqual(result.markdown, "A & B\n")
        self.assertEqual(result.html, "<p>A &amp; B</p>")

    def test_serialization_failure_retains_cause_and_source_in_engine_error(self):
        failure = ValueError("invalid document representation")
        document = SimpleNamespace(export_to_markdown=Mock(side_effect=failure))
        with self.assertRaisesRegex(EngineError, "Docling failed for paper.pdf") as caught:
            self.convert_with_document(document)
        self.assertIs(caught.exception.__cause__, failure)


def _native_pdf_reader_available():
    try:
        import docling.pipeline.native_pdf_pipeline  # noqa: F401
        import docling_parse  # noqa: F401
        return True
    except Exception:
        return False


class DoclingNativePdfAdapterTests(unittest.TestCase):
    """The model-free PDF adapter must not need PyTorch or downloaded weights."""

    def convert_with_document(self, document, source=Path("paper.pdf")):
        converter = Mock()
        converter.convert.return_value = SimpleNamespace(document=document)
        modules = {
            "docling": SimpleNamespace(),
            "docling.datamodel": SimpleNamespace(),
            "docling.datamodel.base_models": SimpleNamespace(InputFormat=SimpleNamespace(PDF="pdf")),
            "docling.datamodel.pipeline_options": SimpleNamespace(NativePdfPipelineOptions=Mock()),
            "docling.document_converter": SimpleNamespace(
                DocumentConverter=Mock(return_value=converter), PdfFormatOption=Mock()
            ),
            "docling.pipeline": SimpleNamespace(),
            "docling.pipeline.native_pdf_pipeline": SimpleNamespace(NativePdfPipeline=object),
        }
        with patch.dict(sys.modules, modules):
            result = DoclingNativePdfEngine().convert(source, "none")
        converter.convert.assert_called_once_with(str(source))
        return result

    def stub_modules(self, backend_options=None):
        converter = Mock()
        converter.convert.return_value = SimpleNamespace(
            document=SimpleNamespace(export_to_markdown=lambda: "text", export_to_dict=lambda: {})
        )
        format_option, pipeline_options = Mock(), Mock()
        modules = {
            "docling": SimpleNamespace(),
            "docling.datamodel": SimpleNamespace(),
            "docling.datamodel.base_models": SimpleNamespace(InputFormat=SimpleNamespace(PDF="pdf")),
            "docling.datamodel.pipeline_options": SimpleNamespace(NativePdfPipelineOptions=pipeline_options),
            "docling.document_converter": SimpleNamespace(
                DocumentConverter=Mock(return_value=converter), PdfFormatOption=format_option
            ),
            "docling.pipeline": SimpleNamespace(),
            "docling.pipeline.native_pdf_pipeline": SimpleNamespace(NativePdfPipeline=object),
        }
        # None makes the import fail, as in a Docling without the threaded
        # backend, even where the real module was loaded by an earlier test.
        modules["docling.datamodel.backend_options"] = (
            None if backend_options is None else SimpleNamespace(ThreadedDoclingParseBackendOptions=backend_options)
        )
        return modules, format_option, pipeline_options

    def convert_on(self, platform, modules):
        from document_converter.engines import docling_native_engine

        # Only the adapter is told the platform: patching sys.platform itself
        # would mislead every library that loads native code meanwhile.
        with patch.dict(sys.modules, modules), patch.object(
            docling_native_engine, "sys", SimpleNamespace(platform=platform)
        ):
            DoclingNativePdfEngine().convert(Path("paper.pdf"), "none")

    def test_on_windows_pages_are_not_rendered(self):
        """Docling's threaded renderer corrupts the heap on Windows (docling-parse #357)."""
        backend_options = Mock()
        modules, format_option, pipeline_options = self.stub_modules(backend_options)
        self.convert_on("win32", modules)
        backend_options.assert_called_once_with(render_pages=False)
        pipeline_options.assert_called_once_with(generate_page_images=False)
        self.assertIs(format_option.call_args.kwargs["backend_options"], backend_options.return_value)

    def test_elsewhere_the_output_is_left_as_it_was(self):
        for platform in ("darwin", "linux"):
            with self.subTest(platform=platform):
                backend_options = Mock()
                modules, format_option, pipeline_options = self.stub_modules(backend_options)
                self.convert_on(platform, modules)
                backend_options.assert_not_called()
                pipeline_options.assert_called_once_with()
                self.assertNotIn("backend_options", format_option.call_args.kwargs)

    def test_on_windows_a_docling_without_the_threaded_backend_still_converts(self):
        modules, format_option, pipeline_options = self.stub_modules()
        self.convert_on("win32", modules)
        pipeline_options.assert_called_once_with()
        self.assertNotIn("backend_options", format_option.call_args.kwargs)

    @unittest.skipUnless(_native_pdf_reader_available(), "install docling-slim[convert-core,format-pdf]")
    def test_windows_settings_convert_a_real_pdf_to_the_same_text(self):
        from pdf_samples import write_text_pdf
        from document_converter.engines import docling_native_engine

        with tempfile.TemporaryDirectory() as tmp:
            source = write_text_pdf(Path(tmp) / "sample.pdf")
            here = DoclingNativePdfEngine().convert(source, "none")
            with patch.object(docling_native_engine, "sys", SimpleNamespace(platform="win32")):
                windows = DoclingNativePdfEngine().convert(source, "none")
        self.assertEqual(windows.markdown, here.markdown)
        self.assertIn("readable text stream", windows.markdown)
        # The Docling JSON carries no page image there.
        self.assertNotIn("image", json.loads(windows.json_text)["pages"]["1"])

    def test_only_pdf_input_is_accepted(self):
        engine = DoclingNativePdfEngine()
        self.assertTrue(engine.can_handle(Path("paper.PDF")))
        self.assertFalse(engine.can_handle(Path("scan.png")))
        self.assertFalse(engine.can_handle(Path("notes.md")))
        with self.assertRaisesRegex(EngineError, "only converts PDF"):
            engine.convert(Path("notes.md"), "none")

    def test_missing_native_pipeline_is_reported_as_an_engine_error(self):
        with patch.dict(sys.modules, {"docling.pipeline.native_pdf_pipeline": None}):
            with self.assertRaisesRegex(EngineError, "native PDF pipeline is unavailable"):
                DoclingNativePdfEngine().convert(Path("paper.pdf"), "none")

    def test_conversion_reports_the_engine_and_its_quality_limits(self):
        document = SimpleNamespace(
            export_to_markdown=lambda: "規格表\n\n84\n",
            export_to_dict=lambda: {"name": "paper"},
        )
        result = self.convert_with_document(document)
        self.assertEqual(result.engine, "docling-native")
        self.assertEqual(result.markdown, "規格表\n\n84\n")
        self.assertEqual(json.loads(result.json_text), {"name": "paper"})
        self.assertTrue(any("no layout, table or OCR model" in w for w in result.warnings))

    def test_empty_output_warns_that_no_ocr_ran(self):
        document = SimpleNamespace(export_to_markdown=lambda: "<!-- image -->", export_to_dict=lambda: {})
        result = self.convert_with_document(document, Path("scan.pdf"))
        self.assertTrue(any("runs no OCR" in w for w in result.warnings))

    def test_conversion_failure_retains_cause_and_source(self):
        failure = ValueError("broken page tree")
        document = SimpleNamespace(export_to_markdown=Mock(side_effect=failure))
        with self.assertRaisesRegex(EngineError, "docling-native failed for paper.pdf") as caught:
            self.convert_with_document(document)
        self.assertIs(caught.exception.__cause__, failure)


def _office_reader_available():
    try:
        import docling.document_converter  # noqa: F401
        import docx  # noqa: F401
        import openpyxl  # noqa: F401
        import pptx  # noqa: F401
        return True
    except Exception:
        return False


class DoclingOfficeTests(unittest.TestCase):
    def test_accepts_only_the_office_formats_it_reads_without_models(self):
        engine = DoclingOfficeEngine()
        for name in ("report.docx", "deck.PPTX", "sheet.xlsx"):
            self.assertTrue(engine.can_handle(Path(name)), name)
        for name in ("old.doc", "old.ppt", "old.xls", "scan.pdf", "photo.png"):
            self.assertFalse(engine.can_handle(Path(name)), name)
        with self.assertRaisesRegex(EngineError, "only converts .docx, .pptx and .xlsx"):
            engine.convert(Path("old.doc"), "none")

    def test_missing_docling_is_reported(self):
        with patch.dict(sys.modules, {"docling.document_converter": None}):
            with self.assertRaisesRegex(EngineError, "Office reader is unavailable"):
                DoclingOfficeEngine().convert(Path("report.docx"), "none")

    @unittest.skipUnless(_office_reader_available(), "install docling-slim[convert-core,format-office]")
    def test_converts_word_powerpoint_and_excel_with_structure_and_no_models(self):
        import docx
        import openpyxl
        import pptx

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            document = docx.Document()
            document.add_heading("季度報告", 1)
            document.add_paragraph("營收 & 毛利")
            table = document.add_table(rows=2, cols=2)
            for (row, col), text in {(0, 0): "項目", (0, 1): "數值", (1, 0): "A", (1, 1): "12"}.items():
                table.cell(row, col).text = text
            document.save(tmp / "report.docx")
            deck = pptx.Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[1])
            slide.shapes.title.text = "簡報標題"
            slide.placeholders[1].text = "第一點\n第二點"
            deck.save(tmp / "deck.pptx")
            book = openpyxl.Workbook()
            book.active.append(["名稱", "數量"])
            book.active.append(["蘋果", 3])
            book.save(tmp / "sheet.xlsx")

            before = set(sys.modules)
            word = DoclingOfficeEngine().convert(tmp / "report.docx", "none")
            slides = DoclingOfficeEngine().convert(tmp / "deck.pptx", "none")
            sheet = DoclingOfficeEngine().convert(tmp / "sheet.xlsx", "none")
            loaded = {name.split(".")[0] for name in set(sys.modules) - before}

        self.assertEqual(word.engine, "docling-office")
        self.assertIn("## 季度報告", word.markdown)
        self.assertIn("營收 & 毛利", word.markdown)
        self.assertRegex(word.markdown, r"\| 項目 +\| +數值 \|")
        self.assertIn("# 簡報標題", slides.markdown)
        self.assertIn("- 第二點", slides.markdown)
        self.assertRegex(sheet.markdown, r"\| 蘋果 +\| +3 \|")
        self.assertTrue(json.loads(sheet.json_text))
        self.assertFalse(loaded & {"torch", "transformers", "onnxruntime", "easyocr", "rapidocr", "docling_ibm_models"})


if __name__ == "__main__":
    unittest.main()
