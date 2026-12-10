"""Page-level PDF analysis without modifying document-level inspect_pdf()."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from document_converter.detector import _is_cjk

PageClassification = Literal["text_based", "scanned", "hybrid", "blank", "unknown"]

_TEXT_THRESHOLD = 25.0
_SCANNED_MAX_EFFECTIVE_CHARS = 10.0
_HIGH_IMAGE_COVERAGE_THRESHOLD = 0.8
_HIGH_IMAGE_HYBRID_MAX_CHARS = 100.0


@dataclass
class PageProfile:
    """Per-page structural and text-layer profile for a PDF document."""

    page_number: int  # 1-based
    classification: PageClassification = "unknown"
    text_chars: int = 0
    effective_chars: float = 0.0
    has_text_layer: bool = False
    has_images: bool = False
    image_coverage: float | None = None
    needs_ocr: bool = False
    warnings: list[str] = field(default_factory=list)


def _compute_effective_chars(text: str) -> tuple[int, float]:
    stripped = text.strip()
    effective = sum(2.5 if _is_cjk(c) else 1.0 for c in stripped)
    return len(stripped), effective


def _classify_page(
    text_chars: int,
    effective_chars: float,
    has_images: bool,
    image_coverage: float | None,
) -> tuple[PageClassification, bool, bool]:
    """Classify a single page and return (classification, has_text_layer, needs_ocr)."""
    if effective_chars == 0.0 and not has_images:
        return "blank", False, False

    if effective_chars >= _TEXT_THRESHOLD:
        if (
            has_images
            and image_coverage is not None
            and image_coverage >= _HIGH_IMAGE_COVERAGE_THRESHOLD
            and effective_chars < _HIGH_IMAGE_HYBRID_MAX_CHARS
        ):
            return "hybrid", True, True
        return "text_based", True, False

    if effective_chars < _SCANNED_MAX_EFFECTIVE_CHARS:
        if has_images:
            return "scanned", False, True
        return "text_based", True, False

    # Sparse text between _SCANNED_MAX_EFFECTIVE_CHARS and _TEXT_THRESHOLD
    if has_images:
        return "hybrid", True, True
    return "text_based", True, False


def _has_valid_pdf_header(path: Path) -> bool:
    if not path.is_file():
        return False
    try:
        head = path.read_bytes()[:1024]
    except Exception:
        return False
    return len(head) > 0 and b"%PDF-" in head


def _pypdf_page_has_images(page) -> tuple[bool, list[str]]:
    warnings: list[str] = []
    try:
        if hasattr(page, "images") and len(page.images) > 0:
            return True, warnings
    except Exception as exc:
        warnings.append(f"image_inspection_fallback: {exc}")

    try:
        resources = page.get("/Resources")
        if resources is not None:
            if hasattr(resources, "get_object"):
                resources = resources.get_object()
            xobjects = resources.get("/XObject") if hasattr(resources, "get") else None
            if xobjects is not None:
                if hasattr(xobjects, "get_object"):
                    xobjects = xobjects.get_object()
                if hasattr(xobjects, "values"):
                    for ref in xobjects.values():
                        obj = ref.get_object() if hasattr(ref, "get_object") else ref
                        if hasattr(obj, "get") and obj.get("/Subtype") == "/Image":
                            return True, warnings
    except Exception as exc:
        warnings.append(f"xobject_inspection_error: {exc}")

    return False, warnings


def _analyze_with_pypdf(path: Path) -> list[PageProfile]:
    import pypdf

    reader = pypdf.PdfReader(str(path))
    pages: list[PageProfile] = []

    for index, page in enumerate(reader.pages, start=1):
        warnings: list[str] = []
        try:
            text = page.extract_text() or ""
        except Exception as exc:
            pages.append(
                PageProfile(
                    page_number=index,
                    classification="unknown",
                    has_text_layer=False,
                    has_images=False,
                    image_coverage=None,
                    needs_ocr=False,
                    warnings=[f"text_extraction_error: {exc}"],
                )
            )
            continue

        text_chars, effective_chars = _compute_effective_chars(text)
        has_images, img_warnings = _pypdf_page_has_images(page)
        warnings.extend(img_warnings)

        # pypdf does not reliably compute placed image bounding boxes without
        # full content-stream graphics state evaluation, so leave as None.
        image_coverage = None
        classification, has_text_layer, needs_ocr = _classify_page(
            text_chars=text_chars,
            effective_chars=effective_chars,
            has_images=has_images,
            image_coverage=image_coverage,
        )
        pages.append(
            PageProfile(
                page_number=index,
                classification=classification,
                text_chars=text_chars,
                effective_chars=effective_chars,
                has_text_layer=has_text_layer,
                has_images=has_images,
                image_coverage=image_coverage,
                needs_ocr=needs_ocr,
                warnings=warnings,
            )
        )

    return pages


def _fitz_image_coverage(page, images: list) -> float | None:
    if not images:
        return 0.0
    try:
        page_area = float(page.rect.get_area())
        if page_area <= 0:
            return None
        covered_area = 0.0
        for img in images:
            xref = img[0]
            for rect in page.get_image_rects(xref):
                clipped = rect & page.rect
                if not clipped.is_empty:
                    covered_area += float(clipped.get_area())
        return min(1.0, covered_area / page_area)
    except Exception:
        return None


def _analyze_with_fitz(path: Path) -> list[PageProfile]:
    import fitz

    pages: list[PageProfile] = []
    with fitz.open(str(path)) as doc:
        for index in range(len(doc)):
            page_number = index + 1
            try:
                page = doc[index]
                text = page.get_text() or ""
                images = page.get_images(full=True)
            except Exception as exc:
                pages.append(
                    PageProfile(
                        page_number=page_number,
                        classification="unknown",
                        has_text_layer=False,
                        has_images=False,
                        image_coverage=None,
                        needs_ocr=False,
                        warnings=[f"page_extraction_error: {exc}"],
                    )
                )
                continue

            text_chars, effective_chars = _compute_effective_chars(text)
            has_images = len(images) > 0
            image_coverage = _fitz_image_coverage(page, images)
            classification, has_text_layer, needs_ocr = _classify_page(
                text_chars=text_chars,
                effective_chars=effective_chars,
                has_images=has_images,
                image_coverage=image_coverage,
            )
            pages.append(
                PageProfile(
                    page_number=page_number,
                    classification=classification,
                    text_chars=text_chars,
                    effective_chars=effective_chars,
                    has_text_layer=has_text_layer,
                    has_images=has_images,
                    image_coverage=image_coverage,
                    needs_ocr=needs_ocr,
                    warnings=[],
                )
            )

    return pages


def _analyze_fallback(path: Path) -> list[PageProfile]:
    """Safe zero-dependency fallback when neither pypdf nor PyMuPDF is installed."""
    try:
        data = path.read_bytes()
    except Exception:
        return []

    page_matches = len(re.findall(rb"/Type\s*/Page\b", data))
    if page_matches == 0 and b"/Catalog" not in data and b"/Pages" not in data and b"/Root" not in data:
        return []

    page_count = max(page_matches, 1)
    warning = "fallback_analyzer_limited: install pypdf or pymupdf for per-page analysis"
    return [
        PageProfile(
            page_number=i,
            classification="unknown",
            text_chars=0,
            effective_chars=0.0,
            has_text_layer=False,
            has_images=False,
            image_coverage=None,
            needs_ocr=False,
            warnings=[warning],
        )
        for i in range(1, page_count + 1)
    ]


def analyze_pdf_pages(path: Path) -> list[PageProfile]:
    """Analyze every page of a PDF locally and return 1-based PageProfile entries.

    Returns an empty list for missing, empty, or unreadable/corrupted PDFs.
    Prefers pypdf, then PyMuPDF (fitz), and falls back to a safe stub analyzer
    when neither library is installed.
    """
    path = Path(path)
    if not _has_valid_pdf_header(path):
        return []

    try:
        import pypdf  # noqa: F401
    except ImportError:
        pypdf_available = False
    else:
        pypdf_available = True

    if pypdf_available:
        try:
            return _analyze_with_pypdf(path)
        except Exception:
            pass

    try:
        import fitz  # noqa: F401
    except ImportError:
        fitz_available = False
    else:
        fitz_available = True

    if fitz_available:
        try:
            return _analyze_with_fitz(path)
        except Exception:
            pass

    if not pypdf_available and not fitz_available:
        return _analyze_fallback(path)

    return []
