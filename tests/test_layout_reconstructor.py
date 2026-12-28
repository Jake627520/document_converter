"""Pure-Python layout reconstruction for model-free OCR observations."""

from __future__ import annotations

import unittest

from document_converter.pdf.layout_reconstructor import (
    reconstruct_layout,
    reconstruct_markdown,
    vision_bottom_left_to_top_left,
)


def line(text, x, y, width, height=0.02):
    return (text, x, y, width, height)


class CoordinateConversionTests(unittest.TestCase):
    def test_vision_bottom_left_box_becomes_top_left(self):
        x, y, width, height = vision_bottom_left_to_top_left(0.10, 0.70, 0.40, 0.05)
        self.assertAlmostEqual(x, 0.10)
        self.assertAlmostEqual(y, 0.25)
        self.assertAlmostEqual(width, 0.40)
        self.assertAlmostEqual(height, 0.05)

    def test_a_box_at_the_top_of_the_page_has_y_near_zero(self):
        _x, y, _w, height = vision_bottom_left_to_top_left(0.2, 0.95, 0.3, 0.05)
        self.assertAlmostEqual(y, 0.0)
        self.assertAlmostEqual(height, 0.05)


class ParagraphReconstructionTests(unittest.TestCase):
    def test_single_column_lines_join_into_paragraphs(self):
        blocks = reconstruct_layout(
            [
                line("The quick brown", 0.10, 0.10, 0.50),
                line("fox jumps.", 0.10, 0.125, 0.40),
                line("Next paragraph.", 0.10, 0.25, 0.45),
            ]
        )
        self.assertEqual(blocks, ["The quick brown fox jumps.", "Next paragraph."])

    def test_chinese_lines_join_without_a_space(self):
        markdown = reconstruct_markdown(
            [
                line("營收成長", 0.10, 0.10, 0.30),
                line("百分之十二", 0.10, 0.125, 0.30),
            ]
        )
        self.assertEqual(markdown, "營收成長百分之十二")


class ReadingOrderTests(unittest.TestCase):
    def test_two_column_reading_order_keeps_full_width_header_and_footer(self):
        # Vision often reports raster order: header, left, right, left, right, footer.
        blocks = reconstruct_layout(
            [
                line("Annual Report", 0.10, 0.05, 0.80, 0.035),
                line("Left column starts here", 0.08, 0.16, 0.34),
                line("Right column starts here", 0.56, 0.16, 0.34),
                line("and continues on the left.", 0.08, 0.19, 0.34),
                line("and continues on the right.", 0.56, 0.19, 0.34),
                line("Confidential footer", 0.10, 0.92, 0.80, 0.02),
            ]
        )
        markdown = "\n\n".join(blocks)
        left_at = markdown.index("Left column starts here")
        left_cont = markdown.index("and continues on the left.")
        right_at = markdown.index("Right column starts here")
        right_cont = markdown.index("and continues on the right.")
        self.assertLess(markdown.index("Annual Report"), left_at)
        self.assertLess(left_at, left_cont)
        self.assertLess(left_cont, right_at)
        self.assertLess(right_at, right_cont)
        self.assertLess(right_cont, markdown.index("Confidential footer"))


class HeadingDetectionTests(unittest.TestCase):
    def test_short_taller_line_becomes_a_heading(self):
        blocks = reconstruct_layout(
            [
                line("Introduction", 0.10, 0.08, 0.40, 0.045),
                line("Body text stays regular.", 0.10, 0.16, 0.70, 0.02),
                line("More body text follows.", 0.10, 0.185, 0.70, 0.02),
                line("Still the same paragraph.", 0.10, 0.21, 0.70, 0.02),
            ]
        )
        self.assertTrue(blocks[0].startswith("#"))
        self.assertIn("Introduction", blocks[0])
        self.assertIn("Body text stays regular.", " ".join(blocks[1:]))

    def test_page_numbers_and_short_noise_are_not_promoted(self):
        blocks = reconstruct_layout(
            [
                line("Chapter title here", 0.10, 0.08, 0.45, 0.04),
                line("Ordinary paragraph one.", 0.10, 0.16, 0.70, 0.02),
                line("Ordinary paragraph two.", 0.10, 0.185, 0.70, 0.02),
                line("12", 0.48, 0.94, 0.04, 0.018),
                line("*", 0.10, 0.30, 0.02, 0.04),
            ]
        )
        joined = "\n".join(blocks)
        self.assertNotIn("# 12", joined)
        self.assertNotIn("# *", joined)
        self.assertIn("12", joined)


