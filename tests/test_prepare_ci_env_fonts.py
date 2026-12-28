"""CI font download pinning and SHA-256 verification."""

from __future__ import annotations

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "prepare-ci-env.sh"
PINNED_COMMIT = "2894aab31764f10f29c421bdfd2340d3b382d384"
PINNED_SHA256 = "a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _run_sourced(body: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    command = f'source "{SCRIPT}"; {body}'
    return subprocess.run(
        ["bash", "-c", command],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class PrepareCiEnvFontTests(unittest.TestCase):
    def test_script_syntax(self):
        result = subprocess.run(["bash", "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_font_url_is_pinned_to_commit_and_hash(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(f'FONT_COMMIT="{PINNED_COMMIT}"', text)
        self.assertIn(f'FONT_SHA256="{PINNED_SHA256}"', text)
        self.assertIn("google/fonts/raw/${FONT_COMMIT}/", text)
        self.assertNotIn("google/fonts/raw/main/", text)
        self.assertEqual(len(PINNED_COMMIT), 40)
        self.assertEqual(len(PINNED_SHA256), 64)

    def test_valid_hash_passes_and_moves_part_into_place(self):
        payload = b"noto-font-fixture"
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / "NotoSansSC-wght.ttf.part"
            dest = Path(tmp) / "NotoSansSC-wght.ttf"
            part.write_bytes(payload)
            result = _run_sourced(
                f'FONT_SHA256="{_sha256(payload)}"; accept_downloaded_font "{part}" "{dest}"'
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue(dest.is_file())
            self.assertEqual(dest.read_bytes(), payload)
            self.assertFalse(part.exists())

    def test_wrong_hash_fails_and_cleans_up_part(self):
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / "NotoSansSC-wght.ttf.part"
            dest = Path(tmp) / "NotoSansSC-wght.ttf"
            part.write_bytes(b"tampered-font")
            result = _run_sourced(
                f'FONT_SHA256="{_sha256(b"expected-font")}"; accept_downloaded_font "{part}" "{dest}"'
            )
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            combined = result.stdout + result.stderr
            self.assertIn("SHA-256 mismatch", combined)
            self.assertIn("removed", combined)
            self.assertFalse(part.exists())
            self.assertFalse(dest.exists())

    def test_cached_font_with_wrong_hash_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            cached = Path(tmp) / "NotoSansSC-wght.ttf"
            cached.write_bytes(b"stale-or-tampered")
            result = _run_sourced(
                f'FONT_SHA256="{_sha256(b"expected-font")}"; verify_font_sha256 "{cached}"'
            )
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("SHA-256 mismatch", result.stdout + result.stderr)
            self.assertTrue(cached.is_file())
