"""Fresh-process checks against a frozen office-ocr .app.

Existing OfficeOcr release tests launch the launcher from a venv, so they miss
the frozen first-request import failure. Set OFFICE_OCR_FROZEN_APP to the
executable inside Document Converter.app (Contents/MacOS/Document Converter)
to run these. conftest leaves this module out of collection when unset (CI
fails on skips); the class is also gated so an explicit path collects nothing.
"""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from office_samples import write_docx
from pdf_samples import write_scanned_pdf, write_text_pdf

FROZEN_APP = os.environ.get("OFFICE_OCR_FROZEN_APP", "").strip()

# Defined only when the frozen executable path is set, so an explicit
# pytest path never reports these as skipped (CI fails on any SKIPPED line).
if FROZEN_APP:

    class OfficeOcrFrozenFirstRequestTests(unittest.TestCase):
        """Each case starts a new frozen process so the first request is cold."""

        def _start(self):
            app = Path(FROZEN_APP)
            self.assertTrue(app.is_file(), f"frozen executable missing: {app}")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            base = f"http://127.0.0.1:{port}"
            process = subprocess.Popen(
                [str(app), "--no-browser", "--port", str(port)],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            try:
                for _ in range(400):
                    try:
                        with urlopen(base, timeout=0.5):
                            return process, base
                    except OSError:
                        if process.poll() is not None:
                            output = process.communicate()[0]
                            raise RuntimeError(f"frozen app exited: {process.returncode}\n{output}")
                        time.sleep(0.1)
                process.terminate()
                process.wait(timeout=10)
                raise RuntimeError("frozen app did not start")
            except Exception:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except Exception:
                        process.kill()
                        process.wait(timeout=5)
                raise

        def _stop(self, process: subprocess.Popen):
            process.terminate()
            try:
                process.communicate(timeout=15)
            except Exception:
                process.kill()
                process.communicate(timeout=5)

        def _convert(self, base: str, filename: str, data: bytes, target: str = "md"):
            boundary = "frozen-first-request-boundary"
            body = (
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"target\"\r\n\r\n{target}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; "
                f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode() + data + f"\r\n--{boundary}--\r\n".encode()
            request = Request(
                base + "/convert",
                data=body,
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
            try:
                with urlopen(request, timeout=180) as response:
                    return response.status, response.read()
            except HTTPError as exc:
                return exc.code, exc.read()

        def test_first_request_text_layer_pdf_succeeds(self):
            with tempfile.TemporaryDirectory() as temp:
                pdf = write_text_pdf(Path(temp) / "sample.pdf").read_bytes()
                docx = write_docx(Path(temp) / "report.docx", ["季度報告", "第二段"]).read_bytes()
            process, base = self._start()
            try:
                status, body = self._convert(base, "sample.pdf", pdf)
                self.assertEqual(status, 200, body.decode("utf-8", "replace"))
                self.assertIn(b"readable text stream", body)

                status, body = self._convert(base, "sample-again.pdf", pdf)
                self.assertEqual(status, 200, body.decode("utf-8", "replace"))
                self.assertIn(b"readable text stream", body)

                status, body = self._convert(base, "report.docx", docx)
                self.assertEqual(status, 200, body.decode("utf-8", "replace"))
                self.assertEqual(body.decode().split(), ["季度報告", "第二段"])
            finally:
                self._stop(process)

        def test_first_request_scanned_pdf_reaches_ocr_without_detector_error(self):
            """Scanned PDFs also enter DoclingNativePdfEngine first (same layout import), then OCR.

            The synthetic scan is a blank image, so Vision typically returns no text (422).
            The regression is an ImportError naming document_converter.detector on that first hit.
            """
            with tempfile.TemporaryDirectory() as temp:
                scan = write_scanned_pdf(Path(temp) / "scan.pdf").read_bytes()
            process, base = self._start()
            try:
                status, body = self._convert(base, "scan.pdf", scan)
                text = body.decode("utf-8", "replace")
                self.assertIn(status, (200, 422), text)
                self.assertNotIn("document_converter.detector", text)
                self.assertNotIn("缺少轉換", text)
                self.assertNotIn("lacks a component", text.lower())
            finally:
                self._stop(process)

        def test_first_request_image_uses_ocr(self):
            """Images skip pdf.layout; still verify a cold process accepts them."""
            from ocr_samples import CHINESE, ENGLISH, page, squeezed

            image = io.BytesIO()
            page().save(image, format="PNG")
            process, base = self._start()
            try:
                status, body = self._convert(base, "page.png", image.getvalue())
                self.assertEqual(status, 200, body.decode("utf-8", "replace"))
                text = squeezed(body.decode())
                self.assertIn(squeezed(ENGLISH).lower(), text.lower())
                self.assertIn(CHINESE, text)
            finally:
                self._stop(process)

        def test_diagnostics_report_office_ocr_without_forbidden_modules(self):
            app = Path(FROZEN_APP)
            result = subprocess.run(
                [str(app), "--diagnostics"],
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            )
            diagnostic = json.loads(result.stdout)
            self.assertEqual(diagnostic["profile"], "office-ocr")
            self.assertEqual(diagnostic["forbidden_loaded"], [])
            self.assertTrue(diagnostic.get("frozen"))


if __name__ == "__main__":
    unittest.main()
