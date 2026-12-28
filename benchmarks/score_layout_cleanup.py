"""Deterministic, zero-network layout and OCR-cleanup scorecard.

Usage:
    python -m benchmarks.score_layout_cleanup
    python benchmarks/score_layout_cleanup.py --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from document_converter.pdf.layout_reconstructor import reconstruct_layout
from document_converter.pdf.ocr_cleanup import clean_ocr_markdown


def _line(text: str, x: float, y: float, width: float, height: float = 0.02) -> tuple:
    return (text, x, y, width, height)


def _reading_order_case() -> dict[str, Any]:
    blocks = reconstruct_layout(
        [
            _line("Midterm Examination", 0.08, 0.04, 0.84, 0.04),
            _line("Question 1 begins on the left.", 0.07, 0.14, 0.36),
            _line("Question 3 begins on the right.", 0.55, 0.14, 0.36),
            _line("Continue the left-hand proof.", 0.07, 0.18, 0.36),
            _line("Continue the right-hand proof.", 0.55, 0.18, 0.36),
            _line("Do not write below this line.", 0.08, 0.92, 0.84, 0.02),
        ]
    )
    markdown = "\n\n".join(blocks)
    expected = [
        "Midterm Examination",
        "Question 1 begins on the left.",
        "Continue the left-hand proof.",
        "Question 3 begins on the right.",
        "Continue the right-hand proof.",
        "Do not write below this line.",
    ]
    positions = [markdown.find(item) for item in expected]
    ordered = all(pos >= 0 for pos in positions) and positions == sorted(positions)
    return {
        "id": "reading-order",
        "passed": ordered,
        "score": 1.0 if ordered else 0.0,
        "detail": markdown,
    }


def _heading_case() -> dict[str, Any]:
    blocks = reconstruct_layout(
        [
            _line("Methods", 0.10, 0.08, 0.28, 0.045),
            _line("Body text stays regular and continues.", 0.10, 0.16, 0.70, 0.02),
            _line("More body text follows here.", 0.10, 0.185, 0.70, 0.02),
            _line("Still the same paragraph.", 0.10, 0.21, 0.70, 0.02),
            _line("Fig. 1", 0.10, 0.30, 0.12, 0.018),
        ]
    )
    heading_ok = bool(blocks) and blocks[0].startswith("#") and "Methods" in blocks[0]
    caption_ok = "Fig. 1" in "\n".join(blocks) and "# Fig. 1" not in "\n".join(blocks)
    passed = heading_ok and caption_ok
    return {
        "id": "headings",
        "passed": passed,
        "score": 1.0 if passed else 0.0,
        "detail": blocks,
    }


def _table_case() -> dict[str, Any]:
    aligned = reconstruct_layout(
        [
            _line("Item", 0.10, 0.20, 0.18),
            _line("Qty", 0.40, 0.20, 0.10),
            _line("Price", 0.62, 0.20, 0.12),
            _line("Apple", 0.10, 0.24, 0.18),
            _line("2", 0.40, 0.24, 0.08),
            _line("3.50", 0.62, 0.24, 0.12),
            _line("Pear", 0.10, 0.28, 0.18),
            _line("4.00", 0.62, 0.28, 0.12),
        ]
    )
    fallback = reconstruct_layout(
        [
            _line("Left column has a long sentence of prose.", 0.08, 0.16, 0.36),
            _line("Right column has a long sentence of prose.", 0.56, 0.16, 0.36),
            _line("Left column continues with more prose.", 0.08, 0.19, 0.36),
            _line("Right column continues with more prose.", 0.56, 0.19, 0.36),
        ]
    )
    table = "\n".join(aligned)
    aligned_ok = "| Item | Qty | Price |" in table and "| Pear |  | 4.00 |" in table
    fallback_ok = "|" not in "\n".join(fallback)
    passed = aligned_ok and fallback_ok
    return {
        "id": "tables",
        "passed": passed,
        "score": 1.0 if passed else 0.0,
        "detail": {"aligned": aligned, "fallback": fallback},
    }


def _cleanup_case() -> dict[str, Any]:
    pages = []
    for index in range(1, 5):
        pages.append(
            "Journal of Examples\n\n"
            f"The algo-\nrithm continues on page {index}.\n\n"
            "中文  ，  測試\n\n"
            "```\nkeep code\n```\n\n"
            f"Page {index} of 4"
        )
    source = "\n\n<!-- page -->\n\n".join(pages)
    cleaned = clean_ocr_markdown(source)
    removed_headers = source.count("Journal of Examples")
    remaining_headers = cleaned.markdown.count("Journal of Examples")
    remaining_pages = sum(cleaned.markdown.count(f"Page {index} of 4") for index in range(1, 5))
    noise_total = removed_headers + 4
    noise_left = remaining_headers + remaining_pages
    removal_rate = 1.0 if noise_total == 0 else max(0.0, (noise_total - noise_left) / noise_total)
    preserved = (
        "algorithm continues" in cleaned.markdown
        and "中文，測試" in cleaned.markdown
        and "```\nkeep code\n```" in cleaned.markdown
    )
    passed = removal_rate >= 0.99 and preserved
    return {
        "id": "ocr-cleanup",
        "passed": passed,
        "score": round(removal_rate if preserved else 0.0, 4),
        "header_footer_noise_removal_rate": round(removal_rate, 4),
        "removed_chrome_lines": cleaned.removed_chrome_lines,
        "detail": cleaned.markdown,
    }


def score_layout_cleanup() -> dict[str, Any]:
    cases = [_reading_order_case(), _heading_case(), _table_case(), _cleanup_case()]
    scores = {
        "reading_order_accuracy": cases[0]["score"],
        "heading_accuracy": cases[1]["score"],
        "table_preservation": cases[2]["score"],
        "header_footer_noise_removal_rate": cases[3]["score"],
    }
    overall = round(sum(scores.values()) / len(scores), 4)
    return {
        "suite": "layout-cleanup",
        "network": False,
        "models": False,
        "scores": scores,
        "overall": overall,
        "passed": all(case["passed"] for case in cases),
        "cases": [{key: value for key, value in case.items() if key != "detail"} for case in cases],
    }


def render_text(report: dict[str, Any]) -> str:
    lines = [
        "Layout/cleanup regression scorecard",
        f"reading-order accuracy: {report['scores']['reading_order_accuracy']:.2f}",
        f"heading accuracy: {report['scores']['heading_accuracy']:.2f}",
        f"table preservation: {report['scores']['table_preservation']:.2f}",
        f"header/footer noise removal rate: {report['scores']['header_footer_noise_removal_rate']:.2f}",
        f"overall: {report['overall']:.2f}",
        f"passed: {report['passed']}",
    ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score layout reconstruction and OCR cleanup without models or network.")
    parser.add_argument("--json", action="store_true", help="Print the scorecard as JSON")
    parser.add_argument("--output", type=Path, help="Optional path to write the JSON scorecard")
    args = parser.parse_args(argv)
    report = score_layout_cleanup()
    payload = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    if args.json:
        sys.stdout.write(payload)
    else:
        sys.stdout.write(render_text(report))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
