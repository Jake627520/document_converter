"""Import isolation for document_converter.pdf under office-ocr exclusions.

The office-ocr release excludes document_converter.detector. Text-layer PDF
conversion only needs document_converter.pdf.layout, but an eager package
__init__ that imports page_analyzer pulls detector in and breaks the first
conversion in a fresh frozen process.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    return env


class PdfPackageImportIsolationTests(unittest.TestCase):
    def test_layout_import_succeeds_when_detector_is_unavailable(self):
        script = r"""
import importlib.util
import json
import sys

class BlockDetector:
    def find_spec(self, fullname, path, target=None):
        if fullname == "document_converter.detector" or fullname.startswith(
            "document_converter.detector."
        ):
            return importlib.util.spec_from_loader(fullname, loader=self)
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        raise ModuleNotFoundError(f"No module named {module.__name__!r}")

sys.meta_path.insert(0, BlockDetector())
for name in list(sys.modules):
    if name == "document_converter" or name.startswith("document_converter."):
        del sys.modules[name]

from document_converter.pdf.layout import refine_pdf_markdown

assert callable(refine_pdf_markdown), refine_pdf_markdown
assert "document_converter.detector" not in sys.modules
print(json.dumps({"ok": True, "name": refine_pdf_markdown.__name__}))
"""
        run = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            env=_subprocess_env(),
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        report = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertTrue(report["ok"])
        self.assertEqual(report["name"], "refine_pdf_markdown")

    def test_package_reexports_layout_names_without_detector(self):
        script = r"""
import importlib.util
import json
import sys

class BlockDetector:
    def find_spec(self, fullname, path, target=None):
        if fullname == "document_converter.detector" or fullname.startswith(
            "document_converter.detector."
        ):
            return importlib.util.spec_from_loader(fullname, loader=self)
        return None

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        raise ModuleNotFoundError(f"No module named {module.__name__!r}")

sys.meta_path.insert(0, BlockDetector())
for name in list(sys.modules):
    if name == "document_converter" or name.startswith("document_converter."):
        del sys.modules[name]

from document_converter.pdf import refine_pdf_markdown, refine_pdf_html
import document_converter.pdf as pdf_pkg

assert "refine_pdf_markdown" in dir(pdf_pkg)
assert "analyze_pdf_pages" in dir(pdf_pkg)
assert callable(refine_pdf_markdown) and callable(refine_pdf_html)
assert "document_converter.detector" not in sys.modules
print(json.dumps({"ok": True}))
"""
        run = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            env=_subprocess_env(),
        )
        self.assertEqual(run.returncode, 0, run.stderr or run.stdout)
        self.assertTrue(json.loads(run.stdout.strip().splitlines()[-1])["ok"])


if __name__ == "__main__":
    unittest.main()
