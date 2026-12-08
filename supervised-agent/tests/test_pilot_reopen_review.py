"""A reviewer reopens the review of an approved matter directly (ADR 0014).

Since 2026-11-30 a comment's change of state after a final approval ends that approval for
good, and a package prepared from it. The only way to a new approval was a revision
request, which has to name an open comment and sends the matter through
``revision_requested``, the matter owner's answer and submission, and ``resume_review``.
Where nothing has to be revised, for example after a note was resolved once the approval
was given, a reviewer had to reopen or write a comment first.

The owner decided on 2026-12-01 that a reviewer can reopen the review directly. Since
2026-12-07 ``reopen_review`` moves a matter from ``approved`` and from
``ready_for_delivery`` to ``review``. It is open to the roles that may request a revision,
whether or not the approval still counts, and needs a reason of at least 20 visible
characters. It cancels the final approval as a revision request does, leaves the
specialist sign-offs as they are, ends the delivery of a prepared package, writes one event
and changes nothing else. Everything here is synthetic.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from src.pilot.api import PilotApi
from src.pilot.metrics import (
    build_parent_outcome_view,
    build_pilot_metrics,
    control_contract,
    to_parent_ledger,
)
from src.pilot.scenario_runner import ScenarioRunner
from src.pilot.service import (
    PACKAGE_CHANGED,
    PACKAGE_REVIEW_REOPENED,
    PilotService,
    Stamp,
    VersionBody,
)
from src.pilot.state_machine import (
    EVIDENCE,
    STATES,
    TRANSITIONS,
    describe_transitions,
    find_transition,
)
from src.pilot.timeline import EVENT_CLASSES
from tests.pilot_support import (
    APPROVER_GC,
    APPROVER_LEAD,
    OTHER_OWNER,
    OWNER,
    REQUESTER,
    SPECIALIST,
    event_types,
    make_service,
    revision,
    run_until,
    scenario,
    state,
)

REPOSITORY = Path(__file__).resolve().parents[2]
DOCS = Path(__file__).resolve().parents[1] / "docs"
REASON = "One more look at the liability clause before the package goes out."
APPROVAL = "Both deviations are settled and evidenced; approved for return to the customer."
ACCEPTANCE = "Package received and understood by the account team."
SECTION = {"anchor_kind": "deliverable_section", "anchor_id": "accepted_exceptions"}
REOPENED = (
    "The package prepared earlier is no longer approved: the review was reopened after it was "
    "prepared."
)
CHANGED = (
    "The package prepared earlier is no longer approved: the matter changed after it was "
    "prepared."
)
TOLD_IN_REVIEW = ("In review", "Reviewers are working on the customer's draft.")
# The two states the command is open in: the script, its last step, and the final approver.
APPROVED = ("routine", "A11", APPROVER_LEAD)
READY = ("routine", "A12", APPROVER_LEAD)
APPROVED_WITH_A_SPECIALIST = ("specialist-revision", "B42", APPROVER_GC)
READY_WITH_A_SPECIALIST = ("specialist-revision", "B44", APPROVER_GC)
REVIEWERS = ("matter_owner", "specialist_reviewer", "final_approver")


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


def _do(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> dict[str, Any]:
    """Run a command over the API, as the room does. It has to be accepted."""

    status, answer = _post(api, actor, matter, command, **args)
    assert status == 200, (actor, command, answer)
    view: dict[str, Any] = answer
    return view


def _view(api: PilotApi, actor: str, matter: str) -> dict[str, Any]:
    status, view, _ = api.handle("GET", f"/pilot/api/matters/{matter}", {"X-Pilot-Actor": actor})
    assert status == 200, view
    return view


def _package(api: PilotApi, actor: str, matter: str) -> tuple[int, Any]:
    status, payload, _ = api.handle(
        "GET", f"/pilot/api/matters/{matter}/package", {"X-Pilot-Actor": actor}
    )
    return status, payload


def _told(api: PilotApi, matter: str) -> tuple[str, str]:
    status = _view(api, REQUESTER, matter)["requester_status"]
    return status["label"], status["explanation"]


def _listed_and_told(api: PilotApi, matter: str) -> tuple[str, str]:
    """The state and the label of the matter in its requester's list."""

    status, listed, _ = api.handle("GET", "/pilot/api/matters", {"X-Pilot-Actor": REQUESTER})
    assert status == 200, listed
    [entry] = [m for m in listed["matters"] if m["matter_id"] == matter]
    return entry["state"], entry["requester_status_label"]


def _tables(service: PilotService, matter: str) -> dict[str, list[dict[str, Any]]]:
    """Every row of the matter, table by table, as it is stored."""

    order = {
        "matters": "matter_id",
        "matter_versions": "version",
        "assignments": "role, actor_id",
        "findings": "version, finding_key",
        "changes": "version, position",
        "comments": "comment_id",
        "decisions": "decision_id",
        "events": "seq",
        "deliverable_manifests": "manifest_id",
    }
    with service.store.reading() as connection:
        return {
            table: [
                dict(row)
                for row in connection.execute(
                    f"SELECT * FROM {table} WHERE matter_id = ? ORDER BY {by}",  # noqa: S608
                    (matter,),
                )
            ]
            for table, by in order.items()
        }


def _files(service: PilotService, matter: str) -> dict[str, bytes]:
    root = service.export_root / matter
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _reopened_and_nothing_else(
    before: dict[str, list[dict[str, Any]]],
    after: dict[str, list[dict[str, Any]]],
    actor: str,
    role: str,
    left: str,
    reason: str = REASON,
) -> None:
    """The rows of the matter after ``reopen_review`` against the rows before it.

    The state, one event, the final approval in the decision record and the review decision
    on the assessment of the version. Every other row is as it was.
    """

    for table in ("assignments", "findings", "changes", "comments", "deliverable_manifests"):
        assert after[table] == before[table], table
    # The matter: in review, one revision later, on the version it had.
    [was], [now] = before["matters"], after["matters"]
    assert (was["state"], now["state"]) == (left, "review")
    assert now["revision"] == was["revision"] + 1
    changed = {key for key in was if was[key] != now[key]}
    assert changed == {"state", "revision", "updated_at"}
    # One event, with the actor, the role and the reason as typed.
    assert after["events"][:-1] == before["events"]
    event = after["events"][-1]
    assert (event["event_type"], event["actor_id"], event["role"], event["note"]) == (
        "review_reopened",
        actor,
        role,
        reason,
    )
    approvals = [d for d in before["decisions"] if d["kind"] == "final_approval"]
    standing = [d for d in approvals if d["invalidated_at"] is None]
    assert json.loads(event["payload"]) == {
        "version": was["current_version"],
        "from_state": left,
        "approvals_withdrawn": len(standing),
    }
    # The decision record: no row is added, and every final approval is cancelled with the
    # reopening as the reason. Every other decision, a specialist sign-off among them, is
    # as it was.
    assert len(after["decisions"]) == len(before["decisions"])
    assert standing, "the matter had a final approval that was not cancelled"
    for was_row, now_row in zip(before["decisions"], after["decisions"], strict=True):
        if was_row in standing:
            assert now_row == {
                **was_row,
                "invalidated_at": event["occurred_at"],
                "invalidated_reason": f"review reopened by {actor}",
            }
        else:
            assert now_row == was_row
    # The versions: no version is added, and of the current one only the assessment
    # differs. It is no longer approved and does not allow export, with one more entry on
    # its own audit chain.
    assert len(after["matter_versions"]) == len(before["matter_versions"])
    assert after["matter_versions"][:-1] == before["matter_versions"][:-1]
    was_version, now_version = before["matter_versions"][-1], after["matter_versions"][-1]
    assert {k: v for k, v in was_version.items() if k != "body"} == {
        k: v for k, v in now_version.items() if k != "body"
    }
    was_body = VersionBody.model_validate_json(was_version["body"])
    now_body = VersionBody.model_validate_json(now_version["body"])
    assert now_body.model_dump(exclude={"assessment"}) == was_body.model_dump(
        exclude={"assessment"}
    )
    was_assessment, assessment = was_body.assessment, now_body.assessment
    assert (was_assessment.review_state, was_assessment.export_allowed) == ("approved", True)
    assert (assessment.review_state, assessment.export_allowed) == ("needs_review", False)
    assert assessment.review_note is not None
    assert assessment.review_note.endswith(f"[{actor}, simulated role]: Review reopened: {reason}")
    assert assessment.audit_events[:-1] == was_assessment.audit_events
    applied = assessment.audit_events[-1]
    assert (applied.event_type, applied.details, applied.timestamp_utc) == (
        "review_decision_applied",
        {"state": "needs_review"},
        event["occurred_at"],
    )
    assert assessment.model_dump(
        exclude={"review_state", "export_allowed", "review_note", "audit_events"}
    ) == was_assessment.model_dump(
        exclude={"review_state", "export_allowed", "review_note", "audit_events"}
    )


# -- who may reopen the review, and from where ------------------------------------------

