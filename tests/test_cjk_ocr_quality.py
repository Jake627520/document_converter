"""Synthetic CJK OCR and digital extraction quality tests (Issue #6).

Covers:
1. Traditional Chinese script preservation (no accidental 繁 -> 简 conversion)
2. Simplified Chinese script preservation (no accidental 简 -> 繁 conversion)
3. Mixed Chinese / English extraction
4. Chinese table cell retention
5. Rotated and low-resolution synthetic scanned pages
6. Unicode normalization (NFC / NFD / NFKC) and CER calculation
7. Benchmark manifest integration for all CJK synthetic builders

All fixtures are generated synthetically at runtime into temporary directories.
Real neural OCR model runs live in ``tests/test_docling_ocr_models.py``.
"""
from __future__ import annotations

import json
import unicodedata
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader

from benchmarks.metrics import character_error_rate, normalize_unicode
from benchmarks.run_benchmark import (
    DEFAULT_MANIFEST,
    EngineSpec,
    _build_case_pdf,
    run_benchmark,
)
from document_converter.detector import inspect_pdf
from document_converter.engines.base import Engine
from document_converter.engines.docling_native_engine import DoclingNativePdfEngine
from document_converter.models import ConversionResult, ImageMode
from tests import ocr_samples, pdf_samples

# Pairs of (Traditional, Simplified) glyphs that must never be silently rewritten into each other.
TRAD_SIMP_PAIRS: tuple[tuple[str, str], ...] = (
    ("繁", "繁"),  # control: identical in both
    ("體", "体"),
    ("國", "国"),
    ("數", "数"),
    ("據", "据"),
    ("測", "测"),
    ("試", "试"),
    ("報", "报"),
    ("統", "统"),
    ("營", "营"),
    ("運", "运"),
    ("質", "质"),
    ("驗", "验"),
    ("證", "证"),
)
DISTINCT_TRAD_SIMP_PAIRS: tuple[tuple[str, str], ...] = tuple(
    (t, s) for t, s in TRAD_SIMP_PAIRS if t != s
)

TRADITIONAL_SAMPLE = "".join(ocr_samples.TRADITIONAL_CHINESE_LINES)
SIMPLIFIED_SAMPLE = "".join(ocr_samples.SIMPLIFIED_CHINESE_LINES)


def _native_pdf_available() -> bool:
    try:
        import docling.pipeline.native_pdf_pipeline  # noqa: F401
        import docling_parse  # noqa: F401
        return True
    except Exception:
        return False


# These digital CJK checks convert through docling-native. The Linux and
# Windows jobs that omit Docling have no native PDF reader, so skip rather
# than fail when that engine is absent.
requires_native_pdf = pytest.mark.skipif(
    not _native_pdf_available(),
    reason="docling-native is not installed",
)


class _EchoEngine(Engine):
    """Offline deterministic engine returning configured text per case ID."""

    name = "offline-echo"

    def __init__(self, responses: dict[str, str]):
        self._responses = responses

    def convert(self, path: Path, image_mode: ImageMode) -> ConversionResult:
        text = self._responses.get(path.stem, "")
        return ConversionResult(
            source=path,
            engine=self.name,
            markdown=text,
            text=text,
        )


def _extract_pypdf_text(pdf_path: Path) -> str:
    reader = PdfReader(str(pdf_path))
    return "".join(page.extract_text() or "" for page in reader.pages).strip()


# --- 1. Traditional Chinese ---


@requires_native_pdf
def test_traditional_chinese_digital_preserves_glyphs_and_zero_cer(tmp_path: Path):
    pdf_path = pdf_samples.write_traditional_chinese_pdf(
        tmp_path / "zh_hant.pdf",
        text=TRADITIONAL_SAMPLE,
    )
    assert inspect_pdf(pdf_path).classification == "text_based"

    pypdf_text = _extract_pypdf_text(pdf_path)
    native_text = (DoclingNativePdfEngine().convert(pdf_path, "none").text or "").strip()

    for extracted in (pypdf_text, native_text):
        assert character_error_rate(TRADITIONAL_SAMPLE, extracted) == 0.0
        for trad_ch, simp_ch in DISTINCT_TRAD_SIMP_PAIRS:
            assert trad_ch in extracted, f"Missing Traditional glyph {trad_ch!r}"
            assert simp_ch not in extracted, f"Unexpected Simplified glyph {simp_ch!r} in Traditional output"


def test_traditional_chinese_scanned_builder_produces_scanned_pdf(tmp_path: Path):
    image = ocr_samples.traditional_chinese_page()
    assert image.mode == "RGB"
    pdf_path = tmp_path / "zh_hant_scan.pdf"
    image.save(pdf_path, "PDF", resolution=300.0)
    assert inspect_pdf(pdf_path).classification == "scanned"


# --- 2. Simplified Chinese ---


