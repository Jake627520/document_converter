"""Stdlib YAML frontmatter for Obsidian and agent-friendly Markdown."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def utc_timestamp(moment: datetime | None = None) -> str:
    value = moment or datetime.now(timezone.utc)
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def yaml_scalar(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    text = str(value)
    if text == "":
        return '""'
    needs_quotes = (
        text.strip() != text
        or text[:1] in "-?:!&*#|>%@`'\""
        or any(ch in text for ch in ":#{}[],&*!|>'\"%@`\n\r\t")
        or text.lower() in {"true", "false", "null", "yes", "no", "on", "off"}
        or text.replace(".", "", 1).isdigit()
    )
    if not needs_quotes:
        return text
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _emit(value: Any, indent: int = 0) -> list[str]:
    pad = "  " * indent
    if isinstance(value, dict):
        if not value:
            return [pad + "{}"]
        lines: list[str] = []
        for key, item in value.items():
            rendered_key = yaml_scalar(str(key))
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}{rendered_key}:")
                lines.extend(_emit(item, indent + 1))
            else:
                lines.append(f"{pad}{rendered_key}: {yaml_scalar(item)}")
        return lines
    if isinstance(value, list):
        if not value:
            return [pad + "[]"]
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}-")
                lines.extend(_emit(item, indent + 1))
            else:
                lines.append(f"{pad}- {yaml_scalar(item)}")
        return lines
    return [pad + yaml_scalar(value)]


def render_frontmatter(data: dict[str, Any]) -> str:
    body = "\n".join(_emit(data))
    return f"---\n{body}\n---\n"


def conversion_frontmatter(
    *,
    source_name: str,
    mode: str,
    engine: str,
    coverage: dict[str, Any] | None,
    warnings: list[str],
    assets_dir: str | None = None,
    converted_at: str | None = None,
) -> dict[str, Any]:
    summary = coverage or {}
    payload: dict[str, Any] = {
        "source": source_name,
        "mode": mode,
        "engine": engine,
        "converted_at": converted_at or utc_timestamp(),
        "coverage": {
            "total_pages": int(summary.get("total_pages") or 0),
            "pages_with_text_coverage": int(summary.get("pages_with_text_coverage") or 0),
            "ocr_pages": int(summary.get("ocr_pages") or 0),
            "empty_or_uncovered_pages": list(summary.get("empty_or_uncovered_pages") or []),
        },
        "warnings": [str(item) for item in warnings if str(item).strip()],
    }
    if assets_dir:
        payload["assets_dir"] = assets_dir
    return payload


def prepend_frontmatter(markdown: str, data: dict[str, Any]) -> str:
    block = render_frontmatter(data)
    text = markdown or ""
    if text.startswith("---\n"):
        return block + text
    if text and not text.startswith("\n"):
        return block + "\n" + text
    return block + text
