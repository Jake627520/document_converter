"""Pinned synthetic PDF regression helpers.

Fixtures are generated at runtime from ``tests.pdf_samples`` because ``*.pdf`` is
gitignored. The lock file pins each generated PDF and each stored expected
Markdown file by SHA-256 so unnoticed fixture or snapshot edits fail the check.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

from tests import pdf_samples

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES_DIR = ROOT / "tests" / "fixtures" / "regression"
LOCK_NAME = "lock.json"
LOCK_HASH_NAME = "lock.sha256"

# Engines whose Markdown we store. ``auto`` is compared against whichever of
# these actually ran, because this Mac uses Docling's layout model while an
# offline Docling install falls back to docling-native.
STORED_ENGINES = ("docling-native", "docling")
BASELINE_ENGINE = "docling-native"


@dataclass
class MarkdownComparison:
    matched: bool
    diff: str


@dataclass
class RegressionReport:
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    checked_cases: list[str] = field(default_factory=list)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def lf_bytes(data: bytes) -> bytes:
    """Return text bytes with CRLF and CR line endings normalized to LF."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def sha256_text_file(path: Path) -> str:
    """Hash a text pin after LF normalization so a CRLF checkout still matches.

    Content changes still change the digest. PDF pins keep ``sha256_file``
    because those bytes are binary.
    """
    return sha256_bytes(lf_bytes(Path(path).read_bytes()))


def write_utf8_lf(path: Path, text: str) -> None:
    """Write UTF-8 text with LF newlines. Path.write_text uses CRLF on Windows."""
    Path(path).write_text(text, encoding="utf-8", newline="\n")


def canonical_markdown(text: str | None) -> str:
    """Normalize newlines and a single trailing newline so stored files match."""
    value = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if value.endswith("\n"):
        value = value[:-1]
    return value


def text_diff(
    expected: str,
    actual: str,
    *,
    fromfile: str = "expected",
    tofile: str = "actual",
) -> str:
    # Keep line endings: with lineterm set, difflib only terminates the header
    # lines, so lines without their own newline would run together.
    expected_lines = (canonical_markdown(expected) + "\n").splitlines(keepends=True)
    actual_lines = (canonical_markdown(actual) + "\n").splitlines(keepends=True)
    return "".join(
        difflib.unified_diff(
            expected_lines,
            actual_lines,
            fromfile=fromfile,
            tofile=tofile,
            lineterm="\n",
        )
    )


def compare_markdown(
    expected: str,
    actual: str,
    *,
    fromfile: str = "expected",
    tofile: str = "actual",
) -> MarkdownComparison:
    if canonical_markdown(expected) == canonical_markdown(actual):
        return MarkdownComparison(matched=True, diff="")
    return MarkdownComparison(
        matched=False,
        diff=text_diff(expected, actual, fromfile=fromfile, tofile=tofile),
    )


def missing_pages(markdown: str | None, pages: Sequence[Mapping[str, Any]]) -> list[int]:
    """Return page numbers whose marker text is entirely absent from the Markdown."""
    haystack = canonical_markdown(markdown)
    missing: list[int] = []
    for page in pages:
        markers = [str(marker) for marker in page.get("markers", []) if str(marker)]
        if not markers:
            continue
        if not any(marker in haystack for marker in markers):
            missing.append(int(page["number"]))
    return missing


def load_lock(fixtures_dir: Path) -> dict[str, Any]:
    path = Path(fixtures_dir) / LOCK_NAME
    return json.loads(path.read_text(encoding="utf-8"))


def dump_lock(lock: Mapping[str, Any]) -> str:
    return json.dumps(lock, indent=2, ensure_ascii=False) + "\n"


