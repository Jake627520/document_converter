"""Speed / fidelity mode routing for automatic engine selection.

``--engine`` other than ``auto`` always wins. Modes only change the ``auto``
chain and the OCR engines used to fill uncovered PDF pages.
"""

from __future__ import annotations

import shutil

from document_converter.conversion_control import DEFAULT_MODE, VALID_MODES, current_mode


def normalize_mode(mode: str | None) -> str:
    value = (mode or DEFAULT_MODE).strip().lower()
    if value not in VALID_MODES:
        raise ValueError("mode must be fast, balanced, or high-fidelity")
    return value


def selected_mode(mode: str | None = None) -> str:
    if mode is None:
        return current_mode()
    return normalize_mode(mode)


def high_fidelity_warnings() -> list[str]:
    warnings: list[str] = []
    if not shutil.which("marker_single") and not shutil.which("marker"):
        warnings.append(
            "high-fidelity mode: Marker is not installed; falling back to other available engines."
        )
    if not shutil.which("mineru-kit"):
        warnings.append(
            "high-fidelity mode: MinerU is not installed; falling back to other available engines."
        )
    return warnings


def auto_engine_names(
    *,
    suffix: str,
    is_pdf: bool,
    is_image: bool,
    is_text: bool,
    is_scanned: bool,
    is_office: bool,
    mode: str | None = None,
) -> list[str]:
    """Return the auto engine chain for a path and mode."""
    chosen = selected_mode(mode)
    if is_text:
        return ["text_direct"]

    if chosen == "fast":
        if is_pdf and is_scanned:
            return ["apple-vision", "docling", "docling-native"]
        if is_pdf:
            return ["docling-native", "docling"]
        if is_image:
            return ["apple-vision", "docling"]
        if is_office:
            return ["docling-office", "docling"]
        return ["docling"]

    if chosen == "high-fidelity":
        if is_pdf and is_scanned:
            return ["marker", "mineru", "docling", "apple-vision", "docling-native"]
        if is_pdf:
            return ["marker", "mineru", "docling", "docling-native"]
        if is_image:
            return ["marker", "mineru", "docling", "apple-vision"]
        if is_office:
            return ["docling", "docling-office"]
        return ["docling"]

    # balanced: the existing smart auto pipeline
    if is_pdf and is_scanned:
        return ["docling", "mineru", "marker", "apple-vision", "docling-native"]
    if is_pdf:
        return ["docling", "marker", "mineru", "docling-native"]
    if is_image:
        return ["docling", "marker", "mineru", "apple-vision"]
    if is_office:
        return ["docling", "docling-office"]
    return ["docling"]


def coverage_ocr_engine_names(mode: str | None = None) -> list[str]:
    chosen = selected_mode(mode)
    if chosen == "fast":
        return ["apple-vision", "docling"]
    if chosen == "high-fidelity":
        return ["marker", "mineru", "docling", "apple-vision"]
    return ["docling", "mineru", "marker", "apple-vision"]