ALLOWED = [
    pytest.param(*APPROVED[:2], OWNER, "matter_owner", id="approved, the matter owner"),
    pytest.param(*APPROVED[:2], APPROVER_LEAD, "final_approver", id="approved, the approver"),
    pytest.param(*READY[:2], OWNER, "matter_owner", id="ready, the matter owner"),
    pytest.param(*READY[:2], APPROVER_LEAD, "final_approver", id="ready, the approver"),
    pytest.param(
        *APPROVED_WITH_A_SPECIALIST[:2], OWNER, "matter_owner", id="approved (2), the owner"
    ),
    pytest.param(
        *APPROVED_WITH_A_SPECIALIST[:2],
        SPECIALIST,
        "specialist_reviewer",
        id="approved (2), the specialist",
    ),
    pytest.param(
        *APPROVED_WITH_A_SPECIALIST[:2],
        APPROVER_GC,
        "final_approver",
        id="approved (2), the approver",
    ),
    pytest.param(*READY_WITH_A_SPECIALIST[:2], OWNER, "matter_owner", id="ready (2), the owner"),
    pytest.param(
        *READY_WITH_A_SPECIALIST[:2],
        SPECIALIST,
        "specialist_reviewer",
        id="ready (2), the specialist",
    ),
    pytest.param(
        *READY_WITH_A_SPECIALIST[:2], APPROVER_GC, "final_approver", id="ready (2), the approver"
    ),
]


@pytest.mark.parametrize(("script", "last_step", "actor", "role"), ALLOWED)
def test_each_reviewer_on_the_matter_reopens_the_review_from_both_states(
    tmp_path, script: str, last_step: str, actor: str, role: str
) -> None:
    api, matter = _room(tmp_path, script, last_step)
    service = api.service
    left = state(service, matter)
    assert left in {"approved", "ready_for_delivery"}
    before, files = _tables(service, matter), _files(service, matter)

    view = _do(api, actor, matter, "reopen_review", reason=REASON)

    assert view["matter"]["state"] == "review" == state(service, matter)
    _reopened_and_nothing_else(before, _tables(service, matter), actor, role, left)
    # No file is written or removed: a package that was prepared stays where it is.
    assert _files(service, matter) == files
    assert view["audit_chain"]["verified"] is True
    # From review the existing commands apply, and the approval is open at once: every
    # piece of evidence passes, the specialist sign-off among them, without a new one.
    owner = _view(api, OWNER, matter)
    assert [item["command"] for item in owner["allowed"]] == ["request_revision", "approve"]
    approver = APPROVED_WITH_A_SPECIALIST[2] if "specialist" in script else APPROVER_LEAD
    [approve] = [a for a in _view(api, approver, matter)["allowed"] if a["command"] == "approve"]
    assert all(e["ok"] for e in approve["evidence"]), approve["evidence"]
    assert _told(api, matter) == TOLD_IN_REVIEW
    assert _listed_and_told(api, matter) == ("review", "In review")


REFUSED = [
    pytest.param(
        REQUESTER,
        "holds the simulated role business_requester; this action needs one of: "
        "matter_owner, specialist_reviewer, final_approver",
        id="the requester",
    ),
    pytest.param(OTHER_OWNER, "is not assigned to matter", id="a matter owner not on the matter"),
    pytest.param(SPECIALIST, "is not assigned to matter", id="a specialist not on the matter"),
    pytest.param(APPROVER_GC, "is not assigned to matter", id="an approver not on the matter"),
    pytest.param("syn-nobody", "unknown actor", id="an actor the store does not know"),
]


@pytest.mark.parametrize(
    ("script", "last_step"), [APPROVED[:2], READY[:2]], ids=["approved", "ready"]
)
@pytest.mark.parametrize(("actor", "why"), REFUSED)
def test_nobody_else_reopens_the_review(
    tmp_path, script: str, last_step: str, actor: str, why: str
) -> None:
    # The first scripted matter has a requester, a matter owner and one final approver.
    api, matter = _room(tmp_path, script, last_step)
    service = api.service
    before = _tables(service, matter)
    status, answer = _post(api, actor, matter, "reopen_review", reason=REASON)
    assert (status, answer["error"]) == (403, "permission_denied"), answer
    assert why in answer["message"]
    after = _tables(service, matter)
    # Nothing changed but the log of the refusal, which every refused command leaves on
    # the chain of the matter.
    logged = after.pop("events")
    was = before.pop("events")
    assert after == before
    assert logged[: len(was)] == was
    assert [e["event_type"] for e in logged[len(was) :]] == ["command_refused"]
    assert state(service, matter) in {"approved", "ready_for_delivery"}


# -- the reason ----------------------------------------------------------------------------

TWENTY = "abcdefghij klmnopqrs"  # 20 visible characters, the space among them
SHORT = [
    pytest.param("", 0, id="empty"),
    pytest.param("   \n\t  ", 0, id="whitespace alone"),
    pytest.param(TWENTY[:-1], 19, id="19 characters"),
    # A run of whitespace counts as one character.
    pytest.param("abcdefghi          klmnopqrs", 19, id="19 with a run of spaces"),
    # Characters a reader does not see are not counted: a zero-width space, a word joiner,
    # a combining grapheme joiner and a Hangul filler.
    pytest.param(TWENTY[:-1] + "​⁠͏ㅤ", 19, id="19 and four invisible ones"),
    pytest.param("​" * 40, 0, id="invisible characters alone"),
    # A tab, a line feed and a carriage return are whitespace as a space is, as before.
    pytest.param("abcdefghi\t\r\n\tklmnopqrs", 19, id="19 with a run of tab, CR and LF"),
    pytest.param("\r\n\tabcdefghijklmnopqrs\t\r\n", 19, id="19 between tab, CR and LF"),
    # Since 2026-12-08 the characters nobody can read are not counted either: a control
    # character, a braille blank, an object replacement character, a private-use one.
    pytest.param(TWENTY[:-1] + "\u0001\u007f\u009f\u2800\ufffc\ue000", 19, id="19 and six unread"),
    pytest.param("\u0001" * 40, 0, id="control characters alone"),
    # A control character that Python splits on is not counted as whitespace either.
    pytest.param("abcdefghi\u000bklmnopqrst", 19, id="19 around a vertical tab"),
    pytest.param(None, 0, id="null"),
    pytest.param(12345678901234567890123, 0, id="a number"),
    pytest.param([TWENTY], 0, id="a list"),
    pytest.param({"reason": TWENTY}, 0, id="an object"),
    pytest.param(True, 0, id="a boolean"),
]


@pytest.mark.parametrize(
    ("script", "last_step"), [APPROVED[:2], READY[:2]], ids=["approved", "ready"]
)
@pytest.mark.parametrize(("reason", "seen"), SHORT)
def test_the_reason_needs_twenty_visible_characters(
    tmp_path, script: str, last_step: str, reason: Any, seen: int
) -> None:
    api, matter = _room(tmp_path, script, last_step)
    service = api.service
    before = _tables(service, matter)
    status, answer = _post(api, APPROVER_LEAD, matter, "reopen_review", reason=reason)
    assert (status, answer["error"]) == (409, "transition_blocked"), answer
    detail = f"the reason has {seen} visible characters; at least 20 are needed"
    assert answer["message"] == (
        f"reopen_review refused; missing evidence: reopening_reason_recorded: {detail}"
    )
    assert answer["evidence"] == [
        {
            "name": "reopening_reason_recorded",
            "ok": False,
            "detail": detail,
            "requirement": EVIDENCE["reopening_reason_recorded"],
        }
    ]
    after = _tables(service, matter)
    assert [e["event_type"] for e in after.pop("events")][-1] == "command_refused"
    before.pop("events")
    assert after == before


def test_a_reason_of_twenty_visible_characters_is_taken_and_kept_as_typed(tmp_path) -> None:
    api, matter = _room(tmp_path, *READY[:2])
    typed = "  abcdefghij \n\t klmnopqrs​  "
    _do(api, APPROVER_LEAD, matter, "reopen_review", reason=typed)
    # Kept as typed, with runs of whitespace collapsed to one space, as the other reasons.
    [event] = [
        e for e in _tables(api.service, matter)["events"] if e["event_type"] == "review_reopened"
    ]
    assert event["note"] == "abcdefghij klmnopqrs​"


@pytest.mark.parametrize("white", ["\t", "\n", "\r"], ids=["tab", "line feed", "carriage return"])
def test_a_tab_a_line_feed_and_a_carriage_return_count_as_a_space_does(
    tmp_path, white: str
) -> None:
    # They are control characters, and whitespace: the three that stay counted, as one
    # character for a run of them, and kept as one space. So it was before 2026-12-08.
    api, matter = _room(tmp_path, *READY[:2])
    status, answer = _post(
        api, APPROVER_LEAD, matter, "reopen_review", reason=f"abcdefghi{white * 3}klmnopqrs"
    )
    assert (status, answer["message"].rsplit(": ", 1)[1]) == (
        409,
        "the reason has 19 visible characters; at least 20 are needed",
    )
    _do(api, APPROVER_LEAD, matter, "reopen_review", reason=f"abcdefghij{white}klmnopqrs")
    event = _tables(api.service, matter)["events"][-1]
    assert (event["event_type"], event["note"]) == ("review_reopened", TWENTY)


