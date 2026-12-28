"""Workbench 0.3.0: frontmatter toggle, inspect, modes, and preview controls."""

from __future__ import annotations

import io
import json
import re
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from pdf_samples import write_scanned_pdf, write_text_pdf

try:
    from fastapi.testclient import TestClient
    from document_converter import web_app
except ImportError:
    TestClient = None
    web_app = None

try:
    from typer.testing import CliRunner
    from document_converter.cli import app as cli_app

    HAS_TYPER = True
except ImportError:
    HAS_TYPER = False
    cli_app = None


@unittest.skipIf(TestClient is None, "install the optional web extra to run web tests")
class Workbench030Tests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(web_app.app, headers={"host": "127.0.0.1"})

    def test_page_offers_obsidian_toggle_mode_descriptions_and_inspect(self):
        page = self.client.get("/?lang=en").text
        self.assertIn('id="obsidian"', page)
        self.assertIn('name="obsidian"', page)
        self.assertIn("mode-options", page)
        self.assertIn("mode_fast_desc", page)
        self.assertIn("Inspect files", page)
        self.assertIn("/inspect", page)
        self.assertIn("status_converting", page)
        self.assertIn("preview-rendered", page)
        self.assertIn("download-again", page)
        self.assertIn("download-zip-again", page)
        self.assertIn("renderMarkdown", page)
        self.assertIn("sandbox=", page)
        self.assertNotIn("allow-scripts", page)
        self.assertNotIn("cdn.", page.lower())
        self.assertIn("/^(#{1,6})\\s+(.*)$/", page)
        node = __import__("shutil").which("node")
        self.assertIsNotNone(node, "node is required to exercise the Markdown renderer")
        start = page.index("function escapeHtml(")
        end = page.index("function markdownDocument(")
        script = (
            page[start:end]
            + "const html=renderMarkdown('# Title\\n\\n<script>alert(1)</script>\\n\\n**bold** and [x](javascript:alert(1))');"
            + "if(html.includes('<script>')) throw new Error('unescaped script');"
            + "if(!html.includes('<h1>Title</h1>')) throw new Error('heading missing: '+html);"
            + "if(!html.includes('<strong>bold</strong>')) throw new Error('bold missing');"
            + "if(html.includes('javascript:')) throw new Error('unsafe link kept');"
            + "console.log('ok');"
        )
        out = __import__("subprocess").run([node, "-e", script], capture_output=True, text=True, check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("ok", out.stdout)

    def test_mode_descriptions_exist_in_every_language(self):
        for locale in ("zh-TW", "zh-CN", "en"):
            table = web_app.TRANSLATIONS[locale]
            for key in (
                "mode_fast_desc",
                "mode_balanced_desc",
                "mode_high_desc",
                "obsidian_label",
                "inspect_btn",
                "status_converting",
                "preview_rendered",
                "preview_source",
                "preview_side_by_side",
                "preview_single_pane",
                "status_page_progress",
                "download_again",
                "download_zip_again",
            ):
                self.assertTrue(table[key].strip(), (locale, key))
        self.assertEqual(web_app.TRANSLATIONS["zh-TW"]["inspect_btn"], "先檢測檔案")
        self.assertEqual(web_app.TRANSLATIONS["zh-CN"]["inspect_btn"], "先检测文件")
        self.assertEqual(web_app.TRANSLATIONS["en"]["inspect_btn"], "Inspect files")
        self.assertIn("{n}", web_app.TRANSLATIONS["zh-TW"]["status_converting"])
        self.assertIn("{s}", web_app.TRANSLATIONS["en"]["status_converting"])

    def test_release_profile_still_hides_mode_selector(self):
        with patch.object(web_app, "release_profile", return_value=web_app.TEXT_PROFILE):
            page = web_app.text_release_page("en")
        self.assertNotIn('name="mode"', page)
        self.assertNotIn('class="mode-options"', page)

    def test_markdown_frontmatter_toggle_single_and_zip(self):
        single = self.client.post(
            "/convert",
            data={"target": "md", "obsidian": "true", "mode": "fast"},
            files={"files": ("notes.md", b"# Hello\n", "text/markdown")},
        )
        self.assertEqual(single.status_code, 200)
        text = single.content.decode("utf-8")
        self.assertTrue(text.startswith("---\n"))
        self.assertIn("source:", text)
        self.assertIn("mode: fast", text)
        self.assertNotIn("accuracy", text.lower())

        archive = self.client.post(
            "/convert",
            data={"target": "md", "frontmatter": "true"},
            files=[
                ("files", ("one.md", b"# One\n", "text/markdown")),
                ("files", ("two.md", b"# Two\n", "text/markdown")),
            ],
        )
        self.assertEqual(archive.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(archive.content)) as bundle:
            names = bundle.namelist()
            self.assertEqual(len(names), 2)
            for name in names:
                body = bundle.read(name).decode("utf-8")
                self.assertTrue(body.startswith("---\n"), name)

    def test_frontmatter_toggle_is_ignored_for_html_and_json(self):
        html = self.client.post(
            "/convert",
            data={"target": "html", "obsidian": "true"},
            files={"files": ("notes.md", b"# Hello\n", "text/markdown")},
        )
        self.assertEqual(html.status_code, 200)
        self.assertFalse(html.content.decode("utf-8").startswith("---\n"))

        unchecked = self.client.post(
            "/convert",
            data={"target": "md"},
            files={"files": ("notes.md", b"# Hello\n", "text/markdown")},
        )
        self.assertEqual(unchecked.status_code, 200)
        self.assertFalse(unchecked.content.decode("utf-8").startswith("---\n"))

    def test_inspect_markdown_and_pdf_summaries(self):
        markdown = self.client.post(
            "/inspect",
            data={"lang": "en"},
            files={"files": ("notes.md", b"# Hello\n", "text/markdown")},
        )
        self.assertEqual(markdown.status_code, 200)
        payload = markdown.json()
        self.assertEqual(payload["files"][0]["filename"], "notes.md")
        self.assertEqual(payload["files"][0]["recommended_mode"], "fast")
        self.assertEqual(payload["recommended_mode"], "fast")

        with tempfile.TemporaryDirectory() as tmp:
            text_pdf = write_text_pdf(Path(tmp) / "text.pdf").read_bytes()
            scanned_pdf = write_scanned_pdf(Path(tmp) / "scan.pdf").read_bytes()
        text_report = self.client.post(
            "/inspect",
            files={"files": ("text.pdf", text_pdf, "application/pdf")},
        )
        self.assertEqual(text_report.status_code, 200)
        text_file = text_report.json()["files"][0]
        self.assertEqual(text_file["format"], "pdf")
        self.assertGreaterEqual(text_file["page_count"], 1)
        self.assertIn(text_file["recommended_mode"], {"fast", "balanced", "high-fidelity"})

        scan_report = self.client.post(
            "/inspect",
            files={"files": ("scan.pdf", scanned_pdf, "application/pdf")},
        )
        self.assertEqual(scan_report.status_code, 200)
        scan_file = scan_report.json()["files"][0]
        self.assertEqual(scan_file["classification"], "scanned")
        self.assertEqual(scan_file["recommended_mode"], "high-fidelity")
        self.assertGreaterEqual(scan_file["scanned_pages"], 1)

    def test_inspect_reuses_convert_guards_and_cleans_temp_files(self):
        denied = self.client.post(
            "/inspect",
            files={"files": ("payload.exe", b"ignored", "application/octet-stream")},
        )
        self.assertEqual(denied.status_code, 400)

        cross = self.client.post(
            "/inspect",
            files={"files": ("notes.md", b"hello", "text/markdown")},
            headers={"sec-fetch-site": "cross-site", "origin": "https://attacker.example"},
        )
        self.assertEqual(cross.status_code, 403)

        created = []
        real_tempdir = tempfile.TemporaryDirectory

        def tracked_tempdir(*args, **kwargs):
            directory = real_tempdir(*args, **kwargs)
            created.append(Path(directory.name))
            return directory

        with patch.object(web_app.tempfile, "TemporaryDirectory", side_effect=tracked_tempdir):
            response = self.client.post(
                "/inspect",
                files={"files": ("notes.md", b"hello", "text/markdown")},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(created), 1)
        self.assertFalse(created[0].exists())

    def test_inspect_runs_off_the_event_loop(self):
        seen = {}
        real = web_app.inspect_document

        def wrapped(path, original_name, locale="zh-TW"):
            seen["called"] = True
            return real(path, original_name, locale)

        with patch.object(web_app, "inspect_document", side_effect=wrapped):
            response = self.client.post(
                "/inspect",
                files={"files": ("notes.md", b"hello", "text/markdown")},
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(seen.get("called"))

    def test_text_release_inspect_does_not_load_detector(self):
        script = """
import json, sys
sys.path.insert(0, sys.argv[1])
from fastapi.testclient import TestClient
from document_converter import web_app
web_app.configure_text_release()
client = TestClient(web_app.app, headers={"host": "127.0.0.1"})
response = client.post("/inspect", files={"files": ("notes.md", b"# hi\\n", "text/markdown")})
loaded = "document_converter.detector" in sys.modules
print(json.dumps({"status": response.status_code, "loaded": loaded, "mode": response.json()["recommended_mode"]}))
"""
        import subprocess
        import sys

        root = Path(__file__).resolve().parent.parent
        result = subprocess.run(
            [sys.executable, "-c", script, str(root)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], 200)
        self.assertFalse(payload["loaded"])
        self.assertEqual(payload["mode"], "fast")


@unittest.skipUnless(HAS_TYPER, "typer not installed")
class CliVersionTests(unittest.TestCase):
    def test_version_flag_prints_package_version(self):
        from document_converter import __version__

        result = CliRunner().invoke(cli_app, ["--version"], env={"NO_COLOR": "1", "TERM": "dumb"})
        output = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", result.output or "")
        self.assertEqual(result.exit_code, 0, output)
        self.assertEqual(output.strip(), "0.3.0")
        self.assertEqual(__version__, "0.3.0")
