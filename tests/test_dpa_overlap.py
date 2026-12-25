"""docs/DPA_OVERLAP.md names this repository's DPA playbook as the playbook is.

The note sets the rows of ``DPA_PLAYBOOK`` beside the rule ids of a separate project,
``dpa-review``. Its "here" columns are compared with the playbook, so a change of a key,
a citation, the required flag or an element fails until the note is updated.

Its "there" columns are a snapshot of the other project at the commit the note names.
That project is not present where these tests run, so nothing here imports or reads it.
The rule ids are held below as a fixed mapping, which keeps the note from changing by
accident; when the other project changes, a person has to compare the two and update
the note, the snapshot marker and this mapping together.

The note maps identifiers and changes no rule. The last test holds the review of the
bundled agreements against the committed example.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from legal_function_os.bundled import bundled_path
from legal_function_os.contract_intelligence import CLAUSE_KEYS, DPA_PLAYBOOK, build_dpa_review

ROOT = Path(__file__).resolve().parents[1]
NOTE = (ROOT / "docs" / "DPA_OVERLAP.md").read_text(encoding="utf-8")
# Prose is wrapped, so a sentence is looked for with every run of white space as one space.
FLAT = " ".join(NOTE.split())

SCHEMA_ID = "legal-function-os.dpa-review.v1"
TABLE_A = ("Row here", "Citation here", "Required", "Elements here", "Checks there", "Note")
TABLE_B = ("Check there", "Citation there", "Reads")
NO_COUNTERPART = "no counterpart"

# The state of the other project that the "there" columns were written from.
THERE_VERSION = "0.1.0"
THERE_COMMIT = "8ec67c1"
THERE_DAY = "2026-12-24"

# Table A: playbook key -> the rule ids of the other project beside it, none for "no
# counterpart". A mapping of identifiers; it does not say that two checks are equivalent.
THERE: dict[str, tuple[str, ...]] = {
    "documented_instructions": ("art28.process_on_documented_instructions",),
    "confidentiality_commitment": ("art28.confidentiality_commitment",),
    "security_measures": ("art28.security_measures_art32",),
    "subprocessor_authorization": ("subprocessor.authorization", "subprocessor.flowdown"),
    "data_subject_rights_assistance": ("art28.assist_data_subject_requests",),
    "breach_and_dpia_assistance": ("art28.assist_security_breach",),
    "deletion_return": ("art28.delete_or_return_on_termination",),
    "audit_rights": ("art28.audit_and_inspection_rights",),
    "unlawful_instruction_notice": (),
}

# Table B: the other project's checks that no row or element of the playbook reads.
THERE_ONLY = (
    "processing.subject_matter",
    "processing.duration",
    "processing.nature_and_purpose",
    "processing.data_types",
    "processing.data_subjects",
    "subprocessor.flowdown",
    "breach.processor_notifies",
    "transfer.<country>",
    "transfer.subprocessor.<name>",
    "transfer.impact_assessment",
    "ccpa.service_provider_terms",
)
# The one rule in both tables: it stands beside the lit. d row for the paragraph it cites,
# and no element of that row is labelled for it.
IN_BOTH_TABLES = {"subprocessor.flowdown"}

RULE_ID = re.compile(r"[a-z0-9_]+(\.[a-z0-9_<>]+)+")
CODE = re.compile(r"`([^`]*)`")
# An installer command, as tests/test_install_docs.py reads one, and the two package names.
INSTALLER = re.compile(
    r"\b(?:pip3?|pipx|pipenv|poetry|pdm|conda)\b[^\n]*\b(?:install|add)\b"
    r"|\buv\s+(?:pip\s+install|tool\s+install|add)\b"
    r"|\bpipx\s+run\b|\buvx\b"
)
PACKAGE_NAME = re.compile(r"legal[-_.]+function[-_.]+os|dpa[-_.]+review", re.IGNORECASE)


def table(header: tuple[str, ...]) -> list[dict[str, str]]:
    """The rows of the note's table with this header, each as column name to cell."""

    lines = NOTE.splitlines()
    head = "| " + " | ".join(header) + " |"
    if head not in lines:
        raise AssertionError(f"docs/DPA_OVERLAP.md has no table with the header {head}")
    start = lines.index(head)
    if set(lines[start + 1]) - set("| -"):
        raise AssertionError(f"docs/DPA_OVERLAP.md: no separator row follows {head}")
    rows: list[dict[str, str]] = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != len(header):
            raise AssertionError(
                f"docs/DPA_OVERLAP.md: expected {len(header)} cells, got {len(cells)}: {line}"
            )
        rows.append(dict(zip(header, cells, strict=True)))
    return rows


def coded(names: tuple[str, ...]) -> str:
    """Identifiers as a table cell lists them: each in backticks, separated by commas."""

    return ", ".join(f"`{name}`" for name in names)


def installs_by_name(line: str) -> bool:
    return bool(INSTALLER.search(line) and PACKAGE_NAME.search(line))


