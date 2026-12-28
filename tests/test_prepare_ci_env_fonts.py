"""CI font download pinning and SHA-256 verification."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "prepare-ci-env.sh"
PINNED_COMMIT = "2894aab31764f10f29c421bdfd2340d3b382d384"
PINNED_SHA256 = "a3041811a78c361b1de50f953c805e0244951c21c5bd412f7232ef0d899af0da"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bash_path(path: Path | str) -> str:
    return Path(path).resolve().as_posix()


def _bash_quote(path: Path | str) -> str:
    return "'" + _bash_path(path).replace("'", "'\\''") + "'"


def _is_wsl_stub(executable: str) -> bool:
    normalized = executable.replace("/", "\\").lower()
    return normalized.endswith(r"\windows\system32\bash.exe") or normalized.endswith(
        r"\windows\syswow64\bash.exe"
    )


def _bash_works(executable: str) -> bool:
    try:
        result = subprocess.run(
            [executable, "-c", "true"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    combined = (result.stdout or b"") + (result.stderr or b"")
    if b"Windows Subsystem for Linux" in combined or b"\x00" in combined:
        return False
    return result.returncode == 0


def resolve_bash() -> str | None:
    """Return a working non-WSL bash, preferring Git Bash on Windows."""
    candidates: list[str] = []
    if sys.platform == "win32":
        for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            root = os.environ.get(env_name)
            if not root:
                continue
            candidates.extend(
                (
                    str(Path(root) / "Git" / "bin" / "bash.exe"),
                    str(Path(root) / "Git" / "usr" / "bin" / "bash.exe"),
                )
            )
        candidates.extend(
            (
                r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe",
            )
        )
    which = shutil.which("bash")
    if which:
        candidates.append(which)

    seen: set[str] = set()
    for candidate in candidates:
        if not candidate:
            continue
        key = os.path.normcase(os.path.abspath(candidate))
        if key in seen:
            continue
        seen.add(key)
        if sys.platform == "win32" and _is_wsl_stub(candidate):
            continue
        if Path(candidate).is_file() and _bash_works(candidate):
            return candidate
    return None


BASH = resolve_bash()


def _run_bash(args: list[str], extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    if not BASH:
        raise unittest.SkipTest("no working bash is available")
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [BASH, *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _run_sourced(body: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    command = f"source {_bash_quote(SCRIPT)}; {body}"
    return _run_bash(["-c", command], extra_env=extra_env)


class PrepareCiEnvFontPinTests(unittest.TestCase):
    def test_font_url_is_pinned_to_commit_and_hash(self):
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(f'FONT_COMMIT="{PINNED_COMMIT}"', text)
        self.assertIn(f'FONT_SHA256="{PINNED_SHA256}"', text)
        self.assertIn("google/fonts/raw/${FONT_COMMIT}/", text)
        self.assertNotIn("google/fonts/raw/main/", text)
        self.assertEqual(len(PINNED_COMMIT), 40)
        self.assertEqual(len(PINNED_SHA256), 64)


@unittest.skipUnless(BASH, "no working bash is available")
class PrepareCiEnvFontBashTests(unittest.TestCase):
    def test_script_syntax(self):
        result = _run_bash(["-n", _bash_path(SCRIPT)])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_valid_hash_passes_and_moves_part_into_place(self):
        payload = b"noto-font-fixture"
        with tempfile.TemporaryDirectory() as tmp:
            part = Path(tmp) / "NotoSansSC-wght.ttf.part"
            dest = Path(tmp) / "NotoSansSC-wght.ttf"
            part.write_bytes(payload)
            result = _run_sourced(
                f'FONT_SHA256="{_sha256(payload)}"; accept_downloaded_font {_bash_quote(part)} {_bash_quote(dest)}'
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
                f'FONT_SHA256="{_sha256(b"expected-font")}"; accept_downloaded_font {_bash_quote(part)} {_bash_quote(dest)}'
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
                f'FONT_SHA256="{_sha256(b"expected-font")}"; verify_font_sha256 {_bash_quote(cached)}'
            )
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("SHA-256 mismatch", result.stdout + result.stderr)
            self.assertTrue(cached.is_file())
