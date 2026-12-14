#!/usr/bin/env python3
"""Repeatable check for OCR failure recovery: isolation, retries, finite fallback.

Runs the focused offline pytest files that cover Issue #8. Exit code is pytest's.

Usage:
  .venv/bin/python scripts/check_ocr_failure_recovery.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEST_FILES = (
    "tests/test_ocr_failure_recovery.py",
    "tests/test_convert_one_page_recovery.py",
    "tests/test_page_router.py",
    "tests/test_page_merger.py",
)


def main() -> int:
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        *TEST_FILES,
    ]
    completed = subprocess.run(command, cwd=ROOT)
    return completed.returncode


if __name__ == "__main__":
    raise SystemExit(main())
