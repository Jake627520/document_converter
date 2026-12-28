# OCR and PDF conversion quality

This page explains how to judge a conversion, what each engine can and cannot
do, which platforms the code supports, and how this repository measures quality.
The matching README pages are [English](../README.md),
[繁體中文](../README.zh-TW.md), and [简体中文](../README.zh-CN.md).

A conversion that writes a file is not automatically accurate. Read the output
against the source document before you rely on it.

## Judge a conversion

1. Run `document-converter list-engines`. The result shows which engines this
   install actually has.
2. For a PDF, run `document-converter inspect paper.pdf`. The table reports page
   count, sampled character count, whether a text layer was found, the
   whole-document class (`text_based`, `scanned`, `hybrid`, or `unknown`), and
   which analyzer ran. `inspect_pdf()` analyzes every page, so scanned pages
   later in a mixed file change the classification.
3. Convert the file and read every warning the CLI prints. The web page and the
   macOS app also attach notes such as `model-free` and `ocr`.
4. If conversion recovers no text, the converter refuses to write an empty file
   and explains why. A scan with no OCR engine is the usual case.
5. Compare the output with the source. Check that headings, table rows, column
   order, Traditional or Simplified glyphs, and page coverage match. OCR text
   can be wrong even when the conversion succeeded.
6. The CLI and the browser workbench print a coverage summary (total pages,
   pages with text or OCR coverage, OCR pages, uncovered pages, warnings).
   They do not print an accuracy percentage. When you need the full rule-based
   quality report, call the Python API below.

```python
from pathlib import Path

from document_converter.pdf import evaluate_quality, merge_page_results, route_pdf_pages

path = Path("paper.pdf")
merged = merge_page_results(route_pdf_pages(path))
report = evaluate_quality(merged)
print(report.status)
print(report.failed_pages)
print(report.warnings)
print(report.metrics)
```

