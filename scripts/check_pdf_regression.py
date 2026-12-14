#!/usr/bin/env python3
"""Check synthetic PDF conversion against pinned regression fixtures.

Regenerates the locked PDFs, verifies SHA-256 pins, converts with the portable
docling-native baseline and with auto (compared against the engine that ran),
and reports Markdown diffs or missing page markers. Exit code is nonzero on
fixture drift, expected-output drift, a text regression, or a missing page.

Usage:
  .venv/bin/python scripts/check_pdf_regression.py
  .venv/bin/python scripts/check_pdf_regression.py --update
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.pdf_regression import (  # noqa: E402
    DEFAULT_FIXTURES_DIR,
    run_regression,
    update_expected_output,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures",
        type=Path,
        default=DEFAULT_FIXTURES_DIR,
        help="Directory containing lock.json and expected Markdown.",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="Rewrite expected Markdown from the current conversion. Never automatic.",
    )
    args = parser.parse_args(argv)
    fixtures = args.fixtures
    if not fixtures.is_absolute():
        fixtures = (Path.cwd() / fixtures).resolve()

    if args.update:
        report = update_expected_output(fixtures)
        for note in report.notes:
            print(note)
        if report.failures:
            print(f"FAILED {len(report.failures)}")
            for item in report.failures:
                print(item)
            return 1
        print(f"UPDATED {len(report.checked_cases)} cases")
        return 0

    report = run_regression(fixtures)
    for note in report.notes:
        print(note)
    if report.failures:
        print(f"FAILED {len(report.failures)}")
        for item in report.failures:
            print(item)
        return 1
    print(f"PASS {len(report.checked_cases)} cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
