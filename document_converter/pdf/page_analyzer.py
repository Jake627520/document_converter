"""Page-level PDF analysis without modifying document-level inspect_pdf()."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

PageClassification = Literal["text_based", "scanned", "hybrid", "blank", "unknown"]


def _is_cjk(char: str) -> bool:
    """Check if character belongs to CJK (Chinese, Japanese, Korean) Unicode blocks.

    Kept local so page analysis can run in the office-ocr release, which
    excludes document_converter.detector.
    """
    cp = ord(char)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x20000 <= cp <= 0x2A6DF
        or 0xF900 <= cp <= 0xFAFF
        or 0x3040 <= cp <= 0x309F
        or 0x30A0 <= cp <= 0x30FF
        or 0xAC00 <= cp <= 0xD7AF
        or 0x1100 <= cp <= 0x11FF
        or 0xFF00 <= cp <= 0xFFEF
    )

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
        with path.open("rb") as handle:
            head = handle.read(1024)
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


def _pypdfium2_page_has_images(page) -> bool:
    try:
        import pypdfium2.raw as pdfium_c

        return any(True for _ in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]))
    except Exception:
        try:
            return any(True for _ in page.get_objects())
        except Exception:
            return False


def _analyze_with_pypdfium2(path: Path) -> list[PageProfile]:
    import pypdfium2

    pages: list[PageProfile] = []
    document = pypdfium2.PdfDocument(str(path))
    try:
        for index in range(len(document)):
            page_number = index + 1
            page = document[index]
            try:
                textpage = page.get_textpage()
                try:
                    text = textpage.get_text_bounded() or ""
                finally:
                    textpage.close()
                has_images = _pypdfium2_page_has_images(page)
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
            finally:
                page.close()

            text_chars, effective_chars = _compute_effective_chars(text)
            classification, has_text_layer, needs_ocr = _classify_page(
                text_chars=text_chars,
                effective_chars=effective_chars,
                has_images=has_images,
                image_coverage=None,
            )
            pages.append(
                PageProfile(
                    page_number=page_number,
                    classification=classification,
                    text_chars=text_chars,
                    effective_chars=effective_chars,
                    has_text_layer=has_text_layer,
                    has_images=has_images,
                    image_coverage=None,
                    needs_ocr=needs_ocr,
                    warnings=[],
                )
            )
    finally:
        document.close()
    return pages


def _analyze_fallback(path: Path) -> list[PageProfile]:
    """Safe zero-dependency fallback when neither pypdf nor PyMuPDF is installed."""
    handle = None
    mapped = None
    try:
        import mmap

        handle = path.open("rb")
        mapped = mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ)
        data = mapped
    except Exception:
        if mapped is not None:
            try:
                mapped.close()
            except Exception:
                pass
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
        return []

    try:
        return _analyze_fallback_data(data)
    finally:
        try:
            mapped.close()
        except Exception:
            pass
        try:
            handle.close()
        except Exception:
            pass


def _analyze_fallback_data(data) -> list[PageProfile]:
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
    Prefers pypdf, then PyMuPDF (fitz), then pypdfium2 (already shipped with the
    office-ocr release), and falls back to a safe stub analyzer when none of
    those libraries is installed.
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

    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        pypdfium2_available = False
    else:
        pypdfium2_available = True

    if pypdfium2_available:
        try:
            return _analyze_with_pypdfium2(path)
        except Exception:
            pass

    if not pypdf_available and not fitz_available and not pypdfium2_available:
        return _analyze_fallback(path)

    return []
