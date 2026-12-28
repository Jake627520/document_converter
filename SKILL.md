---
name: document-converter
description: Convert local documents such as PDF, DOCX, PPTX, XLSX, EPUB, HTML, images and text into Markdown, HTML, JSON, or plain text. Prefer local/offline processing. Use Docling as the primary engine and optionally fall back to Marker or MinerU for difficult PDFs/OCR, or to macOS's built-in OCR (apple-vision) for scans and photos.
---

# Document Converter Skill

Use this skill when the user asks to convert one or more documents between source formats and Markdown/HTML/JSON/text.

## Goals
- Keep document processing local by default.
- Preserve headings, reading order, tables, formulas, lists, images and captions where the parser supports them.
- Support single files and directories.
- Let the user select one or more outputs: md, html, json, txt.
- Do not upload documents to a remote service unless the user explicitly requests a remote/API mode.
- Prefer `docling` for general document conversion.
- Use `marker` or local `mineru` when explicitly requested or when Docling fails and the corresponding backend is installed.
- Use `docling-office` for Word, PowerPoint and Excel where only Docling's model-free readers are installed, and `apple-vision` on macOS for scans and photos when no model-based OCR can run.

## Commands
`document-converter --version` prints the package version (`0.3.0`).

```bash
document-converter convert INPUT --to md
document-converter convert INPUT --to html
document-converter convert INPUT --to md --to html --to json
document-converter convert INPUT --output ./out --images referenced
document-converter convert ./docs --to md --to html --output ./out
document-converter convert INPUT --engine auto
document-converter convert INPUT --engine auto --mode fast
document-converter convert INPUT --engine auto --mode balanced
document-converter convert INPUT --engine auto --mode high-fidelity
document-converter convert INPUT --engine docling
document-converter convert INPUT --engine marker
document-converter convert INPUT --engine mineru
document-converter convert INPUT --engine docling-office   # .docx .pptx .xlsx, no model
document-converter convert INPUT --engine apple-vision     # macOS built-in OCR, scans and photos
document-converter convert INPUT --to md --obsidian --images referenced
document-converter convert INPUT --to md --frontmatter
document-converter convert INPUT --to md --clean-ocr
document-converter inspect INPUT
document-converter list-engines
document-converter web --port 8765
document-converter mcp
```

The local workbench (`document-converter web`) inspects uploads, shows per-page progress, previews Markdown beside a PDF, copies Markdown, stores preferences in `localStorage`, and can export an Obsidian-ready ZIP.

## Engine policy
1. `auto` with `--mode balanced` (the default): Docling first.
2. If Docling fails and Marker is installed, retry with Marker for PDF/image inputs.
3. If still unavailable/failing and local MinerU is installed, retry with MinerU.
4. For a scanned PDF or an image on macOS, then try `apple-vision`; for `.docx` `.pptx` `.xlsx`, `docling-office`.
5. `--mode fast` prefers `text_direct` / `docling-native` and uses Apple Vision or another OCR engine only for scanned or uncovered pages.
6. `--mode high-fidelity` prefers Marker, MinerU, then full Docling. If Marker or MinerU is not installed, conversion continues and a warning names the missing engine.
7. An explicit `--engine` other than `auto` overrides mode routing.
8. Never silently use a cloud API.
9. Report which engine was used, and that recognized text should be checked when OCR ran.
10. From source, Docling conversions run in a child process so `--timeout` and Workbench cancel can kill the worker and reclaim memory. Frozen packaged apps keep the in-process runner so they do not relaunch the GUI.

## Output policy
- `md`: UTF-8 Markdown.
- `html`: complete HTML document.
- `json`: normalized Docling JSON when available.
- `txt`: Markdown-derived plain text.
- `--images referenced` writes assets beside the output and references them from MD/HTML.
- `--images embedded` embeds image data when the backend supports it.
- `--images none` uses parser defaults/placeholders.
- `--frontmatter` / `--obsidian` prepend YAML frontmatter with the source filename, mode, engine, ISO-8601 timestamp, separate page-coverage metrics, and warnings. Coverage never includes a fake accuracy percentage. Referenced images stay in the deterministic `<stem>_assets/` folder.
- `document-converter mcp` starts a local stdio MCP server for `inspect_document`, `convert_document`, and `list_engines`. It reads local paths only. Optional `--allowed-root DIR` (repeatable) or `DOCUMENT_CONVERTER_ALLOWED_ROOTS` restricts reads to those directories after resolving symlinks; leave both unset to keep the previous local-path behavior.

## Safety/privacy
Local files stay local unless the user explicitly selects a remote engine. Do not send document contents to third-party services.
