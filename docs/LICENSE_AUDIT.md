# License and third-party review status

Updated: 2026-12-16.

The source repository is public. Visibility is an access setting, not a license or a compliance finding. The original Document Converter code and documentation are under the MIT License, Copyright (c) 2026 Jake Chiu. The MIT License applies from the commit that first replaces the root `LICENSE` with the MIT License text. There is no release tag for that change. Copies received earlier under the previous proprietary license do not automatically become MIT. A public repository does not relicense third-party components; their terms apply the same either way. This document records evidence and release requirements; it does not establish that every combination or jurisdiction has been legally cleared.

## Original Software and first installer

The original Document Converter code and documentation use the MIT License in the root `LICENSE`, Copyright (c) 2026 Jake Chiu. Anyone may use, copy, modify, and redistribute that material, provided the copyright notice and the permission notice are kept. The MIT License applies from the commit that first replaces the root `LICENSE` with the MIT License text. There is no release tag for that change. Copies received earlier under the previous proprietary license do not automatically become MIT. The grant applies only to material the copyright holder owns or is authorized to license. Third-party components keep their own licenses, and non-waivable statutory rights are preserved.

The copyright marking `Copyright (c) 2026 Jake Chiu` follows the marking style of the copyright holder's earlier personal projects, as verified in one of them at the time of this review. It is the marking selected for this release, not a finding that all project rights belong to that individual. Contribution, employment/commission and third-party rights chains remain unverified; the license grants only rights the copyright holder owns or is authorized to license. The root `LICENSE` is authoritative.

The first installer, now the `text` profile, is scoped to the local interface and Markdown/plain-text conversion. Docling, PyMuPDF/MuPDF, Marker, MinerU, OCR/PDF engines, and model weights are excluded from it. This is a build requirement, not proof of artifact contents. Only the generated inventory and inspection of the built files can establish the actual contents of a specific package.

A second reviewed profile, `pdf`, was added after this audit was first written and supersedes its "Docling excluded" statement for that profile only. It adds Docling's model-free `NativePdfPipeline` (`docling-slim`, `docling-core`, `docling-parse`) and `pypdfium2` with the PDFium build it ships. It still excludes Docling's model-based pipeline and every model weight, OCR, any deep-learning runtime, PyMuPDF/MuPDF, Marker and MinerU, and its packaging enforces that with forbidden-module and forbidden-distribution checks. The `text` profile's scope is unchanged.

## Dated evidence for separately installed engines

The following upstream sources were consulted on 2026-10-09. A verified statement about one package version does not cover its dependencies or models.

