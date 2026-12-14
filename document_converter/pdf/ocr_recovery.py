"""Bounded OCR retry and finite engine-fallback helpers.

Retries are extra attempts after the first failure. Fallback walks each engine
name at most once and stops at an explicit attempt budget so a cycling or
unbounded engine stream cannot loop forever.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from typing import TypeVar

from document_converter.engines.base import Engine

T = TypeVar("T")

DEFAULT_MAX_OCR_RETRIES = 2
DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS = 8
_FALLBACK_SCAN_MULTIPLIER = 4


def validate_max_ocr_retries(max_ocr_retries: int) -> int:
    """Reject retry budgets that would skip the first attempt or run unbounded."""
    if isinstance(max_ocr_retries, bool) or not isinstance(max_ocr_retries, int):
        raise ValueError("max_ocr_retries must be an integer >= 0")
    if max_ocr_retries < 0:
        raise ValueError("max_ocr_retries must be an integer >= 0")
    return max_ocr_retries


def validate_max_fallback_attempts(max_fallback_attempts: int) -> int:
    """Reject fallback budgets that would allow zero or unbounded engine tries."""
    if isinstance(max_fallback_attempts, bool) or not isinstance(max_fallback_attempts, int):
        raise ValueError("max_fallback_attempts must be an integer >= 1")
    if max_fallback_attempts < 1:
        raise ValueError("max_fallback_attempts must be an integer >= 1")
    return max_fallback_attempts


def run_with_retries(
    operation: Callable[[], T],
    *,
    max_retries: int,
    on_retry: Callable[[int, int, Exception], None] | None = None,
) -> T:
    """Call ``operation`` once, then retry failures up to ``max_retries`` times."""
    retries = validate_max_ocr_retries(max_retries)
    last_error: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return operation()
        except Exception as exc:
            last_error = exc
            if attempt < retries and on_retry is not None:
                on_retry(attempt + 1, retries, exc)
    assert last_error is not None
    raise last_error


def iter_fallback_engines(
    engines: Iterable[Engine],
    *,
    max_attempts: int,
) -> Iterator[Engine]:
    """Yield unseen engines until the attempt or scan budget is exhausted.

    ``max_attempts`` caps how many engines are yielded. A separate scan cap
    stops infinite streams of already-seen names or engines that never yield.
    """
    attempts_cap = validate_max_fallback_attempts(max_attempts)
    scan_cap = attempts_cap * _FALLBACK_SCAN_MULTIPLIER
    seen: set[str] = set()
    yielded = 0
    scanned = 0
    for engine in engines:
        scanned += 1
        if scanned > scan_cap or yielded >= attempts_cap:
            return
        name = str(getattr(engine, "name", "") or id(engine))
        if name in seen:
            continue
        seen.add(name)
        yielded += 1
        yield engine


def recover_ocr_page(
    path,
    page_number: int,
    *,
    ocr_handler=None,
    engines=None,
    max_ocr_retries: int = DEFAULT_MAX_OCR_RETRIES,
    max_fallback_attempts: int = DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS,
    warnings: list[str] | None = None,
):
    """Recover one OCR page with bounded handler retries or finite engine fallback."""
    from document_converter.pdf.page_router import PageExtraction, _extract_ocr_page

    retries = validate_max_ocr_retries(max_ocr_retries)
    fallback_attempts = validate_max_fallback_attempts(max_fallback_attempts)
    retry_warnings = warnings if warnings is not None else []

    if ocr_handler is not None:
        def _once() -> PageExtraction:
            return ocr_handler(path, page_number)

        def _on_retry(retry_number: int, max_retries: int, exc: Exception) -> None:
            retry_warnings.append(
                f"page {page_number} (ocr) retry {retry_number}/{max_retries}: {exc}"
            )

        return run_with_retries(_once, max_retries=retries, on_retry=_on_retry)

    return _extract_ocr_page(
        path,
        page_number,
        engines=engines,
        max_ocr_retries=retries,
        max_fallback_attempts=fallback_attempts,
        retry_warnings=retry_warnings,
    )
