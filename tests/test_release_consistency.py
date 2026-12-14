"""The places that name the released version agree, and so do the two that date it.

A release pull request changes these places together (CONTRIBUTING.md, "Releasing"):

- ``__version__`` in ``src/legal_function_os/__init__.py``. It is the one source of the
  version: ``pyproject.toml`` reads it and ``legal-function-os --version`` prints it.
- ``version`` and ``date-released`` in ``CITATION.cff``.
- The heading of the newest release in ``CHANGELOG.md``, ``## [<version>] - <date>``,
  below ``## [Unreleased]``, and the compare links at the foot of that file.
- The placeholder of the version field in ``.github/ISSUE_TEMPLATE/bug_report.yml``.
- The release notes, ``docs/releases/v<version>.md``, whose first line is the title of the
  release: ``# v<version>: <headline>``.

The day of a release stands in two of them: the changelog heading and ``date-released``.
It is the day the release was prepared. The maintainer sets the tag later, so a change of
the day is one edit in each of the two, and this test fails until both name the same day.
The release notes do not name the day, so they need no edit for it.

No test held these places together before, and the changelog records that ``__version__``
said 0.2.0 in the 0.3.0 release. The checks read the files of the checkout only. They ask
git for nothing, so the tags of a clone do not matter.
"""

from __future__ import annotations

import re
import unittest
from collections.abc import Mapping
from datetime import date, timedelta
from pathlib import Path

import legal_function_os

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/sebastianfoerste/legal-function-operating-system"
PACKAGE = "src/legal_function_os/__init__.py"
CITATION = "CITATION.cff"
CHANGELOG = "CHANGELOG.md"
BUG_REPORT = ".github/ISSUE_TEMPLATE/bug_report.yml"
# Every file that names the released version, beside the release notes, whose path names
# it too. The changelog and the citation file also name its day.
VERSION_PLACES = (PACKAGE, CITATION, CHANGELOG, BUG_REPORT)
RELEASE_NOTES = "docs/releases"

VERSION = r"\d+\.\d+\.\d+"
DAY = r"\d{4}-\d{2}-\d{2}"
LINK = re.compile(r"^\[[^\]\n]+\]: \S+$", re.M)


def notes_path(version: str) -> str:
    return f"{RELEASE_NOTES}/v{version}.md"


def release_places(root: Path = ROOT) -> dict[str, str]:
    """The text of every file that names the released version, by its path."""

    places = {path: (root / path).read_text(encoding="utf-8") for path in VERSION_PLACES}
    for notes in sorted((root / RELEASE_NOTES).glob("*.md")):
        places[notes.relative_to(root).as_posix()] = notes.read_text(encoding="utf-8")
    return places


def _one(pattern: str, text: str) -> str | None:
    """What the one line that matches ``pattern`` names, or nothing without exactly one."""

    found = re.findall(pattern, text, re.M)
    return found[0] if len(found) == 1 else None


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _is_a_day(day: str) -> bool:
    # The form is asked first: newer Pythons read more forms than YYYY-MM-DD as a date.
    if not re.fullmatch(DAY, day):
        return False
    try:
        date.fromisoformat(day)
    except ValueError:
        return False
    return True


def expected_links(versions: list[str]) -> list[str]:
    """The link lines at the foot of a changelog with these releases, newest first."""

    lines = [f"[Unreleased]: {REPOSITORY}/compare/v{versions[0]}...HEAD"]
    for version, predecessor in zip(versions, versions[1:], strict=False):
        lines.append(f"[{version}]: {REPOSITORY}/compare/v{predecessor}...v{version}")
    # The first release has no predecessor to compare with.
    lines.append(f"[{versions[-1]}]: {REPOSITORY}/releases/tag/v{versions[-1]}")
    return lines


