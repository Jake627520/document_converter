# Local OCR/PDF Benchmark Framework

This directory contains a small, local, repeatable benchmark harness for comparing this project's existing local engines (`docling-native`, `docling`, and `apple-vision` when available) on synthetic documents.

## How to run

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks
```

Optional flags:

- `--output-dir <path>`: Where to write `benchmark_report.json` and `benchmark_report.md` (default: `outputs/benchmarks`, which is gitignored).
- `--engines <list>`: Comma-separated subset of `docling-native,docling,apple-vision`.
- `--manifest <path>`: Path to a custom manifest JSON (default: `benchmarks/manifest.json`).

Unavailable engines (for example, `apple-vision` on non-macOS or when `pyobjc-framework-Vision` / `pypdfium2` are not installed) are recorded as `skipped` with a reason and do not fail the run.

## Metrics

- **CER (Character Error Rate)**:
  `CER = (substitutions + deletions + insertions) / len(ground_truth)` using standard Levenshtein edit distance over Unicode characters. If ground truth is empty, CER is `0.0` when the hypothesis is also empty, and `1.0` otherwise. `character_error_rate` also accepts an optional `normalize` parameter (`"NFC"`, `"NFD"`, `"NFKC"`, `"NFKD"`) via `normalize_unicode` when comparing canonically or compatibility-equivalent Unicode sequences.
- **WER (Word Error Rate)**:
  Same edit-distance formula over tokens produced by splitting on Unicode whitespace (`str.split()`). If ground truth has no tokens, WER is `0.0` when the hypothesis also has no tokens, and `1.0` otherwise.
  - **CJK limitation**: No Chinese word segmenter is used. Because Chinese and Japanese text typically has no whitespace word boundaries, WER is **not** a fair word-level metric for CJK; use **CER** for CJK character-level evaluation.
- **Runtime & Memory**:
  Each case records wall-clock runtime (`time.perf_counter()`) and peak Python traced memory (`tracemalloc.get_traced_memory()`) using only the Python standard library.

## Data origin & scope

All benchmark inputs are **synthetic** PDFs generated at runtime into a temporary directory by this repository's own builders (`tests/pdf_samples.py` and `tests/ocr_samples.py`) for personal/internal use. No third-party papers, government files, commercial documents, or user documents are included, and no PDFs or reports are committed.

Numbers produced by this benchmark measure fidelity against this repository's synthetic ground truth only. They are **not** a published accuracy score for real-world documents.
