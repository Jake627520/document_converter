# Local installer distribution

Updated: 2026-12-17.

The original Document Converter code and documentation are under the MIT License, Copyright (c) 2026 Jake Chiu. Anyone may use, copy, modify, and redistribute that material under the MIT License, provided the copyright notice and the permission notice are included in all copies or substantial portions. The MIT License applies from the commit that first replaces the root `LICENSE` with the MIT License text. There is no release tag for that change. Copies received earlier under the previous proprietary license do not automatically become MIT. Third-party components keep their own licenses and rights; every third-party term still applies to a package that bundles that component.

The source repository is public. The installation packages are not published with it. Building or redistributing a package does not remove the notice, inventory, profile, or review requirements below.

## Current license and historical draft

The root `LICENSE` is the MIT License. It is the authoritative license for the original code and documentation and carries `Copyright (c) 2026 Jake Chiu`. The choice of marking does not establish the complete chain of copyright ownership or authority to license every contribution.

An earlier drafting copy of the previous proprietary license, which still carried a copyright-holder placeholder, was removed from the working tree when the repository was made public. It remains in git history and must never be distributed or substituted for the root `LICENSE`. Each package must carry the complete root `LICENSE` alongside its applicable third-party material and pass the artifact review described below.

## Release scope

Three reviewed profiles exist; each installer states which one it is in its inventory and its `--diagnostics` output.

- **`text`** (the first installer): the local interface and Markdown/plain-text conversion. PDF, Office, OCR and model-backed conversion are outside its scope. The build must exclude Docling, PyMuPDF/MuPDF, Marker, MinerU, their model weights and other PDF/OCR engines.
- **`pdf`**: the `text` profile plus PDFs that already carry a text layer, read by Docling's model-free `NativePdfPipeline` with `pypdfium2`. Office, OCR and model-backed conversion stay outside its scope. The build must exclude Docling's model-based pipeline, every model weight, any deep-learning runtime, PyMuPDF/MuPDF, Marker and MinerU.
- **`office-ocr`**: Word, PowerPoint and Excel (`.docx`, `.pptx`, `.xlsx`), PDFs, images (`.png`, `.jpg`, `.jpeg`, `.webp`), Markdown and UTF-8 text. Office files are read by Docling's model-free Office readers (`python-docx`, `python-pptx`, `openpyxl`). A PDF text layer is read first, and OCR is used only when no text layer is found. OCR is the text recognition built into macOS (Apple Vision) via PyObjC. The build must not bundle an OCR engine, model weights or a deep-learning runtime.

Inspecting the actual artifact is required to confirm each profile's scope. A dependency already installed in a developer's global Python environment is not an approved bundle component.

Other engines may be considered later after their exact packages, dependencies, model artifacts and intended use have been reviewed. A user who installs an engine separately must comply with that engine's terms. The MIT License for the original code and documentation does not grant rights in that engine.

## Documents carried with each installer

The build places these files under `legal/` beside the distributed application and embeds the same directory at `Document Converter.app/Contents/Resources/legal/`:

1. `LICENSE`, the MIT License, with the copyright notice for the original code and documentation.
2. `THIRD_PARTY_NOTICES.md` with the explanation of independent third-party rights.
3. `LICENSE_AUDIT.md` and this `PRIVATE_DISTRIBUTION.md` with the release scope and review limits.
4. `THIRD_PARTY_INVENTORY.json`, generated for the build, with exact versions, runtime versus build-only roles, and the paths to original license and notice material; the build also carries the resolved `requirements*.lock` files.
5. `third-party/<package>/` with the original license, copyright, `NOTICE` and attribution texts required for actual included components, including the Python runtime and bundled bootloader/native code.

The inventory is generated for each build. These source documents do not substitute for it and do not assert that a build has already passed review. A web link or an SPDX label alone does not replace a required original notice. Keep source/offer material with the artifact where its license requires it.

## Before handing over a package

- Inspect the final inventory and files against the release scope. Resolve missing license texts, unidentified components and applicable source/notice obligations before release.
- Present the MIT terms for the original code and documentation before installation or first use and keep them accessible afterward. Record the package version and checksum with the provided terms; do not claim this alone establishes enforceable assent in every jurisdiction.
- Provide accurate instructions for the included formats and local operation. Do not advertise a feature the package's profile excludes, or an engine or model's commercial clearance. The `text` profile excludes PDF, Office and OCR. The `pdf` profile excludes Office, OCR and scanned-PDF conversion. The `office-ocr` profile excludes legacy `.doc`, `.ppt` and `.xls`, and its OCR output uses heuristic layout reconstruction rather than a deep-learning layout model.
- A `pdf` profile package must carry the FreeType and Independent JPEG Group acknowledgements in its distribution documentation; `THIRD_PARTY_NOTICES.md` in `legal/` does so. Do not use those projects' names, or the Unicode/ICU copyright holders' names, in advertising or promotion without their permission.
- Keep copies with the copyright notice, the MIT permission notice, and the third-party material. Preserve independent third-party rights.

## Review boundary

The MIT License does not promise zero legal risk or lawyer approval. Its disclaimer is limited by applicable law, and mandatory rights remain effective. Applicable contract formation, consumer rules, intellectual-property ownership and license compatibility may depend on the parties, the jurisdiction and the exact distribution.

On 2026-10-13 the repository was made public under the proprietary `LICENSE` then in force. That decision covered visibility only. It is history, not the current license. The current grant is the MIT License described above. Copies received earlier under the previous proprietary license do not automatically become MIT.