| Component | Evidence checked | Consequence and remaining scope |
|---|---|---|
| PyMuPDF 1.28.0 / MuPDF | The upstream [1.28.0 COPYING](https://github.com/pymupdf/PyMuPDF/blob/1.28.0/COPYING) contains AGPL v3; the [official licensing page](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright) describes AGPL and commercial licensing | The original Software's license does not cover PyMuPDF. A proposed combined distribution or network deployment needs review of the exact code, applicable AGPL obligations, or an appropriate commercial agreement |
| Docling 2.97.0 | Maintainer-published [versioned PyPI page](https://pypi.org/project/docling/2.97.0/) identifies the code license as MIT and states individual model licenses must be consulted; [current upstream LICENSE](https://github.com/docling-project/docling/blob/main/LICENSE) was also read | Exact resolved package license files, transitive dependencies, and actual model/checkpoint terms remain to be collected. The 2.97.0 archive's original license text was not extracted in this review; the current branch text is not a replacement for it |
| Marker 2.0.0 | [Versioned upstream LICENSE](https://github.com/datalab-to/marker/blob/v2.0.0/LICENSE) is Apache-2.0; [versioned README](https://github.com/datalab-to/marker/blob/v2.0.0/README.md#commercial-usage) distinguishes code from modified AI Pubs Open Rail-M model terms and describes commercial limits | Apache-2.0 for code does not grant model rights. Actual Surya and other artifacts, revisions, original terms, use conditions, and any separately acquired commercial license remain unverified |
| MinerU / Magic-PDF | The pre-change repository declared `magic-pdf>=0.9,<2`, while `document_converter/engines/command_engine.py` described a MinerU 4.x command and `cli.py` recommended MinerU 4.x | Package/API mismatch is recorded; no license conclusion is drawn from a different version. Resolve the actual package, executable, version, dependencies, and model artifacts before enabling or distributing this profile. Resolved on 2026-10-16: see "MinerU's commands and telemetry" below |

The local `python3` metadata inspection on 2026-10-09 found PyMuPDF 1.28.0 in `/opt/homebrew/lib/python3.14/site-packages`. It did not find Docling, Marker, Magic-PDF, MinerU, or Surya in that interpreter. This is a developer-environment observation, not the installer inventory. The PDF detector contains `import fitz` in `document_converter/detector.py`; a package need not appear in the project's declared dependencies to be used when available in the runtime environment.

## `pdf` profile evidence (2026-10-12 and 2026-10-13)

- **Inventory.** The profile pins 60 distributions (`scripts/packaging/requirements-macos-arm64-pdf.txt` and its hash lock). Their recorded license metadata, read from an environment installed from that pinned set on 2026-10-13, is permissive for every runtime distribution except the two listed next: MIT, BSD, Apache-2.0, ISC, PSF, MIT-CMU and similar. No GPL- or AGPL-licensed runtime code is bundled.
- **Weak copyleft and exceptions.** `certifi` (MPL-2.0) and `tqdm` (MPL-2.0 and MIT) are bundled unmodified. PyInstaller is GPL-2.0-or-later with its Bootloader exception, whose shipped text permits distributing the embedded bootloader without restriction from those files; `pyinstaller-hooks-contrib` is a build-time dependency.
- **Docling.** `docling-slim` 2.142.0, `docling-core` 2.104.0 and `docling-parse` 7.22.4 record MIT (read from the installed wheels on 2026-11-08, when the profile moved to Pillow 13); the [PyPI page for docling 2.138.0](https://pypi.org/project/docling/) also records MIT. The bundled pipeline loads no model.
- **PDFium components.** The pinned macOS arm64 `pypdfium2` 5.14.0 wheel ships 18 license files under its `dist-info/licenses/`. Read on 2026-10-13, two require a statement in the distribution documentation for executable-only distribution: the FreeType Project License ("based in part of the work of the FreeType Team") and the IJG License ("based in part on the work of the Independent JPEG Group"). `THIRD_PARTY_NOTICES.md` carries both. libpng and zlib request but do not require acknowledgement. FreeType, IJG, libjpeg-turbo and the Unicode/ICU terms forbid use of their names in advertising without permission.
- **Notice collection.** Until 2026-10-12 the collector matched notice files by name only and dropped every file shipped under `<dist-info>/licenses/` with an upstream name, 21 of them for this profile, including the 18 PDFium files above. It now also matches that standardised location. `latex2mathml` 3.81.0 and 3.81.1 ship no license file at all, so the profile pins 3.80.0, which does. `scripts/packaging/audit_notices.py` checks every pinned wheel against the build's own rule without installing it.
- **Built artifact.** A `pdf` candidate built on an Apple Silicon Mac on 2026-10-12 carried 124 notice files across 60 packages, and its frozen application reported no forbidden module loaded (`verification/2026-10-12-macos-pdf-candidate/REPORT.md`).

## Optional engines, re-checked 2026-10-13

These remain outside both profiles. The PyPI metadata and license texts were read again on 2026-10-13:

| Component | Evidence | Consequence |
|---|---|---|
| PyMuPDF 1.28.2 | [PyPI](https://pypi.org/project/pymupdf/) records "Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License" | Unchanged: not to be bundled under the original Software's terms without a commercial agreement or an AGPL-compliant release |
| MinerU 4.0.12 | [PyPI](https://pypi.org/project/mineru/) records `LicenseRef-MinerU-Open-Source-License`; the [upstream LICENSE](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md) is Apache-2.0 with additional terms: commercial use is permitted without a separate licence unless monthly active users exceed 100 million or monthly revenue exceeds USD 20 million, an online service offered to third parties must indicate prominently that it uses MinerU, and the licence terminates automatically on breach | Supersedes the earlier unresolved row. The older `magic-pdf` 1.3.12 package records AGPL-3.0. MinerU's model artifacts were not reviewed |
| Marker 2.0.0 / Surya 0.22.1 | [PyPI](https://pypi.org/project/marker-pdf/) records Apache-2.0 for both packages' code | Unchanged: the model weights carry the separate terms described above |
| Docling model-based pipeline | Model weights are published on Hugging Face; huggingface.co was unreachable from the review environment, so no model card was read | Not reviewed. Irrelevant to both profiles, which bundle no model |

### MinerU's commands and telemetry (2026-10-16)

The `mineru` 4.0.12 wheel was downloaded from PyPI by version and read without being installed or run:

- It provides two commands. `mineru-kit parse INPUT -o OUTPUT --tier standard` parses on the local machine, and switches to a parse service only with `--remote` (mineru.net) or `--remote-url`. `mineru` has no `kit` subcommand, so the adapter's earlier `mineru kit parse` could not succeed.
- Every `mineru` subcommand runs a root callback that prepares usage telemetry, sent to `https://mineru.net/metrics/v2/metrics`. On first run it asks for consent with yes as the default; `mineru telemetry disable` turns it off. Tracing static imports from `mineru-kit parse` reaches no telemetry module.
- Upstream installs it as `pip install "mineru>=4.0,<5"`, and its base requirements include PyTorch, `huggingface-hub` and `modelscope` for its model files.

Consequences in this repository: the adapter runs only `mineru-kit parse`, with no remote option; `list-engines` detects MinerU by `mineru-kit`; and the `mineru` extra installs `mineru>=4,<5` instead of the AGPL-3.0 `magic-pdf`. MinerU stays outside both release profiles. Its model artifacts were not reviewed, and MinerU itself was not run in the review environment.

## Office reader and OCR engines (2026-11-08)

Added to the source install as the `office` and `apple-vision` extras, and as the OCR that Docling's own `docling` extra already brought. None is in either release profile. Package metadata was read from PyPI on 2026-11-08, and the macOS arm64 wheels for CPython 3.12 were downloaded and listed without being installed:

| Component | Evidence | Consequence |
|---|---|---|
| python-docx 1.2.0, python-pptx 1.0.2, openpyxl 3.1.5, et-xmlfile 2.0.0 | PyPI records MIT for each; each wheel ships its license file (`LICENSE`, or `LICENCE.rst` for openpyxl) | Docling's Office readers, installed by `docling-slim[format-office]`. Converting a generated `.docx`, `.pptx` and `.xlsx` with only that extra loaded no PyTorch, ONNX Runtime, OCR or Docling model module and opened no network connection |
| XlsxWriter 3.3.1 | PyPI records BSD-2-Clause | Pulled in by the same extra |
| PyObjC 13.0: `pyobjc-core`, `pyobjc-framework-Vision`, `-CoreML`, `-Quartz`, `-Cocoa` | PyPI records MIT for each. The `-Quartz` and `-Cocoa` wheels ship `LICENSE.txt`; the `pyobjc-core`, `-Vision` and `-CoreML` wheels ship none (12.1, 11.1 and 10.3 do not either), while each one's source distribution carries `License.txt` | Lets Python call Apple's Vision framework, which is part of macOS and is not redistributed. A release that bundles these wheels cannot take their notice from the wheel; resolved for the `office-ocr` profile on 2026-11-09, below |
| `ocrmac` 1.0.1 | MIT, license file in the wheel | Not used: the adapter calls Vision through PyObjC itself, which avoids this package's optional matplotlib and AppKit imports |
| RapidOCR 3.10.0, ONNX Runtime | PyPI records Apache-2.0 and MIT | Brought by the `docling` extra; Docling's automatic OCR selects RapidOCR on Linux and Windows. RapidOCR downloads its recognition models (converted from PaddleOCR) on first use; their terms were not read |
| Apple Vision | Part of macOS; used through its public API on the user's own machine | Nothing is downloaded or redistributed |

## `office-ocr` profile evidence (2026-11-09)

A third reviewed profile, chosen by the owner on 2026-11-08, adds Word, PowerPoint and Excel through `docling-office` and scanned PDFs and images through `apple-vision`. The `text` and `pdf` profiles are unchanged.

- **Inventory.** The profile pins 71 distributions (`scripts/packaging/requirements-macos-arm64-office-ocr.txt` and its hash lock): the `pdf` profile's 60 at the same versions, plus python-docx 1.2.0, python-pptx 1.0.2, openpyxl 3.1.5, et-xmlfile 2.0.0, XlsxWriter 3.3.1, pylatexenc 2.11, and PyObjC 13.0 (`pyobjc-core`, `pyobjc-framework-Vision`, `-CoreML`, `-Quartz`, `-Cocoa`). Resolved for CPython 3.12 on macOS 14 arm64 from PyPI on 2026-11-09; each new hash names the wheel pip selects there (pure Python, or PyObjC's universal2 build).
- **Licenses.** Every added distribution records MIT in its metadata except XlsxWriter, BSD-2-Clause. No GPL- or AGPL-licensed runtime code is added.
- **No OCR engine or model.** RapidOCR, ONNX Runtime, EasyOCR, OpenCV, `ocrmac` and `huggingface-hub` are forbidden distributions, and the launcher refuses to start if any of their modules loads. Text recognition is Apple's Vision framework, part of macOS; nothing of it is copied into the application.
- **PyObjC notices from source distributions.** `pyobjc-core`, `pyobjc-framework-Vision` and `pyobjc-framework-CoreML` 13.0 ship no license file in their wheels (nor did 12.1, 11.1 or 10.3); each source distribution carries `License.txt`, the same MIT text in all three. That text is kept in `scripts/packaging/sdist-notices/<distribution>/13.0/` with a `SOURCE.json` naming the archive, its SHA-256 and the member read. The build uses it only for a wheel without a notice and only for that exact version, copies it to `legal/third-party/<distribution>/sdist/`, and records the archive and its hash in the inventory. `audit_notices.py --profile office-ocr` re-downloads each source distribution, checks its SHA-256 and compares the text. The text names libffi-src as a separate product; the 13.0 wheel and source distribution contain no libffi copy, and the extension uses the system's.
- **Notice matching tightened.** The collector had matched notices by file name alone outside `<dist-info>/licenses/`, so `pyobjc-core`'s test extension `PyObjCTest/copying.cpython-312-darwin.so` and its debug symbols counted as three notices, hiding that the wheel has no license file. Compiled code, source files and `.dSYM` bundles are no longer notices outside that directory. The `text` and `pdf` audits still pass: every pinned wheel carries its own notice.
- **Not yet done.** No `office-ocr` candidate has been built: freezing needs the audited Python build on the owner's Mac. CI installs the lock on an Apple Silicon runner and runs the release unfrozen with the real Vision framework.

## Review rules for every artifact

- Generate the inventory from the actual isolated build environment and retain exact versions, artifact provenance, and hashes where available. Distinguish included runtime components from build/test/audit tools.
- Collect original `LICENSE`, `COPYING`, `NOTICE`, and required attribution material for all included packages, transitive components, Python, and any bundled bootloader/native code. Inspect content, not only classifier strings.
- Check the built files for engines, model caches, native libraries, downloaded assets, and accidental files. A core profile declaration is insufficient by itself.
- If a license requires source, a source offer, modification marking, or additional notices, satisfy the applicable obligation for the artifact. A copied license alone is insufficient.
- Review separately installed engines against the intended use. Optional extras, subprocesses, and a local server are not automatic exceptions to license terms.
- Keep model weights, checkpoints, datasets, and assets separate from package-code license conclusions. Record actual artifact IDs, revisions, terms, notices, and any use restrictions before they are enabled or shipped.

The security workflow's license check reports on the environment it installs and on the names its tool recognizes. Its presence or a pass is not a full artifact or model review. Review each run's output and independently inspect the release inventory.

## Jurisdiction research boundary

The Taiwan [Copyright Act, articles 10, 11, 12 and 37](https://law.moj.gov.tw/LawClass/LawAll.aspx?PCode=J0070017), consulted on 2026-10-09, provides protection upon completion subject to statutory exceptions, addresses employee/commissioned-work ownership and contractual allocation, and defines licensing by the agreed scope. Protection arising automatically does not prove that all project rights belong to this project's named copyright holder; authorship, employment/commission arrangements, incorporated material and authority to license remain relevant.

Mainland China's [Regulations on Computer Software Protection, articles 14 and 18](https://xzfg.moj.gov.cn/front/law/detail?LawID=581), consulted on 2026-10-09, address protection from completion and licensed use by contract, with exercise of rights limited to those expressly granted. This does not establish ownership of every component or remove third-party terms. Across these jurisdictions, repository visibility does not change applicable copying/distribution duties; contract formation, mandatory rights, and whether a combination triggers additional obligations still require analysis of the actual recipient and artifact.

The United States research consulted on 2026-10-09 records [17 USC section 106](https://www.copyright.gov/title17/92chap1.html) reproduction and distribution rights and [chapter 4](https://www.copyright.gov/title17/92chap4.html) notice and registration provisions. Notice or registration is not a universal prerequisite to protection; an applicable third-party license can still require preserving its notices. Supplier location alone does not decide which country's law governs a transaction or contract; the [Copyright Office international guidance](https://www.copyright.gov/international-issues/) describes territorial protection and international arrangements. The applicable law, contract formation and enforceability for a specific recipient remain case-specific.

[Surya 0.22.1 MODEL_LICENSE](https://raw.githubusercontent.com/datalab-to/surya/v0.22.1/MODEL_LICENSE) was reviewed in the separate research and contains additional commercial, competition and output terms. It is a review lead, not a finding that those terms apply to an unidentified model artifact. The [PyMuPDF licensing page](https://pymupdf.io/licensing) distinguishes commercial licensing and OEM distribution: a future commercial bundle would need the actual agreement to cover its intended redistribution, rather than relying on a general commercial label.

## Unverified decisions

The exact first installer inventory, all transitive license texts and notices, models and optional-engine deployment compatibility remain pending until the relevant build or profile is reviewed.

Parts of the original Software were written with an AI coding assistant, as the repository's commit history records. Under the United States Copyright Office's January 2025 report on copyrightability, protection extends to human creative contribution - selection, arrangement and modification - but not to material whose expression an AI system determined, and prompting alone is not authorship. The share of protectable human authorship in the AI-assisted portions has not been assessed, in Taiwan or elsewhere. This bears on how far a copyright license of those portions can be enforced, including the previous proprietary license and the MIT License, not on the third-party terms above. This document gives no conclusion that changing process boundaries avoids copyleft or that the original Software and AGPL material can be combined under these terms. It gives no jurisdiction-specific enforceability opinion or assertion of lawyer approval.

See `PRIVATE_DISTRIBUTION.md` for the release controls and `THIRD_PARTY_NOTICES.md` for notice handling. These files and `LICENSE` accompany the installer in `legal/`; source locations are `docs/PRIVATE_DISTRIBUTION.md`, `THIRD_PARTY_NOTICES.md`, and the root `LICENSE`.
