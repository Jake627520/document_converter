"""Docling's full install reading a scan and a photo with its own OCR models.

Collected only where REQUIRE_DOCLING_MODELS is set (see conftest.py): Docling
downloads its layout model from Hugging Face and RapidOCR its recognition
models on first use, and the other jobs stay offline on purpose.
"""
import tempfile
import unittest
from pathlib import Path

from benchmarks.metrics import character_error_rate
from document_converter.pipeline import convert_one
from ocr_samples import (
    CHINESE,
    CJK_TABLE_ROWS,
    ENGLISH,
    MIXED_CJK_ENGLISH_LINES,
    ROTATED_LOWRES_TEXT,
    SIMPLIFIED_CHINESE_LINES,
    TRADITIONAL_CHINESE_LINES,
    chinese_table_page,
    low_resolution_chinese_page,
    mixed_cjk_english_page,
    page,
    rotated_chinese_page,
    simplified_chinese_page,
    squeezed,
    traditional_chinese_page,
)


class DoclingModelOcrTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def assert_read_back(self, result):
        self.assertEqual(result.engine, "docling")
        text = squeezed(result.markdown)
        self.assertIn(squeezed(ENGLISH).lower(), text.lower())
        self.assertIn(CHINESE, text)

    def test_reads_a_scanned_pdf(self):
        source = self.tmp / "scan.pdf"
        page().save(source, resolution=200)
        result = convert_one(source, "auto", "none")
        self.assertEqual(result.metadata["pdf_profile"].classification, "scanned")
        self.assert_read_back(result)

    def test_reads_a_photo(self):
        source = self.tmp / "photo.png"
        # Pillow writes no DPI unless asked, and Docling treats a missing DPI
        # as 72, which drops the Chinese line. 300 DPI keeps both lines readable.
        page().save(source, dpi=(300, 300))
        self.assert_read_back(convert_one(source, "auto", "none"))

    def test_reads_traditional_chinese_without_simplifying(self):
        source = self.tmp / "zh_hant.pdf"
        traditional_chinese_page().save(source, "PDF", resolution=300.0)
        result = convert_one(source, "auto", "none")
        self.assertEqual(result.engine, "docling")
        gt = "\n".join(TRADITIONAL_CHINESE_LINES)
        hyp = (result.text or "").strip()
        self.assertLess(character_error_rate(gt, hyp), 0.2)
        for trad_ch in ("體", "國", "數", "測", "試"):
            self.assertIn(trad_ch, hyp)
        for simp_ch in ("体", "国", "数", "测", "试"):
            self.assertNotIn(simp_ch, hyp)

    def test_reads_simplified_chinese_without_traditionalizing(self):
        source = self.tmp / "zh_hans.pdf"
        simplified_chinese_page().save(source, "PDF", resolution=300.0)
        result = convert_one(source, "auto", "none")
        self.assertEqual(result.engine, "docling")
        gt = "\n".join(SIMPLIFIED_CHINESE_LINES)
        hyp = (result.text or "").strip()
        self.assertLess(character_error_rate(gt, hyp), 0.2)
        for simp_ch in ("体", "国", "数", "测", "试"):
            self.assertIn(simp_ch, hyp)
        for trad_ch in ("體", "國", "數", "測", "試"):
            self.assertNotIn(trad_ch, hyp)

    def test_reads_mixed_chinese_and_english(self):
        source = self.tmp / "mixed_zh_en.pdf"
        mixed_cjk_english_page().save(source, "PDF", resolution=300.0)
        result = convert_one(source, "auto", "none")
        self.assertEqual(result.engine, "docling")
        gt = "\n".join(MIXED_CJK_ENGLISH_LINES)
        hyp = (result.text or "").strip()
        self.assertLess(character_error_rate(gt, hyp), 0.2)
        for token in ("財務報表", "Revenue", "回應時間", "Latency", "200ms"):
            self.assertIn(token, hyp)

    def test_reads_chinese_table_cells(self):
        source = self.tmp / "zh_table.pdf"
        chinese_table_page().save(source, "PDF", resolution=300.0)
        result = convert_one(source, "auto", "none")
        self.assertEqual(result.engine, "docling")
        output = result.markdown or result.text or ""
        for row in CJK_TABLE_ROWS:
            for cell in row:
                self.assertIn(cell, output)

    def test_reads_rotated_and_low_resolution_chinese(self):
        rot_source = self.tmp / "zh_rot90.pdf"
        rotated_chinese_page(ROTATED_LOWRES_TEXT, angle=90).save(rot_source, "PDF", resolution=300.0)
        rot_result = convert_one(rot_source, "auto", "none")
        rot_hyp = (rot_result.text or "").strip()
        rot_cer = character_error_rate(ROTATED_LOWRES_TEXT, rot_hyp)
        self.assertGreaterEqual(rot_cer, 0.0)
        self.assertLess(rot_cer, 0.5)

        low_source = self.tmp / "zh_lowres_72dpi.pdf"
        low_resolution_chinese_page(ROTATED_LOWRES_TEXT).save(low_source, "PDF", resolution=72.0)
        low_result = convert_one(low_source, "auto", "none")
        low_hyp = (low_result.text or "").strip()
        low_cer = character_error_rate(ROTATED_LOWRES_TEXT, low_hyp)
        self.assertGreaterEqual(low_cer, 0.0)
        self.assertLess(low_cer, 0.3)

    def test_reads_upside_down_180_degree_chinese(self):
        source = self.tmp / "zh_rot180.pdf"
        rotated_chinese_page(ROTATED_LOWRES_TEXT, angle=180).save(source, "PDF", resolution=300.0)
        result = convert_one(source, "auto", "none")
        self.assertEqual(result.engine, "docling")
        self.assertEqual(result.metadata["pdf_profile"].classification, "scanned")
        hyp = (result.text or "").strip()
        self.assertTrue(hyp)
        cer = character_error_rate(ROTATED_LOWRES_TEXT, hyp)
        self.assertLess(cer, 0.3)
        self.assertIn("繁體", hyp)
        self.assertIn("中文旋轉與低解析度測試", hyp)


if __name__ == "__main__":
    unittest.main()
