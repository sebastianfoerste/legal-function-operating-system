"""The research documents agree with the feature matrix and quote rules by their words.

``docs/research/2026-10-competitive-landscape.md`` states how many products the matrix
holds per ring, how many rows hold no capability data, and lists each product under
"Direct competitors" or "Adjacent products". The matrix,
``docs/research/feature-matrix.csv``, is the record; these tests recompute what the
landscape states from it, so a matrix change that the prose does not follow fails here.
"""

import ast
import contextlib
import csv
import dataclasses
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from legal_function_os import BoardPack, Decision
from legal_function_os import outcome_control_tower as tower
from legal_function_os.bundled import bundled_path
from legal_function_os.cli import PROG
from legal_function_os.cli import main as cli_main
from legal_function_os.policy import PolicyError, default_policy, parse_policy
from legal_function_os.policy_init import run_interview

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "docs" / "research"
NUMBERS = {"three": 3, "twelve": 12}

# The name the landscape uses for each direct matrix row it lists, and the row's product.
DIRECT = {
    "Checkbox": "Checkbox",
    "LawVu": "LawVu",
    "Claude for Legal": "claude-for-legal",
    "Wordsmith": "Wordsmith",
    "Streamline AI": "Streamline AI",
    "Xakia": "Xakia",
    "Tonkean": "Tonkean (LegalWorks)",
    "Bryter": "Bryter",
    "Mitratech": "Mitratech (TAP, TeamConnect)",
    "ServiceNow Legal Service Delivery": "ServiceNow Legal Service Delivery",
    "Sandstone": "Sandstone",
    "DISCO Request": "DISCO Request",
    "Bigle": "Bigle Legal (legal requests module)",
    "Autologyx": "Autologyx",
    "Norton Rose Fulbright front door": (
        "Norton Rose Fulbright Intelligent Legal Front Door (NRF Transform)"
    ),
    "Wolters Kluwer": "Wolters Kluwer ELM (Passport, Legisway, LegalVIEW)",
    "otris": "otris (legal SUITE)",
    "DEPLAW": "DEPLAW (legaldata.tech)",
    "Onit": "Onit",
}
# The same for the adjacent products the landscape names in bold.
ADJACENT = {
    "Flank": "Flank",
    "Josef": "Josef",
    "Eudia": "Eudia",
    "GC AI": "GC AI",
    "Ironclad": "Ironclad",
    "LegalOn": "LegalOn",
    "SpotDraft": "SpotDraft",
    "docassemble": "docassemble",
    "Mike": "Mike",
    "Lavern": "Lavern",
}


def _matrix() -> list[dict[str, str]]:
    with (RESEARCH / "feature-matrix.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _landscape() -> str:
    return (RESEARCH / "2026-10-competitive-landscape.md").read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    """The text under a heading, up to the next heading of any level."""

    match = re.search(rf"^#+ {re.escape(heading)}\n(.*?)(?=^#)", text, re.M | re.S)
    assert match, heading
    return match.group(1)


def _bold(text: str) -> list[str]:
    return [" ".join(span.split()) for span in re.findall(r"\*\*(.+?)\*\*", text, re.S)]


def _no_capability_data(row: dict[str, str]) -> bool:
    capabilities = [key for key in row if re.fullmatch(r"c\d\d_\w+", key)]
    return bool(capabilities) and all(row[key] == "unknown" for key in capabilities)


class LandscapeCountsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = _matrix()
        self.products = " ".join(_section(_landscape(), "Products").split())

    def test_the_ring_counts_are_the_matrix_counts(self) -> None:
        match = re.search(
            r"(\d+) products and projects are in the matrix: (\d+) direct, (\d+) adjacent "
            r"and (\d+) pattern donors\.",
            self.products,
        )
        assert match
        rings = [row["ring"] for row in self.rows]
        self.assertEqual(
            tuple(int(group) for group in match.groups()),
            (len(rings), rings.count("direct"), rings.count("adjacent"), rings.count("pattern")),
        )
        self.assertEqual(set(rings), {"direct", "adjacent", "pattern"})

    def test_the_rows_without_capability_data_are_counted_by_their_evidence(self) -> None:
        match = re.search(
            r"In (\d+) rows every capability cell is `unknown`: (\w+) carry evidence "
            r"`unknown`, and (\w+) hold Claimed product facts only\. So (\d+) rows hold "
            r"capability data\.",
            self.products,
        )
        assert match
        empty = [row for row in self.rows if _no_capability_data(row)]
        unknown = [row["product"] for row in empty if row["evidence"] == "unknown"]
        claimed = [row["product"] for row in empty if row["evidence"] == "Claimed"]
        self.assertEqual(len(unknown) + len(claimed), len(empty))
        self.assertEqual(
            (
                int(match.group(1)),
                NUMBERS[match.group(2)],
                NUMBERS[match.group(3)],
                int(match.group(4)),
            ),
            (len(empty), len(unknown), len(claimed), len(self.rows) - len(empty)),
        )
        # The paragraph names the three rows with evidence unknown, and why.
        self.assertEqual(
            sorted(unknown), ["Brightflag", "GitHub pull request reviews", "HighQ (Thomson Reuters)"]
        )
        self.assertIn("Brightflag and HighQ were not found in any search", self.products)
        self.assertIn("GitHub pull request reviews was not researched", self.products)


class LandscapeRingsTest(unittest.TestCase):
    def setUp(self) -> None:
        text = _landscape()
        self.ring = {row["product"]: row["ring"] for row in _matrix()}
        self.direct = _section(text, "Direct competitors")
        self.adjacent = _section(text, "Adjacent products")

    def test_each_direct_competitor_is_a_direct_row(self) -> None:
        spans = _bold(self.direct)
        for name, product in DIRECT.items():
            with self.subTest(name):
                self.assertEqual(self.ring[product], "direct")
                self.assertTrue(any(name in span for span in spans))

    def test_every_direct_row_is_listed_or_has_no_data(self) -> None:
        # Brightflag is direct, but no search found it; the Products paragraph says so.
        direct = {product for product, ring in self.ring.items() if ring == "direct"}
        self.assertEqual(direct - set(DIRECT.values()), {"Brightflag"})

    def test_each_adjacent_product_is_an_adjacent_row_and_not_listed_as_direct(self) -> None:
        spans = _bold(self.adjacent)
        for name, product in ADJACENT.items():
            with self.subTest(name):
                self.assertEqual(self.ring[product], "adjacent")
                self.assertTrue(any(name in span for span in spans))
                self.assertIsNone(re.search(rf"\b{re.escape(name)}\b", self.direct))


class ResearchRulesTest(unittest.TestCase):
    def test_rules_are_quoted_by_their_words_not_a_number(self) -> None:
        # The research once cited "Rule 4" and "rule 5", which no rule list in this
        # repository numbers that way. A rule is quoted in its own words instead.
        for path in sorted(RESEARCH.glob("*.md")):
            with self.subTest(path.name):
                text = path.read_text(encoding="utf-8")
                self.assertIsNone(re.search(r"\b[Rr]ules? \d", text))


# How a changelog entry points to another place of the changelog by its position. The six
# parts of the pattern, in its order:
#   1 "at the top of this section", "the bottom of the subsection", "the top of this list".
#   2 "the entry above", "the entries just below", "the entry further down". What follows
#     can be what the entry is above or below, as in "its entry below 320 px of width" or
#     "the entry above the break": that is a place on a page and no pointer.
#   3 "the above entry", "the previous entry", "the next entry but one".
#   4 "the first entry of this section", "the last entry under Fixed".
#   5 "below this entry", "above that one", "recorded below in this section".
#   6 "above" or "below" where it ends a phrase, as in "(see the entry on drafts above)" or
#     "the fix for drafts below,". A mark, a dash between spaces or the end of the line
#     ends a phrase. "Above" or "below" followed by what it is above or below ("the status
#     above that line") is no pointer, and neither is "or above" for a value.
BY_POSITION = re.compile(
    r"\b(?:top|bottom) of (?:this \w+|the (?:section|subsection|release|changelog))\b"
    r"|\bentr(?:y|ies) (?:(?:directly |just |right )?(?:above|below)|further (?:up|down))\b"
    r"(?! (?:(?:the|an?)\b|\d))"
    r"|\b(?:above|below|previous|next|preceding|following) entr(?:y|ies)\b"
    r"|\b(?:first|last) entr(?:y|ies) (?:(?:of|in) this \w+|under (?-i:[A-Z]))"
    r"|\b(?:above|below) (?:(?:this|that) (?:entry|one)|in this \w+)\b"
    r"|(?<!\bor )\b(?:above|below)(?=\s*(?:[,.;:)(!?\u2013\u2014]|-\s|$))",
    re.I,
)
# An entry is named by its opening words in straight double quotes, after "entry" or
# "entries" and, if the sentence wants one, "named", "called" or "titled". Several names can
# follow each other with a comma, "and" or "or". The first test below looks up each name.
NAMED = re.compile(
    r'\bentr(?:y|ies),? (?:(?:named|called|titled) )?("[^"]+"(?:,? (?:(?:and|or) )?"[^"]+")*)',
    re.I,
)
# A name in other quotes, or written as code, is not looked up, so it is not accepted.
IN_OTHER_QUOTES = re.compile(
    r"\bentr(?:y|ies),? (?:(?:named|called|titled) )?['‘’“”`]", re.I
)


def _named_entries(text: str) -> list[str]:
    """The opening words by which the text names changelog entries."""

    return [name for names in NAMED.findall(text) for name in re.findall(r'"([^"]+)"', names)]


def _names_without_one_entry(changelog: str) -> tuple[int, list[str]]:
    """How many names the changelog gives, and those that open no entry or more than one.

    A name is looked up among the entries of its own release. One that opens no entry
    there is looked up among the entries of the older releases, which stand below it.
    """

    releases = re.split(r"^## ", changelog, flags=re.M)[1:]
    entries = [re.findall(r"^- (.+)$", release, re.M) for release in releases]
    names, unmatched = 0, []
    for index, release in enumerate(releases):
        older = [entry for found in entries[index + 1 :] for entry in found]
        for name in _named_entries(release):
            names += 1
            own = sum(entry.startswith(name) for entry in entries[index])
            if (own or sum(entry.startswith(name) for entry in older)) != 1:
                unmatched.append(name)
    return names, unmatched


def _own_words(line: str) -> str:
    """A line of the changelog without what it quotes: code and text in double quotes."""

    return re.sub(r'"[^"]*"', '""', re.sub(r"`[^`]*`", "``", line))


def _unnamed_pointers(line: str) -> list[str]:
    """Where the line's own words point by position, or name an entry in other quotes."""

    words = _own_words(line)
    return [
        found.group(0)
        for pattern in (BY_POSITION, IN_OTHER_QUOTES)
        for found in pattern.finditer(words)
    ]


class ChangelogPointersTest(unittest.TestCase):
    def test_a_changelog_entry_that_names_another_names_one_that_exists(self) -> None:
        # New entries go on top of each subsection, so "the entry at the top of this
        # section", "above" and "below" come to mean another entry, or none. An entry is
        # named by its opening words instead: `the entry "..."`. Every such name has to be
        # the opening of exactly one entry of the same release, so a reworded entry fails
        # here until the sentences that name it follow. A name that opens no entry of its
        # own release is looked up in the older releases, as the test after the next one
        # says. The names of a list are looked up one by one, also after "entries" and
        # after "named", "called" or "titled". The next test refuses the pointers this one
        # cannot look up.
        for text, names in (
            ('(see the entry "Pilot: one")', ["Pilot: one"]),
            ('The matter list has its own entry, "Pilot: one". Tests:', ["Pilot: one"]),
            ('(the entries "Pilot: one" and "Pilot: two")', ["Pilot: one", "Pilot: two"]),
            (
                '(the Entries, "Pilot: one", "Pilot: two", or "Pilot: three")',
                ["Pilot: one", "Pilot: two", "Pilot: three"],
            ),
            ('(the entry named "Pilot: one")', ["Pilot: one"]),
            ('(the entry called "Pilot: one")', ["Pilot: one"]),
            ('(the entries titled "Pilot: one" or "Pilot: two")', ["Pilot: one", "Pilot: two"]),
            # What an entry said is quoted, and names no entry.
            ('The entry on drafts said "(the entry at the top of this section)".', []),
            ('It is shown as "In review", in the entry and in the status "Approved".', []),
        ):
            with self.subTest(text):
                self.assertEqual(_named_entries(text), names)
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        named, unmatched = _names_without_one_entry(text)
        self.assertEqual(unmatched, [], "each of these names has to open exactly one entry")
        self.assertTrue(named, "no entry is named anywhere in the changelog")

    def test_no_changelog_entry_points_to_another_by_its_position(self) -> None:
        # The test above looks up a name written as `entry "..."`. A pointer by position
        # and a name in other quotes passed it unseen, and the first is the defect the rule
        # was made for. Both are refused here, in every line of the changelog. What a line
        # quotes, in double quotes or as code, is not its own wording: the entry that
        # records the correction quotes the old pointers. The check reads words and does
        # not understand a sentence, so it errs both ways. A pointer worded in yet another
        # way is not found, for example "the entry above the one on drafts", which reads
        # like a place on a page, or "two entries further on". And a sentence that points
        # to no entry is refused where it ends a phrase with "above" or "below" or speaks
        # of "the top of this changelog": it has to be reworded. Every alternative of the
        # patterns, each word and each mark, is held by an example below, so that none can
        # be taken out unseen.
        for pointer, found in (
            # 1
            ("names it (the entry at the top of this section).", "top of this section"),
            ("(the entry at the top of this list)", "top of this list"),
            ("(the entry at the bottom of the section)", "bottom of the section"),
            ("(the entry at the top of the subsection)", "top of the subsection"),
            ("The fix at the top of the release says why.", "top of the release"),
            ("(the entry at the top of the changelog)", "top of the changelog"),
            # 2
            ("The entry above says why.", "entry above"),
            ("The entries below say why.", "entries below"),
            ("(the entry directly below this)", "entry directly below"),
            ("The entry just above says why.", "entry just above"),
            ("The entry right below says why.", "entry right below"),
            ("(the entry further down in the list)", "entry further down"),
            ("The entry further up says why.", "entry further up"),
            ("The entry above then said the opposite.", "entry above"),
            ("The entry below answers it.", "entry below"),
            # 3
            ("(see the above entry for the reason)", "above entry"),
            ("The below entries say why.", "below entries"),
            ("(the previous entry has the reason)", "previous entry"),
            ("(the next entry but one)", "next entry"),
            ("The preceding entry says why.", "preceding entry"),
            ("The following entries say why.", "following entries"),
            # 4
            ("(the first entry of this section)", "first entry of this section"),
            ("(the last entries in this release)", "last entries in this release"),
            ("(the last entry under Fixed)", "last entry under F"),
            # 5
            ("This is undone by the change recorded below this entry.", "below this entry"),
            ("The correction above that one says why.", "above that one"),
            ("(the fix for drafts recorded below in this section)", "below in this section"),
            # 6
            ("Since the fix for unsubmitted drafts below, the ledger left out a matter.", "below"),
            ("The reason is given above.", "above"),
            ("It is the fix for drafts below; the ledger follows it.", "below"),
            ("The corrections are recorded below: the word filter and four more.", "below"),
            ("keeps the assessment it had (see the entry on the pilot's records above).", "above"),
            ("which lists the five corrections below (the word filter and four more)", "below"),
            ("How could the fix for drafts above! It names the matter.", "above"),
            ("Is it the fix for drafts below? It names the matter.", "below"),
            ("(the entry on drafts above \u2013 it names the matter)", "above"),
            ("(the entry on drafts above \u2014 it names the matter)", "above"),
            ("(the entry on drafts above - it names the matter)", "above"),
            ("The reason is with the fix for drafts below", "below"),
            ("(see above and below)", "below"),
            ("Below, the fix for drafts says why.", "Below"),
            # A name that the test above does not look up.
            ("(see the entry 'Pilot: a matter legal never received')", "entry '"),
            ("(see the entry ‘Pilot: a matter legal never received’)", "entry ‘"),
            ("(see the entries ’Pilot: a matter legal never received’)", "entries ’"),
            ("(see the entry, “Pilot: a matter legal never received”)", "entry, “"),
            ("(see the entry ”Pilot: a matter legal never received”)", "entry ”"),
            ("(the entry `Pilot: no such entry anywhere`)", "entry `"),
            ("Entry 'Pilot: no such entry anywhere' says why.", "Entry '"),
            ("(the entry named 'Pilot: no such entry anywhere')", "entry named '"),
            ("(the entry called 'Pilot: no such entry anywhere')", "entry called '"),
            ("(the entry titled `Pilot: no such entry anywhere`)", "entry titled `"),
        ):
            with self.subTest(pointer):
                self.assertEqual(_unnamed_pointers(pointer), [found])
        for ordinary in (
            '(see the entry "Pilot: a matter legal received is no longer left out")',
            '(the entries named "Pilot: one" and "Pilot: two")',
            'The entry on drafts said "(the entry at the top of this section)".',
            'That pointer and two others, which said "below" and "above", now name the entry.',
            "The test refuses `the entry above` and `(see the entry 'Pilot: no such entry')`.",
            "Entries were then added above the one it meant, so it pointed to another entry.",
            "a question can depend only on an answer given above it, which is checked",
            'The status above that line still read "Ready for you".',
            "the room showed the sentence and, right below it, the button",
            '`init` writes "Value in band or above." for the high risk sentences.',
            "A dispute value of EUR 250,000 or above.",
            "The audit entry's time and the `closed` entry, if one is missing",
            # A place on a page: what the entry is above or below follows.
            "The pill may wrap inside its entry below 320 px of width.",
            "A list entry below the selected one keeps its place.",
            "The timeline shows the entry above the break in grey.",
            "Each audit entry above the first unreadable one is still verified.",
            "A list entry just above a closed one keeps its place.",
            "The room scrolls to the entry below an open form.",
            # Not the changelog's own parts, and no heading of it.
            "The newest matter stands at the top of the list.",
            "The last entry under review keeps its place in the list.",
            "The first entry of the list is opened when the page loads.",
            "the wording above-mentioned in the runbook",
        ):
            with self.subTest(ordinary):
                self.assertEqual(_unnamed_pointers(ordinary), [])
        lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, 1):
            with self.subTest(line=number):
                self.assertEqual(
                    _unnamed_pointers(line),
                    [],
                    'name the entry by its opening words instead: the entry "..."; a sentence '
                    "that points to no entry and speaks of a place on a page has to be reworded",
                )

    def test_an_entry_names_one_of_its_own_release_or_of_an_older_one(self) -> None:
        # Release 0.4.0 took over every entry that stood under "Unreleased". An entry
        # written after it stands under another heading than the entry it corrects. The
        # lookup read one release at a time, so it found no entry for such a name, and an
        # entry under "Unreleased" could not name an entry of a release in the form
        # `the entry "..."`. A name that opens no entry of its own release is therefore
        # looked up in the older releases, whose entries no longer change, and has to open
        # exactly one entry there. An entry cannot name one of a later release. Where a
        # name opens an entry of its own release, that release alone decides, as before.
        changelog = (
            "## [Unreleased]\n\n### Fixed\n\n{unreleased}\n\n"
            "## [2.0.0] - 2026-02-02\n\n### Added\n\n"
            "- Pilot: one thing.\n- Pilot: two things.\n- Board pack: a new thing.{newer}\n\n"
            "## [1.0.0] - 2026-01-01\n\n- Board pack: an old thing.{older}\n- RaaS: a desk.\n"
        )
        for unreleased, newer, older, unmatched in (
            # An entry of the release below is named, and so is one two headings down.
            ('- Pilot: three. It corrects the entry "Pilot: one".', "", "", []),
            ('- Pilot: three. It follows the entry "RaaS: a desk".', "", "", []),
            ("- Pilot: three.", ' See the entry "Pilot: two".', ' See the entry "RaaS".', []),
            # The own release decides where the name opens an entry of it, one or two.
            ("- Pilot: three.", ' It replaces the entry "Board pack".', "", []),
            ('- Board pack: newest. See the entry "Board pack".', "", "", []),
            ("- Pilot: three.", ' See the entry "Pilot".', "", ["Pilot"]),
            # No entry, two entries of the older releases, and an entry of a later release.
            ('- Pilot: three. It corrects the entry "Pilot: four".', "", "", ["Pilot: four"]),
            ('- A fix. It corrects the entries "Pilot" and "RaaS".', "", "", ["Pilot"]),
            ('- A fix. It corrects the entry "Board pack".', "", "", ["Board pack"]),
            ("- Pilot: three.", "", ' See the entry "Pilot: one".', ["Pilot: one"]),
            ("- Pilot: three.", ' See the entry "Pilot: three".', "", ["Pilot: three"]),
        ):
            text = changelog.format(unreleased=unreleased, newer=newer, older=older)
            with self.subTest(text):
                names, found = _names_without_one_entry(text)
                self.assertEqual(found, unmatched)
                self.assertEqual(names, len(_named_entries(text)))
        # The same in this changelog: an entry under "Unreleased" names an entry of the
        # newest release by the words that entry opens with, and a name that opens no
        # entry is still found.
        text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        named, _ = _names_without_one_entry(text)
        [top, rest] = text.split("\n## [Unreleased]\n", 1)
        released = re.findall(r"^- (.+)$", rest.split("\n## [", 1)[1], re.M)
        # The first words of a released entry that open no other and quote nothing.
        opening = next(
            words
            for words in (" ".join(entry.split()[:6]) for entry in released)
            if '"' not in words and sum(entry.startswith(words) for entry in released) == 1
        )
        for name, unmatched in ((opening, []), ("No entry opens so", ["No entry opens so"])):
            later = f'### Fixed\n\n- A later correction. It builds on the entry "{name}".\n'
            with self.subTest(name):
                self.assertEqual(
                    _names_without_one_entry(f"{top}\n## [Unreleased]\n\n{later}{rest}"),
                    (named + 1, unmatched),
                )


def _changelog_section(version: str) -> str:
    """The changelog's section of a named version: what stands under ``## [version]``.

    The entries these tests pin stood under "Unreleased" until release 0.4.0 or 0.5.0 was
    prepared. They are part of that release now, so each test names the section it reads.
    """

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    [_, section] = changelog.split(f"\n## [{version}]", 1)
    return section.split("\n", 1)[1].split("\n## [", 1)[0]


def _fixed_entries(opening: str) -> list[str]:
    """The entries of release 0.4.0 under Fixed that begin with ``opening``, in their order."""

    release = _changelog_section("0.4.0")
    fixed = release.split("### Fixed", 1)[1].split("\n### ", 1)[0]
    return [line for line in fixed.strip().splitlines() if line.startswith(opening)]


FOLLOW_UPS = "Follow-ups after the owner decisions (2026-11-19)"
OWNER_CHOICES = "Owner choices after the plan was finished (2026-11-20)"


def _closing_sections() -> tuple[str, str]:
    """The plan's last two sections: the follow-ups, then the owner's later choices."""

    text = (RESEARCH / "adaptation-plan.md").read_text(encoding="utf-8")
    follow_ups, choices = text.split(f"\n## {FOLLOW_UPS}\n", 1)[1].split(
        f"\n## {OWNER_CHOICES}\n", 1
    )
    return follow_ups, choices


class FollowUpsTest(unittest.TestCase):
    def test_the_plan_ends_with_the_follow_ups_and_then_the_owner_choices(self) -> None:
        text = (RESEARCH / "adaptation-plan.md").read_text(encoding="utf-8")
        headings = re.findall(r"^## (.+)$", text, re.M)
        self.assertEqual(headings[-2:], [FOLLOW_UPS, OWNER_CHOICES])

    def test_the_follow_ups_leave_built_items_to_their_specs(self) -> None:
        follow_ups, _ = _closing_sections()
        self.assertEqual(re.findall(r"^(\d+)\. ", follow_ups, re.M), ["1", "2", "3", "4", "5"])
        # F3, F9a and F10 record their own follow-ups in their specs and ADRs.
        for name in ("F3", "F9a", "F10", "ADR 0010", "ADR 0011", "ADR 0012"):
            self.assertNotIn(name, follow_ups)


# What each of the four items has to say, by its number: the outcome in bold first, then
# these words in the item's own text.
CHOICES = {
    "1": (
        "**Triage defaults: confirmed as built.**",
        "a snooze counts as legal's first response",
        "a snooze lasts at most 30 days",
        "a duplicate needs a reason",
        "](../adr/0010-triage-verbs.md)",
    ),
    "2": (
        "**A withdrawn matter is reported `rejected` in the shared contract.**",
        "`approved` only when the requester accepted the delivery of the approved package",
        "`rejected` when it was withdrawn, whatever state it had reached",
        # What a withdrawal does to the stored assessment, and of which version. An earlier
        # version keeps the assessment it had, so the sentence is not said of the matter
        # (supervised-agent/tests/test_pilot_contract_closings.py pins the behaviour).
        "A withdrawal also records a rejected review decision on the assessment stored in "
        "the current matter version",
        "so the version a withdrawal closes keeps no approved or exportable assessment",
        "Earlier versions are history and are not rewritten, as recorded on 2026-11-23",
        "The schema is unchanged and no value is added",
        "](../adr/0010-triage-verbs.md)",
    ),
    "3": (
        "**No German requester labels.**",
        "No German stage label is added in the pilot or in the core",
        "](../adr/0011-requester-vocabulary.md)",
    ),
    "4": (
        "**`supervised-agent/mcp.json`: removed.**",
        # What holds on any machine. Whether the client also read the server's first line
        # depends on output buffering, so the plan does not say it did.
        "that started the command got no answer to `initialize`",
        "the agent ships no MCP client configuration",
        # What the guard against a returning file looks at, and since when: an ignored file
        # does not fail it and a tracked one does, where it was the other way round.
        "The guard is about what the agent ships (corrected on 2026-11-23: it had failed on a "
        "developer's own ignored file and passed for a file under `node_modules`, which git "
        "would add).",
        "In a git checkout it asks git for the files it tracks or would add under the agent, "
        "so a file git ignores, such as a developer's own `.vscode/mcp.json`, does not fail it "
        "and a tracked file does, wherever it is.",
        # When the walk answers instead, the refusal of git's ownership check included, and
        # that the guard then says so and does not fail for that alone.
        "Where git cannot say (no checkout, no git, a command that fails, as it does when "
        "git's ownership check refuses a checkout that belongs to another user, or a command "
        "that lists nothing), it walks every directory except the ones a tool fills on the "
        "machine",
        "The walk does not find the same files: it also finds a file git ignores, and it "
        "misses a tracked file inside one of those directories.",
        "So the search reports which of the two answered, and a guard that finds a file says "
        "so in its failure message (recorded on 2026-11-23).",
        "A walk that finds no such file passes, because a copy of the agent without git is a "
        "legitimate place to run the suite.",
    ),
}
# Decision 9 of ADR 0010, the shared contract, as amended on 2026-11-20: each sentence that
# carries a decision. The two sentences that only point to files are not pinned.
DECISION_9 = (
    "`declined` and `duplicate` map to `rejected`, which v1 already allows.",
    "`rejected` takes precedence over `blocked`: a declined matter that a charter exclusion "
    "held is no longer pending, so it is reported `rejected`.",
    "Amended on 2026-11-20. A `closed` matter is reported by how it closed, not by its state.",
    "Only a matter whose approved package the requester accepted "
    "(`delivered_locally_and_accepted`) is `approved`.",
    "A withdrawn matter (`withdrawn_without_delivery`) is `rejected`, whatever state it had "
    "reached, because a withdrawal cancels every sign-off and approval on it.",
    "It invalidates the specialist sign-offs and final approvals in the decision record.",
    # The assessment of the current version: an earlier version is not rewritten.
    "In the same step it records a rejected review decision on the assessment stored in the "
    "current matter version, with the actor and the reason they typed, so that assessment is "
    "no longer approved or exportable and the pilot's own export gate fails its check of it.",
    "It does this for every withdrawal, whatever the assessment said before.",
    "A delivery package prepared before the withdrawal stays in the store and in the export "
    "folder, but the review room and the package route no longer open it.",
    "A store in which a matter was withdrawn before this was built keeps the assessment as "
    "the approval left it. The contract takes neither its state nor its note from that "
    "assessment, so such a matter is reported `rejected` as well.",
    "A closed matter with no recorded outcome is `rejected` too, so nothing is reported "
    "approved unless its delivery was accepted.",
    "As for a decline, `rejected` takes precedence over `blocked`.",
    "The review note of a withdrawn matter is the withdrawal reason and the actor recorded "
    "for it, not the note of an approval that no longer stands.",
    "`export_allowed` was already false for every closed matter.",
    "In the pilot, `rejected` now means that a person closed the matter without delivery and "
    "no approval stands. It does not say that a reviewer rejected a draft.",
    "The schema is unchanged and no value is added.",
    "`parent_bridge.contract_review_state` decides this in one place.",
    # What the contract check can tell from the source text, and no more than that.
    "`scripts/check_shared_contracts.py` reads the module's source text and runs none of it. "
    "It fails if the state table has a `closed` entry, if a closing-outcome entry is missing "
    "or changed, or if the function does not begin with the closed branch that returns "
    '`CLOSED_OUTCOME_REVIEW_STATE.get(closed_outcome or "", "rejected")`.',
)
# The one paragraph in each record that starts with "Confirmed:", in full.
CONFIRMED = {
    "0010-triage-verbs.md": (
        "Confirmed: 2026-11-20, the owner confirmed the three revisable defaults. A snooze "
        "counts as legal's first response, a snooze lasts at most 30 days, and a duplicate "
        "needs a reason. Nothing in the code changed."
    ),
    "0011-requester-vocabulary.md": (
        "Confirmed: 2026-11-20, the owner confirmed that no German requester labels are added "
        "(Decision 3 and 4). Nothing in the code changed, and both owner questions above stay "
        "open."
    ),
}
# The note of 2026-11-23 in ADR 0011, on a matter that stays ready for delivery after its
# delivery ended: each sentence that says what the requester is shown, why, how the earlier
# status comes back and what the matter list and the view carry. The agent's suite pins the
# behaviour (test_pilot_intake_ux.py and test_pilot_package_standing.py); these pin the
# record of it, in the order of the note.
ENDED_DELIVERY_NOTE = (
    "Note (2026-11-23): one state now shows another of the six stages in one case.",
    "A matter can stay `ready_for_delivery` after its delivery ended.",
    "A comment written, resolved or reopened after the package was prepared does that, in "
    "other words any change to the state of a comment, and so does another final approver "
    "assigned in place of the one who approved.",
    # The stage, the explanation and the next step.
    'Such a matter is now shown as `in_review` (In review), with the explanation "The '
    "package prepared earlier is no longer approved, because the matter changed after it was "
    'prepared. Legal has to review the matter again before a package is ready for you." and '
    'the next step "No action needed from you.".',
    "An open question to the requester still replaces that next step, as it does in every "
    "stage but `closed`.",
    "A `ready_for_delivery` matter whose delivery stands is `ready`, as before, and every "
    "other state shows the stage Decision 5 lists, except `approved` in the one case the note "
    "of 2026-11-24 below adds.",
    # Why that stage: what the state machine leaves open.
    # Corrected on 2026-12-07, when `reopen_review` was added (ADR 0014).
    "The state machine has three transitions from `ready_for_delivery` (corrected on "
    "2026-12-07; ADR 0014 says what stood here).",
    "`accept_delivery` is the requester's, and its evidence `delivery_manifest_current` fails.",
    "The other two are `request_revision` and, since 2026-12-07, `reopen_review`, for the "
    "matter owner, a specialist reviewer or the final approver.",
    "They lead to `revision_requested` and to `review`, which are `in_review` already.",
    "`approve` and `prepare_delivery` are not open from `ready_for_delivery`.",
    "`approved` would say that the review is approved and a package is being prepared, and "
    "neither is true.",
    "no stage is added, renamed or moved, and no pilot state is added either.",
    # The status follows the delivery, and the one way back. These sentences were corrected
    # on 2026-11-30: until then a comment put back into the state it had was a way back too.
    "`requester_status` receives it as `delivery_stands` and does not work it out again.",
    "If the earlier approver is assigned again, the delivery that ended with the other "
    "approver stands again and the stage is `ready` again.",
    "A change to a comment has no way back (corrected on 2026-11-30; the note of that day on "
    "an approval that ended says what stood here).",
    "A comment written, resolved or reopened after the package was prepared cannot be taken "
    "back, so after one a package is offered only after a revision request, a reopened review "
    "or a new version, a review and a new approval (corrected on 2026-12-07; ADR 0014 says "
    "what stood here).",
    # What the matter list shows a requester, and every other role.
    "For a requester, each entry of `GET /pilot/api/matters` now also carries "
    "`requester_status_label`, the label of the status in their view of that matter, and the "
    "room shows it in the entry's pill.",
    "One function in the service (`PilotService._requester_status`) puts the facts together "
    "for the view and for the list, so the two cannot differ.",
    'This holds in every state: a withdrawn matter reads "Closed: withdrawn without delivery" '
    "in the requester's list, where it read `closed`.",
    "The key `state` stays in the entry, every other role's list is unchanged, and their "
    "page shows the pilot state as before.",
    # What the requester's view lists as delivered.
    "It now lists only the manifest of the package that may be opened now, which is the one "
    "`PilotService._standing_package` returns, and nothing otherwise.",
    "A reviewer's view keeps every stored manifest under `manifests`.",
    "**Unchanged.** The stored state, the state machine, the export gate and "
    "`legal-workflow-controls.v1`. No manifest is deleted or rewritten.",
)
# The note of 2026-11-30 in the same record, on a matter whose stored rows cannot be read:
# what its requester's matter list shows, that "Cannot be read" is no stage, why the list
# keeps the other matters, what still stops the list and what is unchanged. The owner
# decided it on 2026-11-25. In the order of the note.
UNREADABLE_MATTER_NOTE = (
    "Note (2026-11-30): what a requester's matter list shows for a matter that cannot be "
    "read.",
    "The owner decided it on 2026-11-25.",
    "It replaces the rule recorded on 2026-11-24, that such a matter stops its requester's "
    "whole list.",
    "The status of a matter is built from its stored rows: the current version, the comments, "
    "the manifests and, where the export gate is asked, the proposed changes and the records "
    "of the actors who decided.",
    "If the application cannot read one of them, or the row of the current version is "
    "missing, no status can be built for the matter.",
    "Its own view then answers with an error that names the matter and repeats nothing of the "
    "stored text.",
    # What the list shows.
    "The list answers and keeps the matter.",
    "The entry of that matter has no `requester_status_label`.",
    "It carries `requester_status_error` instead, the message the matter's own view answers "
    "with.",
    'The review room shows "Cannot be read" in the pill of that entry, and the error of the '
    "view when the entry is opened.",
    "Every other entry keeps its label, and every other matter opens as before.",
    # Not a stage.
    '**"Cannot be read" is not a stage.** The six stages stand and none is added.',
    "The words say something about the store and nothing about the request: where the matter "
    "is with legal cannot be told from rows that cannot be read, so no stage is shown for it.",
    "The pill never shows the pilot state in its place.",
    # Why the list keeps the other matters.
    "The fault is one matter's.",
    "While the list stopped, the room showed the requester no entry, so they could open none "
    "of their matters from the page, the readable ones included, although each of those "
    "answered on its own route.",
    "Keeping the list does not hide the fault: the matter is listed, no label is made up for "
    "it, and the error is in its entry.",
    # What still stops the list.
    "A fault that is not one matter's: an unknown actor, the record of the actor who asks "
    "when it cannot be read, and every other kind of error.",
    'The room then shows "The matter list could not be loaded." with the server\'s message.',
    # Unchanged.
    "`state` stays in every entry, a reviewer's list is unchanged byte for byte, and listing "
    "writes nothing.",
    "No stage, no state and no contract value is added.",
    "A healthy store gives the list it gave before.",
)
# The note of 2026-11-24 in the same record, on an approved matter from whose approval no
# package can be prepared: what the requester is shown, the four ways it happens, why the
# explanation names no cause, who can move the matter in each way, where the answer comes
# from and the limit that is recorded and not closed. In the order of the note.
NO_PACKAGE_NOTE = (
    "Note (2026-11-24): a second state now shows another of the six stages in one case.",
    "A matter can be `approved` while `prepare_delivery` would be refused, so that no package "
    "can be prepared from the approval as the matter stands.",
    # The stage, the explanation and the next step.
    'Such a matter is now shown as `in_review` (In review), with the explanation "The review '
    "was approved, but a package for the customer cannot be prepared from that approval as "
    "the matter stands now. Legal has to work on the matter again before a package is ready "
    'for you." and the next step "No action needed from you.".',
    "An open question to the requester still replaces that next step.",
    "An `approved` matter from whose approval a package can be prepared is `approved`, as "
    "before.",
    "`ready_for_delivery` and `approved` are the two states with such a case, and every other "
    "state shows the stage Decision 5 lists.",
    # The four ways.
    "A comment was written, resolved or reopened after the approval, in other words any "
    "change to the state of a comment.",
    "Another final approver was assigned in place of the one who approved.",
    # Corrected on 2026-11-30: until then `approve` did not ask the scope.
    "A pilot scope hold applied when the matter was approved: an amendment after triage can "
    "bring a matter under a charter exclusion, and until 2026-11-30 `approve` did not ask "
    "`pilot_scope_met` (corrected on 2026-11-30; the note of that day on the limit that is "
    "closed says what stood here).",
    "A listed matter document is unchecked: the pilot gives the assessment no folder to check "
    "it in, so the approval does not allow export.",
    "In the first two the approval no longer counts.",
    "In the last two it never allowed a package, and nothing changed after it.",
    # No cause is named.
    '"The approval no longer counts because the matter changed after it was given" would be '
    "true in the first two ways and false in the last two.",
    "The sentence that is shown is true in every case in which `prepare_delivery` is refused.",
    "no reviewer, no check name, no hold reason and no comment text is shown.",
    # Who can move the matter, in each way.
    "In each of the four ways a package can be prepared only after someone in legal acts, "
    "and people in legal can run every command that leads to one, so the matter does not "
    "wait for its requester.",
    "In place of another approver, the matter owner can assign the earlier approver again.",
    "The stage is then `approved` again.",
    "A comment written, resolved or reopened after the approval cannot be taken back "
    "(corrected on 2026-11-30; the note of that day on an approval that ended says what "
    "stood here), and a new approver cannot approve from `approved`, because `approve` is "
    "not open from that state.",
    "A reviewer then requests a revision that names an open comment, the matter owner answers "
    "it and submits the revision, a reviewer resumes the review, the final approver approves "
    "and the matter owner prepares the package.",
    "Under a scope hold, or with an unchecked listed document, a review changes nothing, and "
    "since 2026-11-30 the new approval is refused (corrected on 2026-11-30; the note of that "
    "day on the limit that is closed says what stood here).",
    "`amend_matter` has to make a version without the excluded input or without the listed "
    "document, and the matter owner may run it as well as the requester.",
    "`resume_review`, `approve` and `prepare_delivery` follow.",
    "The only other way out is to withdraw the matter.",
    "A question to the requester that is reopened after the approval is one such comment.",
    "The requester is then asked to answer it, as in every stage but `closed`, and its author "
    "can resolve it again on the answer it already has.",
    # Where the answer comes from.
    "The service asks the evidence that `prepare_delivery` itself needs, `export_gate_passes`, "
    "as the state machine lists it.",
    "It asks once, in `PilotService._requester_status`, the function the requester's view and "
    "matter list share.",
    "`requester_status` receives the answer as `package_can_be_prepared` and does not work it "
    "out again.",
    "It reads that answer only for `approved`, as it reads `delivery_stands` only for "
    "`ready_for_delivery`.",
    "As soon as a package can be prepared again, the stage is `approved` again.",
    # The limit, which was closed on 2026-11-30, and what did not change.
    "**A known limit, recorded here and closed on 2026-11-30.** Until that day a matter could "
    "be approved while a pilot scope hold applied or a listed matter document was unchecked, "
    "and could then get no package until it was amended or withdrawn (corrected on "
    "2026-11-30; the note of that day on the limit that is closed says what stood here).",
    "Whether `approve` should refuse such a matter was a change to the state machine that the "
    "owner decided separately, on 2026-11-25.",
    "This note changes only what the requester is told.",
    "**Unchanged.** The stored state, the state machine, the export gate, "
    "`legal-workflow-controls.v1` and every schema.",
    "A reviewer's view and matter list are unchanged, and their list shows the pilot state, "
    "`approved`.",
)
# The second note of 2026-11-30 in the same record, on an approval that ended because a
# comment changed: it stays ended. The owner decided it on 2026-11-25. What the requester is
# shown, the one way back that stays, a reopened question, what was corrected in place and
# what is unchanged. The note in full, in its order.
# supervised-agent/tests/test_pilot_package_standing.py pins the behaviour.
ENDED_APPROVAL_NOTE = (
    "Note (2026-11-30): an approval that ended because a comment changed stays ended.",
    "The owner decided it on 2026-11-25, and [ADR "
    "0013](0013-approval-bound-to-the-reviewed-state.md) records the rule and how it is built.",
    "The notes of 2026-11-23 and 2026-11-24 described a way back: a comment put back into the "
    "state it had when the approval was given brought the approval and the delivery back, and "
    'the requester read "Approved" or "Ready for you" again.',
    "The earlier package was then offered again although the thread had been reopened and "
    "could hold an answer and a resolution written after the approval.",
    # What the requester is shown.
    "**What the requester is shown now.** Once a comment was resolved or reopened after the "
    "final approval, an `approved` matter and a `ready_for_delivery` matter are shown as "
    "`in_review`, whatever state the comment is put into afterwards.",
    "The explanations and the next steps are the ones of the two earlier notes.",
    "The stage is `approved` again after a new final approval, and `ready` again after a new "
    "`prepare_delivery`.",
    # The one way back.
    "**The one way back that stays.** The earlier approver assigned again, where the approval "
    "stopped counting because another final approver was assigned.",
    "That changes nothing in the review record.",
    # A reopened question.
    "**A reopened question.** A question to the requester that is reopened after the approval "
    "is asked of them again.",
    'When its author resolves it again, the requester has nothing to answer and reads "No '
    'action needed from you.", and the stage stays `in_review` until the new approval.',
    # The sentences of the two earlier notes that were corrected, each with where it stood.
    '**Corrected in place.** In the note of 2026-11-23, under "The status follows the '
    'delivery, not a stored flag", four sentences said: "If legal restores the reviewed state '
    "the approval was given on, the delivery stands again and the stage is `ready` again.",
    "A comment has two ways back, and each puts it into the state it had when the package was "
    "prepared: a comment that was reopened is resolved again, or a comment that was resolved "
    "is reopened.",
    "The approver has one: the earlier approver is assigned again.",
    "A new comment cannot be taken back, so after one a package is offered only after a "
    'revision request or a new version, a review and a new approval."',
    'In the note of 2026-11-24, under "Why `in_review`, and why the next step stands", the '
    'first item began: "A comment that was resolved or reopened after the approval can be put '
    "back into the state it had at the approval: a reviewer reopens it, or it is resolved "
    'again."',
    'The second item began: "A comment written after the approval cannot be taken back".',
    # What the two notes say now, and what did not change.
    "Both notes now say that a comment written, resolved or reopened cannot be taken back, "
    "and keep the earlier approver as the way back.",
    "**Unchanged.** The six stages, the two explanations, the stored state, the state "
    "machine, `legal-workflow-controls.v1` and every schema.",
    "An answer to a comment still ends nothing.",
    "**Tests.** `supervised-agent/tests/test_pilot_package_standing.py` holds the requester's "
    "status, view and matter list in both orders, for an approved matter and for one that is "
    "ready for delivery, and the reopened question in both states.",
)
# What the two earlier notes said of the way back until 2026-11-30. The note above quotes
# each of them once, as what stood there, and the earlier notes no longer say them.
THE_WAY_BACK_AS_IT_WAS = (
    "If legal restores the reviewed state the approval was given on, the delivery stands "
    "again and the stage is `ready` again.",
    "A comment has two ways back, and each puts it into the state it had when the package "
    "was prepared: a comment that was reopened is resolved again, or a comment that was "
    "resolved is reopened.",
    "The approver has one: the earlier approver is assigned again.",
    "A new comment cannot be taken back, so after one a package is offered only after a "
    "revision request or a new version, a review and a new approval.",
    "A comment that was resolved or reopened after the approval can be put back into the "
    "state it had at the approval: a reviewer reopens it, or it is resolved again.",
    "A comment written after the approval cannot be taken back",
)
# The third note of 2026-11-30 in the same record: the limit that the note of 2026-11-24
# recorded is closed, in both of its cases. The owner decided it on 2026-11-25. Which part is
# closed, what the requester is shown, what is left to an older store, what was corrected in
# place and what is unchanged. The note in full, in its order.
# supervised-agent/tests/test_pilot_approval_scope.py and test_pilot_package_standing.py pin
# the behaviour.
CLOSED_LIMIT_NOTE = (
    "Note (2026-11-30): the limit that the note of 2026-11-24 recorded is closed, in both of "
    "its cases.",
    "The owner decided it on 2026-11-25, and the note of 2026-11-30 in [ADR "
    "0010](0010-triage-verbs.md) records the rule.",
    "`approve` now asks `pilot_scope_met` and `listed_documents_checked`.",
    "A matter under a pilot scope hold, and a matter with a listed matter document that was "
    "not checked, is no longer approved, so it no longer becomes an `approved` matter that "
    "can get no package.",
    # Which part.
    "**Which part is closed.** Both cases of the limit: the scope hold and the unchecked "
    "listed document.",
    "For the second it had to be known before the approval is given, and it is: the "
    "assessment of the version holds a record of each listed document from the moment the "
    "version is built.",
    # What the requester is shown.
    "**What the requester is shown.** Such a matter stays in `review` and is shown as "
    '`in_review` with the ordinary explanation of that stage, "Reviewers are working on the '
    'customer\'s draft.", until an '
    "amendment removes the excluded input or the listed document and the matter is approved, "
    "or until it is withdrawn.",
    # An older store.
    "**Two of the four ways are left to an older store.** A store written before 2026-11-30 "
    "can hold a matter that was approved in one of the two cases.",
    "Nothing in it is rewritten.",
    "The matter is shown as the note of 2026-11-24 says, `in_review` with that note's "
    "explanation, `prepare_delivery` stays refused, and a revision request, an amendment or a "
    "withdrawal moves it on.",
    "The other two ways, a change to a comment after the approval and another final approver, "
    "happen as before.",
    # The sentences of the note of 2026-11-24 that were corrected, each with where it stood.
    '**Corrected in place.** In the note of 2026-11-24, under "Four ways it happens", the '
    'sentence on the scope hold ended: "and `approve` does not ask `pilot_scope_met`."',
    'Under "Why `in_review`, and why the next step stands", the third item began: "Under a '
    "scope hold, or with an unchecked listed document, a review and a new approval change "
    'nothing."',
    'The item on the limit was headed "A known limit, recorded and not closed." and said: "A '
    "matter can be approved while a pilot scope hold applies or a listed matter document is "
    "unchecked, and can then get no package until it is amended or withdrawn.",
    "Whether `approve` should refuse such a matter is a change to the state machine that the "
    'owner decides separately."',
    # What did not change.
    "**Unchanged.** The six stages, the two explanations, `requester_status`, the stored "
    "state of every matter, the export gate, `legal-workflow-controls.v1` and every schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds what the requester "
    "reads while the approval is refused, and "
    "`supervised-agent/tests/test_pilot_package_standing.py` holds the requester's status, "
    "view and matter list for the matter of an older store.",
)
# What the note of 2026-11-24 said of the limit until 2026-11-30. The note above quotes each
# of them once, as what stood there, and the earlier note no longer says them.
THE_LIMIT_AS_IT_WAS = (
    "and `approve` does not ask `pilot_scope_met`.",
    "Under a scope hold, or with an unchecked listed document, a review and a new approval "
    "change nothing.",
    "A known limit, recorded and not closed.",
    "A matter can be approved while a pilot scope hold applies or a listed matter document is "
    "unchecked, and can then get no package until it is amended or withdrawn.",
    "Whether `approve` should refuse such a matter is a change to the state machine that the "
    "owner decides separately.",
)
# The fourth note of 2026-11-30 in the same record, in full: a delivery that ended while
# nothing has to have changed in the matter names no cause. A review of that day found that
# two changes built on it told the requester of a change all the same. In the order of the
# note. supervised-agent/tests/test_pilot_package_standing.py and test_pilot_comment_keys.py
# pin the behaviour.
NO_CAUSE_NOTE = (
    "Note (2026-11-30): where a delivery ended and nothing has to have changed in the matter, "
    "nobody is told that it changed.",
    "The note of 2026-11-23 gave a `ready_for_delivery` matter whose delivery ended one "
    "explanation, which says that the matter changed after the package was prepared.",
    "That is true of the causes that note names.",
    "Two changes built on 2026-11-30 added two causes of which it need not be true, and a "
    "review on the same day found that the requester, the room and the package route were told "
    "of a change all the same.",
    "**A package of a store written before 2026-11-30.** The reviewed state now counts how "
    "often a comment was reopened ([ADR 0013](0013-approval-bound-to-the-reviewed-state.md)).",
    "Such a store can hold a package for a matter in which a comment had been reopened before "
    "the package was prepared.",
    "The package is bound to a hash without the count, so it is no longer offered and its "
    "approval has to be given again, although nothing in the matter has to have changed.",
    "**A comment the store lost.** The export gate holds a matter whose records name a comment "
    "that the store does not hold for it.",
    "Under the key the store had until 2026-11-30 the comment can have been lost before the "
    "package was prepared, and the reviewed state is then the one the package was prepared on.",
    "**What the requester is shown.** In both cases the stage is `in_review` (In review) and "
    'the next step is "No action needed from you.", as the note of 2026-11-23 says.',
    'The explanation names no cause: "The package prepared earlier is no longer approved as '
    "the matter stands now.",
    'Legal has to work on the matter again before a package is ready for you."',
    "The room and the package route give its first sentence as the reason.",
    "**How the service tells.** `PilotService._why_the_delivery_ended` gives the reason in one "
    "place, and `requester_status` receives the answer as `changed_after_package` and does not "
    "work it out again.",
    "For a package of an older store it asks two things: the recipe in use until 2026-11-30 "
    "gives the stored hash for the matter as it is, and no comment was reopened after the "
    "package was prepared.",
    "Where one was, the requester is told that the matter changed.",
    "For a lost comment it asks that the reviewed state is the one the package was prepared "
    "on.",
    "**Every other ended delivery reads as before**, with the explanation of the note of "
    "2026-11-23, among them a comment written, resolved or reopened after the package was "
    "prepared and another final approver.",
    "**The approved matter.** An `approved` matter of such a store reads the explanation of "
    "the note of 2026-11-24, which names no cause, as before.",
    "**Unchanged.** Which approval counts and which package is offered, the six stages, the "
    "stored state, the state machine, `legal-workflow-controls.v1` and every schema.",
    "Beside the explanations of the stages there are now three: the two of the earlier notes "
    "and this one.",
    "**Tests.** `supervised-agent/tests/test_pilot_package_standing.py` holds the package of "
    "an older store, with and without a later reopening, and "
    "`supervised-agent/tests/test_pilot_comment_keys.py` holds the matter that lost a comment.",
    "`tests/test_requester_vocabulary.py` holds the explanation.",
)
# The note of 2026-11-30 in ADR 0010, which owns the pilot scope hold: `approve` asks the
# scope and the listed matter documents (the owner's decision 1 of 2026-11-25). The note in
# full, in its order.
SCOPE_AT_APPROVAL_NOTE = (
    "Note (2026-11-30): a final approval is refused where no delivery package could follow "
    "it.",
    "The owner decided it on 2026-11-25.",
    "The pilot scope hold of this record was asked in one place, `complete_triage`.",
    "An amendment after triage can bring a matter under a charter exclusion all the same: a "
    "routing input changes (a request for uncapped liability, a value band above EUR 1m, a "
    "transfer of personal data outside the EEA), and the new version is outside the charter.",
    "Such a matter was reviewed and approved, because `approve` did not ask "
    "`pilot_scope_met`.",
    "The export gate holds a package on the exclusion, so `prepare_delivery` was then refused "
    "until the matter was amended again or withdrawn.",
    # The rule.
    "**The rule.** `approve` asks `pilot_scope_met` too.",
    "A matter under a scope hold is not approved.",
    "The approver reads the hold as the failing evidence, in the evidence the room lists for "
    "`approve` and in the answer to the command (409 `transition_blocked`).",
    # The listed document.
    "**A listed matter document.** The second case of the same limit.",
    "The pilot gives the assessment no folder to check a listed matter document in, so the "
    "record of such a document reads `not_checked`, and a final approval over it does not "
    "allow export.",
    "The assessment of the version holds that record from the moment the version is built, "
    "so the fact is known before the approval is given.",
    "`approve` asks it as `listed_documents_checked`.",
    "It reads the records through the one rule the review decision itself applies "
    "(`unverified_documents` in `supervised-agent/src/legal_ops.py`) and does not ask the "
    "export gate.",
    # The ways out, and what stays as it was.
    "**The ways out are the ones that existed.** `amend_matter` makes a version without the "
    "excluded input or the listed document, and the matter owner may run it as well as the "
    "requester.",
    "The other way out is a withdrawal.",
    "**Nothing else in the state machine changes.** No state and no transition is added, and "
    "`complete_triage` asked what it asked until 2026-12-07 (the note of that day).",
    "Change decisions, specialist sign-offs, comments, `request_revision` and `resume_review` "
    "stay open on such a matter.",
    "**The shared contract is unchanged.** A matter under a scope hold is reported `blocked` "
    "in `legal-workflow-controls.v1` until a new version removes the exclusion or the matter "
    "is withdrawn (Decision 9).",
    "No schema changes and no value is added.",
    "**A matter inside the scope is approved as before.** `approve` writes the same rows for "
    "it.",
    "The three scenario scripts keep their steps, and the dated rehearsal of 2026-10-06 keeps "
    "its files.",
    # An older store, and what `approve` still does not ask.
    "**A store written before 2026-11-30** can hold a matter that was approved in one of the "
    "two cases.",
    "It stays `approved`.",
    'Its requester reads "In review" ([ADR 0011](0011-requester-vocabulary.md), note of '
    "2026-11-24), `prepare_delivery` stays refused, and a revision request, an amendment or a "
    "withdrawal moves it on.",
    "After a revision request the approval is not given again while the hold or the document "
    "is there.",
    "**What `approve` still does not ask.** The export gate.",
    "A matter whose records name a comment that the store lost can therefore still be "
    "approved, and gets no package (runbook, section 9).",
    "**Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds the refusal for "
    "each exclusion and for the listed document, the amendment that removes each, a matter "
    "inside the scope, and the transition table.",
    "The matter of an older store is in "
    "`supervised-agent/tests/test_pilot_package_standing.py`.",
)
# The note of 2026-12-07 in ADR 0010: triage holds a matter that lists a matter document
# (the owner's decision of 2026-12-01). The note in full, in its order.
LISTED_DOCUMENT_EXCLUSION = (
    "a listed matter document is outside the pilot, which does not check listed documents"
)
THE_TRIAGE_SENTENCE_AS_IT_WAS = (
    "No state and no transition is added, and `complete_triage` asks what it asked."
)
TRIAGE_HOLD_NOTE = (
    "Note (2026-12-07): triage holds a matter that lists a matter document.",
    "The owner decided it on 2026-12-01.",
    "A request can list matter documents by their hash.",
    "The pilot is given no folder to check them in, so the record of each reads "
    "`not_checked`, and since 2026-11-30 `approve` refuses such a matter "
    "(`listed_documents_checked`, the note of that day).",
    "The matter still passed triage and assignment and went through the whole review before "
    "it was refused.",
    "**The rule.** A listed matter document is one more exclusion of the pilot's scope, "
    "beside a contract value above EUR 1m, a request for uncapped liability, a transfer of "
    "personal data outside the EEA and a referral out by the parent rules.",
    f'It is worded "{LISTED_DOCUMENT_EXCLUSION}".',
    "`pilot_scope_exclusions` in `supervised-agent/src/pilot/parent_bridge.py` asks it of the "
    "intake, in the one place that words the others.",
    "**At triage.** `complete_triage` refuses a matter that lists a document, with "
    "`pilot_scope_met` as the failing evidence and the exclusion as its detail (409 "
    "`transition_blocked`).",
    "The matter owner can decline the matter with a reason, the requester can withdraw it, "
    "and an amendment that removes the listed document lifts the hold: the new version lists "
    "no document and passes triage where nothing else holds it.",
    "**After triage.** A matter amended after triage to list a document is held as the other "
    "exclusions hold one.",
    "It moves to `revised`, the export gate holds a package on the exclusion, and `approve` "
    "is refused.",
    "`approve` keeps `listed_documents_checked` as it is, so for such a matter both pieces of "
    "evidence fail.",
    "**The shared contract** reports a matter that lists a document as `blocked`, as it "
    "reports every matter under a scope hold (Decision 9).",
    "Until 2026-12-07 a listed document alone did not make a matter `blocked`.",
    "No schema changes and no value is added.",
    '**The requester** reads the stage of the state, as for the other exclusions: "Received '
    'by legal" in triage, and "In review" once an amendment after triage lists a document.',
    "No cause is shown to them.",
    "**A version built before 2026-12-07** stores no exclusion for a document it lists.",
    "Since 2026-12-08 the exclusion is asked of the intake of such a version as well, so its "
    "matter is held as one built since that day is (the first note of 2026-12-08).",
    "Its next version is built with the exclusion.",
    "**The scripts.** None of the three scenario scripts lists a matter document, so their "
    "steps and the dated rehearsal of 2026-10-06 are unchanged.",
    f'**Corrected in place.** The note of 2026-11-30 said: "{THE_TRIAGE_SENTENCE_AS_IT_WAS}"',
    "It now says that `complete_triage` asked what it asked until 2026-12-07.",
    "The changelog entry of that change said the same in the words \"`complete_triage` asks "
    'what it asked" and is corrected in the same way.',
    "The evidence `pilot_scope_met` was described as \"The parent routing decision places the "
    'matter inside the pilot charter."',
    'Its description now ends ", and the intake lists no matter document."',
    "**Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds a matter opened "
    "with a listed document and one amended to list it, in triage and after it, the refusal "
    "of `complete_triage` and of `approve` with the exclusion named, the decline, the "
    "withdrawal, the amendment that lifts the hold, the requester's status in each state, a "
    "version built before that day, and the scripts.",
)
# The changelog entry of that change, in full.
TRIAGE_HOLD_ENTRY = (
    "- Pilot: triage holds a matter that lists a matter document. The owner decided it on "
    "2026-12-01 and it was built on 2026-12-07. "
    "A request can list matter documents by their hash (`documents` in the `matter` of the "
    "intake). "
    "The pilot is given no folder to check them in, so the record of each reads "
    '`not_checked`, and since the entry "Pilot: a final approval is refused where no delivery '
    'package could follow it" `approve` refuses such a matter with '
    "`listed_documents_checked`. "
    "The matter still passed triage and assignment and went through the whole review before "
    "it was refused. "
    "A listed matter document is now one more exclusion of the pilot's scope, beside a "
    "contract value above EUR 1m, a request for uncapped liability, a transfer of personal "
    "data outside the EEA and a referral out by the parent rules: `pilot_scope_exclusions` in "
    f'`supervised-agent/src/pilot/parent_bridge.py` adds "{LISTED_DOCUMENT_EXCLUSION}" for an '
    "intake that lists one. "
    "`complete_triage` therefore refuses the matter (409 `transition_blocked`) with "
    "`pilot_scope_met` as the failing evidence and the exclusion as its detail, and the "
    "matter owner reads it in the room before the command. "
    "The matter owner can decline the matter with a reason, the requester can withdraw it, "
    "and an amendment that removes the listed document lifts the hold. "
    "A matter amended after triage to list a document moves to `revised` and is held as the "
    "other exclusions hold one: the export gate holds a package on the exclusion, and "
    "`approve`, which keeps `listed_documents_checked` as it is, fails both pieces of "
    "evidence. "
    "The shared contract reports such a matter as `blocked`, as it reports every matter "
    "under a scope hold; until this change a listed document alone left it `pending_review`. "
    "No schema changes and no value is added. "
    'The requester reads the stage of the state, "Received by legal" in triage and "In '
    'review" after an amendment that follows triage, and no cause. '
    "A version built before this change stores no exclusion for a document it lists, and its "
    'next version is built with the exclusion; since the entry "Pilot: a matter of an older '
    'store that lists a matter document is held as well" the exclusion is asked of the intake '
    "of such a version too. "
    "None of the three scenario scripts lists a matter document, so a fresh rehearsal passes "
    "the same 27 checks with the same steps as the dated rehearsal of 2026-10-06, and no "
    "committed file changes. "
    'The description of `pilot_scope_met` now ends ", and the intake lists no matter '
    'document." '
    'The entry "Pilot: a final approval is refused where no delivery package could follow it" '
    "said that `complete_triage` asks what it asked; it now says that it did so until "
    "2026-12-07. "
    "A note of 2026-12-07 in [ADR 0010](docs/adr/0010-triage-verbs.md), which owns the scope "
    "hold, records the rule and names the sentence of its note of 2026-11-30 that was "
    "corrected in place. "
    "The pilot charter (the table of eligible matters and the list of exclusions), the "
    "runbook (the evidence table and two paragraphs in section 4, and two rows of section 9), "
    "`supervised-agent/docs/API.md` and the capability record say the same. "
    "Tests: `supervised-agent/tests/test_pilot_approval_scope.py` holds the matter opened "
    "with a listed document and the one amended to list it, in triage and after it, the "
    "refusals with the exclusion named, the decline, the withdrawal, the amendment that lifts "
    "the hold, the requester's status in each state, a version built before the change and "
    "the scripts; `supervised-agent/tests/test_pilot_package_standing.py` builds the matter "
    "of an older store as it was built then; the ADR note and this entry are held in "
    "`tests/test_research_docs.py`."
)
# The note of 2026-12-08 in ADR 0010, in full: the exclusion of a listed matter document is
# asked of the intake, whenever the version was built. It corrects in place what the note of
# 2026-12-07 said of a version built before that day, and quotes what stood there.
THE_OLDER_VERSION_AS_IT_WAS = (
    "keeps the exclusions it was built with",
    "It goes on as it did, and `approve` refuses it with `listed_documents_checked` alone.",
)
OLDER_STORE_NOTE = (
    "Note (2026-12-08): the exclusion of a listed matter document is asked of the intake, "
    "whenever the version was built.",
    "The note of 2026-12-07 records the owner's decision of 2026-12-01.",
    "As it was built that day, a version stored the exclusion when it was built, and only the "
    "stored exclusions were asked.",
    "A store written before that day can hold a matter that lists a document, and such a matter "
    "still passed `complete_triage`.",
    'The room showed it `pilot_scope_met` as met, under a description that ends ", and the '
    'intake lists no matter document."',
    "An independent review of 2026-12-07 found it.",
    "**Asked in one place.** `PilotService._scope_exclusions` in "
    "`supervised-agent/src/pilot/service.py` answers the exclusions of a version: the ones "
    "stored with it, and the exclusion of a listed matter document where the intake of the "
    "version lists one and the stored list does not hold it.",
    "`pilot_scope_met`, the hold of the export gate and `version.scope_exclusions` in a "
    "reviewer's view ask there, and the shared contract reads the view.",
    "**In triage.** `complete_triage` refuses a matter of an older store that lists a document "
    "as it refuses one opened today, and the ways out are the same.",
    "**After triage.** A matter of an older store that lists a document and passed triage stays "
    "in the state it is in, and its review goes on.",
    "It is held there as a matter amended after triage to list a document is held: the view "
    "names the exclusion, the export gate holds a package on it, the shared contract reports it "
    "`blocked`, and `approve` fails both `pilot_scope_met` and `listed_documents_checked`.",
    "**Nothing is written for it.** The stored version stays as it was built.",
    "The next version of the matter is built with the exclusion stored.",
    "**Corrected in place.** The note of 2026-12-07 said of a version built before that day that "
    'it "keeps the exclusions it was built with", and of a matter of an older store that lists a '
    "document and passed triage:",
    '"It goes on as it did, and `approve` refuses it with `listed_documents_checked` alone."',
    "It now says that such a version stores no exclusion for the document and that the exclusion "
    "is asked of its intake since 2026-12-08.",
    "The changelog entry of that change, the runbook and the API guide said the same and are "
    "corrected in the same way.",
    "**Unchanged.** A matter that lists no document, the three scenario scripts, the dated "
    "rehearsal of 2026-10-06, the states and the transitions, and every schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_approval_scope.py` holds a matter of an older "
    "store in triage and one that passed triage.",
    "`supervised-agent/tests/test_pilot_package_standing.py` holds one that was approved before "
    "2026-11-30.",
)
# The second note of 2026-12-08 in ADR 0010, in full: a known limit of the reasons, found by
# an independent review. It was recorded and not closed, and the third note of the same day
# closed it for the characters a fixed list can name, so the note is corrected in place.
KNOWN_LIMIT_NOTE = (
    "Note (2026-12-08): a known limit of the reasons, recorded here and closed the same day for "
    "the characters a fixed list can name (corrected in place; the third note of 2026-12-08 says "
    "what stood here).",
    "Decision 2 counts the characters of a reason that a reader sees: a run of whitespace "
    "counts as one, and format characters and the default-ignorable code points of a fixed "
    "list are not counted.",
    "Until the third note every other character was counted, also one that a screen draws as a "
    "blank or does not draw: a control character, a braille blank (U+2800), a private-use code "
    "point or an unassigned one.",
    "A reason of 20 such characters was therefore taken.",
    "An independent review of 2026-12-07 found it for `reopen_review` ([ADR "
    "0014](0014-reopen-review.md)), which counts its reason by this rule and cancelled a final "
    "approval on such a reason.",
    "`decline`, `mark_duplicate` and `withdraw` took one in the same way and closed the matter "
    "on it.",
    "**Why it was not closed here.** The rule had not been changed by what was built since.",
    "It was the one this record decided and the runbook stated, and every reason and question "
    "the pilot counts goes by it (`_visible_length` in `supervised-agent/src/pilot/service.py`).",
    "Which further characters do not count is a change to that rule for every command at once, "
    "and it had not been decided when this note was written.",
    "**What the record keeps.** The reason is stored as typed in the event of the command, with "
    "the actor who gave it.",
    "**Tests.** `supervised-agent/tests/test_pilot_reopen_review.py` took such a reason for "
    "each of the four commands.",
    "It now refuses one, and takes a reason of the characters that are still counted.",
)
# What the second note said until the third one, as the third one quotes it.
KNOWN_LIMIT_AS_IT_STOOD = (
    '"a known limit of the reasons, recorded and not closed."',
    '"Every other character is counted, also one that a screen draws as a blank or does not '
    "draw: a control character, a braille blank (U+2800), a private-use code point or an "
    'unassigned one. A reason of 20 such characters is therefore taken."',
    '"Which further characters do not count is a change to that rule for every command at once, '
    'and the owner has not decided it."',
    '"takes such a reason for each of the four commands."',
)
# The third note of 2026-12-08 in ADR 0010, in full: a reason nobody can read does not count
# as a reason. The fixed list of Decision 2 is extended, and what remains is named.
UNREADABLE_NOT_COUNTED = (
    "**Not counted since this note.** The C0 control characters other than tab, line feed and "
    "carriage return (U+0000 to U+0008, U+000B, U+000C and U+000E to U+001F), U+007F, the C1 "
    "control characters (U+0080 to U+009F), the blank Braille pattern (U+2800), the object "
    "replacement character (U+FFFC) and the private-use code points (U+E000 to U+F8FF, U+F0000 "
    "to U+FFFFD and U+100000 to U+10FFFD)."
)
UNREADABLE_NOTE = (
    "Note (2026-12-08): a reason nobody can read does not count as a reason.",
    "The second note of 2026-12-08 recorded as a known limit that a reason of 20 control "
    "characters, braille blanks or private-use code points was taken.",
    "The owner's delegate decided it on 2026-12-08, under the owner's decision of 2026-12-01 on "
    "the next steps.",
    "The fixed list of Decision 2 is extended.",
    "A fixed list does not depend on the Unicode tables of the Python version, so the "
    "characters it names are left out whichever version runs the pilot.",
    UNREADABLE_NOT_COUNTED,
    "`_UNREADABLE` in `supervised-agent/src/pilot/service.py` is the list.",
    "**Tab, line feed and carriage return** are whitespace and count as before: a run of "
    "whitespace counts as one character, and as none at an end of the text.",
    "**Seven of the control characters are whitespace to Python**, which collapses the text "
    "that is kept: U+000B, U+000C, U+001C to U+001F and U+0085.",
    "Until this note a run of them counted as one character, as a space does.",
    "They are left out before the whitespace is counted, so they are no longer counted, and a "
    "reason of 19 letters with one of them between two words is refused where it was taken.",
    "The text that is kept holds one space where a run of them was typed, as before.",
    "**Every text that is counted.** The reasons of `decline`, `mark_duplicate`, `withdraw`, "
    "`reopen_review` and `snooze`, the question of a snooze, the answer to it and a "
    "clarification question are counted in one place (`_visible_length`), on the text as it was "
    "typed.",
    "Each refuses a text of such characters with the error it had: 409 `transition_blocked` "
    "with the count for `decline`, `mark_duplicate` and `reopen_review`, and 422 "
    "`invalid_command` for the other five.",
    "Nothing is written on a refusal but the log entry that a command answered 409 leaves on "
    "the chain of the matter.",
    "**What is kept is unchanged.** The text as typed, with runs of whitespace collapsed to one "
    "space.",
    "A text with enough characters a reader sees is taken with such characters among them.",
    "Each of them is kept where it was typed, and the seven that are whitespace to Python are "
    "kept as a space.",
    "**What remains of the limit.** Unassigned code points and combining marks are counted as "
    "before, so a reason of 20 of them is still taken.",
    "Which code points are unassigned and which are combining marks is in the Unicode tables, "
    "and those differ between Python versions.",
    "Leaving them out would make the count depend on the version that runs the pilot.",
    "**A reason taken before this note** stays in the record as it was typed.",
    "The count is asked when a command is given, and no stored reason is counted again.",
    "**Corrected in place.** The second note of 2026-12-08 was headed "
    f"{KNOWN_LIMIT_AS_IT_STOOD[0]} It said: {KNOWN_LIMIT_AS_IT_STOOD[1]} It said of the rule: "
    f"{KNOWN_LIMIT_AS_IT_STOOD[2]} It said of its test that it {KNOWN_LIMIT_AS_IT_STOOD[3]} The "
    "note now says what was counted until this one.",
    "Section 4 of the runbook said the same and is corrected in the same way.",
    "**Unchanged.** Decision 2 and the format characters, which are still found by their "
    "general category.",
    "The minimums, the errors, the states and the transitions, the three scenario scripts, the "
    "dated rehearsal of 2026-10-06 and every schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_unreadable_text.py` holds the list, each of "
    "the eight texts, the seven control characters that are whitespace to Python, the three "
    "that stay whitespace, the count under other Unicode tables and a reason taken before this "
    "note.",
    "`supervised-agent/tests/test_pilot_reopen_review.py` refuses such a reason for each of the "
    "four commands and takes one of the characters that are still counted.",
)
# The changelog entry of that change, in full.
UNREADABLE_ENTRY = (
    "- Pilot: a reason nobody can read does not count as a reason. "
    "The reasons of `decline`, `mark_duplicate`, `withdraw`, `reopen_review` and `snooze`, the "
    "question of a snooze, the answer to it and a clarification question each need a number of "
    "visible characters. "
    "The count left out format characters and a fixed list of default-ignorable code points, "
    "and counted every other character. "
    "A text of control characters, of blank Braille patterns (U+2800), of object replacement "
    "characters (U+FFFC) or of private-use code points was therefore taken: on 20 of them "
    "`reopen_review` cancelled a final approval, `decline`, `mark_duplicate` and `withdraw` "
    "closed a matter, and `snooze` paused one. "
    "An independent review of 2026-12-07 found it, and a second note of 2026-12-08 in [ADR "
    "0010](docs/adr/0010-triage-verbs.md) recorded it as a known limit. "
    "The owner's delegate decided it on 2026-12-08, under the owner's decision of 2026-12-01 on "
    "the next steps. "
    "The fixed list is extended (`_UNREADABLE` in `supervised-agent/src/pilot/service.py`). "
    "Not counted any more are the C0 control characters other than tab, line feed and carriage "
    "return, U+007F, the C1 control characters (U+0080 to U+009F), U+2800, U+FFFC and the "
    "private-use code points (U+E000 to U+F8FF, U+F0000 to U+FFFFD and U+100000 to U+10FFFD). "
    "A fixed list does not depend on the Unicode tables of the Python version. "
    "Each of the eight texts refuses a text of such characters with the error it had, 409 "
    "`transition_blocked` with the count or 422 `invalid_command`. "
    "Tab, line feed and carriage return are whitespace as before, and a run of whitespace "
    "counts as one character. "
    "Seven of the control characters are whitespace to Python (U+000B, U+000C, U+001C to U+001F "
    "and U+0085). "
    "A run of them counted as one character and is not counted now, so a reason of 19 letters "
    "with one of them between two words is refused where it was taken. "
    "What is kept did not change: the text as typed, with runs of whitespace collapsed to one "
    "space, which is also what is kept of a run of those seven. "
    "Unassigned code points and combining marks are counted as before, so a reason of 20 of "
    "them is still taken. "
    "Naming them would need the Unicode tables, and that part of the limit remains. "
    "The second note is corrected in place, a third note of 2026-12-08 records the decision, "
    "and the runbook and the API guide state the rule. "
    "No state, transition, error or schema changes. "
    "None of the three scenario scripts types such a character, and a fresh rehearsal passes "
    "the 27 checks of the dated one with the same steps. "
    "Tests: `supervised-agent/tests/test_pilot_unreadable_text.py` and "
    "`supervised-agent/tests/test_pilot_reopen_review.py`."
)
# The changelog entry of that change, in full.
OLDER_STORE_ENTRY = (
    "- Pilot: a matter of an older store that lists a matter document is held as well. "
    'Since the entry "Pilot: triage holds a matter that lists a matter document" a listed matter '
    "document is an exclusion of the pilot's scope, and a version that lists one is built with "
    "it. "
    "Only the exclusions stored with a version were asked. "
    "A version built before 2026-12-07 stores none for its listed document, so a matter of an "
    "older store that listed one still passed `complete_triage`, and the room showed it "
    '`pilot_scope_met` as met under the description "The parent routing decision places the '
    'matter inside the pilot charter, and the intake lists no matter document." '
    "An independent review of 2026-12-07 found it. "
    "The exclusion is now asked of the intake as well, in one place "
    "(`PilotService._scope_exclusions`): "
    "`pilot_scope_met`, the hold of the export gate and `version.scope_exclusions` in a "
    "reviewer's view ask there, and the shared contract reads the view. "
    "`complete_triage` refuses such a matter as it refuses one opened today. "
    "One that had passed triage stays in its state and is held there as a matter amended after "
    "triage to list a document is held: the export gate holds a package on the exclusion, the "
    "shared contract reports it `blocked` where it reported `pending_review`, and `approve` "
    "fails `pilot_scope_met` and `listed_documents_checked` together where it failed the second "
    "alone. "
    "Nothing is written for it: the stored version stays as it was built. "
    "That entry said that a version built before the change keeps the exclusions it was built "
    "with and that its matter goes on as it did; it now says what is asked of such a version. "
    "A matter that lists no document is answered as before, and no script lists one: a fresh "
    "rehearsal passes the 27 checks of the dated one with the same steps. "
    "A note of 2026-12-08 in [ADR 0010](docs/adr/0010-triage-verbs.md) records it and names what "
    "its note of 2026-12-07 said; the runbook (section 4 and a row of section 9) and "
    "`supervised-agent/docs/API.md` are corrected in the same way. "
    "Tests: "
    "`supervised-agent/tests/test_pilot_approval_scope.py` holds a matter of an older store in "
    "triage and one that passed triage, and "
    "`supervised-agent/tests/test_pilot_package_standing.py` one that was approved before "
    "2026-11-30."
)
# ADR 0013, which records what a final approval is bound to and the owner's decision 5 of
# 2026-11-25. The tuples below hold the record in full, part by part and in its order.
APPROVAL_RECORD = "0013-approval-bound-to-the-reviewed-state.md"
# The last item of the header and the Context of that record, in full.
APPROVAL_NO_EARLIER_RECORD = (
    "No earlier record owned the binding of an approval to the reviewed state.",
    "The pilot runbook described it (`supervised-agent/docs/pilot/RUNBOOK.md`, section 5), and "
    "[ADR 0011](0011-requester-vocabulary.md) described what a requester is shown when an "
    "approval or a delivery has ended.",
)
APPROVAL_CONTEXT = (
    "The supervised agent's pilot binds reviewer decisions to what was reviewed.",
    "A specialist sign-off is bound to the matter version and its content hash, which covers "
    "the intake, the playbook and the document.",
    "A final approval is bound to those two and also to the reviewed state, and so is the "
    "manifest of a delivery package.",
    "The reviewed state is one hash, `compute_review_hash` in "
    "`supervised-agent/src/pilot/service.py`.",
    "Until 2026-11-30 it covered the content hash, the decision and final wording of every "
    "proposed change, and of every comment its id, its state and its severity.",
    "A final approval counts only while the reviewed state is the one it was given on, and a "
    "package is offered only while the reviewed state is the one it was prepared on.",
    "A comment written, resolved or reopened after the approval therefore ends it with no "
    "separate step, and the comment commands write nothing to the decision record.",
    "A proposed change is decided only in `review` and `revision_requested`.",
    "An approved matter gets there only through a revision request, a new version or, since "
    "2026-12-07, a reopened review, and each of them cancels the final approval in the "
    "decision record.",
    "Because the hash covered only the state of a comment, the opposite step brought an ended "
    "approval back.",
    "A note that was open at the approval could be resolved and reopened.",
    "A comment that was resolved at the approval could be reopened and resolved again.",
    "In both orders the hash was the one of the approval again, `prepare_delivery` passed "
    "again, and a package prepared earlier was offered again.",
    "But the thread had been reopened in between: it could hold an answer, a resolution and "
    "evidence that were written after the approval.",
    "The records described this as a way back, and tests pinned it.",
)
# The Decision of that record, in full: every sentence, in the order of the record.
APPROVAL_DECISION = (
    # The binding.
    "**The binding, recorded.** A specialist sign-off is bound to the version and its content "
    "hash.",
    "A final approval and a delivery manifest are bound to the version, its content hash and "
    "the reviewed state.",
    "One function computes the reviewed state for all of them.",
    # The rule, and why it holds in both orders.
    "**A comment's change of state ends an approval for good.** Of a comment that was "
    "reopened, the reviewed state also covers how often that happened (`reopen_count`).",
    "A comment has two states.",
    "Resolved after an approval, it gets back to open only by being reopened, which is "
    "counted.",
    "Reopened after an approval, it is counted at once.",
    "So once a comment was resolved or reopened after a final approval, no later step gives "
    "the reviewed state the approval was given on.",
    "The approval and a package prepared from it stay ended, and a new final approval and a "
    "new `prepare_delivery` are needed.",
    # What stays as it was.
    "**A comment written after the approval** ends it as before, and cannot be taken back, as "
    "before.",
    "**An answer ends nothing.** A response to a comment changes no comment's state and is "
    "not part of the reviewed state, as before.",
    "**One way back stays.** An approval also stops counting while its author is not the "
    "assigned final approver.",
    "Assigning the earlier approver again brings it back, because that changes nothing in the "
    "review record.",
    "**The count is left out while it is zero.** The entry of a comment that was never "
    "reopened is what it was, so the reviewed state of a matter in which no comment was ever "
    "reopened is the same hash as before, byte for byte.",
)
# The Consequences of the same record, in full, among them what a store written before the
# change holds and what the files of the repository keep.
APPROVAL_CONSEQUENCES = (
    "An `approved` matter with a comment that was resolved or reopened after the approval gets "
    "no package from that approval, whatever state the comment is put into afterwards.",
    "A `ready_for_delivery` matter in the same case no longer offers its package.",
    "The gate, `prepare_delivery`, `accept_delivery`, the package route, and the requester's "
    "status, matter view and matter list all go by the one hash, so they give the same answer.",
    "Since 2026-12-07 a reviewer reopens the review with `reopen_review`, or requests a "
    "revision that names an open comment where something has to be revised, and a new final "
    "approval and a new package follow.",
    "A specialist sign-off is not bound to the reviewed state.",
    "A comment's change of state did not end it before and does not end it now.",
    "A store written before 2026-11-30: a final approval given on a matter in which a comment "
    "had been reopened is bound to a hash without the count.",
    "It no longer counts and has to be given again.",
    "A package prepared from it is no longer offered.",
    "A package whose delivery was accepted stays open, because for a closed matter the "
    "version and the content are asked, not the reviewed state.",
    "A matter in which no comment was ever reopened is not affected.",
    "A reviewer's view of such a closed matter lists the reviewer decisions as failed in the "
    "export gate as well, beside the state, which fails for every closed matter.",
    "The second scripted scenario reopens a comment before its final approval (step B34, "
    "resolved again at B36).",
    "A fresh run of it binds that approval and its package to a hash that counts the "
    "reopening, so those two hashes differ from the ones a run before 2026-11-30 gave.",
    "In a fresh rehearsal the manifest and the two pages of that one package carry the new "
    "hash, and its checks and steps are the ones of the dated rehearsal.",
    "The dated rehearsal of 2026-10-06 keeps its files, and no committed file is regenerated "
    "with another content.",
    'The requester is shown "In review" for longer in these cases.',
    "The stages, their explanations and their next steps are unchanged; the note of 2026-11-30 "
    "on an approval that ended, in ADR 0011, says what the requester reads.",
    # Corrected on 2026-11-30: until the third note of that day the sentence also named the
    # wording of the gate's checks.
    "Unchanged: the stored state, the state machine, the export gate's checks, the events, "
    "`legal-workflow-controls.v1` and every schema.",
    "Tests, in `supervised-agent/tests/test_pilot_package_standing.py`: both orders for an "
    "approved matter and for one that is ready for delivery, over the API, with the gate, the "
    "package route, the requester's view, `delivery` and matter list; the earlier approver "
    "assigned again; an answer; a comment that was reopened before the approval and again "
    "after it; the hash of the three scripts where no comment was reopened; the earlier recipe "
    "against the manifests of the dated rehearsal; and an approval, a package and an accepted "
    "package of a store written before the change.",
    "`tests/test_research_docs.py` pins this record, its row in the index and the note in ADR "
    "0011.",
)
# The alternatives that record rejects, in full.
APPROVAL_ALTERNATIVES = (
    "**Mark the approval as invalidated when a comment is resolved or reopened.** The comment "
    "commands would then write to the decision record, and a comment written after the "
    "approval would still end the approval through the hash, so two mechanisms would do one "
    "job.",
    "**Count the reopenings of every comment, zero included.** Every reviewed state would "
    "change, and every final approval and package of every existing store would end.",
    "**Cover the whole thread: the answers, the resolution and its evidence.** An answer to a "
    "comment would then end an approval.",
    "The owner's decision keeps that out: an answer still ends nothing.",
    "**Leave the way back.** A package would be offered again on a thread that was reopened "
    "after the approval and may have gained an answer and a new resolution since.",
)
# The note of 2026-11-30 in ADR 0013, which records what a delivery manifest is bound to: a
# folder that a stored manifest names is never written again (the owner's decision 4 of
# 2026-11-25). The note in full, in its order.
# supervised-agent/tests/test_pilot_export_folders.py pins the behaviour.
EXPORT_FOLDERS_NOTE = (
    "Note (2026-11-30): a folder that a stored manifest names is never written again.",
    "The owner decided it on 2026-11-25.",
    "A delivery manifest is bound to the version and the reviewed state (Decision 1), and it "
    "lists its files with their hashes.",
    "`prepare_delivery` wrote every package of a version into one folder, "
    "`<matter>/v<n>/delivery`.",
    "A second package for the same version, after a revision request without a new version, a "
    "new final approval and a new `prepare_delivery`, wrote its files in place of the first.",
    "The first manifest stayed in the store with the hashes of files that were gone, so what "
    "the first approval had been given a package for could no longer be checked.",
    # The rule.
    "**The rule.** The first package of a version keeps that folder, so a matter that is "
    "delivered once writes what it wrote before.",
    "A later package for the same version gets a folder of its own beside it, numbered in the "
    "order of preparation (`delivery-2`, `delivery-3`), and its manifest names that folder.",
    "Nothing a stored manifest names is overwritten or deleted.",
    "**What is opened.** The room and the package route open the package that stands from the "
    "folder its manifest names.",
    "**Internal review exports** follow the same rule (`internal-review-2`).",
    "The three scenario scripts export a version at most once per kind, so a fresh rehearsal "
    "writes the folders of the dated one.",
    # The folder of a stored manifest.
    "**The folder is read with the manifest.** The folder a stored manifest names has to be a "
    "folder of its matter under the export root.",
    "It is joined to the export root in one place, and `..`, an absolute path and a link are "
    "followed first.",
    "A manifest that names another folder cannot be read: the package route, every view of "
    "the matter and the rehearsal's integrity check answer the error of a stored row that "
    "cannot be read, with the problem in the field `folder`, and no file is opened.",
    "Until 2026-11-30 the stored text was joined as it was, so an edited store could make the "
    "route serve a file from outside the export root or the package of another matter.",
    "**The same place refuses an export.** The folder of a new export begins with the "
    "matter's id, which the API takes as text when a matter is opened.",
    "An export for a matter whose id is not one folder name is refused, and nothing is "
    "written: the id `..` leads out of the export root, and for an id with a slash the "
    "manifest would name another folder than the one the files are in.",
    "**A new export reads the stored manifests first**, to know which folders are taken.",
    "A manifest that cannot be read stops `prepare_delivery` and `export_internal_review` "
    "before anything is written.",
    # An older store, and what did not change.
    "**A store written before 2026-11-30** can hold two manifests that name one folder.",
    "Both are kept as they are, the next package of that version gets the next number, and "
    "the integrity check fails for the manifest whose files were replaced.",
    "**Unchanged.** The fields of a manifest, what a package contains, the export gate, the "
    "state machine, when a delivery stands, and every schema.",
    "The dated rehearsal keeps its files.",
    "**Tests.** `supervised-agent/tests/test_pilot_export_folders.py` holds two and three "
    "packages for one version, the route while the second stands and after it was accepted, "
    "the integrity check, the export tree of the three scripts against the dated rehearsal, a "
    "store with two manifests for one folder, each kind of folder that is refused, and "
    "internal review exports.",
)
# The second note of 2026-11-30 in ADR 0013: the id of a matter is asked as text before an
# export is written. In the order of the note.
# supervised-agent/tests/test_pilot_export_folders.py pins the behaviour.
MATTER_ID_NOTE = (
    "Note (2026-11-30): the id of a matter is asked as text before an export is written.",
    "The note above says that an export for a matter whose id is not one folder name is "
    "refused.",
    "As first built on that day, the guard asked the path that the id resolves to.",
    "`PM-A/`, `./PM-A`, `PM-A/.`, `PM-A//` and `x/../PM-A` all resolve to the folder of matter "
    "`PM-A`, which lies directly under the export root, so the guard let them pass.",
    "An export for a matter with such an id was written into the folder of matter `PM-A`, "
    "over the files that a stored manifest of that matter names, and both matters then had a "
    "manifest that names that folder.",
    "A review on the same day found it.",
    "**The guard.** The id itself is asked first: it has to be one folder name, and `.` and "
    "`..` are none.",
    "The export of a matter with another id is refused, and nothing is written.",
    # Corrected in place on 2026-12-01, when the API stopped doing so. The note of that day
    # names the sentence that stood here.
    "**Reach.** Until 2026-12-01 the API opened a matter under such an id (the note of that "
    "day).",
    "No route of the API reaches a matter with a slash in its id afterwards, so such an "
    "export is asked on the service and not over the API.",
    "**Tests.** `supervised-agent/tests/test_pilot_export_folders.py` holds the five ids.",
)
# The third note of 2026-11-30 in ADR 0013, in full: what is said of an approval of a store
# written before that day that no longer counts, and how the service tells it from one that a
# later change ended. In the order of the note.
# supervised-agent/tests/test_pilot_package_standing.py pins the behaviour.
EARLIER_RECIPE_NOTE = (
    "Note (2026-11-30): what is said of an approval of a store written before that day that no "
    "longer counts.",
    "The Consequences say that a final approval given on a matter in which a comment had been "
    "reopened no longer counts, and that a package prepared from it is no longer offered.",
    "Nothing in such a matter has to have changed after the approval.",
    "As first built, the room, the package route and the requester's status named a change all "
    'the same ("the matter changed after it was prepared"), and the export gate said that the '
    'approval "predates a later change decision or comment resolution".',
    "A review on the same day found it.",
    "**What is said now.** For such a matter that is `ready_for_delivery`, the room and the "
    'package route say "The package prepared earlier is no longer approved as the matter '
    'stands now."',
    "Its requester reads an explanation that begins with that sentence (ADR 0011, the note of "
    "2026-11-30 on a delivery that ended without a change).",
    'The export gate says of the approval that it "is bound to the reviewed state as it was '
    "computed until 2026-11-30, without the count of how often a comment was reopened; it has "
    'to be given again", also where the matter is `approved` or closed.',
    "**How it is told apart.** `PilotService._bound_by_the_earlier_recipe` asks whether the "
    "recipe in use until 2026-11-30 gives the stored hash for the matter as it is, and whether "
    "no comment was reopened after the event that recorded the approval or the package.",
    "Both recipes give one hash while no comment was ever reopened, so the hash alone does not "
    "tell an approval of the earlier recipe from one of today's after which a comment was "
    "resolved and reopened.",
    "That second matter did change, and it is told so: the room says that the matter changed "
    "after the package was prepared, and the gate that the approval predates a later change "
    "decision or comment resolution.",
    "**What does not change.** Which approval counts and which package is offered.",
    "The earlier recipe is computed to choose a sentence and for nothing else.",
    '**Corrected in place.** The Consequences said: "Unchanged: the stored state, the state '
    "machine, the export gate's checks and their wording, the events, "
    '`legal-workflow-controls.v1` and every schema."',
    "The gate has the one new wording named here, and its checks are unchanged.",
    "**Tests.** `supervised-agent/tests/test_pilot_package_standing.py` holds an approval, a "
    "package and an accepted package as a store written before the change holds them, the same "
    "package after a later reopening, and an approval of today's recipe after which a comment "
    "was resolved and reopened.",
    "`supervised-agent/tests/test_export_gate.py` holds the gate's two wordings.",
)
# What the Consequences of ADR 0013 said until that note. The note quotes it once, as what
# stood there, and the Consequences no longer say it.
THE_GATE_WORDING_AS_IT_WAS = (
    "Unchanged: the stored state, the state machine, the export gate's checks and their "
    "wording, the events, `legal-workflow-controls.v1` and every schema."
)
# F3 of the plan: the two states that show "In review" in one case each, where the spec says
# it and where its acceptance says it.
F3_EXCEPTION = (
    "There are two exceptions.",
    "Since 2026-11-23 a matter that stays ready for delivery after its delivery ended is shown "
    'as "In review", with its own explanation and nothing to accept ([ADR '
    "0011](../adr/0011-requester-vocabulary.md), note of that day).",
    "Since 2026-11-24 an approved matter from whose approval no package can be prepared is "
    'shown as "In review" as well, with its own explanation, and is not told that a package '
    "is being prepared (the same record, note of that day).",
    "Every pilot state maps to exactly one stage, except that `ready_for_delivery` shows "
    '"In review" while its delivery has ended and `approved` shows "In review" while no '
    "package can be prepared from the approval.",
    "`tests/test_requester_vocabulary.py` pins the six stage ids, the stage of every pilot "
    "state, the two exceptions and the core's words (ADR 0011).",
)
# The agent ships what git tracks or would add. `git ls-files` with these options lists both,
# by their path under the directory it runs in, and leaves out what a .gitignore or the
# machine's own exclude file names, such as a developer's .vscode/mcp.json. NUL ends each path.
# The agent's own test of the same thing, supervised-agent/tests/test_docs.py, cannot import
# this module, because it also runs in a standalone export of the agent. So the definitions
# in SHARED_WITH_THE_AGENT are written out in both files, and a test below requires the two
# copies to be the same.
GIT_LISTING = ("git", "ls-files", "--cached", "--others", "--exclude-standard", "-z")
# A hook or a wrapper script can export these to point git at another repository, index or
# object store. The question is about the checkout this directory is in, so git is asked
# without them.
GIT_REPOSITORY_VARIABLES = frozenset(
    {
        "GIT_DIR",
        "GIT_WORK_TREE",
        "GIT_INDEX_FILE",
        "GIT_COMMON_DIR",
        "GIT_OBJECT_DIRECTORY",
    }
)
# Where git cannot say, every directory is walked, hidden or not, except the ones a tool
# fills on the machine it runs on: version control data, virtual environments, installed
# packages, tool caches and the local pilot store. The walk cannot tell which files in
# them are shipped, and on a developer's machine they hold many that are not.
MACHINE_LOCAL_DIRECTORIES = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".pilot",
        ".playwright-mcp",
    }
)
# Which search answered. Git and the walk do not find the same files: the walk also finds a
# file git ignores, and it does not find a file git tracks inside a machine-local directory.
# So the search says which of them answered, and a guard that finds a file passes that on.
GIT_ANSWERED = "git listed the files it tracks or would add here"
GIT_NOT_ASKED = (
    "git could not be asked here (it is not installed, this is no checkout, or its command "
    "failed, as it does when its ownership check refuses a checkout that belongs to another "
    "user), so every directory outside the machine-local ones was walked; a file that git "
    "ignores is found that way too"
)
GIT_LISTED_NOTHING = (
    "git listed no file here, so every directory outside the machine-local ones was walked; "
    "a file that git ignores is found that way too"
)


def _git(root: Path, command: Sequence[str]) -> bytes | None:
    """What a git command prints when run in ``root``, or None if it cannot run or fails."""

    environment = {
        name: value for name, value in os.environ.items() if name not in GIT_REPOSITORY_VARIABLES
    }
    try:
        done = subprocess.run(command, cwd=root, env=environment, capture_output=True, check=False)
    except OSError:
        return None
    return done.stdout if done.returncode == 0 else None


def _walked(root: Path) -> list[str]:
    """Every file under ``root`` outside the machine-local directories, by its path."""

    found: list[str] = []
    for directory, subdirectories, files in os.walk(root):
        subdirectories[:] = [d for d in subdirectories if d not in MACHINE_LOCAL_DIRECTORIES]
        found += [Path(directory, name).relative_to(root).as_posix() for name in files]
    return found


def _files_named(
    root: Path, *names: str, listing: Sequence[str] = GIT_LISTING
) -> tuple[list[str], str]:
    """The files with one of these names that ``root`` ships, and which search answered.

    The files are given by their path under ``root``. In a git checkout they are the files
    git tracks or would add under ``root``, whether ``root`` is the repository or a
    directory in it. Where git cannot say, they are the files the walk finds: without a
    checkout, without git, when the command fails, as it does when git's ownership check
    refuses a checkout that belongs to another user, and when it lists nothing at all, as
    it does for a copy of the tree inside a directory that another checkout ignores. The
    second value is GIT_ANSWERED, GIT_NOT_ASKED or GIT_LISTED_NOTHING.
    """

    listed = _git(root, listing)
    if listed:
        paths = [os.fsdecode(path) for path in listed.split(b"\0") if path]
        answered = GIT_ANSWERED
    else:
        paths = _walked(root)
        answered = GIT_NOT_ASKED if listed is None else GIT_LISTED_NOTHING
    return sorted(path for path in paths if path.rsplit("/", 1)[-1] in names), answered


def _require_no_client_configuration(root: Path, listing: Sequence[str] = GIT_LISTING) -> None:
    """Fail if the search finds an ``mcp.json`` or ``.mcp.json`` under ``root``.

    The message names the files and says which search answered. A walk that finds no such
    file passes: a copy of the tree without git is a legitimate place to run the suite.
    """

    found, answered = _files_named(root, "mcp.json", ".mcp.json", listing=listing)
    if found:
        raise AssertionError(f"found {', '.join(found)}: {answered}")


SHARED_WITH_THE_AGENT = (
    "GIT_LISTING",
    "GIT_REPOSITORY_VARIABLES",
    "MACHINE_LOCAL_DIRECTORIES",
    "GIT_ANSWERED",
    "GIT_NOT_ASKED",
    "GIT_LISTED_NOTHING",
    "_git",
    "_walked",
    "_files_named",
    "_require_no_client_configuration",
)


def _definition(source: str, name: str) -> str:
    """One top-level assignment or function of a module, as it is written in ``source``.

    It runs from the line that starts with the name to the next line that starts a new
    top-level statement or comment. Read as text, so nothing of the module is imported.
    """

    match = re.search(
        rf"^(?:def {re.escape(name)}\(|{re.escape(name)} = ).*?(?=^[^\s)\]}}])",
        source,
        re.M | re.S,
    )
    if match is None:
        raise AssertionError(f"no top-level definition of {name}")
    return match.group(0).rstrip() + "\n"


def _function(source: str, name: str) -> str:
    """One function or method of a module as Python writes it back out.

    Its decorators, its signature and its statements, without comments and without the
    layout of the file. The module is parsed, not imported.
    """

    [found] = [
        node
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    return ast.unparse(found)


# A program that stands in for git: this interpreter, started without the site module and
# without its environment variables, so nothing of the machine is printed or read.
PYTHON = (sys.executable, "-I", "-S", "-c")
FAILS_AFTER_A_LISTING = "import sys; sys.stdout.write('docs/notes.md\\0'); sys.exit(128)"
# What git does in a checkout that belongs to another user and is not listed in
# safe.directory: it lists nothing, says why on standard error and exits with 128.
REFUSES_THE_CHECKOUT = (
    "import sys; sys.stderr.write('fatal: detected dubious ownership in repository\\n'); "
    "sys.exit(128)"
)


def _write(root: Path, *names: str) -> None:
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n", encoding="utf-8")


def _flat(text: str) -> str:
    return " ".join(text.split())


def _prose(text: str) -> str:
    """``text`` flattened, without the marker that starts each item of a list.

    A record is held in full by comparing this with the sentences of a tuple joined by one
    space, so no sentence of it can be changed, added or removed unseen.
    """

    return _flat(re.sub(r"^(?:- |\d+\. )", "", text, flags=re.M))


def _numbered_items(text: str) -> dict[str, str]:
    """Each numbered item that starts a line in ``text``, flattened, by its number."""

    parts = re.split(r"^(\d+)\. ", text, flags=re.M)
    return {number: _flat(item) for number, item in zip(parts[1::2], parts[2::2], strict=True)}


class OwnerChoicesTest(unittest.TestCase):
    """What the owner chose on 2026-11-20 is in the plan and in the records it confirms."""

    def test_the_plan_lists_the_four_choices(self) -> None:
        _, choices = _closing_sections()
        self.assertEqual(re.findall(r"^(\d+)\. ", choices, re.M), ["1", "2", "3", "4"])
        items = _numbered_items(choices)
        for number, (outcome, *words) in CHOICES.items():
            with self.subTest(number):
                self.assertTrue(items[number].startswith(outcome), items[number][:80])
                for phrase in words:
                    self.assertIn(phrase, items[number])
        # Said of the whole matter, this is false where an earlier version was approved.
        self.assertNotIn("the pilot keeps no approved or exportable assessment", items["2"])

    def test_each_confirmed_record_carries_its_confirmation(self) -> None:
        adr = ROOT / "docs" / "adr"
        for name, confirmation in CONFIRMED.items():
            with self.subTest(name):
                text = (adr / name).read_text(encoding="utf-8")
                confirmed = [
                    _flat(paragraph)
                    for paragraph in text.split("\n\n")
                    if paragraph.startswith("Confirmed:")
                ]
                self.assertEqual(confirmed, [confirmation])
                self.assertIn("- Status: Accepted\n", text)

    def test_the_triage_record_carries_its_amendment(self) -> None:
        # Choice 2 changed ADR 0010: its header says so, and Decision 9 holds the new rule.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        header = text.split("\n## Context\n", 1)[0]
        amended = [
            _flat(entry)
            for entry in re.split(r"^- ", header, flags=re.M)
            if entry.startswith("Amended:")
        ]
        self.assertEqual(
            amended,
            [
                "Amended: 2026-11-20: a withdrawn matter is reported `rejected` in the shared "
                "contract, not `approved` (owner choice of 2026-11-20); see Decision 9 and "
                "Consequences."
            ],
        )
        shared_contract = _numbered_items(_section(text, "Decision"))["9"]
        self.assertTrue(shared_contract.startswith("**Shared contract.**"))
        for words in DECISION_9:
            with self.subTest(words):
                self.assertIn(words, shared_contract)
        # The check reads text. It cannot tell how a closed matter is mapped when the code
        # runs, and the record claimed that once.
        self.assertNotIn("mapped by its state alone", shared_contract)

    def test_the_vocabulary_record_says_when_a_held_matter_stops_being_blocked(self) -> None:
        # ADR 0011, which choice 3 confirms, describes the contract value of a matter that
        # a charter exclusion or a blocked source holds. A decline, a duplicate and, since
        # choice 2, a withdrawal end it: `rejected` takes precedence over `blocked` (ADR
        # 0010, Decision 9), and the matter leaves triage.
        text = (ROOT / "docs" / "adr" / "0011-requester-vocabulary.md").read_text(encoding="utf-8")
        [blocked] = [
            _flat(entry)
            for entry in re.split(r"^- ", _section(text, "Context"), flags=re.M)
            if entry.startswith("**`blocked` means different things.**")
        ]
        for words in (
            "the pilot reports `blocked` for a matter that a charter exclusion or a blocked "
            "source holds, until the matter is declined, closed as a duplicate or withdrawn; "
            "it is then reported `rejected` ([ADR 0010](0010-triage-verbs.md), Decision 9).",
            "`complete_triage` refuses a held matter, so a matter held when it reaches triage "
            "stays there while it is held, or is closed in one of these three ways.",
        ):
            with self.subTest(words):
                self.assertIn(words, blocked)
        # The record said such a matter "stays there", as if nothing could close it.
        self.assertNotIn("reaches triage stays there.", blocked)
        ending = (
            "stays `blocked` in the contract until a new version removes the exclusion or "
            "the matter is withdrawn. Since 2026-11-20 a withdrawn matter is reported "
            "`rejected` ([ADR 0010](0010-triage-verbs.md), amended that day)."
        )
        self.assertTrue(blocked.endswith(ending), blocked[-len(ending) :])

    def test_the_removed_agent_configuration_stays_removed(self) -> None:
        # The plan says the file is removed; the agent's own tests say why it stays out.
        # No file of either name that git tracks or would add is anywhere in the agent, a
        # hidden directory included. A file git ignores, such as a developer's own
        # .vscode/mcp.json, is not shipped. Where git cannot say, every directory is
        # searched except the machine-local ones. That search also finds an ignored file
        # and misses a tracked one inside a machine-local directory, so a failure says
        # which search answered. The walk alone fails nothing.
        _require_no_client_configuration(ROOT / "supervised-agent")

    def test_both_suites_search_for_a_client_configuration_in_the_same_way(self) -> None:
        mine = Path(__file__).read_text(encoding="utf-8")
        agents = (ROOT / "supervised-agent" / "tests" / "test_docs.py").read_text(encoding="utf-8")
        for name in SHARED_WITH_THE_AGENT:
            with self.subTest(name):
                self.assertEqual(_definition(agents, name), _definition(mine, name))
        # What was compared is the list itself: the agent's text gives the names used here.
        written = _definition(agents, "MACHINE_LOCAL_DIRECTORIES")
        names = ast.literal_eval(written[written.index("{") : written.rindex("}") + 1])
        self.assertEqual(names, set(MACHINE_LOCAL_DIRECTORIES))
        self.assertIn(".git", names)
        # Each suite's guard is the shared helper, asked about the agent, and nothing else.
        # A guard that compares the files of the search itself still fails when a file
        # comes back, but is silent again about which search answered.
        for source, guard in (
            (
                agents,
                "def test_the_agent_ships_no_mcp_client_configuration():\n"
                "    _require_no_client_configuration(AGENT_ROOT)\n",
            ),
            (
                mine,
                "def test_the_removed_agent_configuration_stays_removed(self) -> None:\n"
                '    _require_no_client_configuration(ROOT / "supervised-agent")\n',
            ),
        ):
            name = guard[len("def ") : guard.index("(")]
            with self.subTest(name):
                self.assertEqual(_function(source, name), ast.unparse(ast.parse(guard)))
        self.assertEqual(
            _definition(agents, "AGENT_ROOT"), "AGENT_ROOT = Path(__file__).resolve().parents[1]\n"
        )

    @unittest.skipUnless(shutil.which("git"), "git is not installed")
    def test_in_a_checkout_the_search_asks_git_what_is_shipped(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            home = base / "home"
            home.mkdir()
            # The ignore rules of this checkout decide, not the configuration of the machine:
            # not the user's files, and not the system's (GIT_CONFIG_NOSYSTEM also keeps a
            # file named by GIT_CONFIG_SYSTEM from being read). Nor configuration handed
            # over in the environment. A count of 0 leaves every GIT_CONFIG_KEY_<n> and
            # GIT_CONFIG_VALUE_<n> pair unread, and GIT_CONFIG_PARAMETERS is what `git -c`
            # exports to the commands it starts. Some machines set such variables, for
            # example to rewrite URLs, and a core.excludesFile given that way would decide
            # what git lists here.
            isolated = {
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "config"),
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_COUNT": "0",
                "GIT_CONFIG_PARAMETERS": "",
            }
            # Variables that point git somewhere else must change nothing. With an object
            # store that does not exist, git would not find the checkout at all.
            elsewhere = {
                "GIT_DIR": str(base / "elsewhere.git"),
                "GIT_WORK_TREE": str(base),
                "GIT_INDEX_FILE": str(base / "elsewhere.index"),
                "GIT_COMMON_DIR": str(base / "elsewhere.git"),
                "GIT_OBJECT_DIRECTORY": str(base / "elsewhere.git" / "objects"),
            }
            # The agent is a directory of the checkout here, as in this repository.
            checkout = base / "checkout"
            agent = checkout / "agent"
            _write(
                agent,
                "README.md",
                "docs/.mcp.json",
                "docs/mcp.json.txt",
                "runtime/mcp.json",
                ".idea/.mcp.json",
                ".vscode/mcp.json",
                ".cursor/mcp.json",
                "node_modules/package/mcp.json",
            )
            _write(checkout, "mcp.json", "plugin/.mcp.json")
            (agent / ".gitignore").write_text(".idea/\n.vscode/\n", encoding="utf-8")
            shipped = [
                ".cursor/mcp.json",  # untracked and not ignored: git would add it
                ".idea/.mcp.json",
                "docs/.mcp.json",
                "node_modules/package/mcp.json",  # git decides here, not the list of names
                "runtime/mcp.json",
            ]
            with mock.patch.dict(os.environ, isolated):
                # Each command names its directory itself, so the set-up can only write
                # under the temporary directory. The checkout starts without the machine's
                # template, which could bring ignore rules.
                for directory, arguments in (
                    (checkout, ("init", "--quiet", "--template=")),
                    (checkout, ("add", "mcp.json", "plugin", "agent/README.md")),
                    (agent, ("add", ".gitignore", "docs", "runtime")),
                    # Tracked although its directory is ignored.
                    (agent, ("add", "--force", ".idea/.mcp.json")),
                ):
                    command = ("git", "-C", str(directory), *arguments)
                    self.assertIsNotNone(_git(directory, command), arguments)
                self.assertEqual(
                    _files_named(agent, "mcp.json", ".mcp.json"), (shipped, GIT_ANSWERED)
                )
                # The agent is the repository itself in a standalone export.
                self.assertEqual(
                    _files_named(checkout, "mcp.json", ".mcp.json"),
                    (
                        sorted(
                            [*(f"agent/{path}" for path in shipped), "mcp.json", "plugin/.mcp.json"]
                        ),
                        GIT_ANSWERED,
                    ),
                )
                with mock.patch.dict(os.environ, elsewhere):
                    self.assertEqual(
                        _files_named(agent, "mcp.json", ".mcp.json"), (shipped, GIT_ANSWERED)
                    )
                # A directory in no checkout: git is not allowed to look above it, says
                # so, and the walk answers. Nothing is ignored there, and the machine-local
                # directories are left out.
                plain = base / "plain"
                _write(plain, ".vscode/mcp.json", "node_modules/package/mcp.json")
                with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": str(base)}):
                    self.assertIsNone(_git(plain, GIT_LISTING))
                    self.assertEqual(
                        _files_named(plain, "mcp.json", ".mcp.json"),
                        ([".vscode/mcp.json"], GIT_NOT_ASKED),
                    )

    def test_without_git_the_search_walks_all_but_the_machine_local_directories(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            tree = base / "tree"
            _write(
                tree,
                "mcp.json",
                ".mcp.json",
                ".cursor/mcp.json",
                ".vscode/mcp.json",
                "docs/.hidden/.mcp.json",
                "docs/mcp.json.txt",
                "docs/notes.md",
                *(f"{skipped}/mcp.json" for skipped in sorted(MACHINE_LOCAL_DIRECTORIES)),
                "src/__pycache__/.mcp.json",
            )
            # Git is taken away by the command, so this does not need a machine without
            # git: a program that does not exist, one that fails with git's exit status
            # after it listed a file, one that refuses as git's ownership check does, and
            # one that lists nothing. The search says in each case that the walk answered,
            # and why.
            walked = [
                ".cursor/mcp.json",
                ".mcp.json",
                ".vscode/mcp.json",
                "docs/.hidden/.mcp.json",
                "mcp.json",
            ]
            for case, listing, answered in (
                (
                    "no such program",
                    (str(base / "git-is-not-installed"), *GIT_LISTING[1:]),
                    GIT_NOT_ASKED,
                ),
                ("fails after a listing", (*PYTHON, FAILS_AFTER_A_LISTING), GIT_NOT_ASKED),
                ("refuses the checkout", (*PYTHON, REFUSES_THE_CHECKOUT), GIT_NOT_ASKED),
                ("lists nothing", (*PYTHON, ""), GIT_LISTED_NOTHING),
            ):
                with self.subTest(case):
                    self.assertEqual(
                        _files_named(tree, "mcp.json", ".mcp.json", listing=listing),
                        (walked, answered),
                    )
        # What a reader of a failing guard is told when the walk answered.
        for sentence in (GIT_NOT_ASKED, GIT_LISTED_NOTHING):
            with self.subTest(sentence):
                self.assertIn(
                    "so every directory outside the machine-local ones was walked", sentence
                )
                self.assertIn("a file that git ignores is found that way too", sentence)
        self.assertTrue(GIT_NOT_ASKED.startswith("git could not be asked here ("))
        self.assertIn("its ownership check", GIT_NOT_ASKED)
        self.assertNotIn("walked", GIT_ANSWERED)

    def test_a_guard_that_finds_a_file_says_which_search_answered(self) -> None:
        # Git and the walk do not find the same files, so a failure names the search. Here
        # git refuses as its ownership check does, and the walk finds a file that the
        # agent's own .gitignore leaves out where git answers.
        refused = (*PYTHON, REFUSES_THE_CHECKOUT)
        with tempfile.TemporaryDirectory() as temporary:
            tree = Path(temporary) / "tree"
            _write(tree, "README.md", ".vscode/mcp.json", "node_modules/package/mcp.json")
            with self.assertRaises(AssertionError) as failure:
                _require_no_client_configuration(tree, refused)
            self.assertEqual(str(failure.exception), f"found .vscode/mcp.json: {GIT_NOT_ASKED}")
            # The walk alone fails nothing: a copy of the tree without git, or one git
            # refuses to answer for, passes while the walk finds no such file in it. The
            # file under node_modules is still there, and the walk does not look there.
            (tree / ".vscode" / "mcp.json").unlink()
            _require_no_client_configuration(tree, refused)
            _require_no_client_configuration(
                tree, (str(Path(temporary) / "git-is-not-installed"), "ls-files")
            )
            # Where git answers, the message says so. A command that lists two such files
            # stands in for it.
            lists_two = "import sys; sys.stdout.write('docs/mcp.json\\0README.md\\0.mcp.json\\0')"
            with self.assertRaises(AssertionError) as failure:
                _require_no_client_configuration(tree, (*PYTHON, lists_two))
            self.assertEqual(
                str(failure.exception), f"found .mcp.json, docs/mcp.json: {GIT_ANSWERED}"
            )


def _dated_notes() -> tuple[str, str, str, str, str, str, str]:
    """ADR 0011 up to its six dated notes, and each note, flattened.

    The notes stand after the decision and its confirmation and before the alternatives,
    the oldest one first, and a later note of the same day below the earlier one. Each runs
    to the next note or heading and includes its list.
    """

    text = (ROOT / "docs" / "adr" / "0011-requester-vocabulary.md").read_text(encoding="utf-8")
    days = re.findall(r"^Note \((\d{4}-\d{2}-\d{2})\):", text, re.M)
    assert days == ["2026-11-23", "2026-11-24"] + ["2026-11-30"] * 4, days
    before, after = text.split("\nNote (2026-11-23):", 1)
    assert "\nConfirmed: 2026-11-20," in before
    first, after = after.split("\nNote (2026-11-24):", 1)
    second, third, fourth, fifth, after = after.split("\nNote (2026-11-30):")
    sixth, rest = after.split("\n## ", 1)
    assert rest.startswith("Alternatives rejected\n"), rest[:40]
    assert "\n## " not in first + second + third + fourth + fifth
    return (
        _flat(before),
        _flat("Note (2026-11-23):" + first),
        _flat("Note (2026-11-24):" + second),
        _flat("Note (2026-11-30):" + third),
        _flat("Note (2026-11-30):" + fourth),
        _flat("Note (2026-11-30):" + fifth),
        _flat("Note (2026-11-30):" + sixth),
    )


class EndedDeliveryRecordsTest(unittest.TestCase):
    """What the records say a requester is shown where a state alone would mislead them.

    Once a delivery has ended (2026-11-23), while an approval gives no package
    (2026-11-24), in their matter list for a matter whose stored rows cannot be read
    (2026-11-30), and after a comment was put back into the state it had at an approval
    (2026-11-30, the owner's decision of 2026-11-25).
    """

    def assert_in_order(self, note: str, sentences: tuple[str, ...]) -> None:
        place = 0
        for sentence in sentences:
            with self.subTest(sentence):
                self.assertIn(sentence, note)
                # In the order of the record, so no sentence is counted for another place.
                self.assertGreaterEqual(note.find(sentence, place), place)
                place = note.find(sentence, place) + len(sentence)
        self.assertTrue(note.startswith(sentences[0]))

    def test_the_vocabulary_record_says_what_the_requester_is_shown(self) -> None:
        before, note, _, _, _, _, _ = _dated_notes()
        self.assert_in_order(note, ENDED_DELIVERY_NOTE)
        # The note changes what one state shows. It adds no stage: Decision 1 stands.
        self.assertIn("Every pilot state maps to one of the six", before)
        # What it said before the note of 2026-11-24 named a second state.
        self.assertNotIn("every other state shows the stage Decision 5 lists.", note)

    def test_the_vocabulary_record_says_what_an_approval_without_a_package_shows(self) -> None:
        before, earlier, note, _, _, _, _ = _dated_notes()
        self.assert_in_order(note, NO_PACKAGE_NOTE)
        # No stage is added for it either, and the earlier note keeps its own subject.
        self.assertIn("Every pilot state maps to one of the six", before)
        self.assertNotIn("package_can_be_prepared", earlier)
        # The wording that was decided against, because two of the four ways make it false,
        # is quoted once, to say so, and is not what the requester is shown.
        self.assertEqual(note.count("The approval no longer counts because the matter changed"), 1)

    def test_the_vocabulary_record_says_what_the_list_shows_for_an_unreadable_matter(
        self,
    ) -> None:
        before, first, second, note, _, _, _ = _dated_notes()
        self.assert_in_order(note, UNREADABLE_MATTER_NOTE)
        # No stage is added for it: the six stand, and the two earlier notes keep their
        # subjects. Each of them is older than the key this note names.
        self.assertIn("Every pilot state maps to one of the six", before)
        self.assertNotIn("requester_status_error", before + first + second)
        self.assertNotIn("Cannot be read", before + first + second)
        # The rule this note replaces is named as replaced, and is not stated as in force.
        self.assertNotIn("the list still stops", note)
        self.assertNotIn("the whole list stops", note)

    def test_the_vocabulary_record_says_that_an_ended_approval_stays_ended(self) -> None:
        before, first, second, unreadable, note, _, _ = _dated_notes()
        self.assert_in_order(note, ENDED_APPROVAL_NOTE)
        # In full, with the lead-in of each quoted sentence: where it stood and how many
        # sentences stood there.
        self.assertEqual(note.replace("- **", "**"), " ".join(ENDED_APPROVAL_NOTE))
        # The note stands below the other note of its day and keeps to its own subject.
        self.assertNotIn("Cannot be read", note)
        self.assertNotIn("ADR 0013", before + first + second + unreadable)
        # What the two earlier notes said of the way back is quoted in this note, each
        # sentence once, as what stood there. The earlier notes no longer say it.
        for sentence in THE_WAY_BACK_AS_IT_WAS:
            with self.subTest(sentence):
                self.assertEqual(note.count(sentence), 1)
                self.assertNotIn(sentence, first + second)
        # Each of them says where it was corrected, in the place of the old sentences.
        corrected = "(corrected on 2026-11-30; the note of that day on an approval that ended"
        self.assertEqual((first.count(corrected), second.count(corrected)), (1, 1))

    def test_the_vocabulary_record_says_that_its_known_limit_is_closed(self) -> None:
        before, first, second, unreadable, ended, note, _ = _dated_notes()
        self.assert_in_order(note, CLOSED_LIMIT_NOTE)
        # In full, with the lead-in of each quoted sentence and the heading it names.
        self.assertEqual(note.replace("- **", "**"), " ".join(CLOSED_LIMIT_NOTE))
        # The note stands below the other notes of its day and keeps to its own subject.
        self.assertNotIn("listed_documents_checked", before + first + second + unreadable + ended)
        self.assertNotIn("Cannot be read", note)
        # What the note of 2026-11-24 said of the limit is quoted in this note, each
        # sentence once, as what stood there. The earlier note no longer says it.
        for sentence in THE_LIMIT_AS_IT_WAS:
            with self.subTest(sentence):
                self.assertEqual(note.count(sentence), 1)
                self.assertNotIn(sentence, second)
        # The earlier note says where it was corrected, in the place of each old sentence.
        corrected = (
            "(corrected on 2026-11-30; the note of that day on the limit that is closed says "
            "what stood here)"
        )
        self.assertEqual((first.count(corrected), second.count(corrected)), (0, 3))
        self.assertEqual(note.count("**Corrected in place.** In the note of 2026-11-24,"), 1)

    def test_the_vocabulary_record_says_when_an_ended_delivery_names_no_cause(self) -> None:
        before, first, second, unreadable, ended, closed, note = _dated_notes()
        self.assert_in_order(note, NO_CAUSE_NOTE)
        # The note is held in full, so no sentence of it can be changed unseen.
        self.assertEqual(note.replace("- **", "**"), " ".join(NO_CAUSE_NOTE))
        # It stands below the other notes of its day and keeps to its own subject: the
        # explanation that names no cause and the answer the status receives are its own.
        earlier = before + first + second + unreadable + ended + closed
        self.assertNotIn("changed_after_package", earlier)
        self.assertNotIn("no longer approved as the matter stands now", earlier)
        # The explanation of the note of 2026-11-23 stands as that note gives it.
        self.assertIn(
            "no longer approved, because the matter changed after it was prepared.", first
        )

    def test_the_triage_record_says_that_approve_asks_the_scope_hold(self) -> None:
        # ADR 0010 owns the pilot scope hold. Its note of 2026-11-30 stands after the
        # decision and its confirmation, as the first dated note. The note of 2026-12-07,
        # the three of 2026-12-08 and the one of 2026-12-10 follow it and stand before the
        # alternatives.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"^Note \((\d{4}-\d{2}-\d{2})\):", text, re.M),
            ["2026-11-30", "2026-12-07", "2026-12-08", "2026-12-08", "2026-12-08", "2026-12-10"],
        )
        before, after = text.split("\nNote (2026-11-30):", 1)
        self.assertIn("\nConfirmed: 2026-11-20,", before)
        notes, rest = after.split("\n## ", 1)
        self.assertTrue(rest.startswith("Alternatives rejected\n"), rest[:40])
        note = notes.split("\nNote (2026-12-07):", 1)[0]
        self.assert_in_order(_flat("Note (2026-11-30):" + note), SCOPE_AT_APPROVAL_NOTE)
        # In full: what a matter inside the scope keeps is held with the rest.
        self.assertEqual(_prose("Note (2026-11-30):" + note), " ".join(SCOPE_AT_APPROVAL_NOTE))
        # The decision itself is as it was: the note adds no state and no triage verb.
        self.assertNotIn("listed_documents_checked", before)

    def test_the_triage_record_says_that_triage_holds_a_listed_document(self) -> None:
        # The note of 2026-12-07 records the owner's decision of 2026-12-01. It is held in
        # full, with the sentences on an older version as the note of 2026-12-08 left them.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        earlier, after = text.split("\nNote (2026-12-07):", 1)
        note = after.split("\nNote (2026-12-08):", 1)[0]
        self.assertNotIn("\n## ", note)
        self.assert_in_order(_flat("Note (2026-12-07):" + note), TRIAGE_HOLD_NOTE)
        self.assertEqual(_prose("Note (2026-12-07):" + note), " ".join(TRIAGE_HOLD_NOTE))
        # The sentence of the earlier note that the change made untrue is quoted in this
        # note once, as what stood there, and the earlier note no longer says it. The note
        # of 2026-11-30 says in its place since when it is no longer so.
        self.assertEqual(_flat(note).count(THE_TRIAGE_SENTENCE_AS_IT_WAS), 1)
        self.assertNotIn(THE_TRIAGE_SENTENCE_AS_IT_WAS, _flat(earlier))
        self.assertEqual(
            _flat(earlier).count(
                "`complete_triage` asked what it asked until 2026-12-07 (the note of that day)."
            ),
            1,
        )
        # The exclusion is worded in the record as the code words it.
        bridge = (ROOT / "supervised-agent" / "src" / "pilot" / "parent_bridge.py").read_text(
            encoding="utf-8"
        )
        self.assertIn(f'"{LISTED_DOCUMENT_EXCLUSION}"', bridge)
        # The decision itself is as it was: no state and no triage verb is added by it.
        self.assertNotIn("a listed matter document", _flat(text.split("\nNote (2026-11-30):")[0]))

    def test_the_triage_record_says_that_the_exclusion_is_asked_of_the_intake(self) -> None:
        # The first note of 2026-12-08 is held in full. The two notes on the characters of
        # a reason that nobody can read follow it.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        earlier, after = text.split("\nNote (2026-12-08):", 1)
        note = after.split("\nNote (2026-12-08):", 1)[0]
        self.assertNotIn("\n## ", note)
        self.assertEqual(_prose("Note (2026-12-08):" + note), " ".join(OLDER_STORE_NOTE))
        # What the note of 2026-12-07 said of an older version is quoted in this note once,
        # as what stood there, and no earlier part of the record says it any more. The note
        # of 2026-12-07 says in its place what is asked of such a version.
        for said in THE_OLDER_VERSION_AS_IT_WAS:
            with self.subTest(said):
                self.assertEqual(_flat(note).count(said), 1)
                self.assertNotIn(said, _flat(earlier))
        self.assertEqual(
            _flat(earlier).count(
                "**A version built before 2026-12-07** stores no exclusion for a document it "
                "lists."
            ),
            1,
        )
        # The place the note names is the one the service asks in.
        service = (ROOT / "supervised-agent" / "src" / "pilot" / "service.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(service.count("def _scope_exclusions(body: VersionBody)"), 1)
        self.assertEqual(service.count("self._scope_exclusions("), 3)

    def test_the_triage_record_names_a_known_limit_of_the_reasons(self) -> None:
        # The second note of 2026-12-08 is held in full. It recorded a limit and changed no
        # rule. The third note of that day closed the limit for the characters a fixed list
        # can name, so the second says what was counted until then.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        note = text.split("\nNote (2026-12-08):")[2]
        self.assertNotIn("\n## ", note)
        self.assertEqual(_prose("Note (2026-12-08):" + note), " ".join(KNOWN_LIMIT_NOTE))
        self.assertIn(
            "format characters (general category Cf, such as a zero-width space or a word "
            "joiner) and, from a fixed list, the other default-ignorable code points",
            _flat(_section(text, "Decision")),
        )
        # The place the note names is the one every reason and question is counted in.
        service = (ROOT / "supervised-agent" / "src" / "pilot" / "service.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(service.count("def _visible_length(text: str) -> int:"), 1)
        self.assertEqual(service.count("_visible_length("), 4)
        self.assertEqual(service.count("_require_visible_text("), 6)

    def test_the_triage_record_says_that_a_reason_nobody_can_read_does_not_count(self) -> None:
        # The third note of 2026-12-08 is held in full. It was the last dated note of the
        # record until the note of 2026-12-10 was added below it. It names the decision with
        # its day and the owner's decision it was taken under.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        note, rest = text.split("\nNote (2026-12-08):")[3].split("\nNote (2026-12-10):", 1)
        self.assertNotIn("\n## ", note)
        self.assertTrue(rest.split("\n## ", 1)[1].startswith("Alternatives rejected\n"))
        self.assertEqual(_prose("Note (2026-12-08):" + note), " ".join(UNREADABLE_NOTE))
        # What the second note said is quoted in the third once, as what stood there, and
        # no other part of the record says it any more.
        flat = _flat(text)
        for said in KNOWN_LIMIT_AS_IT_STOOD:
            with self.subTest(said[:50]):
                self.assertEqual(flat.count(said.strip('"')), 1)
                self.assertEqual(_flat("Note (2026-12-08):" + note).count(said), 1)
        # The code points the note names are the ones the list in the service holds: the
        # pattern is read out of the source and nothing of the pilot is run.
        named: set[int] = set()
        for first, last in re.findall(
            r"U\+([0-9A-F]{4,6})(?: to U\+([0-9A-F]{4,6}))?", UNREADABLE_NOT_COUNTED
        ):
            named.update(range(int(first, 16), int(last or first, 16) + 1))
        self.assertEqual(len(named), 29 + 33 + 2 + 6400 + 65534 + 65534)
        self.assertFalse(named & {0x09, 0x0A, 0x0D})
        service = (ROOT / "supervised-agent" / "src" / "pilot" / "service.py").read_text(
            encoding="utf-8"
        )
        [pattern] = [
            ast.literal_eval(node.value.args[0])
            for node in ast.parse(service).body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and [getattr(target, "id", None) for target in node.targets] == ["_UNREADABLE"]
        ]
        unreadable = re.compile(pattern)
        self.assertEqual(
            {point for point in range(0x110000) if unreadable.fullmatch(chr(point))}, named
        )
        # The count leaves the list out, and it is the one count: no other place of the
        # service reads the list.
        self.assertEqual(service.count("_UNREADABLE.sub("), 1)
        self.assertEqual(service.count("_UNREADABLE"), 3)

    def test_the_changelog_says_that_a_reason_nobody_can_read_does_not_count(self) -> None:
        # New entries go on top of their subsection: it stands above the entry that was the
        # first one until then. It is found by its text and not by its place, so a later
        # entry can stand on top of it.
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(UNREADABLE_ENTRY), 1)
        self.assertLess(fixed.index(UNREADABLE_ENTRY), fixed.index(NO_OFFER_ENTRY))
        # The entry names the code points the record names.
        for named in (
            "(U+0080 to U+009F)",
            "(U+E000 to U+F8FF, U+F0000 to U+FFFFD and U+100000 to U+10FFFD)",
            "U+000B, U+000C, U+001C to U+001F and U+0085",
        ):
            with self.subTest(named):
                self.assertIn(named, UNREADABLE_ENTRY)
                self.assertIn(named, " ".join(UNREADABLE_NOTE))

    def test_the_changelog_says_that_an_older_matter_is_held_as_well(self) -> None:
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(OLDER_STORE_ENTRY), 1)
        # The entry it corrects names it, and no longer says what the change made untrue.
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertEqual(changelog.count(TRIAGE_HOLD_ENTRY), 1)
        self.assertNotIn("keeps the exclusions it was built with:", changelog)

    def test_the_changelog_says_that_triage_holds_a_listed_document(self) -> None:
        release = _changelog_section("0.4.0")
        changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0]
        entries = changed.strip().splitlines()
        self.assertEqual(entries.count(TRIAGE_HOLD_ENTRY), 1)
        # New entries go on top of their subsection: it stands above the entry of the
        # change it builds on, which it names and which names it.
        [earlier] = [
            line
            for line in entries
            if line.startswith(
                "- Pilot: a final approval is refused where no delivery package could follow it. "
            )
        ]
        self.assertLess(entries.index(TRIAGE_HOLD_ENTRY), entries.index(earlier))
        self.assertNotIn("`complete_triage` asks what it asked,", earlier)

    def test_the_changelog_says_that_approve_refuses_where_no_package_could_follow(self) -> None:
        release = _changelog_section("0.4.0")
        changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0]
        opening = (
            "- Pilot: a final approval is refused where no delivery package could follow it. "
        )
        entries = changed.strip().splitlines()
        [entry] = [line for line in entries if line.startswith(opening)]
        # New entries go on top of their subsection: this one stands above the entry of the
        # change that was built before it.
        [earlier] = [
            line
            for line in entries
            if line.startswith("- Pilot: a comment whose state changed after a final approval ")
        ]
        self.assertLess(entries.index(entry), entries.index(earlier))
        place = 0
        for sentence in (
            "The owner decided it on 2026-11-25 and it was built on 2026-11-30.",
            "`approve` did not ask whether the matter is inside the pilot's scope; only "
            "`complete_triage` asked `pilot_scope_met`.",
            "`approve` now asks `pilot_scope_met` too.",
            "A matter under a scope hold is not approved, and the approver reads the hold as "
            "the failing evidence, in the evidence the room lists for `approve` and in the "
            "answer to the command (409 `transition_blocked`).",
            "The second case of the same limit is closed as well.",
            "`approve` asks it as a new piece of evidence, `listed_documents_checked`, through "
            "the one rule the review decision itself applies (`unverified_documents` in "
            "`supervised-agent/src/legal_ops.py`), and does not ask the export gate.",
            "The ways out are the ones that existed: `amend_matter` makes a version without "
            "the excluded input or the listed document, which the matter owner or the "
            "requester may run, or the matter is withdrawn.",
            "Nothing else in the state machine changes: no state and no transition is added, "
            "`complete_triage` asked what it asked until 2026-12-07 (the entry \"Pilot: triage "
            'holds a matter that lists a matter document"), and change decisions, specialist '
            "sign-offs, comments, `request_revision` and `resume_review` stay open on such a "
            "matter.",
            "The shared contract still reports a matter under a scope hold as `blocked`, and "
            "no schema changes.",
            "A matter inside the scope with no listed document is approved exactly as before:",
            "A store written before this change can hold a matter that was approved in one of "
            "the two cases.",
            'It stays `approved`: its requester still reads "In review", `prepare_delivery` '
            "stays refused, and a revision request, an amendment or a withdrawal moves it on;",
            "`approve` still does not ask the export gate, so a matter whose records name a "
            "comment that the store lost can still be approved and gets no package.",
        ):
            with self.subTest(sentence):
                self.assertIn(sentence, entry)
                self.assertGreaterEqual(entry.find(sentence, place), place)
                place = entry.find(sentence, place) + len(sentence)
        # The entry that recorded the limit as open names this one, and no longer says that
        # `approve` does not ask the scope.
        name = (
            "- Pilot: the requester is no longer told that a package is being prepared when "
            "none can be. "
        )
        [earlier] = [line for line in release.splitlines() if line.startswith(name)]
        self.assertEqual(
            earlier.count(
                'Since 2026-11-30 `approve` refuses such a matter, so only a store written '
                'before that day holds one in the last two of the four ways (the entry "Pilot: '
                'a final approval is refused where no delivery package could follow it").'
            ),
            1,
        )
        self.assertNotIn("`approve` does not ask `pilot_scope_met`", earlier)
        self.assertNotIn("One limit is recorded and not closed", earlier)

    def test_the_plan_names_the_two_exceptions(self) -> None:
        plan = (RESEARCH / "adaptation-plan.md").read_text(encoding="utf-8")
        spec = _flat(_section(plan, "F3. Requester status (built)"))
        place = 0
        for sentence in F3_EXCEPTION:
            with self.subTest(sentence):
                self.assertIn(sentence, spec)
                self.assertGreaterEqual(spec.find(sentence, place), place)
                place = spec.find(sentence, place) + len(sentence)
        # Without the exceptions the acceptance line is no longer true, and one alone is
        # no longer all of them.
        self.assertNotIn("Every pilot state maps to exactly one stage.", spec)
        self.assertNotIn("there is one exception", spec)
        self.assertNotIn('"In review" while its delivery has ended.', spec)


class ApprovalRecordTest(unittest.TestCase):
    """ADR 0013: what a final approval is bound to, and the owner's decision 5 of 2026-11-25.

    supervised-agent/tests/test_pilot_package_standing.py pins the behaviour. These pin the
    record of it, the index that lists it and the changelog entry.
    """

    def assert_in_order(self, text: str, sentences: tuple[str, ...]) -> None:
        place = 0
        for sentence in sentences:
            with self.subTest(sentence):
                self.assertIn(sentence, text)
                self.assertGreaterEqual(text.find(sentence, place), place)
                place = text.find(sentence, place) + len(sentence)

    def test_the_record_says_what_an_approval_is_bound_to_and_what_ends_it(self) -> None:
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        self.assertTrue(
            text.startswith(
                "# 0013. A final approval is bound to the reviewed state, and a comment's "
                "change of state ends it for good\n\n- Status: Accepted\n- Date: 2026-11-30\n"
            )
        )
        header = _flat(text.split("\n## Context\n", 1)[0])
        self.assertIn(
            "Records owner decision 5 of 2026-11-25: once the state of a comment changed after "
            "an approval, that approval and any package prepared from it stay ended. Built on "
            "2026-11-30.",
            header,
        )
        self.assertEqual(
            re.findall(r"^## (.+)$", text, re.M),
            ["Context", "Decision", "Consequences", "Alternatives rejected"],
        )
        decision = _section(text, "Decision")
        self.assertEqual(re.findall(r"^(\d+)\. ", decision, re.M), ["1", "2", "3", "4", "5", "6"])
        self.assert_in_order(_flat(decision), APPROVAL_DECISION)
        self.assert_in_order(_flat(_section(text, "Consequences")), APPROVAL_CONSEQUENCES)
        # The way back is recorded as what was decided against, and not as a rule in force.
        rejected = _flat(text.split("\n## Alternatives rejected\n", 1)[1])
        self.assertIn("**Leave the way back.**", rejected)
        self.assertIn("**Count the reopenings of every comment, zero included.**", rejected)
        # The record is held in full, part by part, so no sentence of it can be changed
        # unseen: the last item of the header, the Context, the Decision, the Consequences
        # up to the first dated note, and the alternatives. The notes have their own tests.
        self.assertTrue(header.endswith(" - " + " ".join(APPROVAL_NO_EARLIER_RECORD)), header)
        self.assertEqual(header.count(" - "), 4)
        self.assertEqual(_prose(_section(text, "Context")), " ".join(APPROVAL_CONTEXT))
        self.assertEqual(_prose(decision), " ".join(APPROVAL_DECISION))
        consequences = _section(text, "Consequences").split("\nNote (", 1)[0]
        self.assertEqual(_prose(consequences), " ".join(APPROVAL_CONSEQUENCES))
        self.assertEqual(
            _prose(text.split("\n## Alternatives rejected\n", 1)[1]),
            " ".join(APPROVAL_ALTERNATIVES),
        )

    def test_the_record_says_that_a_folder_a_manifest_names_is_never_written_again(self) -> None:
        # The note stands after the consequences and before the alternatives, as the first
        # dated note of the record, and the decision above it is as it was.
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        self.assertEqual(
            re.findall(r"^Note \((\d{4}-\d{2}-\d{2})\):", text, re.M),
            ["2026-11-30"] * 3 + ["2026-12-01"] * 2 + ["2026-12-07"] + ["2026-12-08"] * 2,
        )
        before, note, later, last = text.split("\nNote (2026-11-30):")
        self.assertIn("\n## Consequences\n", before)
        self.assertNotIn("\n## ", note)
        self.assert_in_order(_flat("Note (2026-11-30):" + note), EXPORT_FOLDERS_NOTE)
        self.assertEqual(_prose("Note (2026-11-30):" + note), " ".join(EXPORT_FOLDERS_NOTE))
        self.assertNotIn("delivery-2", before)
        # The note below it says how the id of a matter is asked, in full: every sentence
        # of it is held, so none can be changed unseen.
        self.assertNotIn("\n## ", later)
        second = _flat("Note (2026-11-30):" + later)
        self.assert_in_order(second, MATTER_ID_NOTE)
        self.assertEqual(second.replace("- **", "**"), " ".join(MATTER_ID_NOTE))
        # The third note and the notes of 2026-12-01 and 2026-12-07 below it are not this
        # test's subject.
        # The notes end where the alternatives begin.
        self.assertTrue(last.split("\n## ", 1)[1].startswith("Alternatives rejected\n"))

    def test_the_record_says_what_is_said_of_an_approval_of_an_older_store(self) -> None:
        # The third dated note of the record, held in full: what the room, the route, the
        # requester and the gate say of an approval that no longer counts although nothing
        # in the matter has to have changed, and how the service tells it apart.
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        before, _, _, last = text.split("\nNote (2026-11-30):")
        notes, rest = last.split("\n## ", 1)
        self.assertTrue(rest.startswith("Alternatives rejected\n"), rest[:40])
        # The notes of 2026-12-01 stand below it and have their own tests.
        third = notes.split("\nNote (2026-12-01):", 1)[0]
        note = _flat("Note (2026-11-30):" + third)
        self.assert_in_order(note, EARLIER_RECIPE_NOTE)
        self.assertEqual(note.replace("- **", "**"), " ".join(EARLIER_RECIPE_NOTE))
        # The sentence of the Consequences that the gate's new wording made untrue is quoted
        # in the note once, as what stood there, and the Consequences no longer say it.
        self.assertEqual(note.count(THE_GATE_WORDING_AS_IT_WAS), 1)
        self.assertNotIn(THE_GATE_WORDING_AS_IT_WAS, _flat(before))
        self.assertNotIn("_bound_by_the_earlier_recipe", before)

    def test_the_changelog_says_where_a_later_export_of_one_version_is_written(self) -> None:
        release = _changelog_section("0.4.0")
        changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0]
        opening = "- Pilot: a folder that a stored manifest names is never written again. "
        entries = changed.strip().splitlines()
        [entry] = [line for line in entries if line.startswith(opening)]
        # New entries go on top of their subsection: this one stands above the entry of the
        # change that was built before it.
        [earlier] = [
            line
            for line in entries
            if line.startswith("- Pilot: a final approval is refused where no delivery package ")
        ]
        self.assertLess(entries.index(entry), entries.index(earlier))
        self.assert_in_order(
            entry,
            (
                "The owner decided it on 2026-11-25 and it was built on 2026-11-30.",
                "A second package for the same version, after a revision request without a new "
                "version, a new final approval and a new `prepare_delivery`, wrote its files "
                "into that folder in place of the first, and the first manifest stayed in the "
                "store with the hashes of files that were gone.",
                "`export_internal_review` did the same in `internal-review/`.",
                "The first export of a kind for a version keeps the folder it had, so a matter "
                "that is exported once per version writes what it wrote before:",
                "A later export of that kind for the same version gets a folder of its own "
                "beside it, numbered in the order of preparation (`delivery-2`, `delivery-3`, "
                "`internal-review-2`), and its manifest names that folder.",
                "The room and the package route open the package that stands from the folder "
                "its manifest names, while it stands and after it was accepted.",
                "Nothing a stored manifest names is overwritten or deleted, and the rehearsal's "
                'check "package files match the stored manifest" compares each manifest with '
                "the files in its own folder.",
                "The folder a stored manifest names is now joined to the export root in one "
                "place, which follows `..`, an absolute path and a link first and takes only a "
                "folder of the matter under the export root.",
                "A manifest that names such a folder is answered as a manifest that cannot be "
                "read (422 `invalid_command`, the problem in the field `folder`) by the package "
                "route, by every view of the matter and by `verify`, and no file is opened.",
                "The same place refuses an export for a matter whose id is not one folder name, "
                "such as `..` or an id with a slash; for the id `..` the export was written "
                "beside the export root before.",
                "The id is asked as text, before a path is resolved: `PM-A/`, `./PM-A` and "
                "`x/../PM-A` resolve to the folder of matter `PM-A`, and the export of a matter "
                "with such an id was written into that folder before, over the files a stored "
                "manifest of matter `PM-A` names.",
                "`prepare_delivery` and `export_internal_review` read the stored manifests of "
                "the matter first, for the folders that are taken, and write nothing where one "
                "cannot be read;",
                "A store written before this change can hold two manifests that name one "
                "folder: both are kept as they are, the next package of that version gets the "
                "next number, and the check fails for the manifest whose files were replaced.",
                "No schema, no field of a manifest and no committed example changes.",
            ),
        )
        # The answer the API guide did not list has its own entry among the fixes.
        fixed = release.split("### Fixed", 1)[1].split("\n### ", 1)[0]
        listed = [
            line
            for line in fixed.splitlines()
            if line.startswith(
                "- `supervised-agent/docs/API.md` lists the answer 400 `pilot_error`. The pilot "
                "API gave that answer and the guide's table of answers to a refused request did "
                "not list it. "
            )
        ]
        self.assertEqual(len(listed), 1)
        # The route was made as strict as the row, and the entry says what it took before.
        self.assert_in_order(
            listed[0],
            (
                "A command is answered so before the actor is looked up, and nothing is written.",
                "The route refuses what the row says.",
                "Until 2026-11-30 it read `args` that was an empty list, `0`, an empty text or "
                "`false` as a command without arguments and dispatched it, and it took `true` "
                "as the revision for revision 1, so such a command ran on a matter at revision "
                "1.",
                "Each is now answered 400 `pilot_error`.",
                "A command without arguments may leave `args` out or send `null`, as before, "
                "and the row says so.",
            ),
        )

    def test_the_changelog_says_when_an_ended_delivery_names_no_cause(self) -> None:
        # The entry in full: where a delivery ended and nothing has to have changed in the
        # matter, nobody is told that it changed. It is found by its opening words, because
        # entries built later stand on top of it.
        # supervised-agent/tests/test_pilot_package_standing.py and test_pilot_comment_keys.py
        # pin the behaviour.
        [entry] = _fixed_entries("- Pilot: where a delivery ended and nothing has to have ")
        self.assertEqual(
            entry,
            "- Pilot: where a delivery ended and nothing has to have changed in the matter, "
            "nobody is told that it changed. "
            "A matter that stays `ready_for_delivery` after its delivery ended showed one "
            'reason in the room and on the package route, "The package prepared earlier is no '
            'longer approved: the matter changed after it was prepared.", and its requester '
            "read the same cause in the explanation. "
            "Two changes of 2026-11-30 end a delivery although nothing in the matter has to "
            "have changed after the package was prepared. "
            'Since the entry "Pilot: a comment whose state changed after a final approval ends '
            'that approval for good" a store written before that day can hold an approval and '
            "a package that are bound without the count of reopened comments, for a matter in "
            "which a comment had been reopened before. "
            'Since the entry "Pilot: a comment belongs to its matter" the gate holds a matter '
            "that lost a comment, which can have happened before its package was prepared. "
            "In the first case, and in the second while the reviewed state is the one the "
            'package was prepared on, the room and the route now say "The package prepared '
            'earlier is no longer approved as the matter stands now.", and the requester reads '
            '"In review" with the explanation "The package prepared earlier is no longer '
            "approved as the matter stands now. "
            'Legal has to work on the matter again before a package is ready for you." '
            "For such an approval of an older store the export gate no longer says that it "
            '"predates a later change decision or comment resolution". '
            'It says that the approval "is bound to the reviewed state as it was computed '
            "until 2026-11-30, without the count of how often a comment was reopened; it has "
            'to be given again". '
            "The service tells such a package or approval from one that a later change ended: "
            "the recipe in use until 2026-11-30 gives the stored hash for the matter as it is, "
            "and no comment was reopened after the package was prepared or the approval was "
            "given. "
            "Where one was, the room, the requester's explanation and the gate say what they "
            "said before, and so they do for every other matter whose delivery ended. "
            "Which approval counts and which package is offered does not change, and no stage, "
            "state or schema changes. "
            "Notes of 2026-11-30 in [ADR 0011](docs/adr/0011-requester-vocabulary.md) and [ADR "
            "0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) record it, and the "
            "second names the one sentence of that record that was corrected in place. "
            "The runbook says it in section 7 and in two rows of section 9, and the API guide "
            "where it describes the package route. "
            "Tests: `supervised-agent/tests/test_pilot_package_standing.py` reads the room, "
            "the route, the requester's status and list and the gate for an approval, a "
            "package and an accepted package as a store written before the change holds them, "
            "for the same package after a later reopening, and for an approval of today's "
            "recipe after which a comment was resolved and reopened; "
            "`supervised-agent/tests/test_pilot_comment_keys.py` reads them for a matter that "
            "lost a comment; `supervised-agent/tests/test_export_gate.py` holds the gate's two "
            "wordings and `tests/test_requester_vocabulary.py` the explanation.",
        )

    def test_the_changelog_says_what_an_event_that_names_no_comment_does(self) -> None:
        # The entry directly below the one that was built after it: a payload whose
        # `comment_id` is no text stops no request.
        # supervised-agent/tests/test_pilot_stored_rows.py pins the behaviour.
        fixed = _fixed_entries("- ")
        [later] = _fixed_entries("- Pilot: where a delivery ended and nothing has to have ")
        entry = fixed[fixed.index(later) + 1]
        self.assertEqual(
            entry,
            "- Pilot: an event payload that holds a list or an object under `comment_id` no "
            "longer stops a request. "
            'Since the entry "Pilot: a comment belongs to its matter" the export gate asks the '
            "events of a matter which comments were written, to recognise a comment the store "
            "lost. "
            "It counted what each `comment_added` and `change_decided` payload held under "
            "`comment_id`. "
            "A list or an object there, in a store edited by hand, raised a TypeError that "
            "nothing caught: on every reviewer's view of the matter in every state; on its "
            "requester's view and on that requester's whole matter list while the matter was "
            "approved or ready for delivery; and on the package route while it was ready for "
            "delivery. "
            'That contradicted the entry "Pilot: every stored row the pilot reads answers a '
            'worded error when it cannot be read", whose test requires that no request raises, '
            'and the entry "Pilot: a requester\'s matter list keeps the matters it can read". '
            "An event now names a comment only where its `comment_id` is text, as the "
            "application writes it. "
            "A payload that holds anything else there names no comment and stops no request. "
            "It stays what it was before the gate read it: a payload that no longer matches, "
            "which the chain check reports to the reviewers. "
            "Every view and the requester's list answer, the gate fails on the chain, and the "
            "package of a matter that is ready for delivery is refused (403 "
            "`permission_denied`). "
            "The table-driven test of `supervised-agent/tests/test_pilot_stored_rows.py` "
            "damaged `version` alone in an event payload, a field no request reads, so it "
            "passed. "
            "It now damages `comment_id` with it, and a second test puts a list, an object, a "
            "number and an empty list under `comment_id` of one event each and asks the list, "
            "the views, the package route and `pilot verify`.",
        )

    def test_the_index_lists_every_record_and_no_other(self) -> None:
        adr = ROOT / "docs" / "adr"
        files = sorted(path.name for path in adr.glob("[0-9][0-9][0-9][0-9]-*.md"))
        index = (adr / "README.md").read_text(encoding="utf-8")
        rows = re.findall(r"^\| \[(\d{4})\]\(([^)]+)\) \| (.+) \| (\w+) \|$", index, re.M)
        self.assertEqual([name for _, name, _, _ in rows], files)
        for number, name, _, _ in rows:
            with self.subTest(name):
                self.assertTrue(name.startswith(f"{number}-"))
                title = (adr / name).read_text(encoding="utf-8").splitlines()[0]
                self.assertTrue(title.startswith(f"# {number}. "), title)
        self.assertEqual(
            rows[-4:],
            [
                (
                    "0013",
                    APPROVAL_RECORD,
                    "A final approval is bound to the reviewed state, and a comment's change "
                    "of state ends it for good",
                    "Accepted",
                ),
                (
                    "0014",
                    REOPEN_RECORD,
                    "A reviewer reopens the review of an approved matter directly",
                    "Accepted",
                ),
                (
                    "0015",
                    LEDGER_RECORD,
                    "A second ledger format closes a request without completion",
                    "Accepted",
                ),
                (
                    "0016",
                    DIGEST_RECORD,
                    "One canonical form for digests, and a share approval counts only for the "
                    "request it was given for",
                    "Accepted",
                ),
            ],
        )

    def test_the_changelog_says_what_changed_and_what_a_store_written_before_it_needs(
        self,
    ) -> None:
        release = _changelog_section("0.4.0")
        changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0]
        opening = (
            "- Pilot: a comment whose state changed after a final approval ends that approval "
            "for good. "
        )
        [entry] = [line for line in changed.splitlines() if line.startswith(opening)]
        self.assert_in_order(
            entry,
            (
                "The owner decided it on 2026-11-25 and it was built on 2026-11-30.",
                "Of a comment that was reopened, the reviewed state now also covers how often "
                "that happened (`reopen_count`).",
                "Resolved after an approval, a comment gets back to open only by being "
                "reopened, and reopened after an approval it is counted at once, so in both "
                "orders the approval and a package prepared from it stay ended.",
                "A new final approval is needed, and a new `prepare_delivery` after it:",
                "The earlier approver assigned again still brings back an approval that "
                "stopped counting because another final approver was assigned, since that "
                "changes nothing in the review record, and an answer to a comment still ends "
                "nothing.",
                "The count is left out while it is zero, so the reviewed state of a matter in "
                "which no comment was ever reopened is the same hash as before, byte for byte:",
                "The second script reopens a comment at B34, before its final approval, so a "
                "fresh run binds that approval and its package to another hash than a run "
                "before this change.",
                "No committed file changes with it:",
                "A store written before this change: a final approval given on a matter in "
                "which a comment had been reopened no longer counts and has to be given again, "
                "and a package prepared from it is no longer offered.",
                "A package whose delivery was accepted stays open, and a matter in which no "
                "comment was ever reopened is not affected.",
                "[ADR 0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) records "
                "the binding and the rule, which no record owned before.",
            ),
        )
        # The two entries that described the way back name this one where they did.
        pointer = (
            'since then it does not (the entry "Pilot: a comment whose state changed after a '
            'final approval ends that approval for good").'
        )
        for name in (
            "- Pilot: the requester is no longer told that a package is being prepared when "
            "none can be. ",
            "- Pilot: the requester is no longer told to accept a delivery that has ended. ",
        ):
            with self.subTest(name):
                [entry] = [line for line in release.splitlines() if line.startswith(name)]
                self.assertEqual(entry.count(pointer), 1)


# The entries of 2026-12-01 on what a second reading of the review fixes found, each in
# full. supervised-agent/tests pin the behaviour: test_pilot_stored_rows.py the effort,
# test_export_gate.py the gate's wording, and the three tests the last entry names.
EFFORT_ENTRY = (
    "- Pilot: "
    "`true` or `false` as `effort_minutes` no longer breaks the event chain of a matter. "
    "The pilot API records the minutes of effort a request declares with the event it writes, "
    "for `POST /pilot/api/matters` and for a command, where they are an integer from 0 to 1440, "
    "and leaves any other value out. "
    "It took `true` and `false` for such integers, because Python counts them as 1 and 0. "
    "The event was then hashed over the JSON value `true` or `false` while the store kept the "
    "integer 1 or 0, and the chain check, which reads the stored row, failed at that event from "
    "then on. "
    "The request was answered 201 or 200, the chain of the matter failed verification with "
    '"event_hash mismatch", the export gate failed on `audit_chain_verified` so that no export '
    "could follow, and nothing repairs an event. "
    'The entry "`supervised-agent/docs/API.md` lists the answer 400 `pilot_error`" closed this '
    "for `expected_revision` and left it open for `effort_minutes` in the same body. "
    "Both values are now left out like every other value that is no such integer: the request is "
    "served, its event records no effort and the chain verifies. "
    "The review room never sent either. "
    "`supervised-agent/docs/API.md` says which values are recorded. "
    "Test: "
    "`supervised-agent/tests/test_pilot_stored_rows.py` opens a matter and sends a command with "
    "`true`, `false`, a text, a fraction and a number on either side of the range, and reads the "
    "stored events, the chain and the gate."
)
GATE_WITHOUT_A_HASH_ENTRY = (
    "- Pilot: the export gate no longer says of a final approval without a reviewed state that "
    "it was given under the earlier recipe. "
    'Since the entry "Pilot: where a delivery ended and nothing has to have changed in the '
    'matter" the gate has two wordings for a final approval that is not bound to the reviewed '
    "state as it is. "
    'It says that the approval "is bound to the reviewed state as it was computed until '
    "2026-11-30, without the count of how often a comment was reopened; it has to be given "
    'again" where the hash of the approval is the one the service gives it as the earlier '
    "recipe's, and that it \"predates a later change decision or comment resolution\" in every "
    "other case. "
    "The gate compared the two hashes as they were. "
    "The application writes a reviewed state with every final approval, so only a store edited "
    "by hand holds one without, and the service never gives the gate an earlier hash for it. "
    "The gate then compared nothing with nothing and said the first sentence of an approval that "
    "is bound to no reviewed state at all. "
    "It now says that sentence only where the service gave a hash, and such an approval reads "
    '"predates a later change decision or comment resolution", as it did until 2026-11-30. '
    "The approval did not count before and does not count now. "
    "`supervised-agent/tests/test_export_gate.py` holds the case."
)
THREE_TESTS_ENTRY = (
    "- Three tests of 2026-11-30 said more than they held, or held more than they said. "
    'The test of the entry "Pilot: an event payload that holds a list or an object under '
    '`comment_id` no longer stops a request" ran `pilot verify` on a store without the matter of '
    "the first script. "
    'There `verify` stops on "unknown matter PM-ROUTINE-001" before it reads a payload, so the '
    "assertions on it could not fail for the payload. "
    "The test now runs `verify` on a store that holds the three scripted matters, each at the "
    "end of its script, and requires the report, no traceback and the event chain of the matter "
    "as the failing check. "
    "No test held from which event the sentence for a package of an older store is asked: the "
    "test of a later reopening reopens the comment after the approval and after the package, so "
    "it cannot tell the two events apart. "
    "`supervised-agent/tests/test_pilot_package_standing.py` now holds a package that was "
    "prepared after a comment had been reopened and resolved again since the approval, as a "
    "store written before 2026-11-30 can hold it. "
    'The room, the route and the requester are told "The package prepared earlier is no longer '
    'approved as the matter stands now.", because nothing changed after the package was '
    'prepared, and the gate says that the approval "predates a later change decision or comment '
    'resolution", because a comment was reopened after it. '
    "The runbook's paragraph on the rehearsal's check for lost comments was held as the end of "
    "section 2, so a paragraph added after it failed the test although the held paragraph was "
    "unchanged. "
    "It is now held as one paragraph of that section, in full. "
    "No behaviour changes with these three."
)


class SecondReadingTest(unittest.TestCase):
    """The owner's "go, everything included" of 2026-12-01, item 1: the second reading."""

    def test_the_changelog_says_what_the_second_reading_found(self) -> None:
        fixed = _fixed_entries("- ")
        for entry in (EFFORT_ENTRY, GATE_WITHOUT_A_HASH_ENTRY, THREE_TESTS_ENTRY):
            with self.subTest(entry[:60]):
                self.assertEqual(fixed.count(entry), 1)
        # New entries go on top of their subsection: the three stand above the entry of
        # 2026-11-30 that was the first one until then.
        [earlier] = _fixed_entries("- Pilot: where a delivery ended and nothing has to have ")
        for entry in (EFFORT_ENTRY, GATE_WITHOUT_A_HASH_ENTRY, THREE_TESTS_ENTRY):
            self.assertLess(fixed.index(entry), fixed.index(earlier))


# The note of 2026-12-01 in ADR 0013 on the id of a new matter, in full, and its changelog
# entry. supervised-agent/tests/test_pilot_matter_ids.py pins the behaviour.
NEW_MATTER_ID_NOTE = (
    "Note (2026-12-01): a matter is opened only under an id that is one folder name.",
    "The owner decided it on 2026-12-01.",
    "The notes of 2026-11-30 refuse an export for a matter whose id is not one folder name.",
    "Such a matter could still be opened: the API took any text as the id of a new matter, and "
    "the matter could then never be exported.",
    "**The rule.** The id of a new matter is one folder name of 1 to 64 characters, made of the "
    "letters A to Z and a to z, the digits, the hyphen, the underscore and the dot.",
    "It begins with a letter or a digit and does not end with a dot.",
    "An id that is left out or empty is made by the service, as before (`PM-` and eight "
    "characters).",
    "**Why it asks more than one folder name.** The folder has to be the same folder on every "
    "file system the pilot runs on and its back-up is copied to.",
    "A backslash or a colon is part of a folder name on one platform and separates folders or "
    "drives on another.",
    "A control character cannot be shown in a report or typed again.",
    "A file system can store a letter outside A to Z in two forms and take two spellings for one "
    "name.",
    "A dot or a space at the end is dropped by some, so two ids would name one folder.",
    "A name that begins with a dot is hidden, and one that begins with a hyphen reads as an "
    "option on a command line.",
    "A file system limits the length of a folder name: an id of 300 characters opened a matter "
    "whose export then failed with an error of the operating system that nothing caught, and 64 "
    "characters are well inside every such limit.",
    "**Upper and lower case.** An id that differs from the id of a matter in the store only in "
    "upper and lower case is refused as an id that exists is (422 `invalid_command`).",
    "Where the file system ignores case the two would share one export folder, and the export of "
    "one matter would be written over the files a manifest of the other names.",
    "**One place.** `is_one_folder_name` in `supervised-agent/src/pilot/service.py` is what the "
    "export guard asks of the id as text.",
    "`new_matter_id_problem` beside it asks that and the rest of the rule of the id of a new "
    "matter.",
    "`PilotService.create_matter` is the one way a matter is opened: the route of the API, the "
    "script runner and the command line that runs a script all open a matter through it.",
    "**The answer.** 400 `pilot_error`, the answer to a request body the route cannot take as it "
    "is, with a message that says the rule and repeats nothing of the id.",
    "It is given before the actor is looked up, and nothing is written.",
    "A value that is not text is answered so too.",
    "Until this day a number was stored as text and broke the event chain of the new matter, and "
    "a list or an object raised an error that nothing caught.",
    "**A store written before 2026-12-01** keeps a matter it holds under another id.",
    "The matter is listed, read and worked on as before.",
    "The export guard asks what it asked: an export for a matter whose id is not one folder name "
    "stays refused, and a matter whose id is one folder name, though not one a new matter may "
    "have, is exported as before.",
    "**Not refused.** A name that only Windows reserves, such as `CON` or `NUL`.",
    "The runbook runs the pilot from a POSIX shell, where these are ordinary folder names.",
    "**Corrected in place.** The note of 2026-11-30 on the id said under Reach:",
    '"The API opens a matter under such an id, as before."',
    "It now says that the API did so until 2026-12-01.",
    "**Unchanged.** The export guard, the folder of every export, every stored matter, the ids "
    "of the three scripts and of the room, the state machine and every schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_matter_ids.py` holds each kind of id that is "
    "refused, by every way a matter is opened, the ids that are taken, the rule on upper and "
    "lower case and a store that already holds such a matter.",
)
THE_REACH_AS_IT_WAS = "The API opens a matter under such an id, as before."
NEW_MATTER_ID_ENTRY = (
    "- Pilot: a matter is opened only under an id that is one folder name. "
    "The owner decided it on 2026-12-01. "
    "The id of a matter is the first part of the folder its exports are written into. "
    "Until then the API took any text as the `matter_id` of a new matter. "
    'Since the entry "Pilot: a folder that a stored manifest names is never written again" an '
    "export for a matter whose id is not one folder name is refused, so such a matter could be "
    "opened and then never exported. "
    "It is no longer opened. "
    "The id of a new matter is one folder name of 1 to 64 characters, made of the letters A to Z "
    "and a to z, the digits, the hyphen, the underscore and the dot; it begins with a letter or "
    "a digit and does not end with a dot. "
    "`POST /pilot/api/matters` answers any other id 400 `pilot_error`, with a message that says "
    "the rule and repeats nothing of the id, before the actor is looked up, and nothing is "
    "written. "
    "The rule asks more than one folder name, so that the folder is the same on every file "
    "system the pilot runs on and its back-up is copied to: no separator of another platform (a "
    "backslash, a colon), no space, no control character, no letter outside A to Z, which a file "
    "system can store in two forms, no dot at the end, which some drop, no dot or hyphen at the "
    "start, and no more than 64 characters. "
    "A value that is not text is refused as well: a number was stored as text and broke the "
    "event chain of the new matter, and a list or an object raised an error that nothing caught. "
    ""
    "An id of 300 characters opened a matter whose export failed with an error of the operating "
    "system that nothing caught. "
    "An id that differs from the id of a stored matter only in upper and lower case is answered "
    "422 `invalid_command`, as an id that exists is, because the two would share one export "
    "folder where the file system ignores case. "
    "An id that is left out or empty is made by the service, as before. "
    "Every way a matter is opened goes through `PilotService.create_matter`, which asks the "
    "rule: the route, the script runner and `run-segment`. "
    "The export guard asks the first part of the rule in the same place (`is_one_folder_name`), "
    "as before. "
    "A store written before 2026-12-01 keeps a matter it holds under another id, and its export "
    "stays refused where the id is not one folder name. "
    "The ids of the three scripts, of the room (`PM-UI-` and the time) and of the service (`PM-` "
    "and eight characters) are taken as before, and no schema and no committed example changes. "
    "A note of 2026-12-01 in [ADR 0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) "
    "records the rule and its reasons and names the sentence of the note of 2026-11-30 that was "
    "corrected in place. "
    "The runbook says it in section 7 and in a row of section 9, and the API guide in the row on "
    "400 `pilot_error` and in a paragraph on the id. "
    "Tests: "
    "`supervised-agent/tests/test_pilot_matter_ids.py`."
)


# ADR 0014, which records the owner's decision of 2026-12-01 on `reopen_review`, built on
# 2026-12-07. The tuples hold the record in full, part by part and in its order, then the
# note of that day in ADR 0013 and the changelog entry.
REOPEN_RECORD = "0014-reopen-review.md"
REOPEN_HEADER = (
    "Status: Accepted Date: 2026-12-07 Records the owner's decision of 2026-12-01: one new "
    "command, `reopen_review`, from `approved` and from `ready_for_delivery` to `review`.",
    "Built on 2026-12-07.",
    "Follows [ADR 0013](0013-approval-bound-to-the-reviewed-state.md), which ends a final "
    "approval for good once the state of a comment changed after it.",
)
REOPEN_CONTEXT = (
    "Since 2026-11-30 a comment written, resolved or reopened after a final approval ends that "
    "approval for good, and a package prepared from it (ADR 0013).",
    "`approve` is open from `review` alone.",
    "Without a new version, the only way back to `review` was a revision request: "
    "`request_revision` has to name an open comment and moves the matter to `revision_requested`, "
    "the matter owner answers the comment and runs `submit_revision`, and a reviewer runs "
    "`resume_review`.",
    "Where nothing has to be revised, that is four commands before the approval can be given "
    "again, and a comment has to be open for them.",
    "A note that was open at the approval and was resolved afterwards is the plain case.",
    "The approval ended and no comment is open, so a reviewer had to reopen the note or write a "
    "new comment only to have something a revision request could name.",
    "The runbook recorded this as the way to go.",
)
REOPEN_DECISION = (
    "**One command.** `reopen_review` moves a matter from `approved` and from "
    "`ready_for_delivery` to `review`.",
    "No state is added.",
    "**Who.** The roles that may request a revision: the matter owner, a specialist reviewer and "
    "the final approver, each on a matter they are assigned to.",
    "**A reason.** At least 20 visible characters, asked as a new piece of evidence, "
    "`reopening_reason_recorded`.",
    "It is counted as the reasons of the triage verbs and of a withdrawal are: a run of "
    "whitespace counts as one character, and invisible characters are not counted.",
    "The reason is kept as typed, with runs of whitespace collapsed to one space.",
    "A value that is not text counts as no reason.",
    "A reason that is too short is answered 409 `transition_blocked` with the count.",
    "**Whether or not the approval still counts.** The command asks nothing about the approval or "
    "the package.",
    "A reviewer may have another reason to look again before delivery.",
    "**The approval, the sign-offs and the package.** The command does to them what "
    "`request_revision` does.",
    'Every final approval of the matter is cancelled in the decision record, with "review '
    'reopened by" and the actor as the reason.',
    "So every way back to a state in which `approve` is open still cancels the approvals before "
    "it.",
    "The assessment of the version gets a review decision in the same step and is no longer "
    "approved or exportable.",
    "It reads `needs_review`, where a revision request writes `revision_requested`, because no "
    "revision was requested.",
    "A specialist sign-off is left as it is: it is bound to the version and its content, which do "
    "not change.",
    "A package that was prepared stays stored with its files and is no longer offered.",
    "**One event.** `review_reopened`, with the actor, the role and the reason as its note, and "
    "in its payload the version, the state the matter left and the number of approvals cancelled.",
    "Nothing else changes: no version, no comment and no assignment, and no row is added to the "
    "decision record.",
    "**From `review` the existing commands apply.** A comment is written or resolved, a change is "
    "decided again, a specialist signs off, a revision is requested or the final approval is "
    "given.",
    "After the approval `prepare_delivery` writes the new package into a folder of its own "
    "(`delivery-2` for the second package of a version).",
    "**Not open elsewhere.** The command is refused in every other state.",
    "A closed matter accepts no command, so a delivery that was accepted is not reopened.",
    '**What is shown.** The requester reads "In review" with the explanation of that stage, and '
    "does not read the reason.",
    "The room offers the command where it offers `request_revision`, with a form for the reason.",
    "Where the review was reopened after a package was prepared, the room and the package route "
    'say "The package prepared earlier is no longer approved: the review was reopened after it '
    'was prepared." That sentence is said where the reopening is what took the matter out of the '
    "delivery of its latest package.",
    "Where a revision request or a new version did, the sentence on a matter that changed stays.",
    "**The parent ledger and the shared contract.** No event type and no value is added to a v1 "
    "format.",
    "The parent's service-event ledger has no event for a revision request or a resumed review: "
    "its lifecycle has no way back from an approval, so such a cycle is folded into the working "
    "state and the approval is reported once, at the latest final approval.",
    "The reopening is carried in the same way, by no event, and its effort travels with the next "
    "reported event.",
    "In `legal-workflow-controls.v1` a revision request and a resumed review are audit events "
    "with the pilot's event type, which the schema takes as any text, and the reopening is one "
    "more.",
    "The review state follows the pilot state: `pending_review` after the reopening and "
    "`approved` after the new approval.",
)
REOPEN_CONSEQUENCES = (
    "Where nothing has to be revised, one command leads to a new approval: a reviewer runs "
    "`reopen_review`, the final approver approves, and the matter owner prepares the new package.",
    "No comment has to be reopened or written for it.",
    "`request_revision` is unchanged.",
    "It stays the way where the matter owner has to answer a comment before the review goes on.",
    "Until the new approval is given, the parent outcome view still shows the request as "
    "approved, from the approval that was cancelled, as it does after a revision request on an "
    "approved matter.",
    "The parent's own `reopened` follows a completed request only and is not used, so the "
    "parent's reopen count stays zero.",
    "The pilot's measures count the effort after a reopening as review effort and count no "
    "revision.",
    "No scenario script uses the command.",
    "The three scripts and the dated rehearsal of 2026-10-06 are unchanged, and a fresh rehearsal "
    "passes the same checks with the same steps.",
    "Corrected in place in other records, because the command made them untrue.",
    '[ADR 0010](0010-triage-verbs.md) said under Consequences: "The blocked-matter test now tries '
    '19 commands as each actor".',
    "It now says that the test tried 19 then and tries 20 since 2026-12-07.",
    'In [ADR 0011](0011-requester-vocabulary.md), the note of 2026-11-23 said under "Why '
    '`in_review`": "The state machine has two transitions from `ready_for_delivery`." and "The '
    "other is `request_revision`, for the matter owner, a specialist reviewer or the final "
    'approver, and it leads to `revision_requested`, which is `in_review` already." The same note '
    'said under "The status follows the delivery, not a stored flag" that after a change to a '
    'comment "a package is offered only after a revision request or a new version, a review and a '
    'new approval".',
    "Both places now name the reopened review as well.",
    "The note of 2026-12-07 in ADR 0013 names the sentences of that record and of the runbook "
    "that were corrected.",
    "Tests: `supervised-agent/tests/test_pilot_reopen_review.py` holds the command over the API "
    "from both states for each role, the reason, the approval, the sign-offs and the package, a "
    "new approval and a new package, every other state, the transition table, the parent outcome "
    "view and the contract.",
    "The form is in `supervised-agent/tests/test_review_room_browser.py`, and "
    "`tests/test_research_docs.py` pins this record and its row in the index.",
)
REOPEN_ALTERNATIVES = (
    "**Open `approve` from `approved` and `ready_for_delivery`.** A new approval would then be "
    "given beside one that still stands in the decision record.",
    "The rule that every way back to a state in which `approve` is open cancels the earlier "
    "approval would no longer hold, and the service relies on it to tell which approval is the "
    "latest.",
    "**A revision request that names no comment.** The matter would still pass through "
    "`revision_requested` and wait for the matter owner to submit a revision in which nothing was "
    "revised.",
    "**Report the reopening to the parent ledger as `reopened`.** The parent allows that event "
    "only after `completed` and counts it as a completed request that was reopened.",
    "A pilot matter whose review is reopened was not completed.",
    "**Write `revision_requested` on the assessment**, as a revision request does.",
    "The assessment would say that a revision was requested when none was.",
)
REOPENED_REVIEW_NOTE = (
    "Note (2026-12-07): a reviewer can reopen the review of an approved matter directly.",
    "The owner decided it on 2026-12-01, and [ADR 0014](0014-reopen-review.md) records the "
    "command, `reopen_review`.",
    "This record ends an approval for good once the state of a comment changed after it, and it "
    "named a revision request as the way to a new one.",
    "A revision request has to name an open comment and sends the matter through "
    "`revision_requested`, the matter owner's answer and `submit_revision`, and `resume_review`.",
    "Where nothing has to be revised, for example after a note was resolved once the approval was "
    "given, a reviewer had to reopen a comment or write one first.",
    "**The way to a new approval.** A reviewer runs `reopen_review` with a reason, from "
    "`approved` or from `ready_for_delivery`, and the matter is in `review`.",
    "The final approval is given there, and `prepare_delivery` follows.",
    "No comment has to be open, and the matter owner has nothing to answer or submit.",
    "A revision request stays the way where something has to be revised.",
    "**What does not change.** Which approval counts, what the reviewed state covers, and that a "
    "comment's change of state ends an approval for good.",
    "`reopen_review` brings no approval back.",
    "It cancels every final approval of the matter in the decision record, as a revision request "
    "does, so every way back to a state in which `approve` is open still cancels the approvals "
    "before it, and the approval that follows is a new one.",
    "**The package.** A package that was prepared before the reopening stays stored and is no "
    "longer offered.",
    'The room and the package route say "The package prepared earlier is no longer approved: the '
    'review was reopened after it was prepared." The new package of the same version is written '
    "into a folder of its own, as the first note of 2026-11-30 says.",
    '**Corrected in place.** The Context said: "An approved matter gets there only through a '
    "revision request or a new version, and each of them cancels the final approval in the "
    'decision record." The Consequences said: "A reviewer requests a revision that names an open '
    "comment, the matter owner answers it and submits the revision, and a new final approval and "
    'a new package follow." Both now name the reopened review.',
    'The runbook said in section 7 that from a matter that stays `ready_for_delivery` "a reviewer '
    'requests a revision", and in three rows of section 9 that a reviewer runs or starts with '
    "`request_revision`.",
    'One of those rows added: "Where no comment is open, a reviewer reopens one or writes one '
    'first." Each of these places now gives `reopen_review` first, and all but the row on a store '
    "written before 2026-11-30 keep the revision request for a matter in which something has to "
    "be revised.",
    "**Tests.** `supervised-agent/tests/test_pilot_reopen_review.py` holds a note resolved after "
    "the approval, for an approved matter and for one that is ready for delivery, the one command "
    "that leads to the new approval, and the package line.",
)
REOPEN_ENTRY = (
    "- Pilot: a reviewer reopens the review of an approved matter directly ([ADR "
    "0014](docs/adr/0014-reopen-review.md)). The owner decided it on 2026-12-01 and it was built "
    'on 2026-12-07. Since the entry "Pilot: a comment whose state changed after a final approval '
    'ends that approval for good" a comment written, resolved or reopened after a final approval '
    "ends that approval for good, and a package prepared from it. The only way to a new approval "
    "was `request_revision`, which has to name an open comment and sends the matter through "
    "`revision_requested`, the matter owner's answer and `submit_revision`, and `resume_review`. "
    "Where nothing had to be revised, for example after a note was resolved once the approval was "
    "given, a reviewer had to reopen a comment or write one first. One new command, "
    "`reopen_review`, moves a matter from `approved` and from `ready_for_delivery` to `review`. "
    "It is open to the roles that may request a revision (the matter owner, a specialist reviewer "
    "and the final approver, each on a matter they are assigned to), whether or not the approval "
    "still counts: a reviewer may have another reason to look again before delivery. It needs a "
    "reason of at least 20 visible characters, counted as the reasons of the triage verbs and of "
    "a withdrawal are, as a new piece of evidence, `reopening_reason_recorded`. It does to the "
    "final approval, to the specialist sign-offs and to a prepared package what "
    "`request_revision` does: every final approval of the matter is cancelled in the decision "
    "record, the assessment of the version is no longer approved or exportable and reads "
    "`needs_review`, a specialist sign-off is left as it is, and a package that was prepared "
    "stays stored and is no longer offered. It writes one event, `review_reopened`, with the "
    "actor and the reason, and changes nothing else: no version, no comment, no assignment and no "
    "new row of the decision record. From `review` the existing commands apply: comments, change "
    "decisions, sign-offs, `approve`, and `prepare_delivery` into a folder of its own. The "
    "command is refused in every other state, and a closed matter accepts no command, so a "
    'delivery that was accepted is not reopened. The requester reads "In review" and does not '
    "read the reason. The review room offers the command with a form for the reason where it "
    "offers `request_revision`. Where the reopening took the matter out of the delivery of its "
    'latest package, the room and the package route say "The package prepared earlier is no '
    'longer approved: the review was reopened after it was prepared." No event type and no value '
    "is added to a v1 format. The parent's service-event ledger carries the reopening as it "
    "carries a revision request and a resumed review, by no event: the effort travels with the "
    "next reported event and the approval is reported once, at the latest final approval. Until "
    "the new approval is given the parent outcome view still shows the request as approved, as it "
    "does after a revision request on an approved matter. `legal-workflow-controls.v1` carries "
    "the reopening as one more audit event, with the review state of the pilot state. No scenario "
    "script uses the command, so a fresh rehearsal passes the same 27 checks with the same steps "
    "as the dated rehearsal of 2026-10-06, and no committed file changes. A note of 2026-12-07 in "
    "[ADR 0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) corrects in place what "
    "that record and the runbook said about the way to a new approval, and ADR 0014 names the "
    "sentences of [ADR 0010](docs/adr/0010-triage-verbs.md) and [ADR "
    "0011](docs/adr/0011-requester-vocabulary.md) that were corrected. The runbook (the "
    "transition table, the evidence table and two paragraphs in section 4, sections 5 and 7 and "
    "three rows of section 9), `supervised-agent/docs/API.md`, the capability record, the case "
    "study and the adaptation plan say the same. Tests: "
    "`supervised-agent/tests/test_pilot_reopen_review.py` holds the command over the API from "
    "both states for each role, the reason, the approval, the sign-offs and the package, a new "
    "approval and a new package, every other state, the transition table, the parent outcome view "
    "and the contract; the form is in `supervised-agent/tests/test_review_room_browser.py`; the "
    "blocked-matter test in `supervised-agent/tests/test_pilot_workflow.py` tries 20 commands as "
    "each actor; `supervised-agent/tests/test_pilot_package_standing.py` holds the approval of an "
    "older store that is given again; the records are held in `tests/test_research_docs.py`."
)
# What the earlier records said before `reopen_review` made it untrue. Each is quoted once
# in the record that names the correction, and the record it stood in no longer says it.
THE_WAY_TO_REVIEW_AS_IT_WAS = (
    "An approved matter gets there only through a revision request or a new version, and "
    "each of them cancels the final approval in the decision record."
)
THE_WAY_TO_A_NEW_APPROVAL_AS_IT_WAS = (
    "A reviewer requests a revision that names an open comment, the matter owner answers it "
    "and submits the revision, and a new final approval and a new package follow."
)
THE_BLOCKED_MATTER_COUNT_AS_IT_WAS = (
    "The blocked-matter test now tries 19 commands as each actor"
)
THE_TRANSITIONS_AS_THEY_WERE = (
    "The state machine has two transitions from `ready_for_delivery`.",
    "The other is `request_revision`, for the matter owner, a specialist reviewer or the "
    "final approver, and it leads to `revision_requested`, which is `in_review` already.",
    "a package is offered only after a revision request or a new version, a review and a new "
    "approval",
)


def _notes_of(day: str) -> list[str]:
    """The notes of ADR 0013 dated ``day``, each flattened, in their order."""

    text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
    notes = text.split("\n## Alternatives rejected\n", 1)[0].split("\nNote (")[1:]
    return [_flat("Note (" + note) for note in notes if note.startswith(day + "):")]


class MatterIdRecordTest(unittest.TestCase):
    """The owner's decision of 2026-12-01: a matter is opened only under one folder name."""

    def test_the_record_says_which_id_a_new_matter_may_have(self) -> None:
        note = _notes_of("2026-12-01")[0]
        self.assertEqual(note.replace("- **", "**"), " ".join(NEW_MATTER_ID_NOTE))
        # The sentence of the earlier note that the change made untrue is quoted in this
        # note once, as what stood there, and the earlier note no longer says it.
        self.assertEqual(note.count(THE_REACH_AS_IT_WAS), 1)
        earlier = " ".join(_notes_of("2026-11-30"))
        self.assertNotIn(THE_REACH_AS_IT_WAS, earlier)
        self.assertIn("Until 2026-12-01 the API opened a matter under such an id", earlier)
        # The note stands below every note of 2026-11-30.
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        self.assertLess(
            text.rindex("\nNote (2026-11-30):"), text.index("\nNote (2026-12-01): a matter is ")
        )

    def test_the_changelog_says_which_id_a_new_matter_may_have(self) -> None:
        release = _changelog_section("0.4.0")
        changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0]
        entries = changed.strip().splitlines()
        self.assertEqual(entries.count(NEW_MATTER_ID_ENTRY), 1)
        # New entries go on top of their subsection: it stands above the entry of the
        # change it builds on.
        [earlier] = [
            line
            for line in entries
            if line.startswith("- Pilot: a folder that a stored manifest names is never ")
        ]
        self.assertLess(entries.index(NEW_MATTER_ID_ENTRY), entries.index(earlier))


# The second note of 2026-12-01 in ADR 0013, in full, and the two changelog entries it
# belongs to. supervised-agent/tests/test_pilot_package_files.py pins the behaviour.
COMMANDS_AND_LISTED_FILES_NOTE = (
    "Note (2026-12-01): a command writes nothing where a stored row it relies on cannot be read, "
    "and a file a manifest lists is one plain file name in the folder of the manifest.",
    "The owner decided both on 2026-12-01.",
    "The first note of 2026-11-30 reads the folder with the manifest and stops the two exports "
    "before anything is written.",
    "Two things were left.",
    "A command was committed before its answer was read, so `accept_delivery` on a matter whose "
    "stored delivery manifest could not be read recorded the acceptance and closed the matter, "
    "and then answered 422.",
    "And the rehearsal's integrity check joined the names a stored manifest lists to its folder "
    "as they were stored, and it and the package route followed a link inside a package folder "
    "to a file outside it.",
    "**A command is answered before it is committed.** The answer to a command is the matter as "
    "its actor sees it afterwards.",
    "The service reads that view on the connection of the command, after its writes and before "
    "they are committed.",
    "A stored row the view cannot read stops the command with the error that names the row, and "
    "nothing is written: no event, no decision, no revision and no change of state.",
    "This holds for every command, a withdrawal and a revision request among them.",
    "A row that the view of the actor does not read stops no command of that actor: a requester "
    "withdraws a matter one of whose findings cannot be read.",
    "**The acceptance asks the package as the route does.** `PilotService._standing_manifest` is "
    "the one place that asks whether the package that is offered can be opened.",
    "The route asks there before it opens the page and `accept_delivery` before it records the "
    "acceptance, and both refuse in the same words.",
    "**The files a manifest lists.** Each is listed by one plain file name in the folder of the "
    "manifest, with its hash.",
    "A list that holds anything else, such as a path, `..` or an entry that is no object, is a "
    "problem in the field `files`, answered in the words of a stored row that cannot be read.",
    "The route, the acceptance and the integrity check read the list so.",
    "A view of the matter opens no file.",
    "A reviewer's view passes the list on as it is stored, and since 2026-12-08 no view offers a "
    "package whose manifest cannot be read so (the second note of 2026-12-08).",
    "**No link out of the folder.** A package page that is a link to a file outside the folder "
    "of its manifest is answered by the route and the acceptance in the same words, and the "
    "route serves nothing.",
    "The integrity check follows no such link for any file a manifest lists, nor for the "
    "reviewed document it reads.",
    "A link to a file in the same folder stays inside it and is followed.",
    "**The integrity check reports and does not stop.** For a manifest that lists such a name or "
    'such a link, the check "package files match the stored manifest" fails and its detail names '
    "the manifest by its number and its folder.",
    "A reviewed document that is such a link fails the check on the tracked changes in the same "
    "way, and so does one that is gone, where the check stopped with an error of the operating "
    "system until this day.",
    "A manifest that cannot be read as a whole still stops the check, as before.",
    "**Unchanged.** What a healthy store answers and writes, the report of a rehearsal whose "
    "packages are as they were written, the fields of a manifest, the views, when a delivery "
    "stands, the answer 404 for a package page that is gone, the state machine and every schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_package_files.py` holds each damaged manifest "
    "for the acceptance, six commands on a matter with a row their answer cannot read, the "
    "command of an actor who reads no such row, each kind of listed name, a link out of the "
    "folder and one that stays in it, and a package file that is gone.",
)
NOTHING_WRITTEN_ENTRY = (
    "- Pilot: a command writes nothing where a stored row it relies on cannot be read. "
    "The owner decided it on 2026-12-01. "
    "Every command answers with the matter as its actor sees it afterwards, and the service read "
    "that view after the command was committed. "
    "On a matter one of whose stored rows the view cannot read, the command was therefore "
    "recorded and the caller was then answered the error of that row, 422 `invalid_command` "
    'since the entry "Pilot: every stored row the pilot reads answers a worded error when it '
    'cannot be read". '
    "`accept_delivery` on a matter whose stored delivery manifest could not be read recorded the "
    "acceptance and closed the matter, and a withdrawal closed it in the same way. "
    "The view is now read on the connection of the command, after its writes and before they are "
    "committed. "
    "A row it cannot read stops the command with the error that names the row, and no event, "
    "decision or revision is written and no state changes. "
    "This holds for every command; "
    "`prepare_delivery` and `export_internal_review` already read the stored manifests before "
    'they wrote, and since the entry "Pilot: an export writes no file where the view it answers '
    'with cannot be read" they read that view as well before they write a file. '
    "A row that the view of the actor does not read stops no command of that actor: a requester "
    "withdraws a matter one of whose findings cannot be read. "
    "`accept_delivery` also asks the package as the package route does, in one place "
    "(`PilotService._standing_manifest`), before it records the acceptance, and refuses in the "
    "route's words. "
    "A healthy store answers and writes what it did: a fresh rehearsal passes the 27 checks of "
    "the dated one with the same steps. "
    "A note of 2026-12-01 in [ADR 0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) "
    "records it, the runbook says it in a row of section 9 and the API guide where it lists the "
    "answers. "
    "Tests: "
    "`supervised-agent/tests/test_pilot_package_files.py` damages the manifest in seven ways for "
    "the acceptance, and a manifest and a comment for six commands, and compares the store and "
    "the export folder before and after."
)
LISTED_FILES_ENTRY = (
    "- Pilot: a file a stored manifest lists is one plain file name in the folder of the "
    "manifest, and no link out of that folder is followed. "
    "The owner decided it on 2026-12-01. "
    "The rehearsal's check \"package files match the stored manifest\" joined each name a stored "
    "manifest lists to the folder of the manifest as it was stored. "
    "A name such as `../../elsewhere/file`, an absolute path or a name with a separator led to a "
    "file that is not a file of that folder, and the check passed on it. "
    "An entry that was no object raised a TypeError that nothing caught. "
    "The check and the package route also followed a link: a `customer-package.html` replaced by "
    "a link to a file outside the folder was served by `GET /pilot/api/matters/{id}/package` as "
    "the package of the matter. "
    "A list that holds anything but entries with a hash and one plain file name is now a problem "
    "in the field `files` of the manifest. "
    'The package route and `accept_delivery` answer it 422 `invalid_command`, "a manifest of '
    'matter X cannot be read from the store", and so they answer a package page that is a link '
    "out of the folder; the route serves nothing and the acceptance is not recorded. "
    "The check reports and does not stop: it fails for such a manifest, with a detail that names "
    "the manifest by its number and its folder, and it fails in the same way for a link in place "
    "of any file the manifest lists and opens no file outside the folder. "
    "A reviewed document that is such a link fails the check on the tracked changes, and so does "
    "one that is gone, where `verify` stopped with an error of the operating system. "
    "A link to a file in the same folder is followed. "
    "A view of the matter opens no file, and a reviewer's view lists the manifest as it is "
    'stored; since the entry "Pilot: no view offers a package that the package route refuses to '
    'open" no view offers such a package. '
    "The report of a rehearsal whose packages are as they were written has the checks and the "
    "details it had. "
    "The same note of 2026-12-01 in [ADR "
    "0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) records it, the runbook says "
    "it in section 7 and in a row of section 9, and the API guide where it lists the answers. "
    "Tests: "
    "`supervised-agent/tests/test_pilot_package_files.py` lists eight such names, replaces the "
    "page and the reviewed document by links, and removes a file."
)


# The note of 2026-12-08 in ADR 0013, in full, and its changelog entry: an export writes no
# file where the view it answers with cannot be read.
NO_FILE_NOTE = (
    "Note (2026-12-08): an export writes no file where the view it answers with cannot be read.",
    "The second note of 2026-12-01 records the owner's decision of that day: a command writes "
    "nothing where a stored row it relies on cannot be read.",
    "A command whose answer cannot be read is rolled back, and its rows with it.",
    "The files of an export are not rows, and no rollback takes a file back.",
    "An independent review of 2026-12-07 found the case.",
    "`export_internal_review` on a matter in `revision_requested` whose latest revision request "
    "could not be read wrote the three files of a draft into a folder of their own and was then "
    "answered 422.",
    "No manifest and no event recorded the files.",
    "**The exports read their answer first.** `prepare_delivery` and `export_internal_review` "
    "read the view of their actor once they are allowed and before they write a file "
    "(`PilotService._read_the_answer_before_a_file_is_written`).",
    "A stored row that view cannot read is answered with the error that names it, and no file "
    "and no folder is written.",
    "**The same rows.** The view read before the export is the one of the matter as it is then.",
    "The view read afterwards, which is the answer, reads the same stored rows and the two the "
    "export wrote, its manifest and its event.",
    "**A store that holds such a folder.** No manifest names the folder that was left.",
    "The next export of that kind for the version is written into it.",
    "**Unchanged.** What a healthy store answers and writes, the refusals of an export that is "
    "not allowed, which are answered before the view is read, the fields of a manifest and every "
    "schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_package_files.py` exports a draft as each of "
    "the three reviewers over a revision request that cannot be read, runs both exports under a "
    "view that cannot be read, and compares the store and the export folder before and after.",
)
NO_FILE_ENTRY = (
    "- Pilot: an export writes no file where the view it answers with cannot be read. "
    'Since the entry "Pilot: a command writes nothing where a stored row it relies on cannot be '
    'read" a command whose answer cannot be read is stopped, and its rows are rolled back with '
    "it. "
    "`prepare_delivery` and `export_internal_review` also write files, and no rollback takes a "
    "file back. "
    "`export_internal_review` on a matter in `revision_requested` whose latest revision request "
    "could not be read wrote the three files of a draft into a folder of their own and was then "
    "answered 422 `invalid_command`: the files stayed, and no manifest and no event recorded "
    "them. "
    "That row is one a reviewer's view of such a matter reads and the export does not read for "
    "its own work. "
    "An independent review of 2026-12-07 found it. "
    "Both exports now read the view of their actor once they are allowed and before they write a "
    "file (`PilotService._read_the_answer_before_a_file_is_written`), so the error is answered "
    "and no file and no folder is written. "
    "In a store that holds such a folder no manifest names it, and the next export of that kind "
    "for the version is written into it. "
    "That entry said that the two exports already read the stored manifests before they wrote; "
    "it now adds that they read the view as well. "
    "A healthy store answers and writes what it did: a fresh rehearsal passes the 27 checks of "
    "the dated one with the same steps. "
    "A note of 2026-12-08 in [ADR 0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) "
    "records it, and the runbook (the row of section 9 on a command) and "
    "`supervised-agent/docs/API.md` say the same. "
    "Tests: "
    "`supervised-agent/tests/test_pilot_package_files.py` exports a draft as each of the three "
    "reviewers over a revision request that cannot be read, runs both exports under a view that "
    "cannot be read, and compares the store and the export folder before and after."
)


# The second note of 2026-12-08 in ADR 0013, in full, and its changelog entry: no view offers
# a package that the package route refuses to open. What the second note of 2026-12-01 said of
# a view is quoted there once, as what stood there.
THE_VIEW_AS_IT_WAS = (
    "A view of the matter opens no file and passes the list on as it is stored."
)
NO_OFFER_NOTE = (
    "Note (2026-12-08): no view offers a package that the package route refuses to open.",
    "The second note of 2026-12-01 has the route and `accept_delivery` ask in one place whether "
    "the package that is offered can be opened.",
    "Both answer a manifest that lists a file by something that is not one plain file name, and "
    "a package page that is a link out of its folder, as a manifest that cannot be read.",
    "A view of the matter did not ask there.",
    "It went by the delivery alone, so every view said of such a package that it may be opened, "
    'and the requester of a matter in `ready_for_delivery` read "Ready for you" and "Accept '
    'delivery." while the route and the acceptance answered 422.',
    "An independent review of 2026-12-07 found it.",
    "**Every view asks there too.** `PilotService._read_for_view`, which every view of a matter "
    "and the requester's matter list go through, asks `PilotService._standing_manifest` before "
    "it offers the package of a delivery that stands.",
    "**A reviewer's view still answers.** Its `package` says that the package may not be opened "
    "and gives the message of the route as the reason, and the room shows that message where the "
    "link was.",
    "Its `manifests` lists the manifest as it is stored.",
    "**The requester's view is answered the message**, 422 `invalid_command`, because it would "
    "hand that manifest on as `delivery` and tell the requester to accept.",
    "The requester's matter list keeps the matter and carries the message in place of a label, "
    "as for every row of a matter that cannot be read.",
    "**Once that delivery has ended** the manifest is a stored record that no view asks to open.",
    "A reviewer can reopen the review from the room.",
    "The requester's view then answers again, and a new final approval and `prepare_delivery` "
    "write a new package into a folder of its own.",
    "**A package that was accepted** is asked in the same way.",
    "A closed matter takes no command.",
    "**Corrected in place.** The second note of 2026-12-01 said:",
    '"A view of the matter opens no file and passes the list on as it is stored."',
    "It now says that a view opens no file, that a reviewer's view passes the list on as it is "
    "stored, and that no view offers a package whose manifest cannot be read so.",
    "The changelog entry of that change, the runbook and the API guide said the same and are "
    "corrected in the same way.",
    "**Unchanged.** What a healthy store answers, when a delivery stands, the answers of the "
    "route and of `accept_delivery`, the integrity check, which reports and does not stop, the "
    "answer 404 for a package page that is gone, and every schema.",
    "**Tests.** `supervised-agent/tests/test_pilot_package_files.py` asks every view and the "
    "requester's list for each kind of listed name and for a link out of the folder, reopens the "
    "review of such a matter up to a new package that is accepted, and changes the manifest of "
    "an accepted delivery.",
)
NO_OFFER_ENTRY = (
    "- Pilot: no view offers a package that the package route refuses to open. "
    'Since the entry "Pilot: a file a stored manifest lists is one plain file name" the package '
    "route and `accept_delivery` answer a stored manifest that lists a file by something that is "
    "not one plain file name, and a package page that is a link out of its folder, as a manifest "
    "that cannot be read. "
    "A view of the matter did not ask what they ask. "
    'It went by the delivery alone, so every view said `"may_open": true` for such a package, '
    'and the requester of a matter in `ready_for_delivery` read "Ready for you" and "Accept '
    'delivery." while the acceptance was answered 422. '
    "An independent review of 2026-12-07 found it. "
    "Every view of a matter and the requester's matter list now ask in the place the route and "
    "the acceptance ask in (`PilotService._standing_manifest`) before they offer the package of "
    "a delivery that stands. "
    "A reviewer's view still answers: its `package` says that the package may not be opened, "
    "with the message of the route as the reason, and its `manifests` lists the manifest as it "
    "is stored. "
    "The requester's view is answered the message, 422 `invalid_command`, and the requester's "
    "list keeps the matter and carries the message as `requester_status_error`. "
    "Once that delivery has ended, for example after `reopen_review`, the requester's view "
    "answers again, and a new final approval and `prepare_delivery` write a new package into a "
    "folder of its own. "
    "A package that was accepted is asked in the same way. "
    "That entry said that a view of the matter lists the manifest as it is stored, as before; it "
    "now says that no view offers such a package. "
    "A healthy store answers what it did: a fresh rehearsal passes the 27 checks of the dated "
    "one with the same steps. "
    "A second note of 2026-12-08 in [ADR "
    "0013](docs/adr/0013-approval-bound-to-the-reviewed-state.md) records it and names the "
    "sentence corrected in place; the runbook (section 7 and a row of section 9) and "
    "`supervised-agent/docs/API.md` say the same. "
    "Tests: "
    "`supervised-agent/tests/test_pilot_package_files.py` asks every view and the requester's "
    "list for each kind of listed name and for a link out of the folder, reopens the review of "
    "such a matter up to a new package that is accepted, and changes the manifest of an accepted "
    "delivery."
)


class CommandsAndListedFilesRecordTest(unittest.TestCase):
    """Two decisions of the owner of 2026-12-01: a command writes nothing where a stored
    row it relies on cannot be read, and a file a manifest lists is one plain file name."""

    def test_the_record_says_what_a_command_writes_and_which_files_a_manifest_lists(
        self,
    ) -> None:
        notes = _notes_of("2026-12-01")
        self.assertEqual(len(notes), 2)
        self.assertEqual(
            notes[1].replace("- **", "**"), " ".join(COMMANDS_AND_LISTED_FILES_NOTE)
        )
        # It is the last note of its day, below the one on the id of a new matter.
        self.assertTrue(notes[0].startswith("Note (2026-12-01): a matter is opened only "))

    def test_the_record_says_that_an_export_writes_no_file(self) -> None:
        # The first note of 2026-12-08 in ADR 0013 stands below the note of 2026-12-07 and
        # is held in full.
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        note, _ = _notes_of("2026-12-08")
        self.assertEqual(note.replace("- **", "**"), " ".join(NO_FILE_NOTE))
        self.assertLess(text.rindex("\nNote (2026-12-07):"), text.index("\nNote (2026-12-08):"))
        after = text.split("\nNote (2026-12-08):", 1)[1]
        self.assertTrue(
            after.split("\n## ", 1)[1].startswith("Alternatives rejected\n"), after[-200:]
        )
        # The place the note names is the one both exports ask in.
        service = (ROOT / "supervised-agent" / "src" / "pilot" / "service.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(
            service.count("self._read_the_answer_before_a_file_is_written(ctx)\n"), 2
        )

    def test_the_record_says_that_no_view_offers_a_package_the_route_refuses(self) -> None:
        # The second note of 2026-12-08 in ADR 0013 is the last note of that record, held
        # in full.
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        _, note = _notes_of("2026-12-08")
        self.assertEqual(note.replace("- **", "**"), " ".join(NO_OFFER_NOTE))
        last = text.split("\nNote (2026-12-08):")[2]
        self.assertTrue(last.split("\n## ", 1)[1].startswith("Alternatives rejected\n"))
        # What the second note of 2026-12-01 said of a view is quoted in this note once,
        # as what stood there, and no earlier part of the record says it any more.
        self.assertEqual(note.count(THE_VIEW_AS_IT_WAS), 1)
        earlier = _flat(text.split("\nNote (2026-12-08):", 1)[0])
        self.assertNotIn(THE_VIEW_AS_IT_WAS, earlier)
        self.assertEqual(earlier.count("A view of the matter opens no file. A reviewer's view"), 1)
        # The place the note names is the one the route, the acceptance and the views ask in.
        service = (ROOT / "supervised-agent" / "src" / "pilot" / "service.py").read_text(
            encoding="utf-8"
        )
        self.assertEqual(service.count("self._standing_manifest(ctx)"), 2)
        self.assertEqual(service.count("self._standing_manifest(ctx, standing)"), 1)

    def test_the_changelog_says_that_no_view_offers_such_a_package(self) -> None:
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(NO_OFFER_ENTRY), 1)
        # New entries go on top of their subsection: it stands above the entry it builds
        # on, which names it.
        self.assertLess(fixed.index(NO_OFFER_ENTRY), fixed.index(LISTED_FILES_ENTRY))
        # It was the first entry until the one on a reason nobody can read was put on top
        # of it on the same day.
        self.assertEqual(fixed.index(NO_OFFER_ENTRY), fixed.index(UNREADABLE_ENTRY) + 1)

    def test_the_changelog_says_that_an_export_writes_no_file(self) -> None:
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(NO_FILE_ENTRY), 1)
        # New entries go on top of their subsection: it stands above the entry it builds
        # on, which names it.
        self.assertLess(fixed.index(NO_FILE_ENTRY), fixed.index(NOTHING_WRITTEN_ENTRY))

    def test_the_changelog_says_both(self) -> None:
        fixed = _fixed_entries("- ")
        for entry in (NOTHING_WRITTEN_ENTRY, LISTED_FILES_ENTRY):
            with self.subTest(entry[:60]):
                self.assertEqual(fixed.count(entry), 1)
        # New entries go on top of their subsection: the two stand above the entries on
        # the second reading, which were built before them on the same day. They are found
        # by their text and not by their place, so a later entry can stand on top of them.
        for entry in (NOTHING_WRITTEN_ENTRY, LISTED_FILES_ENTRY):
            self.assertLess(fixed.index(entry), fixed.index(EFFORT_ENTRY))


class ReopenReviewRecordTest(unittest.TestCase):
    """ADR 0014: a reviewer reopens the review of an approved matter directly.

    supervised-agent/tests/test_pilot_reopen_review.py pins the behaviour. These pin the
    record of it, the note in ADR 0013, the sentences of the earlier records that were
    corrected in place, and the changelog entry.
    """

    def test_the_record_is_held_in_full(self) -> None:
        text = (ROOT / "docs" / "adr" / REOPEN_RECORD).read_text(encoding="utf-8")
        self.assertTrue(
            text.startswith(
                "# 0014. A reviewer reopens the review of an approved matter directly\n\n"
                "- Status: Accepted\n- Date: 2026-12-07\n"
            )
        )
        self.assertEqual(
            re.findall(r"^## (.+)$", text, re.M),
            ["Context", "Decision", "Consequences", "Alternatives rejected"],
        )
        header = text.split("\n## Context\n", 1)[0].split("\n", 1)[1]
        self.assertEqual(_prose(header), " ".join(REOPEN_HEADER))
        self.assertEqual(_prose(_section(text, "Context")), " ".join(REOPEN_CONTEXT))
        decision = _section(text, "Decision")
        self.assertEqual(
            re.findall(r"^(\d+)\. ", decision, re.M), [str(n) for n in range(1, 11)]
        )
        self.assertEqual(_prose(decision), " ".join(REOPEN_DECISION))
        self.assertEqual(_prose(_section(text, "Consequences")), " ".join(REOPEN_CONSEQUENCES))
        self.assertEqual(
            _prose(text.split("\n## Alternatives rejected\n", 1)[1]),
            " ".join(REOPEN_ALTERNATIVES),
        )
        # The record has no dated note: it is the record of the day it was built.
        self.assertEqual(re.findall(r"^Note \(", text, re.M), [])
        # The sentence the room and the route say is the one the service holds.
        service = (ROOT / "supervised-agent" / "src" / "pilot" / "service.py").read_text(
            encoding="utf-8"
        )
        said = (
            "The package prepared earlier is no longer approved: the review was reopened "
            "after it was prepared."
        )
        self.assertIn(f'"{said}"', _flat(text))
        # The constant is written over two lines; joined, it is the sentence.
        self.assertIn(f'"{said}"', re.sub(r'"\n\s+"', "", service))

    def test_the_approval_record_says_that_a_reviewer_can_reopen_the_review(self) -> None:
        # The note of 2026-12-07 in ADR 0013 stands below the notes of 2026-12-01 and is
        # held in full.
        text = (ROOT / "docs" / "adr" / APPROVAL_RECORD).read_text(encoding="utf-8")
        [note] = _notes_of("2026-12-07")
        self.assertEqual(note.replace("- **", "**"), " ".join(REOPENED_REVIEW_NOTE))
        self.assertLess(text.rindex("\nNote (2026-12-01):"), text.index("\nNote (2026-12-07):"))
        after = text.split("\nNote (2026-12-07):", 1)[1]
        self.assertTrue(
            after.split("\n## ", 1)[1].startswith("Alternatives rejected\n"), after[-200:]
        )
        # The two sentences of the record that the command made untrue are quoted in the
        # note once each, as what stood there, and the record no longer says them.
        before = _flat(text.split("\nNote (2026-12-07):", 1)[0])
        for sentence in (THE_WAY_TO_REVIEW_AS_IT_WAS, THE_WAY_TO_A_NEW_APPROVAL_AS_IT_WAS):
            with self.subTest(sentence):
                self.assertEqual(note.count(sentence), 1)
                self.assertNotIn(sentence, before)
        self.assertIn("a new version or, since 2026-12-07, a reopened review", before)
        self.assertIn("Since 2026-12-07 a reviewer reopens the review with", before)

    def test_the_other_records_were_corrected_in_place(self) -> None:
        # ADR 0014 names the sentences of ADR 0010 and ADR 0011 that the command made
        # untrue. Each is quoted there once, and the record it stood in no longer says it.
        record = _flat((ROOT / "docs" / "adr" / REOPEN_RECORD).read_text(encoding="utf-8"))
        triage = _flat(
            (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        )
        self.assertEqual(record.count(THE_BLOCKED_MATTER_COUNT_AS_IT_WAS), 1)
        self.assertNotIn(THE_BLOCKED_MATTER_COUNT_AS_IT_WAS, triage)
        self.assertIn(
            "The blocked-matter test then tried 19 commands as each actor, and tries 20 since "
            "2026-12-07 with `reopen_review` ([ADR 0014](0014-reopen-review.md)):",
            triage,
        )
        before, first, *later = _dated_notes()
        for sentence in THE_TRANSITIONS_AS_THEY_WERE:
            with self.subTest(sentence):
                self.assertEqual(record.count(sentence), 1)
                self.assertNotIn(sentence, first)
        corrected = "(corrected on 2026-12-07; ADR 0014 says what stood here)"
        self.assertEqual(first.count(corrected), 2)
        self.assertEqual(sum(note.count(corrected) for note in (before, *later)), 0)
        # The plan and the case study give the count of commands as it is.
        plan = _flat((RESEARCH / "adaptation-plan.md").read_text(encoding="utf-8"))
        self.assertIn(
            "The blocked-matter test then tried 19 commands as each actor, and tries 20 since "
            "`reopen_review` was added on 2026-12-07 ([ADR 0014](../adr/0014-reopen-review.md)).",
            plan,
        )
        study = (
            ROOT / "supervised-agent" / "docs" / "pilot" / "CASE_STUDY.md"
        ).read_text(encoding="utf-8")
        self.assertIn("tries 20 commands as each of six actors.", study)

    def test_the_changelog_says_that_a_reviewer_reopens_the_review(self) -> None:
        release = _changelog_section("0.4.0")
        added = release.split("### Added", 1)[1].split("\n### ", 1)[0]
        entries = added.strip().splitlines()
        # New entries go on top of their subsection. It was the first entry until the entry
        # on the second ledger format was added on 2026-12-10, and it is found by its text.
        self.assertEqual(entries.count(REOPEN_ENTRY), 1)
        # Two entries said what the command made untrue. Each now names this entry.
        name = 'the entry "Pilot: a reviewer reopens the review of an approved matter directly"'
        [ended] = [
            line
            for line in release.splitlines()
            if line.startswith("- Pilot: a comment whose state changed after a final approval ")
        ]
        self.assertEqual(
            ended.count(
                "and `resume_review`, the approval and the package follow, or a reviewer runs "
                f"`reopen_review` and the approval and the package follow ({name})."
            ),
            1,
        )
        [told] = [
            line
            for line in release.splitlines()
            if line.startswith(
                "- Pilot: the requester is no longer told to accept a delivery that has ended. "
            )
        ]
        self.assertEqual(
            told.count(
                "acceptance is refused, and the transitions left to anyone but the requester "
                f"are a reviewer's: a revision request and, since {name}, `reopen_review`."
            ),
            1,
        )
        self.assertNotIn("the one transition left to anyone but the requester", told)



LEDGER_RECORD = "0015-ledger-closed-without-completion.md"
DIGEST_RECORD = "0016-digests-and-share-approvals.md"
LEDGER_HEADER = (
    "Status: Accepted Date: 2026-12-10 Records the owner's decision of 2026-12-01: parent "
    "tower rows for matters closed without delivery close.",
    "They are not counted as completed work, not measured against the resolution target and "
    "not counted as stalled, and they are counted on their own.",
    "Built on 2026-12-10.",
    'Closes the item that [ADR 0010](0010-triage-verbs.md) recorded under "Known and out of '
    'scope".',
)
LEDGER_CONTEXT = (
    "The outcome control tower reads a service-event ledger in the format "
    "`legal-function-os.service-event-ledger.v1`.",
    "The format is defined in one place, `src/legal_function_os/outcome_control_tower.py`: the "
    "name, eleven event types, the transitions between them and the checks of "
    "`_validate_inputs`.",
    "No schema file under `contracts/` describes it, `contracts/README.md` names it in one "
    "sentence, and `docs/INPUT_FORMAT.md` describes the request inputs only.",
    "Its documented example is the bundled `src/legal_function_os/data/service_events.json`.",
    "The ledger has one reader, `build_outcome_control_tower`.",
    "The command `legal-function-os control-tower --events`, the flag `--events-input`, `make "
    "demo` and `make check-generated` reach it, and so do the pilot's parent outcome view "
    "(`metrics.build_parent_outcome_view`) and the review room's timing "
    "(`timing.matter_timing`).",
    "The board pack and the capacity simulation do not read a ledger, no MCP tool takes one, "
    "and the Pages site copies the tower's HTML for the bundled v1 example.",
    "The records name no reader outside this repository.",
    "The ledger has three writers.",
    "The bundled example is written by hand.",
    "The pilot writes one ledger of all scripted matters for the rehearsal "
    "(`metrics.to_parent_ledger`) and one ledger of a single matter for the room's timing, "
    "both through `ledger.matter_ledger`.",
    "In v1 a request ends with `completed` or it stays open.",
    "`completed` follows `work_started`, `resumed` or `approved`, counts the request as "
    "completed work and measures it against the resolution target.",
    "A row that never completes is measured up to the time the ledger is read: its gross time, "
    "a running wait and its inactive time grow, its resolution target reads `open`, and once "
    "it has been inactive for the configured time (16 business hours in the bundled outcome "
    "config) it is counted as stalled and listed in the action queue.",
    "The pilot closes a matter without delivery in three ways: a withdrawal, a decline and a "
    "duplicate.",
    "Its ledger had nothing to say so.",
    "A store with one delivered matter and one matter of each of the three showed three open "
    "rows in the parent outcome view, and all three were counted as stalled and listed in the "
    "action queue once the ledger was read 16 business hours after the last of them had "
    "closed.",
)
# What Decision 9 says since 2026-12-14, below the sentences of 2026-12-10, which stand.
LEDGER_DECISION_9_CORRECTED = (
    "Corrected in place on 2026-12-14: the bridge writes the closing entry only at a time the "
    "parent takes.",
    "Where the time of the closing event lies before the latest entry of the matter, or is "
    "not a time with a time zone, it writes no closing entry, and the row of that matter stays "
    "open as it did before this record.",
    "A closing at exactly the time of the latest entry is written.",
    "The note of 2026-12-14 says why.",
)
# What Decision 10 says since 2026-12-14 of the time a rehearsal ledger is read at, below
# the sentences of 2026-12-10, which stand.
LEDGER_DECISION_10_ADDED = (
    "Added on 2026-12-14: the rehearsal reads its ledger one hour after the latest entry, and "
    "for a ledger it writes in v2 `metrics.to_parent_ledger` finds the latest by comparing the "
    "times as times.",
    "For a ledger it writes in v1 it finds the latest by comparing them as text, as before.",
    "The owner's delegate decided it that day, and the note of 2026-12-14 says what it "
    "changes.",
)
LEDGER_DECISION = (
    "**A second format.** `legal-function-os.service-event-ledger.v2` is v1 plus one event "
    "type, `closed_without_completion`.",
    "Nothing else is added and nothing of v1 is changed.",
    "**Where the event may stand.** It may follow `submitted`, `acknowledged`, `assigned`, "
    "`work_started`, `waiting_on_business`, `resumed`, `approval_requested`, `approved` and "
    "`reopened`.",
    "It may not start a request and may not follow `completed`: a completed request is "
    "completed work.",
    "Nothing follows it: no state event and no `external_counsel_referred`.",
    "It ends a wait on the business that was still running.",
    "**A reason category and no text.** The event carries `reason_category`, one of "
    "`withdrawn`, `declined` and `duplicate`, the three ways the pilot can close a matter "
    "without delivery.",
    "An event without one of the three is refused.",
    "The format has no field for the reason a person typed.",
    "**A v1 ledger is read as before.** It stays valid, the event is not an event type of v1, "
    "and the tower's output for it does not change by a byte.",
    "**A v2 ledger without the event** is checked by the same rules as the same ledger in v1, "
    "and every number the v1 output holds is the same.",
    "Its output is the second output format of Decision 8, with each new count at 0.",
    "**One reader, both formats.** `build_outcome_control_tower` reads both, so the command, "
    "the flag, the pilot's parent outcome view and the room's timing take both.",
    "An unknown format is refused as before, with a `ValueError`.",
    "Its message now names both formats.",
    "**A writer writes v1 whenever it can.** `ledger_schema_for` in the tower's module answers "
    "the format for a list of events: v1 whenever none of them is `closed_without_completion`, "
    "and v2 only when one is.",
    "A ledger that could be written before this record is therefore written byte for byte as "
    "it was.",
    "**The tower's output follows the ledger's format.** For a v1 ledger it is "
    "`legal-function-os.outcome-control-tower.v1`, unchanged.",
    "For a v2 ledger it is `legal-function-os.outcome-control-tower.v2`: the v1 output plus "
    "the count of requests closed without completion, in total and by reason category, a count "
    "per queue and the reason category of each request row.",
    "No field, state or value is added to the v1 output.",
    "**The pilot's bridge writes the event.** `ledger.matter_ledger` ends the ledger of a "
    "matter that was withdrawn, declined or marked a duplicate with "
    "`closed_without_completion`, at the time of the closing event of the matter and after "
    "whatever that event was reported as before.",
    "The reason category is `withdrawn` for `matter_withdrawn`, `declined` for "
    "`matter_declined` and `duplicate` for `matter_marked_duplicate`.",
    "The note of the entry is the fixed sentence that names the pilot event, as on every entry "
    "written from an event, and the reason a person typed stays in the pilot's own records.",
    *LEDGER_DECISION_9_CORRECTED,
    "**The parent outcome view shows the row closed.** `metrics.to_parent_ledger` writes the "
    "event at the scripted time of the closing event and writes the ledger in v2 only when a "
    "matter of the store was closed so.",
    "A store without such a matter is written in v1 exactly as before.",
    *LEDGER_DECISION_10_ADDED,
)
LEDGER_FORMAT_PROSE = (
    "A ledger is one JSON object.",
    "An event is one JSON object.",
    "Any other key, such as `note`, is copied to the timeline of the request and is not read.",
    "Every request needs at least one event.",
    "The events of a request are read in the order of their time and, at the same time, of "
    "their `event_id`.",
    "`external_counsel_referred` is the twelfth event type.",
    "It changes no state and may stand anywhere but at the start of a request and after "
    "`submitted`, `acknowledged`, `completed` or `closed_without_completion`.",
    "Without the last row of this table, the entry `closed_without_completion` in its other "
    "rows and the key `reason_category`, the tables are v1.",
    "A request closed without completion, in a v2 ledger: The bundled example is "
    "`src/legal_function_os/data/service_events_v2.json`: the v1 example with one request "
    "withdrawn while it waited on the business, one declined after legal's first response and "
    "one closed as a duplicate before any response.",
    "`make demo` writes the tower's output for it to `examples/service-event-ledger-v2/`, and "
    "`make check-generated` compares it.",
)
LEDGER_NUMBERS = (
    "A row closed without completion is a row whose last state event is "
    "`closed_without_completion`.",
    "The rule behind each number: the row is closed, what was recorded for it counts as for "
    "any row, and no measure of delivered work counts it.",
    "In its row of `requests`: `state` is `closed_without_completion`, and "
    "`closed_without_completion_reason` is its reason category.",
    "That key is in every row of a v2 output and is `null` for a row that was not closed so.",
    "`request_id`, `title`, `request_type`, `queue`, `priority`, `risk`, `submitted_at_utc` "
    "and the two targets, `response_target_business_hours` and "
    "`resolution_target_business_hours`, are read from the request and its submission as for "
    "any row.",
    "The resolution target is shown and nothing is measured against it.",
    "`last_event_at_utc` is the time of the closing event.",
    "`gross_cycle_business_hours` runs from the submission to the closing event, as it runs to "
    "`completed` for a completed row.",
    "An open row runs to the time the ledger is read.",
    "`business_wait_hours` counts a wait that was still running up to the closing event, and "
    "`legal_controlled_hours` is the gross time less the waits.",
    "`approval_dwell_hours` counts an approval that was requested and not given up to the "
    "closing event.",
    "`inactive_business_hours` is 0 and `stalled` is false, so the row is not in "
    "`action_queue`.",
    "`first_response_business_hours` and `response_sla` are measured as for any row: from "
    "`submitted` to the first `acknowledged`.",
    "A row closed before any response has none: its response target reads `unmeasured`, and it "
    "is in neither count of the response attainment.",
    "`resolution_sla` is `not_applicable`, and the row is in neither count of the resolution "
    "attainment.",
    "`reopen_count`, `planned_effort_points` and `observed_effort_minutes` are counted as for "
    "any row.",
    "Effort recorded on the closing event is effort of the row.",
    "In `value_proxy` the internal cost is the cost of the recorded effort, as for any row.",
    "The estimated minutes avoided, the labour-efficiency value and the external-spend "
    "avoidance are 0: nothing was delivered, so no saving is claimed.",
    "The baseline is read as for any row.",
    "`timeline` holds the closing event as it was given, with its reason category.",
    "In `executive_summary`: `requests` counts the row.",
    "`completed_requests` and `open_requests` do not, and `stalled_requests` does not.",
    "`closed_without_completion_requests` counts it, and `closed_without_completion_by_reason` "
    "counts it under its reason category.",
    "All three categories are listed, with 0 where no row closed so.",
    "`throughput_rate` is the completed rows over all rows, as in v1.",
    "The row is in the denominator and not in the numerator: it was a request, and it was not "
    "completed.",
    "`response_sla_attainment` counts it where it got a first response.",
    "`resolution_sla_attainment` does not count it.",
    "`reopen_count` counts its reopenings.",
    "`states` counts it under `closed_without_completion`.",
    "`binding_queue` is read from the queue rows, in which the row is neither stalled nor "
    "open.",
    "In the rest of the output: The four tiles of `kpi_tiles` are the ones of v1.",
    '"Completed requests" shows the completed rows over all rows, and "Stalled requests" does '
    "not count the row.",
    "The totals of `value_proxy` hold its internal cost and nothing else of it.",
    "In `queue_calibration`, `requests` counts the row and "
    "`closed_without_completion_requests` counts it on its own.",
    "`open_requests` and `stalled_requests` do not.",
    "Its planned points and its recorded effort are left out of `planned_effort_points`, "
    "`observed_effort_minutes` and `observed_minutes_per_point`: the plan for it will not be "
    "carried out, and a calibration over it would set a full plan against part of the work for "
    "good.",
    "`bottlenecks` sorts the same rows.",
    "`schema` and `source.ledger_schema` name the v2 formats.",
    "`source.request_count` and `source.event_count` count the row and its closing event.",
    "`generated_at_utc`, `source.config_schema`, `calendar`, `kpi_targets`, `review_gate` and "
    "`external_action_allowed` are what they are for a v1 ledger.",
    'The Markdown and the HTML show the count with its reasons, a column "Closed without '
    'completion" in the queue table, and the state of the row with its reason category.',
    "For a v2 ledger without the event the new counts are 0 and the reason of every row is "
    "`null`.",
)
LEDGER_CONSEQUENCES = (
    "In the pilot's parent outcome view a withdrawn, declined or duplicate matter is closed.",
    "The store of the Context shows one completed request, three closed without completion, "
    "one of each reason, none open and none stalled.",
    "The closing entry follows what the closing event was reported as before.",
    "A decline or a duplicate on an unacknowledged request is `acknowledged` and then closed, "
    "both at the time of the closing.",
    "A closing that ends a snooze is `resumed` and then closed.",
    "A withdrawal while a question to the requester is open closes the request from "
    "`waiting_on_business`.",
    "A request withdrawn before legal responded closes from `submitted`, and its response "
    "target stays `unmeasured`.",
    "Without its closing entries, the ledger of a store is the ledger it was before, entry for "
    "entry.",
    "Two things move with the closing entry.",
    "Effort recorded since the last reported event travels with it, so the row holds effort "
    "that had no entry to travel with.",
    "And the rehearsal reads its ledger one hour after the latest entry, which is now the "
    "closing entry where it is the latest.",
    "The room's timing of a matter is unchanged.",
    "It measured a closed matter to its closing event and called its resolution target not "
    "applicable before, and it reads the same from the tower now.",
    "Its one-matter ledger is written in v2 where the matter was closed without delivery.",
    "The pilot asks the tower's module for the format of each ledger it writes "
    "(`ledger_schema_for`), so it needs the tower's module of this record or later.",
    "In this repository both come from one checkout.",
    "No scenario script closes a matter without delivery.",
    "The three scripts and the dated rehearsal of 2026-10-06 are unchanged.",
    "A fresh rehearsal writes a v1 ledger and the parent outcome view it wrote before this "
    "record, byte for byte.",
    "It passes the checks of the dated rehearsal with the same steps, and `make demo` writes "
    "the same v1 examples.",
    "New files: the bundled v2 example and the tower's output for it, in Markdown, JSON and "
    "HTML.",
    "No file under `contracts/` but its README changes.",
    "Corrected in place, because this record made them untrue.",
    'ADR 0010 said under "Known and out of scope" that such rows "stay open" and that "only '
    "the rehearsal's parent outcome view shows them open\".",
    "Its note of 2026-12-10 quotes what stood there.",
    "The adaptation plan said the same under F10 and under the owner choice of 2026-11-20 on "
    "withdrawn matters.",
    "Choices the owner can revisit without a new record: whether a row closed without "
    "completion stays in the denominator of the throughput rate (chosen: yes), whether its "
    "planned points and effort are left out of the queue calibration (chosen: yes), and "
    "whether it claims a labour-efficiency value or an external-spend avoidance (chosen: no).",
    "Tests: `tests/test_service_event_ledger_v2.py` holds the format rules, the numbers, the "
    "outputs and the examples.",
    "`supervised-agent/tests/test_pilot_closed_without_completion.py` holds the bridge, the "
    "parent outcome view and the room's timing for a withdrawal, a decline and a duplicate in "
    "each state a matter can be closed in, and a store without one.",
    "`tests/test_research_docs.py` holds this record, its row in the index and the note in ADR "
    "0010.",
)
# The three items "What stays out" has since 2026-12-14, each with its day.
LEDGER_STAYS_OUT_STAMPED_EARLY = (
    "**A closing stamped before the latest entry of its matter** (added on 2026-12-14).",
    "The parent refuses a whole ledger in which an entry of a request is earlier than the "
    "entry before it.",
    "A closing event whose scripted time lies before the latest ledger entry of its matter "
    "therefore writes no closing entry.",
    "The row stays open, the ledger of a store with no other closing stays v1, and the parent "
    "outcome view of the whole store is the view the store gave before that closing.",
    "The same holds for a closing whose scripted time is not a time with a time zone.",
    "No time is moved and none is made up.",
    "A closing stamped at exactly the time of the latest entry is written and closes the row, "
    "because the parent takes two entries of a request at the same time.",
    "The room has no timing for a matter whose closing is stamped before an entry of it, as "
    "before: it reads a closed matter at the time of its closing event, and the parent refuses "
    "an entry after the time a ledger is read at.",
)
LEDGER_STAYS_OUT_OUT_OF_ORDER = (
    "**Scripted times out of order** (recorded on 2026-12-14, and so before this record).",
    "The bridge checks the time of no other entry.",
    "Where the scripted time of an event lies before the entry before it, the parent refuses "
    "the ledger and the store has no parent outcome view.",
    "Two closings are reported as an entry of their own before they close: a decline or a "
    "duplicate on a request that was never acknowledged as `acknowledged`, and a closing that "
    "ends a snooze as `resumed`, both at the time of the closing.",
    "Stamped before the entry before it, that entry stops the view as it did before this "
    "record.",
    "The closing entry is then not written either, so the ledger is the one it was.",
    "`pilot verify` catches no error of the parent tower: where the view cannot be built it "
    "ends in a Python traceback and writes no `parent-outcome-view.json`.",
    "No scenario script stamps a step before the step before it.",
)
# The third of them names what remains since the decision of the same day: the v1 case.
LEDGER_STAYS_OUT_READ_AT = (
    "**The time a v1 rehearsal ledger is read at** (recorded on 2026-12-14 for every rehearsal "
    "ledger, and so before this record; a decision of the same day leaves it for v1 only).",
    "The rehearsal reads its ledger one hour after the latest entry, and for a ledger it "
    "writes in v1 `metrics.to_parent_ledger` finds the latest by comparing the times as text.",
    "Every scripted time of the three scripts is a whole second in UTC that ends in `Z`, where "
    "text and time agree.",
    "An entry written with another offset can be the latest in time and not as text.",
    "The ledger is then read at a time before that entry, and the parent refuses it: where the "
    "start of the review is stamped `08:00:00-05:00` after `acknowledged` at `09:10:00Z`, the "
    "ledger is read at `10:10:00Z`, and the store has no parent outcome view.",
    "The comparison is left as it is for v1: it sets the `as_of_utc` of every v1 ledger the "
    "rehearsal writes, and a v1 writer writes what it wrote.",
    "With entries at `09:20:00Z` and `09:20:00.500000Z` a v1 ledger is read at `10:20:00Z`, "
    "and compared as times it would be read at `10:20:00.500000Z`.",
    "A ledger with a closing entry is written in v2 and compares the times as times (Decision "
    "10), so a closing entry is no such entry any more.",
)
LEDGER_STAYS_OUT = (
    "**v1 is not changed.** A v1 ledger cannot close a request without completion.",
    "A row of a v1 ledger that never completes stays open and is counted as stalled, as "
    "before.",
    "**No reopening.** Nothing follows `closed_without_completion`.",
    "The pilot's three ways to close a matter without delivery lead to states that accept no "
    "command.",
    "**No reason text and no further category.** The three categories are what the pilot can "
    "close for.",
    "Another category is another format version.",
    "**No target for the new count.** `legal-function-os.outcome-config.v1` is unchanged, and "
    "the count has no KPI tile.",
    "**No schema file.** v1 has none, and the tower's module stays the definition of both "
    "formats.",
    "**A closing without a scripted time.** The rehearsal's ledger holds scripted events only.",
    "A matter of a scripted store that was closed by a command without a scripted time keeps "
    "its row open in the parent outcome view, as before.",
    "The room measures such a matter on the recorded clock, where its closing event has a "
    "time.",
    *LEDGER_STAYS_OUT_STAMPED_EARLY,
    *LEDGER_STAYS_OUT_OUT_OF_ORDER,
    *LEDGER_STAYS_OUT_READ_AT,
    "**The Pages site** shows the v1 example as before.",
    "The v2 example is not published there.",
)
# What the note of 2026-12-14 says of the time a ledger is read at. The third new item of
# "What stays out" was recorded as a limit first; the owner's delegate decided it the same
# day, and these three items say what was decided and built.
LEDGER_NOTE_READ_AT = (
    "**Recorded as a limit, then decided and changed for v2.** The third of those items was "
    "first recorded on this day as a limit of every rehearsal ledger.",
    "It named a closing entry: a withdrawal stamped `08:00:00-05:00`, which is 13:00 in UTC, "
    "after `work_started` at `09:20:00Z` was written, the ledger was read at `10:20:00Z`, the "
    'parent refused it ("event PM-ROUTINE-001-05 occurs after as_of_utc"), and the store had '
    "no parent outcome view.",
    "Before this record the same store gave a view with the row open.",
    "The owner's delegate decided it on 2026-12-14: compare as times for v2 ledgers only.",
    "A ledger that holds a closing entry is written in v2, and `metrics.to_parent_ledger` now "
    "sets the time it is read at one hour after its latest entry as a time.",
    "That store has a view, its ledger is read at `09:00:00-05:00`, which is 14:00 in UTC, and "
    "its row is closed as withdrawn.",
    "Every entry of such a ledger is compared, not the closing entry alone.",
    "**What the read time of a v2 ledger looks like.** It is written as before: one hour after "
    "the latest entry, in the offset of that entry, with `Z` for an offset of zero and with "
    "its fraction of a second.",
    "Of entries at one moment the latest as text is taken.",
    "A v2 ledger in which text and time agree on the latest entry is therefore read at the "
    "time it was read at.",
    "They agree where every time is written as the three scripts write theirs, a whole second "
    "in UTC that ends in `Z`.",
    "Where they do not agree, a ledger that the parent read is now read later: a closing at "
    "`09:20:00.500000Z` after `work_started` at `09:20:00Z` is read at `10:20:00.500000Z` and "
    "was read at `10:20:00Z`.",
    "An entry whose time is not a time with a time zone is not compared.",
    "The parent refuses the ledger for that entry, and such a store had no view before either.",
    "**What stays for v1.** A ledger without a closing entry is written in v1, byte for byte "
    "as before: the line that compares the times as text is the line it was.",
    "Comparing as times for every ledger was not chosen, because it would change what a v1 "
    "writer writes.",
    "The limit stays for v1, and the third of those items now names that case only.",
    "Decision 10 has the rule.",
    "The room's ledger of one matter needed no change: `timing.matter_timing` has compared "
    "times as times since it was written.",
)
# The note of 2026-12-14, which stands below "What stays out" and before the alternatives.
LEDGER_NOTE_STAMPED_EARLY = (
    "Note (2026-12-14): a closing stamped before the latest entry of its matter writes no "
    "closing entry.",
    "The owner's decision of 2026-12-01 stands as recorded.",
    "The owner's delegate decided this case on 2026-12-14.",
    "**What was wrong.** As built on 2026-12-10 the bridge wrote the closing entry at the time "
    "of the closing event, whatever that time was.",
    "A scripted store held the first script up to `review_started`, where the ledger ends with "
    "`work_started` at 09:20, and a withdrawal stamped 09:00.",
    "Its closing entry stood at 09:00 after an entry at 09:20, the parent refused the ledger "
    '("event PM-ROUTINE-001-05 is out of chronological order for PM-ROUTINE-001"), and the '
    "store had no parent outcome view.",
    "Before this record the same store gave a view with the row open.",
    "A closing whose scripted time was not a time with a time zone left the store without a "
    "view as well.",
    "**What holds now.** The bridge writes the closing entry only at a time the parent takes: "
    "a time with a time zone that no entry of the matter is later than.",
    "Otherwise it writes none, as for a closing without a scripted time.",
    "The row stays open, a store with no other closing is written in v1 as before this record, "
    "and the view of the whole store is built.",
    "Times are compared as times, so the same moment written with another offset is the same "
    "time.",
    "**Not chosen.** The time of the closing is not moved to the time of the latest entry, and "
    "no time is made up: the ledger would say that the request closed at a time no event of "
    "the matter holds.",
    "**A closing at the time of the latest entry** is written, and the row closes.",
    "The parent refuses an entry that is earlier than the entry before it and takes one at the "
    "same time.",
    "A decline on a request that was never acknowledged was written so from the start: "
    "`acknowledged` and the closing entry at one time.",
    "**Corrected in place.** Decision 9 said that the bridge ends the ledger of every such "
    "matter with the event, at the time of the closing event.",
    "It now names the exception.",
    '"What stays out" has three more items, each with its day.',
    "**Recorded and not changed.** The second of those items was so before this record: an "
    "entry stamped before the entry before it stops the view of the store, and `pilot verify` "
    "ends in a traceback where the view cannot be built.",
    "The third was so before this record as well, and it is not changed for a v1 ledger: the "
    "time such a ledger is read at is found by comparing times as text.",
    *LEDGER_NOTE_READ_AT,
    "**Unchanged.** Both formats, the tower, the three scenario scripts, the dated rehearsal of "
    "2026-10-06 and every schema file.",
    "A ledger that the bridge wrote on 2026-12-10 and the parent read is written as it was, "
    "entry for entry.",
    "Its read time is the one it was where text and time agree on its latest entry.",
    "**Tests.** `supervised-agent/tests/test_pilot_closed_without_completion.py` holds the "
    "store this was shown on, three more closings stamped before the latest entry, such a row "
    "beside a row that closes, a closing at the time of the latest entry, a closing whose time "
    "is no time with a time zone, `pilot verify` on such a store, and the second new item as "
    "it was.",
    "For the time a ledger is read at it holds the store the limit was shown on, closings with "
    "another offset and with a fraction of a second, a ledger in which another entry than the "
    "closing is the latest, and four v1 ledgers by their hash, one of them the ledger the "
    "parent refuses.",
)
# The changelog entry of that note, in full, and what the entry on the second format says
# of it since.
STAMPED_EARLY_ENTRY_NAME = (
    "Pilot: a closing stamped before the latest ledger entry of its matter no longer stops the "
    "parent outcome view for the whole store"
)
# The entry on the time a ledger with a closing entry is read at (2026-12-14), by its
# opening words. The entry of the fix before it names it since. It is held in full further
# down, where the names it uses are defined.
READ_AT_ENTRY_NAME = (
    "Pilot: a closing entry that is the latest as a time and not as text no longer stops the "
    "parent outcome view for the whole store"
)
STAMPED_EARLY_ENTRY = (
    f"- {STAMPED_EARLY_ENTRY_NAME}. "
    'Since the entry "Outcome control tower and pilot: a second service-event ledger format '
    "closes a request without completion\" the pilot's bridge wrote the closing entry of a "
    "matter that was withdrawn, declined or marked a duplicate at the scripted time of its "
    "closing event, whatever that time was. "
    "The parent tower refuses a whole ledger in which an entry of a request is earlier than "
    "the entry before it. "
    "A store with the first script run up to `review_started`, where the ledger ends with "
    "`work_started` at 09:20, and a withdrawal stamped 09:00 therefore had no parent outcome "
    'view ("event PM-ROUTINE-001-05 is out of chronological order for PM-ROUTINE-001"), and '
    "`pilot verify` ended in a traceback on it and wrote no `parent-outcome-view.json`. "
    "Before that entry the same store gave a view with the row open. "
    "An independent review of the second format found it, and the owner's delegate decided the "
    "case on 2026-12-14: the bridge writes no closing entry where the scripted time of the "
    "closing lies before the latest ledger entry of its matter. "
    "The row stays open, a store with no other closing is written in v1 as before, and the "
    "view of the whole store is the view it gave before that closing. "
    "No time is moved and none is made up. "
    "A closing whose scripted time is not a time with a time zone writes no closing entry "
    "either: since the same entry it had left the store without a view as well. "
    "A closing stamped at exactly the time of the latest entry is written and closes the row, "
    "because the tower takes two entries of a request at the same time. "
    "Times are compared as times, so the same moment written with another offset is the same "
    "time. "
    "Known and not changed, recorded in [ADR "
    '0015](docs/adr/0015-ledger-closed-without-completion.md) under "What stays out": the '
    "bridge checks the time of no other entry. "
    "A decline or a duplicate on a request that was never acknowledged is reported as "
    "`acknowledged` and a closing that ends a snooze as `resumed`, at the time of the closing, "
    "and stamped before the entry before it that entry stops the view of the store as it did "
    "before the second format. "
    "`pilot verify` still ends in a traceback where the view cannot be built. "
    "And the rehearsal found the latest entry, one hour after which it reads its ledger, by "
    "comparing times as text: an entry written with another offset than the others, a closing "
    "entry among them, could lie after that time and stop the view. "
    "That changed the same day for a ledger with a closing entry and stays so for a ledger "
    f'without one (the entry "{READ_AT_ENTRY_NAME}"). '
    "A note of 2026-12-14 in ADR 0015 records the case, and Decision 9 of that record is "
    "corrected in place. "
    "The runbook and the capability record say it where they describe the row. "
    "Tests: `supervised-agent/tests/test_pilot_closed_without_completion.py`; the records are "
    "held in `tests/test_research_docs.py`."
)
LEDGER_ALTERNATIVES = (
    "**Add the event to v1.** A v1 reader that met it would refuse the ledger, and the rule "
    "for v1 formats is that no event type is added to them.",
    "**Report the closing as `completed`.** The request would count as completed work and be "
    "measured against the resolution target, and `completed` cannot follow `submitted`, "
    "`acknowledged` or `assigned`.",
    "**Leave such requests out of the ledger.** A request legal received and answered would "
    "vanish from the response measure and from every count.",
    "**Carry the typed reason in the event.** The ledger would hold free text of a matter, and "
    "the tower copies every key of an event to its output.",
    "**Keep one output format and add the counts to it.** The v1 output would gain fields, a "
    "state and a value of `resolution_sla`, which the rule for v1 formats excludes.",
    "**Write the v1 output for a v2 ledger without the event.** That output would name a "
    "ledger format in `source.ledger_schema` that no v1 output has named, a new value in a v1 "
    "format, and the format of the output would depend on the rows and not on the format that "
    "was read.",
    "**Write v2 always.** Every ledger the pilot writes today would change, and a reader that "
    "knows v1 only would refuse it.",
)
CLOSED_ROWS_NOTE = (
    "Note (2026-12-10): parent tower rows for matters closed without delivery close.",
    "The owner decided it on 2026-12-01: such a row closes, it is not counted as completed "
    "work, not measured against the resolution target and not counted as stalled, and it is "
    "counted on its own.",
    "[ADR 0015](0015-ledger-closed-without-completion.md) records how.",
    "**A second ledger format.** `legal-function-os.service-event-ledger.v2` is v1 plus one "
    "event, `closed_without_completion`, with a reason category: `withdrawn`, `declined` or "
    "`duplicate`. v1 is unchanged and still has no such event.",
    "**What the bridge writes.** The ledger of a matter that was withdrawn, declined or marked "
    "a duplicate ends with that event, at the time of the closing event.",
    "It follows what Decision 10 reports: a decline or a duplicate on an unacknowledged "
    "request is `acknowledged` and then closed, and a closing that ends a snooze is `resumed` "
    "and then closed.",
    "**What the parent outcome view shows.** The row is closed.",
    "It is not counted as completed, open or stalled, its resolution target reads "
    "`not_applicable`, and it is counted under its reason category.",
    "Its response target is measured as before.",
    "**The room is unchanged.** It marked the resolution target of such a matter not "
    "applicable and measured it to its closing event, and it does so now.",
    '**Corrected in place.** The first item under "Known and out of scope" said that such rows '
    '"stay open, and the tower counts such a row as stalled once it has been inactive for the '
    'configured time".',
    'It said: "Closing these rows needs a new event type in that contract, which is its own '
    "decision.",
    "Until then the review room marks their resolution target not applicable and measures them "
    "to their closing event, and only the rehearsal's parent outcome view shows them open.\" "
    "The item now says what held until 2026-12-10 and what holds since.",
    "The adaptation plan said the same in two places and is corrected in the same way.",
    "**What remains.** A matter of a scripted store that was closed by a command without a "
    "scripted time keeps its row open in the parent outcome view, because the rehearsal's "
    "ledger holds scripted events only.",
    "**Unchanged.** The states, the transitions, the three scenario scripts, the dated "
    "rehearsal of 2026-10-06, the shared contract and every schema file.",
    "**Tests.** `supervised-agent/tests/test_pilot_closed_without_completion.py` holds a "
    "withdrawal, a decline and a duplicate in each state a matter can be closed in, the store "
    "this limit was shown on, and a store without such a matter.",
)
CLOSED_ROWS_ITEM = (
    "Closed on 2026-12-10 (corrected in place; the note of 2026-12-10 says what stood here).",
    "Parent tower rows for matters closed without delivery (withdrawn, declined or duplicate) "
    "stayed open until that day, and the tower counted such a row as stalled once it had been "
    "inactive for the configured time (16 business hours in the bundled outcome config).",
    "The parent ledger, `legal-function-os.service-event-ledger.v1`, has no event for closing "
    "without completion.",
    "Its only closing event, `completed`, counts the request as completed work and measures it "
    "against the resolution target, and it cannot follow `submitted`, `acknowledged` or "
    "`assigned`.",
    "Since 2026-12-10 a second format of the ledger has an event for it, and such a row closes "
    "([ADR 0015](0015-ledger-closed-without-completion.md)).",
    "The review room marks the resolution target of such a matter not applicable and measures "
    "it to its closing event, as before.",
    "No scenario script closes a matter without delivery.",
)
LEDGER_ENTRY = (
    "- Outcome control tower and pilot: a second service-event ledger format closes a request "
    "without completion ([ADR 0015](docs/adr/0015-ledger-closed-without-completion.md)). The "
    "owner decided it on 2026-12-01 and it was built on 2026-12-10. The first format, "
    "`legal-function-os.service-event-ledger.v1`, has no event for a request that is "
    "withdrawn, declined or closed as a duplicate. Its row stayed open in the outcome control "
    "tower and was counted as stalled once it had been inactive for the configured time, and "
    "the pilot's parent outcome view showed every matter closed without delivery so ([ADR "
    "0010](docs/adr/0010-triage-verbs.md) recorded it as known and out of scope). "
    "`legal-function-os.service-event-ledger.v2` is v1 plus one event, "
    "`closed_without_completion`, with a `reason_category` of `withdrawn`, `declined` or "
    "`duplicate` and no text of the reason. The event may follow every state event but "
    "`completed`, and nothing follows it. The tower reads both formats and refuses any other. "
    "A v1 ledger is read as before and the output for it does not change by a byte, and a v2 "
    "ledger without the event gives the numbers of the same ledger in v1. For a v2 ledger the "
    "output is `legal-function-os.outcome-control-tower.v2`: the v1 output plus "
    "`closed_without_completion_requests` and `closed_without_completion_by_reason` in the "
    "summary, a count per queue and the reason category of each row. A row closed without "
    "completion is closed at its closing event. It is not counted as completed, open or "
    "stalled, its resolution target reads `not_applicable`, it claims no labour-efficiency "
    "value and no external-spend avoidance, and its planned points and effort are left out of "
    "the queue calibration. Its response target is measured where it got a first response, its "
    "effort counts as a cost, and it stays in the denominator of the throughput rate. A writer "
    "writes v1 whenever no event closes a request so (`ledger_schema_for`), so a ledger that "
    "could be written before is written as it was. The pilot's bridge writes the event for a "
    "submitted matter that was withdrawn, declined or marked a duplicate, at the scripted time "
    "of its closing event, and the parent outcome view shows the row closed. A store without "
    "such a matter is written in v1 exactly as before, and the dated rehearsal of 2026-10-06 "
    "is unchanged. A matter closed by a command without a scripted time keeps its row open in "
    "that view, and since 2026-12-14 so does a matter whose closing is stamped before its "
    f'latest ledger entry (the entry "{STAMPED_EARLY_ENTRY_NAME}"). New files: the bundled '
    "example "
    "`src/legal_function_os/data/service_events_v2.json` and the tower's output for it under "
    "`examples/service-event-ledger-v2/`, written by `make demo` and compared by `make "
    "check-generated`. No schema file changes. A note of 2026-12-10 in ADR 0010 corrects its "
    'known-limit item in place, and the adaptation plan and the entry "Pilot: a scripted draft '
    'that never reached legal no longer stops the parent outcome view for every other matter" '
    "are corrected in the same way. Tests: `tests/test_service_event_ledger_v2.py` and "
    "`supervised-agent/tests/test_pilot_closed_without_completion.py`; the records are held in "
    "`tests/test_research_docs.py`."
)
# What ADR 0010 and the adaptation plan said until 2026-12-10. The note of that day in ADR
# 0010 quotes the two passages of its item once each, as what stood there.
THE_OPEN_ROWS_AS_THEY_WERE = (
    '"stay open, and the tower counts such a row as stalled once it has been inactive for the '
    'configured time"',
    '"Closing these rows needs a new event type in that contract, which is its own decision. '
    "Until then the review room marks their resolution target not applicable and measures them "
    "to their closing event, and only the rehearsal's parent outcome view shows them open.\"",
)
PLAN_KNOWN_LIMIT_CLOSED = (
    "**Known limit, closed on 2026-12-10.** Parent tower rows for matters closed without "
    "delivery stayed open and could be counted as stalled, because the parent ledger had no "
    "event for closing without completion ([ADR 0010](../adr/0010-triage-verbs.md), "
    "Consequences). A second ledger format has that event since 2026-12-10, and such a row "
    "closes ([ADR 0015](../adr/0015-ledger-closed-without-completion.md))."
)
PLAN_CHOICE_LIMIT_CLOSED = (
    "One limit stayed and was recorded in [ADR 0010](../adr/0010-triage-verbs.md), amended: "
    "parent tower rows for matters closed without delivery stayed open, because the parent "
    "ledger had no event for closing without completion, and a new event type there was its "
    "own decision. The owner took that decision on 2026-12-01, and since 2026-12-10 such a row "
    "closes ([ADR 0015](../adr/0015-ledger-closed-without-completion.md))."
)
LEDGER_ENTRY_NAME = (
    "Outcome control tower and pilot: a second service-event ledger format closes a request "
    "without completion"
)
# The changelog entry on the time a ledger with a closing entry is read at, in full
# (2026-12-14).
READ_AT_ENTRY = (
    f"- {READ_AT_ENTRY_NAME}. "
    "The rehearsal reads its ledger one hour after the latest entry, and it found the latest "
    "by comparing the times as text. "
    "An entry written with another offset than the others can be the latest as a time and not "
    "as text, and the parent tower refuses a ledger that is read before one of its entries. "
    "It was so before the second ledger format for any entry, and since the entry "
    f'"{LEDGER_ENTRY_NAME}" a closing entry could be that entry. '
    "A store with the first script run up to `review_started`, where the ledger ends with "
    "`work_started` at `09:20:00Z`, and a withdrawal stamped `08:00:00-05:00`, which is 13:00 "
    "in UTC, had its ledger read at `10:20:00Z` and no parent outcome view "
    '("event PM-ROUTINE-001-05 occurs after as_of_utc"). '
    "Before that entry the same store gave a view with the row open. "
    f'The entry "{STAMPED_EARLY_ENTRY_NAME}" recorded it as a known limit on 2026-12-14, and '
    "the owner's delegate decided it the same day: compare as times for v2 ledgers only. "
    "A ledger that holds a closing entry is written in v2, and the time it is read at is now "
    "one hour after its latest entry as a time. "
    "That store has a view, its ledger is read at `09:00:00-05:00`, which is 14:00 in UTC, and "
    "its row is closed as withdrawn. "
    "Every entry of such a ledger is compared, not the closing entry alone. "
    "The read time is written as before: one hour after the latest entry, in the offset of "
    "that entry, with `Z` for an offset of zero and with its fraction of a second. "
    "Of entries at one moment the latest as text is taken, so a v2 ledger in which text and "
    "time agree on the latest entry is read at the time it was read at. "
    "They agree where every time is written as the three scenario scripts write theirs, a "
    "whole second in UTC that ends in `Z`. "
    "Where they do not agree, a ledger that the tower read is now read later: a closing at "
    "`09:20:00.500000Z` after `work_started` at `09:20:00Z` is read at `10:20:00.500000Z` and "
    "was read at `10:20:00Z`. "
    "An entry whose time is not a time with a time zone is not compared. "
    "The tower refuses the ledger for that entry, and such a store had no view before either. "
    "A ledger without a closing entry is written in v1 and does not change by a byte: it finds "
    "its latest entry by comparing the times as text, as before. "
    "The limit stays for it, because that comparison sets the `as_of_utc` of every v1 ledger "
    "the rehearsal writes. "
    "With entries at `09:20:00Z` and `09:20:00.500000Z` a v1 ledger is read at `10:20:00Z`, "
    "and compared as times it would be read at `10:20:00.500000Z`. "
    "The review room's ledger of one matter needed no change: it has compared times as times "
    "since it was written. "
    "[ADR 0015](docs/adr/0015-ledger-closed-without-completion.md) has the rule in Decision "
    '10, the v1 case under "What stays out" and the decision in its note of 2026-12-14. '
    "Tests: `supervised-agent/tests/test_pilot_closed_without_completion.py`; the records are "
    "held in `tests/test_research_docs.py`."
)
# The changelog entry on two tests of the second format that held less than the record
# says, in full (2026-12-14).
TWO_TESTS_ENTRY = (
    "- Two tests of 2026-12-10 held less than the record of the second ledger format says. "
    "[ADR 0015](docs/adr/0015-ledger-closed-without-completion.md) and the entry "
    f'"{LEDGER_ENTRY_NAME}" say '
    "that `make check-generated` compares the tower's output for the bundled v2 example. "
    "The test of it looked for two names in the text of `scripts/check_generated.py` and "
    "did not run the script, so a check that wrote the v2 example and compared none of its "
    "three files passed the suite. "
    "`tests/test_service_event_ledger_v2.py` now runs the check on a copy of the committed "
    "v2 example and of the bundled data: it passes on the copy as it is, and it fails on each "
    "of the three files when the file is changed and when it is missing. "
    "No test held the writer rule of that record, v1 whenever no event closes a request "
    "without completion, for the review room's ledger of one matter. "
    "That ledger is written nowhere and the timing reads the same from either format, so a "
    "room that wrote v2 for every matter passed the pilot's suite. "
    "`supervised-agent/tests/test_pilot_closed_without_completion.py` now takes the ledger "
    "as the room hands it to the tower: v1 for an open matter, for a delivered one and for "
    "one whose closing was not written, and v2 for a withdrawn, a declined and a duplicate "
    "one. "
    "An independent review of the second format found both. "
    "No behaviour changes with these two."
)
DRAFTS_ENTRY_NAME = (
    "Pilot: a scripted draft that never reached legal no longer stops the parent outcome view "
    "for every other matter"
)
DRAFTS_ENTRY_CORRECTED = (
    "Two things stay as they were. A store in which no matter was submitted has no parent "
    "outcome view, because the tower needs at least one event. `verify` over a store in which "
    "a script stopped before its submission gets one step further: it writes "
    "`parent-outcome-view.json` and still stops at the shared-contract export, which reads each "
    "script's matter as a matter owner and is refused a draft that only its requester can see. "
    "A third stayed as it was with this fix and changed on 2026-12-10: parent tower rows for "
    "matters that were submitted and then closed without delivery stayed open, the limit [ADR "
    "0010](docs/adr/0010-triage-verbs.md) recorded, and they close since the entry "
    f'"{LEDGER_ENTRY_NAME}". '
)
CONTRACTS_README_LEDGER = (
    "It takes queue, service levels and the approval tier from `legal_function_os.rules.decide`, "
    "exports its events in `legal-function-os.service-event-ledger.v1` for the outcome control "
    "tower, and exports each matter in this shared contract.",
    "A submitted matter that was withdrawn, declined or marked a duplicate closes in that "
    "ledger with the event `closed_without_completion` and a reason category, at the scripted "
    "time of its closing.",
    "v1 has no such event, so a ledger that holds one is written in "
    "`legal-function-os.service-event-ledger.v2`, which is v1 plus that event, and a ledger "
    "that holds none is written in v1 as before ([ADR "
    "0015](../docs/adr/0015-ledger-closed-without-completion.md)).",
    "Neither ledger format has a schema file here: "
    "`src/legal_function_os/outcome_control_tower.py` defines both, and ADR 0015 holds the "
    "second in full.",
)
MODULES_LEDGER_FORMATS = (
    "The ledger has two formats.",
    "`legal-function-os.service-event-ledger.v2` is v1 plus one event, "
    "`closed_without_completion`, for a request that was withdrawn, declined or closed as a "
    "duplicate.",
    "Such a request is closed and counted on its own: not as completed work, not against the "
    "resolution target and not as stalled ([ADR "
    "0015](adr/0015-ledger-closed-without-completion.md), with the format in full).",
    "The tower reads both formats, and its output for a v1 ledger is unchanged.",
    "The [output for the bundled v2 "
    "example](../examples/service-event-ledger-v2/legal-outcome-control-tower.md) shows the "
    "count.",
)
V2_EXAMPLE = "examples/service-event-ledger-v2/legal-outcome-control-tower"


def _table(text: str, first_heading: str) -> list[list[str]]:
    """The rows of the Markdown table of ``text`` whose first column is ``first_heading``."""

    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first_heading} |"))
    rows = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


class LedgerRecordTest(unittest.TestCase):
    """ADR 0015: a second ledger format closes a request without completion.

    tests/test_service_event_ledger_v2.py and
    supervised-agent/tests/test_pilot_closed_without_completion.py pin the behaviour. These
    pin the record of it, the format it holds in full against the tower's module, the note
    in ADR 0010 with the item it corrects in place, and the other records that say it.
    """

    def test_the_record_is_held_in_full(self) -> None:
        text = (ROOT / "docs" / "adr" / LEDGER_RECORD).read_text(encoding="utf-8")
        self.assertTrue(
            text.startswith(
                "# 0015. A second ledger format closes a request without completion\n\n"
                "- Status: Accepted\n- Date: 2026-12-10\n"
            )
        )
        self.assertEqual(
            re.findall(r"^## (.+)$", text, re.M),
            [
                "Context",
                "Decision",
                "The second format in full",
                "What each number does",
                "Consequences",
                "What stays out",
                "Alternatives rejected",
            ],
        )
        header = text.split("\n## Context\n", 1)[0].split("\n", 1)[1]
        self.assertEqual(_prose(header), " ".join(LEDGER_HEADER))
        self.assertEqual(_prose(_section(text, "Context")), " ".join(LEDGER_CONTEXT))
        decision = _section(text, "Decision")
        self.assertEqual(
            re.findall(r"^(\d+)\. ", decision, re.M), [str(n) for n in range(1, 11)]
        )
        self.assertEqual(_prose(decision), " ".join(LEDGER_DECISION))
        self.assertEqual(
            _prose(_section(text, "What each number does")), " ".join(LEDGER_NUMBERS)
        )
        self.assertEqual(_prose(_section(text, "Consequences")), " ".join(LEDGER_CONSEQUENCES))
        # The record has one dated note, of 2026-12-14. It stands below the items of "What
        # stays out" and before the alternatives, and both are held in full.
        self.assertEqual(re.findall(r"^Note \((.+?)\):", text, re.M), ["2026-12-14"])
        stays_out, note = _section(text, "What stays out").split("\nNote (2026-12-14):", 1)
        self.assertEqual(_prose(stays_out), " ".join(LEDGER_STAYS_OUT))
        self.assertEqual(
            _prose("Note (2026-12-14):" + note), " ".join(LEDGER_NOTE_STAMPED_EARLY)
        )
        self.assertEqual(
            _prose(text.split("\n## Alternatives rejected\n", 1)[1]),
            " ".join(LEDGER_ALTERNATIVES),
        )
        # It is the record of the day it was built, and it names the day of the owner's
        # decision. What was added on 2026-12-14 names its day where it stands: in
        # Decisions 9 and 10, in three items of "What stays out" and in the note.
        self.assertIn("Records the owner's decision of 2026-12-01:", LEDGER_HEADER[0])
        self.assertIn("The owner's decision of 2026-12-01 stands", LEDGER_NOTE_STAMPED_EARLY[1])
        self.assertEqual(
            [sentence for sentence in LEDGER_DECISION if "2026-12-14" in sentence],
            [
                LEDGER_DECISION_9_CORRECTED[0],
                LEDGER_DECISION_9_CORRECTED[-1],
                LEDGER_DECISION_10_ADDED[0],
                LEDGER_DECISION_10_ADDED[-1],
            ],
        )
        # Decision 10 ends with what was added, and Decision 9 with what was corrected.
        self.assertEqual(LEDGER_DECISION[-3:], LEDGER_DECISION_10_ADDED)
        self.assertEqual(
            [sentence for sentence in LEDGER_STAYS_OUT if "2026-12-14" in sentence],
            [
                LEDGER_STAYS_OUT_STAMPED_EARLY[0],
                LEDGER_STAYS_OUT_OUT_OF_ORDER[0],
                LEDGER_STAYS_OUT_READ_AT[0],
            ],
        )
        self.assertNotIn("2026-12-14", text.split("\n## Decision\n", 1)[0])
        # Plain sentences: no dash that stands for a comma or a colon.
        self.assertNotIn("\u2014", text)
        self.assertNotIn("\u2013", text)

    def test_the_format_in_the_record_is_the_one_the_tower_reads(self) -> None:
        text = (ROOT / "docs" / "adr" / LEDGER_RECORD).read_text(encoding="utf-8")
        section = _section(text, "The second format in full")
        # The prose between the tables and the example is held in full.
        without_example = re.sub(r"^```json\n.*?^```\n", "", section, flags=re.M | re.S)
        self.assertEqual(section.count("```"), 2)
        prose = "\n".join(
            line for line in without_example.splitlines() if not line.startswith("|")
        )
        self.assertEqual(_prose(prose), " ".join(LEDGER_FORMAT_PROSE))
        # The keys of a ledger and of an event.
        self.assertEqual(
            _table(section, "Key")[:3],
            [
                ["`schema`", f"`{tower.LEDGER_SCHEMA_V2}`"],
                ["`as_of_utc`", "The time the ledger is read at: ISO 8601 with a time zone"],
                ["`events`", "A list of at least one event object"],
            ],
        )
        lines = section.splitlines()
        keys = _table("\n".join(lines[lines.index("An event is one JSON object.") :]), "Key")
        self.assertEqual(
            [(key, required) for key, required, _ in keys],
            [
                ("`event_id`", "yes"),
                ("`request_id`", "yes"),
                ("`event_type`", "yes"),
                ("`occurred_at_utc`", "yes"),
                ("`effort_minutes`", "no"),
                ("`actor_role`", "no"),
                ("`reason_category`", "on `closed_without_completion`"),
            ],
        )
        self.assertEqual(keys[-1][2], "`withdrawn`, `declined` or `duplicate`")
        self.assertEqual(
            sorted(re.findall(r"`(\w+)`", keys[-1][2])), sorted(tower.CLOSING_REASON_CATEGORIES)
        )
        self.assertEqual(len(tower.EVENT_TYPES_V2), 12)
        self.assertEqual(len(tower.EVENT_TYPES), 11)
        # The table of transitions is the one the module holds for v2, row for row.
        closed = tower.CLOSED_WITHOUT_COMPLETION
        written: dict[str | None, set[str]] = {}
        for after, follow in _table(section, "After"):
            state = None if after == "the start of a request" else after.strip("`")
            self.assertNotIn(state, written)
            written[state] = set() if follow == "nothing" else set(re.findall(r"`(\w+)`", follow))
            if follow != "nothing":
                names = re.findall(r"`(\w+)`", follow)
                self.assertEqual(follow, ", ".join(f"`{name}`" for name in names))
        self.assertEqual(written, {**tower.ALLOWED_TRANSITIONS_V2, closed: set()})
        # Without the last row and the closing event in the other rows, the table is v1.
        self.assertEqual(
            {
                state: allowed - {closed}
                for state, allowed in written.items()
                if state != closed
            },
            tower.ALLOWED_TRANSITIONS,
        )
        # The example of the record is a ledger the tower reads: one request, closed as a
        # duplicate before any response. The same ledger named v1 is refused.
        [example] = re.findall(r"^```json\n(.*?)^```\n", section, re.M | re.S)
        ledger = json.loads(example)
        self.assertEqual(ledger["schema"], tower.LEDGER_SCHEMA_V2)
        requests = [
            request
            for request in json.loads(bundled_path("sample_requests.json").read_text("utf-8"))
            if request["id"] == "REQ-1008"
        ]
        config = json.loads(bundled_path("outcome_config.json").read_text("utf-8"))
        output = tower.build_outcome_control_tower(requests, ledger, config)
        [row] = output["requests"]
        self.assertEqual(
            (row["state"], row["closed_without_completion_reason"], row["response_sla"]),
            (closed, "duplicate", "unmeasured"),
        )
        self.assertEqual((row["stalled"], row["resolution_sla"]), (False, "not_applicable"))
        with self.assertRaises(ValueError):
            tower.build_outcome_control_tower(
                requests, {**ledger, "schema": tower.LEDGER_SCHEMA}, config
            )
        # The two events of the example are events of the bundled v2 example.
        bundled = json.loads(bundled_path("service_events_v2.json").read_text("utf-8"))
        for event in ledger["events"]:
            with self.subTest(event["event_id"]):
                self.assertIn(event, bundled["events"])
        self.assertEqual(ledger["as_of_utc"], bundled["as_of_utc"])

    def test_the_record_names_every_key_of_the_output(self) -> None:
        # "What each number does" says what holds for a row closed without completion,
        # number by number. Every key of a v2 output is named there, so a key that is
        # added to the output later fails here until the record says what it does.
        def load(name: str) -> Any:
            return json.loads(bundled_path(name).read_text("utf-8"))

        output = tower.build_outcome_control_tower(
            load("sample_requests.json"),
            load("service_events_v2.json"),
            load("outcome_config.json"),
        )
        self.assertEqual(output["schema"], tower.OUTPUT_SCHEMA_V2)
        text = (ROOT / "docs" / "adr" / LEDGER_RECORD).read_text(encoding="utf-8")
        named = set(re.findall(r"`([\w.]+)`", _section(text, "What each number does")))
        keys = {
            *output,
            *output["executive_summary"],
            *(f"source.{key}" for key in output["source"]),
            *(key for row in output["requests"] for key in row),
            *(key for row in output["queue_calibration"] for key in row),
        }
        self.assertEqual(sorted(keys - named - {"source", "queue"}), [])
        self.assertIn("closed_without_completion_requests", keys)
        self.assertIn("closed_without_completion_reason", keys)

    def test_the_triage_record_says_that_such_rows_close(self) -> None:
        # The note of 2026-12-10 in ADR 0010 is the last dated note of the record, stands
        # before the alternatives and is held in full. It names the owner's decision with
        # its day.
        text = (ROOT / "docs" / "adr" / "0010-triage-verbs.md").read_text(encoding="utf-8")
        self.assertEqual(text.count("\nNote (2026-12-10):"), 1)
        before, after = text.split("\nNote (2026-12-10):", 1)
        note, rest = after.split("\n## ", 1)
        self.assertTrue(rest.startswith("Alternatives rejected\n"), rest[:40])
        self.assertNotIn("\nNote (", note)
        self.assertEqual(_prose("Note (2026-12-10):" + note), " ".join(CLOSED_ROWS_NOTE))
        self.assertIn("The owner decided it on 2026-12-01:", CLOSED_ROWS_NOTE[1])
        # The item it corrects in place is held in full, and stands where it stood: first
        # under "Known and out of scope".
        item = before.split("- Known and out of scope:\n", 1)[1].split(
            "\n  - A snooze's `until`", 1
        )[0]
        self.assertTrue(item.startswith("  - Closed on 2026-12-10 "))
        self.assertEqual(_flat(item).removeprefix("- "), " ".join(CLOSED_ROWS_ITEM))
        # What the item said is quoted in the note once, as what stood there, and no other
        # part of the record says it any more.
        flat = _flat(text)
        for said in THE_OPEN_ROWS_AS_THEY_WERE:
            with self.subTest(said[:50]):
                self.assertEqual(flat.count(said.strip('"')), 1)
                self.assertEqual(_flat("Note (2026-12-10):" + note).count(said), 1)
        # The plan said the same in two places. Each says what held and what holds now.
        plan = _flat((RESEARCH / "adaptation-plan.md").read_text(encoding="utf-8"))
        for sentence in (PLAN_KNOWN_LIMIT_CLOSED, PLAN_CHOICE_LIMIT_CLOSED):
            with self.subTest(sentence[:40]):
                self.assertEqual(plan.count(sentence), 1)
        for gone in (
            "closed without delivery stay open",
            "One limit stays and is recorded",
            "the parent ledger has no event for closing without completion",
        ):
            with self.subTest(gone):
                self.assertNotIn(gone, plan)

    def test_the_changelog_says_that_such_rows_close(self) -> None:
        release = _changelog_section("0.4.0")
        added = release.split("### Added", 1)[1].split("\n### ", 1)[0]
        entries = added.strip().splitlines()
        # New entries go on top of their subsection: it stands above the entry that was
        # the first one until then. It is found by its text and not by its place, so a
        # later entry can stand on top of it.
        self.assertEqual(entries.count(LEDGER_ENTRY), 1)
        self.assertLess(entries.index(LEDGER_ENTRY), entries.index(REOPEN_ENTRY))
        self.assertTrue(LEDGER_ENTRY.startswith(f"- {LEDGER_ENTRY_NAME} ([ADR 0015]("))
        self.assertIn(
            "The owner decided it on 2026-12-01 and it was built on 2026-12-10.", LEDGER_ENTRY
        )
        # The entry on drafts said that such rows stay open. It is corrected in place and
        # names this entry by its opening words; this entry names it in turn.
        [drafts] = [
            line for line in release.splitlines() if line.startswith(f"- {DRAFTS_ENTRY_NAME}. ")
        ]
        self.assertEqual(drafts.count(DRAFTS_ENTRY_CORRECTED), 1)
        self.assertNotIn("closed without delivery stay open", release)
        self.assertNotIn("Three things stay as they were", release)
        self.assertEqual(LEDGER_ENTRY.count(f'the entry "{DRAFTS_ENTRY_NAME}" are corrected'), 1)

    def test_the_changelog_says_what_a_closing_stamped_early_does(self) -> None:
        # The entry of 2026-12-14 is held in full. New entries go on top of their
        # subsection: it stands above the entry that was the first one under Fixed until
        # then. It is found by its text and not by its place.
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(STAMPED_EARLY_ENTRY), 1)
        self.assertLess(fixed.index(STAMPED_EARLY_ENTRY), fixed.index(UNREADABLE_ENTRY))
        self.assertEqual(STAMPED_EARLY_ENTRY.count(f'Since the entry "{LEDGER_ENTRY_NAME}" '), 1)
        self.assertIn("the owner's delegate decided the case on 2026-12-14", STAMPED_EARLY_ENTRY)
        # The entry on the second format said that only a closing without a scripted time
        # keeps its row open. It is corrected in place and names this entry.
        self.assertEqual(
            LEDGER_ENTRY.count(
                "keeps its row open in that view, and since 2026-12-14 so does a matter whose "
                "closing is stamped before its latest ledger entry (the entry "
                f'"{STAMPED_EARLY_ENTRY_NAME}"). '
            ),
            1,
        )
        # The refusal the entry and the note quote is the tower's own, word for word: an
        # entry that is earlier than the entry before it of the same request.
        quoted = "event PM-ROUTINE-001-05 is out of chronological order for PM-ROUTINE-001"
        self.assertEqual(STAMPED_EARLY_ENTRY.count(f'("{quoted}")'), 1)
        self.assertEqual(" ".join(LEDGER_NOTE_STAMPED_EARLY).count(f'("{quoted}")'), 1)
        config = json.loads(bundled_path("outcome_config.json").read_text("utf-8"))
        request = json.loads(bundled_path("sample_requests.json").read_text("utf-8"))[0]

        def read(second_at: str) -> dict[str, Any]:
            events = (("04", "submitted", "2026-09-07T09:20:00Z"), ("05", "acknowledged", second_at))
            ledger = {
                "schema": tower.LEDGER_SCHEMA,
                "as_of_utc": "2026-09-07T10:20:00Z",
                "events": [
                    {
                        "event_id": f"PM-ROUTINE-001-{number}",
                        "request_id": "PM-ROUTINE-001",
                        "event_type": event_type,
                        "occurred_at_utc": at,
                    }
                    for number, event_type, at in events
                ],
            }
            return tower.build_outcome_control_tower(
                [{**request, "id": "PM-ROUTINE-001"}], ledger, config
            )

        with self.assertRaises(ValueError) as refusal:
            read("2026-09-07T09:00:00Z")
        self.assertEqual(str(refusal.exception), quoted)
        # The same entry at the time of the entry before it is read: the tower takes two
        # entries of a request at the same time, in v1 as in v2.
        self.assertEqual(read("2026-09-07T09:20:00Z")["requests"][0]["state"], "acknowledged")

    def test_the_changelog_says_when_a_ledger_with_a_closing_entry_is_read(self) -> None:
        # The entry of 2026-12-14 on the time a ledger is read at is held in full. It stands
        # on top of the entry on the two tests, which was the first one under Fixed until
        # then. It names the entry on the second format and the entry that recorded the
        # limit by their opening words, and that entry names it in turn.
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(READ_AT_ENTRY), 1)
        self.assertLess(fixed.index(READ_AT_ENTRY), fixed.index(TWO_TESTS_ENTRY))
        self.assertTrue(READ_AT_ENTRY.startswith(f"- {READ_AT_ENTRY_NAME}. "))
        self.assertEqual(READ_AT_ENTRY.count(f'since the entry "{LEDGER_ENTRY_NAME}" '), 1)
        self.assertEqual(
            READ_AT_ENTRY.count(f'The entry "{STAMPED_EARLY_ENTRY_NAME}" recorded it as a known'),
            1,
        )
        self.assertIn(
            "the owner's delegate decided it the same day: compare as times for v2 ledgers only",
            READ_AT_ENTRY,
        )
        # The entry that recorded the limit said that the rehearsal "still finds" the latest
        # entry by comparing times as text. It is corrected in place and names this entry.
        self.assertEqual(
            STAMPED_EARLY_ENTRY.count(
                "That changed the same day for a ledger with a closing entry and stays so for "
                f'a ledger without one (the entry "{READ_AT_ENTRY_NAME}"). '
            ),
            1,
        )
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertNotIn("still finds the latest entry", changelog)
        # The record says the same in three places: Decision 10, the item that now names
        # the v1 case only, and the note. No part of it says any more that a closing entry
        # stops the view so.
        record = _flat((ROOT / "docs" / "adr" / LEDGER_RECORD).read_text(encoding="utf-8"))
        self.assertNotIn("Since this record a closing entry can be such an entry", record)
        self.assertNotIn("The comparison is left as it is: it sets", record)
        self.assertEqual(record.count("compare as times for v2 ledgers only"), 1)
        self.assertIn("compare as times for v2 ledgers only", LEDGER_NOTE_READ_AT[3])
        self.assertIn("comparing the times as times", LEDGER_DECISION_10_ADDED[0])
        self.assertIn("for v1 only", LEDGER_STAYS_OUT_READ_AT[0])
        # The refusal the entry and the note quote is the tower's own, word for word: the
        # ledger of that store, read at the time the comparison as text gave. Read at the
        # time the entry and the note name, the tower takes it, and the row is closed.
        quoted = "event PM-ROUTINE-001-05 occurs after as_of_utc"
        self.assertEqual(READ_AT_ENTRY.count(f'("{quoted}")'), 1)
        self.assertEqual(" ".join(LEDGER_NOTE_READ_AT).count(f'("{quoted}")'), 1)
        config = json.loads(bundled_path("outcome_config.json").read_text("utf-8"))
        request = json.loads(bundled_path("sample_requests.json").read_text("utf-8"))[0]
        day = "2026-09-07T"

        def read(schema: str, read_at: str, *entries: tuple[str, str]) -> dict[str, Any]:
            events = [
                {
                    "event_id": f"PM-ROUTINE-001-{number:02d}",
                    "request_id": "PM-ROUTINE-001",
                    "event_type": event_type,
                    "occurred_at_utc": day + at,
                }
                for number, (event_type, at) in enumerate(entries, 1)
            ]
            if events[-1]["event_type"] == tower.CLOSED_WITHOUT_COMPLETION:
                events[-1]["reason_category"] = "withdrawn"
            ledger = {"schema": schema, "as_of_utc": day + read_at, "events": events}
            self.assertEqual(tower.ledger_schema_for(events), schema)
            return tower.build_outcome_control_tower(
                [{**request, "id": "PM-ROUTINE-001"}], ledger, config
            )

        withdrawn = (
            ("submitted", "08:05:00Z"),
            ("acknowledged", "09:10:00Z"),
            ("assigned", "09:20:00Z"),
            ("work_started", "09:20:00Z"),
            (tower.CLOSED_WITHOUT_COMPLETION, "08:00:00-05:00"),
        )
        with self.assertRaises(ValueError) as refusal:
            read(tower.LEDGER_SCHEMA_V2, "10:20:00Z", *withdrawn)
        self.assertEqual(str(refusal.exception), quoted)
        [row] = read(tower.LEDGER_SCHEMA_V2, "09:00:00-05:00", *withdrawn)["requests"]
        self.assertEqual(
            (row["state"], row["closed_without_completion_reason"]),
            (tower.CLOSED_WITHOUT_COMPLETION, "withdrawn"),
        )
        # What remains for v1, as the item under "What stays out" says it: the start of
        # the review stamped the same way, in a ledger read at 10:10:00Z.
        with self.assertRaises(ValueError) as refusal:
            read(
                tower.LEDGER_SCHEMA,
                "10:10:00Z",
                *withdrawn[:2],
                ("assigned", "08:00:00-05:00"),
                ("work_started", "08:00:00-05:00"),
            )
        self.assertEqual(str(refusal.exception), "event PM-ROUTINE-001-03 occurs after as_of_utc")
        # The times the records name, by the two comparisons. The read time is one hour
        # after the latest entry, in the offset of that entry and with `Z` for +00:00.
        def read_at(latest: str) -> str:
            moment = datetime.fromisoformat((day + latest).replace("Z", "+00:00"))
            written = (moment + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
            return written.removeprefix(day)

        def as_time(at: str) -> datetime:
            return datetime.fromisoformat((day + at).replace("Z", "+00:00"))

        for times, as_text, as_times in (
            (("09:20:00Z", "08:00:00-05:00"), "10:20:00Z", "09:00:00-05:00"),
            (("09:20:00Z", "09:20:00.500000Z"), "10:20:00Z", "10:20:00.500000Z"),
            (("09:10:00Z", "08:00:00-05:00"), "10:10:00Z", "09:00:00-05:00"),
        ):
            with self.subTest(times):
                self.assertEqual(read_at(max(times)), as_text)
                self.assertEqual(read_at(max(times, key=as_time)), as_times)
        for said in (READ_AT_ENTRY, " ".join(LEDGER_NOTE_READ_AT)):
            with self.subTest(said[:40]):
                self.assertIn("`08:00:00-05:00`, which is 13:00 in UTC", said)
                self.assertIn("`09:00:00-05:00`, which is 14:00 in UTC", said)
                self.assertIn("is read at `10:20:00.500000Z` and was read at `10:20:00Z`", said)
        self.assertEqual(as_time("08:00:00-05:00"), as_time("13:00:00Z"))
        self.assertEqual(as_time("09:00:00-05:00"), as_time("14:00:00Z"))
        self.assertIn("the ledger is read at `10:10:00Z`", " ".join(LEDGER_STAYS_OUT_READ_AT))

    def test_the_changelog_says_which_tests_held_less_than_the_record(self) -> None:
        # The entry is held in full and stands on top of the entry of the same day, which
        # was the first one under Fixed until then. It names the entry on the second
        # format by its opening words.
        fixed = _fixed_entries("- ")
        self.assertEqual(fixed.count(TWO_TESTS_ENTRY), 1)
        self.assertLess(fixed.index(TWO_TESTS_ENTRY), fixed.index(STAMPED_EARLY_ENTRY))
        self.assertEqual(TWO_TESTS_ENTRY.count(f'and the entry "{LEDGER_ENTRY_NAME}" say'), 1)
        # What it says of the record is what the record says.
        self.assertIn("`make check-generated` compares it.", LEDGER_FORMAT_PROSE[-1])
        [rule] = [s for s in LEDGER_DECISION if s.startswith("**A writer writes v1 whenever ")]
        self.assertIn("v1 whenever none of them is `closed_without_completion`", rule)
        # The two test files it names hold the two tests.
        for path, test in (
            (
                "tests/test_service_event_ledger_v2.py",
                "def test_the_check_of_the_generated_examples_compares_the_v2_example(",
            ),
            (
                "supervised-agent/tests/test_pilot_closed_without_completion.py",
                "def test_the_rooms_ledger_of_one_matter_is_v1_unless_the_matter_was_closed_so(",
            ),
        ):
            with self.subTest(path):
                self.assertIn(f"`{path}` now ", TWO_TESTS_ENTRY)
                self.assertEqual((ROOT / path).read_text(encoding="utf-8").count(test), 1)

    def test_the_other_records_name_both_formats(self) -> None:
        # contracts/README.md: the paragraph on the pilot, sentence for sentence.
        readme = (ROOT / "contracts" / "README.md").read_text(encoding="utf-8")
        [paragraph] = [
            line
            for line in readme.splitlines()
            if line.startswith("The pilot workflow in `supervised-agent/src/pilot` consumes")
        ]
        self.assertTrue(paragraph.endswith(" " + " ".join(CONTRACTS_README_LEDGER)))
        # No schema file describes a ledger format, as the paragraph says.
        self.assertEqual(
            sorted(path.name for path in (ROOT / "contracts").iterdir()),
            [
                "README.md",
                "digest-test-vector.v1.json",
                "legal-function-policy.v1.schema.json",
                "legal-request.v1.schema.json",
                "legal-workflow-controls.v1.schema.json",
            ],
        )
        # docs/MODULES.md: the paragraph on the two formats, the examples and the data.
        modules = (ROOT / "docs" / "MODULES.md").read_text(encoding="utf-8")
        self.assertEqual(_flat(modules).count(" ".join(MODULES_LEDGER_FORMATS)), 1)
        self.assertIn(
            f"- [`{V2_EXAMPLE}.md`](../{V2_EXAMPLE}.md) / [`.json`](../{V2_EXAMPLE}.json) / "
            f"[`.html`](../{V2_EXAMPLE}.html)\n",
            modules,
        )
        self.assertIn(
            "    service_events_v2.json the same lifecycle in the second ledger format, with three\n"
            "                           requests closed without completion\n",
            modules,
        )
        # docs/CLI.md: the command reads either format.
        cli = (ROOT / "docs" / "CLI.md").read_text(encoding="utf-8")
        self.assertIn(
            "| `control-tower` | Business-time SLAs, waiting time and value from a service-event "
            "ledger, in either of its two formats ([ADR "
            "0015](adr/0015-ledger-closed-without-completion.md)) |",
            cli,
        )
        # The files the records name exist, and the verification manifest lists the example.
        for suffix in ("md", "json", "html"):
            with self.subTest(suffix):
                self.assertTrue((ROOT / f"{V2_EXAMPLE}.{suffix}").is_file())
        manifest = json.loads(
            (ROOT / "docs" / "verification-manifest.json").read_text(encoding="utf-8")
        )
        self.assertIn(
            {
                "path": f"{V2_EXAMPLE}.md",
                "label": "Outcome control tower over the second ledger format, with requests "
                "closed without completion",
            },
            manifest["verification_artifacts"],
        )
        # docs/INPUT_FORMAT.md describes the request inputs and no ledger, as ADR 0015 says.
        input_format = (ROOT / "docs" / "INPUT_FORMAT.md").read_text(encoding="utf-8")
        self.assertNotIn("ledger", input_format.lower())
        self.assertNotIn("service-event", input_format)


# Owner decision 9 of the adaptation plan, PyPI publication (decided on 2026-11-18): how it
# opens, its six conditions by their opening words, the first of them as corrected on
# 2026-12-14, and the note of that day in full. Release 0.4.0 was prepared as a GitHub
# release and is not that publication, so the first condition could no longer name 0.3.0.
PYPI_DECISION = (
    "**PyPI publication.** **Decided on 2026-11-18: publish later, and only the owner "
    "publishes.**"
)
PYPI_FIRST_CONDITION = (
    "- A release pull request raises `__version__` above the latest released version, moves "
    "the changelog's Unreleased section under the new version, and updates `CITATION.cff`."
)
PYPI_CONDITIONS = (
    PYPI_FIRST_CONDITION,
    "- In the same pull request, the README works as the PyPI page: install by name, absolute "
    "links and an absolute image. The by-name test and the git-only wording are removed.",
    "- On PyPI, a trusted publisher for `legal-function-os` names this repository, "
    "`release.yml` and the environment `pypi`.",
    "- The GitHub environment `pypi` requires the owner's approval.",
    "- The repository variable `PYPI_PUBLISH` is `true`.",
    "- The owner publishes a GitHub release tagged `v<version>`. A manual run of the workflow "
    "skips the tag check, so it is not used.",
)
THE_FIRST_CONDITION_AS_IT_WAS = '"raises `__version__` above 0.3.0"'
RELEASE_0_4_0_NOTE = (
    "Note (2026-12-14): release 0.4.0 was prepared as a GitHub release, and it is not the "
    "PyPI publication.",
    "The owner asked for it on 2026-12-01, in the answer to the list of next steps, and the "
    "owner's delegate decided its form on 2026-12-14.",
    "The decision of 2026-11-18 stands: the package is not on PyPI, the owner publishes it "
    "later, and `release.yml` uploads nothing unless the repository variable `PYPI_PUBLISH` "
    "is `true`.",
    'The first condition said that a release pull request "raises `__version__` above '
    '0.3.0".',
    "Release 0.4.0 does that and is not the release that is published to PyPI, so the "
    "condition is corrected in place: it now names the release pull request that raises "
    "`__version__` above the latest released version.",
    "The README change and the removal of `tests/test_install_docs.py` belong to that later "
    "release pull request, which precedes the publication.",
    'Release 0.4.0 keeps both: the README still says "not on PyPI yet", and the test stays '
    "and now also reads the release notes under `docs/releases/`.",
)


RELEASE_0_5_1_NOTE = (
    "Note (2026-12-28): the owner asked for the publication on PyPI on this day, after "
    "release 0.5.0 had been published on GitHub.",
    "Release 0.5.1 is the release for it.",
    "Its pull request meets the first two conditions: the README works as the PyPI page, "
    "and `tests/test_install_docs.py` and the git-only wording are removed.",
    "The last four conditions still have to be met before the upload.",
)


# What the review of 2026-12-24 corrected in ADR 0016, by the decision it stands in.
DIGEST_DECISION_2 = (
    "The Markdown of `policy show` and `validate --coverage` prints a text of the policy that "
    "would not read as itself, because of white space or an invisible character, in quotation "
    "marks with that character as an escape, so nobody signs off a name the rules do not match.",
    "What a Markdown renderer would take for markup in a text of the policy is escaped with a "
    "backslash, so the text reads as itself on the rendered page too.",
    "The one exception is `routing.by_type`: every key there is a request type, also one that "
    "starts with `x_` or `_`, and part of the digest.",
    "A request type with such a character stays valid, and a note on standard error names it.",
)
DIGEST_DECISION_3 = (
    "A test compares the decisions for more than 20,000 requests under three policies with a "
    "recorded digest and fails when they change under the same number.",
    "The status of a shared-space entry, `blocked` for a P1 blocker or a missed service level "
    "and `in_review` otherwise, is not part of `decide()`; a change of that rule needs a new "
    "`RULES_VERSION` as well.",
)
DIGEST_DECISION_4 = (
    "Requests with one decision digest get one decision, its wording included: the reasons "
    "name a missing urgency as `standard`, and the decision gives a missing type as `unknown`.",
    "A test records which fields `decide()` reads, for requests without a type too, so a tenth "
    "one cannot be read without joining the digest.",
)
DIGEST_DECISION_6 = (
    "| `null` | No approval, or one without a name or a note of 20 visible characters | `null` | "
    "withheld |",
    "An approval is documented when its name has at least one visible character and its note at "
    "least 20 visible characters, a run of white space counted as one.",
    "Not visible are the format characters, the control characters and the other characters "
    "nobody reads, a fixed list in `src/legal_function_os/visible_text.py` that holds the "
    "characters by which the pilot counts its reasons ([ADR 0010](0010-triage-verbs.md)); a test "
    "compares the two.",
    "An approval that is not documented, or whose request is not in the log, is used for "
    "nothing, and the command that reads the file names it on standard error.",
    'A `share_digest` that is left out, `null` or `""` counts as no digest recorded.',
    "Anything else that is not 64 lower-case hex digits is refused before anything is written, "
    "with exit status 2.",
    "| `stale` | Another digest is recorded | approval does not match the current digest: the "
    "request, the policy or the rules differ from what was approved | withheld |",
    "| `unverifiable` | No digest is recorded | approval records no digest; approve again "
    "against the current digest | withheld |",
    "The digest covers the policy, so `triage` and the command that reads the approvals need "
    "the same `--policy`.",
    "A digest taken under another policy or for another request is `stale` as well, although "
    "nothing changed: the code sees that two digests differ, not why.",
)
DIGEST_BINDING_SHOWS = (
    "The binding shows that the request, the policy or the rules differ from what the approval "
    "recorded.",
    "It does not show which of them differs, when it changed or who recorded the approval.",
)
# docs/CLI.md on the same decision.
SHARE_APPROVALS_IN_THE_CLI = (
    "`approved_by` names the person who approved, with at least one visible character, and "
    "`note` has at least 20 visible characters.",
    'One that is left out, `null` or `""` counts as no digest recorded; anything else that is '
    "not 64 lower-case hex digits is refused with exit status 2 before a file is written.",
    "`board-pack --approvals PATH` counts the documented approvals of requests in the log: "
    "released, not matching the current digest and without a digest.",
    'one line each: "no such request in the log" for an id that is not in the log, and "it '
    'needs a name and a note of at least 20 visible characters" for one that is not documented.',
)
DIGEST_SURROGATES = (
    "A request with an unpaired surrogate in a text of a field the format names is now an error "
    "in `validate`, in `dependencies` at any depth, with the place.",
)
# The two entries that were added when release 0.5.0 was prepared: changes since v0.4.0 that a
# user meets and no entry named.
INIT_ENTRY = (
    "- `legal-function-os init` asks again when an answer names a request type with a character "
    "above U+FFFF or a service level above 9007199254740991. v0.4.0 wrote both into the policy "
    "file."
)
SHARE_DIGEST_REFUSAL = (
    "error: approvals approvals.json: REQ-1001: share_digest: expected 64 lower-case hex digits, "
    "as 'legal-function-os triage' prints them"
)
SHARE_DIGEST_MISSING = (
    "note: REQ-1001 is withheld: approval records no digest; approve again against the current "
    "digest\n"
)
SHARE_DIGEST_ENTRY = (
    "- A `share_digest` in the `--approvals` file that is not 64 lower-case hex digits, such as a "
    "shortened one, is refused with exit status 2 before anything is written: "
    f"`{SHARE_DIGEST_REFUSAL}`. One that is left out, `null` or empty counts as no digest "
    "recorded. v0.4.0 did not read this key."
)
# The entries of #87, which stand on top of Added in this order: how each begins, and a sentence
# of it. All but the last name what `make demo` writes, which scripts/check_generated.py compares.
ENTRIES_OF_87 = (
    (
        "- Audit trail ([docs/AUDIT_TRAIL.md](docs/AUDIT_TRAIL.md)). ",
        "`make demo` writes `examples/audit-trail.jsonl`.",
    ),
    (
        "- `legal-function-os request-import` turns an export of a form or ticketing tool ",
        "`make demo` writes `examples/imported-requests.csv` and its review, "
        "`examples/import-review.md` and `.json`.",
    ),
    (
        "- Agent registry ([docs/AGENT_REGISTRY.md](docs/AGENT_REGISTRY.md)). ",
        "`make demo` writes `examples/agent-registry.md` and `.json`, and "
        "`examples/agent-actions.jsonl`.",
    ),
    (
        "- Board pack: `board-pack --events PATH --config PATH` adds throughput ",
        "`make demo` writes a pack with the section to `examples/board-pack-with-outcomes/`.",
    ),
    (
        "- [docs/DPA_OVERLAP.md](docs/DPA_OVERLAP.md) records where the DPA clause review here ",
        "No rule changes, and `tests/test_dpa_overlap.py` holds the note against the playbook.",
    ),
)
# What the reviews of the prepared release 0.5.0 corrected: a sentence for each limit a user
# meets, by the place that says it. tests/test_audit_trail.py, tests/test_request_import.py,
# tests/test_agent_registry.py and tests/test_digests.py hold the behaviour.
RELEASE_0_5_0_LIMITS = (
    (
        "docs/releases/v0.5.0.md",
        "Run `legal-function-os triage` with the `--input` and the `--policy` of the command that "
        "reads the approvals; without `--input` it prints the digests of the bundled sample requests.",
    ),
    (
        "docs/CLI.md",
        "Run `triage` with the same `--input` and `--policy` as the command that reads the approvals, "
        "because the digest covers the request and the whole policy, even its description.",
    ),
    (
        "docs/releases/v0.5.0.md",
        "It covers the decision, the deadline, the open question to the business, the whole policy "
        "and the version of the rules.",
    ),
    ("CHANGELOG.md", "any change to a value of the policy, even its description, ends every share approval."),
    (
        "docs/releases/v0.5.0.md",
        "without it, a changed record passes once the hashes from there to the end are recomputed, "
        "and for the last record that is one hash",
    ),
    (
        "CHANGELOG.md",
        "Where the hashes from the changed record to the end were recomputed, which for the last "
        "record is one hash, it finds the change only with `--head`,",
    ),
    (
        "docs/AUDIT_TRAIL.md",
        "Whoever can edit the file can recompute the hashes from the changed record to the end, and "
        "without `--head` such a log verifies. For the last record that is one hash.",
    ),
    (
        "docs/releases/v0.5.0.md",
        "The flag for a missed service level, `sla_breached`, is neither copied nor marked, so add it "
        "by hand",
    ),
    ("CHANGELOG.md", "is set by legal: it is neither copied nor marked, so add it by hand."),
    ("docs/INPUT_FORMAT.md", "`sla_breached` is set by legal. It is copied from no column and never marked,"),
    ("docs/releases/v0.5.0.md", "Neither a digest nor a log shows who approved:"),
    ("CHANGELOG.md", "It is no record that a person approved."),
    (
        "docs/AGENT_REGISTRY.md",
        "A change to the description, the counterparty, the facts or the deadline does not end the "
        "approval.",
    ),
)
# What a request type above U+FFFF meets, by the place that says it.
TYPES_ABOVE_FFFF = {
    "CHANGELOG.md": "a request type with a character above U+FFFF as a key of `routing.by_type`, or "
    "a service level above 9007199254740991. Such a request type in `risk.elevated_types` is "
    "accepted.",
    "docs/CUSTOMIZE.md": "no request type with a character above U+FFFF (an emoji, for example) as "
    "a key of `routing.by_type` and no whole number beyond 9007199254740991. Such a request type "
    "in `risk.elevated_types` is accepted.",
}
PYTHON_CALLERS = (
    "For Python callers, `Decision` gains the required field `decision_digest`, and `BoardPack` "
    "gains `policy`, `policy_digest`, `share_approvals` and `value_report`, so code that builds "
    "one of them itself ends in a `TypeError` until it gives them; `decide()` and "
    "`build_board_pack()` fill them."
)
# The entries of the same day on files a command cannot read and outputs it cannot write.
FILE_ENTRIES = (
    "One that could not be opened, was not UTF-8 text or was not valid JSON stopped it with exit "
    "status 2 after the board pack had been written; those messages are the same.",
    "Each of them is now refused with exit status 2 and a message that names the file, before "
    "anything is written, for example `error: requests.json: nested too deeply to read` or "
    "`error: policy.json: has a whole number with too many digits to read`.",
    "How deep Python can read depends on its version, so the limit is fixed at 500 levels; a "
    "file nested deeper was read under some versions.",
    "The all-in-one command also creates the folder of `--agent-runs-output`, "
    "`--shared-space-output` and `--dpa-output`, as it did for `--workspace-output`.",
)
DIGEST_NOTE_OPENING = (
    "Note (2026-12-24): what the review of pull request #77 corrected.",
    "An independent review of that day led to these corrections, and the owner's delegate "
    "decided them.",
    "No release holds this record's change yet, so the sentences above are corrected in place.",
    "**Rules version 1 is what the first release with it will hold.**",
)


class DigestRecordTest(unittest.TestCase):
    """ADR 0016 after the review of 2026-12-24, and the records that say the same.

    tests/test_digests.py and tests/test_shared_space.py pin the behaviour.
    """

    def setUp(self) -> None:
        self.text = (ROOT / "docs" / "adr" / DIGEST_RECORD).read_text(encoding="utf-8")

    def test_the_corrected_decisions_are_held(self) -> None:
        items = _numbered_items(_section(self.text, "Decision"))
        items["consequences"] = _flat(_section(self.text, "Consequences"))
        for place, sentences in (
            ("2", DIGEST_DECISION_2),
            ("3", DIGEST_DECISION_3),
            ("4", DIGEST_DECISION_4),
            ("6", DIGEST_DECISION_6),
            ("consequences", DIGEST_BINDING_SHOWS),
            ("consequences", DIGEST_SURROGATES),
        ):
            for sentence in sentences:
                with self.subTest(sentence):
                    self.assertEqual(items[place].count(sentence), 1)

    def test_every_sentence_on_your_own_keys_names_the_exception(self) -> None:
        # In routing.by_type a key that starts with x_ or _ is a request type.
        for name, sentence in (
            (
                "CHANGELOG.md",
                "The exception is `routing.by_type`: every key there is a request type and part of "
                "the digest.",
            ),
            ("docs/CLI.md", "in `routing.by_type` every key is a request type and is covered"),
            (
                "docs/CUSTOMIZE.md",
                "The exception is `routing.by_type`: every key there is a request type, also one "
                "that starts with `x_` or `_`, so a note there would become a route and change the "
                "digest.",
            ),
            (
                "src/legal_function_os/policy.py",
                "The one exception is ``routing.by_type``, where every key is a request type.",
            ),
            (
                "src/legal_function_os/decision_table.py",
                "``routing.by_type`` is the exception: every key there is a request type.",
            ),
        ):
            with self.subTest(name):
                text = (ROOT / name).read_text(encoding="utf-8")
                if name == "CHANGELOG.md":
                    text = _changelog_section("0.5.0")
                self.assertEqual(_flat(text).count(sentence), 1)

    def test_the_reference_says_what_counts_as_a_share_approval(self) -> None:
        reference = (ROOT / "docs" / "CLI.md").read_text(encoding="utf-8")
        said = _flat(reference.split("### Share approvals", 1)[1].split("\n### ", 1)[0])
        for sentence in SHARE_APPROVALS_IN_THE_CLI:
            with self.subTest(sentence):
                self.assertEqual(said.count(sentence), 1)
        # The table of the commands says the same in short.
        self.assertIn(
            "`--approvals PATH` (counts the documented [share approvals](#share-approvals) of "
            "requests in the log)",
            reference,
        )

    def test_the_records_name_the_limits_the_readers_have(self) -> None:
        # tests/test_files.py pins the messages and the exit status.
        release = _flat(_changelog_section("0.5.0"))
        for sentence in FILE_ENTRIES:
            with self.subTest(sentence):
                self.assertEqual(release.count(sentence), 1)
        source = (ROOT / "src" / "legal_function_os" / "bundled.py").read_text(encoding="utf-8")
        self.assertIn("\nMAX_DIGITS = 4300\nMAX_NESTING = 500\n", source)
        input_format = _flat((ROOT / "docs" / "INPUT_FORMAT.md").read_text(encoding="utf-8"))
        self.assertIn(
            "A JSON file nested more than 500 levels deep, or with a whole number of more than "
            "4,300 digits, is not read at all",
            input_format,
        )

    def test_the_two_entries_added_with_the_release_say_what_the_commands_do(self) -> None:
        release = _changelog_section("0.5.0")
        changed = release.split("### Changed", 1)[1].split("\n### ", 1)[0].splitlines()
        for entry in (INIT_ENTRY, SHARE_DIGEST_ENTRY):
            self.assertEqual(changed.count(entry), 1, entry[:60])
        # init asks the question again, and the answer it took is not in the policy.
        bundled = default_policy()
        for refused, reason in (
            ("\U0001f600=Privacy", "above U+FFFF"),
            ("9007199254740992, 1", "9007199254740991"),
        ):
            answers = iter([""] * (6 if "=" in refused else 9) + [refused] + [""] * 8)
            said: list[str] = []
            with self.subTest(refused):
                policy = run_interview(lambda _prompt, a=answers: next(a), said.append)
                self.assertEqual(sum(reason in line for line in said), 1, said)
                self.assertEqual((policy.routing, policy.sla), (bundled.routing, bundled.sla))
        # A shortened digest stops the command, and one that is not given does not.
        with tempfile.TemporaryDirectory() as folder:
            approvals, space = Path(folder) / "approvals.json", Path(folder) / "space.json"
            refusal = SHARE_DIGEST_REFUSAL.replace("approvals.json", str(approvals))
            arguments = ["--quiet", "--approvals", str(approvals), "--shared-space-output", str(space)]
            for digest, expected in (
                ("3cc38d159f67", (2, "", f"{refusal}\n")),
                (None, (0, "", SHARE_DIGEST_MISSING)),
                ("", (0, "", SHARE_DIGEST_MISSING)),
            ):
                approval = {"approved_by": "Kim Example", "note": "x" * 20, "share_digest": digest}
                approvals.write_text(json.dumps({"REQ-1001": approval}), encoding="utf-8")
                with self.subTest(digest=digest):
                    self.assertEqual(_all_in_one(arguments), expected)
                    self.assertEqual(space.exists(), expected[0] == 0)

    def test_the_texts_of_the_release_name_the_limits_a_user_meets(self) -> None:
        for name, sentence in RELEASE_0_5_0_LIMITS:
            text = (ROOT / name).read_text(encoding="utf-8")
            text = _changelog_section("0.5.0") if name == "CHANGELOG.md" else text
            with self.subTest(name, sentence=sentence):
                self.assertEqual(_flat(text).count(sentence), 1)

    def test_the_entries_of_87_stand_on_top_of_added(self) -> None:
        added = _changelog_section("0.5.0").split("### Added", 1)[1].split("\n### ", 1)[0]
        entries = added.strip().splitlines()
        for entry, (opening, sentence) in zip(entries, ENTRIES_OF_87, strict=False):
            with self.subTest(opening):
                self.assertTrue(entry.startswith(opening), entry[:80])
                self.assertEqual(entry.count(sentence), 1)
        self.assertGreater(len(entries), len(ENTRIES_OF_87))

    def test_a_type_above_ffff_is_refused_in_the_routing_table_only(self) -> None:
        for name, sentence in TYPES_ABOVE_FFFF.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            text = _changelog_section("0.5.0") if name == "CHANGELOG.md" else text
            with self.subTest(name):
                self.assertEqual(_flat(text).count(sentence), 1)
        policy = json.loads(bundled_path("default_policy.json").read_text(encoding="utf-8"))
        policy["risk"]["elevated_types"].append("\U0001f600")
        self.assertIn("\U0001f600", parse_policy(policy).elevated_types)
        policy["routing"]["by_type"]["\U0001f600"] = "Privacy"
        with self.assertRaisesRegex(PolicyError, "routing.by_type.*above U\\+FFFF"):
            parse_policy(policy)

    def test_the_changelog_names_the_new_required_fields(self) -> None:
        self.assertEqual(_changelog_section("0.5.0").count(PYTHON_CALLERS), 1)
        for exported, names in (
            (Decision, {"decision_digest"}),
            (BoardPack, {"policy", "policy_digest", "share_approvals", "value_report"}),
        ):
            required = {
                field.name
                for field in dataclasses.fields(exported)
                if field.default is dataclasses.MISSING
            }
            self.assertLessEqual(names, required, exported.__name__)

    def test_the_one_note_ends_the_record(self) -> None:
        self.assertEqual(re.findall(r"^Note \((.+?)\):", self.text, re.M), ["2026-12-24"])
        note = self.text[self.text.index("\nNote (2026-12-24):") :]
        self.assertNotIn("\n## ", note)
        self.assertTrue(_prose(note).startswith(" ".join(DIGEST_NOTE_OPENING)))
        self.assertEqual(re.findall("[\u2013\u2014]", self.text), [])

    def test_no_record_says_that_a_mismatch_is_a_change(self) -> None:
        # The code sees that two digests differ. Only the note of the review quotes the words
        # it replaced.
        overview = _flat((ROOT / "docs" / "OVERVIEW.md").read_text(encoding="utf-8"))
        self.assertEqual(
            overview.count(
                "The digests show that a policy, a request or the rules differ from what was "
                "approved, not which value differs or when it changed."
            ),
            1,
        )
        names = ["CHANGELOG.md", "CONTRIBUTING.md", "contracts/README.md"]
        names += [str(path.relative_to(ROOT)) for path in sorted((ROOT / "docs").glob("*.md"))]
        names += [str(path.relative_to(ROOT)) for path in sorted((ROOT / "src").rglob("*.py"))]
        texts = {name: (ROOT / name).read_text(encoding="utf-8") for name in names}
        texts[DIGEST_RECORD] = self.text.split("\nNote (2026-12-24):", 1)[0]
        for name, text in texts.items():
            for words in ("covers an earlier version", "covering an earlier version", "predates digest"):
                with self.subTest(name, words=words):
                    self.assertNotIn(words, _flat(text))

    def test_the_rule_steps_name_the_status_rule(self) -> None:
        contributing = _flat((ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"))
        self.assertEqual(
            contributing.count(
                "The status of an entry in the shared space, `blocked` or `in_review`, is set in "
                "`shared_space.py` and not by `decide()`; a change of that rule needs a new "
                "`RULES_VERSION` as well."
            ),
            1,
        )


class PyPiDecisionTest(unittest.TestCase):
    """Decision 9 stays true once a release exists that is not the PyPI publication."""

    def _decision(self) -> tuple[str, str, str]:
        """Decision 9 as it was taken, and the notes of 2026-12-14 and 2026-12-28 below it."""

        plan = (RESEARCH / "adaptation-plan.md").read_text(encoding="utf-8")
        items = _numbered_items(_section(plan, "Needs owner decision"))
        self.assertEqual(list(items), [str(number) for number in range(1, 14)])
        self.assertEqual(items["9"].count(" Note (2026-12-14): "), 1)
        decided, note = items["9"].split(" Note (2026-12-14): ", 1)
        self.assertEqual(note.count(" Note (2026-12-28): "), 1)
        note, later = note.split(" Note (2026-12-28): ", 1)
        return decided, "Note (2026-12-14): " + note, "Note (2026-12-28): " + later

    def test_the_first_condition_names_the_release_that_is_published_to_pypi(self) -> None:
        decided, note, _ = self._decision()
        self.assertTrue(decided.startswith(PYPI_DECISION), decided[:90])
        # The six conditions stand in their order and end the decision, so "the last four"
        # are the four that only the owner can meet.
        self.assertTrue(
            decided.endswith(
                " The owner publishes when all of these hold: "
                + " ".join(PYPI_CONDITIONS)
                + " The last four steps are the owner's alone."
            ),
            decided[-400:],
        )
        # What the first condition said is quoted once, in the note, as what stood there.
        self.assertNotIn("0.3.0", decided)
        self.assertEqual(note.count(THE_FIRST_CONDITION_AS_IT_WAS), 1)

    def test_the_note_says_what_release_0_4_0_is_and_what_it_leaves(self) -> None:
        _, note, _ = self._decision()
        self.assertEqual(note, " ".join(RELEASE_0_4_0_NOTE))
        self.assertIn("The owner asked for it on 2026-12-01,", RELEASE_0_4_0_NOTE[1])
        # What the note says holds in the files it names. The release exists in the
        # changelog and has its notes, and the workflow uploads only where the repository variable switches it on.
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertEqual(len(re.findall(r"^## \[0\.4\.0\] - ", changelog, re.M)), 1)
        self.assertTrue((ROOT / "docs" / "releases" / "v0.4.0.md").is_file())
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        self.assertIn("\n  build:\n    if: vars.PYPI_PUBLISH == 'true'\n", workflow)
        self.assertIn("\n  publish:\n    needs: build\n", workflow)

    def test_the_note_says_what_release_0_5_1_is(self) -> None:
        _, _, note = self._decision()
        self.assertEqual(note, " ".join(RELEASE_0_5_1_NOTE))
        self.assertTrue((ROOT / "docs" / "releases" / "v0.5.1.md").is_file())
        self.assertFalse((ROOT / "tests" / "test_install_docs.py").exists())
        self.assertNotIn("not on PyPI", (ROOT / "README.md").read_text(encoding="utf-8"))


# The two changelog entries of 2026-12-14 on changes since v0.3.0 that only the release
# notes named, in full. The section "Compatibility" of the notes states two changes a user
# of v0.3.0 meets that no entry recorded. The owner's delegate decided that day that the
# section of release 0.4.0 gets an entry for each such change and that no entry that stood
# there changes: the two were added below the entry that was the last one under Changed.
LAST_CHANGED_ENTRY_UNTIL_THEN = (
    "- `supervised-agent/docs/demo.png` is now a rendering of real CLI output instead of a "
    "mock image."
)
ADDED_WHEN_THE_RELEASE_WAS_PREPARED = (
    "This entry was added on 2026-12-14, when release 0.4.0 was prepared, because the "
    "[release notes](docs/releases/v0.4.0.md) name the change and no entry recorded it; the "
    "change itself was made on "
)
# The command line of v0.3.0 that the first entry gives, and what the command says now.
DPA_INPUT_COMMAND = (
    "legal-function-os --input sample_requests.json --dpa-input dpa_documents.json --out DIR "
    "--quiet"
)
DPA_INPUT_REFUSAL = (
    "error: --dpa-input requires --dpa-output PATH (the review is written as JSON); or run "
    "'legal-function-os dpa-review --input PATH' to print it"
)
README_COMMAND_ENTRY_NAME = "The README's DPA command printed no DPA rows"
DPA_INPUT_ENTRY = (
    "- DPA review: `--dpa-input` without `--dpa-output` stops the run with exit status 2, and "
    "nothing is written. "
    f"Under v0.3.0 `{DPA_INPUT_COMMAND}`, given the two bundled files of those names, ended "
    "with exit status 0: it ignored the DPA input and wrote the board pack into `DIR`. "
    f'The same command now writes no file and says "{DPA_INPUT_REFUSAL}". '
    "With `--dpa-output PATH` added it ends with exit status 0 and writes the board pack and "
    "the review. "
    f"{ADDED_WHEN_THE_RELEASE_WAS_PREPARED}2026-10-16 (#17), with the correction of the "
    f'README\'s command (the entry "{README_COMMAND_ENTRY_NAME}"). '
    "`docs/CLI.md` says of the two flags that each needs the other. "
    "`tests/test_cli_new_outputs.py` holds the exit status and `tests/test_cli_subcommands.py` "
    "the hint, and `tests/test_research_docs.py` runs the command against this entry."
)
# The command line of v0.3.0 that the second entry gives, the name of the format the
# command writes now, the keys the format had under its first name, and the keys it gained.
# The tag is not read here: what v0.3.0 wrote was reproduced when the entry was written.
CHANGE_SET_COMMAND = (
    "python -m src.cli --input examples/matters/saas_msa_deviation.json "
    "--collaboration-output-dir DIR"
)
CHANGE_SET_FORMAT = "document.change-set.v2"
CHANGE_SET_V1_KEYS = (
    "schema",
    "source_digest",
    "playbook_version",
    "changes",
    "sourcePreserved",
    "exportAllowed",
)
CHANGE_SET_NEW_KEYS = ("assessment_id", "playbook_id", "coverageProblems", "allChangesDecided")
PILOT_WORKFLOW_ENTRY_NAME = "The supervised agent's pilot workflow and reviewer evidence track"
CHANGE_SET_ENTRY = (
    "- Supervised agent: the change set that `--collaboration-output-dir` writes is "
    f"`{CHANGE_SET_FORMAT}`, and it has no `exportAllowed` key. "
    f"Under v0.3.0 `{CHANGE_SET_COMMAND}`, run in `supervised-agent/`, wrote "
    "`DIR/document-change-set.json` with the schema `document.change-set.v1`, the key "
    "`exportAllowed` and two proposed changes with one and the same wording. "
    f"The same command now writes the schema `{CHANGE_SET_FORMAT}` without `exportAllowed`, "
    "with the new keys `assessment_id`, `playbook_id`, `coverageProblems` and "
    "`allChangesDecided`, and with no proposed change: without `--collaboration-source-docx` "
    "there is no document to locate a change in. "
    f"{ADDED_WHEN_THE_RELEASE_WAS_PREPARED}2026-10-07 (#13, the entry "
    f'"{PILOT_WORKFLOW_ENTRY_NAME}"). '
    "`supervised-agent/docs/API.md` records it in its section on `document.change-set.v2`: "
    "version 2 removes the flag, and whether an export is allowed is answered only by the "
    "export gate, `supervised-agent/src/export_gate.py`, which refuses a reviewed document "
    "while the assessment is not approved. "
    "`supervised-agent/docs/pilot/CAPABILITY_RECORD.md` gives the reason under \"The export "
    'inconsistency": the flag was set once every change was decided, and a reviewed DOCX '
    "could be written while the assessment was still `needs_review`. "
    "`supervised-agent/tests/test_collaboration_workspace.py` holds that refusal, "
    "`supervised-agent/tests/test_cli.py` runs the command against this entry, and "
    "`tests/test_research_docs.py` holds the entry and the format the agent's source defines."
)


def _all_in_one(arguments: Sequence[str]) -> tuple[int, str, str]:
    """The exit status of the command without a subcommand, what it printed and what it said."""

    printed, said = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(said):
        status = cli_main(list(arguments))
    return status, printed.getvalue(), said.getvalue()


def _written_keys(source: str, model: str) -> dict[str, Any]:
    """The keys a model of ``source`` is written with by alias, each with its default.

    A field is written under the alias its ``Field`` gives and under its own name where it
    gives none, in the order of the class. The default is the first argument of ``Field``,
    or None where it has none. The module is parsed, not imported, so the root suite needs
    nothing of the agent's requirements.
    """

    [found] = [
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.ClassDef) and node.name == model
    ]
    keys: dict[str, Any] = {}
    for statement in found.body:
        if not (isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)):
            continue
        key, default, value = statement.target.id, None, statement.value
        if isinstance(value, ast.Call) and ast.unparse(value.func) == "Field":
            for keyword in value.keywords:
                if keyword.arg == "alias":
                    key = ast.literal_eval(keyword.value)
            if value.args:
                default = ast.literal_eval(value.args[0])
        keys[key] = default
    return keys


class CompatibilityEntriesTest(unittest.TestCase):
    """Two changes since v0.3.0 that only the release notes named have an entry each.

    Each entry is held in full and against what it states: the first by running its command
    line, the second by reading the format out of the agent's source, which the root suite
    does not import. supervised-agent/tests/test_cli.py runs the second command line.
    """

    def _changed(self) -> list[str]:
        release = _changelog_section("0.4.0")
        return release.split("### Changed", 1)[1].split("\n### ", 1)[0].strip().splitlines()

    def test_the_two_entries_stand_below_the_entries_that_stood_under_changed(self) -> None:
        entries = self._changed()
        # Both are found by their text. They were not put on top of the subsection as an
        # entry on a new change is: they record changes of October, so they stand below the
        # entry that was the last one until then, the later change first.
        for entry in (DPA_INPUT_ENTRY, CHANGE_SET_ENTRY):
            self.assertEqual(entries.count(entry), 1, entry[:60])
            self.assertEqual(entry.count(ADDED_WHEN_THE_RELEASE_WAS_PREPARED), 1, entry[:60])
        self.assertLess(
            entries.index(LAST_CHANGED_ENTRY_UNTIL_THEN), entries.index(DPA_INPUT_ENTRY)
        )
        self.assertLess(entries.index(DPA_INPUT_ENTRY), entries.index(CHANGE_SET_ENTRY))
        self.assertIn("change itself was made on 2026-10-16 (#17), ", DPA_INPUT_ENTRY)
        self.assertIn("change itself was made on 2026-10-07 (#13, ", CHANGE_SET_ENTRY)
        # The release notes name both changes, as each entry says, in the section on
        # compatibility of the file the entries link.
        notes = (ROOT / "docs" / "releases" / "v0.4.0.md").read_text(encoding="utf-8")
        compatibility = notes.split("\n## Compatibility\n", 1)[1].split("\n## ", 1)[0]
        for named in (
            "except that `--dpa-input` without `--dpa-output` stops with exit status 2.",
            f"The supervised agent's `document.change-set.v1` is `{CHANGE_SET_FORMAT}` now, "
            "without `exportAllowed`.",
        ):
            with self.subTest(named):
                self.assertEqual(compatibility.count(named), 1)
        # Each names one earlier entry of the release by its opening words: the correction
        # of the README under Fixed, and the pilot workflow under Added.
        release = _changelog_section("0.4.0")
        added = release.split("### Added", 1)[1].split("\n### ", 1)[0]
        self.assertEqual(len(_fixed_entries(f"- {README_COMMAND_ENTRY_NAME}; ")), 1)
        self.assertEqual(added.count(f"\n- {PILOT_WORKFLOW_ENTRY_NAME} (#13).\n"), 1)

    def test_the_changelog_says_what_dpa_input_without_dpa_output_does(self) -> None:
        self.assertEqual(self._changed().count(DPA_INPUT_ENTRY), 1)
        # The command line the entry gives is run as it stands, with the two bundled files
        # and a folder that does not exist yet in place of `DIR`.
        program, *words = DPA_INPUT_COMMAND.split()
        self.assertEqual(program, PROG)
        data = ROOT / "src" / "legal_function_os" / "data"
        with tempfile.TemporaryDirectory() as folder:
            placed = {
                "sample_requests.json": str(data / "sample_requests.json"),
                "dpa_documents.json": str(data / "dpa_documents.json"),
                "DIR": str(Path(folder) / "DIR"),
            }
            self.assertEqual([word for word in words if word in placed], list(placed))
            arguments = [placed.get(word, word) for word in words]
            # Exit status 2, the one line the entry quotes, and no file and no folder.
            self.assertEqual(_all_in_one(arguments), (2, "", DPA_INPUT_REFUSAL + "\n"))
            self.assertEqual(os.listdir(folder), [])
            # With the other flag the same command line writes the board pack and the review.
            review = Path(folder) / "dpa-review.json"
            status, printed, _ = _all_in_one([*arguments, "--dpa-output", str(review)])
            self.assertEqual((status, printed), (0, ""))
            self.assertEqual(sorted(os.listdir(folder)), ["DIR", "dpa-review.json"])
            self.assertEqual(
                sorted(os.listdir(placed["DIR"])), ["board-pack.json", "board-pack.md"]
            )
            written = json.loads(review.read_text(encoding="utf-8"))
            self.assertEqual(written["schema"], "legal-function-os.dpa-review.v1")
        # The record the entry names, and the two tests with what each holds.
        reference = (ROOT / "docs" / "CLI.md").read_text(encoding="utf-8")
        self.assertEqual(
            reference.count(
                "| `--dpa-input PATH` with `--dpa-output PATH` | DPA review JSON; each needs "
                "the other |\n"
            ),
            1,
        )
        for path, test, held in (
            (
                "tests/test_cli_new_outputs.py",
                "def test_dpa_input_without_output_is_rejected_instead_of_ignored(",
                "self.assertEqual(code, 2)",
            ),
            (
                "tests/test_cli_subcommands.py",
                "def test_dpa_input_error_points_at_the_subcommand(",
                "self.assertIn('dpa-review --input PATH', stderr)",
            ),
        ):
            with self.subTest(path):
                self.assertIn(f"`{path}` ", DPA_INPUT_ENTRY)
                source = (ROOT / path).read_text(encoding="utf-8")
                self.assertEqual(source.count(test), 1)
                # The test as Python writes it back out, so the quotes are single ones.
                self.assertIn(held, _function(source, test[len("def ") : -1]))

    def test_the_changelog_says_which_format_the_agents_change_set_has(self) -> None:
        self.assertEqual(self._changed().count(CHANGE_SET_ENTRY), 1)
        agent = ROOT / "supervised-agent"
        # The model the agent writes the file from, read out of its source. The keys are
        # those of v0.3.0 without `exportAllowed` and with the four the entry names, and the
        # format has the name the entry gives.
        keys = _written_keys(
            (agent / "src" / "playbook.py").read_text(encoding="utf-8"), "DocumentChangeSet"
        )
        self.assertEqual(keys["schema"], CHANGE_SET_FORMAT)
        self.assertNotIn("exportAllowed", keys)
        self.assertEqual([key for key in CHANGE_SET_V1_KEYS if key not in keys], ["exportAllowed"])
        self.assertEqual(
            [key for key in keys if key not in CHANGE_SET_V1_KEYS], list(CHANGE_SET_NEW_KEYS)
        )
        self.assertEqual(len(keys), len(CHANGE_SET_V1_KEYS) - 1 + len(CHANGE_SET_NEW_KEYS))
        for key in CHANGE_SET_NEW_KEYS:
            with self.subTest(key):
                self.assertEqual(CHANGE_SET_ENTRY.count(f"`{key}`"), 1)
        # One place builds a change set. It gives the format the same name, and without a
        # source document it proposes no change.
        workspace = (agent / "src" / "collaboration_workspace.py").read_text(encoding="utf-8")
        self.assertEqual(workspace.count("DocumentChangeSet("), 1)
        build = _function(workspace, "build_change_set")
        self.assertIn(f"return DocumentChangeSet(schema='{CHANGE_SET_FORMAT}', ", build)
        self.assertIn(
            "changes: list[DocumentChange] = []\n"
            "    problems: list[str] = []\n"
            "    if source_document is None:\n"
            "        source = json.dumps(",
            build,
        )
        # The command line of the entry: the flags exist, the input is the agent's own
        # example, and the file is written by alias under the name the entry gives.
        *program, input_flag, matter, folder_flag, folder = CHANGE_SET_COMMAND.split()
        self.assertEqual(program, ["python", "-m", "src.cli"])
        self.assertEqual(
            (input_flag, folder_flag, folder), ("--input", "--collaboration-output-dir", "DIR")
        )
        command = (agent / "src" / "cli.py").read_text(encoding="utf-8")
        parser, run = _function(command, "build_parser"), _function(command, "run")
        for flag in (input_flag, folder_flag, "--collaboration-source-docx"):
            with self.subTest(flag):
                self.assertEqual(parser.count(f"parser.add_argument('{flag}', "), 1)
        self.assertTrue((agent / matter).is_file(), matter)
        self.assertIn(
            "change_set = build_change_set(assessment, args.collaboration_source_docx)\n", run
        )
        self.assertEqual(
            run.count(
                "(output_dir / 'document-change-set.json').write_text("
                "change_set.model_dump_json(by_alias=True, indent=2) + '\\n', encoding='utf-8')"
            ),
            1,
        )
        # The two records the entry names say what it takes from them.
        guide = (agent / "docs" / "API.md").read_text(encoding="utf-8")
        section = _flat(guide.split(f"\n## `{CHANGE_SET_FORMAT}`\n", 1)[1].split("\n## ", 1)[0])
        for sentence in (
            "`document.change-set.v1` carried an `exportAllowed` flag that became true once "
            "every change was decided. Version 2 removes it.",
            "whether an export is allowed is answered only by `src/export_gate.py`.",
        ):
            with self.subTest(sentence):
                self.assertIn(sentence, section)
        # The gate the guide names lists the approval of the assessment among its checks,
        # and the agent's own test holds that a reviewed document is refused without it.
        gate = (agent / "src" / "export_gate.py").read_text(encoding="utf-8")
        self.assertIn('\n    "assessment_approved",\n', _definition(gate, "_ALL_CHECKS"))
        refusal = _function(
            (agent / "tests" / "test_collaboration_workspace.py").read_text(encoding="utf-8"),
            "test_decided_change_set_cannot_export_while_assessment_is_unapproved",
        )
        self.assertIn(
            "with pytest.raises(ExportBlockedError, match='assessment_approved'):\n"
            "        render_annotated_docx(change_set, source, tmp_path / 'out.docx', "
            "assessment=assessment)\n"
            "    assert not (tmp_path / 'out.docx').exists()\n",
            refusal,
        )
        record = (agent / "docs" / "pilot" / "CAPABILITY_RECORD.md").read_text(encoding="utf-8")
        reason = _flat(
            record.split("\n## The export inconsistency\n", 1)[1].split("\n## ", 1)[0]
        )
        self.assertTrue(
            reason.startswith(
                "Before this work, `decide_change` set `DocumentChangeSet.export_allowed` once "
                "every change was decided, and `render_annotated_docx` checked only that flag. "
                "A reviewed DOCX could therefore be written while the parent assessment was "
                "still `needs_review`."
            ),
            reason[:200],
        )
        # The agent's suite runs the command line and reads this entry.
        tests = (agent / "tests" / "test_cli.py").read_text(encoding="utf-8")
        self.assertEqual(
            tests.count(
                "def test_the_collaboration_bundle_holds_the_change_set_the_changelog_names("
            ),
            1,
        )


if __name__ == "__main__":
    unittest.main()
