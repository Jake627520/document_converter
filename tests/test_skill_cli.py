"""SKILL.md command examples must match the real CLI."""

from __future__ import annotations

import re
import shlex
import unittest
from pathlib import Path

from typer.testing import CliRunner

from document_converter.cli import app

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "SKILL.md"
COMMAND_RE = re.compile(r"^document-converter\s+(.+)$")
REGISTERED = {"convert", "inspect", "list-engines", "web"}
CONVERT_FLAGS = {
    "--to",
    "--output",
    "-o",
    "--engine",
    "--images",
    "--clean",
    "--strip-page-numbers",
    "--preserve-layout",
    "--parallel",
    "-p",
    "--watch",
    "--watch-interval",
    "--help",
}


def skill_commands() -> list[str]:
    commands = []
    in_block = False
    for line in SKILL.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            in_block = not in_block
            continue
        if not in_block:
            continue
        command = stripped.split("#", 1)[0].strip()
        if command.startswith("document-converter"):
            commands.append(command)
    return commands


class SkillCliAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.runner = CliRunner()
        self.commands = skill_commands()

    def test_skill_lists_cli_examples(self):
        self.assertGreaterEqual(len(self.commands), 8)
        self.assertTrue(any(command.startswith("document-converter convert ") for command in self.commands))

    def test_every_skill_command_uses_a_real_subcommand_and_flags(self):
        for command in self.commands:
            with self.subTest(command=command):
                match = COMMAND_RE.match(command)
                self.assertIsNotNone(match, command)
                tokens = shlex.split(match.group(1))
                self.assertTrue(tokens, command)
                subcommand = tokens[0]
                self.assertIn(subcommand, REGISTERED, command)
                if subcommand != "convert":
                    continue
                index = 1
                while index < len(tokens):
                    token = tokens[index]
                    if token in {"--to", "--output", "-o", "--engine", "--images", "--parallel", "-p", "--watch-interval"}:
                        self.assertLess(index + 1, len(tokens), command)
                        value = tokens[index + 1]
                        self.assertFalse(value.startswith("-"), command)
                        if token == "--to":
                            self.assertIn(value, {"md", "html", "json", "txt"}, command)
                        index += 2
                        continue
                    if token.startswith("-"):
                        self.assertIn(token, CONVERT_FLAGS, command)
                    index += 1
                self.assertNotRegex(command, r"--to\s+\w+\s+\w+")

    def test_documented_convert_help_and_subcommands_exist(self):
        help_result = self.runner.invoke(app, ["--help"])
        self.assertEqual(help_result.exit_code, 0, help_result.output)
        for name in REGISTERED:
            self.assertIn(name, help_result.output)
        convert_help = self.runner.invoke(app, ["convert", "--help"])
        self.assertEqual(convert_help.exit_code, 0, convert_help.output)
        self.assertIn("--to", convert_help.output)
        self.assertIn("Repeat", convert_help.output)
        self.assertIn("--to.", convert_help.output)


if __name__ == "__main__":
    unittest.main()