class HereColumnsTest(unittest.TestCase):
    """Table A says of each playbook row what ``DPA_PLAYBOOK`` says."""

    def setUp(self) -> None:
        self.rows = table(TABLE_A)

    def test_rows_are_the_playbook_keys_in_order(self) -> None:
        self.assertEqual([row["Row here"] for row in self.rows], [f"`{key}`" for key in CLAUSE_KEYS])

    def test_each_row_states_the_citation_the_required_flag_and_the_elements(self) -> None:
        self.assertEqual(len(self.rows), len(DPA_PLAYBOOK))
        for row, requirement in zip(self.rows, DPA_PLAYBOOK, strict=True):
            with self.subTest(row=requirement["key"]):
                self.assertEqual(row["Row here"], f"`{requirement['key']}`")
                self.assertEqual(row["Citation here"], requirement["citation"])
                self.assertEqual(row["Required"], "yes" if requirement["required"] else "no")
                self.assertEqual(
                    row["Elements here"],
                    coded(tuple(element["key"] for element in requirement["elements"])),
                )

    def test_note_names_the_output_schema(self) -> None:
        self.assertEqual(build_dpa_review([])["schema"], SCHEMA_ID)
        self.assertIn(f"`{SCHEMA_ID}`", NOTE)


class ThereColumnsTest(unittest.TestCase):
    """The rule ids of the other project are the ones held in this file."""

    def test_table_a_gives_the_held_mapping(self) -> None:
        # A new playbook row fails here until the mapping says what stands beside it.
        self.assertEqual(tuple(THERE), CLAUSE_KEYS)
        rows = table(TABLE_A)
        self.assertEqual(len(rows), len(THERE))
        for row, (key, rules) in zip(rows, THERE.items(), strict=True):
            with self.subTest(row=key):
                self.assertEqual(row["Row here"], f"`{key}`")
                self.assertEqual(row["Checks there"], coded(rules) or NO_COUNTERPART)

    def test_table_b_lists_the_checks_without_a_counterpart(self) -> None:
        self.assertEqual(
            [row["Check there"] for row in table(TABLE_B)], [f"`{rule}`" for rule in THERE_ONLY]
        )
        beside_a_row = {rule for rules in THERE.values() for rule in rules}
        self.assertEqual(beside_a_row & set(THERE_ONLY), IN_BOTH_TABLES)

    def test_every_rule_id_looks_like_a_rule_id(self) -> None:
        in_note = [rule for row in table(TABLE_A) for rule in CODE.findall(row["Checks there"])]
        in_note += [rule for row in table(TABLE_B) for rule in CODE.findall(row["Check there"])]
        held = [rule for rules in THERE.values() for rule in rules] + list(THERE_ONLY)
        self.assertEqual(sorted(in_note), sorted(held))
        for rule in in_note:
            with self.subTest(rule=rule):
                self.assertRegex(rule, rf"\A(?:{RULE_ID.pattern})\Z")
        # The pattern tells a rule id from a playbook key and from a citation.
        for other in ("audit_rights", "GDPR Art. 28(3)(a)", "art28.", ".flowdown", NO_COUNTERPART):
            with self.subTest(other=other):
                self.assertIsNone(RULE_ID.fullmatch(other))


class NoteTextTest(unittest.TestCase):
    """What the note says of itself."""

    def test_note_carries_the_snapshot_marker(self) -> None:
        self.assertIn(
            f"the other project at `dpa-review` {THERE_VERSION}, commit `{THERE_COMMIT}` "
            f"of {THERE_DAY}",
            FLAT,
        )

    def test_note_is_not_a_statement_of_legal_equivalence(self) -> None:
        self.assertIn(
            "It is a mapping of identifiers, not a statement that two checks are legally "
            "equivalent.",
            FLAT,
        )
        self.assertIn("The repository owner reviews the mapping.", FLAT)

    def test_note_installs_neither_package_by_name(self) -> None:
        # Neither package is claimed to be on PyPI. The scan fires on each such command.
        for command in (
            "pip install dpa-review",
            "uv add dpa_review",
            "pipx install legal-function-os",
            "uvx --from legal-function-os[mcp] legal-function-os-mcp",
        ):
            with self.subTest(command=command):
                self.assertTrue(installs_by_name(command))
        self.assertFalse(installs_by_name("the other project at `dpa-review` 0.1.0"))
        self.assertEqual([line for line in NOTE.splitlines() if installs_by_name(line)], [])


class RulesUnchangedTest(unittest.TestCase):
    """The note is documentation: the review of the bundled agreements is as committed."""

    def test_bundled_review_equals_the_committed_example(self) -> None:
        documents = json.loads(bundled_path("dpa_documents.json").read_text(encoding="utf-8"))
        example = json.loads((ROOT / "examples" / "dpa-review.json").read_text(encoding="utf-8"))
        self.assertEqual(build_dpa_review(documents), example)


if __name__ == "__main__":
    unittest.main()