def generate_case_pdf(case: Mapping[str, Any], path: Path) -> Path:
    builder_name = str(case["builder"])
    builder = getattr(pdf_samples, builder_name, None)
    if not callable(builder):
        raise ValueError(f"Unknown PDF builder: {builder_name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    return builder(path)


def _native_available() -> bool:
    try:
        import docling.pipeline.native_pdf_pipeline  # noqa: F401
        import docling_parse  # noqa: F401
        return True
    except Exception:
        return False


def verify_fixture_tree(
    fixtures_dir: Path,
    generated: Mapping[str, Path] | None = None,
) -> list[str]:
    """Return failure messages for lock, expected-file, or generated-PDF drift."""
    fixtures_dir = Path(fixtures_dir)
    failures: list[str] = []
    lock_path = fixtures_dir / LOCK_NAME
    sidecar = fixtures_dir / LOCK_HASH_NAME
    if not lock_path.is_file():
        return [f"missing lock file: {lock_path}"]
    if not sidecar.is_file():
        failures.append(f"missing lock hash sidecar: {sidecar}")
    else:
        pinned = sidecar.read_text(encoding="utf-8").strip()
        actual = sha256_text_file(lock_path)
        if actual != pinned:
            failures.append(
                f"lock.json sha256 mismatch: expected {pinned}, got {actual}"
            )
    try:
        lock = load_lock(fixtures_dir)
    except (OSError, json.JSONDecodeError) as exc:
        failures.append(f"lock.json could not be read: {exc}")
        return failures

    cases = lock.get("cases") or []
    generated_pdfs = dict(generated or {})
    tmp: tempfile.TemporaryDirectory[str] | None = None
    if generated is None:
        tmp = tempfile.TemporaryDirectory()
        folder = Path(tmp.name)
        for case in cases:
            generated_pdfs[case["id"]] = generate_case_pdf(
                case, folder / f"{case['id']}.pdf"
            )
    try:
        for case in cases:
            case_id = case["id"]
            pdf_path = generated_pdfs.get(case_id)
            if pdf_path is None:
                failures.append(f"{case_id}: generated PDF missing for hash check")
            else:
                digest = sha256_file(Path(pdf_path))
                expected_hash = case.get("pdf_sha256")
                if digest != expected_hash:
                    failures.append(
                        f"{case_id}: generated PDF sha256 mismatch: "
                        f"expected {expected_hash}, got {digest}"
                    )
            pages = case.get("pages") or []
            for engine, spec in (case.get("expected") or {}).items():
                rel = spec["file"]
                expected_path = fixtures_dir / rel
                if not expected_path.is_file():
                    failures.append(f"{case_id}/{engine}: missing expected file {rel}")
                    continue
                digest = sha256_text_file(expected_path)
                if digest != spec.get("sha256"):
                    failures.append(
                        f"{case_id}/{engine}: expected Markdown {rel} sha256 mismatch: "
                        f"expected {spec.get('sha256')}, got {digest}"
                    )
                lost = missing_pages(expected_path.read_text(encoding="utf-8"), pages)
                if lost:
                    page_list = ", ".join(str(number) for number in lost)
                    failures.append(
                        f"{case_id}/{engine}: expected Markdown missing page {page_list}"
                    )
    finally:
        if tmp is not None:
            tmp.cleanup()
    return failures


def _convert_markdown(pdf: Path, engine: str) -> tuple[str, str]:
    from document_converter.pipeline import convert_one

    result = convert_one(pdf, engine, "none")
    return result.engine, result.markdown or ""


def _expected_text(fixtures_dir: Path, spec: Mapping[str, Any]) -> str:
    return (fixtures_dir / spec["file"]).read_text(encoding="utf-8")


def _write_expected(path: Path, markdown: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = canonical_markdown(markdown)
    write_utf8_lf(path, text + "\n")


def update_expected_output(fixtures_dir: Path) -> RegressionReport:
    """Rewrite expected Markdown from current conversion. Never called implicitly."""
    fixtures_dir = Path(fixtures_dir)
    report = RegressionReport()
    hash_failures = verify_fixture_tree(fixtures_dir)
    # During the first write, expected files may be absent; PDF and lock hashes
    # still have to match so --update cannot hide fixture drift.
    blocking = [
        item
        for item in hash_failures
        if "missing expected file" not in item and "expected Markdown" not in item
    ]
    if blocking:
        report.failures.extend(blocking)
        return report
    if not _native_available():
        report.failures.append("docling-native is required to update PDF regression output")
        return report

    lock = load_lock(fixtures_dir)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for case in lock["cases"]:
            case_id = case["id"]
            pdf = generate_case_pdf(case, folder / f"{case_id}.pdf")
            expected = case.setdefault("expected", {})
            native_engine, native_md = _convert_markdown(pdf, BASELINE_ENGINE)
            if native_engine != BASELINE_ENGINE:
                report.failures.append(
                    f"{case_id}: docling-native conversion used {native_engine}"
                )
                continue
            native_rel = expected.get(BASELINE_ENGINE, {}).get(
                "file", f"expected/{case_id}.docling-native.md"
            )
            _write_expected(fixtures_dir / native_rel, native_md)
            expected[BASELINE_ENGINE] = {
                "file": native_rel,
                "sha256": sha256_text_file(fixtures_dir / native_rel),
            }
            try:
                used, docling_md = _convert_markdown(pdf, "docling")
            except Exception as exc:
                report.notes.append(
                    f"{case_id}: kept existing docling expected output; "
                    f"docling conversion failed: {exc}"
                )
            else:
                if used != "docling":
                    report.notes.append(
                        f"{case_id}: kept existing docling expected output; "
                        f"docling conversion used {used}"
                    )
                else:
                    docling_rel = expected.get("docling", {}).get(
                        "file", f"expected/{case_id}.docling.md"
                    )
                    _write_expected(fixtures_dir / docling_rel, docling_md)
                    expected["docling"] = {
                        "file": docling_rel,
                        "sha256": sha256_text_file(fixtures_dir / docling_rel),
                    }
            report.checked_cases.append(case_id)
            report.notes.append(f"updated {case_id}")

    if report.failures:
        return report
    lock_path = fixtures_dir / LOCK_NAME
    write_utf8_lf(lock_path, dump_lock(lock))
    write_utf8_lf(fixtures_dir / LOCK_HASH_NAME, sha256_text_file(lock_path) + "\n")
    return report


def run_regression(fixtures_dir: Path) -> RegressionReport:
    fixtures_dir = Path(fixtures_dir)
    report = RegressionReport()
    report.failures.extend(verify_fixture_tree(fixtures_dir))
    # Hash or snapshot-integrity failures stop the run before conversion so a
    # tampered fixture cannot be compared against a drifted expected file.
    if any("sha256" in item or "missing lock" in item or "missing expected file" in item for item in report.failures):
        return report
    if not _native_available():
        report.failures.append(
            "docling-native is required for PDF regression conversion checks"
        )
        return report

    lock = load_lock(fixtures_dir)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for case in lock["cases"]:
            case_id = case["id"]
            report.checked_cases.append(case_id)
            pdf = generate_case_pdf(case, folder / f"{case_id}.pdf")
            expected_map = case.get("expected") or {}
            pages = case.get("pages") or []

            checks: list[tuple[str, str, str]] = []
            try:
                native_used, native_md = _convert_markdown(pdf, BASELINE_ENGINE)
            except Exception as exc:
                report.failures.append(f"{case_id}/docling-native: conversion failed: {exc}")
            else:
                if native_used != BASELINE_ENGINE:
                    report.failures.append(
                        f"{case_id}/docling-native: expected engine docling-native, got {native_used}"
                    )
                else:
                    checks.append((BASELINE_ENGINE, BASELINE_ENGINE, native_md))

            try:
                auto_used, auto_md = _convert_markdown(pdf, "auto")
            except Exception as exc:
                report.failures.append(f"{case_id}/auto: conversion failed: {exc}")
            else:
                if auto_used not in expected_map:
                    report.failures.append(
                        f"{case_id}/auto: engine {auto_used} has no pinned expected Markdown"
                    )
                else:
                    checks.append(("auto", auto_used, auto_md))
                    report.notes.append(f"{case_id}/auto used {auto_used}")

            for label, engine, markdown in checks:
                spec = expected_map.get(engine)
                if spec is None:
                    report.failures.append(
                        f"{case_id}/{label}: no expected Markdown pinned for engine {engine}"
                    )
                    continue
                comparison = compare_markdown(
                    _expected_text(fixtures_dir, spec),
                    markdown,
                    fromfile=f"{case_id}/{engine} expected",
                    tofile=f"{case_id}/{label} actual",
                )
                lost = missing_pages(markdown, pages)
                if not comparison.matched:
                    report.failures.append(
                        f"{case_id}/{label}: Markdown differs from expected {engine} output\n"
                        f"{comparison.diff}"
                    )
                if lost:
                    page_list = ", ".join(str(number) for number in lost)
                    report.failures.append(
                        f"{case_id}/{label}: missing page {page_list}"
                    )
                if comparison.matched and not lost:
                    report.notes.append(f"OK {case_id}/{label} via {engine}")
    return report
