"""Cooperative cancellation and timeout context for in-process conversions."""

from __future__ import annotations

import re
import time
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Event, Lock
from typing import Any, Iterator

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
_progress_job: ContextVar[str | None] = ContextVar("conversion_progress_job", default=None)

_PROGRESS: dict[str, dict[str, Any]] = {}
_PROGRESS_LOCK = Lock()
_JOB_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_PATH_SEPARATORS = re.compile(r"[/\\]")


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


def valid_progress_job_id(job_id: str | None) -> bool:
    return bool(job_id) and bool(_JOB_ID_RE.fullmatch(str(job_id)))


def display_filename(filename: str | None) -> str:
    """Keep only the last path segment so progress never exposes a filesystem path."""
    segment = _PATH_SEPARATORS.split(str(filename or ""))[-1].strip()
    return segment[:180]


def _empty_progress(job_id: str) -> dict[str, Any]:
    return {
        "job_id": job_id,
        "stage": "queued",
        "file_index": 0,
        "total_files": 0,
        "current_page": 0,
        "total_pages": 0,
        "filename": "",
    }


def init_progress(job_id: str, **fields: Any) -> None:
    if not valid_progress_job_id(job_id):
        return
    snapshot = _empty_progress(job_id)
    snapshot.update(_sanitize_progress_fields(fields))
    with _PROGRESS_LOCK:
        _PROGRESS[job_id] = snapshot


def _sanitize_progress_fields(fields: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    if "stage" in fields and fields["stage"] is not None:
        cleaned["stage"] = str(fields["stage"])[:40]
    for key in ("file_index", "total_files", "current_page", "total_pages"):
        if key in fields and fields[key] is not None:
            try:
                cleaned[key] = max(0, int(fields[key]))
            except (TypeError, ValueError):
                continue
    if "filename" in fields:
        cleaned["filename"] = display_filename(fields.get("filename"))
    return cleaned


def report_progress(**fields: Any) -> None:
    """Update the bound job's progress snapshot. No-op when no job is bound."""
    job_id = _progress_job.get()
    if not job_id:
        return
    update_progress(job_id, **fields)


def update_progress(job_id: str, **fields: Any) -> None:
    if not valid_progress_job_id(job_id):
        return
    cleaned = _sanitize_progress_fields(fields)
    if not cleaned:
        return
    with _PROGRESS_LOCK:
        snapshot = _PROGRESS.get(job_id)
        if snapshot is None:
            snapshot = _empty_progress(job_id)
            _PROGRESS[job_id] = snapshot
        snapshot.update(cleaned)


def get_progress(job_id: str) -> dict[str, Any] | None:
    if not valid_progress_job_id(job_id):
        return None
    with _PROGRESS_LOCK:
        snapshot = _PROGRESS.get(job_id)
        return dict(snapshot) if snapshot is not None else None


def clear_progress(job_id: str) -> None:
    with _PROGRESS_LOCK:
        _PROGRESS.pop(job_id, None)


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
    job_id: str | None = None,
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
    token_job = _progress_job.set(job_id if valid_progress_job_id(job_id) else None)
    try:
        check_cancelled()
        yield
    finally:
        _progress_job.reset(token_job)
        _mode.reset(token_mode)
        _max_file_size_mb.reset(token_size)
        _max_pages.reset(token_pages)
        _timeout_seconds.reset(token_timeout)
        _deadline.reset(token_deadline)
        _cancel_event.reset(token_cancel)
