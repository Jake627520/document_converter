"""Cooperative cancellation and timeout context for in-process conversions."""

from __future__ import annotations

import time
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event
from typing import Iterator

from document_converter.limits import default_engine_timeout_seconds


class ConversionControlError(RuntimeError):
    """Cancellation or timeout observed by cooperative conversion checks."""

VALID_MODES = frozenset({"fast", "balanced", "high-fidelity"})
DEFAULT_MODE = "balanced"

_cancel_event: ContextVar[Event | None] = ContextVar("conversion_cancel_event", default=None)
_deadline: ContextVar[float | None] = ContextVar("conversion_deadline", default=None)
_timeout_seconds: ContextVar[float | None] = ContextVar("conversion_timeout_seconds", default=None)
_max_pages: ContextVar[int | None] = ContextVar("conversion_max_pages", default=None)
_max_file_size_mb: ContextVar[float | None] = ContextVar("conversion_max_file_size_mb", default=None)
_mode: ContextVar[str] = ContextVar("conversion_mode", default=DEFAULT_MODE)


def current_max_pages() -> int | None:
    return _max_pages.get()


def current_max_file_size_mb() -> float | None:
    return _max_file_size_mb.get()


def current_timeout_seconds() -> float:
    value = _timeout_seconds.get()
    if value is None:
        return default_engine_timeout_seconds()
    return value


def current_cancel_event() -> Event | None:
    return _cancel_event.get()


def current_mode() -> str:
    value = _mode.get()
    if value not in VALID_MODES:
        return DEFAULT_MODE
    return value


def check_cancelled(label: str = "Conversion") -> None:
    event = _cancel_event.get()
    if event is not None and event.is_set():
        raise ConversionControlError(f"{label} was cancelled")
    deadline = _deadline.get()
    if deadline is not None and time.monotonic() > deadline:
        timeout = current_timeout_seconds()
        raise ConversionControlError(f"{label} timed out after {timeout:g} seconds")


@contextmanager
def conversion_scope(
    *,
    cancel_event: Event | None = None,
    timeout_seconds: float | None = None,
    max_pages: int | None = None,
    max_file_size_mb: float | None = None,
    mode: str | None = None,
) -> Iterator[None]:
    timeout = default_engine_timeout_seconds() if timeout_seconds is None else timeout_seconds
    deadline = None if timeout <= 0 else time.monotonic() + timeout
    selected_mode = DEFAULT_MODE if mode is None else mode
    if selected_mode not in VALID_MODES:
        selected_mode = DEFAULT_MODE
    token_cancel = _cancel_event.set(cancel_event)
    token_deadline = _deadline.set(deadline)
    token_timeout = _timeout_seconds.set(timeout)
    token_pages = _max_pages.set(max_pages)
    token_size = _max_file_size_mb.set(max_file_size_mb)
    token_mode = _mode.set(selected_mode)
    try:
        check_cancelled()
        yield
    finally:
        _mode.reset(token_mode)
        _max_file_size_mb.reset(token_size)
        _max_pages.reset(token_pages)
        _timeout_seconds.reset(token_timeout)
        _deadline.reset(token_deadline)
        _cancel_event.reset(token_cancel)