def test_the_reason_has_to_be_given(tmp_path) -> None:
    # A command without its argument is answered as every command with a missing argument.
    api, matter = _room(tmp_path, *READY[:2])
    before = _tables(api.service, matter)
    status, answer = _post(api, APPROVER_LEAD, matter, "reopen_review")
    assert (status, answer["error"]) == (422, "invalid_command"), answer
    assert answer["message"].startswith("invalid arguments for reopen_review: ")
    status, answer = _post(api, APPROVER_LEAD, matter, "reopen_review", note=REASON)
    assert (status, answer["error"]) == (422, "invalid_command"), answer
    assert _tables(api.service, matter) == before


# A reason nobody can read does not count as a reason (ADR 0010, third note of 2026-12-08).
# None of these is drawn as anything a reader can read: a control character, a braille
# blank, an object replacement character and a private-use code point, the last at each
# end of its three ranges. Until that day each was counted as a visible character, and the
# test below took a reason of 20 of them for each of the four commands, as a known limit.
NOBODY_READS = [
    pytest.param("\u0001", id="a C0 control character"),
    pytest.param("\u001b", id="escape"),
    pytest.param("\u007f", id="delete"),
    pytest.param("\u0080", id="the first C1 control character"),
    pytest.param("\u009f", id="the last C1 control character"),
    pytest.param("\u2800", id="a braille blank"),
    pytest.param("\ufffc", id="an object replacement character"),
    pytest.param("\ue000", id="private use, U+E000"),
    pytest.param("\uf8ff", id="private use, U+F8FF"),
    pytest.param("\U000f0000", id="private use, U+F0000"),
    pytest.param("\U000ffffd", id="private use, U+FFFFD"),
    pytest.param("\U00100000", id="private use, U+100000"),
    pytest.param("\U0010fffd", id="private use, U+10FFFD"),
]
# What remains of that limit: an unassigned code point and a combining mark are counted as
# before, because leaving them out would need the Unicode tables of the Python version.
STILL_COUNTED = [
    pytest.param("\u0378", id="an unassigned code point"),
    pytest.param("\U000ffffe", id="a noncharacter beside the private-use ones"),
    pytest.param("\u0301", id="a combining mark"),
]


def _refused_and_nothing_written(
    api: PilotApi, matter: str, command: str, **args: Any
) -> tuple[int, str, str]:
    """The answer to a refused command. It leaves no row but the log of a refusal, which a
    command refused with 409 leaves on the chain of the matter and one answered 422 does
    not."""

    before = _tables(api.service, matter)
    status, answer = _post(api, OWNER, matter, command, **args)
    after = _tables(api.service, matter)
    logged, was = after.pop("events"), before.pop("events")
    assert after == before
    assert logged[: len(was)] == was
    assert [e["event_type"] for e in logged[len(was) :]] == ["command_refused"] * (status == 409)
    return status, answer["error"], answer["message"]


@pytest.mark.parametrize("character", NOBODY_READS)
def test_a_reason_nobody_can_read_is_not_taken(tmp_path, character: str) -> None:
    reason = character * 20
    nothing = "the reason has 0 visible characters; at least 20 are needed"
    # `reopen_review` leaves the final approval standing, and the matter where it is.
    api, matter = _room(tmp_path / "approved", *READY[:2])
    assert _refused_and_nothing_written(api, matter, "reopen_review", reason=reason) == (
        409,
        "transition_blocked",
        f"reopen_review refused; missing evidence: reopening_reason_recorded: {nothing}",
    )
    view = _view(api, OWNER, matter)
    approvals = [d for d in view["decisions"] if d["kind"] == "final_approval"]
    assert approvals and all(d["invalidated_at"] is None for d in approvals)
    assert view["matter"]["state"] == "ready_for_delivery"
    # `withdraw` does not close the matter on it.
    assert _refused_and_nothing_written(api, matter, "withdraw", note=reason) == (
        422,
        "invalid_command",
        "withdrawal reason must be at least 20 visible characters",
    )
    assert state(api.service, matter) == "ready_for_delivery"
    # Neither do `decline` and `mark_duplicate`.
    api, matter = _room(tmp_path / "in triage", "routine", "A02")
    other = run_until(api.service, "specialist-revision", "B04")
    for command, args in (
        ("decline", {}),
        ("mark_duplicate", {"original_matter_id": other}),
    ):
        assert _refused_and_nothing_written(api, matter, command, reason=reason, **args) == (
            409,
            "transition_blocked",
            f"{command} refused; missing evidence: closure_reason_recorded: {nothing}",
        )
        assert state(api.service, matter) == "triage"
    # One character too few is not made up by it, wherever it stands.
    api, matter = _room(tmp_path / "short", *READY[:2])
    for short in (
        TWENTY[:-1] + character,
        character + TWENTY[:-1],
        f"abcdefghi{character}jklmnopqrs",
    ):
        status, _, message = _refused_and_nothing_written(
            api, matter, "reopen_review", reason=short
        )
        assert (status, message.rsplit(": ", 1)[1]) == (
            409,
            "the reason has 19 visible characters; at least 20 are needed",
        ), short


@pytest.mark.parametrize("character", NOBODY_READS)
def test_twenty_characters_a_reader_sees_are_taken_with_such_a_character_among_them(
    tmp_path, character: str
) -> None:
    # Only the count changed. The reason is kept as it was typed, such a character included.
    typed = f"{character}abcdefghij{character * 3} klmnopqrs{character}"
    api, matter = _room(tmp_path, *READY[:2])
    view = _do(api, OWNER, matter, "reopen_review", reason=typed)
    assert view["matter"]["state"] == "review"
    event = _tables(api.service, matter)["events"][-1]
    assert (event["event_type"], event["actor_id"], event["note"]) == (
        "review_reopened",
        OWNER,
        typed,
    )


@pytest.mark.parametrize("character", STILL_COUNTED)
def test_what_remains_of_the_limit_a_reason_of_such_characters_is_taken(
    tmp_path, character: str
) -> None:
    reason = character * 20

    def kept(api: PilotApi, matter: str) -> str:
        # The event of the command keeps the reason as it was typed, with the actor.
        event = _tables(api.service, matter)["events"][-1]
        assert (event["actor_id"], event["note"]) == (OWNER, reason)
        return str(event["event_type"])

    # `reopen_review` cancels the final approval on it.
    api, matter = _room(tmp_path / "reopened", *READY[:2])
    view = _do(api, OWNER, matter, "reopen_review", reason=reason)
    assert view["matter"]["state"] == "review"
    approvals = [d for d in view["decisions"] if d["kind"] == "final_approval"]
    assert approvals and all(d["invalidated_at"] is not None for d in approvals)
    assert kept(api, matter) == "review_reopened"
    # `withdraw`, `decline` and `mark_duplicate` close a matter on it.
    api, matter = _room(tmp_path / "withdrawn", *READY[:2])
    assert _do(api, OWNER, matter, "withdraw", note=reason)["matter"]["state"] == "closed"
    assert kept(api, matter) == "matter_withdrawn"
    api, matter = _room(tmp_path / "declined", "routine", "A02")
    assert _do(api, OWNER, matter, "decline", reason=reason)["matter"]["state"] == "declined"
    assert kept(api, matter) == "matter_declined"
    api, matter = _room(tmp_path / "duplicate", "routine", "A02")
    other = run_until(api.service, "specialist-revision", "B04")
    view = _do(api, OWNER, other, "mark_duplicate", original_matter_id=matter, reason=reason)
    assert view["matter"]["state"] == "duplicate"
    assert kept(api, other) == "matter_marked_duplicate"


# -- the approval, the sign-offs and the package ------------------------------------------


def test_reopening_does_to_the_approval_what_a_revision_request_does(tmp_path) -> None:
    # Two copies of one matter that is ready for delivery, with an open note. In one a
    # revision is requested on the note, in the other the review is reopened. The final
    # approval is cancelled in both, the specialist sign-off is left in both, and the
    # package is no longer offered in both. The assessment is no longer approved in
    # either. Only the words differ: a revision was requested in the one and none in the
    # other.
    results = {}
    for command in ("request_revision", "reopen_review"):
        api, matter = _room(tmp_path / command, "specialist-revision", "B41")
        service = api.service
        note = _do(api, APPROVER_GC, matter, "comment", body="A note before approval.", **SECTION)
        note_id = note["comments"][-1]["comment_id"]
        _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
        _do(api, OWNER, matter, "prepare_delivery")
        assert _view(api, OWNER, matter)["package"] == {"may_open": True, "reason": None}
        files = _files(service, matter)
        if command == "request_revision":
            args: dict[str, Any] = {"comment_ids": [note_id], "note": REASON}
        else:
            args = {"reason": REASON}
        view = _do(api, APPROVER_GC, matter, command, **args)
        decisions = {
            (d["kind"], d["version"]): (d["invalidated_at"] is None, d["invalidated_reason"])
            for d in view["decisions"]
            if d["kind"] in {"final_approval", "specialist_signoff"} and d["version"] == 3
        }
        assert _files(service, matter) == files
        status, answer = _package(api, REQUESTER, matter)
        assert status == 403
        results[command] = {
            "state": view["matter"]["state"],
            "decisions": decisions,
            "assessment": (
                view["assessment"]["review_state"],
                view["assessment"]["export_allowed"],
            ),
            "package": view["package"],
            "route": answer["message"],
            "manifests": len(view["manifests"]),
        }
    assert results["request_revision"] == {
        "state": "revision_requested",
        "decisions": {
            ("specialist_signoff", 3): (True, None),
            ("final_approval", 3): (False, f"revision requested by {APPROVER_GC}"),
        },
        "assessment": ("revision_requested", False),
        "package": {"may_open": False, "reason": CHANGED},
        "route": CHANGED,
        "manifests": 2,
    }
    assert results["reopen_review"] == {
        "state": "review",
        "decisions": {
            ("specialist_signoff", 3): (True, None),
            ("final_approval", 3): (False, f"review reopened by {APPROVER_GC}"),
        },
        "assessment": ("needs_review", False),
        "package": {"may_open": False, "reason": REOPENED},
        "route": REOPENED,
        "manifests": 2,
    }
    assert (PACKAGE_CHANGED, PACKAGE_REVIEW_REOPENED) == (CHANGED, REOPENED)


