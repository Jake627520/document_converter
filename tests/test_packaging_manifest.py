"""Packaging-manifest integrity checks that run without macOS or PyInstaller.

These tests keep every runtime module under ``document_converter/`` visible to
the reviewed macOS profiles, and they keep the 0.3.0 version strings aligned.
"""
from __future__ import annotations

import ast
import importlib.util
import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "scripts/packaging"
PACKAGE = ROOT / "document_converter"
EXPECTED_VERSION = "0.3.0"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, PACKAGING / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)
    return module


profiles = load("profiles")
build_macos = load("build_macos")


def runtime_modules() -> list[str]:
    modules = []
    for path in sorted(PACKAGE.rglob("*.py")):
        modules.append(path.relative_to(PACKAGE).as_posix())
    return modules


def runtime_data_files() -> list[str]:
    files = []
    for path in sorted(PACKAGE.rglob("*")):
        if (
            path.is_file()
            and path.suffix != ".py"
            and path.suffix != ".pyc"
            and "__pycache__" not in path.parts
        ):
            files.append(path.relative_to(PACKAGE).as_posix())
    return files


def source_to_hidden(source: str) -> str:
    if source == "__init__.py":
        return "document_converter"
    if source.endswith("/__init__.py"):
        return "document_converter." + source[: -len("/__init__.py")].replace("/", ".")
    return "document_converter." + source[: -len(".py")].replace("/", ".")


def hidden_to_source(name: str) -> str | None:
    if not name.startswith("document_converter"):
        return None
    if name == "document_converter":
        return "__init__.py"
    relative = name[len("document_converter.") :].replace(".", "/")
    package_init = PACKAGE / relative / "__init__.py"
    module_file = PACKAGE / f"{relative}.py"
    if module_file.is_file():
        return f"{relative}.py"
    if package_init.is_file():
        return f"{relative}/__init__.py"
    return f"{relative}.py"


def accounted_modules(profile) -> set[str]:
    accounted = set(profile.sources)
    for hidden in profile.hidden_imports:
        source = hidden_to_source(hidden)
        if source:
            accounted.add(source)
    accounted.update(profiles.PROFILE_MODULE_ALLOWLIST[profile.name])
    return accounted


