"""Run Docling engines in a killable child process.

Timeouts and Workbench cancel events terminate the worker (SIGTERM, then
SIGKILL) so native memory is released. Frozen packaged apps fall back to the
in-process thread runner: spawning ``sys.executable`` there would relaunch the
GUI.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Sequence

from document_converter.conversion_control import (
    ConversionControlError,
    check_cancelled,
    current_cancel_event,
    current_timeout_seconds,
)
from document_converter.engine_worker import payload_to_result
from document_converter.engines.base import EngineError
from document_converter.models import ConversionResult, ImageMode

ISOLATED_ENGINES = frozenset({"docling", "docling-native", "docling-office"})
_REAL_ENGINE_TYPES = {
    "docling": ("document_converter.engines.docling_engine", "DoclingEngine"),
    "docling-native": ("document_converter.engines.docling_native_engine", "DoclingNativePdfEngine"),
    "docling-office": ("document_converter.engines.docling_office_engine", "DoclingOfficeEngine"),
}
KILL_GRACE_SECONDS = 0.5
POLL_INTERVAL_SECONDS = 0.05
ENV_ISOLATE = "DOCUMENT_CONVERTER_ISOLATE_ENGINES"


def is_frozen_app() -> bool:
    return bool(getattr(sys, "frozen", False))


def isolation_enabled() -> bool:
    raw = os.environ.get(ENV_ISOLATE)
    if raw is None or not str(raw).strip():
        return True
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _is_mock(value) -> bool:
    module = getattr(value, "__module__", "") or ""
    name = type(value).__name__
    return module.startswith("unittest.mock") or name in {"Mock", "MagicMock", "AsyncMock"}


def should_isolate(engine) -> bool:
    """Isolate only real Docling adapters, never frozen apps or test doubles."""
    if is_frozen_app() or not isolation_enabled():
        return False
    name = getattr(engine, "name", "")
    expected = _REAL_ENGINE_TYPES.get(name)
    if expected is None:
        return False
    cls = type(engine)
    if (cls.__module__, cls.__name__) != expected:
        return False
    if _is_mock(getattr(engine, "convert", None)) or _is_mock(getattr(cls, "convert", None)):
        return False
    return True


def worker_command(
    engine_name: str,
    path: Path,
    image_mode: str,
    result_path: Path,
) -> list[str]:
    return [
        sys.executable,
        "-m",
        "document_converter.engine_worker",
        "--engine",
        engine_name,
        "--path",
        str(path),
        "--image-mode",
        image_mode,
        "--result",
        str(result_path),
    ]


def _popen_kwargs(stdout, stderr) -> dict:
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": stdout,
        "stderr": stderr,
        "text": True,
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    return kwargs


def terminate_worker(proc: subprocess.Popen, *, grace_seconds: float = KILL_GRACE_SECONDS) -> None:
    """Ask the worker to exit, then kill it and its process group."""
    if proc.poll() is not None:
        return
    try:
        if os.name != "nt" and proc.pid:
            os.killpg(proc.pid, signal.SIGTERM)
        else:
            proc.terminate()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        proc.wait(timeout=grace_seconds)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        if os.name != "nt" and proc.pid:
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.kill()
        except OSError:
            pass
    try:
        proc.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass


def _cancelled_or_timed_out(label: str, deadline: float | None) -> str | None:
    event = current_cancel_event()
    if event is not None and event.is_set():
        return f"{label} was cancelled"
    if deadline is not None and time.monotonic() > deadline:
        timeout = current_timeout_seconds()
        return f"{label} timed out after {timeout:g} seconds"
    return None


def run_isolated_conversion(
    engine_name: str,
    path: Path,
    image_mode: ImageMode,
    *,
    timeout_seconds: float | None = None,
    command: Sequence[str] | None = None,
) -> ConversionResult:
    """Convert in a child process and kill that process on timeout or cancel."""
    try:
        check_cancelled(engine_name)
    except ConversionControlError as exc:
        raise EngineError(str(exc)) from exc

    timeout = current_timeout_seconds() if timeout_seconds is None else timeout_seconds
    deadline = None if timeout is None or timeout <= 0 else time.monotonic() + timeout

    with tempfile.TemporaryDirectory(prefix="document-converter-worker-") as tmp:
        result_path = Path(tmp) / "result.json"
        stdout_path = Path(tmp) / "stdout.txt"
        stderr_path = Path(tmp) / "stderr.txt"
        argv = list(command) if command is not None else worker_command(
            engine_name, path, image_mode, result_path
        )
        with stdout_path.open("w", encoding="utf-8") as stdout_file, stderr_path.open(
            "w", encoding="utf-8"
        ) as stderr_file:
            proc = subprocess.Popen(argv, **_popen_kwargs(stdout_file, stderr_file))
            try:
                while True:
                    reason = _cancelled_or_timed_out(engine_name, deadline)
                    if reason:
                        terminate_worker(proc)
                        raise EngineError(reason)
                    remaining = None if deadline is None else max(deadline - time.monotonic(), 0.0)
                    wait_for = POLL_INTERVAL_SECONDS if remaining is None else min(
                        POLL_INTERVAL_SECONDS, max(remaining, 0.01)
                    )
                    try:
                        proc.wait(timeout=wait_for)
                        break
                    except subprocess.TimeoutExpired:
                        continue
            except EngineError:
                raise
            except Exception:
                terminate_worker(proc)
                raise
            finally:
                if proc.poll() is None:
                    terminate_worker(proc)

        stdout = stdout_path.read_text(encoding="utf-8", errors="replace") if stdout_path.is_file() else ""
        stderr = stderr_path.read_text(encoding="utf-8", errors="replace") if stderr_path.is_file() else ""
        if not result_path.is_file():
            detail = (stderr or stdout or "").strip() or f"worker exited with code {proc.returncode}"
            raise EngineError(f"{engine_name} worker failed: {detail}")
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise EngineError(f"{engine_name} worker returned invalid JSON: {exc}") from exc
        if not payload.get("ok"):
            raise EngineError(str(payload.get("error") or f"{engine_name} worker failed"))
        result_payload = payload.get("result")
        if not isinstance(result_payload, dict):
            raise EngineError(f"{engine_name} worker returned no conversion result")
        return payload_to_result(result_payload, path)
