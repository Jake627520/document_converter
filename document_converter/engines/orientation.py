"""Detect and correct 180-degree upside-down scanned pages before OCR.

Docling's RapidOCR textline classifier can read upside-down text lines, but its
layout model sees the page unrotated: a top heading at the bottom of an
upside-down page is classified as ``page_footer`` (dropped from Markdown) and
multi-line pages come out in reversed reading order.

Before handing a scanned PDF or image to Docling, this module checks horizontal
text lines with RapidOCR's text detector + orientation classifier (reusing the
checkpoints Docling already uses) and losslessly rotates any 180-degree page
upright. Digital PDF pages, upright scans, 90/270-degree pages, and non-PDF/
non-image inputs are left untouched.
"""
from __future__ import annotations

import contextlib
import importlib.util
import tempfile
import threading
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

IMAGE_SUFFIXES = frozenset({".png", ".jpg", ".jpeg", ".webp"})
MIN_CLS_CONFIDENCE = 0.9
MIN_UPSIDE_DOWN_SHARE = 0.6
RENDER_SCALE = 150 / 72
SCANNED_PAGE_CHAR_THRESHOLD = 10

_CLASSIFIER_LOCK = threading.Lock()
_CLASSIFIER_INIT = False
_CLASSIFIER: Any = None


def vote_upside_down(
    boxes: Sequence[Any],
    cls_results: Sequence[tuple[Any, Any]],
    *,
    min_confidence: float = MIN_CLS_CONFIDENCE,
    min_share: float = MIN_UPSIDE_DOWN_SHARE,
) -> bool:
    """Return True when horizontal text boxes strongly vote for 180-degree rotation.

    Vertical boxes (height >= width, such as 90/270-degree rotated pages) are
    ignored because RapidOCR pre-rotates vertical crops before classification,
    which would otherwise report 90-degree pages as ``180``.
    """
    up_weight = 0.0
    down_weight = 0.0
    for box, cls_entry in zip(boxes, cls_results):
        if len(cls_entry) < 2:
            continue
        label, score = cls_entry[0], cls_entry[1]
        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        if not xs or not ys:
            continue
        width = max(xs) - min(xs)
        height = max(ys) - min(ys)
        if width <= height or float(score) < min_confidence:
            continue
        label_str = str(label)
        if label_str == "180":
            down_weight += width
        elif label_str == "0":
            up_weight += width

    total = up_weight + down_weight
    return total > 0.0 and (down_weight / total) >= min_share


def _select_rapidocr_backend():
    from rapidocr import EngineType

    if importlib.util.find_spec("onnxruntime") is not None:
        return EngineType.ONNXRUNTIME
    if importlib.util.find_spec("torch") is not None:
        return EngineType.TORCH
    return None


def _get_orientation_classifier():
    global _CLASSIFIER_INIT, _CLASSIFIER
    if _CLASSIFIER_INIT:
        return _CLASSIFIER
    with _CLASSIFIER_LOCK:
        if _CLASSIFIER_INIT:
            return _CLASSIFIER
        try:
            from rapidocr import ModelType, OCRVersion, RapidOCR

            backend = _select_rapidocr_backend()
            if backend is not None:
                _CLASSIFIER = RapidOCR(
                    params={
                        "Det.engine_type": backend,
                        "Det.ocr_version": OCRVersion.PPOCRV6,
                        "Det.model_type": ModelType.SMALL,
                        "Cls.engine_type": backend,
                        "Cls.ocr_version": OCRVersion.PPOCRV4,
                        "Cls.model_type": ModelType.MOBILE,
                        "Global.use_det": True,
                        "Global.use_cls": True,
                        "Global.use_rec": False,
                    }
                )
        except Exception:
            _CLASSIFIER = None
        finally:
            _CLASSIFIER_INIT = True
        return _CLASSIFIER