class PackagingManifestIntegrityTests(unittest.TestCase):
    def test_every_runtime_module_is_packaged_or_allowlisted(self):
        modules = runtime_modules()
        self.assertTrue(modules)
        self.assertIn("frontmatter.py", modules)
        self.assertIn("obsidian_export.py", modules)
        self.assertIn("mcp_server.py", modules)
        self.assertIn("pdf/layout_reconstructor.py", modules)
        self.assertIn("pdf/ocr_cleanup.py", modules)
        self.assertIn("pdf/page_router.py", modules)
        self.assertIn("conversion_control.py", modules)
        self.assertIn("web_app.py", modules)
        for profile in profiles.PROFILES.values():
            with self.subTest(profile=profile.name):
                allowlist = profiles.PROFILE_MODULE_ALLOWLIST[profile.name]
                accounted = accounted_modules(profile)
                missing = [name for name in modules if name not in accounted]
                self.assertEqual(missing, [], f"{profile.name} omitted runtime modules: {missing}")
                for source, reason in allowlist.items():
                    self.assertTrue(reason.strip(), f"{profile.name} allowlist entry {source} needs a reason")
                    self.assertTrue((PACKAGE / source).is_file(), f"stale allowlist path: {source}")
                    self.assertNotIn(
                        source,
                        profile.sources,
                        f"{profile.name} both freezes and allowlists {source}",
                    )

    def test_profile_sources_and_hiddenimports_exist(self):
        modules = set(runtime_modules())
        for profile in profiles.PROFILES.values():
            with self.subTest(profile=profile.name):
                self.assertTrue(profile.sources)
                self.assertTrue(profile.hidden_imports)
                for source in profile.sources:
                    self.assertIn(source, modules, f"{profile.name} lists missing source {source}")
                    self.assertTrue((PACKAGE / source).is_file())
                for hidden in profile.hidden_imports:
                    source = hidden_to_source(hidden)
                    if source is None:
                        continue
                    self.assertIn(source, modules, f"{profile.name} hiddenimport {hidden} has no module")

    def test_no_unlisted_package_data_files(self):
        self.assertEqual(
            runtime_data_files(),
            [],
            "static or template files under document_converter/ must be added to the packaging datas list",
        )

    def test_version_is_consistent_across_release_files(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(pyproject["project"]["version"], EXPECTED_VERSION)
        import document_converter

        self.assertEqual(document_converter.__version__, EXPECTED_VERSION)
        self.assertEqual(build_macos.RELEASE_VERSION, EXPECTED_VERSION)
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertRegex(changelog, r"(?m)^## \[0\.3\.0\]")
        self.assertIn(EXPECTED_VERSION, changelog)
        for profile in profiles.PROFILES.values():
            spec = build_macos.render_spec(
                profile,
                legal=Path("/tmp/legal"),
                marker=Path("/tmp/marker"),
                inventory=Path("/tmp/FROZEN_INVENTORY.json"),
            )
            ast.parse(spec)
            self.assertIn(f"version={EXPECTED_VERSION!r}", spec)

    def test_profiles_are_complete_without_pyinstaller(self):
        self.assertEqual(set(profiles.PROFILES), {"text", "pdf", "office-ocr"})
        self.assertEqual(set(profiles.PROFILE_MODULE_ALLOWLIST), set(profiles.PROFILES))
        for profile in profiles.PROFILES.values():
            with self.subTest(profile=profile.name):
                self.assertTrue(profile.name)
                self.assertTrue(profile.manifest_profile)
                self.assertTrue(profile.requirements_stem)
                self.assertTrue(profile.bundle_identifier)
                self.assertTrue(profile.candidate_name)
                self.assertTrue(profile.excludes)
                self.assertTrue(profile.forbidden)
                self.assertTrue(profile.sources)
                self.assertTrue(profile.hidden_imports)
                self.assertTrue(profile.candidate_notice.strip())
                self.assertIn("No Developer ID signing or notarization", profile.candidate_notice)
                lock = PACKAGING / f"{profile.requirements_stem}.lock"
                pins = PACKAGING / f"{profile.requirements_stem}.txt"
                self.assertTrue(lock.is_file(), lock)
                self.assertTrue(pins.is_file(), pins)
                self.assertGreater(lock.stat().st_size, 0)
                self.assertGreater(pins.stat().st_size, 0)

    def test_shared_workbench_modules_are_in_every_profile(self):
        required = {
            "web_app.py",
            "frontmatter.py",
            "obsidian_export.py",
            "conversion_control.py",
            "pdf/ocr_cleanup.py",
        }
        lazy_hidden = required - {"web_app.py"}
        for profile in profiles.PROFILES.values():
            with self.subTest(profile=profile.name):
                self.assertTrue(required.issubset(set(profile.sources)))
                hidden = set(profile.hidden_imports)
                for source in lazy_hidden:
                    self.assertIn(source_to_hidden(source), hidden)

    def test_pdf_and_office_ocr_freeze_layout_refinement(self):
        for name in ("pdf", "office-ocr"):
            profile = profiles.PROFILES[name]
            with self.subTest(profile=name):
                self.assertIn("pdf/layout.py", profile.sources)
                self.assertIn("document_converter.pdf.layout", profile.hidden_imports)
                self.assertIn("pdf/page_analyzer.py", profile.sources)
                self.assertIn("engines/orientation.py", profile.sources)

    def test_office_ocr_freezes_quality_and_layout_reconstruction(self):
        office = profiles.OFFICE_OCR
        for source in (
            "pdf/layout_reconstructor.py",
            "pdf/page_router.py",
            "pdf/quality.py",
            "pdf/hybrid_coverage.py",
        ):
            self.assertIn(source, office.sources)
        self.assertIn("document_converter.pdf.layout_reconstructor", office.hidden_imports)
        self.assertIn("document_converter.pdf.quality", office.hidden_imports)


class ChangelogVersionTests(unittest.TestCase):
    def test_changelog_records_workbench_0_3_0_features(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        section = changelog.split("## [0.3.0]", 1)[1].split("## [0.2.0]", 1)[0]
        for needle in (
            "Workbench",
            "--clean-ocr",
            "GET /status/{job_id}",
            "Obsidian",
            "score_layout_cleanup",
            "layout reconstruction",
        ):
            self.assertIn(needle, section)


if __name__ == "__main__":
    unittest.main()