def test_a_prepared_package_is_no_longer_offered_and_says_why(tmp_path) -> None:
    api, matter = _room(tmp_path, *READY[:2])
    service = api.service
    readers = (REQUESTER, OWNER, APPROVER_LEAD)
    for actor in readers:
        assert _package(api, actor, matter)[0] == 200
    files, manifests = _files(service, matter), _tables(service, matter)["deliverable_manifests"]

    _do(api, OWNER, matter, "reopen_review", reason=REASON)

    events = event_types(service, matter)
    for actor in readers:
        status, answer = _package(api, actor, matter)
        assert (status, answer["error"], answer["message"]) == (403, "permission_denied", REOPENED)
        assert _view(api, actor, matter)["package"] == {"may_open": False, "reason": REOPENED}
    # The requester's view lists no delivery, reads "In review", and does not hold the
    # reason the reviewer typed. The acceptance is not open.
    told = _view(api, REQUESTER, matter)
    assert told["delivery"] == []
    assert (told["requester_status"]["stage"], told["requester_status"]["your_action"]) == (
        "in_review",
        "No action needed from you.",
    )
    assert _told(api, matter) == TOLD_IN_REVIEW
    assert REASON not in json.dumps(told)
    status, answer = _post(api, REQUESTER, matter, "accept_delivery", note=ACCEPTANCE)
    assert (status, answer["error"]) == (409, "transition_blocked")
    assert "accept_delivery is not allowed from state review" in answer["message"]
    # The stored manifest and every file of the package stay, and asking records nothing.
    assert _files(service, matter) == files
    assert _tables(service, matter)["deliverable_manifests"] == manifests
    assert event_types(service, matter)[: len(events)] == events


def test_the_reopening_is_not_written_where_its_answer_cannot_be_read(tmp_path) -> None:
    # As every command, it answers with the matter as its actor sees it afterwards, read
    # before the command is committed. A stored row that view cannot read stops it, and
    # the approval, the assessment and the package are as they were.
    api, matter = _room(tmp_path, *READY[:2])
    service = api.service
    with service.store.transaction() as connection:
        rowid, stored = connection.execute(
            "SELECT rowid, body FROM deliverable_manifests WHERE matter_id = ?", (matter,)
        ).fetchone()
        connection.execute(
            "UPDATE deliverable_manifests SET body = ? WHERE rowid = ?", (stored[:40], rowid)
        )
    before = _tables(service, matter)
    status, answer = _post(api, APPROVER_LEAD, matter, "reopen_review", reason=REASON)
    assert (status, answer["error"]) == (422, "invalid_command"), answer
    assert answer["message"].startswith(
        f"a manifest of matter {matter} cannot be read from the store: "
    )
    assert _tables(service, matter) == before
    assert state(service, matter) == "ready_for_delivery"
    # The row put back, the command is taken.
    with service.store.transaction() as connection:
        connection.execute(
            "UPDATE deliverable_manifests SET body = ? WHERE rowid = ?", (stored, rowid)
        )
    _do(api, APPROVER_LEAD, matter, "reopen_review", reason=REASON)
    assert state(service, matter) == "review"


def test_a_matter_with_no_package_gives_no_reason_for_one(tmp_path) -> None:
    api, matter = _room(tmp_path, *APPROVED[:2])
    _do(api, APPROVER_LEAD, matter, "reopen_review", reason=REASON)
    for actor in (REQUESTER, OWNER, APPROVER_LEAD):
        assert _view(api, actor, matter)["package"] == {"may_open": False, "reason": None}
        status, answer = _package(api, actor, matter)
        assert (status, answer["message"]) == (
            403,
            "no approved delivery package exists for this matter",
        )


def test_the_package_line_follows_what_cancelled_the_approval_of_that_package(tmp_path) -> None:
    # The reason names the reopening where the reopening is what took the matter out of
    # the delivery of its latest package. Where a revision request or a new version did,
    # the matter changed before any reopening, and the sentence stays as it was.
    step = tuple[str, str, dict[str, Any]]

    def reason_after(folder: str, *steps: step) -> str | None:
        api, matter = _room(tmp_path / folder, "routine", "A06")
        note = _do(api, OWNER, matter, "comment", body="A note before approval.", **SECTION)
        note_id = note["comments"][-1]["comment_id"]
        _continue(api.service, "routine", "A06", "A12")
        for actor, command, args in steps:
            if command == "request_revision":
                args = {**args, "comment_ids": [note_id]}
            if command in {"respond_comment", "resolve_comment"}:
                args = {**args, "comment_id": note_id}
            _do(api, actor, matter, command, **args)
        reason: str | None = _view(api, OWNER, matter)["package"]["reason"]
        return reason

    reopen: step = (APPROVER_LEAD, "reopen_review", {"reason": REASON})
    approve: step = (APPROVER_LEAD, "approve", {"note": APPROVAL})
    revise: step = (
        APPROVER_LEAD,
        "request_revision",
        {"note": "Answer the note before delivery."},
    )
    back: tuple[step, ...] = (
        (OWNER, "respond_comment", {"body": "Answered; nothing changes."}),
        (OWNER, "submit_revision", {"note": "The note is answered."}),
        (APPROVER_LEAD, "resume_review", {}),
    )
    amend: step = (
        REQUESTER,
        "amend_matter",
        {"reason": "The date moved.", "facts": {"signature_target_date": "2026-12-15"}},
    )
    resolve: step = (
        OWNER,
        "resolve_comment",
        {"resolution": "Read and noted; nothing changes."},
    )
    assert reason_after("reopened", reopen) == REOPENED
    # Still so once the review goes on: a new approval, a comment resolved, a new version.
    assert reason_after("then-approved", reopen, approve) == REOPENED
    assert reason_after("then-resolved", reopen, resolve) == REOPENED
    assert reason_after("then-amended", reopen, amend) == REOPENED
    assert reason_after("reopened-twice", reopen, approve, reopen) == REOPENED
    # A comment resolved after the package ended its delivery while the matter stayed
    # ready for delivery. The reopening then cancels the approval in the decision record.
    assert reason_after("resolved", resolve) == CHANGED
    assert reason_after("resolved-then-reopened", resolve, reopen) == REOPENED
    # A revision request or a new version came first: the sentence is the one it was.
    assert reason_after("revised", revise) == CHANGED
    assert reason_after("revised-then-reopened", revise, *back, approve, reopen) == CHANGED
    assert reason_after("amended", amend) == CHANGED
    assert reason_after("amended-then-reopened", amend, back[2], approve, reopen) == CHANGED
    # With two packages the latest one is asked, and what happened before it was prepared
    # does not count: the first package was left by the reopening and the second by a
    # revision request, and the other way round.
    prepare: step = (OWNER, "prepare_delivery", {})
    assert reason_after("second-revised", reopen, approve, prepare, revise) == CHANGED
    assert reason_after("second-reopened", revise, *back, approve, prepare, reopen) == REOPENED


def _continue(service: PilotService, scenario_id: str, after: str, last: str) -> None:
    """Run the scripted steps that follow ``after``, up to and including ``last``."""

    script = scenario(scenario_id)
    ids = [step.get("id") for step in script["steps"]]
    runner = ScenarioRunner(service)
    for step in script["steps"][ids.index(after) + 1 : ids.index(last) + 1]:
        if not step.get("restart"):
            record = runner.run_step(script, step)
            assert record["passed"], record


# -- whether or not the approval still counts ---------------------------------------------


