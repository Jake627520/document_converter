"""Conservative, deterministic OCR Markdown cleanup.

This module is opt-in. Callers enable it with ``--clean-ocr`` / ``clean_ocr``.
It never deletes body content and never rewrites Markdown tables, fenced code
blocks, headings, or YAML frontmatter. Repeated running headers, footers, and
standalone page numbers are stripped only when the same chrome pattern appears
on enough pages of a multi-page document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_CJK = re.compile(r"[\u3000-\u303f\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
_CJK_CHAR = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
_CJK_PUNCT = "，。！？；：、,.!?;:"
_PAGE_MARKER = re.compile(
    r"(?:\f+|(?:^|\n)[ \t]*<!--\s*(?:page(?:\s*break)?|pagebreak)(?:\s+\d+)?\s*-->[ \t]*(?:\n|$))",
    re.IGNORECASE,
)
_PAGE_NUMBER = re.compile(
    r"^(?:"
    r"[-–—]\s*\d{1,4}\s*[-–—]"
    r"|page\s+\d{1,4}(?:\s*(?:of|/)\s*\d{1,4})?"
    r"|\d{1,4}\s*/\s*\d{1,4}"
    r"|第\s*\d{1,4}\s*[頁页]"
    r")$",
    re.IGNORECASE,
)
_HEADING = re.compile(r"^ {0,3}#{1,6}\s+\S")
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-*+]|\d+[.)])\s+\S")
_BLOCKQUOTE = re.compile(r"^ {0,3}>")
_TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FRONTMATTER = re.compile(r"\A---\r?\n.*?\r?\n---\r?\n?", re.DOTALL)
_HYPHEN_WRAP = re.compile(r"([A-Za-z]{2,})-\n([a-z]{2,})")
_MULTI_SPACE = re.compile(r"[^\S\n]{2,}")
_CHROME_MAX_CHARS = 60
_BAND_LINES = 2
_MIN_NONEMPTY_FOR_CHROME = 5


@dataclass
class OcrCleanupResult:
    """Cleaned Markdown plus counts useful for warnings and metadata."""

    markdown: str
    removed_chrome_lines: int = 0
    repaired_hyphens: int = 0
    joined_cjk_wraps: int = 0
    warnings: list[str] = field(default_factory=list)
    metadata: dict[str, object] = field(default_factory=dict)


def clean_ocr_markdown(
    markdown: str,
    pages: list[str] | None = None,
) -> OcrCleanupResult:
    """Apply conservative OCR cleanup to Markdown.

    ``pages`` may supply an already-split page list. Otherwise the document is
    split on form feeds or HTML page-break comments when those markers exist.
    """
    text = markdown or ""
    if not text.strip() and not pages:
        return OcrCleanupResult(markdown=text)

    frontmatter, body = _split_frontmatter(text if pages is None else "\n\n".join(pages))
    protected, tokens = _protect_blocks(body)
    if pages is None:
        page_bodies = _split_pages(protected)
    else:
        page_bodies = [_protect_blocks(_split_frontmatter(page)[1])[0] for page in pages]
    cleaned_pages, removed = _strip_repeated_chrome(page_bodies)
    joined = "\n\n".join(page.rstrip() for page in cleaned_pages).strip()
    joined, hyphens = _repair_hyphenation(joined)
    joined, cjk_joins = _repair_cjk_wraps(joined)
    joined = _normalize_spacing(joined)
    restored = _restore_blocks(joined, tokens)
    result_text = _join_frontmatter(frontmatter, restored)
    warnings: list[str] = []
    if removed:
        warnings.append(
            f"Removed {removed} repeated header, footer, or page-number line(s) during OCR cleanup."
        )
    return OcrCleanupResult(
        markdown=result_text,
        removed_chrome_lines=removed,
        repaired_hyphens=hyphens,
        joined_cjk_wraps=cjk_joins,
        warnings=warnings,
        metadata={
            "ocr_cleanup": True,
            "ocr_cleanup_removed_chrome_lines": removed,
            "ocr_cleanup_repaired_hyphens": hyphens,
            "ocr_cleanup_joined_cjk_wraps": cjk_joins,
        },
    )


def apply_ocr_cleanup(markdown: str, pages: list[str] | None = None) -> str:
    """Return only the cleaned Markdown body."""
    return clean_ocr_markdown(markdown, pages=pages).markdown


def _split_frontmatter(text: str) -> tuple[str, str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return "", text
    return match.group(0), text[match.end() :]


def _join_frontmatter(frontmatter: str, body: str) -> str:
    if not frontmatter:
        return body if body.endswith("\n") or not body else body + "\n"
    if not body:
        return frontmatter if frontmatter.endswith("\n") else frontmatter + "\n"
    if frontmatter.endswith("\n") and not body.startswith("\n"):
        return frontmatter + "\n" + body.lstrip("\n")
    return frontmatter + body


def _protect_blocks(text: str) -> tuple[str, list[str]]:
    tokens: list[str] = []

    def stash(value: str) -> str:
        token = f"@@__OCR_PROTECTED_{len(tokens)}__@@"
        tokens.append(value)
        return token

    def stash_fence(match: re.Match[str]) -> str:
        return stash(match.group(0))

    protected = re.sub(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)", stash_fence, text)
    lines = protected.splitlines(keepends=True)
    output: list[str] = []
    table: list[str] = []

    def flush_table() -> None:
        if table:
            output.append(stash("".join(table)))
            table.clear()

    for line in lines:
        raw = line[:-1] if line.endswith("\n") else line
        if _TABLE_LINE.match(raw):
            table.append(line)
            continue
        flush_table()
        output.append(line)
    flush_table()
    return "".join(output), tokens


def _restore_blocks(text: str, tokens: list[str]) -> str:
    restored = text
    for index, block in enumerate(tokens):
        restored = restored.replace(f"@@__OCR_PROTECTED_{index}__@@", block)
    return restored


def _split_pages(text: str, pages: list[str] | None = None) -> list[str]:
    if pages:
        return [page for page in pages]
    if not text:
        return [""]
    parts = [part.strip("\n") for part in _PAGE_MARKER.split(text)]
    usable = [part for part in parts if part.strip()]
    return usable or [text]


def _is_protected_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("@@__OCR_PROTECTED_") and stripped.endswith("__@@")


def _is_structural_line(line: str) -> bool:
    if _is_protected_line(line):
        return True
    return bool(
        _HEADING.match(line)
        or _LIST_ITEM.match(line)
        or _BLOCKQUOTE.match(line)
        or _TABLE_LINE.match(line)
        or _FENCE.match(line)
    )


def _band_indexes(lines: list[str]) -> set[int]:
    nonempty = [index for index, line in enumerate(lines) if line.strip()]
    if not nonempty:
        return set()
    # Only the extreme header/footer lines are chrome candidates so the first
    # body line is never treated as a running header.
    band = {nonempty[0], nonempty[-1]}
    if len(nonempty) >= _MIN_NONEMPTY_FOR_CHROME and _PAGE_NUMBER.match(lines[nonempty[-1]].strip()):
        band.add(nonempty[-2])
    return band


def _chrome_key(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or _is_protected_line(line):
        return None
    if _PAGE_NUMBER.match(stripped):
        return "__PAGE_NUMBER__"
    if _is_structural_line(line):
        return None
    if len(stripped) > _CHROME_MAX_CHARS:
        return None
    # Continuation fragments, hyphen wraps, and sentence-like lines are body content.
    if stripped.endswith("-") or stripped[:1].islower() or stripped[-1:] in ".!?。！？":
        return None
    if any(mark in stripped for mark in "，。！？；、"):
        return None
    return stripped


def _strip_repeated_chrome(pages: list[str]) -> tuple[list[str], int]:
    if len(pages) < 3:
        return pages, 0
    page_lines = [page.splitlines() for page in pages]
    counts: dict[str, int] = {}
    page_hits: dict[str, set[int]] = {}
    for page_index, lines in enumerate(page_lines):
        seen: set[str] = set()
        for index in _band_indexes(lines):
            key = _chrome_key(lines[index])
            if key is None or key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
            page_hits.setdefault(key, set()).add(page_index)
    # Strip chrome that repeats on >= 3 pages, or on >= 60% of pages when the
    # document has at least 3 pages.
    chrome_keys = {
        key
        for key, count in counts.items()
        if count >= 3 or (len(pages) >= 3 and count / len(pages) >= 0.6)
    }
    removed = 0
    cleaned: list[str] = []
    for lines in page_lines:
        band = _band_indexes(lines)
        kept: list[str] = []
        for index, line in enumerate(lines):
            key = _chrome_key(line) if index in band else None
            previous = kept[-1] if kept else ""
            hyphen_continuation = previous.rstrip().endswith("-")
            if key is not None and key in chrome_keys and not hyphen_continuation:
                removed += 1
                continue
            kept.append(line)
        cleaned.append("\n".join(kept).strip("\n"))
    return cleaned, removed


def _repair_hyphenation(text: str) -> tuple[str, int]:
    count = 0

    def replace(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return match.group(1) + match.group(2)

    return _HYPHEN_WRAP.sub(replace, text), count


def _ends_with_cjk_word(line: str) -> bool:
    stripped = line.rstrip()
    if not stripped:
        return False
    last = stripped[-1]
    if last in _CJK_PUNCT or last in ")]）】」』":
        return False
    return bool(_CJK_CHAR.match(last))


def _starts_with_cjk_word(line: str) -> bool:
    stripped = line.lstrip()
    if not stripped:
        return False
    return bool(_CJK_CHAR.match(stripped[0]))


def _repair_cjk_wraps(text: str) -> tuple[str, int]:
    lines = text.splitlines()
    if not lines:
        return text, 0
    joined: list[str] = []
    count = 0
    index = 0
    while index < len(lines):
        current = lines[index]
        if (
            index + 1 < len(lines)
            and current.strip()
            and lines[index + 1].strip()
            and not _is_structural_line(current)
            and not _is_structural_line(lines[index + 1])
            and _ends_with_cjk_word(current)
            and _starts_with_cjk_word(lines[index + 1])
        ):
            merged = current.rstrip() + lines[index + 1].lstrip()
            index += 2
            while (
                index < len(lines)
                and lines[index].strip()
                and not _is_structural_line(lines[index])
                and _ends_with_cjk_word(merged)
                and _starts_with_cjk_word(lines[index])
            ):
                merged += lines[index].lstrip()
                index += 1
            joined.append(merged)
            count += 1
            continue
        joined.append(current)
        index += 1
    ending = "\n" if text.endswith("\n") else ""
    return "\n".join(joined) + ending, count


def _normalize_spacing(text: str) -> str:
    lines = []
    for line in text.splitlines():
        if _is_structural_line(line) or _is_protected_line(line) or not line.strip():
            lines.append(line)
            continue
        indent_len = len(line) - len(line.lstrip(" \t"))
        indent = line[:indent_len]
        body = line[indent_len:]
        body = _MULTI_SPACE.sub(" ", body)
        body = _fix_cjk_punctuation_spacing(body)
        lines.append(indent + body.rstrip())
    ending = "\n" if text.endswith("\n") else ""
    return "\n".join(lines) + ending


def _fix_cjk_punctuation_spacing(text: str) -> str:
    chars = list(text)
    output: list[str] = []
    index = 0
    while index < len(chars):
        char = chars[index]
        if char in _CJK_PUNCT:
            while output and output[-1] == " ":
                prev = next((item for item in reversed(output) if item != " "), "")
                if prev and (_CJK.match(prev) or prev in _CJK_PUNCT):
                    output.pop()
                else:
                    break
            output.append(char)
            index += 1
            while index < len(chars) and chars[index] == " ":
                nxt = chars[index + 1] if index + 1 < len(chars) else ""
                if nxt and (_CJK.match(nxt) or nxt in _CJK_PUNCT):
                    index += 1
                    continue
                break
            continue
        output.append(char)
        index += 1
    return "".join(output)
