"""Local, repeatable OCR/PDF benchmark runner.

Generates synthetic PDFs at runtime into a temporary directory using the
repository's own builders (``tests/pdf_samples.py`` and ``tests/ocr_samples.py``),
runs available local engines (``docling-native``, ``docling``, ``apple-vision``),
and writes JSON and Markdown reports.

Usage:
    python -m benchmarks.run_benchmark --output-dir outputs/benchmarks
"""
from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import platform
import sys
import tempfile
import time
import tracemalloc
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Allow running directly as `python benchmarks/run_benchmark.py`.
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from benchmarks.metrics import METRIC_DEFINITIONS, character_error_rate, word_error_rate
from document_converter.engines import (
    AppleVisionOcrEngine,
    DoclingEngine,
    DoclingNativePdfEngine,
)
from document_converter.engines.base import Engine
from tests import pdf_samples

DEFAULT_MANIFEST = Path(__file__).resolve().parent / "manifest.json"
DEFAULT_OUTPUT_DIR = _REPO_ROOT / "outputs" / "benchmarks"
SUPPORTED_ENGINES = ("docling-native", "docling", "apple-vision")


@dataclass
class EngineSpec:
    name: str
    version: str
    available: bool
    engine: Engine | None = None
    skip_reason: str | None = None


@dataclass
class CaseResult:
    engine: str
    engine_version: str
    case_id: str
    language: str
    status: str  # "ok" | "skipped" | "error"
    available: bool
    skipped: bool
    skip_reason: str | None = None
    error: str | None = None
    runtime_seconds: float | None = None
    peak_memory_bytes: int | None = None
    cer: float | None = None
    wer: float | None = None


def _importable(module_name: str) -> bool:
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ModuleNotFoundError, ValueError):
        return False


def _package_version(*candidates: str) -> str:
    for pkg in candidates:
        try:
            return importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            continue
    return "unknown"


def discover_engine_specs(selected: Sequence[str] | None = None) -> list[EngineSpec]:
    """Inspect local availability and version for existing project engines."""
    names = list(selected) if selected else list(SUPPORTED_ENGINES)
    specs: list[EngineSpec] = []

    for name in names:
        if name == "docling-native":
            ver = _package_version("docling", "docling-slim")
            if all(_importable(m) for m in ("docling.pipeline.native_pdf_pipeline", "docling_parse")):
                specs.append(
                    EngineSpec(
                        name=name,
                        version=ver,
                        available=True,
                        engine=DoclingNativePdfEngine(),
                    )
                )
            else:
                specs.append(
                    EngineSpec(
                        name=name,
                        version=ver,
                        available=False,
                        skip_reason="docling native PDF pipeline or docling_parse is not installed",
                    )
                )
        elif name == "docling":
            ver = _package_version("docling", "docling-slim")
            if _importable("docling.document_converter"):
                specs.append(
                    EngineSpec(
                        name=name,
                        version=ver,
                        available=True,
                        engine=DoclingEngine(),
                    )
                )
            else:
                specs.append(
                    EngineSpec(
                        name=name,
                        version=ver,
                        available=False,
                        skip_reason="docling is not installed",
                    )
                )
        elif name == "apple-vision":
            if sys.platform != "darwin":
                specs.append(
                    EngineSpec(
                        name=name,
                        version="unknown",
                        available=False,
                        skip_reason="apple-vision runs only on macOS",
                    )
                )
                continue
            missing = [m for m in ("Vision", "objc", "pypdfium2") if not _importable(m)]
            mac_ver = platform.mac_ver()[0]
            vision_pkg = _package_version("pyobjc-framework-Vision")
            if mac_ver and vision_pkg != "unknown":
                ver = f"macOS-{mac_ver} / pyobjc-framework-Vision-{vision_pkg}"
            elif mac_ver:
                ver = f"macOS-{mac_ver}"
            else:
                ver = vision_pkg
            if missing:
                specs.append(
                    EngineSpec(
                        name=name,
                        version=ver,
                        available=False,
                        skip_reason=f"missing local dependencies: {', '.join(missing)}",
                    )
                )
            else:
                specs.append(
                    EngineSpec(
                        name=name,
                        version=ver,
                        available=True,
                        engine=AppleVisionOcrEngine(),
                    )
                )
        else:
            specs.append(
                EngineSpec(
                    name=name,
                    version="unknown",
                    available=False,
                    skip_reason=f"unsupported benchmark engine: {name}",
                )
            )
    return specs


