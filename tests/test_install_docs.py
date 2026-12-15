"""Install instructions name only git or a clone while the package is not on PyPI.

The package is not published (owner decision 9 in docs/research/adaptation-plan.md).
An instruction to install ``legal-function-os`` by name finds nothing on PyPI today,
and would install someone else's code if another party registered the name. The
release pull request that precedes the PyPI publication deletes this file together
with the README's "not on PyPI" wording. A release that is not published to PyPI,
as 0.4.0 is not, keeps both, and its release notes are scanned like every other
user-facing file.
"""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
# PyPI treats runs of "-", "_" and "." alike and ignores case (PEP 503), so
# "legal_function_os" and "Legal-Function-OS" name the same project.
PACKAGE = re.compile(r"legal[-_.]+function[-_.]+os", re.IGNORECASE)
INSTALL = re.compile(
    r"\b(?:pip3?|pipx|pipenv|poetry|pdm|conda)\b[^\n]*\b(?:install|add)\b"
    r"|\buv\s+(?:pip\s+install|tool\s+install|add)\b"
    r"|\bpipx\s+run\b|\buvx\b"
)
# Where one command on a line ends and the next begins: at an operator of the shell, at a
# backtick around a command in a sentence, and before the name of an installer.
NEXT_COMMAND = re.compile(r"[;&|`]|\b(?=(?:pip3?|pipx|pipenv|poetry|pdm|conda|uvx?)\b)")
# Commands that install by name, each of which the scan must catch.
BY_NAME = (
    "pip install legal-function-os",
    "pip3 install legal-function-os",
    "python -m pip install legal_function_os",
    "pipx install Legal-Function-OS",
    "pipx run --spec legal-function-os legal-function-os-mcp",
    "uv add legal-function-os",
    "uv pip install legal.function.os",
    "uv tool install legal-function-os",
    "uvx --from legal-function-os[mcp] legal-function-os-mcp",
    "pipenv install legal-function-os",
    "poetry add legal-function-os",
    "pdm add legal-function-os",
    "conda install legal-function-os",
)


def user_facing_files() -> list[Path]:
    """Files that tell people how to install or run the package.

    The ADRs, the research notes and the changelog are records and are not scanned.
    The release notes under ``docs/releases`` are scanned: the maintainer publishes them
    as the text of a release, where people read how to run the package.
    """

    files = [ROOT / name for name in ("README.md", "CONTRIBUTING.md", "SECURITY.md")]
    files += sorted((ROOT / "docs").glob("*.md"))
    files += sorted((ROOT / "docs" / "releases").glob("*.md"))
    files += sorted(path for path in (ROOT / "plugins").rglob("*") if path.is_file())
    files += sorted((ROOT / ".claude-plugin").glob("*.json"))
    files += sorted((ROOT / "src" / "legal_function_os").rglob("*.py"))
    files.append(ROOT / "scripts" / "build_site.py")
    return files


def logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """Each line with its number; a line ending in a backslash continues on the next."""

    pending, start = "", 0
    for number, line in enumerate(text.splitlines(), start=1):
        if not pending:
            start = number
        if line.rstrip().endswith("\\"):
            pending += line.rstrip().rstrip("\\") + " "
            continue
        yield start, pending + line
        pending = ""
    if pending:
        yield start, pending


def json_commands(data: Any) -> Iterator[str]:
    """Each command a JSON config declares, such as an MCP server's, joined with its args.

    In a config file the command and its arguments sit on separate lines, so the line
    scan alone would never see ``uvx`` next to the package it installs.
    """

    if isinstance(data, dict):
        if isinstance(data.get("command"), str):
            args = data.get("args", [])
            yield " ".join([data["command"], *(str(arg) for arg in (args if isinstance(args, list) else [args]))])
        for value in data.values():
            yield from json_commands(value)
    elif isinstance(data, list):
        for value in data:
            yield from json_commands(value)


def install_source(line: str) -> str | None:
    """"git" for a line that installs the package from git, "name" for one by name.

    A line without a git address installs by name, as a whole. A line with one is read
    command by command, so that an install by name beside one from git is found: in the
    release notes a paragraph is one line. The check reads words and no shell: a command
    by name with a git address after it, and none of these marks between them, is still
    read as from git.
    """

    if not (INSTALL.search(line) and PACKAGE.search(line)):
        return None
    commands = NEXT_COMMAND.split(line) if "git+" in line else [line]
    by_name = any(
        INSTALL.search(command) and PACKAGE.search(command) and "git+" not in command
        for command in commands
    )
    return "name" if by_name else "git"


def scan(paths: list[Path], root: Path = ROOT) -> tuple[list[str], int]:
    """The install-by-name lines in ``paths``, and how many lines install from git."""

    offenders, from_git = [], 0
    for path in paths:
        text = path.read_text(encoding="utf-8")
        found = [(f"{number}", line) for number, line in logical_lines(text)]
        if path.suffix == ".json":
            found += [("command", command) for command in json_commands(json.loads(text))]
        for where, line in found:
            source = install_source(line)
            if source == "git":
                from_git += 1
            elif source == "name":
                offenders.append(f"{path.relative_to(root)}:{where}: {line.strip()}")
    return offenders, from_git