def headings(text: str) -> tuple[list[tuple[str, str]], list[str]]:
    """The changelog's headings as (name, day), top first, and the ones that are neither."""

    read: list[tuple[str, str]] = []
    unread: list[str] = []
    for line in re.findall(r"^## .*$", text, re.M):
        release = re.fullmatch(rf"## \[({VERSION})\] - (\S+)", line)
        if line == "## [Unreleased]":
            read.append(("Unreleased", ""))
        elif release:
            read.append((release.group(1), release.group(2)))
        else:
            unread.append(line)
    return read, unread


def changelog_findings(text: str) -> tuple[str | None, str | None, list[str]]:
    """The newest release of the changelog, its day, and what is wrong with the headings."""

    read, unread = headings(text)
    found = [
        f"{CHANGELOG}: `{line}` is neither `## [Unreleased]` nor `## [<version>] - <date>`"
        for line in unread
    ]
    names = [name for name, _ in read]
    if names[:1] != ["Unreleased"] or names.count("Unreleased") != 1:
        found.append(f"{CHANGELOG}: `## [Unreleased]` does not stand once, above every release")
    releases = [(name, day) for name, day in read if name != "Unreleased"]
    if not releases:
        return None, None, [*found, f"{CHANGELOG}: no release has a heading"]
    for name, day in releases:
        if not _is_a_day(day):
            found.append(f"{CHANGELOG}: release {name} is dated `{day}`, which is no day")
    for (newer, newer_day), (older, older_day) in zip(releases, releases[1:], strict=False):
        if _number(newer) <= _number(older):
            found.append(f"{CHANGELOG}: release {newer} stands above {older}, which is not older")
        if _is_a_day(newer_day) and _is_a_day(older_day) and newer_day < older_day:
            found.append(f"{CHANGELOG}: release {newer} is dated before release {older}")
    expected = expected_links([name for name, _ in releases])
    foot = text.rstrip("\n").split("\n")[-len(expected) :]
    for line, wanted in zip(foot, expected, strict=False):
        if line != wanted:
            found.append(f"{CHANGELOG}: the foot says `{line}` where it should say `{wanted}`")
    if len(LINK.findall(text)) != len(expected):
        found.append(f"{CHANGELOG}: the foot does not hold one link for each heading")
    return releases[0][0], releases[0][1], found


def findings(texts: Mapping[str, str]) -> list[str]:
    """What the places that name the release disagree on. Nothing when they agree."""

    version = _one(rf'^__version__ = "({VERSION})"$', texts[PACKAGE])
    if version is None:
        return [f'{PACKAGE}: no line `__version__ = "<major>.<minor>.<patch>"`']
    cited = _one(rf"^version: ({VERSION})$", texts[CITATION])
    cited_day = _one(rf"^date-released: ({DAY})$", texts[CITATION])
    newest, newest_day, found = changelog_findings(texts[CHANGELOG])
    placeholder = _one(rf'^ +placeholder: "legal-function-os ({VERSION})"$', texts[BUG_REPORT])
    for place, named in (
        (f"{CITATION}: `version`", cited),
        (f"{CHANGELOG}: the newest release", newest),
        (f"{BUG_REPORT}: the placeholder of the version field", placeholder),
    ):
        if named != version:
            found.append(f"{place} names {named}, and `__version__` is {version}")
    if cited_day is None or cited_day != newest_day:
        found.append(
            f"{CITATION}: `date-released` names {cited_day}, and {CHANGELOG} dates "
            f"release {newest} {newest_day}; the day stands in these two places"
        )
    notes = notes_path(version)
    if notes not in texts:
        return [*found, f"{notes}: the release notes of {version} are missing"]
    title = texts[notes].split("\n", 1)[0]
    if not re.fullmatch(rf"# v{re.escape(version)}: \S.*", title):
        found.append(f"{notes}: the title is `{title}`, not `# v{version}: <headline>`")
    if newest_day and newest_day in texts[notes]:
        found.append(
            f"{notes}: the notes name the day {newest_day}, which stands in {CHANGELOG} "
            f"and {CITATION} only"
        )
    return found