@pytest.mark.parametrize("last_step", ["A11", "A12"], ids=["approved", "ready for delivery"])
def test_a_note_resolved_after_the_approval_no_longer_needs_a_revision_request(
    tmp_path, last_step: str
) -> None:
    # The case the command was decided for. A note was open when the approval was given
    # and is resolved afterwards. The approval ended for good, and nothing has to be
    # revised. Until 2026-12-07 a reviewer had to reopen the note or write a comment, request
    # a revision on it, and the matter owner had to answer and submit before the review
    # was resumed.
    api, matter = _room(tmp_path, "routine", "A06")
    service = api.service
    note = _do(api, OWNER, matter, "comment", body="A note to read before delivery.", **SECTION)
    note_id = note["comments"][-1]["comment_id"]
    _continue(service, "routine", "A06", last_step)
    _do(api, OWNER, matter, "resolve_comment", comment_id=note_id, resolution="Read and noted.")
    assert _told(api, matter)[0] == "In review"
    left = state(service, matter)
    owner = _view(api, OWNER, matter)
    if left == "approved":
        [gate] = [a for a in owner["allowed"] if a["command"] == "prepare_delivery"]
        assert [e["ok"] for e in gate["evidence"]] == [False]
    else:
        assert owner["package"] == {"may_open": False, "reason": CHANGED}
    # A revision request has no open comment to name.
    status, answer = _post(
        api, APPROVER_LEAD, matter, "request_revision", comment_ids=[note_id], note=REASON
    )
    assert (status, answer["error"]) == (409, "transition_blocked")
    assert f"not an open comment on this matter: {note_id}" in answer["message"]

    # One command, and the approval is open.
    _do(api, APPROVER_LEAD, matter, "reopen_review", reason="The note is resolved; approve again.")
    assert state(service, matter) == "review"
    view = _do(api, APPROVER_LEAD, matter, "approve", note=APPROVAL)
    assert view["matter"]["state"] == "approved"
    assert _told(api, matter)[0] == "Approved"
    _do(api, OWNER, matter, "prepare_delivery")
    assert _told(api, matter)[0] == "Ready for you"
    assert _view(api, REQUESTER, matter)["package"] == {"may_open": True, "reason": None}
    # No revision was requested on the way, and no comment was written or reopened.
    since = event_types(service, matter)
    since = since[len(since) - 1 - since[::-1].index("comment_resolved") :]
    assert since == [
        "comment_resolved",
        *(["command_refused"]),
        "review_reopened",
        "approved",
        "delivery_package_prepared",
    ]


