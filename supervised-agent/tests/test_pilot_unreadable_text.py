"""A text nobody can read does not count (ADR 0010, third note of 2026-12-08).

The pilot counts eight texts by the characters a reader sees: the reasons of ``decline``,
``mark_duplicate``, ``withdraw``, ``reopen_review`` and ``snooze``, the question of a
snooze, its answer, and a clarification question. Until 2026-12-08 the count left out
format characters and a fixed list of default-ignorable code points, and counted every
other character. A text of control characters, of blank Braille patterns, of object
replacement characters or of private-use code points was therefore taken: 20 of them
reopened a review, declined a request, withdrew a matter or snoozed it. An independent
review of 2026-12-07 found it, and the second note of 2026-12-08 recorded it as a known
limit.

Since the third note of that day these characters are not counted either. The list is a
fixed one, so the count does not depend on the Unicode tables of the Python version. Tab,
line feed and carriage return are whitespace as before. What is kept is unchanged: the
text as typed, with runs of whitespace collapsed. Unassigned code points and combining
marks are counted as before. Everything here is synthetic.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

import pytest

from src.pilot import service as service_module
from src.pilot.api import PilotApi
from src.pilot.parent_bridge import parent_module
from src.pilot.service import _visible_length
from tests.pilot_support import (
    OWNER,
    REQUESTER,
    change_id,
    make_service,
    revision,
    run_until,
    scenario,
    state,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"

# The characters that are not counted since 2026-12-08, written out from the decision.
C0_WITHOUT_TAB_LF_CR = [*range(0x00, 0x09), 0x0B, 0x0C, *range(0x0E, 0x20)]
DELETE_AND_C1 = [*range(0x7F, 0xA0)]
BRAILLE_BLANK, OBJECT_REPLACEMENT = 0x2800, 0xFFFC
PRIVATE_USE = ((0xE000, 0xF8FF), (0xF0000, 0xFFFFD), (0x100000, 0x10FFFD))
NOT_COUNTED = frozenset(
    [*C0_WITHOUT_TAB_LF_CR, *DELETE_AND_C1, BRAILLE_BLANK, OBJECT_REPLACEMENT]
    + [point for first, last in PRIVATE_USE for point in range(first, last + 1)]
)
# Seven of them are whitespace to Python, which collapses the kept text: a run of them is
# kept as one space, as before, and until 2026-12-08 it was counted as one.
SPLIT_ON = ("\u000b", "\u000c", "\u001c", "\u001d", "\u001e", "\u001f", "\u0085")
# One of each kind, and a private-use code point at each end of its three ranges. None of
# these is whitespace to Python, so each is kept where it was typed.
SAMPLES = (
    "\u0000",
    "\u0001",
    "\u0008",
    "\u000e",
    "\u001b",
    "\u007f",
    "\u0080",
    "\u009f",
    "\u2800",
    "\ufffc",
    *(chr(end) for ends in PRIVATE_USE for end in ends),
)
PAUSE = "Waiting for the signed order form from the sales team."
QUESTION = "Which order form does this draft belong to?"


def _name(text: str) -> str:
    return " ".join(f"U+{ord(c):04X}" for c in text)


# -- the list -----------------------------------------------------------------------------


def test_the_characters_left_out_are_the_ones_that_were_decided() -> None:
    assert len(NOT_COUNTED) == 29 + 33 + 2 + 6400 + 65534 + 65534
    listed = {
        point for point in range(0x110000) if service_module._UNREADABLE.fullmatch(chr(point))
    }
    assert listed == NOT_COUNTED
    for point in NOT_COUNTED:
        # Alone it counts for nothing, and between two letters it is not a space either.
        assert _visible_length(chr(point) * 20) == 0, f"U+{point:04X}"
        assert _visible_length(f"ab{chr(point)}cd") == 4, f"U+{point:04X}"


@pytest.mark.parametrize(
    "beside",
    [
        pytest.param("~", id="U+007E, a tilde, before delete"),
        pytest.param("\u00a1", id="U+00A1, after the C1 control characters"),
        pytest.param("\u27ff", id="U+27FF, before the braille blank"),
        pytest.param("\u2801", id="U+2801, the first braille dot"),
        pytest.param("\ufffd", id="U+FFFD, the replacement character"),
        pytest.param("\uf900", id="U+F900, after the first private-use range"),
        # What remains of the limit: unassigned code points, the noncharacters among them,
        # and combining marks. Leaving them out would need the Unicode tables.
        pytest.param("\u0378", id="U+0378, unassigned"),
        pytest.param("\U000effff", id="U+EFFFF, a noncharacter"),
        pytest.param("\U000ffffe", id="U+FFFFE, a noncharacter"),
        pytest.param("\U000fffff", id="U+FFFFF, a noncharacter"),
        pytest.param("\U0010fffe", id="U+10FFFE, a noncharacter"),
        pytest.param("\U0010ffff", id="U+10FFFF, a noncharacter"),
        pytest.param("\u0301", id="U+0301, a combining mark"),
    ],
)
def test_a_character_beside_the_list_is_counted_as_before(beside: str) -> None:
    assert _visible_length(beside * 20) == 20
    assert _visible_length(f"ab{beside}cd") == 5


@pytest.mark.parametrize(
    "white",
    ["\t", "\n", "\r", "\r\n", " \t \n \r "],
    ids=["tab", "line feed", "carriage return", "both", "a run of all three and spaces"],
)
def test_tab_line_feed_and_carriage_return_are_whitespace_as_before(white: str) -> None:
    # A run of whitespace counts as one character, and at an end of the text as none.
    assert _visible_length(f"abc{white}def") == 7
    assert _visible_length(f"{white}abc{white * 3}def{white}") == 7
    assert _visible_length(white * 20) == 0


@pytest.mark.parametrize("white", [" ", "\t", "\n", "\r"], ids=["space", "tab", "LF", "CR"])
def test_whitespace_around_a_character_that_is_not_counted_is_one_run(white: str) -> None:
    for character in (*SAMPLES, *SPLIT_ON):
        assert _visible_length(f"abc{white}{character}{white}def") == 7, _name(character)
        assert _visible_length(f"abc{white}{character * 3}def{character}{white}") == 7


def test_what_is_left_out_does_not_depend_on_the_unicode_tables(monkeypatch) -> None:
    # The list is fixed. Tables that say of every character that it is a letter leave the
    # listed characters out all the same, and tables that call every character a control
    # character or a private-use one leave out nothing the list does not hold.
    for category in ("Lo", "Cc", "Co", "Cn"):
        tables = SimpleNamespace(category=lambda _character, said=category: said)
        monkeypatch.setattr(service_module, "unicodedata", tables)
        for character in (*SAMPLES, *SPLIT_ON):
            assert _visible_length(character * 20) == 0, (category, _name(character))
        assert _visible_length("abcdefghij klmnopqrs") == 20, category
        assert _visible_length("\u0378\u0301") == 2, category


def test_the_core_leaves_out_the_same_characters() -> None:
    # The core counts the name and the note of a share approval (ADR 0016, Decision 6). It
    # cannot import the pilot, so it holds the characters itself, as a fixed list.
    visible_length = parent_module("visible_text").visible_length
    for point in range(0x110000):
        character = chr(point)
        for text in (character, f"a{character}b"):
            assert visible_length(text) == _visible_length(text), f"U+{point:04X}"


def test_seven_of_the_characters_are_whitespace_to_python() -> None:
    # The seven the records name, and no other character of the list: Python collapses a
    # run of them to one space in the text that is kept.
    assert {chr(point) for point in NOT_COUNTED if chr(point).isspace()} == set(SPLIT_ON)
    for character in SPLIT_ON:
        assert " ".join(f"ab{character * 3}cd".split()) == "ab cd"
    # Tab, line feed and carriage return are the three control characters that are
    # whitespace and stay counted as whitespace.
    controls = {*range(0x00, 0x20), *range(0x7F, 0xA0)}
    assert {chr(point) for point in controls - NOT_COUNTED} == {"\t", "\n", "\r"}


def test_the_records_name_the_code_points_of_the_list() -> None:
    # Section 4 of the runbook names them by their ranges, tab, line feed and carriage
    # return apart, and names the seven that are whitespace to Python.
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")

    def points(sentence: str) -> set[int]:
        named: set[int] = set()
        for first, last in re.findall(r"U\+([0-9A-F]{4,6})(?: to U\+([0-9A-F]{4,6}))?", sentence):
            named.update(range(int(first, 16), int(last or first, 16) + 1))
        return named

    [listed] = re.findall(r"Since 2026-12-08 the characters nobody can read [^.]*\.", runbook)
    assert "(U+0000 to U+001F without those three, U+007F, and U+0080 to U+009F)" in listed
    assert points(listed) - {0x09, 0x0A, 0x0D} == NOT_COUNTED
    [seven] = re.findall(r"Seven of the control characters are whitespace [^.]*\.", runbook)
    assert {chr(point) for point in points(seven)} == set(SPLIT_ON)


def test_no_scenario_script_types_such_a_character() -> None:
    # So the three scripts run as they did, and the dated rehearsal stays as it is.
    def texts(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, dict):
            return [text for item in value.values() for text in texts(item)]
        if isinstance(value, list):
            return [text for item in value for text in texts(item)]
        return []

    scripts = [scenario(name) for name in ("routine", "specialist-revision", "blocked")]
    typed = [text for script in scripts for text in texts(script)]
    assert len(typed) > 100
    assert not [text for text in typed if any(ord(c) in NOT_COUNTED for c in text)]


# -- every text that is counted -------------------------------------------------------------


class Use(NamedTuple):
    """One text the pilot counts: where it is typed, how it is refused and where it is kept."""

    name: str
    minimum: int
    room: Callable[[Path], tuple[PilotApi, str]]
    actor: str
    command: str
    args: Callable[[PilotApi, str, str], dict[str, Any]]
    refusal: Callable[[int], tuple[int, str, str]]
    kept: Callable[[PilotApi, str], str]


class _StepClock:
    """A service clock one second later each time it is read, not the computer's."""

    def __init__(self) -> None:
        self.start, self.reads = datetime(2031, 3, 3, 8, 0, tzinfo=UTC), 0

    def now(self) -> str:
        self.reads += 1
        moment = self.start + timedelta(seconds=self.reads)
        return moment.isoformat(timespec="microseconds").replace("+00:00", "Z")