class ReleaseConsistencyTest(unittest.TestCase):
    def test_every_place_names_the_same_release(self) -> None:
        self.assertEqual(findings(release_places()), [])

    def test_the_version_has_one_source(self) -> None:
        # The package's own line is what the checks above read as text. The build reads the
        # same attribute, and no second number stands in pyproject.toml.
        texts = release_places()
        self.assertIn(f'\n__version__ = "{legal_function_os.__version__}"\n', texts[PACKAGE])
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('\ndynamic = ["version"]\n', pyproject)
        self.assertIn('\nversion = { attr = "legal_function_os.__version__" }\n', pyproject)
        self.assertEqual(re.findall(r'^version = "', pyproject, re.M), [])


class TripwireTests(unittest.TestCase):
    """Each place, wrong alone, is found. The versions are made from the current one."""

    def setUp(self) -> None:
        self.texts = release_places()
        self.version = legal_function_os.__version__
        major, minor, patch = _number(self.version)
        self.next = f"{major}.{minor}.{patch + 1}"
        read, _ = headings(self.texts[CHANGELOG])
        (_, self.day), (self.previous, self.previous_day) = read[1], read[2]
        # A day that is not the release's, whichever day that is.
        self.other_day = (date.fromisoformat(self.day) + timedelta(days=1)).isoformat()

    def changed(self, path: str, old: str, new: str) -> list[str]:
        """The findings after ``old`` became ``new`` in the one file ``path``."""

        self.assertEqual(self.texts[path].count(old), 1, old)
        return findings({**self.texts, path: self.texts[path].replace(old, new)})

    def test_the_package_version(self) -> None:
        found = self.changed(
            PACKAGE, f'__version__ = "{self.version}"', f'__version__ = "{self.next}"'
        )
        self.assertEqual(
            found,
            [
                f"{CITATION}: `version` names {self.version}, and `__version__` is {self.next}",
                f"{CHANGELOG}: the newest release names {self.version}, "
                f"and `__version__` is {self.next}",
                f"{BUG_REPORT}: the placeholder of the version field names {self.version}, "
                f"and `__version__` is {self.next}",
                f"{notes_path(self.next)}: the release notes of {self.next} are missing",
            ],
        )
        self.assertEqual(
            self.changed(PACKAGE, f'__version__ = "{self.version}"', '__version__ = "next"'),
            [f'{PACKAGE}: no line `__version__ = "<major>.<minor>.<patch>"`'],
        )

    def test_the_citation_file(self) -> None:
        self.assertEqual(
            self.changed(CITATION, f"\nversion: {self.version}\n", f"\nversion: {self.next}\n"),
            [f"{CITATION}: `version` names {self.next}, and `__version__` is {self.version}"],
        )
        self.assertEqual(
            self.changed(
                CITATION,
                f"\ndate-released: {self.day}\n",
                f"\ndate-released: {self.other_day}\n",
            ),
            [
                f"{CITATION}: `date-released` names {self.other_day}, and {CHANGELOG} dates "
                f"release {self.version} {self.day}; the day stands in these two places"
            ],
        )

    def test_the_bug_report_template(self) -> None:
        self.assertEqual(
            self.changed(
                BUG_REPORT, f"legal-function-os {self.version}", f"legal-function-os {self.next}"
            ),
            [
                f"{BUG_REPORT}: the placeholder of the version field names {self.next}, "
                f"and `__version__` is {self.version}"
            ],
        )

    def test_the_release_notes(self) -> None:
        notes = notes_path(self.version)
        title = self.texts[notes].split("\n", 1)[0]
        # The notes of another release under the name of this one, and a title that is none.
        other = title.replace(f"v{self.version}", f"v{self.next}")
        self.assertEqual(
            self.changed(notes, title + "\n", other + "\n"),
            [f"{notes}: the title is `{other}`, not `# v{self.version}: <headline>`"],
        )
        bare = f"v{self.version}"
        self.assertEqual(
            self.changed(notes, title + "\n", bare + "\n"),
            [f"{notes}: the title is `{bare}`, not `# v{self.version}: <headline>`"],
        )
        # No notes for the release, although the notes of an earlier one are there.
        without = {path: text for path, text in self.texts.items() if path != notes}
        without[notes_path(self.previous)] = self.texts[notes]
        self.assertEqual(
            findings(without), [f"{notes}: the release notes of {self.version} are missing"]
        )
        # The day in the notes would be a third place to edit when the tag is set later.
        dated = self.texts[notes] + f"\nPrepared on {self.day}.\n"
        self.assertEqual(
            findings({**self.texts, notes: dated}),
            [
                f"{notes}: the notes name the day {self.day}, which stands in {CHANGELOG} "
                f"and {CITATION} only"
            ],
        )

    def test_the_changelog_heading(self) -> None:
        heading = f"## [{self.version}] - {self.day}\n"
        # Another version: the heading no longer names the release, and its links follow
        # the heading, so they are found as well.
        found = self.changed(CHANGELOG, heading, f"## [{self.next}] - {self.day}\n")
        self.assertIn(
            f"{CHANGELOG}: the newest release names {self.next}, "
            f"and `__version__` is {self.version}",
            found,
        )
        self.assertIn(
            f"{CHANGELOG}: the foot says `[Unreleased]: {REPOSITORY}/compare/v{self.version}"
            f"...HEAD` where it should say `[Unreleased]: {REPOSITORY}/compare/v{self.next}"
            "...HEAD`",
            found,
        )
        # Another day: the one place that still names the old day is found.
        self.assertEqual(
            self.changed(CHANGELOG, heading, f"## [{self.version}] - {self.other_day}\n"),
            [
                f"{CITATION}: `date-released` names {self.day}, and {CHANGELOG} dates "
                f"release {self.version} {self.other_day}; the day stands in these two places"
            ],
        )
        # No day, a day that is none, and a day before the release it follows.
        self.assertIn(
            f"{CHANGELOG}: `## [{self.version}]` is neither `## [Unreleased]` nor "
            "`## [<version>] - <date>`",
            self.changed(CHANGELOG, heading, f"## [{self.version}]\n"),
        )
        self.assertIn(
            f"{CHANGELOG}: release {self.version} is dated `2026-13-14`, which is no day",
            self.changed(CHANGELOG, heading, f"## [{self.version}] - 2026-13-14\n"),
        )
        before = (date.fromisoformat(self.previous_day) - timedelta(days=1)).isoformat()
        self.assertIn(
            f"{CHANGELOG}: release {self.version} is dated before release {self.previous}",
            self.changed(CHANGELOG, heading, f"## [{self.version}] - {before}\n"),
        )

    def test_the_unreleased_heading_and_the_order_of_the_releases(self) -> None:
        gone = f"{CHANGELOG}: `## [Unreleased]` does not stand once, above every release"
        # The state before a release is prepared wrongly: the entries renamed in place.
        self.assertIn(gone, self.changed(CHANGELOG, "## [Unreleased]\n\n", ""))
        text = self.texts[CHANGELOG]
        below = text.replace("## [Unreleased]\n\n", "").replace(
            f"\n## [{self.previous}] - ", f"\n## [Unreleased]\n\n## [{self.previous}] - "
        )
        self.assertIn(gone, findings({**self.texts, CHANGELOG: below}))
        twice = text.replace("## [Unreleased]\n", "## [Unreleased]\n\n## [Unreleased]\n")
        self.assertIn(gone, findings({**self.texts, CHANGELOG: twice}))
        # The same number twice, and an older release above a newer one.
        self.assertIn(
            f"{CHANGELOG}: release {self.version} stands above {self.version}, "
            "which is not older",
            self.changed(
                CHANGELOG,
                f"## [{self.previous}] - {self.previous_day}\n",
                f"## [{self.version}] - {self.previous_day}\n",
            ),
        )
        self.assertIn(
            f"{CHANGELOG}: release {self.version} stands above {self.next}, which is not older",
            self.changed(
                CHANGELOG,
                f"## [{self.previous}] - {self.previous_day}\n",
                f"## [{self.next}] - {self.previous_day}\n",
            ),
        )

    def test_the_links_at_the_foot(self) -> None:
        unreleased = f"[Unreleased]: {REPOSITORY}/compare/v{self.version}...HEAD"
        release = f"[{self.version}]: {REPOSITORY}/compare/v{self.previous}...v{self.version}"
        # The link a release pull request forgets: it still compares the last release.
        stale = f"[Unreleased]: {REPOSITORY}/compare/v{self.previous}...HEAD"
        self.assertEqual(
            self.changed(CHANGELOG, unreleased, stale),
            [f"{CHANGELOG}: the foot says `{stale}` where it should say `{unreleased}`"],
        )
        # The release compares another pair, and the release has no link.
        other = f"[{self.version}]: {REPOSITORY}/compare/v{self.version}...HEAD"
        self.assertEqual(
            self.changed(CHANGELOG, release, other),
            [f"{CHANGELOG}: the foot says `{other}` where it should say `{release}`"],
        )
        missing = self.changed(CHANGELOG, release + "\n", "")
        self.assertIn(f"{CHANGELOG}: the foot does not hold one link for each heading", missing)
        # A link that does not stand at the foot is not the foot's.
        text = self.texts[CHANGELOG]
        moved = text.replace(unreleased + "\n", "").replace(
            "\n## [Unreleased]\n", f"\n{unreleased}\n\n## [Unreleased]\n"
        )
        self.assertNotEqual(findings({**self.texts, CHANGELOG: moved}), [])

    def test_the_links_follow_the_headings(self) -> None:
        self.assertEqual(
            expected_links(["0.3.0", "0.2.0", "0.1.0"]),
            [
                f"[Unreleased]: {REPOSITORY}/compare/v0.3.0...HEAD",
                f"[0.3.0]: {REPOSITORY}/compare/v0.2.0...v0.3.0",
                f"[0.2.0]: {REPOSITORY}/compare/v0.1.0...v0.2.0",
                f"[0.1.0]: {REPOSITORY}/releases/tag/v0.1.0",
            ],
        )