def is_image_upside_down(image: Any) -> bool:
    """Detect whether a PIL image contains upside-down (180-degree) horizontal text."""
    ocr = _get_orientation_classifier()
    if ocr is None:
        return False
    try:
        with _CLASSIFIER_LOCK:
            arr = ocr.load_img(image)
            arr, op_record = ocr.preprocess_img(arr)
            det_res, cls_res, _, _ = ocr.run_ocr_steps(arr, op_record)
    except Exception:
        return False

    boxes = det_res.boxes if det_res is not None and det_res.boxes is not None else ()
    preds = cls_res.cls_res if cls_res is not None and cls_res.cls_res is not None else ()
    return vote_upside_down(boxes, preds)


def _scanned_page_indices(path: Path) -> list[int]:
    """Return 0-based indices of PDF pages that lack a digital text layer."""
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    indices: list[int] = []
    for index, page in enumerate(reader.pages):
        text = (page.extract_text() or "").strip()
        if len(text) < SCANNED_PAGE_CHAR_THRESHOLD:
            indices.append(index)
    return indices


def _detect_upside_down_pdf_pages(
    path: Path,
    candidate_indices: Sequence[int],
    *,
    detector: Callable[[Any], bool] = is_image_upside_down,
) -> set[int]:
    """Render candidate scanned PDF pages and return indices detected as 180-degree."""
    if not candidate_indices:
        return set()
    import pypdfium2

    upside_down: set[int] = set()
    document = pypdfium2.PdfDocument(str(path))
    try:
        for index in candidate_indices:
            page = document[index]
            try:
                bitmap = page.render(scale=RENDER_SCALE)
                try:
                    rendered = bitmap.to_pil().convert("RGB")
                finally:
                    bitmap.close()
            finally:
                page.close()
            if detector(rendered):
                upside_down.add(index)
    finally:
        document.close()
    return upside_down


def rotate_pdf_pages_180(source: Path, dest: Path, page_indices: set[int]) -> Path:
    """Write a copy of ``source`` with ``page_indices`` losslessly rotated 180 degrees."""
    from pypdf import PdfReader, PdfWriter

    reader = PdfReader(str(source))
    writer = PdfWriter()
    for index, page in enumerate(reader.pages):
        if index in page_indices:
            page.rotate(180)
        writer.add_page(page)
    with dest.open("wb") as handle:
        writer.write(handle)
    return dest


def rotate_image_180(source: Path, dest: Path) -> Path:
    """Write a copy of ``source`` rotated 180 degrees while preserving DPI metadata."""
    from PIL import Image, ImageOps

    with Image.open(source) as raw:
        dpi = raw.info.get("dpi")
        upright = ImageOps.exif_transpose(raw).rotate(180, expand=False)
        save_kwargs = {"dpi": dpi} if dpi else {}
        upright.save(dest, **save_kwargs)
    return dest


@contextlib.contextmanager
def upright_input(
    path: Path,
    *,
    detector: Callable[[Any], bool] = is_image_upside_down,
) -> Iterator[Path]:
    """Yield an upright path for OCR, or the original path when no rotation is needed."""
    if not path.is_file():
        yield path
        return

    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            candidates = _scanned_page_indices(path)
            upside_down = _detect_upside_down_pdf_pages(path, candidates, detector=detector)
        except Exception:
            yield path
            return
        if not upside_down:
            yield path
            return
        with tempfile.TemporaryDirectory() as tmp_dir:
            rotated = rotate_pdf_pages_180(path, Path(tmp_dir) / path.name, upside_down)
            yield rotated
        return

    if suffix in IMAGE_SUFFIXES:
        try:
            from PIL import Image, ImageOps

            with Image.open(path) as raw:
                rgb = ImageOps.exif_transpose(raw).convert("RGB")
            needs_flip = detector(rgb)
        except Exception:
            yield path
            return
        if not needs_flip:
            yield path
            return
        with tempfile.TemporaryDirectory() as tmp_dir:
            rotated = rotate_image_180(path, Path(tmp_dir) / path.name)
            yield rotated
        return

    yield path
