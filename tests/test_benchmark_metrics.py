"""Unit tests for the local OCR/PDF benchmark metrics and runner."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks.metrics import (
    character_error_rate,
    edit_distance,
    normalize_unicode,
    tokenize_words,
    word_error_rate,
)
from benchmarks.run_benchmark import (
    EngineSpec,
    run_benchmark,
    write_reports,
)
from document_converter.engines.base import Engine, EngineError
from document_converter.models import ConversionResult, ImageMode


class _FakeExactEngine(Engine):
    """Offline fake engine that echoes a configured text per case."""

    name = "fake-exact"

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


class _FakeFailingEngine(Engine):
    """Offline fake engine that fails on a specific case and succeeds on others."""

    name = "fake-flaky"

    def __init__(self, fail_stem: str, fallback_text: str):
        self._fail_stem = fail_stem
        self._fallback_text = fallback_text

    def convert(self, path: Path, image_mode: ImageMode) -> ConversionResult:
        if path.stem == self._fail_stem:
            raise EngineError("simulated conversion failure")
        return ConversionResult(
            source=path,
            engine=self.name,
            markdown=self._fallback_text,
            text=self._fallback_text,
        )


# --- Metric tests ---


def test_identical_strings_have_zero_cer_and_wer():
    text = "Quarterly revenue grew by 12 percent."
    assert character_error_rate(text, text) == 0.0
    assert word_error_rate(text, text) == 0.0


def test_cer_substitution_deletion_insertion():
    # Reference length = 4 ("abcd")
    # 1 substitution: "abcd" -> "abxd" => 1 / 4 = 0.25
    assert character_error_rate("abcd", "abxd") == pytest.approx(0.25)
    # 1 deletion: "abcd" -> "abd" => 1 / 4 = 0.25
    assert character_error_rate("abcd", "abd") == pytest.approx(0.25)
    # 1 insertion: "abcd" -> "abcde" => 1 / 4 = 0.25
    assert character_error_rate("abcd", "abcde") == pytest.approx(0.25)
    # Combined: "kitten" -> "sitting" has edit distance 3, len("kitten") = 6 => 0.5
    assert edit_distance("kitten", "sitting") == 3
    assert character_error_rate("kitten", "sitting") == pytest.approx(0.5)


def test_empty_ground_truth_defined_explicitly():
    assert character_error_rate("", "") == 0.0
    assert character_error_rate("", "non-empty") == 1.0
    assert word_error_rate("", "") == 0.0
    assert word_error_rate("   \t\n", "  ") == 0.0
    assert word_error_rate("", "hello") == 1.0
    assert word_error_rate("   ", "hello") == 1.0


def test_wer_uses_unicode_whitespace_tokenization():
    # Standard ASCII and Unicode whitespace (including full-width ideographic space \u3000)
    assert tokenize_words("hello\tworld\nfoo\u3000bar") == ["hello", "world", "foo", "bar"]
    # Identical tokens despite different whitespace -> WER 0
    assert word_error_rate("alpha beta\ngamma", "alpha\tbeta   gamma") == 0.0
    # 1 substitution out of 3 words -> 1/3
    assert word_error_rate("one two three", "one four three") == pytest.approx(1 / 3)
    # No CJK word segmenter: unspaced Chinese is a single token
    assert tokenize_words("繁體中文測試") == ["繁體中文測試"]
    assert word_error_rate("繁體中文測試", "繁體中文測驗") == 1.0
    assert character_error_rate("繁體中文測試", "繁體中文測驗") == pytest.approx(1 / 6)


def test_metrics_are_repeatable():
    ref = "This is a repeatable benchmark string."
    hyp = "This is repeatable benchmark strings."
    first = (character_error_rate(ref, hyp), word_error_rate(ref, hyp))
    second = (character_error_rate(ref, hyp), word_error_rate(ref, hyp))
    assert first == second


def test_metrics_unicode_normalization_option():
    nfc = "café 測試"
    nfd = normalize_unicode(nfc, "NFD")
    assert nfc != nfd
    assert character_error_rate(nfc, nfd) > 0.0
    assert character_error_rate(nfc, nfd, normalize="NFC") == 0.0
    assert word_error_rate(nfc, nfd, normalize="NFC") == 0.0
    with pytest.raises(ValueError):
        normalize_unicode("abc", "INVALID")  # type: ignore[arg-type]


# --- Runner & report tests ---


def test_runner_records_unavailable_engine_as_skipped_and_writes_reports(tmp_path: Path):
    manifest = {
        "origin_note": "Synthetic test cases generated locally for internal benchmarking.",
        "cases": [
            {
                "id": "digital_en",
                "builder": "write_text_pdf",
                "ground_truth": "Hello benchmark world.",
                "language": "en",
            },
            {
                "id": "digital_zh_hant",
                "builder": "write_traditional_chinese_pdf",
                "ground_truth": "繁體中文測試。",
                "language": "zh-Hant",
            },
        ],
    }

    fake_exact = _FakeExactEngine(
        {
            "digital_en": "Hello benchmark world.",
            "digital_zh_hant": "繁體中文測試。",
        }
    )
    fake_flaky = _FakeFailingEngine(fail_stem="digital_en", fallback_text="繁體中文測試。")

    specs = [
        EngineSpec(
            name="fake-exact",
            version="1.2.3",
            available=True,
            engine=fake_exact,
        ),
        EngineSpec(
            name="apple-vision",
            version="unknown",
            available=False,
            skip_reason="pyobjc-framework-Vision is not installed",
            engine=None,
        ),
        EngineSpec(
            name="fake-flaky",
            version="0.1.0",
            available=True,
            engine=fake_flaky,
        ),
    ]

    report = run_benchmark(manifest=manifest, engine_specs=specs)
    json_path, md_path = write_reports(report, tmp_path)

    assert json_path.is_file()
    assert md_path.is_file()

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["data_origin"] == manifest["origin_note"]
    assert "cer" in data["metric_definitions"]
    assert "wer" in data["metric_definitions"]

    engines_by_name = {e["name"]: e for e in data["engines"]}
    assert engines_by_name["fake-exact"]["version"] == "1.2.3"
    assert engines_by_name["apple-vision"]["available"] is False
    assert engines_by_name["apple-vision"]["skip_reason"] == "pyobjc-framework-Vision is not installed"

    results = {(r["engine"], r["case_id"]): r for r in data["results"]}

    # Exact match engine
    r_exact = results[("fake-exact", "digital_en")]
    assert r_exact["status"] == "ok"
    assert r_exact["cer"] == 0.0
    assert r_exact["wer"] == 0.0
    assert r_exact["runtime_seconds"] >= 0.0
    assert r_exact["peak_memory_bytes"] is not None

    # Unavailable engine is skipped, not failed
    r_skipped = results[("apple-vision", "digital_en")]
    assert r_skipped["status"] == "skipped"
    assert r_skipped["skip_reason"] == "pyobjc-framework-Vision is not installed"
    assert r_skipped["cer"] is None
    assert r_skipped["wer"] is None

    # Failing case does not abort other cases
    r_err = results[("fake-flaky", "digital_en")]
    assert r_err["status"] == "error"
    assert "simulated conversion failure" in (r_err["error"] or "")
    r_ok = results[("fake-flaky", "digital_zh_hant")]
    assert r_ok["status"] == "ok"
    assert r_ok["cer"] == 0.0

    # Markdown report includes engine names, versions, metric definitions, and origin note
    md_text = md_path.read_text(encoding="utf-8")
    assert "fake-exact" in md_text
    assert "1.2.3" in md_text
    assert "apple-vision" in md_text
    assert "skipped" in md_text
    assert manifest["origin_note"] in md_text
    assert "CER" in md_text
    assert "WER" in md_text