class ReleaseNotesTest(unittest.TestCase):
    """The notes of the release have the form of the earlier ones, and say it once."""

    def setUp(self) -> None:
        self.version = legal_function_os.__version__
        self.notes = (ROOT / notes_path(self.version)).read_text(encoding="utf-8")

    def test_the_title_and_the_sections(self) -> None:
        title, body = self.notes.split("\n", 1)
        headline = title.removeprefix(f"# v{self.version}: ")
        self.assertNotEqual(headline, title)
        self.assertLessEqual(len(headline.split()), 10, headline)
        read, _ = headings((ROOT / CHANGELOG).read_text(encoding="utf-8"))
        previous = read[2][0]
        self.assertEqual(
            re.findall(r"^#+ .*$", body, re.M),
            [
                "## Reviewer path",
                f"## What is new since v{previous}",
                "## Compatibility",
                "## Not in this release",
                "## Controls",
            ],
        )

    def test_the_reviewer_command_runs_from_git_at_the_tag(self) -> None:
        command = f"uvx --from git+{REPOSITORY}@v{self.version} legal-function-os"
        self.assertEqual(self.notes.count(f"```bash\n{command}\n```\n"), 1)
        self.assertEqual(self.notes.count("```"), 2)
        # The tag is the maintainer's to set, and the notes are written before it exists.
        self.assertIn(
            f"The tag `v{self.version}` exists only once the maintainer has set it.", self.notes
        )

    def test_the_controls_and_the_wording(self) -> None:
        controls = self.notes.split("\n## Controls\n", 1)[1]
        for sentence in (
            "Synthetic data only.",
            "No external communication, no signature, no self-approval.",
            "Selecting an actor in the pilot is not authentication.",
            "Not legal advice.",
        ):
            with self.subTest(sentence):
                self.assertIn(sentence, controls)
        # Plain sentences without dashes, and no word that calls a chosen role a login.
        self.assertEqual(re.findall("[\u2013\u2014]", self.notes), [])
        self.assertEqual(
            re.findall(r"sign(?:ed|s|ing)?[- ]in\b|log(?:ged|s|ging)?[- ]?in\b", self.notes, re.I), []
        )