@requires_native_pdf
def test_simplified_chinese_digital_preserves_glyphs_and_zero_cer(tmp_path: Path):
    pdf_path = pdf_samples.write_simplified_chinese_pdf(
        tmp_path / "zh_hans.pdf",
        text=SIMPLIFIED_SAMPLE,
    )
    assert inspect_pdf(pdf_path).classification == "text_based"

    pypdf_text = _extract_pypdf_text(pdf_path)
    native_text = (DoclingNativePdfEngine().convert(pdf_path, "none").text or "").strip()

    for extracted in (pypdf_text, native_text):
        assert character_error_rate(SIMPLIFIED_SAMPLE, extracted) == 0.0
        for trad_ch, simp_ch in DISTINCT_TRAD_SIMP_PAIRS:
            assert simp_ch in extracted, f"Missing Simplified glyph {simp_ch!r}"
            assert trad_ch not in extracted, f"Unexpected Traditional glyph {trad_ch!r} in Simplified output"


def test_simplified_chinese_scanned_builder_produces_scanned_pdf(tmp_path: Path):
    image = ocr_samples.simplified_chinese_page()
    assert image.mode == "RGB"
    pdf_path = tmp_path / "zh_hans_scan.pdf"
    image.save(pdf_path, "PDF", resolution=300.0)
    assert inspect_pdf(pdf_path).classification == "scanned"


# --- 3. Mixed Chinese / English ---


@requires_native_pdf
def test_mixed_cjk_english_digital_retains_both_scripts(tmp_path: Path):
    ground_truth = pdf_samples.DEFAULT_MIXED_CJK_EN_TEXT
    pdf_path = pdf_samples.write_mixed_cjk_english_pdf(
        tmp_path / "mixed_zh_en.pdf",
        text=ground_truth,
    )
    assert inspect_pdf(pdf_path).classification == "text_based"

    pypdf_text = _extract_pypdf_text(pdf_path)
    native_text = (DoclingNativePdfEngine().convert(pdf_path, "none").text or "").strip()

    for extracted in (pypdf_text, native_text):
        assert character_error_rate(ground_truth, extracted) == 0.0
        for token in ("Q4", "財務報表", "Revenue", "成長", "15%", "API", "Latency", "200ms"):
            assert token in extracted


def test_mixed_cjk_english_scanned_builder_produces_scanned_pdf(tmp_path: Path):
    image = ocr_samples.mixed_cjk_english_page()
    assert image.mode == "RGB"
    pdf_path = tmp_path / "mixed_scan.pdf"
    image.save(pdf_path, "PDF", resolution=300.0)
    assert inspect_pdf(pdf_path).classification == "scanned"


# --- 4. Chinese Table ---


@requires_native_pdf
def test_chinese_table_digital_retains_all_cells(tmp_path: Path):
    rows = pdf_samples.DEFAULT_CJK_TABLE_ROWS
    pdf_path = pdf_samples.write_cjk_table_pdf(tmp_path / "zh_table.pdf", rows=rows)
    assert inspect_pdf(pdf_path).classification == "text_based"

    expected_cells = [cell for row in rows for cell in row]
    ground_truth = "\n".join(" ".join(row) for row in rows)

    pypdf_text = _extract_pypdf_text(pdf_path)
    native_result = DoclingNativePdfEngine().convert(pdf_path, "none")
    native_text = (native_result.text or "").strip()

    for extracted in (pypdf_text, native_text):
        for cell in expected_cells:
            assert cell in extracted, f"Table cell {cell!r} lost during extraction"

    assert character_error_rate(ground_truth, pypdf_text) == 0.0
    assert 0.0 <= character_error_rate(ground_truth, native_text) <= 1.0


def test_chinese_table_scanned_builder_produces_scanned_pdf(tmp_path: Path):
    image = ocr_samples.chinese_table_page()
    assert image.mode == "RGB"
    # Verify grid/text pixels were actually drawn (not an all-white image).
    assert image.getextrema() != ((255, 255), (255, 255), (255, 255))
    pdf_path = tmp_path / "zh_table_scan.pdf"
    image.save(pdf_path, "PDF", resolution=300.0)
    assert inspect_pdf(pdf_path).classification == "scanned"


# --- 5. Rotated and Low-Resolution ---


def test_rotated_chinese_pages_geometry_and_scanned_classification(tmp_path: Path):
    upright = ocr_samples.render_text_page((ocr_samples.ROTATED_LOWRES_TEXT,))
    rot90 = ocr_samples.rotated_chinese_page(ocr_samples.ROTATED_LOWRES_TEXT, angle=90)
    rot180 = ocr_samples.rotated_chinese_page(ocr_samples.ROTATED_LOWRES_TEXT, angle=180)

    assert rot90.size == (upright.height, upright.width)
    assert rot180.size == upright.size

    for name, img in (("rot90.pdf", rot90), ("rot180.pdf", rot180)):
        pdf_path = tmp_path / name
        img.save(pdf_path, "PDF", resolution=300.0)
        assert inspect_pdf(pdf_path).classification == "scanned"


