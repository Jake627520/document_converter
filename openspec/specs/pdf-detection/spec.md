## Purpose
Classify PDFs by their extractable text layer to inform local engine selection and inspection output.

## Requirements

### Requirement: Inspect PDF text layer
The detector MUST return a PDF profile describing page count, extracted text, image presence, and a classification of `text_based`, `scanned`, `hybrid`, or `unknown`.

#### Scenario: PDF has extractable text
- **WHEN** a PDF has at least 25 effective characters per page on average (with CJK ideographs/hangul/kana weighted for semantic density)
- **THEN** it is classified as `text_based`

#### Scenario: CJK digital PDF detection
- **WHEN** a PDF contains Traditional Chinese, Simplified Chinese, Japanese, or Korean digital text layer (including Type 0 composite fonts, ToUnicode CMaps, and hex string operators)
- **THEN** the detector extracts text and classifies it as `text_based`, preventing false scanned classification

#### Scenario: PDF is image-based with little or no text
- **WHEN** a PDF has fewer than 10 effective text characters and contains images
- **THEN** it is classified as `scanned`

#### Scenario: PDF has sparse or partial text
- **WHEN** a PDF falls between those thresholds or contains a mixture of text-bearing and sparse pages with images
- **THEN** it is classified as `hybrid`

#### Scenario: Corrupted, empty, or unparseable file
- **WHEN** a file is 0 bytes, missing PDF magic header, or structurally corrupted
- **THEN** the detector classifies it as `unknown` with `is_scanned=False` and `has_text_layer=False`, avoiding premature scanned diagnosis

### Requirement: Use available local analyzers with fallback
PDF inspection MUST prefer available local PDF libraries and fall back to the built-in stream analyzer when those libraries are unavailable.

#### Scenario: Optional PDF library is absent
- **WHEN** no optional PDF parsing library is installed
- **THEN** inspection attempts the built-in analyzer without requiring network access

#### Scenario: Built-in analyzer reads content streams and ToUnicode CMaps
- **WHEN** a text PDF stores its content stream with FlateDecode, ASCII85Decode, or ASCII85 wrapping Flate, using literal strings or hex strings with ToUnicode CMap
- **THEN** the built-in analyzer decodes text and CJK mappings, reporting its text layer and classifying it consistently with library analyzers

### Requirement: Analyze every PDF page individually
The page-level analyzer MUST inspect every page of a PDF (not only the first sampled pages) and return 1-based `PageProfile` entries with `text_based`, `scanned`, `hybrid`, `blank`, or `unknown` classification, CJK-aware effective character counts, image presence, optional image coverage, an `needs_ocr` recommendation, and per-page warnings. Document-level `inspect_pdf()` MUST use that full per-page analysis when a PDF library is available.

#### Scenario: Long PDF with text pages followed by scanned pages
- **WHEN** a PDF has 10 or more digital text pages followed by scanned image-only pages
- **THEN** the page-level analyzer reports all pages with 1-based page numbers, classifies the later pages as `scanned` with `needs_ocr=True`, and `inspect_pdf()` classifies the document as `hybrid`

#### Scenario: Blank page is distinct from unknown and scanned
- **WHEN** a page contains no extractable text and no images
- **THEN** it is classified as `blank` with `has_text_layer=False`, `has_images=False`, and `needs_ocr=False`

#### Scenario: Corrupted, empty, or missing PDF
- **WHEN** the input path is missing, 0 bytes, or structurally unreadable
- **THEN** the page-level analyzer returns an empty list without raising unhandled exceptions

### Requirement: Route PDF pages independently
The page-level router MUST decide how each analyzed PDF page is processed (`native`, `ocr`, or `skip`) and return independent 1-based `PageResult` entries without concatenating whole-document Markdown or changing default conversion behavior.

#### Scenario: Text pages use native extraction without OCR
- **WHEN** a page is classified as `text_based`
- **THEN** the router routes it to `native` extraction and does not send it to OCR

#### Scenario: Scanned and hybrid pages use whole-page OCR
- **WHEN** a page is classified as `scanned` or `hybrid`
- **THEN** the router routes it to whole-page `ocr` without binding to a single OCR vendor

#### Scenario: Blank and unknown pages are skipped without OCR
- **WHEN** a page is classified as `blank` or `unknown`
- **THEN** the router keeps its 1-based page number with route `skip` and empty content, does not send it to OCR, and records a warning for `unknown` pages

#### Scenario: Single page failure is isolated
- **WHEN** extraction or OCR fails on one page of a multi-page PDF
- **THEN** the router records the failure and 1-based page number on that `PageResult` and continues processing the remaining pages

### Requirement: Merge page results in order
The page-result merger MUST combine independent per-page `PageResult` entries into a single ordered `MergedDocument` sorted by 1-based `page_number`, preserving every page entry and its provenance (`route`, `engine`, `source_type`, `warnings`, `error`) without altering default conversion behavior.

#### Scenario: Out-of-order pages are merged in ascending page order
- **WHEN** `PageResult` entries are supplied out of order
- **THEN** the merger orders `MergedDocument.pages` ascending by 1-based `page_number` and concatenates non-empty page text and Markdown in that order

#### Scenario: Blank and skipped pages preserve position without invented text
- **WHEN** a `PageResult` is blank or skipped
- **THEN** the merger keeps the page in `MergedDocument.pages` with empty text and does not insert placeholder text into concatenated Markdown

#### Scenario: Failed pages, gaps, and duplicates are recorded in warnings
- **WHEN** a page has an error, or page numbers contain a gap or duplicate
- **THEN** the merger records the issue and 1-based page number in `MergedDocument.warnings`, does not invent missing or failed page content, and still merges the remaining pages in order

### Requirement: Evaluate merged page quality with rule-based diagnostics
The quality evaluator MUST inspect an already-merged `MergedDocument` using local, rule-based checks and return a `QualityReport` (`good`, `warning`, `poor`, or `unknown`) without using AI models, computing CER/WER, mutating the input document, or discarding converted content.

#### Scenario: Clean merged document is rated good
- **WHEN** all expected 1-based pages are present with non-empty output (or explicitly blank pages), no failed pages, and low replacement-character and repetition ratios
- **THEN** the evaluator returns `status="good"` with `page_coverage=1.0`

#### Scenario: Failed pages, missing pages, high empty-output risk, or high replacement-character ratio are rated poor
- **WHEN** a merged document has failed pages, page-number gaps lowering `page_coverage` below `1.0`, substantial empty output on non-blank pages, or a high `U+FFFD` replacement-character ratio
- **THEN** the evaluator records the 1-based `failed_pages`, metrics, and warnings and returns `status="poor"` without raising or discarding content

#### Scenario: Duplicates, unknown skipped pages, moderate replacement characters, or high repetition are rated warning
- **WHEN** a merged document is not `poor` but contains duplicate page numbers, unknown skipped pages, moderate `U+FFFD` replacement characters, or repeated non-trivial lines
- **THEN** the evaluator returns `status="warning"` and leaves the document text unchanged

#### Scenario: Empty merged document is rated unknown
- **WHEN** the merged document has no page entries
- **THEN** the evaluator returns `status="unknown"` with `page_coverage=0.0`



