#!/usr/bin/env bash
# prepare-ci-env.sh: reusable CI and local setup/verify for document_converter.
#
# Modes (combine flags; each prints PASS or FAIL):
#   --fonts                 Verify a CJK font is present. Checks the same paths
#                           as tests/ocr_samples.py without importing that
#                           module, so this can run before Pillow is installed.
#   --ensure-fonts          If none is present, download an open CJK face into
#                           ~/.cache/document-converter/fonts, then verify.
#   --docling-parse         Import docling_parse and print its version.
#   --warm-docling-models   Download Docling layout, table, and RapidOCR models
#                           (network allowed) into ~/.cache/docling/models and
#                           print DOCLING_ARTIFACTS_PATH for HF_HUB_OFFLINE runs.
#                           RapidOCR is included because artifacts_path mode
#                           initializes OCR even for digital PDFs.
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

# Pin google/fonts at the commit that last updated NotoSansSC[wght].ttf.
# SHA-256 is of ofl/notosanssc/NotoSansSC[wght].ttf at that commit.
FONT_COMMIT="2894aab31764f10f29c421bdfd2340d3b382d384"
FONT_SHA256="a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"
FONT_URL="https://github.com/google/fonts/raw/${FONT_COMMIT}/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf"
FONT_CACHE_NAME="NotoSansSC-wght.ttf"

usage() {
  sed -n '2,16p' "${SCRIPT_DIR}/prepare-ci-env.sh"
}

sha256_file() {
  "${PYTHON}" - "$1" <<'PY'
import hashlib
import sys
from pathlib import Path

path = Path(sys.argv[1])
digest = hashlib.sha256()
with path.open("rb") as handle:
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        digest.update(chunk)
print(digest.hexdigest())
PY
}

verify_font_sha256() {
  local path="$1"
  local actual
  if [[ ! -f "${path}" ]]; then
    echo "FAIL: CJK font file is missing: ${path}"
    return 1
  fi
  actual="$(sha256_file "${path}")"
  if [[ "${actual}" != "${FONT_SHA256}" ]]; then
    echo "FAIL: CJK font SHA-256 mismatch for ${path}: expected ${FONT_SHA256}, got ${actual}"
    return 1
  fi
}

accept_downloaded_font() {
  local part="$1"
  local dest="$2"
  if ! verify_font_sha256 "${part}"; then
    rm -f "${part}"
    echo "FAIL: downloaded CJK font failed SHA-256 verification; removed ${part}"
    return 1
  fi
  mv "${part}" "${dest}"
}

verify_cached_download_if_present() {
  local candidate
  local -a candidates=()
  candidates+=("${HOME}/.cache/document-converter/fonts/${FONT_CACHE_NAME}")
  candidates+=("$("${PYTHON}" - <<'PY'
from pathlib import Path
print(Path.home() / ".cache" / "document-converter" / "fonts" / "NotoSansSC-wght.ttf")
PY
)")
  for candidate in "${candidates[@]}"; do
    if [[ -f "${candidate}" ]]; then
      if ! verify_font_sha256 "${candidate}"; then
        echo "FAIL: cached CJK font failed SHA-256 verification: ${candidate}"
        return 1
      fi
    fi
  done
}

verify_fonts() {
  # Keep this list aligned with tests/ocr_samples.py FONTS. Do not import that
  # module here: it needs Pillow, and some CI jobs check fonts before install.
  "${PYTHON}" - <<'PY'
import os
from pathlib import Path

downloaded = Path.home() / ".cache" / "document-converter" / "fonts"
windows_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
fonts = (
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msjh.ttc",
    "C:/Windows/Fonts/simsun.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msjh.ttc",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    str(windows_fonts / "msyh.ttc"),
    str(windows_fonts / "msjh.ttc"),
    str(windows_fonts / "simsun.ttc"),
    str(windows_fonts / "simhei.ttf"),
    str(downloaded / "NotoSansSC-wght.ttf"),
    str(downloaded / "wqy-zenhei.ttc"),
)

for candidate in fonts:
    if Path(candidate).is_file():
        print(f"PASS: CJK font found: {candidate}")
        raise SystemExit(0)

print("FAIL: no CJK font found among:")
for candidate in fonts:
    print(f"  {candidate}")
raise SystemExit(1)
PY
}

download_font_if_needed() {
  local dest_dir="${HOME}/.cache/document-converter/fonts"
  local dest="${dest_dir}/${FONT_CACHE_NAME}"
  mkdir -p "${dest_dir}"
  if [[ -f "${dest}" ]]; then
    if ! verify_font_sha256 "${dest}"; then
      echo "FAIL: cached CJK font failed SHA-256 verification: ${dest}"
      return 1
    fi
    echo "PASS: downloaded CJK font already present: ${dest}"
    return 0
  fi
  if verify_fonts; then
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
  accept_downloaded_font "${dest}.part" "${dest}"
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

docling_artifacts_path() {
  # Native home path with forward slashes, so Windows Python and Git Bash agree.
  "${PYTHON}" - <<'PY'
from pathlib import Path
print((Path.home() / ".cache" / "docling" / "models").as_posix())
PY
}

warm_docling_models() {
  # download_models writes local_dir folders under cache_dir/models. Runtime
  # with artifacts_path unset looks in the Hugging Face hub cache instead, so
  # HF_HUB_OFFLINE tests must set DOCLING_ARTIFACTS_PATH to this directory.
  # Table structure is used by the Docling table-conversion checks. RapidOCR
  # is required because the default PDF pipeline initializes OCR even for
  # digital pages, and artifacts_path refuses a download at that point.
  if ! "${PYTHON}" - <<'PY'
from docling.utils.model_downloader import download_models

download_models(
    progress=False,
    with_layout=True,
    with_tableformer=True,
    with_code_formula=False,
    with_picture_classifier=False,
    with_rapidocr=True,
)
print("PASS: Docling layout, table, and RapidOCR models are cached")
PY
  then
    echo "FAIL: could not warm Docling model cache"
    return 1
  fi
  local artifacts_path
  artifacts_path="$(docling_artifacts_path)"
  echo "PASS: set DOCLING_ARTIFACTS_PATH=${artifacts_path} for HF_HUB_OFFLINE runs"
  if [[ -n "${GITHUB_ENV:-}" ]]; then
    echo "DOCLING_ARTIFACTS_PATH=${artifacts_path}" >> "${GITHUB_ENV}"
  fi
}

main() {
  local DO_FONTS=0
  local ENSURE_FONTS=0
  local DO_DOCLING_PARSE=0
  local DO_WARM=0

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

  if [[ "${ENSURE_FONTS}" -eq 1 ]]; then
    download_font_if_needed
  fi
  if [[ "${DO_FONTS}" -eq 1 ]]; then
    verify_cached_download_if_present
    verify_fonts
  fi
  if [[ "${DO_DOCLING_PARSE}" -eq 1 ]]; then
    verify_docling_parse
  fi
  if [[ "${DO_WARM}" -eq 1 ]]; then
    warm_docling_models
  fi
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