# The section "Releasing" of CONTRIBUTING.md, in full.
RELEASING = (
    "A release is prepared as a pull request, and only the maintainer publishes it.",
    "The pull request raises `__version__` in `src/legal_function_os/__init__.py`, gives the "
    'entries under "Unreleased" in `CHANGELOG.md` the heading `## [<version>] - <date>` with '
    "its compare links, sets `version` and `date-released` in `CITATION.cff` and the "
    "placeholder in `.github/ISSUE_TEMPLATE/bug_report.yml`, and adds the release notes as "
    "`docs/releases/v<version>.md`.",
    "`tests/test_release_consistency.py` fails until these places agree.",
    '"Unreleased" stays as a heading above the new one.',
    "The date is the day the release is prepared, and it stands in the changelog heading and "
    "in `date-released` only.",
    "An agent or contributor never sets a tag, never publishes a release and never uploads a "
    "package.",
    "After merging, the maintainer publishes a GitHub release with the tag `v<version>` on "
    "`main`.",
    "The first line of the notes file is its title and the rest is its text.",
    "`release.yml` uploads nothing to PyPI unless the repository variable `PYPI_PUBLISH` is "
    "`true`, which is one of the conditions of owner decision 9 in the "
    "[adaptation plan](docs/research/adaptation-plan.md).",
)