class InstallInstructionTests(unittest.TestCase):
    def test_no_install_by_name_while_not_on_pypi(self):
        offenders, from_git = scan(user_facing_files())
        self.assertEqual(offenders, [], "the package is not on PyPI: install it from git or a clone")
        # The scan must see the git commands the README, the docs and the plugin do give.
        self.assertGreaterEqual(from_git, 4)

    def test_readme_says_not_on_pypi(self):
        self.assertIn("not on PyPI", (ROOT / "README.md").read_text(encoding="utf-8"))


class TripwireTests(unittest.TestCase):
    """The scan fires on each way of installing by name, in a doc and in a plugin config."""

    def test_each_install_by_name_is_caught(self):
        for line in BY_NAME:
            with self.subTest(line=line):
                self.assertEqual(install_source(line), "name")
        git = "pip install 'legal-function-os @ git+https://github.com/sebastianfoerste/legal-function-operating-system'"
        self.assertEqual(install_source(git), "git")
        self.assertIsNone(install_source("pip install -e ."))

    def test_the_plugin_config_is_read_as_json(self):
        path = ROOT / "plugins" / "legal-function-os" / ".mcp.json"
        self.assertIn(path, user_facing_files())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([install_source(command) for command in json_commands(data)], ["git"])
        for server in data["mcpServers"].values():
            server["args"] = ["--python", "3.13", "--from", "legal-function-os[mcp]", "legal-function-os-mcp"]
        self.assertEqual([install_source(command) for command in json_commands(data)], ["name"])

    def test_release_notes_are_scanned(self):
        notes = sorted((ROOT / "docs" / "releases").glob("*.md"))
        self.assertTrue(notes, "docs/releases holds no release notes")
        for path in notes:
            with self.subTest(path.name):
                self.assertIn(path, user_facing_files())
        # The command the notes give runs the package from git, and the scan reads it so.
        text = notes[-1].read_text(encoding="utf-8")
        commands = [line for _, line in logical_lines(text) if install_source(line)]
        self.assertTrue(commands, f"{notes[-1].name} gives no command that runs the package")
        self.assertEqual({install_source(line) for line in commands}, {"git"})
        # The same command without its git address installs by name, and is caught there.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            copy = root / "docs" / "releases" / notes[-1].name
            copy.parent.mkdir(parents=True)
            by_name = "uvx --from legal-function-os legal-function-os"
            copy.write_text(text.replace(commands[0], by_name), encoding="utf-8")
            offenders, from_git = scan([copy], root)
        self.assertEqual(len(offenders), 1)
        self.assertTrue(offenders[0].startswith(f"docs/releases/{notes[-1].name}:"), offenders)
        self.assertTrue(offenders[0].endswith(f": {by_name}"), offenders)
        self.assertEqual(from_git, len(commands) - 1)
        # A second command on the line of the first is read by itself, so the git address
        # of the first does not cover an install by name.
        beside = f"{commands[0]} && pip install legal-function-os"
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / notes[-1].name
            copy.write_text(text.replace(commands[0], beside), encoding="utf-8")
            offenders, from_git = scan([copy], Path(tmp))
        self.assertEqual(len(offenders), 1)
        self.assertTrue(offenders[0].endswith(f": {beside}"), offenders)
        self.assertEqual(from_git, len(commands) - 1)

    def test_an_install_by_name_beside_one_from_git_is_caught(self):
        # A line was read as from git as soon as it named a git address anywhere, so a
        # second command on it could install by name unseen.
        address = "git+https://github.com/sebastianfoerste/legal-function-operating-system"
        git = f"uvx --from {address} legal-function-os"
        # After the command from git, the name of each installer begins a command of its own.
        for command in BY_NAME:
            line = f"Run {git}, or later {command}."
            with self.subTest(line=line):
                self.assertEqual(install_source(line), "name")
        # Before a git address, each mark ends the command that installs by name.
        for mark in ("&&", ";", "|", "`"):
            line = f"pip install legal-function-os {mark} the source is at {address}"
            with self.subTest(line=line):
                self.assertEqual(install_source(line), "name")
        # A command from git stays one, whatever stands beside it.
        for line in (
            f"{git} && legal-function-os --version",
            f"Run `{git}`, or `pip install -e .` in a clone.",
            f"uv pip install 'legal-function-os @ {address}'",
            f"pipx run --spec {address} legal-function-os",
        ):
            with self.subTest(line=line):
                self.assertEqual(install_source(line), "git")
        # The known limit: no mark stands between the install by name and the address.
        self.assertEqual(install_source(f"pip install legal-function-os or {address}"), "git")

    def test_the_scan_reports_each_offending_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            readme = root / "README.md"
            readme.write_text("```bash\n" + "\n".join(BY_NAME) + "\n```\n", encoding="utf-8")
            config = root / ".mcp.json"
            server = {"command": "uvx", "args": ["--from", "legal-function-os[mcp]", "legal-function-os-mcp"]}
            config.write_text(json.dumps({"mcpServers": {"legal-function-os": server}}, indent=2), encoding="utf-8")
            offenders, from_git = scan([readme, config], root)
        self.assertEqual(len(offenders), len(BY_NAME) + 1)
        self.assertEqual(offenders[-1], ".mcp.json:command: uvx --from legal-function-os[mcp] legal-function-os-mcp")
        self.assertEqual(from_git, 0)


if __name__ == "__main__":
    unittest.main()