def test_low_resolution_chinese_page_has_lower_dpi_and_dimensions(tmp_path: Path):
    highres = ocr_samples.render_text_page((ocr_samples.ROTATED_LOWRES_TEXT,))
    lowres = ocr_samples.low_resolution_chinese_page(ocr_samples.ROTATED_LOWRES_TEXT)

    assert lowres.width < highres.width
    assert lowres.height < highres.height

    png_path = tmp_path / "lowres.png"
    lowres.save(png_path, dpi=(72, 72))
    with Image.open(png_path) as reopened:
        dpi_x, dpi_y = reopened.info["dpi"]
        assert round(dpi_x) == 72
        assert round(dpi_y) == 72

    pdf_path = tmp_path / "lowres.pdf"
    lowres.save(pdf_path, "PDF", resolution=72.0)
    assert inspect_pdf(pdf_path).classification == "scanned"


def test_cer_calculable_for_degraded_rotated_and_lowres_outputs():
    gt = ocr_samples.ROTATED_LOWRES_TEXT
    # Exact match -> 0.0
    assert character_error_rate(gt, gt) == 0.0
    # Single dropped leading character (typical 90-degree OCR edge miss)
    assert character_error_rate(gt, gt[1:]) == pytest.approx(1 / len(gt))
    # Empty OCR output (e.g. upside-down failure) -> 1.0
    assert character_error_rate(gt, "") == 1.0


# --- 6. Unicode Normalization ---


@pytest.mark.parametrize(
    "nfc_text",
    [
        "café 繁體中文測試",
        "日本語がテスト",
        "한국어 테스트 문서",
    ],
)
def test_unicode_nfc_vs_nfd_normalization_for_cer(nfc_text: str):
    nfc = unicodedata.normalize("NFC", nfc_text)
    nfd = unicodedata.normalize("NFD", nfc_text)
    assert nfc != nfd

    # Raw code-point CER flags NFC vs NFD mismatch as non-zero.
    assert character_error_rate(nfc, nfd) > 0.0
    # Documented NFC normalization reconciles canonically equivalent sequences.
    assert character_error_rate(nfc, nfd, normalize="NFC") == 0.0
    assert character_error_rate(nfd, nfc, normalize="NFC") == 0.0
    assert normalize_unicode(nfd, "NFC") == nfc


def test_unicode_nfkc_compatibility_normalization_for_cjk_and_fullwidth():
    # Fullwidth ASCII vs halfwidth ASCII
    assert character_error_rate("ABC123", "ＡＢＣ１２３") > 0.0
    assert character_error_rate("ABC123", "ＡＢＣ１２３", normalize="NFKC") == 0.0

    # Kangxi radical ⼀ (\u2f00) vs CJK Unified Ideograph 一 (\u4e00)
    radical = "\u2f00"
    ideograph = "\u4e00"
    assert radical != ideograph
    assert character_error_rate(ideograph, radical) == 1.0
    assert character_error_rate(ideograph, radical, normalize="NFKC") == 0.0


def test_unicode_normalization_never_converts_traditional_to_simplified():
    trad_only = "".join(t for t, _ in DISTINCT_TRAD_SIMP_PAIRS)
    simp_only = "".join(s for _, s in DISTINCT_TRAD_SIMP_PAIRS)

    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        assert normalize_unicode(trad_only, form) == trad_only
        assert normalize_unicode(simp_only, form) == simp_only
        assert character_error_rate(trad_only, simp_only, normalize=form) == 1.0


# --- 7. Benchmark Manifest Integration ---


def test_benchmark_manifest_builds_all_cjk_cases_and_computes_cer(tmp_path: Path):
    manifest = json.loads(DEFAULT_MANIFEST.read_text(encoding="utf-8"))
    case_ids = {case["id"] for case in manifest["cases"]}
    expected_new_ids = {
        "digital_mixed_zh_en",
        "digital_zh_table",
        "scanned_zh_hant_ocr",
        "scanned_zh_hans_ocr",
        "scanned_mixed_zh_en_ocr",
        "scanned_zh_table_ocr",
        "scanned_zh_rotated_90_ocr",
        "scanned_zh_lowres_72dpi_ocr",
    }
    assert expected_new_ids.issubset(case_ids)

    responses: dict[str, str] = {}
    for case in manifest["cases"]:
        pdf_path, skip_reason = _build_case_pdf(case, tmp_path)
        assert skip_reason is None, f"Case {case['id']} unexpectedly skipped: {skip_reason}"
        assert pdf_path is not None and pdf_path.is_file()
        responses[case["id"]] = case["ground_truth"]

    spec = EngineSpec(
        name="offline-echo",
        version="test",
        available=True,
        engine=_EchoEngine(responses),
    )
    report = run_benchmark(manifest=manifest, engine_specs=[spec])
    results_by_id = {r["case_id"]: r for r in report["results"]}
    for case_id in expected_new_ids:
        row = results_by_id[case_id]
        assert row["status"] == "ok"
        assert row["cer"] == 0.0
