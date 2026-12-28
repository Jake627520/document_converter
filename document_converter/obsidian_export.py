"""Obsidian-ready ZIP packaging with safe relative asset paths."""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import PurePosixPath

from .web_security import safe_output_stem
from .writer import _rewrite_markdown_images, _safe_relative_asset_path

_UNSAFE_ZIP = re.compile(r"(^|/)\.\.(/|$)|^[\\/]|^[A-Za-z]:|[\\\x00]")


def safe_zip_member(name: str) -> str | None:
    """Return a portable ZIP member path, or None when it could escape the archive."""
    if not name or _UNSAFE_ZIP.search(name) or name.startswith("/") or "\\" in name:
        return None
    parts = [part for part in name.split("/") if part not in {"", "."}]
    if not parts or any(part == ".." for part in parts):
        return None
    normalized = "/".join(parts)
    if normalized != name.replace("\\", "/").lstrip("/"):
        # Reject names that needed rewriting rather than silently relocating them.
        if ".." in name.split("/") or name.startswith("/") or "\\" in name:
            return None
    return normalized


def collision_safe_stem(stem: str, taken: set[str]) -> str:
    """Return a unique, sanitized document slug."""
    base = safe_output_stem(stem) or "document"
    candidate = base
    index = 1
    folded = {item.casefold() for item in taken}
    while candidate.casefold() in folded:
        index += 1
        candidate = f"{base}-{index}"
    taken.add(candidate)
    return candidate


def obsidian_asset_dir(slug: str) -> str:
    return f"assets/{slug}"


def rewrite_markdown_assets(markdown: str, asset_map: dict[str, str]) -> str:
    """Rewrite local Markdown image links onto the Obsidian assets folder."""
    if not markdown or not asset_map:
        return markdown
    return _rewrite_markdown_images(markdown, asset_map)


def collect_safe_assets(assets: dict[str, bytes], slug: str) -> tuple[dict[str, bytes], dict[str, str]]:
    """Map engine asset keys onto ``assets/<slug>/...`` ZIP members."""
    packed: dict[str, bytes] = {}
    mapping: dict[str, str] = {}
    used: set[str] = set()
    prefix = obsidian_asset_dir(slug)
    for raw_name, data in assets.items():
        relative = _safe_relative_asset_path(str(raw_name))
        if relative is None:
            continue
        filename = PurePosixPath(relative).name
        safe_name = safe_output_stem(filename, fallback="asset")
        suffix = PurePosixPath(filename).suffix.lower()
        if suffix and not safe_name.lower().endswith(suffix):
            member_name = f"{safe_name}{suffix}"
        else:
            member_name = filename if safe_zip_member(filename) else f"{safe_name}{suffix}"
        candidate = f"{prefix}/{member_name}"
        index = 1
        while candidate.casefold() in used:
            index += 1
            stem = PurePosixPath(member_name).stem
            ext = PurePosixPath(member_name).suffix
            candidate = f"{prefix}/{stem}-{index}{ext}"
        member = safe_zip_member(candidate)
        if member is None:
            continue
        used.add(member.casefold())
        packed[member] = data
        mapping[relative] = member
        mapping[str(raw_name)] = member
        mapping[filename] = member
    return packed, mapping


def build_obsidian_zip(entries: list[tuple[str, bytes]]) -> bytes:
    """Write a ZIP whose members all pass ``safe_zip_member``."""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        written: set[str] = set()
        for name, data in entries:
            member = safe_zip_member(name)
            if member is None or member in written:
                continue
            bundle.writestr(member, data)
            written.add(member)
    return archive.getvalue()
