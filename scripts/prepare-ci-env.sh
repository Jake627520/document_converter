#!/usr/bin/env bash
# prepare-ci-env.sh: reusable CI and local setup/verify for document_converter.
#
# Modes (combine flags; each prints PASS or FAIL):
#   --fonts                 Verify a CJK font from tests/ocr_samples.py is present.
#   --ensure-fonts          If none is present, download an open CJK face into
#                           ~/.cache/document-converter/fonts, then verify.
#   --docling-parse         Import docling_parse and print its version.
#   --warm-docling-models   Download Docling layout and table models (network
#                           allowed). RapidOCR is skipped: the offline Docling
#                           job converts digital PDFs, not scans.
#   --all                   Run --fonts, --docling-parse, and --warm-docling-models.
#
# Python is taken from .venv/bin/python when that file exists, otherwise from
# python or python3 on PATH. Safe to re-run: font download and model warm skip
# work that is already on disk.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

if [[ -x "${REPO_ROOT}/.venv/bin/python" ]]; then
  PYTHON="${REPO_ROOT}/.venv/bin/python"
elif command -v python >/dev/null 2>&1; then
  PYTHON="python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="python3"
else
  echo "FAIL: no Python interpreter found (.venv/bin/python, python, or python3)"
  exit 1
fi

DO_FONTS=0
ENSURE_FONTS=0
DO_DOCLING_PARSE=0
DO_WARM=0

usage() {
  sed -n '2,16p' "$0"
}

if [[ $# -eq 0 ]]; then
  usage
  exit 2
fi

while [[ $# -gt 0 ]]; do
  case "$1" in
    --fonts) DO_FONTS=1 ;;
    --ensure-fonts) ENSURE_FONTS=1; DO_FONTS=1 ;;
    --docling-parse) DO_DOCLING_PARSE=1 ;;
    --warm-docling-models) DO_WARM=1 ;;
    --all) DO_FONTS=1; DO_DOCLING_PARSE=1; DO_WARM=1 ;;
    -h|--help) usage; exit 0 ;;
    *)
      echo "FAIL: unknown option: $1"
      usage
      exit 2
      ;;
  esac
  shift
done

FONT_URL="https://github.com/google/fonts/raw/main/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf"

verify_fonts() {
  "${PYTHON}" - <<'PY'
from pathlib import Path
import sys

sys.path.insert(0, ".")
from tests.ocr_samples import FONTS

for candidate in FONTS:
    if Path(candidate).is_file():
        print(f"PASS: CJK font found: {candidate}")
        raise SystemExit(0)

print("FAIL: no CJK font found among:")
for candidate in FONTS:
    print(f"  {candidate}")
raise SystemExit(1)
PY
}

download_font_if_needed() {
  if verify_fonts; then
    return 0
  fi
  local dest_dir="${HOME}/.cache/document-converter/fonts"
  local dest="${dest_dir}/NotoSansSC-wght.ttf"
  mkdir -p "${dest_dir}"
  if [[ -f "${dest}" ]]; then
    echo "PASS: downloaded CJK font already present: ${dest}"
    return 0
  fi
  echo "Downloading open CJK font to ${dest}"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL -L --retry 3 --retry-delay 2 -o "${dest}.part" "${FONT_URL}"
  elif command -v wget >/dev/null 2>&1; then
    wget -q -O "${dest}.part" "${FONT_URL}"
  else
    echo "FAIL: curl or wget is required to download a CJK font"
    return 1
  fi
  mv "${dest}.part" "${dest}"
  echo "PASS: downloaded CJK font: ${dest}"
}

verify_docling_parse() {
  "${PYTHON}" - <<'PY'
import importlib.metadata as metadata
import sys

try:
    import docling_parse
except Exception as exc:
    print(f"FAIL: docling_parse import failed: {exc}")
    raise SystemExit(1)

version = getattr(docling_parse, "__version__", None) or metadata.version("docling-parse")
print(f"PASS: docling_parse {version} from {docling_parse.__file__}")
PY
}

warm_docling_models() {
  # Layout snapshot is what HF_HUB_OFFLINE tests need; table structure is used
  # by the Docling table-conversion checks in the same suite.
  if ! "${PYTHON}" - <<'PY'
from docling.utils.model_downloader import download_models

download_models(
    progress=False,
    with_layout=True,
    with_tableformer=True,
    with_code_formula=False,
    with_picture_classifier=False,
    with_rapidocr=False,
)
print("PASS: Docling layout and table models are cached")
PY
  then
    echo "FAIL: could not warm Docling model cache"
    return 1
  fi
}

if [[ "${ENSURE_FONTS}" -eq 1 ]]; then
  download_font_if_needed
fi
if [[ "${DO_FONTS}" -eq 1 ]]; then
  verify_fonts
fi
if [[ "${DO_DOCLING_PARSE}" -eq 1 ]]; then
  verify_docling_parse
fi
if [[ "${DO_WARM}" -eq 1 ]]; then
  warm_docling_models
fi
