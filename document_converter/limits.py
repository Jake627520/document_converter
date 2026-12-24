"""Local resource bounds and engine timeouts.

CLI conversion uses these defaults so a huge PDF cannot silently exhaust
memory. ``0`` disables a bound. Workbench uploads keep their own 24 MiB cap.
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_MAX_PAGES = 2000
DEFAULT_MAX_FILE_SIZE_MB = 512
DEFAULT_ENGINE_TIMEOUT_SECONDS = 300.0

ENV_TIMEOUT = "DOCUMENT_CONVERTER_TIMEOUT"
ENV_MAX_PAGES = "DOCUMENT_CONVERTER_MAX_PAGES"
ENV_MAX_FILE_SIZE_MB = "DOCUMENT_CONVERTER_MAX_FILE_SIZE_MB"


class ResourceLimitError(ValueError):
    """Raised when a local input exceeds an explicit conversion bound."""


def _env_number(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def default_max_pages() -> int:
    value = int(_env_number(ENV_MAX_PAGES, DEFAULT_MAX_PAGES))
    return max(value, 0)


def default_max_file_size_mb() -> float:
    value = _env_number(ENV_MAX_FILE_SIZE_MB, DEFAULT_MAX_FILE_SIZE_MB)
    return max(value, 0.0)


def default_engine_timeout_seconds() -> float:
    value = _env_number(ENV_TIMEOUT, DEFAULT_ENGINE_TIMEOUT_SECONDS)
    return max(value, 0.0)


def file_size_limit_bytes(max_file_size_mb: float | None) -> int | None:
    if max_file_size_mb is None:
        max_file_size_mb = default_max_file_size_mb()
    if max_file_size_mb <= 0:
        return None
    return int(max_file_size_mb * 1024 * 1024)


def check_file_size(path: Path, max_file_size_mb: float | None = None) -> None:
    limit = file_size_limit_bytes(max_file_size_mb)
    if limit is None:
        return
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ResourceLimitError(f"Cannot read {path.name}: {exc}") from exc
    if size > limit:
        mb = limit / (1024 * 1024)
        raise ResourceLimitError(
            f"{path.name} is {size} bytes, which exceeds the {mb:g} MiB file-size limit. "
            "Pass --max-file-size-mb 0 to disable the bound, or raise the limit."
        )


def pdf_page_count(path: Path) -> int:
    try:
        import pypdf

        return len(pypdf.PdfReader(str(path)).pages)
    except Exception:
        pass
    try:
        import pypdfium2

        document = pypdfium2.PdfDocument(str(path))
        try:
            return len(document)
        finally:
            document.close()
    except Exception:
        return 0


def check_pdf_pages(path: Path, max_pages: int | None = None) -> None:
    if path.suffix.lower() != ".pdf":
        return
    if max_pages is None:
        max_pages = default_max_pages()
    if max_pages <= 0:
        return
    pages = pdf_page_count(path)
    if pages > max_pages:
        raise ResourceLimitError(
            f"{path.name} has {pages} pages, which exceeds the {max_pages}-page limit. "
            "Pass --max-pages 0 to disable the bound, or raise the limit."
        )


def check_input_bounds(
    path: Path,
    *,
    max_pages: int | None = None,
    max_file_size_mb: float | None = None,
) -> None:
    check_file_size(path, max_file_size_mb)
    check_pdf_pages(path, max_pages)
