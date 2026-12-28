"""Workbench per-page progress and side-by-side PDF preview."""

from __future__ import annotations

import time
import unittest
from pathlib import Path
from unittest.mock import patch

from document_converter.conversion_control import (
    conversion_scope,
    get_progress,
    init_progress,
    report_progress,
    update_progress,
)
from document_converter.models import ConversionResult
from document_converter.pdf.page_analyzer import PageProfile
from document_converter.pdf.page_router import PageExtraction, route_pdf_pages
from document_converter.web_security import CSP_DIRECTIVES

try:
    from fastapi.testclient import TestClient
    from document_converter import web_app
except ImportError:
    TestClient = None
    web_app = None


class ProgressStoreTests(unittest.TestCase):
    def test_progress_updates_are_thread_safe_snapshots_without_paths(self):
        init_progress("job-progress", stage="queued", filename="/tmp/secret/scan.pdf")
        update_progress(
            "job-progress",
            stage="ocr",
            file_index=1,
            total_files=1,
            current_page=3,
            total_pages=12,
            filename="C:\\\\uploads\\\\scan.pdf",
        )
        snapshot = get_progress("job-progress")
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        self.assertEqual(snapshot["current_page"], 3)
        self.assertEqual(snapshot["total_pages"], 12)
        self.assertEqual(snapshot["filename"], "scan.pdf")
        self.assertNotIn("/", snapshot["filename"])
        self.assertNotIn("\\", snapshot["filename"])

    def test_report_progress_is_a_noop_without_a_bound_job(self):
        report_progress(stage="ocr", current_page=1, total_pages=2)
        self.assertIsNone(get_progress("missing-job"))

    def test_page_router_reports_each_page(self):
        profiles = [
            PageProfile(page_number=1, classification="text_based"),
            PageProfile(page_number=2, classification="blank"),
        ]

        def native(path: Path, page_number: int) -> PageExtraction:
            return PageExtraction(text="hello", markdown="hello", engine="pypdf")

        init_progress("job-pages")
        with conversion_scope(job_id="job-pages"):
            route_pdf_pages(Path("unused.pdf"), profiles=profiles, native_handler=native)
        snapshot = get_progress("job-pages")
        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        self.assertEqual(snapshot["current_page"], 2)
        self.assertEqual(snapshot["total_pages"], 2)
        self.assertEqual(snapshot["stage"], "pdf-pages")


@unittest.skipIf(TestClient is None, "install the optional web extra to run web tests")
class WorkbenchStatusAndPreviewTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(web_app.app, headers={"host": "127.0.0.1"})

    def test_status_endpoint_returns_progress_json_and_is_admission_exempt(self):
        event = web_app._register_job("job-status")
        try:
            update_progress(
                "job-status",
                stage="ocr",
                file_index=1,
                total_files=1,
                current_page=3,
                total_pages=12,
                filename="scan.pdf",
            )
            response = self.client.get("/status/job-status")
            self.assertEqual(response.status_code, 200)
            payload = response.json()
            self.assertEqual(payload["job_id"], "job-status")
            self.assertEqual(payload["current_page"], 3)
            self.assertEqual(payload["total_pages"], 12)
            self.assertEqual(payload["filename"], "scan.pdf")
            self.assertNotIn("path", payload)
            missing = self.client.get("/status/does-not-exist")
            self.assertEqual(missing.status_code, 404)
            self.assertTrue(web_app._admission_exempt("/status/job-status"))
            self.assertTrue(web_app._admission_exempt("/health"))
            self.assertFalse(event.is_set())
        finally:
            web_app._drop_job("job-status")

    def test_convert_records_progress_for_the_running_job(self):
        seen = {}

        def fake_convert(path, engine_name, image_mode):
            report_progress(stage="ocr", current_page=2, total_pages=5, filename="paper.pdf")
            snapshot = get_progress("job-live")
            seen["snapshot"] = snapshot
            time.sleep(0.01)
            return ConversionResult(source=Path(path), engine="text_direct", markdown="hello\n", text="hello\n")

        with patch.object(web_app, "convert_one", side_effect=fake_convert):
            response = self.client.post(
                "/convert",
                data={"target": "md", "job_id": "job-live"},
                files={"files": ("notes.md", b"hello", "text/markdown")},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(seen["snapshot"]["current_page"], 2)
        self.assertEqual(seen["snapshot"]["total_pages"], 5)
        self.assertEqual(seen["snapshot"]["filename"], "paper.pdf")
        self.assertIsNone(get_progress("job-live"))

    def test_csp_allows_blob_frames_without_relaxing_other_directives(self):
        response = self.client.get("/")
        csp = response.headers["content-security-policy"]
        self.assertEqual(csp, CSP_DIRECTIVES)
        self.assertIn("frame-src 'self' blob: data:", csp)
        self.assertIn("child-src 'self' blob:", csp)
        self.assertNotIn("unsafe-eval", csp)
        self.assertNotIn("https:", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertIn("object-src 'none'", csp)

    def test_page_includes_progress_polling_and_side_by_side_preview_markup(self):
        page = self.client.get("/?lang=zh-TW").text
        self.assertIn('id="progress-wrap"', page)
        self.assertIn('id="progress-fill"', page)
        self.assertIn("/status/", page)
        self.assertIn("800", page)
        self.assertIn('id="pdf-preview-frame"', page)
        self.assertIn('id="preview-layout-toggle"', page)
        self.assertIn("URL.createObjectURL", page)
        self.assertIn("URL.revokeObjectURL", page)
        self.assertIn("並排預覽", page)
        self.assertIn("單欄預覽", page)
        self.assertIn('sandbox=""', page)
        self.assertNotIn("cdn.", page.lower())
        self.assertNotIn("unsafe-eval", page)

    def test_progress_and_preview_strings_exist_in_every_language(self):
        for locale in ("zh-TW", "zh-CN", "en"):
            table = web_app.TRANSLATIONS[locale]
            for key in (
                "status_page_progress",
                "preview_side_by_side",
                "preview_single_pane",
                "preview_original",
            ):
                self.assertTrue(table[key].strip(), (locale, key))
            self.assertIn("{page}", table["status_page_progress"])
            self.assertIn("{total}", table["status_page_progress"])
            self.assertIn("{s}", table["status_page_progress"])
        self.assertEqual(web_app.TRANSLATIONS["zh-TW"]["preview_side_by_side"], "並排預覽")
        self.assertEqual(web_app.TRANSLATIONS["zh-CN"]["preview_side_by_side"], "并排预览")
        self.assertEqual(web_app.TRANSLATIONS["en"]["preview_side_by_side"], "Side-by-side")
        self.assertEqual(web_app.TRANSLATIONS["zh-TW"]["preview_single_pane"], "單欄預覽")
        self.assertEqual(web_app.TRANSLATIONS["en"]["preview_single_pane"], "Single pane")


if __name__ == "__main__":
    unittest.main()
