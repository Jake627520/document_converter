"""PDF analysis, routing, and merging utilities.

Submodules are loaded on attribute access so importing layout helpers (used by
text-layer PDF conversion) does not pull in page_analyzer, which depends on
document_converter.detector and is excluded from the office-ocr release.
"""

from __future__ import annotations

from importlib import import_module
from typing import Any

__all__ = [
    "BlockRole",
    "BoundingBox",
    "ColumnLayoutAnalysis",
    "CoordinateOrigin",
    "HeadingValidationResult",
    "LayoutBlock",
    "LayoutValidationReport",
    "MergedDocument",
    "MergedPage",
    "DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS",
    "DEFAULT_MAX_OCR_RETRIES",
    "PageBlockCorrespondence",
    "PageClassification",
    "PageExtraction",
    "PageProfile",
    "PageResult",
    "PageRoute",
    "QualityReport",
    "QualityStatus",
    "TableStructure",
    "TableValidationResult",
    "analyze_page_columns",
    "analyze_pdf_pages",
    "build_table_from_blocks",
    "detect_reading_order",
    "evaluate_quality",
    "extract_pdf_layout_blocks",
    "merge_page_results",
    "plan_page_route",
    "recover_ocr_page",
    "refine_pdf_html",
    "refine_pdf_markdown",
    "render_layout_blocks_html",
    "render_layout_blocks_markdown",
    "route_pdf_pages",
    "run_with_retries",
    "validate_heading_hierarchy",
    "validate_layout",
    "validate_page_block_correspondence",
    "validate_table_structure",
    "validate_tables",
]

_EXPORT_MODULES: dict[str, str] = {
    "BlockRole": "document_converter.pdf.layout",
    "BoundingBox": "document_converter.pdf.layout",
    "ColumnLayoutAnalysis": "document_converter.pdf.layout",
    "CoordinateOrigin": "document_converter.pdf.layout",
    "HeadingValidationResult": "document_converter.pdf.layout",
    "LayoutBlock": "document_converter.pdf.layout",
    "LayoutValidationReport": "document_converter.pdf.layout",
    "PageBlockCorrespondence": "document_converter.pdf.layout",
    "TableStructure": "document_converter.pdf.layout",
    "TableValidationResult": "document_converter.pdf.layout",
    "analyze_page_columns": "document_converter.pdf.layout",
    "build_table_from_blocks": "document_converter.pdf.layout",
    "detect_reading_order": "document_converter.pdf.layout",
    "extract_pdf_layout_blocks": "document_converter.pdf.layout",
    "refine_pdf_html": "document_converter.pdf.layout",
    "refine_pdf_markdown": "document_converter.pdf.layout",
    "render_layout_blocks_html": "document_converter.pdf.layout",
    "render_layout_blocks_markdown": "document_converter.pdf.layout",
    "validate_heading_hierarchy": "document_converter.pdf.layout",
    "validate_layout": "document_converter.pdf.layout",
    "validate_page_block_correspondence": "document_converter.pdf.layout",
    "validate_table_structure": "document_converter.pdf.layout",
    "validate_tables": "document_converter.pdf.layout",
    "DEFAULT_MAX_OCR_FALLBACK_ATTEMPTS": "document_converter.pdf.ocr_recovery",
    "DEFAULT_MAX_OCR_RETRIES": "document_converter.pdf.ocr_recovery",
    "recover_ocr_page": "document_converter.pdf.ocr_recovery",
    "run_with_retries": "document_converter.pdf.ocr_recovery",
    "PageClassification": "document_converter.pdf.page_analyzer",
    "PageProfile": "document_converter.pdf.page_analyzer",
    "analyze_pdf_pages": "document_converter.pdf.page_analyzer",
    "MergedDocument": "document_converter.pdf.page_merger",
    "MergedPage": "document_converter.pdf.page_merger",
    "merge_page_results": "document_converter.pdf.page_merger",
    "PageExtraction": "document_converter.pdf.page_router",
    "PageResult": "document_converter.pdf.page_router",
    "PageRoute": "document_converter.pdf.page_router",
    "plan_page_route": "document_converter.pdf.page_router",
    "route_pdf_pages": "document_converter.pdf.page_router",
    "QualityReport": "document_converter.pdf.quality",
    "QualityStatus": "document_converter.pdf.quality",
    "evaluate_quality": "document_converter.pdf.quality",
}


def __getattr__(name: str) -> Any:
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