@pytest.mark.parametrize("last_step", ["A11", "A12"], ids=["approved", "ready for delivery"])
def test_another_final_approver_reopens_the_review_and_approves(tmp_path, last_step: str) -> None:
    # Another final approver was assigned in place of the one who approved, so the approval
    # no longer counts, and a new approver cannot approve from either state. The new
    # approver reopens the review and gives the approval there.
    api, matter = _room(tmp_path, "routine", last_step)
    service = api.service
    _do(api, OWNER, matter, "assign", role="final_approver", assignee_id=APPROVER_GC)
    assert _told(api, matter)[0] == "In review"
    status, answer = _post(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert (status, answer["error"]) == (409, "transition_blocked")
    # The earlier approver is no longer on the matter and cannot reopen its review.
    status, answer = _post(api, APPROVER_LEAD, matter, "reopen_review", reason=REASON)
    assert (status, answer["error"]) == (403, "permission_denied")

    _do(api, APPROVER_GC, matter, "reopen_review", reason=REASON)
    view = _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    approvals = [d for d in view["decisions"] if d["kind"] == "final_approval"]
    assert [(d["actor_id"], d["invalidated_reason"]) for d in approvals] == [
        (APPROVER_LEAD, f"review reopened by {APPROVER_GC}"),
        (APPROVER_GC, None),
    ]
    assert _told(api, matter)[0] == "Approved"
    _do(api, OWNER, matter, "prepare_delivery")
    assert _told(api, matter)[0] == "Ready for you"
    assert state(service, matter) == "ready_for_delivery"


def test_in_review_the_existing_commands_apply_after_a_reopening(tmp_path) -> None:
    # A change is decided again, which makes the approval a new one on another reviewed
    # state; the specialist signs off again; a revision is requested, answered and
    # submitted; and the final approval is given.
    api, matter = _room(tmp_path, *READY_WITH_A_SPECIALIST[:2])
    service = api.service
    reviewed = _view(api, OWNER, matter)["version"]["review_hash"]
    _do(api, SPECIALIST, matter, "reopen_review", reason=REASON)

    [change] = [c for c in _view(api, OWNER, matter)["changes"] if c["rule_id"] == "audit-right"]
    _do(
        api,
        OWNER,
        matter,
        "decide_change",
        change_id=change["id"],
        outcome="rejected",
        reason="The customer's audit right is kept after all, as agreed with security.",
    )
    assert _view(api, OWNER, matter)["version"]["review_hash"] != reviewed
    _do(
        api, SPECIALIST, matter, "specialist_signoff", note="No privacy objection on a second look."
    )
    note = _do(
        api, APPROVER_GC, matter, "comment", body="Say why the audit right is kept.", **SECTION
    )
    note_id = note["comments"][-1]["comment_id"]
    _do(api, APPROVER_GC, matter, "request_revision", comment_ids=[note_id], note=REASON)
    assert state(service, matter) == "revision_requested"
    _do(api, OWNER, matter, "respond_comment", comment_id=note_id, body="Security agreed to it.")
    _do(api, OWNER, matter, "submit_revision", note="The note is answered in full.")
    _do(api, APPROVER_GC, matter, "resume_review")
    _do(
        api,
        APPROVER_GC,
        matter,
        "resolve_comment",
        comment_id=note_id,
        resolution="Answered in full.",
    )
    view = _do(api, APPROVER_GC, matter, "approve", note=APPROVAL)
    assert view["matter"]["state"] == "approved"
    # The matter left the delivery of its package by the reopening, and the package line
    # goes on saying so through everything that followed.
    assert view["package"] == {"may_open": False, "reason": REOPENED}
    _do(api, OWNER, matter, "prepare_delivery")
    assert _view(api, REQUESTER, matter)["package"] == {"may_open": True, "reason": None}


def test_a_reviewer_reopens_the_review_while_the_approval_still_counts(tmp_path) -> None:
    # Nothing ended the approval: the package may be opened and could be accepted. A
    # reviewer has another reason to look again before delivery, and the command is open.
    api, matter = _room(tmp_path, *READY[:2])
    assert _view(api, REQUESTER, matter)["package"] == {"may_open": True, "reason": None}
    assert _told(api, matter)[0] == "Ready for you"
    _do(api, OWNER, matter, "reopen_review", reason=REASON)
    assert _told(api, matter) == TOLD_IN_REVIEW


# -- a new approval and a new package ------------------------------------------------------


@pytest.mark.parametrize(
    ("script", "last_step", "approver"),
    [READY, READY_WITH_A_SPECIALIST],
    ids=["routine", "with a specialist"],
)
def test_a_new_approval_and_a_new_package_follow_from_review(
    tmp_path, script: str, last_step: str, approver: str
) -> None:
    api, matter = _room(tmp_path, script, last_step)
    service = api.service
    first = _tables(service, matter)["deliverable_manifests"][-1]
    first_folder = json.loads(first["body"])["folder"]
    first_files = _files(service, matter)
    version = _view(api, OWNER, matter)["matter"]["current_version"]

    _do(api, approver, matter, "reopen_review", reason=REASON)
    # In review the existing commands apply: a comment is written and resolved, and the
    # approval is given on the reviewed state as it then is.
    written = _do(
        api, approver, matter, "comment", body="Read again; nothing to change.", **SECTION
    )
    _do(
        api,
        approver,
        matter,
        "resolve_comment",
        comment_id=written["comments"][-1]["comment_id"],
        resolution="Nothing to change.",
    )
    view = _do(api, approver, matter, "approve", note=APPROVAL)
    assert view["matter"]["state"] == "approved"
    approvals = [d for d in view["decisions"] if d["kind"] == "final_approval"]
    assert [(d["version"], d["invalidated_reason"]) for d in approvals] == [
        (version, f"review reopened by {approver}"),
        (version, None),
    ]
    assert view["assessment"]["review_state"] == "approved"
    assert view["assessment"]["export_allowed"] is True
    assert _told(api, matter)[0] == "Approved"
    assert _listed_and_told(api, matter) == ("approved", "Approved")
    # The first package is still the latest one stored, and it is not offered.
    assert view["package"] == {"may_open": False, "reason": REOPENED}
    assert _view(api, REQUESTER, matter)["delivery"] == []

    _do(api, OWNER, matter, "prepare_delivery")
    # The new package has a folder of its own beside the first, which is as it was.
    second = _tables(service, matter)["deliverable_manifests"][-1]
    folder = json.loads(second["body"])["folder"]
    assert (first_folder, folder) == (
        f"{matter}/v{version}/delivery",
        f"{matter}/v{version}/delivery-2",
    )
    files = _files(service, matter)
    assert {name: data for name, data in files.items() if name in first_files} == first_files
    page = (service.export_root / folder / "customer-package.html").read_text(encoding="utf-8")
    # The route serves the new package to every reader, the requester's view lists its
    # manifest and no other, and the status and the list say that it is ready.
    readers = [REQUESTER, OWNER, approver]
    for actor in readers:
        status, served = _package(api, actor, matter)
        assert (status, served) == (200, page)
        assert _view(api, actor, matter)["package"] == {"may_open": True, "reason": None}
    told = _view(api, REQUESTER, matter)
    assert [(m["manifest_id"], m["folder"]) for m in told["delivery"]] == [
        (second["manifest_id"], folder)
    ]
    assert _told(api, matter)[0] == "Ready for you"
    assert _listed_and_told(api, matter) == ("ready_for_delivery", "Ready for you")
    owner = _view(api, OWNER, matter)
    assert [m["folder"] for m in owner["manifests"] if m["kind"] == "delivery_package"] == [
        first_folder,
        folder,
    ]

    # The requester accepts the new delivery, and the package stays open afterwards.
    closed = _do(api, REQUESTER, matter, "accept_delivery", note=ACCEPTANCE)
    assert (closed["matter"]["state"], closed["matter"]["closed_outcome"]) == (
        "closed",
        "delivered_locally_and_accepted",
    )
    assert _package(api, REQUESTER, matter) == (200, page)
    assert _listed_and_told(api, matter) == ("closed", "Closed: delivered locally and accepted")
    assert _view(api, OWNER, matter)["audit_chain"]["verified"] is True


# -- not open elsewhere --------------------------------------------------------------------


def _withdrawn(tmp_path: Path) -> tuple[PilotApi, str]:
    api, matter = _room(tmp_path, *READY[:2])
    _do(api, OWNER, matter, "withdraw", note="The customer paused the deal for now.")
    return api, matter


def _declined(tmp_path: Path) -> tuple[PilotApi, str]:
    api, matter = _room(tmp_path, "routine", "A02")
    _do(api, OWNER, matter, "decline", reason="Not a matter for this pilot, as agreed.")
    return api, matter


def _duplicate(tmp_path: Path) -> tuple[PilotApi, str]:
    api, matter = _room(tmp_path, "routine", "A02")
    other = run_until(api.service, "specialist-revision", "B04")
    _do(
        api,
        OWNER,
        other,
        "mark_duplicate",
        original_matter_id=matter,
        reason="The same draft was sent in twice.",
    )
    return api, other


ELSEWHERE = [
    # Before triage is completed the reviewers are not on the matter.
    pytest.param(("routine", "A01"), "intake", 403, "is not assigned to matter", id="intake"),
    pytest.param(("routine", "A02"), "triage", 403, "is not assigned to matter", id="triage"),
    pytest.param(
        ("routine", "A04"),
        "assignment",
        409,
        "reopen_review is not allowed from state assignment",
        id="assignment",
    ),
    pytest.param(
        ("routine", "A10"),
        "review",
        409,
        "reopen_review is not allowed from state review",
        id="review",
    ),
    pytest.param(
        ("specialist-revision", "B28"),
        "revision_requested",
        409,
        "reopen_review is not allowed from state revision_requested",
        id="revision requested",
    ),
    pytest.param(
        ("specialist-revision", "B37"),
        "revised",
        409,
        "reopen_review is not allowed from state revised",
        id="revised",
    ),
    # After a delivery was accepted, and in every other final state.
    pytest.param(("routine", "A13"), "closed", 409, "the matter is closed", id="accepted"),
    pytest.param(_withdrawn, "closed", 409, "the matter is closed", id="withdrawn"),
    pytest.param(_declined, "declined", 409, "the matter is closed (declined)", id="declined"),
    pytest.param(_duplicate, "duplicate", 409, "the matter is closed (duplicate)", id="duplicate"),
]


@pytest.mark.parametrize(("where", "in_state", "status", "why"), ELSEWHERE)
def test_the_command_is_not_open_in_any_other_state(
    tmp_path, where: Any, in_state: str, status: int, why: str
) -> None:
    api, matter = where(tmp_path) if callable(where) else _room(tmp_path, *where)
    service = api.service
    assert state(service, matter) == in_state
    before = _tables(service, matter)
    answered, answer = _post(api, OWNER, matter, "reopen_review", reason=REASON)
    assert answered == status, answer
    assert answer["error"] == ("transition_blocked" if status == 409 else "permission_denied")
    assert why in answer["message"]
    after = _tables(service, matter)
    assert after.pop("events")[-1]["event_type"] == "command_refused"
    before.pop("events")
    assert after == before
    assert state(service, matter) == in_state
    # No view offers it there.
    if status == 409 and in_state not in {"closed", "declined", "duplicate"}:
        allowed = [item["command"] for item in _view(api, OWNER, matter)["allowed"]]
        assert "reopen_review" not in allowed


@pytest.mark.parametrize(("where", "in_state", "status", "why"), ELSEWHERE)
def test_in_another_state_the_requester_reads_the_state_and_an_outsider_does_not(
    tmp_path, where: Any, in_state: str, status: int, why: str
) -> None:
    # The requester is on the matter from the start, in none of the three roles. In a state
    # the command is not open in they are answered as a reviewer on the matter is: 409 with
    # the state. In the two states it is open in they are answered 403 with their role
    # (`test_nobody_else_reopens_the_review`). An actor who is not on the matter is answered
    # 403 in every state and is not told the state.
    api, matter = where(tmp_path) if callable(where) else _room(tmp_path, *where)
    assert state(api.service, matter) == in_state
    answered, answer = _post(api, REQUESTER, matter, "reopen_review", reason=REASON)
    assert (answered, answer["error"]) == (409, "transition_blocked"), answer
    told = why if status == 409 else f"reopen_review is not allowed from state {in_state}"
    assert answer["message"] == f"reopen_review refused; missing evidence: state: {told}"
    answered, answer = _post(api, OTHER_OWNER, matter, "reopen_review", reason=REASON)
    assert (answered, answer["error"]) == (403, "permission_denied"), answer
    assert answer["message"] == f"{OTHER_OWNER} is not assigned to matter {matter}"
    assert state(api.service, matter) == in_state


def test_every_state_is_one_the_command_is_open_in_or_one_it_is_tried_in() -> None:
    open_in = {t.source for t in TRANSITIONS if t.command == "reopen_review"}
    assert open_in == {"approved", "ready_for_delivery"}
    tried = {case.values[1] for case in ELSEWHERE}
    assert open_in | tried == set(STATES)


# -- the transition table and the room ----------------------------------------------------


def test_the_transition_table_has_the_command_from_the_two_states_and_no_other() -> None:
    rows = [t for t in TRANSITIONS if t.command == "reopen_review"]
    assert [(t.source, t.target, t.roles, t.evidence) for t in rows] == [
        ("approved", "review", REVIEWERS, ("reopening_reason_recorded",)),
        ("ready_for_delivery", "review", REVIEWERS, ("reopening_reason_recorded",)),
    ]
    # It is open to the roles that may request a revision, from the same two states.
    for source in ("approved", "ready_for_delivery"):
        revision_request = find_transition(source, "request_revision")
        reopening = find_transition(source, "reopen_review")
        assert revision_request is not None and reopening is not None
        assert reopening.roles == revision_request.roles
    assert find_transition("review", "reopen_review") is None
    assert EVIDENCE["reopening_reason_recorded"] == (
        "A reason of at least 20 visible characters is recorded for reopening the review."
    )
    described = [r for r in describe_transitions() if r["command"] == "reopen_review"]
    assert described == [
        {
            "from": source,
            "to": "review",
            "command": "reopen_review",
            "roles": list(REVIEWERS),
            "evidence": ["reopening_reason_recorded"],
        }
        for source in ("approved", "ready_for_delivery")
    ]
    # The command list of the service has it, so the API and the scripts can run it.
    assert "reopen_review" in PilotService.COMMANDS
    assert PilotService.COMMANDS.index("reopen_review") == (
        PilotService.COMMANDS.index("request_revision") + 1
    )
    # The event it writes is a command on the timeline: the reopening itself is no row
    # of the decision record, which the legend says every decision is.
    assert EVENT_CLASSES["review_reopened"] == "command"


@pytest.mark.parametrize(
    ("script", "last_step", "approver", "others"),
    [
        (*APPROVED, ["request_revision", "reopen_review", "prepare_delivery"]),
        (*READY, ["request_revision", "reopen_review", "accept_delivery"]),
    ],
    ids=["approved", "ready for delivery"],
)
def test_the_room_offers_the_command_beside_the_revision_request(
    tmp_path, script: str, last_step: str, approver: str, others: list[str]
) -> None:
    api, matter = _room(tmp_path, script, last_step)
    for actor in (OWNER, approver):
        allowed = _view(api, actor, matter)["allowed"]
        assert [item["command"] for item in allowed] == others
        [item] = [a for a in allowed if a["command"] == "reopen_review"]
        # The reason is the caller's input, so the room lists no evidence before it is
        # typed, as for a revision request.
        assert item == {
            "command": "reopen_review",
            "target": "review",
            "roles": list(REVIEWERS),
            "evidence": [],
        }
        [revise] = [a for a in allowed if a["command"] == "request_revision"]
        assert (revise["roles"], revise["evidence"]) == (item["roles"], [])
    # A requester's view has no list of commands.
    assert "allowed" not in _view(api, REQUESTER, matter)


def test_the_timeline_shows_the_reopening_and_the_approval_it_set_aside(tmp_path) -> None:
    api, matter = _room(tmp_path, *READY[:2])
    view = _do(api, APPROVER_LEAD, matter, "reopen_review", reason=REASON)
    [group] = view["timeline"]["groups"]
    shown = group["events"][-1]
    assert (shown["event_type"], shown["class"], shown["actor_id"], shown["note"]) == (
        "review_reopened",
        "command",
        APPROVER_LEAD,
        REASON,
    )
    assert shown["payload"] == {
        "version": 1,
        "from_state": "ready_for_delivery",
        "approvals_withdrawn": 1,
    }
    assert group["set_aside"] == [
        {
            "kind": "final_approval",
            "target_id": None,
            "outcome": "approved",
            "actor_id": APPROVER_LEAD,
            "invalidated_reason": f"review reopened by {APPROVER_LEAD}",
        }
    ]


# -- the parent ledger and the shared contract ------------------------------------------


def _scripted(
    service: PilotService, actor: str, matter: str, command: str, at: str, **args: Any
) -> None:
    """One command at a scripted time with ten minutes of effort, as a scenario step gives it."""

    service.execute(
        actor,
        matter,
        command,
        revision(service, matter),
        args,
        Stamp(fixture_at=at, effort_minutes=10),
    )


def _ledger(service: PilotService, matter: str) -> list[tuple[str, str, int | None]]:
    _, ledger = to_parent_ledger(service.store)
    return [
        (e["event_type"], e["occurred_at_utc"], e.get("effort_minutes"))
        for e in ledger["events"]
        if e["request_id"] == matter
    ]


def _tower_row(service: PilotService, matter: str) -> dict[str, Any]:
    [row] = [
        r for r in build_parent_outcome_view(service.store)["requests"] if r["request_id"] == matter
    ]
    found: dict[str, Any] = row
    return found


def test_the_parent_view_reports_a_reopened_and_delivered_matter_as_one_request(tmp_path) -> None:
    # The parent ledger has no event for a reopened review, as it has none for a revision
    # request or a resumed review: its lifecycle has no way back from an approval, and its
    # own `reopened` follows a completed request only. The reopening is folded into the
    # working state. Its effort travels with the next reported event, and the approval is
    # reported once, at the latest final approval.
    service = make_service(tmp_path, clock=_StepClock())
    matter = run_until(service, "routine", "A12")
    scripted = _ledger(service, matter)
    assert scripted[-2:] == [
        ("approval_requested", "2026-09-07T14:00:00Z", 55),
        ("approved", "2026-09-07T14:00:00Z", None),
    ]
    assert _tower_row(service, matter)["state"] == "approved"

    _scripted(
        service, APPROVER_LEAD, matter, "reopen_review", "2026-09-07T15:00:00Z", reason=REASON
    )
    # Until the new approval is given the ledger still ends with the earlier approval, as
    # it does after a revision request on an approved matter. Nothing is added to it.
    assert state(service, matter) == "review"
    assert _ledger(service, matter) == scripted
    row = _tower_row(service, matter)
    assert (row["state"], row["reopen_count"]) == ("approved", 0)

    _scripted(service, APPROVER_LEAD, matter, "approve", "2026-09-07T16:00:00Z", note=APPROVAL)
    _scripted(service, OWNER, matter, "prepare_delivery", "2026-09-07T16:10:00Z")
    _scripted(
        service, REQUESTER, matter, "accept_delivery", "2026-09-07T17:00:00Z", note=ACCEPTANCE
    )
    assert state(service, matter) == "closed"
    # The approval is reported once, at the new approval, with the effort recorded since
    # the last reported event before it: the 55 minutes up to the first approval, 5 for the
    # first package, 10 for the reopening and 10 for the new approval.
    assert _ledger(service, matter) == [
        *scripted[:-2],
        ("approval_requested", "2026-09-07T16:00:00Z", 80),
        ("approved", "2026-09-07T16:00:00Z", None),
        ("completed", "2026-09-07T17:00:00Z", 20),
    ]
    row = _tower_row(service, matter)
    assert (row["state"], row["reopen_count"], row["resolution_sla"]) == ("completed", 0, "met")
    assert [e["event_type"] for e in row["timeline"]].count("approved") == 1
    # Every event type of the ledger is one the parent already had.
    tower = __import__("legal_function_os.outcome_control_tower", fromlist=["EVENT_TYPES"])
    assert {kind for kind, _, _ in _ledger(service, matter)} <= tower.EVENT_TYPES
    assert "review_reopened" not in tower.EVENT_TYPES

    # The pilot's own measures count the reopening as review work, not as a revision.
    [measured] = [
        m
        for m in build_pilot_metrics(service.store)["scripted_human_time"]
        if m["matter_id"] == matter
    ]
    assert measured["revision_count"] == 0
    assert measured["effort_minutes"] == {"intake": 22, "review": 103, "correction": 0}


def test_the_shared_contract_carries_the_reopening_as_an_audit_event(tmp_path) -> None:
    # In `legal-workflow-controls.v1` a revision request and a resumed review are audit
    # events with the pilot's event type, which the schema takes as any text. The
    # reopening is carried in the same way. The review state is the one of the pilot
    # state, so no value is added: pending review after the reopening, approved after the
    # new approval and after the accepted delivery.
    schema = json.loads(
        (REPOSITORY / "contracts" / "legal-workflow-controls.v1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    states = schema["properties"]["review_state"]["enum"]
    event_schema = schema["properties"]["audit_events"]["items"]
    assert event_schema["properties"]["event_type"] == {"type": "string", "minLength": 1}
    api, matter = _room(tmp_path, *READY[:2])
    service = api.service

    def contract() -> dict[str, Any]:
        made = control_contract(_view(api, OWNER, matter), service.history(OWNER, matter)["events"])
        assert made["schema"] == "legal-workflow-controls.v1"
        assert made["review_state"] in states
        assert set(made) <= set(schema["properties"])
        for event in made["audit_events"]:
            assert set(event) <= set(event_schema["properties"])
            assert set(event_schema["required"]) <= set(event)
        return made

    assert contract()["review_state"] == "approved"
    _do(api, APPROVER_LEAD, matter, "reopen_review", reason=REASON)
    reopened = contract()
    assert reopened["review_state"] == "pending_review"
    assert reopened["approval_gate"]["export_allowed"] is False
    assert reopened["approval_gate"]["review_note"].endswith(f"Review reopened: {REASON}")
    carried = reopened["audit_events"][-1]
    assert (carried["event_type"], carried["actor"], carried["note"]) == (
        "review_reopened",
        APPROVER_LEAD,
        REASON,
    )
    _do(api, APPROVER_LEAD, matter, "approve", note=APPROVAL)
    assert contract()["review_state"] == "approved"
    _do(api, OWNER, matter, "prepare_delivery")
    _do(api, REQUESTER, matter, "accept_delivery", note=ACCEPTANCE)
    delivered = contract()
    assert delivered["review_state"] == "approved"
    assert delivered["approval_gate"]["export_allowed"] is False  # a closed matter
    assert [e["event_type"] for e in delivered["audit_events"]][-4:] == [
        "review_reopened",
        "approved",
        "delivery_package_prepared",
        "delivery_accepted",
    ]
    assert delivered["approval_gate"]["review_note"].endswith(APPROVAL)


# -- the scripts ---------------------------------------------------------------------------


def test_no_script_uses_the_command() -> None:
    # The three scripts and the dated rehearsal stay as they are because no step of them
    # reopens a review.
    for name in ("routine", "specialist-revision", "blocked"):
        commands = [step.get("command") for step in scenario(name)["steps"]]
        assert "reopen_review" not in commands, name
        assert "request_revision" in commands or name != "specialist-revision"
    report = json.loads(
        (
            REPOSITORY
            / "supervised-agent"
            / "examples"
            / "pilot"
            / "rehearsal-2026-10-06"
            / "rehearsal-report.json"
        ).read_text(encoding="utf-8")
    )
    assert "reopen_review" not in json.dumps(report)


# -- the records -------------------------------------------------------------------------

ROLES = "matter_owner, specialist_reviewer, final_approver"
# The paragraph of the runbook's section 4 on the command, in full. The tests above run
# each sentence.
SECTION_4_REOPEN = (
    "`reopen_review` takes an approved matter back to `review` directly.",
    "Since 2026-12-07 it is open from `approved` and from `ready_for_delivery` to the roles "
    "that may request a revision, whether or not the approval still counts, and it needs a "
    "reason of at least 20 visible characters.",
    "It cancels every final approval of the matter in the decision record, as "
    "`request_revision` does, and records a review decision on the assessment of the version, "
    "which then reads `needs_review` and does not allow export.",
    "A specialist sign-off stays as it is, and a package that was prepared stays stored and "
    "is no longer offered (section 7).",
    "It writes one event, `review_reopened`, with the actor and the reason, and changes "
    "nothing else: no version, no comment and no assignment.",
    "From `review` the existing commands apply, and a new final approval and a new "
    "`prepare_delivery` follow.",
    'The requester reads "In review" and does not read the reason.',
    "It is the way to a new approval where nothing has to be revised: `request_revision` has "
    "to name an open comment, and the matter owner has to answer it and run `submit_revision` "
    "before `resume_review`.",
    "The owner decided it on 2026-12-01 (`docs/adr/0014-reopen-review.md` in the parent "
    "repository).",
)
# What section 4 of the runbook says of the count of a reason, a question and an answer.
SECTION_4_COUNT = (
    "For these minimums, and for the reasons `decline`, `mark_duplicate`, `withdraw` and "
    "`reopen_review` need, a run of whitespace counts as one character and invisible characters "
    "(format characters such as a zero-width space, and the other default-ignorable code "
    "points) are not counted; the text is kept as typed, with runs of whitespace collapsed.",
    "A clarification question to the requester follows the same rule.",
    "Since 2026-12-08 the characters nobody can read are not counted either: the control "
    "characters other than tab, line feed and carriage return (U+0000 to U+001F without those "
    "three, U+007F, and U+0080 to U+009F), the blank Braille pattern (U+2800), the object "
    "replacement character (U+FFFC) and the private-use code points (U+E000 to U+F8FF, U+F0000 "
    "to U+FFFFD and U+100000 to U+10FFFD).",
    "A text of such characters alone is refused as one that is too short, so `reopen_review` "
    "cancels no final approval, and `decline`, `mark_duplicate` and `withdraw` close no matter, "
    "on a reason nobody can read.",
    "A text that is long enough without them is taken, and what is kept of it did not change.",
    "Tab, line feed and carriage return are whitespace as before.",
    "Seven of the control characters are whitespace to the software that keeps the text "
    "(U+000B, U+000C, U+001C to U+001F and U+0085): a run of them is kept as one space, as "
    "before, and is no longer counted as one.",
    "Unassigned code points and combining marks are still counted, so a reason of 20 of them is "
    "taken: that part of a known limit remains, because leaving them out would need the Unicode "
    "tables of the Python version (second and third note of 2026-12-08 in the record named "
    "below).",
)
# The paragraph of the API guide on the command, in full.
API_REOPEN = (
    '`reopen_review` takes `{"reason"}` and moves a matter from `approved` or from '
    "`ready_for_delivery` to `review`.",
    "It exists since 2026-12-07; the owner decided it on 2026-12-01.",
    "It is open to the matter owner, a specialist reviewer and the final approver of the "
    "matter, whether or not the approval still counts.",
    "The reason needs at least 20 visible characters: a shorter one is answered 409 "
    "`transition_blocked` with the evidence `reopening_reason_recorded`, and a command without "
    "`reason` 422 `invalid_command`.",
    "Since 2026-12-08 the count leaves out the characters nobody can read as well: a control "
    "character other than tab, line feed and carriage return, a blank Braille pattern (U+2800), "
    "an object replacement character (U+FFFC) and a private-use code point.",
    "The same count is asked of the reasons of `decline`, `mark_duplicate`, `withdraw` and "
    "`snooze`, of the question of a snooze and the answer to it, and of a clarification question "
    "of `decide_change`; section 4 of the runbook has the code points.",
    "The command cancels every final approval of the matter in the decision record, with "
    '"review reopened by" and the actor as `invalidated_reason`.',
    "It leaves the specialist sign-offs, and it records a review decision on the assessment, "
    "whose `review_state` is then `needs_review`.",
    "It writes one event, `review_reopened`, and no version, comment or assignment.",
    "A package that was prepared is no longer offered: `package` is "
    f'`{{"may_open": false, "reason": "{REOPENED}"}}`, and the package route answers 403 with '
    "that sentence.",
    "The requester's `requester_status` has the stage `in_review` and does not carry the "
    "reason.",
    "From `review` the existing commands apply, and `approve` and `prepare_delivery` give a "
    "new approval and a new package.",
    "In every other state the command is answered 409 `transition_blocked` to an actor who is "
    "on the matter, its requester included.",
    "An actor who is not on the matter is answered 403 `permission_denied` in every state, and "
    "so is the requester in `approved` and `ready_for_delivery`.",
)


def test_the_runbook_has_the_command_in_its_tables_and_says_what_it_does() -> None:
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    states = runbook.split("## 4. States, transitions and required evidence", 1)[1]
    states = states.split("\n## ", 1)[0]
    # The transition table: the two rows, each below the revision request from its state.
    rows = states.splitlines()
    for source in ("approved", "ready_for_delivery"):
        row = f"| {source} | review | reopen_review | {ROLES} | reopening_reason_recorded |"
        assert rows.count(row) == 1, row
        assert rows[rows.index(row) - 1] == (
            f"| {source} | revision_requested | request_revision | {ROLES} | "
            "revision_reason_recorded |"
        )
    assert sum("| reopen_review |" in row for row in rows) == 2
    # The evidence table, and the paragraph on the command, in full.
    name = "reopening_reason_recorded"
    assert f"| `{name}` | {EVIDENCE[name]} |" in rows
    paragraphs = states.split("\n\n")
    [paragraph] = [p for p in paragraphs if p.startswith(SECTION_4_REOPEN[0])]
    assert paragraph == " ".join(SECTION_4_REOPEN)
    assert paragraphs[paragraphs.index(paragraph) + 1].startswith(
        "Five commands sit outside the table."
    )
    # The reason is counted as the other reasons are, and the sentence on them names it.
    # The characters nobody can read stand beside it, in these sentences and in this order,
    # with what remains of the known limit. The tests of the reason above and
    # `test_pilot_unreadable_text.py` run each of them.
    assert states.count(" ".join(SECTION_4_COUNT)) == 1
    assert states.count(
        "The decision is recorded in the parent repository as `docs/adr/0010-triage-verbs.md`."
    ) == 1  # fmt: skip
    # What the paragraph said of these characters until 2026-12-08 is gone.
    assert "Every other character is counted" not in runbook
    assert "recorded and not closed" not in runbook
    # Section 5: the command is one of the four that record a review decision.
    assert (
        "`approve`, `request_revision`, `reopen_review` and `withdraw` record a review "
        "decision on its assessment:"
    ) in runbook
    # Section 7: the sentence the room and the route say, as the service holds it.
    [section_7] = [
        p
        for p in runbook.split("\n\n")
        if p.startswith("A stored manifest alone does not open a package either.")
    ]
    assert f'After `reopen_review` the sentence is "{PACKAGE_REVIEW_REOPENED}"' in section_7
    # Section 9: the two rows on a package that is no longer offered start with the command.
    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    [ended] = [r for r in rows if r.startswith('| The room shows "The package prepared earlier')]
    assert (
        "a reviewer starts with `reopen_review`, or with `request_revision` where something "
        "has to be revised."
    ) in ended
    [refused] = [r for r in rows if r.startswith("| `prepare_delivery` refused |")]
    assert "In both cases a reviewer runs `reopen_review` with a reason" in refused
    # No place of the runbook still gives the revision request as the only way.
    assert "a reviewer starts with `request_revision`." not in runbook
    assert "Where no comment is open, a reviewer reopens one or writes one first." not in runbook


def test_the_api_guide_and_the_other_records_say_what_the_command_does() -> None:
    guide = " ".join((DOCS / "API.md").read_text(encoding="utf-8").split())
    room = guide.split("## Pilot review-room API ", 1)[1].split(" ## ", 1)[0]
    assert " ".join(API_REOPEN) in room
    # It stands below the paragraph on the triage hold.
    assert room.index("`complete_triage` answers 409") < room.index(API_REOPEN[0])
    # The paragraph on the package route names the reopened review among what ends a delivery.
    assert (
        "A withdrawal, a revision request, a reopened review, a new version, a comment written, "
        "resolved or reopened after the package was prepared (any change to the state of a "
        "comment) or another final approver assigned in place of the one who approved ends the "
        "delivery."
    ) in room

    record = (DOCS / "pilot" / "CAPABILITY_RECORD.md").read_text(encoding="utf-8")
    [row] = [line for line in record.splitlines() if line.startswith("| A reviewer reopens ")]
    capability, modules, tests = (cell.strip() for cell in row.strip("|").split("|"))
    assert capability == (
        "A reviewer reopens the review of an approved matter directly (`reopen_review`, from "
        "`approved` and `ready_for_delivery` to `review`, with a reason). It cancels the final "
        "approval in the decision record, as a revision request does, and a new approval and a "
        "new package follow"
    )
    assert modules == (
        "`src/pilot/state_machine.py`, `src/pilot/service.py`, `src/pilot/review_room.py`"
    )
    assert tests == "`tests/test_pilot_reopen_review.py`, `tests/test_review_room_browser.py`"
    for module in ("state_machine.py", "service.py", "review_room.py"):
        assert "reopen_review" in (
            Path(__file__).resolve().parents[1] / "src" / "pilot" / module
        ).read_text(encoding="utf-8")

    study = (DOCS / "pilot" / "CASE_STUDY.md").read_text(encoding="utf-8")
    assert (
        "`test_no_actor_and_no_command_moves_the_blocked_matter` tries 20 commands as each of "
        "six actors."
    ) in study
    assert len(PilotService.COMMANDS) == 26