def _build_case_pdf(case: dict[str, Any], target_dir: Path) -> tuple[Path | None, str | None]:
    """Generate a synthetic PDF for one manifest case into ``target_dir``.

    Returns ``(path, skip_reason)``. If ``path`` is ``None``, the case should
    be recorded as skipped with ``skip_reason``.
    """
    case_id = case["id"]
    builder = case["builder"]
    ground_truth = case["ground_truth"]
    pdf_path = target_dir / f"{case_id}.pdf"

    if builder == "write_text_pdf":
        return pdf_samples.write_text_pdf(pdf_path, text=ground_truth), None
    if builder == "write_ascii85_text_pdf":
        return pdf_samples.write_ascii85_text_pdf(pdf_path, text=ground_truth), None
    if builder == "write_traditional_chinese_pdf":
        return pdf_samples.write_traditional_chinese_pdf(pdf_path, text=ground_truth), None
    if builder == "write_simplified_chinese_pdf":
        return pdf_samples.write_simplified_chinese_pdf(pdf_path, text=ground_truth), None
    if builder == "write_japanese_pdf":
        return pdf_samples.write_japanese_pdf(pdf_path, text=ground_truth), None
    if builder == "write_korean_pdf":
        return pdf_samples.write_korean_pdf(pdf_path, text=ground_truth), None
    if builder == "write_mixed_cjk_english_pdf":
        return pdf_samples.write_mixed_cjk_english_pdf(pdf_path, text=ground_truth), None
    if builder == "write_cjk_table_pdf":
        rows = case.get("rows", pdf_samples.DEFAULT_CJK_TABLE_ROWS)
        return pdf_samples.write_cjk_table_pdf(pdf_path, rows=rows), None
    if builder in {
        "write_scanned_bilingual_pdf",
        "write_scanned_zh_hant_pdf",
        "write_scanned_zh_hans_pdf",
        "write_scanned_mixed_zh_en_pdf",
        "write_scanned_zh_table_pdf",
        "write_scanned_zh_rotated_pdf",
        "write_scanned_zh_lowres_pdf",
    }:
        try:
            from tests import ocr_samples

            resolution = 300.0
            if builder == "write_scanned_bilingual_pdf":
                image = ocr_samples.page()
            elif builder == "write_scanned_zh_hant_pdf":
                image = ocr_samples.traditional_chinese_page(ground_truth.splitlines())
            elif builder == "write_scanned_zh_hans_pdf":
                image = ocr_samples.simplified_chinese_page(ground_truth.splitlines())
            elif builder == "write_scanned_mixed_zh_en_pdf":
                image = ocr_samples.mixed_cjk_english_page(ground_truth.splitlines())
            elif builder == "write_scanned_zh_table_pdf":
                rows = case.get("rows", ocr_samples.CJK_TABLE_ROWS)
                image = ocr_samples.chinese_table_page(rows)
            elif builder == "write_scanned_zh_rotated_pdf":
                angle = int(case.get("angle", 90))
                image = ocr_samples.rotated_chinese_page(ground_truth, angle=angle)
            else:
                image = ocr_samples.low_resolution_chinese_page(ground_truth)
                resolution = 72.0
            image.save(pdf_path, "PDF", resolution=resolution)
            return pdf_path, None
        except (AssertionError, ImportError, OSError) as exc:
            return None, f"scanned sample skipped: {exc}"

    return None, f"unknown synthetic builder: {builder}"


def _run_one_case(spec: EngineSpec, case: dict[str, Any], pdf_path: Path | None, case_skip: str | None) -> CaseResult:
    case_id = case["id"]
    language = case.get("language", "unknown")

    if not spec.available or spec.engine is None:
        return CaseResult(
            engine=spec.name,
            engine_version=spec.version,
            case_id=case_id,
            language=language,
            status="skipped",
            available=False,
            skipped=True,
            skip_reason=spec.skip_reason or "engine unavailable",
        )

    if pdf_path is None:
        return CaseResult(
            engine=spec.name,
            engine_version=spec.version,
            case_id=case_id,
            language=language,
            status="skipped",
            available=True,
            skipped=True,
            skip_reason=case_skip or "case sample unavailable",
        )

    ground_truth = case["ground_truth"]
    tracemalloc.start()
    start = time.perf_counter()
    try:
        conversion = spec.engine.convert(pdf_path, "none")
        elapsed = time.perf_counter() - start
        _, peak_bytes = tracemalloc.get_traced_memory()
    except Exception as exc:
        elapsed = time.perf_counter() - start
        _, peak_bytes = tracemalloc.get_traced_memory()
        return CaseResult(
            engine=spec.name,
            engine_version=spec.version,
            case_id=case_id,
            language=language,
            status="error",
            available=True,
            skipped=False,
            error=str(exc),
            runtime_seconds=round(elapsed, 6),
            peak_memory_bytes=int(peak_bytes),
        )
    finally:
        tracemalloc.stop()

    hypothesis = (conversion.text if conversion.text is not None else conversion.markdown or "").strip()
    return CaseResult(
        engine=spec.name,
        engine_version=spec.version,
        case_id=case_id,
        language=language,
        status="ok",
        available=True,
        skipped=False,
        runtime_seconds=round(elapsed, 6),
        peak_memory_bytes=int(peak_bytes),
        cer=round(character_error_rate(ground_truth, hypothesis), 6),
        wer=round(word_error_rate(ground_truth, hypothesis), 6),
    )


