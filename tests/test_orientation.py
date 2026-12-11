"""Offline unit tests for pre-OCR 180-degree orientation detection and correction."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image
from pypdf import PdfReader, PdfWriter

from document_converter.engines import orientation
from tests import ocr_samples, pdf_samples


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def test_vote_upside_down_distinguishes_horizontal_180_from_upright_and_90():
    horiz = _rect(100, 100, 900, 180)  # width 800 > height 80
    vert = _rect(100, 100, 180, 900)   # width 80 < height 800 (90/270-degree line)

    assert orientation.vote_upside_down([horiz], [("180", 0.99)]) is True
    assert orientation.vote_upside_down([horiz], [("0", 0.99)]) is False
    # 90-degree vertical text is ignored even when RapidOCR reports "180".
    assert orientation.vote_upside_down([vert], [("180", 1.0)]) is False
    # Low-confidence predictions never trigger a flip.
    assert orientation.vote_upside_down([horiz], [("180", 0.65)]) is False
    # Ambiguous 50/50 split stays upright.
    assert orientation.vote_upside_down([horiz, horiz], [("180", 0.99), ("0", 0.99)]) is False
    # Wide line outweighs small noise box.
    small = _rect(10, 10, 60, 40)
    assert orientation.vote_upside_down([horiz, small], [("180", 0.99), ("0", 0.99)]) is True
    # Empty or malformed inputs return False.
    assert orientation.vote_upside_down([], []) is False
    assert orientation.vote_upside_down([horiz], [("180",)]) is False


def test_upright_input_skips_digital_pdf_and_non_ocr_inputs(tmp_path: Path):
    digital_pdf = pdf_samples.write_traditional_chinese_pdf(tmp_path / "digital.pdf")
    detector = Mock(return_value=True)

    with orientation.upright_input(digital_pdf, detector=detector) as resolved:
        assert resolved == digital_pdf
    detector.assert_not_called()

    txt_file = tmp_path / "note.txt"
    txt_file.write_text("hello", encoding="utf-8")
    with orientation.upright_input(txt_file, detector=detector) as resolved:
        assert resolved == txt_file
    detector.assert_not_called()

    missing = tmp_path / "missing.pdf"
    with orientation.upright_input(missing, detector=detector) as resolved:
        assert resolved == missing
    detector.assert_not_called()


def test_upright_input_leaves_upright_scanned_pdf_untouched(tmp_path: Path):
    scan_pdf = tmp_path / "upright_scan.pdf"
    ocr_samples.rotated_chinese_page(ocr_samples.ROTATED_LOWRES_TEXT, angle=0).save(
        scan_pdf, "PDF", resolution=300.0
    )
    detector = Mock(return_value=False)

    with orientation.upright_input(scan_pdf, detector=detector) as resolved:
        assert resolved == scan_pdf
    detector.assert_called_once()


def test_upright_input_rotates_only_upside_down_scanned_pdf_pages(tmp_path: Path):
    digital_pdf = pdf_samples.write_traditional_chinese_pdf(tmp_path / "digital_p0.pdf")
    rot180_pdf = tmp_path / "rot180_p1.pdf"
    upright_pdf = tmp_path / "upright_p2.pdf"
    ocr_samples.rotated_chinese_page(ocr_samples.ROTATED_LOWRES_TEXT, angle=180).save(
        rot180_pdf, "PDF", resolution=300.0
    )
    ocr_samples.rotated_chinese_page(ocr_samples.ROTATED_LOWRES_TEXT, angle=0).save(
        upright_pdf, "PDF", resolution=300.0
    )

    mixed_pdf = tmp_path / "mixed.pdf"
    writer = PdfWriter()
    for part in (digital_pdf, rot180_pdf, upright_pdf):
        writer.add_page(PdfReader(str(part)).pages[0])
    with mixed_pdf.open("wb") as handle:
        writer.write(handle)

    # Candidate scanned pages are indices 1 and 2; mark only the first scanned page upside-down.
    detector = Mock(side_effect=[True, False])
    with orientation.upright_input(mixed_pdf, detector=detector) as resolved:
        assert resolved != mixed_pdf
        assert resolved.is_file()
        rotations = [p.rotation for p in PdfReader(str(resolved)).pages]
        assert rotations == [0, 180, 0]
        temp_path = resolved

    assert not temp_path.exists()
    # Original PDF is never modified in place.
    assert [p.rotation for p in PdfReader(str(mixed_pdf)).pages] == [0, 0, 0]
    assert detector.call_count == 2


def test_upright_input_image_preserves_dpi_when_rotated_and_skips_when_upright(tmp_path: Path):
    photo = tmp_path / "photo.png"
    ocr_samples.page().save(photo, dpi=(300, 300))

    with orientation.upright_input(photo, detector=lambda _: False) as resolved:
        assert resolved == photo

    with orientation.upright_input(photo, detector=lambda _: True) as resolved:
        assert resolved != photo
        with Image.open(resolved) as rotated:
            dpi_x, dpi_y = rotated.info["dpi"]
            assert round(dpi_x) == 300
            assert round(dpi_y) == 300
        temp_path = resolved
    assert not temp_path.exists()


def test_is_image_upside_down_handles_missing_classifier_and_errors():
    img = Image.new("RGB", (64, 64), "white")
    with patch.object(orientation, "_get_orientation_classifier", return_value=None):
        assert orientation.is_image_upside_down(img) is False

    fake_ocr = SimpleNamespace(
        load_img=lambda x: x,
        preprocess_img=lambda x: (x, {}),
        run_ocr_steps=lambda x, op: (
            SimpleNamespace(boxes=[_rect(10, 10, 210, 50)]),
            SimpleNamespace(cls_res=[("180", 0.99)]),
            None,
            [],
        ),
    )
    with patch.object(orientation, "_get_orientation_classifier", return_value=fake_ocr):
        assert orientation.is_image_upside_down(img) is True

    failing_ocr = SimpleNamespace(load_img=Mock(side_effect=RuntimeError("boom")))
    with patch.object(orientation, "_get_orientation_classifier", return_value=failing_ocr):
        assert orientation.is_image_upside_down(img) is False