`route_pdf_pages()` is a library path. Default `convert_one()` still converts a
successful document as a whole. Page-level recovery on the conversion path runs
only after every selected engine fails. See [Default conversion and page
recovery](#default-conversion-and-page-recovery).

## Quality report statuses

`evaluate_quality()` inspects an already merged page result. It uses local
rules. It does not call an AI model. It does not compute CER, WER, or an
accuracy percentage. A status of `good` means the diagnostic rules found no
problem they know how to detect. It is not an OCR accuracy score.

| Status | When the evaluator returns it |
|---|---|
| `unknown` | The merged document has no page entries. |
| `poor` | A page failed, page coverage is below 1.0, a page number is invalid, empty output covers at least 25% of non-blank pages, or Unicode replacement characters (`U+FFFD`) are at least 5% of the concatenated page text. |
| `warning` | The result is not `poor`, and it has duplicate page numbers, skipped `unknown` pages, empty output on a non-blank page, replacement characters at or above 0.5%, a repeated-line ratio at or above 30%, or layout warnings when layout blocks or tables were supplied. |
| `good` | None of the `poor` or `warning` conditions fired. |

Layout checks (reading order, heading hierarchy, table structure, and
page-to-block correspondence) run only when the caller passes `layout_blocks`
or `tables`. When those arguments are omitted, layout issues are not invented
and do not change the status.

Thresholds live in `document_converter/pdf/quality.py`:

- replacement-character warning: `0.005`
- replacement-character poor: `0.05`
- empty-output poor: `0.25`
- repeated-line warning: `0.30`
- a line counts as non-trivial when it has at least 8 characters after strip

Blank pages may have empty output without being treated as empty-output risk.
Unknown pages are skipped without OCR and raise a warning.

## CER, WER, and what they measure

The local benchmark compares converter text with synthetic ground truth.

- **CER** (character error rate) is Levenshtein edit distance over Unicode
  characters, divided by the ground-truth length. Empty ground truth yields
  `0.0` when the hypothesis is also empty, and `1.0` otherwise.
- **WER** (word error rate) uses the same formula after `str.split()` on
  Unicode whitespace. There is no Chinese word segmenter.

Chinese, Japanese, and Korean text usually has no whitespace word boundaries.
WER is therefore a poor word-level metric for CJK. Use CER for CJK.

Both metrics can rise because of formatting even when every source character
is present. Docling Markdown tables insert `|` borders. Joining two ground-truth
lines with a space instead of a newline also adds edits. A high table CER is
not, by itself, proof that OCR dropped the cell text.

Memory in the benchmark is peak Python traced memory from
`tracemalloc.get_traced_memory()`. Native allocations outside that tracer are
not included. Runtime is wall-clock time from `time.perf_counter()`. The first
case for an engine includes model or library startup, so later cases are a
better look at per-file time.

## Engines and limitations

`auto` tries engines in a fixed order. For a scanned PDF it tries `docling`,
`mineru`, `marker`, `apple-vision`, then `docling-native`. For a PDF with a
text layer it tries `docling`, `marker`, `mineru`, then `docling-native`.
Forced `--engine` uses only that engine.

| Engine | What it reads | Structure it rebuilds | Main limitations |
|---|---|---|---|
| `text_direct` | UTF-8 `.md`, `.markdown`, `.txt` | Markdown is rendered for HTML and plain text | Refuses non-UTF-8 text. No PDF or Office reading. |
| `docling` | PDF, Office, HTML, EPUB, images, and other Docling formats | Headings, tables, and reading order when the layout and table models can load | Needs PyTorch. Downloads layout and OCR models on first use unless they are already cached. Offline conversion can fail when the model cache is missing. |
| `docling-native` | PDF only | The engine warning says it does not rebuild heading levels, Markdown tables, or reading order from models | Runs no OCR. A scan yields no text from this engine. The adapter still runs this project's layout refinement on digital PDFs when a text layer is present. On Windows it does not render page images, so Docling JSON has no page pictures. |
| `docling-office` | `.docx`, `.pptx`, `.xlsx` | Headings, lists, and tables declared in the file | Does not read pictures inside the document. Does not convert older `.doc`, `.ppt`, or `.xls`. |
| `apple-vision` | PDF and `.png`, `.jpg`, `.jpeg`, `.webp` on macOS | Heuristic reading order, conservative headings, and aligned Markdown tables from OCR boxes | Not a deep-learning layout model. Ambiguous tables fall back to paragraphs. Recognition can be wrong. Requires macOS Vision and PyObjC. |
| `marker` | PDF | Whatever Marker returns as Markdown | Optional. The adapter does not synthesize HTML or JSON. License terms are separate. |
| `mineru` | PDF and the image suffixes the adapter accepts | Markdown from `mineru-kit parse` | Optional MinerU 4.x. This project never passes MinerU remote-service options. Model downloads and telemetry belong to MinerU's own commands. |

`docling` and `docling-native` share Docling's PDF reader, then diverge.
`docling` runs layout, table, and OCR models. `docling-native` uses Docling's
model-free `NativePdfPipeline`. After either adapter serializes a PDF,
`refine_pdf_markdown()` and `refine_pdf_html()` may restore column-major
reading order, keep a detected borderless table in row order, or restore ATX
heading levels from font-size blocks. That refinement leaves the output
unchanged when the digital text layer does not cover the converted text, which
is the scanned-PDF case.

`docling` also rotates 180-degree upside-down scanned PDF pages and photos
before OCR, using RapidOCR's detector and orientation classifier. Digital
pages, upright scans, and 90- or 270-degree pages are left as they are.
Rotation requires the RapidOCR checkpoints Docling already uses. This is
Docling-path behavior. `apple-vision` turns a photo upright from its EXIF
orientation tag and renders each PDF page at 300 dpi.

## Supported platforms

State here follows the code, `pyproject.toml`, existing README packaging notes,
and commands run on this Mac. It is not a claim that every GitHub job is green.

- **Python.** `requires-python` is `>=3.11,<3.15`. The GitHub test workflow
  still schedules Python 3.11 and 3.12.
- **macOS app.** The packaged app is for Apple Silicon only. Profiles are
  `text`, `pdf`, and `office-ocr`. See the README status table for what was
  built and what is still unverified.
- **From-source conversion.** Engine adapters exist for macOS, Linux, and
  Windows. `apple-vision` runs only on macOS, and only when `Vision` and
  `objc` import. On this Mac, `.venv/bin/document-converter list-engines`
  reported `apple-vision` as `not detected` because those modules are missing.
- **Windows page images.** `docling-native` disables page rendering on
  `win32` because of [docling-parse #357](https://github.com/docling-project/docling-parse/issues/357).
  Docling's model pipeline still needs page images and remains exposed there.
- **Optional engines.** Marker and MinerU run only when their commands are on
  `PATH`. This documentation does not add platform results for them.

## Page-level PDF analysis

`analyze_pdf_pages()` classifies every page as `text_based`, `scanned`,
`hybrid`, `blank`, or `unknown`. Classification uses effective character
counts, with CJK characters weighted 2.5, plus image presence. With pypdf,
image coverage is left unset. The fallback analyzer, used when neither pypdf
nor PyMuPDF is installed, marks every page `unknown`.

`plan_page_route()` then maps:

- `text_based` to native text extraction
- `scanned` and `hybrid` to whole-page OCR
- `blank` and `unknown` to skip, with a warning on `unknown`

One page failure does not stop later pages. OCR retries and engine fallback
are bounded: default extra retries are 2, and default fallback attempts are 8.
`merge_page_results()` orders pages by 1-based page number and keeps blank,
skipped, and failed pages without inventing text.

## Default conversion and page recovery

A successful whole-document conversion still returns the first engine result.
Pages are not split on that path. Native `route_pdf_pages()` extraction is not
used for a successful conversion, because pypdf page text would lose Docling
column order, heading markers, and Markdown tables.

Page recovery on `convert_one()` runs only when the input is a PDF and the
whole-document attempt raises `All engines failed`. Each isolated page is then
converted with the same engine selection. Retries are bounded. If at least one
page recovers text, the concatenated Markdown and text are returned. Partial
recovery omits Docling JSON, because page-level JSON cannot be assembled into
a faithful whole-document export. HTML is kept only when every recovered page
supplied HTML.

A whole-document conversion that succeeds with no recovered text is returned
unchanged. It is not retried page by page. Non-PDF inputs keep the previous
path.

## Benchmark method

All benchmark inputs are synthetic PDFs generated at runtime by
`tests/pdf_samples.py` and `tests/ocr_samples.py`. Reports are written under
`outputs/`, which is gitignored. `*.pdf` is also gitignored.

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks
```

Optional flags are in [`benchmarks/README.md`](../benchmarks/README.md).
Unavailable engines are recorded as `skipped` and do not fail the run.

Scanned samples need a local CJK font from the list in `tests/ocr_samples.py`.
If none of those fonts is installed, sample generation fails.

### Results measured on this Mac

Command:

```bash
.venv/bin/python -m benchmarks.run_benchmark --output-dir outputs/benchmarks-issue10
```

The command wrote `outputs/benchmarks-issue10/benchmark_report.json` and
`outputs/benchmarks-issue10/benchmark_report.md` locally under `outputs/`.
That directory is gitignored and was not committed, so those report files
are not in the repository. The quoted numbers in this document are the
record. The run was generated at `2026-12-14T09:31:14.566176+00:00` on
`macOS-27.2.1-arm64-arm-64bit` with Python 3.12.13. `docling` and
`docling-native` reported Docling 2.140.0. `apple-vision` was skipped on
every case because `Vision` and `objc` are missing. No Apple Vision
accuracy is claimed here.

These numbers measure fidelity against this repository's synthetic ground
truth. They are not a published accuracy score for real documents.

Digital text cases (`digital_en`, `digital_en_ascii85`, `digital_zh_hant`,
`digital_zh_hans`, `digital_ja`, `digital_ko`, `digital_mixed_zh_en`) had CER
`0.0000` and WER `0.0000` for both `docling` and `docling-native`.

| Case | `docling-native` CER | `docling` CER | Notes |
|---|---:|---:|---|
| `digital_zh_table` | 0.4516 | 2.3226 | Ground truth is plain cell text. Native output is flattened lines. Docling emits Markdown table syntax. |
| `scanned_bilingual_ocr` | 0.9091 | 0.0000 | Native runs no OCR. |
| `scanned_zh_hant_ocr` | 1.0000 | 0.0435 | Docling CER here is from joining two lines with a space instead of a newline. WER was `0.0000`. |
| `scanned_zh_hans_ocr` | 1.0000 | 0.0435 | Same line-join effect as the Traditional case. WER was `0.0000`. |
| `scanned_mixed_zh_en_ocr` | 0.9167 | 0.0208 | Same line-join effect. WER was `0.0000`. |
| `scanned_zh_table_ocr` | 0.9355 | 2.8387 | Native has no OCR. Docling CER includes Markdown table syntax versus plain cell text. |
| `scanned_zh_rotated_90_ocr` | 1.0769 | 0.0000 | Native runs no OCR. |
| `scanned_zh_lowres_72dpi_ocr` | 1.0769 | 0.0000 | Native runs no OCR. |

Peak traced memory and runtime for every case were written to that local
Markdown report under `outputs/`, which is gitignored and not committed.
Runtime and memory vary by machine. Re-run the command to get numbers for
another computer.

### Benchmark limitations

- Inputs are synthetic, one page each, drawn or encoded by this project.
- Scan noise, skew, handwriting, and real camera photos are not covered.
- `docling-native` cannot OCR, so scanned CER near 1.0 is expected.
- Table CER is inflated by Markdown syntax.
- WER is recorded for every case. Use CER when the language is CJK.
- `apple-vision` results were not measured in this environment.
- `tracemalloc` does not report all process memory.

## Tests, regression pins, and data licensing

Tests and benchmarks use synthetic files generated by this repository. Real
client documents, third-party papers, and user PDFs are not part of the suite.
`.gitignore` excludes `*.pdf`, `*.docx`, and the other office suffixes, plus
`outputs/`. Fixture PDFs are regenerated at check time.

Pinned PDF regression checks live in `scripts/check_pdf_regression.py`.
`tests/fixtures/regression/lock.json` records SHA-256 hashes of the generated
PDFs and of stored expected Markdown for `docling` and `docling-native`.
`lock.sha256` pins the lock file. A normal run never rewrites those pins.
`--update` is opt-in and refuses to proceed if generated PDF hashes drift.
Seven synthetic cases are pinned: English text, Traditional Chinese, mixed
CJK and English, a CJK grid table, two-column layout, heading hierarchy, and a
two-page layout. On this Mac, `auto` used `docling` for every case.

The synthetic data is generated by this project. It contains no third-party
papers, government files, commercial documents, or user documents. The
project's own code and documentation are under the MIT License, Copyright (c)
2026 Jake Chiu ([LICENSE](../LICENSE)). This page records the test method and
data origin in this repository. It does not publish a dataset elsewhere.

CJK OCR coverage includes `tests/test_cjk_ocr_quality.py` (offline synthetic
checks) and `tests/test_docling_ocr_models.py` (Docling model OCR). The model
module also asserts that a 180-degree scanned Chinese page is read after the
upright rotation step.

## Local verification and GitHub CI

The verification path this repository can run on the owner's Mac is:

```bash
bash scripts/local-ci.sh --fast
```

That script fails if any test is listed as `SKIPPED`. On 2026-12-14, with this
working tree still at documentation-only changes, it reported:

- Stage 1: 424 passed, 15 deselected, 0 skipped, coverage 88.87%
- Stage 1b: `tests/test_docling_ocr_models.py` 8 passed, 0 skipped
- Stage 1c: `PASS 7 cases`

`.github/workflows/test.yml` ignores `docs/**` and `README*.md`, so a
documentation-only change does not start that workflow.

At the time, on `main` at `24ae0eb` (merge of pull request #45), the Test & Coverage
workflow run [49248573504](https://github.com/Jake627520/document_converter/actions/runs/49248573504)
failed. The Security & License Audit run succeeded. Job results from that
Test run:

| Job | Result | What the failed logs show |
|---|---|---|
| Test on Python 3.11 and 3.12 | fail | 14 failed. Linux jobs that install only `.[dev,web]` have no Docling, and the runner lacks the CJK fonts in `tests/ocr_samples.py`. |
| Tests on Windows (no Docling) | fail | Same missing-font failures. Several PDF tests also skipped because Docling was absent. The README sentence that this suite passes is stale. |
| Tests with Docling on Ubuntu and Windows | fail | 16 failed, 413 passed in each job. Of those 16 failures, 10 are missing CJK fonts (`none of these fonts is installed`) and 6 are the Docling layout-model snapshot missing while outgoing traffic was disabled (`HF_HUB_OFFLINE=1`). The README sentence that the Docling Windows job passes with no skips is stale. |
| Docling OCR with downloaded models (Linux) | pass | This job installs `fonts-wqy-zenhei` and allows model download. |
| Tests on macOS with Apple Vision OCR | fail | The Vision read-back step succeeded. The later full suite failed PDF conversion because `docling-parse` was missing. That job installs `apple-vision` and `office`, not the `docling` extra. |
| Release runtime tests | pass | Pinned Linux wheels, as the workflow describes. |

After pull request #47 was merged (`a964672`, 2026-12-15), Test & Coverage
run [49443654429](https://github.com/Jake627520/document_converter/actions/runs/49443654429)
attempt 2 and Security & License Audit run
[49443654407](https://github.com/Jake627520/document_converter/actions/runs/49443654407)
both succeeded. All 8 Test jobs passed. Tests on macOS with Apple Vision OCR
succeeded on rerun. The Security & License Audit installed `.[dev]` with
pillow 13.0.0 and reported no known vulnerabilities.

| Job | Result |
|---|---|
| Tests on macOS with Apple Vision OCR | pass on rerun |
| Release runtime tests | pass |
| Tests on Windows (no Docling) | pass |
| Docling OCR with downloaded models (Linux) | pass |
| Test on Python 3.11 | pass |
| Test on Python 3.12 | pass |
| Tests with Docling installed on ubuntu-latest | pass |
| Tests with Docling installed on windows-latest | pass |

The `24ae0eb` failures were fixed by pull request #47. On `main` at
`a964672`, all Test & Coverage jobs and the Security & License Audit
succeeded. Use `scripts/local-ci.sh --fast` as the project's local
verification path, and read the GitHub logs when a hosted job matters.

## Known limitations

- The compact two-column glossary with the right column at `x=200` is fixed
  and now reads in glossary column order (left column top to bottom, then the
  right column). The cost is that a similarly placed compact two-column
  borderless table is also read column-major instead of row order. A wide-gap
  two-column borderless table whose column gap is greater than 12 times the
  font height (more than 144 pt at 12 pt) remains a limitation and is still
  read column-major. Its geometry (left column about `x=80-104`, right column
  about `x=330-342`) is nearly the same as the already-correct wide
  two-column glossary (left about `x=72-114`, right about `x=330-366`), so a
  rule based on the column gap cannot keep the wide table in row order
  without also forcing the wide glossary into row order.
- `docling-native` runs no OCR and, by engine warning, does not rebuild
  structure with models.
- Layout refinement does not rewrite scanned OCR output when the digital
  text layer does not cover the converted text.
- Default conversion attaches a coverage summary. The full `QualityReport` is
  included when page-level merge ran; otherwise call `evaluate_quality()`.
- Page recovery after a failed whole-document conversion omits JSON.
- A successful conversion that recovered no text is not retried page by page.
- `apple-vision` is macOS-only and was not measured on this Mac.
- The Test & Coverage environment failures at `24ae0eb` were fixed by pull
  request #47. On `main` at `a964672`, all Test & Coverage jobs and the
  Security & License Audit succeeded.
- Benchmark numbers apply only to the synthetic set and the machine that
  produced them.