def run_benchmark(
    manifest: dict[str, Any] | None = None,
    manifest_path: Path = DEFAULT_MANIFEST,
    engine_specs: Sequence[EngineSpec] | None = None,
    selected_engines: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Run all manifest cases across the selected engines and return a report dict."""
    if manifest is None:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    specs = list(engine_specs) if engine_specs is not None else discover_engine_specs(selected_engines)
    cases = manifest.get("cases", [])

    results: list[CaseResult] = []
    with tempfile.TemporaryDirectory(prefix="docconv_bench_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        built_cases: list[tuple[dict[str, Any], Path | None, str | None]] = []
        for case in cases:
            pdf_path, skip_reason = _build_case_pdf(case, tmp_path)
            built_cases.append((case, pdf_path, skip_reason))

        for spec in specs:
            for case, pdf_path, case_skip in built_cases:
                results.append(_run_one_case(spec, case, pdf_path, case_skip))

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python_version": platform.python_version(),
        "data_origin": manifest.get("origin_note", ""),
        "license_note": manifest.get("license_note", ""),
        "metric_definitions": METRIC_DEFINITIONS,
        "engines": [
            {
                "name": s.name,
                "version": s.version,
                "available": s.available,
                "skip_reason": s.skip_reason,
            }
            for s in specs
        ],
        "results": [asdict(r) for r in results],
    }


def render_markdown_report(report: dict[str, Any]) -> str:
    """Render a benchmark report dictionary as Markdown."""
    lines: list[str] = [
        "# Local OCR/PDF Benchmark Report",
        "",
        f"- **Generated at**: {report.get('generated_at', 'unknown')}",
        f"- **Platform**: {report.get('platform', 'unknown')}",
        f"- **Python**: {report.get('python_version', 'unknown')}",
        "",
        "## Data Origin",
        "",
        report.get("data_origin", ""),
        "",
        "## Metric Definitions",
        "",
    ]
    for metric_name, definition in report.get("metric_definitions", {}).items():
        lines.append(f"- **{metric_name.upper()}**: {definition}")

    lines.extend(
        [
            "",
            "## Engines",
            "",
            "| Engine | Version | Available | Skip Reason |",
            "| --- | --- | --- | --- |",
        ]
    )
    for eng in report.get("engines", []):
        lines.append(
            f"| {eng['name']} | {eng['version']} | {eng['available']} | {eng.get('skip_reason') or '-'} |"
        )

    lines.extend(
        [
            "",
            "## Results",
            "",
            "| Engine | Case | Language | Status | CER | WER | Runtime (s) | Peak Mem (bytes) | Notes |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for r in report.get("results", []):
        cer_str = f"{r['cer']:.4f}" if r.get("cer") is not None else "-"
        wer_str = f"{r['wer']:.4f}" if r.get("wer") is not None else "-"
        rt_str = f"{r['runtime_seconds']:.4f}" if r.get("runtime_seconds") is not None else "-"
        mem_str = str(r["peak_memory_bytes"]) if r.get("peak_memory_bytes") is not None else "-"
        note = r.get("skip_reason") or r.get("error") or "-"
        note = note.replace("\n", " ").replace("|", "/")
        lines.append(
            f"| {r['engine']} | {r['case_id']} | {r['language']} | {r['status']} | "
            f"{cer_str} | {wer_str} | {rt_str} | {mem_str} | {note} |"
        )

    lines.append("")
    return "\n".join(lines)


def write_reports(report: dict[str, Any], output_dir: Path) -> tuple[Path, Path]:
    """Write JSON and Markdown reports to ``output_dir``."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "benchmark_report.json"
    md_path = output_dir / "benchmark_report.md"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run local synthetic OCR/PDF benchmarks and write JSON + Markdown reports."
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Path to benchmark manifest JSON (default: benchmarks/manifest.json)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Directory to write benchmark_report.json and benchmark_report.md (default: outputs/benchmarks)",
    )
    parser.add_argument(
        "--engines",
        type=str,
        default=",".join(SUPPORTED_ENGINES),
        help=f"Comma-separated list of engines to benchmark (default: {','.join(SUPPORTED_ENGINES)})",
    )
    parser.add_argument(
        "--layout-cleanup",
        action="store_true",
        help="Also print the offline layout/cleanup regression scorecard.",
    )
    args = parser.parse_args(argv)
    selected = [e.strip() for e in args.engines.split(",") if e.strip()]
    if args.layout_cleanup:
        from benchmarks.score_layout_cleanup import render_text, score_layout_cleanup

        print(render_text(score_layout_cleanup()), end="")

    report = run_benchmark(manifest_path=args.manifest, selected_engines=selected)
    json_path, md_path = write_reports(report, args.output_dir)
    print(f"Wrote JSON report: {json_path}")
    print(f"Wrote Markdown report: {md_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
