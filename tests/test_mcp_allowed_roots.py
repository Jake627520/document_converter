"""MCP local-path allowlist, traversal, symlink escape, and UNC rejection."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from document_converter.mcp_server import (
    ENV_ALLOWED_ROOTS,
    inspect_document,
    resolve_local_path,
)


def _can_symlink(directory: Path) -> bool:
    probe = directory / ".symlink-probe"
    target = directory / ".symlink-target"
    target.write_text("ok", encoding="utf-8")
    try:
        probe.symlink_to(target)
    except (OSError, NotImplementedError):
        return False
    probe.unlink()
    target.unlink()
    return True


class McpAllowedRootsTests(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop(ENV_ALLOWED_ROOTS, None)

    def tearDown(self):
        self._env.stop()

    def test_unset_allowlist_keeps_existing_local_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "notes.md"
            source.write_text("# local\n", encoding="utf-8")
            resolved = resolve_local_path(str(source))
            self.assertEqual(resolved, source.resolve())

            outside = Path(tmp) / "outside.md"
            outside.write_text("# outside\n", encoding="utf-8")
            nested = Path(tmp) / "allowed"
            nested.mkdir()
            traversed = nested / ".." / "outside.md"
            self.assertEqual(resolve_local_path(str(traversed)), outside.resolve())

    def test_allowed_path_inside_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "allowed"
            root.mkdir()
            source = root / "notes.md"
            source.write_text("# inside\n", encoding="utf-8")
            os.environ[ENV_ALLOWED_ROOTS] = str(root)
            self.assertEqual(resolve_local_path(str(source)), source.resolve())
            report = inspect_document({"path": str(source)})
            self.assertEqual(Path(report["files"][0]["path"]).resolve(), source.resolve())

    def test_dotdot_traversal_outside_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "allowed"
            root.mkdir()
            secret = Path(tmp) / "secret.md"
            secret.write_text("# secret\n", encoding="utf-8")
            os.environ[ENV_ALLOWED_ROOTS] = str(root)
            traversed = root / ".." / "secret.md"
            with self.assertRaisesRegex(ValueError, "outside the allowed roots"):
                resolve_local_path(str(traversed))

    def test_direct_symlink_outside_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            if not _can_symlink(base):
                self.skipTest("symlinks are not available")
            root = base / "allowed"
            root.mkdir()
            secret = base / "secret.md"
            secret.write_text("# secret\n", encoding="utf-8")
            link = root / "escape.md"
            link.symlink_to(secret)
            os.environ[ENV_ALLOWED_ROOTS] = str(root)
            with self.assertRaisesRegex(ValueError, "outside the allowed roots"):
                resolve_local_path(str(link))

    def test_symlink_inside_scanned_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            if not _can_symlink(base):
                self.skipTest("symlinks are not available")
            root = base / "allowed"
            scanned = root / "docs"
            scanned.mkdir(parents=True)
            (scanned / "ok.md").write_text("# ok\n", encoding="utf-8")
            secret = base / "secret.md"
            secret.write_text("# secret\n", encoding="utf-8")
            (scanned / "escape.md").symlink_to(secret)
            os.environ[ENV_ALLOWED_ROOTS] = str(root)
            with self.assertRaisesRegex(ValueError, "outside the allowed roots"):
                inspect_document({"path": str(scanned)})

    def test_windows_unc_backslash_paths_are_rejected(self):
        for raw in (r"\\server\share\notes.md", r"\\?\UNC\server\share\notes.md"):
            with self.subTest(path=raw):
                with self.assertRaisesRegex(ValueError, "network paths"):
                    resolve_local_path(raw)


try:
    from typer.testing import CliRunner
    from document_converter.cli import app

    HAS_TYPER = True
except ImportError:
    HAS_TYPER = False


@unittest.skipUnless(HAS_TYPER, "typer not installed")
class McpCliAllowlistTests(unittest.TestCase):
    def test_mcp_help_lists_allowed_root(self):
        result = CliRunner(env={"NO_COLOR": "1", "TERM": "dumb"}).invoke(app, ["mcp", "--help"])
        output = result.output or ""
        self.assertEqual(result.exit_code, 0, output)
        self.assertIn("--allowed-root", output)
