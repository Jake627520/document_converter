"""PDF regression checks: pinned fixtures, Markdown diffs, and missing pages."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.pdf_regression import (
    DEFAULT_FIXTURES_DIR,
    compare_markdown,
    generate_case_pdf,
    load_lock,
    missing_pages,
    run_regression,
    sha256_bytes,
    sha256_file,
    sha256_text_file,
    verify_fixture_tree,
    write_utf8_lf,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_pdf_regression.py"


def _docling_native_available() -> bool:
    try:
        import docling.pipeline.native_pdf_pipeline  # noqa: F401
        import docling_parse  # noqa: F401
        return True
    except Exception:
        return False


class PdfRegressionComparatorTests(unittest.TestCase):
    """In-memory checks that run without Docling or fixture files."""

    def test_identical_markdown_matches(self):
        result = compare_markdown("Alpha line\nBeta line\n", "Alpha line\nBeta line\n")
        self.assertTrue(result.matched)
        self.assertEqual(result.diff, "")

    def test_changed_word_is_reported_as_a_text_diff(self):
        expected = "Hello world from the converter.\n"
        actual = "Hello there from the converter.\n"
        result = compare_markdown(expected, actual, fromfile="expected", tofile="actual")
        self.assertFalse(result.matched)
        self.assertIn("Hello world from the converter.", result.diff)
        self.assertIn("Hello there from the converter.", result.diff)
        self.assertIn("--- expected", result.diff)
        self.assertIn("+++ actual", result.diff)

    def test_text_diff_keeps_each_line_on_its_own_line(self):
        from tests.pdf_regression import text_diff

        diff = text_diff("A one\n\nB two\n\nC three", "A one\n\nB changed")
        self.assertEqual(
            diff.splitlines(),
            [
                "--- expected",
                "+++ actual",
                "@@ -1,5 +1,3 @@",
                " A one",
                " ",
                "-B two",
                "-",
                "-C three",
                "+B changed",
            ],
        )

    def test_dropped_page_is_reported_as_a_missing_page(self):
        pages = [
            {"number": 1, "markers": ["P1-L1 Page one left top", "P1-R1 Page one right top"]},
            {"number": 2, "markers": ["P2-H1 Page two heading", "P2-B1 Page two body block"]},
        ]
        markdown = "P1-L1 Page one left top\n\nP1-R1 Page one right top\n"
        self.assertEqual(missing_pages(markdown, pages), [2])

    def test_page_with_any_remaining_marker_is_not_missing(self):
        pages = [
            {"number": 1, "markers": ["P1-L1 Page one left top", "P1-L2 Page one left bottom"]},
            {"number": 2, "markers": ["P2-B1 Page two body block"]},
        ]
        markdown = "P1-L2 Page one left bottom\n\nP2-B1 Page two body block\n"
        self.assertEqual(missing_pages(markdown, pages), [])


class PdfRegressionFixtureLockTests(unittest.TestCase):
    def test_generated_pdfs_match_pinned_hashes(self):
        lock = load_lock(DEFAULT_FIXTURES_DIR)
        self.assertTrue(lock["cases"], "regression lock must list at least one case")
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for case in lock["cases"]:
                with self.subTest(case=case["id"]):
                    pdf = generate_case_pdf(case, folder / f"{case['id']}.pdf")
                    self.assertEqual(sha256_file(pdf), case["pdf_sha256"])

    def test_expected_markdown_files_match_pinned_hashes(self):
        lock = load_lock(DEFAULT_FIXTURES_DIR)
        for case in lock["cases"]:
            for engine, spec in case["expected"].items():
                with self.subTest(case=case["id"], engine=engine):
                    path = DEFAULT_FIXTURES_DIR / spec["file"]
                    self.assertTrue(path.is_file(), f"missing expected Markdown: {path}")
                    self.assertEqual(sha256_text_file(path), spec["sha256"])

    def test_lock_file_hash_is_pinned(self):
        sidecar = DEFAULT_FIXTURES_DIR / "lock.sha256"
        self.assertTrue(sidecar.is_file(), "lock.sha256 sidecar is required")
        pinned = sidecar.read_text(encoding="utf-8").strip()
        self.assertEqual(sha256_text_file(DEFAULT_FIXTURES_DIR / "lock.json"), pinned)


class PdfRegressionTamperTests(unittest.TestCase):
    def _copy_fixtures(self, dest: Path) -> Path:
        shutil.copytree(DEFAULT_FIXTURES_DIR, dest)
        return dest

    def test_tampering_with_an_expected_file_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._copy_fixtures(Path(tmp) / "regression")
            lock = load_lock(fixtures)
            spec = next(iter(lock["cases"][0]["expected"].values()))
            path = fixtures / spec["file"]
            write_utf8_lf(path, path.read_text(encoding="utf-8") + "TAMPERED\n")
            failures = verify_fixture_tree(fixtures)
            self.assertTrue(failures)
            joined = "\n".join(failures)
            self.assertIn(spec["file"], joined)
            self.assertRegex(joined.lower(), r"sha-?256|hash")

    def test_tampering_with_a_generated_fixture_is_detected(self):
        lock = load_lock(DEFAULT_FIXTURES_DIR)
        case = lock["cases"][0]
        with tempfile.TemporaryDirectory() as tmp:
            pdf = generate_case_pdf(case, Path(tmp) / f"{case['id']}.pdf")
            pdf.write_bytes(pdf.read_bytes() + b"\x00")
            self.assertNotEqual(sha256_bytes(pdf.read_bytes()), case["pdf_sha256"])
            failures = verify_fixture_tree(DEFAULT_FIXTURES_DIR, generated={case["id"]: pdf})
            self.assertTrue(failures)
            joined = "\n".join(failures)
            self.assertIn(case["id"], joined)
            self.assertRegex(joined.lower(), r"sha-?256|hash")

    def test_tampering_with_the_lock_file_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._copy_fixtures(Path(tmp) / "regression")
            lock_path = fixtures / "lock.json"
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            data["cases"][0]["pdf_sha256"] = "0" * 64
            write_utf8_lf(lock_path, json.dumps(data, indent=2) + "\n")
            failures = verify_fixture_tree(fixtures)
            self.assertTrue(failures)
            self.assertRegex("\n".join(failures).lower(), r"lock|sha-?256|hash")

    def _crlf_copy(self, dest: Path) -> Path:
        fixtures = self._copy_fixtures(dest)
        text_files = [
            fixtures / "lock.json",
            fixtures / "lock.sha256",
            *sorted((fixtures / "expected").glob("*.md")),
        ]
        for path in text_files:
            lf = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            path.write_bytes(lf.replace(b"\n", b"\r\n"))
        return fixtures

    def test_crlf_line_endings_keep_text_pins(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._crlf_copy(Path(tmp) / "regression")
            self.assertEqual(verify_fixture_tree(fixtures), [])

    def test_content_tampering_is_detected_on_a_crlf_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._crlf_copy(Path(tmp) / "regression")
            lock = load_lock(fixtures)
            spec = next(iter(lock["cases"][0]["expected"].values()))
            path = fixtures / spec["file"]
            original = path.read_bytes().replace(b"\r\n", b"\n")
            tampered = original + b"TAMPERED\n"
            path.write_bytes(tampered.replace(b"\n", b"\r\n"))
            failures = verify_fixture_tree(fixtures)
            self.assertTrue(failures)
            joined = "\n".join(failures)
            self.assertIn(spec["file"], joined)
            self.assertRegex(joined.lower(), r"sha-?256|hash")

    def test_lock_content_tampering_is_detected_on_a_crlf_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._crlf_copy(Path(tmp) / "regression")
            lock_path = fixtures / "lock.json"
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            data["cases"][0]["pdf_sha256"] = "0" * 64
            write_utf8_lf(lock_path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
            crlf = lock_path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            lock_path.write_bytes(crlf)
            failures = verify_fixture_tree(fixtures)
            self.assertTrue(failures)
            self.assertRegex("\n".join(failures).lower(), r"lock|sha-?256|hash")


class PdfRegressionConversionTests(unittest.TestCase):
    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_current_output_matches_expected(self):
        report = run_regression(DEFAULT_FIXTURES_DIR)
        self.assertEqual(report.failures, [], "\n".join(report.failures))
        self.assertTrue(report.checked_cases)

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_script_passes_on_the_current_tree(self):
        completed = subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


class PdfRegressionScriptTests(unittest.TestCase):
    def _copy_fixtures(self, dest: Path) -> Path:
        shutil.copytree(DEFAULT_FIXTURES_DIR, dest)
        return dest

    def _run_script(self, fixtures: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--fixtures", str(fixtures)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_script_exits_nonzero_on_expected_output_regression(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._copy_fixtures(Path(tmp) / "regression")
            lock = load_lock(fixtures)
            case = next(item for item in lock["cases"] if item["id"] == "multi_page")
            engine = next(iter(case["expected"]))
            spec = case["expected"][engine]
            path = fixtures / spec["file"]
            original = path.read_text(encoding="utf-8")
            write_utf8_lf(
                path,
                original.replace("Page two heading", "Page two heading changed"),
            )
            spec["sha256"] = sha256_text_file(path)
            lock_path = fixtures / "lock.json"
            write_utf8_lf(lock_path, json.dumps(lock, indent=2, ensure_ascii=False) + "\n")
            write_utf8_lf(fixtures / "lock.sha256", sha256_text_file(lock_path) + "\n")
            completed = self._run_script(fixtures)
            self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            combined = completed.stdout + completed.stderr
            self.assertIn("multi_page", combined)
            self.assertTrue("---" in combined or "diff" in combined.lower() or "missing" in combined.lower())

    @unittest.skipUnless(_docling_native_available(), "docling-native is not installed")
    def test_script_reports_a_dropped_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            fixtures = self._copy_fixtures(Path(tmp) / "regression")
            lock = load_lock(fixtures)
            case = next(item for item in lock["cases"] if item["id"] == "multi_page")
            for spec in case["expected"].values():
                path = fixtures / spec["file"]
                text = path.read_text(encoding="utf-8")
                kept = "\n".join(
                    line for line in text.splitlines() if not line.startswith(("P2-", "# P2-"))
                )
                write_utf8_lf(path, kept + ("\n" if kept else ""))
                spec["sha256"] = sha256_text_file(path)
            lock_path = fixtures / "lock.json"
            write_utf8_lf(lock_path, json.dumps(lock, indent=2, ensure_ascii=False) + "\n")
            write_utf8_lf(fixtures / "lock.sha256", sha256_text_file(lock_path) + "\n")
            completed = self._run_script(fixtures)
            self.assertNotEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            combined = completed.stdout + completed.stderr
            self.assertIn("multi_page", combined)
            self.assertRegex(combined.lower(), r"missing page|page 2")


if __name__ == "__main__":
    unittest.main()