class ReleasingRecordTest(unittest.TestCase):
    """CONTRIBUTING.md says how a release is made, in the words held here."""

    def setUp(self) -> None:
        self.contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        [_, section] = self.contributing.split("\n## Releasing\n", 1)
        self.section = section.split("\n## ", 1)[0]

    def test_the_section_is_held_in_full(self) -> None:
        prose = " ".join(re.sub(r"^\d+\. ", "", self.section, flags=re.M).split())
        self.assertEqual(prose, " ".join(RELEASING))

    def test_it_names_every_place_held_above(self) -> None:
        for path in (*VERSION_PLACES, notes_path("<version>"), "tests/test_release_consistency.py"):
            with self.subTest(path):
                self.assertEqual(self.section.count(f"`{path}`"), 1)

    def test_a_change_is_still_recorded_under_unreleased(self) -> None:
        # The sentence of "Working on it" stays true after a release: the heading stays.
        flat = " ".join(self.contributing.split())
        self.assertEqual(
            flat.count(
                'Record user-facing changes under "Unreleased" in [CHANGELOG.md](CHANGELOG.md).'
            ),
            1,
        )
        read, _ = headings((ROOT / CHANGELOG).read_text(encoding="utf-8"))
        self.assertEqual(read[0], ("Unreleased", ""))

    def test_the_release_workflow_is_as_the_section_says(self) -> None:
        # The workflow is read, never run: its one upload step is in a job that needs the
        # job the repository variable switches on, and a release is held to its tag.
        workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
        build, publish = workflow.split("\n  publish:\n", 1)
        self.assertIn("\n  build:\n    if: vars.PYPI_PUBLISH == 'true'\n", build)
        self.assertTrue(publish.startswith("    needs: build\n"), publish[:40])
        self.assertEqual(workflow.count("pypi-publish"), 1)
        self.assertIn("pypa/gh-action-pypi-publish", publish)
        self.assertIn('if [ "v${version}" != "${GITHUB_REF_NAME}" ]; then', build)


if __name__ == "__main__":
    unittest.main()