class TableReconstructionTests(unittest.TestCase):
    def test_aligned_rows_become_a_markdown_table(self):
        blocks = reconstruct_layout(
            [
                line("Item", 0.10, 0.20, 0.18, 0.02),
                line("Qty", 0.40, 0.20, 0.10, 0.02),
                line("Price", 0.62, 0.20, 0.12, 0.02),
                line("Apple", 0.10, 0.24, 0.18, 0.02),
                line("2", 0.40, 0.24, 0.08, 0.02),
                line("3.50", 0.62, 0.24, 0.12, 0.02),
                line("Pear", 0.10, 0.28, 0.18, 0.02),
                line("1", 0.40, 0.28, 0.08, 0.02),
                line("4.00", 0.62, 0.28, 0.12, 0.02),
            ]
        )
        table = "\n".join(blocks)
        self.assertIn("| Item | Qty | Price |", table)
        self.assertIn("| --- | --- | --- |", table)
        self.assertIn("| Apple | 2 | 3.50 |", table)
        self.assertIn("| Pear | 1 | 4.00 |", table)

    def test_ambiguous_or_prose_columns_fall_back_to_paragraphs(self):
        blocks = reconstruct_layout(
            [
                line("Left column has a long sentence of prose.", 0.08, 0.16, 0.36, 0.02),
                line("Right column has a long sentence of prose.", 0.56, 0.16, 0.36, 0.02),
                line("Left column continues with more prose.", 0.08, 0.19, 0.36, 0.02),
                line("Right column continues with more prose.", 0.56, 0.19, 0.36, 0.02),
            ]
        )
        markdown = "\n".join(blocks)
        self.assertNotIn("|", markdown)
        self.assertLess(
            markdown.index("Left column has a long sentence of prose."),
            markdown.index("Right column has a long sentence of prose."),
        )

    def test_a_single_tabular_row_is_not_emitted_as_a_table(self):
        blocks = reconstruct_layout(
            [
                line("Item", 0.10, 0.20, 0.18),
                line("Qty", 0.40, 0.20, 0.10),
                line("Only one aligned row is not enough.", 0.10, 0.30, 0.70),
            ]
        )
        self.assertFalse(any(block.startswith("|") for block in blocks))

    def test_sparse_missing_cell_rows_stay_in_the_table(self):
        blocks = reconstruct_layout(
            [
                line("Item", 0.10, 0.20, 0.18, 0.02),
                line("Qty", 0.40, 0.20, 0.10, 0.02),
                line("Price", 0.62, 0.20, 0.12, 0.02),
                line("Apple", 0.10, 0.24, 0.18, 0.02),
                line("2", 0.40, 0.24, 0.08, 0.02),
                line("3.50", 0.62, 0.24, 0.12, 0.02),
                line("Pear", 0.10, 0.28, 0.18, 0.02),
                line("4.00", 0.62, 0.28, 0.12, 0.02),
            ]
        )
        table = "\n".join(blocks)
        self.assertIn("| Item | Qty | Price |", table)
        self.assertIn("| Apple | 2 | 3.50 |", table)
        self.assertIn("| Pear |  | 4.00 |", table)


class AcademicLayoutRegressionTests(unittest.TestCase):
    def test_two_column_exam_keeps_full_width_title_then_columns_then_footer(self):
        blocks = reconstruct_layout(
            [
                line("Midterm Examination", 0.08, 0.04, 0.84, 0.04),
                line("Question 1 begins on the left.", 0.07, 0.14, 0.36),
                line("Question 3 begins on the right.", 0.55, 0.14, 0.36),
                line("Continue the left-hand proof.", 0.07, 0.18, 0.36),
                line("Continue the right-hand proof.", 0.55, 0.18, 0.36),
                line("Do not write below this line.", 0.08, 0.92, 0.84, 0.02),
            ]
        )
        markdown = "\n\n".join(blocks)
        self.assertLess(markdown.index("Midterm Examination"), markdown.index("Question 1 begins on the left."))
        self.assertLess(
            markdown.index("Question 1 begins on the left."),
            markdown.index("Continue the left-hand proof."),
        )
        self.assertLess(
            markdown.index("Continue the left-hand proof."),
            markdown.index("Question 3 begins on the right."),
        )
        self.assertLess(
            markdown.index("Question 3 begins on the right."),
            markdown.index("Continue the right-hand proof."),
        )
        self.assertLess(
            markdown.index("Continue the right-hand proof."),
            markdown.index("Do not write below this line."),
        )

    def test_short_caption_is_not_promoted_to_a_heading(self):
        blocks = reconstruct_layout(
            [
                line("Methods", 0.10, 0.08, 0.28, 0.045),
                line("Body text stays regular and continues.", 0.10, 0.16, 0.70, 0.02),
                line("More body text follows here.", 0.10, 0.185, 0.70, 0.02),
                line("Still the same paragraph.", 0.10, 0.21, 0.70, 0.02),
                line("Fig. 1", 0.10, 0.30, 0.12, 0.018),
            ]
        )
        joined = "\n".join(blocks)
        self.assertTrue(blocks[0].startswith("#"))
        self.assertIn("Methods", blocks[0])
        self.assertIn("Fig. 1", joined)
        self.assertNotIn("# Fig. 1", joined)
        self.assertNotIn("## Fig. 1", joined)

    def test_misaligned_columns_fall_back_to_paragraphs(self):
        blocks = reconstruct_layout(
            [
                line("Name", 0.10, 0.20, 0.16),
                line("Score", 0.55, 0.20, 0.12),
                line("Ada", 0.18, 0.24, 0.16),
                line("98", 0.70, 0.24, 0.10),
            ]
        )
        markdown = "\n".join(blocks)
        self.assertNotIn("| Name | Score |", markdown)
        self.assertIn("Name", markdown)
        self.assertIn("Ada", markdown)


if __name__ == "__main__":
    unittest.main()