def _room(tmp_path: Path, script: str, last_step: str) -> tuple[PilotApi, str]:
    service = make_service(tmp_path, clock=_StepClock())
    return PilotApi(service), run_until(service, script, last_step)


def _post(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> tuple[int, Any]:
    status, answer, _ = api.handle(
        "POST",
        f"/pilot/api/matters/{matter}/commands",
        {"X-Pilot-Actor": actor},
        {"command": command, "expected_revision": revision(api.service, matter), "args": args},
    )
    return status, answer


def _view(api: PilotApi, actor: str, matter: str) -> dict[str, Any]:
    status, view, _ = api.handle("GET", f"/pilot/api/matters/{matter}", {"X-Pilot-Actor": actor})
    assert status == 200, view
    answer: dict[str, Any] = view
    return answer


def _rows(api: PilotApi, matter: str) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of the matter, table by table, as it is stored."""

    tables = (
        "matters",
        "matter_versions",
        "assignments",
        "findings",
        "changes",
        "comments",
        "decisions",
        "events",
        "deliverable_manifests",
    )
    with api.service.store.reading() as connection:
        return {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} WHERE matter_id = ? ORDER BY rowid",  # noqa: S608
                    (matter,),
                )
            ]
            for table in tables
        }


def _last_event(api: PilotApi, matter: str, event_type: str) -> dict[str, Any]:
    with api.service.store.reading() as connection:
        row = connection.execute(
            "SELECT * FROM events WHERE matter_id = ? ORDER BY seq DESC LIMIT 1", (matter,)
        ).fetchone()
    assert row["event_type"] == event_type, row["event_type"]
    return dict(row)


def _in_triage(tmp_path: Path) -> tuple[PilotApi, str]:
    return _room(tmp_path, "routine", "A02")


def _with_another_matter(tmp_path: Path) -> tuple[PilotApi, str]:
    api, matter = _in_triage(tmp_path)
    run_until(api.service, "specialist-revision", "B04")  # the original the owner names
    return api, matter


def _snoozed_on_a_question(tmp_path: Path) -> tuple[PilotApi, str]:
    api, matter = _in_triage(tmp_path)
    status, answer = _post(api, OWNER, matter, "snooze", reason=PAUSE, question=QUESTION)
    assert status == 200, answer
    return api, matter


def _blocked(command: str, evidence: str) -> Callable[[int], tuple[int, str, str]]:
    def refusal(seen: int) -> tuple[int, str, str]:
        return (
            409,
            "transition_blocked",
            f"{command} refused; missing evidence: {evidence}: the reason has {seen} visible "
            "characters; at least 20 are needed",
        )

    return refusal


def _invalid(message: str) -> Callable[[int], tuple[int, str, str]]:
    return lambda _seen: (422, "invalid_command", message)


def _event_note(event_type: str) -> Callable[[PilotApi, str], str]:
    return lambda api, matter: str(_last_event(api, matter, event_type)["note"])


def _snooze_of_the_requester(field: str) -> Callable[[PilotApi, str], str]:
    return lambda api, matter: str(
        _view(api, REQUESTER, matter)["requester_status"]["snooze"][field]
    )


def _question_of_the_requester(api: PilotApi, matter: str) -> str:
    [question] = _view(api, REQUESTER, matter)["clarifications"]
    return str(question["body"])


USES = (
    Use(
        "the reason of decline",
        20,
        _in_triage,
        OWNER,
        "decline",
        lambda _api, _matter, text: {"reason": text},
        _blocked("decline", "closure_reason_recorded"),
        lambda api, matter: str(
            _view(api, REQUESTER, matter)["requester_status"]["closure"]["reason"]
        ),
    ),
    Use(
        "the reason of mark_duplicate",
        20,
        _with_another_matter,
        OWNER,
        "mark_duplicate",
        lambda _api, _matter, text: {"original_matter_id": "PM-SPECIALIST-002", "reason": text},
        _blocked("mark_duplicate", "closure_reason_recorded"),
        _event_note("matter_marked_duplicate"),
    ),
    Use(
        "the reason of withdraw",
        20,
        lambda tmp_path: _room(tmp_path, "routine", "A12"),
        OWNER,
        "withdraw",
        lambda _api, _matter, text: {"note": text},
        _invalid("withdrawal reason must be at least 20 visible characters"),
        _event_note("matter_withdrawn"),
    ),
    Use(
        "the reason of reopen_review",
        20,
        lambda tmp_path: _room(tmp_path, "routine", "A12"),
        OWNER,
        "reopen_review",
        lambda _api, _matter, text: {"reason": text},
        _blocked("reopen_review", "reopening_reason_recorded"),
        _event_note("review_reopened"),
    ),
    Use(
        "the reason of snooze",
        20,
        _in_triage,
        OWNER,
        "snooze",
        lambda _api, _matter, text: {"reason": text, "question": QUESTION},
        _invalid("snooze reason must be at least 20 visible characters"),
        _snooze_of_the_requester("reason"),
    ),
    Use(
        "the question of snooze",
        10,
        _in_triage,
        OWNER,
        "snooze",
        lambda _api, _matter, text: {"reason": PAUSE, "question": text},
        _invalid("question must be at least 10 visible characters"),
        _snooze_of_the_requester("question"),
    ),
    Use(
        "the answer to a snooze",
        10,
        _snoozed_on_a_question,
        REQUESTER,
        "answer_snooze",
        lambda _api, _matter, text: {"answer": text},
        _invalid("answer must be at least 10 visible characters"),
        _event_note("snooze_answered"),
    ),
    Use(
        "a clarification question",
        10,
        lambda tmp_path: _room(tmp_path, "routine", "A06"),
        OWNER,
        "decide_change",
        lambda api, matter, text: {
            "change_id": change_id(api.service, matter, "audit-right"),
            "outcome": "clarification_requested",
            "reason": text,
        },
        _invalid("clarification question must be at least 10 visible characters"),
        _question_of_the_requester,
    ),
)
BY_NAME = pytest.mark.parametrize("use", USES, ids=[use.name for use in USES])
# Twenty characters a reader sees, the space among them, and ten.
READ = {20: "abcdefghij klmnopqrs", 10: "abcd fghij"}


def _refused(api: PilotApi, matter: str, use: Use, text: str) -> tuple[int, str, str]:
    """The answer to a text that is refused. Nothing is written but the log of the refusal,
    which a command answered 409 leaves on the chain of the matter."""

    before, was = _rows(api, matter), state(api.service, matter)
    status, answer = _post(api, use.actor, matter, use.command, **use.args(api, matter, text))
    after = _rows(api, matter)
    logged, earlier = after.pop("events"), before.pop("events")
    assert after == before, (use.name, _name(text))
    assert logged[: len(earlier)] == earlier
    assert len(logged) - len(earlier) == (status == 409), (use.name, status)
    assert state(api.service, matter) == was
    return status, answer["error"], answer["message"]


@BY_NAME
def test_no_counted_text_is_made_up_of_characters_nobody_reads(tmp_path, use: Use) -> None:
    api, matter = use.room(tmp_path)
    enough, short = READ[use.minimum], READ[use.minimum][:-1]
    for character in SAMPLES:
        # A text of nothing else is refused with the error the command had, and so is a
        # text that is one character short, wherever the character stands in it.
        for text, seen in (
            (character * use.minimum, 0),
            (character * 200, 0),
            (f" {character} " * use.minimum, 0),
            (short + character, use.minimum - 1),
            (character + short, use.minimum - 1),
            (short[:6] + character * 5 + short[6:], use.minimum - 1),
        ):
            assert _refused(api, matter, use, text) == use.refusal(seen), _name(text)
    # Enough characters a reader sees are taken with every one of them mixed in, and the
    # text is kept as it was typed.
    mixed = "".join(SAMPLES)
    typed = f"{SAMPLES[1]}{enough[:6]}{mixed}{enough[6:]}{SAMPLES[-1]}"
    status, answer = _post(api, use.actor, matter, use.command, **use.args(api, matter, typed))
    assert status == 200, answer
    assert use.kept(api, matter) == typed


@BY_NAME
def test_a_control_character_python_splits_on_is_not_counted_as_whitespace(
    tmp_path, use: Use
) -> None:
    # U+000B, U+000C, U+001C to U+001F and U+0085 are control characters, and whitespace to
    # Python. Until 2026-12-08 a run of them counted as one character, as a space does, so
    # one of them between two words made up for a missing character.
    api, matter = use.room(tmp_path)
    enough, short = READ[use.minimum], READ[use.minimum][:-1]
    for character in SPLIT_ON:
        for text in (
            short[:6] + character + short[6:],
            short[:6] + character * 4 + short[6:],
            short[:2] + character + short[2:6] + character + short[6:],
        ):
            refused = _refused(api, matter, use, text)
            assert refused == use.refusal(use.minimum - 1), _name(character)
        # Beside a space the run is one character, as it was.
        assert _refused(api, matter, use, short[:6] + f" {character} " + short[6:-1]) == (
            use.refusal(use.minimum - 1)
        ), _name(character)
    # What is kept did not change: a run of whitespace is kept as one space, and such a
    # character is whitespace there.
    typed = f"{SPLIT_ON[0]}{enough[:6]}{''.join(SPLIT_ON)}{enough[6:]}{SPLIT_ON[-1]}"
    status, answer = _post(api, use.actor, matter, use.command, **use.args(api, matter, typed))
    assert status == 200, answer
    assert use.kept(api, matter) == f"{enough[:6]} {enough[6:]}"


def test_a_reason_taken_before_the_note_stays_as_it_was_typed(tmp_path, monkeypatch) -> None:
    # The count is asked when a command is given. A matter that was declined on such a
    # reason while it was counted keeps the reason in its record, and nothing counts it
    # again: the requester reads it, and the chain of the matter verifies.
    api, matter = _in_triage(tmp_path)
    reason = "\u0001" * 20
    with monkeypatch.context() as until_the_note:
        until_the_note.setattr(service_module, "_UNREADABLE", re.compile("(?!)"))
        status, answer = _post(api, OWNER, matter, "decline", reason=reason)
        assert (status, answer["matter"]["state"]) == (200, "declined"), answer
    before = _rows(api, matter)
    view = _view(api, REQUESTER, matter)
    assert view["requester_status"]["closure"]["reason"] == reason
    assert _view(api, OWNER, matter)["audit_chain"]["verified"]
    assert _rows(api, matter) == before
    # Today the same reason is refused on another matter.
    other = run_until(api.service, "specialist-revision", "B04")
    refused = _post(api, OWNER, other, "decline", reason=reason)
    assert (refused[0], refused[1]["error"]) == (409, "transition_blocked")


def test_a_question_of_such_whitespace_alone_is_no_question(tmp_path) -> None:
    # A question that is whitespace to Python reads as no question, as a question of
    # spaces does, so the snooze is refused for having neither a time nor a question.
    api, matter = _in_triage(tmp_path)
    for blank in (" " * 10, "\t\n\r" * 4, *(character * 10 for character in SPLIT_ON)):
        status, answer = _post(api, OWNER, matter, "snooze", reason=PAUSE, question=blank)
        assert (status, answer["error"], answer["message"]) == (
            422,
            "invalid_command",
            "a snooze needs exactly one of: until (a time) or question (for the requester)",
        ), _name(blank)
