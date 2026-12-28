"""Opt-in OCR cleanup: chrome removal, wrap repair, and structure preservation."""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from document_converter.models import ConversionResult
from document_converter.pdf.ocr_cleanup import clean_ocr_markdown
from document_converter.writer import write_result

try:
    from typer.testing import CliRunner
    from document_converter.cli import app as cli_app

    HAS_TYPER = True
except ImportError:
    HAS_TYPER = False
    cli_app = None

# Typer/Rich colorizes help in GitHub Actions, which splits flags such as
# `--clean-ocr` across ANSI escapes. Disable color and strip any remaining
# sequences so assertions stay deterministic even when FORCE_COLOR=1.
_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CLI_ENV = {"NO_COLOR": "1", "TERM": "dumb"}


def _plain_cli_output(text: str) -> str:
    return _ANSI_ESCAPE.sub("", text or "")


def _multipage_ocr() -> str:
    pages = []
    for index in range(1, 5):
        pages.append(
            "Journal of Examples\n\n"
            f"The algo-\nrithm continues on page {index}.\n\n"
            "這是一段被\n切開的中文內容\n\n"
            "中文  ，  測試   間距\n\n"
            f"- {index} -"
        )
    return "\n\n<!-- page -->\n\n".join(pages)


class OcrCleanupTests(unittest.TestCase):
    def test_repeated_headers_footers_and_page_numbers_are_removed(self):
        result = clean_ocr_markdown(_multipage_ocr())
        self.assertGreaterEqual(result.removed_chrome_lines, 8)
        self.assertNotIn("Journal of Examples", result.markdown)
        self.assertNotIn("- 1 -", result.markdown)
        self.assertNotIn("- 4 -", result.markdown)
        self.assertIn("algorithm continues on page 1.", result.markdown)
        self.assertIn("這是一段被切開的中文內容", result.markdown)
        self.assertIn("中文，測試 間距", result.markdown)

    def test_single_page_does_not_strip_repeated_looking_lines(self):
        text = "Journal of Examples\n\nBody text stays.\n\n- 1 -\n"
        cleaned = clean_ocr_markdown(text).markdown
        self.assertIn("Journal of Examples", cleaned)
        self.assertIn("Body text stays.", cleaned)

    def test_code_tables_headings_and_yaml_are_preserved(self):
        markdown = (
            "---\n"
            "source: scan.pdf\n"
            "---\n\n"
            "# Title\n\n"
            "```\n"
            "algo-\n"
            "rithm\n"
            "中文  ，  測試\n"
            "```\n\n"
            "| 中文  ，  x |  y |\n"
            "| --- | --- |\n"
            "| keep  spaces | 2 |\n"
        )
        cleaned = clean_ocr_markdown(markdown).markdown
        self.assertTrue(cleaned.startswith("---\n"))
        self.assertIn("source: scan.pdf", cleaned)
        self.assertIn("# Title", cleaned)
        self.assertIn("algo-\nrithm", cleaned)
        self.assertIn("中文  ，  測試", cleaned)
        self.assertIn("| 中文  ，  x |  y |", cleaned)
        self.assertIn("| keep  spaces | 2 |", cleaned)

    def test_real_hyphenated_compounds_and_lists_survive(self):
        markdown = "- keep this item\n- and this item\n\nwell-known term\n"
        cleaned = clean_ocr_markdown(markdown).markdown
        self.assertIn("- keep this item", cleaned)
        self.assertIn("well-known term", cleaned)

    def test_default_write_result_does_not_clean_ocr(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "scan.md"
            result = ConversionResult(
                source=source,
                engine="apple-vision",
                markdown=_multipage_ocr(),
            )
            write_result(result, Path(tmp) / "out", ["md"])
            written = (Path(tmp) / "out" / "scan.md").read_text(encoding="utf-8")
        self.assertIn("Journal of Examples", written)
        self.assertIn("algo-\nrithm", written)

    def test_write_result_clean_ocr_is_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "scan.md"
            result = ConversionResult(
                source=source,
                engine="apple-vision",
                markdown=_multipage_ocr(),
            )
            write_result(result, Path(tmp) / "out", ["md"], clean_ocr=True)
            written = (Path(tmp) / "out" / "scan.md").read_text(encoding="utf-8")
        self.assertNotIn("Journal of Examples", written)
        self.assertIn("algorithm continues", written)
        self.assertTrue(any("OCR cleanup" in item for item in result.warnings))


@unittest.skipUnless(HAS_TYPER, "typer not installed")
class CleanOcrCliTests(unittest.TestCase):
    def test_help_lists_clean_ocr(self):
        result = CliRunner().invoke(cli_app, ["convert", "--help"], env=_CLI_ENV)
        output = _plain_cli_output(result.output)
        self.assertEqual(result.exit_code, 0, output)
        self.assertIn("--clean-ocr", output)

    def test_convert_clean_ocr_rewrites_markdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text(_multipage_ocr(), encoding="utf-8")
            out = Path(tmp) / "out"
            runner = CliRunner()
            default = runner.invoke(
                cli_app,
                ["convert", str(source), "--engine", "text_direct", "-o", str(out / "default")],
            )
            cleaned = runner.invoke(
                cli_app,
                [
                    "convert",
                    str(source),
                    "--engine",
                    "text_direct",
                    "--clean-ocr",
                    "-o",
                    str(out / "clean"),
                ],
            )
            self.assertEqual(default.exit_code, 0, default.output)
            self.assertEqual(cleaned.exit_code, 0, cleaned.output)
            default_text = (out / "default" / "notes.md").read_text(encoding="utf-8")
            clean_text = (out / "clean" / "notes.md").read_text(encoding="utf-8")
        self.assertIn("Journal of Examples", default_text)
        self.assertNotIn("Journal of Examples", clean_text)
        self.assertIn("algorithm continues", clean_text)


if __name__ == "__main__":
    unittest.main()
