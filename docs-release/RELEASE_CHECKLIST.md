# v0.3.0 release verification checklist

Use this list before tagging `v0.3.0`. The macOS app stays ad-hoc signed for
local use. Developer ID signing and Apple notarization are not planned.

Package version: `0.3.0` in `pyproject.toml`, `document_converter.__version__`,
`scripts/packaging/build_macos.py`, and `CHANGELOG.md`.

## Local smoke tests

- [ ] `python -m pip install -e ".[dev,web]"` in a clean virtual environment
- [ ] `document-converter --version` prints `0.3.0`
- [ ] `document-converter --help` lists `convert`, `inspect`, `list-engines`, `web`, and `mcp`
- [ ] `document-converter convert --help` lists `--frontmatter`, `--obsidian`, `--clean-ocr`, `--mode`, and `--version` is on the root command
- [ ] Convert a UTF-8 Markdown file to Markdown and HTML
- [ ] `document-converter web` serves the workbench on loopback only
- [ ] Workbench: inspect an upload, convert, watch per-page progress, preview Markdown, copy Markdown, and export an Obsidian ZIP
- [ ] Optional: `document-converter convert INPUT --to md --clean-ocr` leaves tables, fenced code, headings, and YAML frontmatter intact

## Automated checks

- [ ] `python -m pytest`
- [ ] `FORCE_COLOR=1 python -m pytest`
- [ ] `python -m benchmarks.score_layout_cleanup`
- [ ] `document-converter list-engines`

## macOS PyInstaller candidate (Apple Silicon)

Build on a Mac. Linux and Windows CI do not produce the `.app`.

- [ ] `RELEASE_PROFILE=office-ocr` (or `pdf` / `text`) via `scripts/packaging/bootstrap_macos.sh`
- [ ] Candidate `--diagnostics` reports the expected profile, `"frozen": true`, and `"forbidden_loaded": []`
- [ ] `python scripts/packaging/audit_notices.py --profile office-ocr` (needs network)
- [ ] Frozen app converts a text-layer PDF, and the `office-ocr` profile also converts a Word file, a scanned PDF, and a photo
- [ ] `BUILD_MANIFEST.json` keeps `"distribution_ready": false`
- [ ] Signature is ad-hoc (`codesign --sign -`). No Developer ID certificate, no `notarytool`, no stapling
- [ ] Recipients open a received app once through **System Settings › Privacy & Security › Open Anyway**. Do not disable Gatekeeper

See [`macos.md`](macos.md) and [`macos-vm-verification.md`](macos-vm-verification.md).

## Maintainer tag and GitHub release

These steps are manual. Do not create the tag from an automation branch.

- [ ] Confirm `main` is the intended commit and CI is green
- [ ] Confirm `CHANGELOG.md` has a `## [0.3.0]` section covering Workbench 0.3.0, layout reconstruction, page progress, preview/copy, `localStorage`, `--clean-ocr`, Obsidian ZIP export, and the layout/cleanup scorecard
- [ ] Create an annotated tag: `git tag -a v0.3.0 -m "Document Converter 0.3.0"`
- [ ] Push the tag: `git push origin v0.3.0`
- [ ] Draft a GitHub release from that tag with the changelog notes
- [ ] Attach a macOS candidate ZIP only after the Mac verification above; keep it marked as an unsigned local candidate
