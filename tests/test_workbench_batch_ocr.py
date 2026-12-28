"""Workbench batch preview, OCR cleanup flag, copy/i18n, and Obsidian ZIP export."""

from __future__ import annotations

import io
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from document_converter.models import ConversionResult
from document_converter.obsidian_export import build_obsidian_zip, safe_zip_member
from document_converter.web_security import CSP_DIRECTIVES

try:
    from fastapi.testclient import TestClient
    from document_converter import web_app
except ImportError:
    TestClient = None
    web_app = None


OCR_MARKDOWN = "\n\n<!-- page -->\n\n".join(
    f"Journal of Examples\n\nThe algo-\nrithm continues on page {index}.\n\n- {index} -"
    for index in range(1, 5)
)


@unittest.skipIf(TestClient is None, "install the optional web extra to run web tests")
class WorkbenchBatchOcrTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(web_app.app, headers={"host": "127.0.0.1"})

    def test_page_exposes_clean_ocr_copy_markdown_and_batch_preview_hooks(self):
        page = self.client.get("/?lang=zh-TW").text
        self.assertIn('id="clean-ocr"', page)
        self.assertIn('name="clean_ocr"', page)
        self.assertIn("清理 OCR 雜訊", page)
        self.assertIn("複製 Markdown", page)
        self.assertIn("已複製", page)
        self.assertIn("doc_conv_prefs_v1", page)
        self.assertIn("unzipEntries", page)
        self.assertIn("selectBatchItem", page)
        self.assertIn("download-obsidian-zip", page)
        self.assertIn("並排預覽", page)
        self.assertIn("sandbox=\"\"", page)
        self.assertNotIn("allow-scripts", page)
        self.assertNotIn("unsafe-eval", page)
        csp = self.client.get("/").headers["content-security-policy"]
        self.assertEqual(csp, CSP_DIRECTIVES)
        self.assertNotIn("unsafe-eval", csp)

    def test_new_labels_exist_in_every_language(self):
        keys = (
            "copy_btn",
            "copied_btn",
            "clean_ocr_label",
            "clean_ocr_hint",
            "obsidian_zip_label",
            "obsidian_zip_hint",
            "download_obsidian_zip",
            "download_selected",
            "result_select_aria",
        )
        for locale in ("zh-TW", "zh-CN", "en"):
            table = web_app.TRANSLATIONS[locale]
            for key in keys:
                self.assertTrue(table[key].strip(), (locale, key))
        self.assertEqual(web_app.TRANSLATIONS["zh-TW"]["copy_btn"], "複製 Markdown")
        self.assertEqual(web_app.TRANSLATIONS["zh-CN"]["copy_btn"], "复制 Markdown")
        self.assertEqual(web_app.TRANSLATIONS["en"]["copy_btn"], "Copy Markdown")
        self.assertEqual(web_app.TRANSLATIONS["zh-TW"]["copied_btn"], "已複製")
        self.assertEqual(web_app.TRANSLATIONS["en"]["copied_btn"], "Copied")

    def test_clean_ocr_form_field_is_opt_in(self):
        def fake_convert(path, engine_name, image_mode):
            return ConversionResult(source=Path(path), engine="mock", markdown=OCR_MARKDOWN)

        with patch.object(web_app, "convert_one", side_effect=fake_convert):
            default = self.client.post(
                "/convert",
                data={"target": "md"},
                files={"files": ("scan.md", b"ignored", "text/markdown")},
            )
            cleaned = self.client.post(
                "/convert",
                data={"target": "md", "clean_ocr": "true"},
                files={"files": ("scan.md", b"ignored", "text/markdown")},
            )
        self.assertEqual(default.status_code, 200)
        self.assertEqual(cleaned.status_code, 200)
        self.assertIn("Journal of Examples", default.content.decode("utf-8"))
        self.assertNotIn("Journal of Examples", cleaned.content.decode("utf-8"))
        self.assertIn("algorithm continues", cleaned.content.decode("utf-8"))

    def test_batch_zip_still_returns_named_markdown_files(self):
        response = self.client.post(
            "/convert",
            data={"target": "md"},
            files=[
                ("files", ("one.md", b"# One\n", "text/markdown")),
                ("files", ("two.md", b"# Two\n", "text/markdown")),
            ],
        )
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
            self.assertEqual(bundle.namelist(), ["one.md", "two.md"])
            self.assertIn("# One", bundle.read("one.md").decode("utf-8"))

    def test_obsidian_zip_includes_frontmatter_and_safe_assets(self):
        def fake_convert(path, engine_name, image_mode):
            return ConversionResult(
                source=Path(path),
                engine="mock",
                markdown="![pic](images/pic.png)\n",
                assets={"images/pic.png": b"png-bytes", "../escape.png": b"nope"},
            )

        with patch.object(web_app, "convert_one", side_effect=fake_convert):
            response = self.client.post(
                "/convert",
                data={"target": "md", "obsidian_zip": "true"},
                files=[
                    ("files", ("Head Lamp.md", b"ignored", "text/markdown")),
                    ("files", ("Head Lamp.md", b"ignored", "text/markdown")),
                ],
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("obsidian-vault.zip", response.headers["content-disposition"])
        with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
            names = bundle.namelist()
            self.assertTrue(all(safe_zip_member(name) == name for name in names))
            self.assertFalse(any(".." in name or name.startswith("/") for name in names))
            markdown_names = [name for name in names if name.endswith(".md")]
            self.assertEqual(len(markdown_names), 2)
            body = bundle.read(markdown_names[0]).decode("utf-8")
            self.assertTrue(body.startswith("---\n"))
            self.assertIn("assets/", body)
            self.assertTrue(any(name.startswith("assets/") and name.endswith("pic.png") for name in names))

    def test_obsidian_zip_json_errors_do_not_leak_temp_paths(self):
        response = self.client.post(
            "/convert",
            data={"target": "md", "obsidian_zip": "true"},
            files={"files": ("payload.exe", b"ignored", "application/octet-stream")},
        )
        self.assertEqual(response.status_code, 400)
        payload = response.json()
        dumped = str(payload)
        self.assertNotIn("/tmp", dumped)
        self.assertNotIn("document-converter-", dumped)


class ObsidianExportSafetyTests(unittest.TestCase):
    def test_zip_slip_members_are_rejected(self):
        self.assertIsNone(safe_zip_member("../secret.md"))
        self.assertIsNone(safe_zip_member("/tmp/abs.md"))
        self.assertIsNone(safe_zip_member("assets/../../x.png"))
        self.assertEqual(safe_zip_member("assets/doc/pic.png"), "assets/doc/pic.png")
        archive = build_obsidian_zip(
            [
                ("../escape.md", b"nope"),
                ("notes.md", b"# Safe\n"),
                ("assets/notes/pic.png", b"png"),
            ]
        )
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            self.assertEqual(bundle.namelist(), ["notes.md", "assets/notes/pic.png"])


class LayoutCleanupBenchmarkTests(unittest.TestCase):
    def test_scorecard_is_deterministic_and_passing(self):
        from benchmarks.score_layout_cleanup import score_layout_cleanup

        first = score_layout_cleanup()
        second = score_layout_cleanup()
        self.assertEqual(first["scores"], second["scores"])
        self.assertTrue(first["passed"], first)
        self.assertEqual(first["overall"], 1.0)


if __name__ == "__main__":
    unittest.main()
