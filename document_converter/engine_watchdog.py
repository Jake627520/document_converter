"""Timeout wrapper for in-process engine conversions.

Marker and MinerU already bound subprocesses. Docling, Docling's native and
Office readers run in a killable child process when isolation is available, so
a timeout or Workbench cancel can reclaim native memory. Frozen packaged apps
and Apple Vision stay on the thread watchdog: the worker thread cannot be
killed safely, but the caller still gets a clear error instead of waiting
forever.
"""

from __future__ import annotations

import concurrent.futures
from collections.abc import Callable
from typing import TypeVar

from document_converter.conversion_control import (
    ConversionControlError,
    check_cancelled,
    current_timeout_seconds,
)
from document_converter.engines.base import EngineError

T = TypeVar("T")

IN_PROCESS_ENGINES = frozenset(
    {"docling", "docling-native", "docling-office", "apple-vision"}
)


def run_with_timeout(func: Callable[[], T], *, label: str, timeout_seconds: float | None = None) -> T:
    try:
        check_cancelled(label)
    except ConversionControlError as exc:
        raise EngineError(str(exc)) from exc
    timeout = current_timeout_seconds() if timeout_seconds is None else timeout_seconds
    if timeout is None or timeout <= 0:
        result = func()
        try:
            check_cancelled(label)
        except ConversionControlError as exc:
            raise EngineError(str(exc)) from exc
        return result

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    future = executor.submit(func)
    try:
        result = future.result(timeout=timeout)
    except concurrent.futures.TimeoutError as exc:
        raise EngineError(f"{label} timed out after {timeout:g} seconds") from exc
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    try:
        check_cancelled(label)
    except ConversionControlError as exc:
        raise EngineError(str(exc)) from exc
    return result


def convert_with_watchdog(engine, path, image_mode):
    """Run ``engine.convert`` under the current timeout for in-process engines."""
    name = getattr(engine, "name", "engine")
    if name not in IN_PROCESS_ENGINES:
        try:
            check_cancelled(name)
        except ConversionControlError as exc:
            raise EngineError(str(exc)) from exc
        return engine.convert(path, image_mode)

    try:
        from document_converter.engine_isolation import run_isolated_conversion, should_isolate
    except Exception:
        should_isolate = None  # type: ignore[assignment]
        run_isolated_conversion = None  # type: ignore[assignment]

    if should_isolate is not None and run_isolated_conversion is not None and should_isolate(engine):
        return run_isolated_conversion(name, path, image_mode)

    return run_with_timeout(
        lambda: engine.convert(path, image_mode),
        label=name,
    )
