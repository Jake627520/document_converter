"""Zero-dependency local stdio MCP server (JSON-RPC 2.0).

The server speaks MCP over stdin/stdout with Content-Length framing. It never
runs a shell, never fetches remote URLs, and reuses the existing local
conversion pipeline and resource bounds.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

# Windows drive paths such as C:\docs\a.md or D:/docs/a.md parse with a
# single-letter URI scheme. Real schemes are longer than one character, and
# any "://" prefix is treated as a URI rather than a local path.
_WINDOWS_DRIVE_PATH = re.compile(r"^[A-Za-z]:")
ENV_ALLOWED_ROOTS = "DOCUMENT_CONVERTER_ALLOWED_ROOTS"

from document_converter import __version__
from document_converter.conversion_control import conversion_scope
from document_converter.coverage import summarize_conversion
from document_converter.detector import inspect_pdf
from document_converter.limits import (
    DEFAULT_MAX_FILE_SIZE_MB,
    DEFAULT_MAX_PAGES,
    ResourceLimitError,
    check_input_bounds,
    default_engine_timeout_seconds,
)
from document_converter.modes import normalize_mode
from document_converter.pipeline import convert_one, discover_inputs

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "document-converter"

TOOLS = [
    {
        "name": "inspect_document",
        "description": "Inspect a local PDF or document path. PDFs report page count, text layer, and classification for every page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Local filesystem path"},
                "max_pages": {"type": "integer"},
                "max_file_size_mb": {"type": "number"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "convert_document",
        "description": "Convert a local document to Markdown using the existing local pipeline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "engine": {"type": "string"},
                "mode": {"type": "string", "enum": ["fast", "balanced", "high-fidelity"]},
                "timeout": {"type": "number"},
                "max_pages": {"type": "integer"},
                "max_file_size_mb": {"type": "number"},
                "frontmatter": {"type": "boolean"},
                "clean_ocr": {"type": "boolean"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "list_engines",
        "description": "List conversion engines and whether each local runtime is detected.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _looks_like_uri(text: str) -> bool:
    if "://" in text:
        return True
    scheme = urlsplit(text).scheme or ""
    if not scheme:
        return False
    if len(scheme) == 1 and _WINDOWS_DRIVE_PATH.match(text):
        return False
    return True


def configure_allowed_roots(roots: list[str] | tuple[str, ...] | None) -> None:
    """Set allowed MCP roots for this process. Empty or None leaves the env var unchanged."""
    cleaned = [str(root).strip() for root in (roots or []) if str(root).strip()]
    if cleaned:
        os.environ[ENV_ALLOWED_ROOTS] = os.pathsep.join(cleaned)


def configured_allowed_roots() -> tuple[Path, ...]:
    raw = os.environ.get(ENV_ALLOWED_ROOTS, "")
    roots: list[Path] = []
    for part in raw.split(os.pathsep):
        text = part.strip()
        if not text:
            continue
        roots.append(Path(text).expanduser().resolve())
    return tuple(roots)


def _path_is_within_roots(path: Path, roots: tuple[Path, ...]) -> bool:
    resolved = path.resolve()
    for root in roots:
        try:
            if resolved == root or resolved.is_relative_to(root):
                return True
        except (OSError, ValueError):
            continue
    return False


def enforce_allowed_roots(path: Path) -> Path:
    """Resolve path and, when roots are configured, require it to stay inside them."""
    resolved = path.resolve()
    roots = configured_allowed_roots()
    if not roots:
        return resolved
    if not _path_is_within_roots(resolved, roots):
        raise ValueError(f"path is outside the allowed roots: {resolved}")
    return resolved


def resolve_local_path(raw: str) -> Path:
    text = str(raw or "").strip()
    if not text:
        raise ValueError("path is required")
    if _looks_like_uri(text):
        raise ValueError("remote URLs and URI schemes are not allowed; pass a local filesystem path")
    if text.startswith("//") or text.startswith("\\\\"):
        raise ValueError("network paths are not allowed")
    path = Path(text).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"local path not found: {path}")
    return enforce_allowed_roots(path)


def _importable(name: str) -> bool:
    try:
        __import__(name)
        return True
    except Exception:
        return False


def list_engines_payload() -> dict[str, Any]:
    import shutil

    rows = []
    specs = [
        ("text_direct", True, "UTF-8 Markdown / plain text"),
        (
            "docling",
            all(map(_importable, ("docling.document_converter", "docling_parse", "docling_ibm_models"))),
            "primary/local",
        ),
        (
            "docling-native",
            all(map(_importable, ("docling.pipeline.native_pdf_pipeline", "docling_parse"))),
            "model-free PDF text reader",
        ),
        (
            "docling-office",
            all(map(_importable, ("docling", "docx", "pptx", "openpyxl"))),
            "model-free Office reader",
        ),
        (
            "apple-vision",
            sys.platform == "darwin" and _importable("Vision"),
            "macOS built-in OCR",
        ),
        ("marker", bool(shutil.which("marker_single")), "optional PDF fallback"),
        ("mineru", bool(shutil.which("mineru-kit")), "optional PDF/OCR fallback"),
    ]
    for name, installed, role in specs:
        rows.append({"name": name, "installed": bool(installed), "role": role})
    return {"engines": rows}


def inspect_document(arguments: dict[str, Any]) -> dict[str, Any]:
    path = resolve_local_path(str(arguments.get("path") or ""))
    max_pages = int(arguments.get("max_pages", DEFAULT_MAX_PAGES))
    max_file_size_mb = float(arguments.get("max_file_size_mb", DEFAULT_MAX_FILE_SIZE_MB))
    files = discover_inputs(path) if path.is_dir() else [path]
    reports = []
    allowed_roots = configured_allowed_roots()
    for item in files:
        if allowed_roots:
            item = enforce_allowed_roots(item)
        check_input_bounds(item, max_pages=max_pages, max_file_size_mb=max_file_size_mb)
        if item.suffix.lower() == ".pdf":
            profile = inspect_pdf(item)
            reports.append(
                {
                    "path": str(item),
                    "page_count": profile.page_count,
                    "total_chars": profile.total_chars,
                    "has_text_layer": profile.has_text_layer,
                    "classification": profile.classification,
                    "details": {
                        key: value
                        for key, value in dict(profile.details).items()
                        if key != "accuracy"
                    },
                }
            )
        else:
            reports.append({"path": str(item), "classification": "non-pdf"})
    return {"files": reports}


def convert_document(arguments: dict[str, Any]) -> dict[str, Any]:
    path = resolve_local_path(str(arguments.get("path") or ""))
    if path.is_dir():
        raise ValueError("convert_document expects a file path, not a directory")
    engine = str(arguments.get("engine") or "auto")
    if engine not in {
        "auto",
        "text_direct",
        "docling",
        "docling-native",
        "docling-office",
        "apple-vision",
        "marker",
        "mineru",
    }:
        raise ValueError("unsupported engine")
    mode = normalize_mode(arguments.get("mode"))
    timeout = arguments.get("timeout")
    timeout_seconds = default_engine_timeout_seconds() if timeout is None else float(timeout)
    max_pages = int(arguments.get("max_pages", DEFAULT_MAX_PAGES))
    max_file_size_mb = float(arguments.get("max_file_size_mb", DEFAULT_MAX_FILE_SIZE_MB))
    want_frontmatter = bool(arguments.get("frontmatter", True))

    with conversion_scope(
        timeout_seconds=timeout_seconds,
        max_pages=max_pages,
        max_file_size_mb=max_file_size_mb,
        mode=mode,
    ):
        result = convert_one(path, engine, "none")
    summary = result.metadata.get("coverage_summary") or summarize_conversion(path, result)
    markdown = result.markdown or ""
    if bool(arguments.get("clean_ocr", False)):
        from document_converter.pdf.ocr_cleanup import clean_ocr_markdown

        cleaned = clean_ocr_markdown(markdown)
        markdown = cleaned.markdown
        for warning in cleaned.warnings:
            if warning not in result.warnings:
                result.warnings.append(warning)
    if want_frontmatter:
        from document_converter.frontmatter import conversion_frontmatter, prepend_frontmatter

        markdown = prepend_frontmatter(
            markdown,
            conversion_frontmatter(
                source_name=path.name,
                mode=mode,
                engine=result.engine,
                coverage=summary if isinstance(summary, dict) else {},
                warnings=list(result.warnings),
            ),
        )
    return {
        "path": str(path),
        "engine": result.engine,
        "mode": mode,
        "markdown": markdown,
        "warnings": list(result.warnings),
        "coverage": summary,
    }


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
        "structuredContent": payload,
    }


def call_tool(name: str, arguments: dict[str, Any] | None) -> dict[str, Any]:
    args = dict(arguments or {})
    try:
        if name == "inspect_document":
            return _tool_result(inspect_document(args))
        if name == "convert_document":
            return _tool_result(convert_document(args))
        if name == "list_engines":
            return _tool_result(list_engines_payload())
        return _tool_result({"error": f"unknown tool: {name}"}, is_error=True)
    except (ValueError, FileNotFoundError, ResourceLimitError) as exc:
        return _tool_result({"error": str(exc)}, is_error=True)
    except Exception as exc:
        return _tool_result({"error": str(exc)}, is_error=True)


def handle_rpc(message: dict[str, Any]) -> dict[str, Any] | None:
    method = message.get("method")
    msg_id = message.get("id")
    if method == "notifications/initialized" or (method and str(method).startswith("notifications/")):
        return None
    if method == "initialize":
        result = {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": __version__},
        }
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = message.get("params") or {}
        result = call_tool(str(params.get("name") or ""), params.get("arguments") or {})
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}
    if msg_id is None:
        return None
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _read_message(stdin) -> dict[str, Any] | None:
    header = b""
    while True:
        line = stdin.readline()
        if not line:
            return None
        if line in {b"\r\n", b"\n"}:
            break
        header += line
        # Newline-delimited JSON fallback for tests and simple clients.
        stripped = line.lstrip()
        if stripped.startswith(b"{") and b"Content-Length:" not in header:
            return json.loads(stripped.decode("utf-8"))
    length = None
    for raw in header.decode("ascii", errors="replace").splitlines():
        if raw.lower().startswith("content-length:"):
            length = int(raw.split(":", 1)[1].strip())
    if length is None:
        return None
    body = stdin.read(length)
    if not body:
        return None
    return json.loads(body.decode("utf-8"))


def _write_message(stdout, message: dict[str, Any]) -> None:
    payload = json.dumps(message, ensure_ascii=False).encode("utf-8")
    stdout.write(f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload)
    stdout.flush()


def serve(stdin=None, stdout=None) -> None:
    instream = stdin or sys.stdin.buffer
    outstream = stdout or sys.stdout.buffer
    while True:
        try:
            message = _read_message(instream)
        except json.JSONDecodeError:
            continue
        if message is None:
            return
        response = handle_rpc(message)
        if response is not None:
            _write_message(outstream, response)


def main(argv: list[str] | None = None) -> None:
    import argparse

    parser = argparse.ArgumentParser(prog="document-converter-mcp")
    parser.add_argument(
        "--allowed-root",
        action="append",
        default=[],
        help=(
            "Restrict readable files to this directory. Repeatable. "
            f"Also {ENV_ALLOWED_ROOTS}, delimited by os.pathsep."
        ),
    )
    args = parser.parse_args(argv)
    configure_allowed_roots(args.allowed_root)
    serve()


if __name__ == "__main__":
    main()
