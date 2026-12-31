"""A comment belongs to its matter.

Comment ids are made for one matter: a written comment is numbered within its matter
(``c-001``, ``c-002`` and so on), and a coverage gap is named after the content it reports
(``cov-<digest>``), which two matters can share. The store keys a comment by its matter
together with its id, and every read and write is scoped to the matter. Until 2026-11-30
the key was the id alone, and the first comment on a second matter replaced the comment
with the same id on the first.

The first tests hold two matters with the same comment ids apart, through every comment
command. The next ones open a store with the old key and bring it over. The last ones
hold what is reported for a store that lost a comment under the old key, and the records.
Everything here is synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from src.pilot.api import PilotApi
from src.pilot.cli import _verify
from src.pilot.fixtures import build_synthetic_msa
from src.pilot.scenario_runner import ScenarioRunner, load_scenario, scenario_paths
from src.pilot.service import PilotService
from src.pilot.store import SCHEMA_VERSION, PilotStore
from tests.pilot_support import (
    APPROVER_GC,
    APPROVER_LEAD,
    OWNER,
    REQUESTER,
    SPECIALIST,
    make_service,
    revision,
    run_until,
    scenario,
    state,
)

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
FIRST, SECOND = "PM-FIRST", "PM-SECOND"
SECTION = {"anchor_kind": "deliverable_section", "anchor_id": "accepted_exceptions"}
CRITICAL = "The payment exception has no Finance evidence on this matter."
NOTE = "A plain note, written on the other matter."
APPROVAL = "Both deviations are settled and evidenced; approved for return to the customer."
EVIDENCE = ["synthetic:finance-confirmation-note"]
# The table of a store of schema version 1, as the pilot created it until 2026-11-30.
OLD_COMMENTS_TABLE = """CREATE TABLE comments (
    comment_id TEXT PRIMARY KEY,
    matter_id TEXT NOT NULL REFERENCES matters(matter_id),
    body TEXT NOT NULL
)"""
# What the export gate says of a comment that was lost, and what `pilot verify` lists.
HOLD = "hold: comment {} is named in the records of this matter and is not in the store"
CHECK = "{}: every comment its records name is in the store"


def _run(
    service: PilotService, scenario_id: str, matter: str, last: str, skip: tuple[str, ...] = ()
) -> None:
    """Run a scenario script under another matter ID, up to and including ``last``."""

    script = {**scenario(scenario_id), "matter_id": matter}
    runner = ScenarioRunner(service)
    for step in script["steps"]:
        if step.get("restart") or step.get("id") in skip:
            continue
        record = runner.run_step(script, step)
        assert record["passed"], record
        if step.get("id") == last:
            return
    raise AssertionError(f"scenario {scenario_id} has no step {last}")


def _two_routine_matters(tmp_path: Path) -> PilotApi:
    """Two matters of the routine script, in review with every change decided."""

    service = make_service(tmp_path)
    _run(service, "routine", FIRST, "A09")
    _run(service, "routine", SECOND, "A09")
    return PilotApi(service)


def _do(api: PilotApi, actor: str, matter: str, command: str, **args: Any) -> dict[str, Any]:
    """Run a command over the API, as the room does. It has to be accepted."""

    status, answer = _post(api, actor, matter, command, **args)
    assert status == 200, (actor, command, answer)
    view: dict[str, Any] = answer
    return view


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
    return view


def _kept(api: PilotApi, matter: str) -> str:
    """What a matter holds of its comments and what binds to them, as its reviewer reads it."""

    view = _view(api, OWNER, matter)
    return json.dumps(
        {
            "comments": view["comments"],
            "review_hash": view["version"]["review_hash"],
            "revision": view["matter"]["revision"],
            "eligibility": view["eligibility"],
        },
        sort_keys=True,
    )


def _rows(service: PilotService) -> list[tuple[int, str, str, str]]:
    with service.store.reading() as connection:
        return [
            (row["rowid"], row["matter_id"], row["comment_id"], row["body"])
            for row in connection.execute("SELECT rowid, * FROM comments ORDER BY rowid")
        ]


def _comment(view: dict[str, Any], comment_id: str) -> dict[str, Any]:
    [found] = [c for c in view["comments"] if c["comment_id"] == comment_id]
    comment: dict[str, Any] = found
    return comment


# -- two matters with the same comment ids ----------------------------------------------


def test_two_matters_keep_their_own_comments_through_every_comment_command(tmp_path) -> None:
    api = _two_routine_matters(tmp_path)
    steps: list[tuple[str, str, str, dict[str, Any]]] = [
        (OWNER, FIRST, "comment", {**SECTION, "body": "The first matter's own note."}),
        (OWNER, SECOND, "comment", {**SECTION, "body": "The second matter's own note."}),
        (APPROVER_LEAD, FIRST, "respond_comment", {"body": "An answer on the first matter."}),
        (APPROVER_LEAD, SECOND, "respond_comment", {"body": "An answer on the second matter."}),
        (OWNER, FIRST, "resolve_comment", {"resolution": "Settled on the first matter."}),
        (OWNER, SECOND, "resolve_comment", {"resolution": "Settled on the second matter."}),
        (OWNER, FIRST, "reopen_comment", {"reason": "Open again on the first matter."}),
        (OWNER, SECOND, "reopen_comment", {"reason": "Open again on the second matter."}),
        (OWNER, FIRST, "resolve_comment", {"resolution": "Settled again on the first matter."}),
    ]
    for actor, matter, command, args in steps:
        other = SECOND if matter == FIRST else FIRST
        before = _kept(api, other)
        if command != "comment":
            args = {**args, "comment_id": "c-001"}
        view = _do(api, actor, matter, command, **args)
        # Each matter has one comment, c-001, and it names its own matter.
        assert [(c["comment_id"], c["matter_id"]) for c in view["comments"]] == [("c-001", matter)]
        # Nothing of the other matter moved: its comments, its reviewed state, its revision.
        assert _kept(api, other) == before, (matter, command)

    first, second = (_comment(_view(api, OWNER, m), "c-001") for m in (FIRST, SECOND))
    assert (first["body"], first["state"], first["reopen_count"], first["resolution"]) == (
        "The first matter's own note.",
        "resolved",
        1,
        "Settled again on the first matter.",
    )
    assert [r["body"] for r in first["responses"]] == [
        "An answer on the first matter.",
        "Reopened: Open again on the first matter.",
    ]
    assert (second["body"], second["state"], second["reopen_count"], second["resolution"]) == (
        "The second matter's own note.",
        "open",
        1,
        "Settled on the second matter.",
    )
    assert [r["body"] for r in second["responses"]] == [
        "An answer on the second matter.",
        "Reopened: Open again on the second matter.",
    ]
    # Two rows with one id, each under its own matter, and nothing to report as lost.
    assert [(matter, comment_id) for _, matter, comment_id, _ in _rows(api.service)] == [
        (FIRST, "c-001"),
        (SECOND, "c-001"),
    ]
    with api.service.store.reading() as connection:
        for matter in (FIRST, SECOND):
            assert api.service._comments_not_in_store(connection, matter) == []


def test_a_blocking_comment_is_untouched_by_the_other_matter_and_still_blocks_its_approval(
    tmp_path,
) -> None:
    # The worst case under the old key: an open critical comment on one matter was replaced
    # by the first note on another. The approval it had blocked then went through and a
    # package was prepared.
    api = _two_routine_matters(tmp_path)
    _do(api, APPROVER_LEAD, FIRST, "comment", **SECTION, body=CRITICAL, severity="critical")
    status, answer = _post(api, APPROVER_LEAD, FIRST, "approve", note=APPROVAL)
    refusal = "approve refused; missing evidence: no_open_blockers: open: c-001 (comment, current)"
    assert (status, answer["error"], answer["message"]) == (409, "transition_blocked", refusal)

    blocked = _kept(api, FIRST)  # the refusal is on the matter's chain; nothing else moved
    _do(api, OWNER, SECOND, "comment", **SECTION, body=NOTE)
    _do(api, APPROVER_LEAD, SECOND, "respond_comment", comment_id="c-001", body="Read and noted.")
    _do(api, OWNER, SECOND, "resolve_comment", comment_id="c-001", resolution="Nothing to do.")
    _do(api, OWNER, SECOND, "reopen_comment", comment_id="c-001", reason="One more point.")
    assert _kept(api, FIRST) == blocked

    critical = _comment(_view(api, APPROVER_LEAD, FIRST), "c-001")
    assert (critical["body"], critical["severity"], critical["state"], critical["blocking"]) == (
        CRITICAL,
        "critical",
        "open",
        True,
    )
    assert critical["responses"] == [] and critical["matter_id"] == FIRST
    status, answer = _post(api, APPROVER_LEAD, FIRST, "approve", note=APPROVAL)
    assert (status, answer["error"], answer["message"]) == (409, "transition_blocked", refusal)
    assert state(api.service, FIRST) == "review"

    # The comment was the only thing in the way: its author resolves it with evidence, and
    # the approval and the package follow. The other matter's note is still its own.
    _do(
        api,
        APPROVER_LEAD,
        FIRST,
        "resolve_comment",
        comment_id="c-001",
        resolution="Finance confirmation received and filed.",
        evidence_refs=EVIDENCE,
    )
    _do(api, APPROVER_LEAD, FIRST, "approve", note=APPROVAL)
    assert _do(api, OWNER, FIRST, "prepare_delivery")["matter"]["state"] == "ready_for_delivery"
    note = _comment(_view(api, OWNER, SECOND), "c-001")
    assert (note["body"], note["severity"], note["state"]) == (NOTE, "note", "open")


def test_two_matters_with_the_same_unread_table_each_keep_their_coverage_gap(tmp_path) -> None:
    # Both matters hold the same document, so the coverage gap of each has the same id.
    # Under the old key the second matter got no coverage gap, and nothing held its
    # approval back until a person had recorded how the table was reviewed.
    service = make_service(tmp_path)
    _run(service, "specialist-revision", FIRST, "B10")
    _run(service, "specialist-revision", SECOND, "B10", skip=("B08",))
    api = PilotApi(service)
    gaps = {}
    for matter in (FIRST, SECOND):
        [gap] = [c for c in _view(api, OWNER, matter)["comments"] if c["kind"] == "coverage_gap"]
        assert (gap["matter_id"], gap["state"], gap["blocking"]) == (matter, "open", True)
        gaps[matter] = gap["comment_id"]
    assert gaps[FIRST] == gaps[SECOND] and gaps[FIRST].startswith("cov-")

    before = _kept(api, SECOND)
    _do(
        api,
        OWNER,
        FIRST,
        "resolve_comment",
        comment_id=gaps[FIRST],
        resolution="Order summary table read by the matter owner.",
        evidence_refs=["synthetic:manual-table-review-note"],
    )
    assert _kept(api, SECOND) == before
    [still] = [c for c in _view(api, OWNER, SECOND)["comments"] if c["kind"] == "coverage_gap"]
    assert (still["state"], still["blocking"], still["resolution"]) == ("open", True, None)

    # A new version of the first matter keeps its resolved gap and leaves the other's open.
    _do(
        api,
        REQUESTER,
        FIRST,
        "amend_matter",
        reason="The customer changed the signature date.",
        facts={"signature_target_date": "2026-12-18"},
    )
    assert _kept(api, SECOND) == before
    view = _view(api, OWNER, FIRST)
    [kept] = [c for c in view["comments"] if c["kind"] == "coverage_gap"]
    assert (kept["state"], kept["matter_id"]) == ("resolved", FIRST)
    assert view["matter"]["current_version"] == 3


# -- a store with the old key -----------------------------------------------------------


def _to_schema_version_1(service: PilotService) -> None:
    """Put the comments of a store into the table a store of schema version 1 had."""

    with service.store.transaction() as connection:
        connection.execute("ALTER TABLE comments RENAME TO comments_now")
        connection.execute(OLD_COMMENTS_TABLE)
        connection.execute(
            "INSERT INTO comments (rowid, comment_id, matter_id, body) "
            "SELECT rowid, comment_id, matter_id, body FROM comments_now ORDER BY rowid"
        )
        connection.execute("DROP TABLE comments_now")
        connection.execute("UPDATE meta SET value = '1' WHERE key = 'schema_version'")


def _key(service: PilotService) -> tuple[list[str], str, list[str]]:
    """The key columns of the comments table, the schema version and the store's tables."""

    with service.store.reading() as connection:
        columns = connection.execute("PRAGMA table_info(comments)").fetchall()
        key = [row["name"] for row in sorted(columns, key=lambda row: row["pk"]) if row["pk"]]
        version = connection.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()["value"]
        tables = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
    return key, version, tables


def _every_view(api: PilotApi, readers: dict[str, tuple[str, ...]]) -> str:
    """Every reader's view and list of every matter, as text."""

    answers = []
    for matter, actors in readers.items():
        for actor in actors:
            answers.append(_view(api, actor, matter))
            answers.append(api.handle("GET", "/pilot/api/matters", {"X-Pilot-Actor": actor})[1])
    return json.dumps(answers, sort_keys=True)


class _FixedClock:
    """One moment, so that two views of an unchanged store are the same text."""

    def now(self) -> str:
        return "2031-03-03T08:00:00.000000Z"


def test_a_store_with_the_old_key_is_brought_over_with_nothing_lost(tmp_path) -> None:
    # The three scripts in one store, as the rehearsal runs them: the specialist matter
    # stopped with an open critical comment, a resolved coverage gap, a resolved
    # clarification and an open note, the routine matter in review, the blocked matter in
    # triage with its coverage gap. No two of them share a comment id, so the old key lost
    # nothing here.
    service = make_service(tmp_path, clock=_FixedClock())
    specialist = run_until(service, "specialist-revision", "B28")
    routine = run_until(service, "routine", "A09")
    blocked = run_until(service, "blocked", "C02")
    readers = {
        specialist: (REQUESTER, OWNER, SPECIALIST, APPROVER_GC),
        routine: (REQUESTER, OWNER, APPROVER_LEAD),
        blocked: (REQUESTER, OWNER),
    }
    api = PilotApi(service)
    tables = _key(service)[2]
    assert _key(service) == (["matter_id", "comment_id"], str(SCHEMA_VERSION), tables)
    assert SCHEMA_VERSION == 2
    rows, views = _rows(service), _every_view(api, readers)
    assert len(rows) == 5 and {matter for _, matter, _, _ in rows} == {specialist, blocked}

    _to_schema_version_1(service)
    assert _key(service) == (["comment_id"], "1", tables)
    assert _rows(service) == rows

    # Opening the store is what brings it over.
    opened = PilotService(
        PilotStore(service.store.path), clock=_FixedClock(), export_root=service.export_root
    )
    assert _key(opened) == (["matter_id", "comment_id"], "2", tables)
    # Every row as it was: its place in the order, its matter, its id and its stored text.
    assert _rows(opened) == rows
    # And every answer as it was, for every reader of every matter.
    assert _every_view(PilotApi(opened), readers) == views
    with opened.store.reading() as connection:
        for matter in readers:
            assert opened._comments_not_in_store(connection, matter) == []

    # Opening it again changes nothing.
    again = PilotService(
        PilotStore(service.store.path), clock=_FixedClock(), export_root=service.export_root
    )
    assert _key(again) == (["matter_id", "comment_id"], "2", tables)
    assert _rows(again) == rows

    # The store is now one in which a second matter keeps its own comment: the routine
    # matter's first two comments get c-001 and c-002, and c-002 is the id of the
    # specialist matter's clarification.
    api = PilotApi(again)
    clarification = _comment(_view(api, OWNER, specialist), "c-002")
    assert clarification["kind"] == "clarification"
    _do(api, OWNER, routine, "comment", **SECTION, body="The routine matter's first note.")
    made = _do(api, OWNER, routine, "comment", **SECTION, body="The routine matter's second note.")
    assert [c["comment_id"] for c in made["comments"]] == ["c-001", "c-002"]
    assert _comment(_view(api, OWNER, specialist), "c-002") == clarification
    assert _rows(again)[: len(rows)] == rows and len(_rows(again)) == len(rows) + 2


def test_a_store_of_another_schema_version_is_left_as_it_is(tmp_path) -> None:
    # Only version 1 is brought over. A version this code does not know is not rewritten.
    service = make_service(tmp_path)
    run_until(service, "specialist-revision", "B21")
    rows, (key, _, tables) = _rows(service), _key(service)
    with service.store.transaction() as connection:
        connection.execute("UPDATE meta SET value = '7' WHERE key = 'schema_version'")
    opened = PilotService(PilotStore(service.store.path))
    assert _key(opened) == (key, "7", tables) and _rows(opened) == rows


# -- a store that lost a comment under the old key ----------------------------------------


def _replace_as_the_old_key_did(service: PilotService, first: str, second: str, cid: str) -> None:
    """Leave the store as the old key left it when ``second`` wrote a comment ``cid``.

    One row for the id, which stays with the first matter and holds the text of the second.
    """

    with service.store.transaction() as connection:
        body = connection.execute(
            "SELECT body FROM comments WHERE matter_id = ? AND comment_id = ?", (second, cid)
        ).fetchone()["body"]
        connection.execute(
            "DELETE FROM comments WHERE matter_id = ? AND comment_id = ?", (second, cid)
        )
        changed = connection.execute(
            "UPDATE comments SET body = ? WHERE matter_id = ? AND comment_id = ?",
            (body, first, cid),
        ).rowcount
    assert changed == 1


def _no_unresolved_blockers(view: dict[str, Any]) -> tuple[str, str]:
    [check] = [
        c for c in view["eligibility"]["checks"] if c["check_id"] == "no_unresolved_blockers"
    ]
    return check["status"], check["detail"]


def test_a_comment_that_was_lost_under_the_old_key_is_reported(tmp_path) -> None:
    api = _two_routine_matters(tmp_path)
    service = api.service
    _do(api, APPROVER_LEAD, FIRST, "comment", **SECTION, body=CRITICAL, severity="critical")
    _do(api, OWNER, SECOND, "comment", **SECTION, body=NOTE)
    passes = ("pass", "no open critical comment, clarification or hold")
    assert _no_unresolved_blockers(_view(api, OWNER, SECOND)) == passes
    assert _no_unresolved_blockers(_view(api, OWNER, FIRST)) == (
        "fail",
        "unresolved: comment c-001 on deliverable_section accepted_exceptions (current)",
    )

    _replace_as_the_old_key_did(service, FIRST, SECOND, "c-001")
    # What the old key left: the first matter shows the note of the second as its c-001,
    # its critical comment is gone and its approval is no longer blocked by it. The second
    # matter does not show the comment it wrote.
    shown = _view(api, APPROVER_LEAD, FIRST)["comments"]
    assert [(c["comment_id"], c["matter_id"], c["body"]) for c in shown] == [
        ("c-001", SECOND, NOTE)
    ]
    assert _view(api, OWNER, SECOND)["comments"] == []
    with service.store.reading() as connection:
        assert service._comments_not_in_store(connection, FIRST) == ["c-001"]
        assert service._comments_not_in_store(connection, SECOND) == ["c-001"]

    # The export gate names the lost comment on both matters, in the reviewer's view.
    held = ("fail", "unresolved: " + HOLD.format("c-001"))
    for matter in (FIRST, SECOND):
        assert _no_unresolved_blockers(_view(api, OWNER, matter)) == held
    # The final approval does not ask the gate, so the first matter can still be approved,
    # as it could under the old key. No package is prepared from that approval, and the
    # requester is not told that one is being prepared.
    _do(api, APPROVER_LEAD, FIRST, "approve", note=APPROVAL)
    status, answer = _post(api, OWNER, FIRST, "prepare_delivery")
    assert (status, answer["error"]) == (409, "transition_blocked")
    assert HOLD.format("c-001") in answer["message"]
    assert state(service, FIRST) == "approved"
    assert _view(api, REQUESTER, FIRST)["requester_status"]["label"] == "In review"

    # A command on the row that the first matter holds stays in that row: it writes no
    # comment into the second matter, whatever the stored text says of its matter.
    _do(api, OWNER, FIRST, "respond_comment", comment_id="c-001", body="An answer, on the first.")
    assert [(matter, cid) for _, matter, cid, _ in _rows(service)] == [(FIRST, "c-001")]
    assert _view(api, OWNER, SECOND)["comments"] == []

    # The second matter numbers its next comment c-001 again, because it shows none. The
    # store then holds a c-001 for it, and the one its events recorded first is still
    # lost: the matter stays held.
    made = _do(api, OWNER, SECOND, "comment", **SECTION, body="A later note on the second.")
    assert [(c["comment_id"], c["matter_id"]) for c in made["comments"]] == [("c-001", SECOND)]
    assert _no_unresolved_blockers(made) == held
    with service.store.reading() as connection:
        assert service._comments_not_in_store(connection, SECOND) == ["c-001"]

    # The way out the runbook names: the matter is withdrawn.
    closed = _do(api, OWNER, FIRST, "withdraw", note="A comment of this matter was lost.")
    assert closed["matter"]["closed_outcome"] == "withdrawn_without_delivery"


def test_a_prepared_package_is_no_longer_offered_once_a_comment_of_the_matter_is_lost(
    tmp_path,
) -> None:
    # Both matters hold an open note c-001, so the replaced row reads the same to the
    # reviewed state: same id, same state, same severity. The delivery of the first matter
    # would still stand by that state. It ends because its comment is not in the store.
    api = _two_routine_matters(tmp_path)
    service = api.service
    _do(api, OWNER, FIRST, "comment", **SECTION, body="The first matter's own note.")
    _do(api, OWNER, SECOND, "comment", **SECTION, body=NOTE)
    _do(api, APPROVER_LEAD, FIRST, "approve", note=APPROVAL)
    ready = _do(api, OWNER, FIRST, "prepare_delivery")
    assert ready["package"] == {"may_open": True, "reason": None}
    reviewed = ready["version"]["review_hash"]

    _replace_as_the_old_key_did(service, FIRST, SECOND, "c-001")
    view = _view(api, OWNER, FIRST)
    assert view["version"]["review_hash"] == reviewed
    # The reason names no cause. Under the old key the comment can have been lost before
    # the package was prepared, so nobody is told that the matter changed after it. As
    # first built on 2026-11-30 the reason read "the matter changed after it was prepared".
    not_approved_now = (
        "The package prepared earlier is no longer approved as the matter stands now."
    )
    assert view["package"] == {"may_open": False, "reason": not_approved_now}
    requester = _view(api, REQUESTER, FIRST)
    assert requester["package"] == view["package"]
    assert requester["delivery"] == [] and requester["requester_status"]["label"] == "In review"
    assert requester["requester_status"]["explanation"] == (
        f"{not_approved_now} Legal has to work on the matter again before a package is ready "
        "for you."
    )
    status, answer, _ = api.handle(
        "GET", f"/pilot/api/matters/{FIRST}/package", {"X-Pilot-Actor": REQUESTER}
    )
    assert (status, answer["message"]) == (403, not_approved_now)
    status, answer = _post(
        api, REQUESTER, FIRST, "accept_delivery", note="Received, thank you all."
    )
    assert (status, answer["error"]) == (409, "transition_blocked")
    assert HOLD.format("c-001") in answer["message"]


def test_a_coverage_gap_that_was_lost_under_the_old_key_is_reported(tmp_path) -> None:
    # No event names a coverage gap: the version it was recorded for does.
    service = make_service(tmp_path)
    _run(service, "specialist-revision", FIRST, "B10")
    _run(service, "specialist-revision", SECOND, "B10", skip=("B08",))
    api = PilotApi(service)
    [gap] = [c for c in _view(api, OWNER, FIRST)["comments"] if c["kind"] == "coverage_gap"]
    with service.store.reading() as connection:
        assert service._comments_not_in_store(connection, FIRST) == []
        assert service._comments_not_in_store(connection, SECOND) == []
    _replace_as_the_old_key_did(service, FIRST, SECOND, gap["comment_id"])
    assert _view(api, OWNER, SECOND)["comments"] == []
    with service.store.reading() as connection:
        assert service._comments_not_in_store(connection, FIRST) == [gap["comment_id"]]
        assert service._comments_not_in_store(connection, SECOND) == [gap["comment_id"]]
    for matter in (FIRST, SECOND):
        assert (
            HOLD.format(gap["comment_id"]) in _no_unresolved_blockers(_view(api, OWNER, matter))[1]
        )


def test_verify_lists_a_lost_comment_and_nothing_more_for_a_store_that_lost_none(tmp_path) -> None:
    # `pilot verify` runs these checks in the last process of a rehearsal. The three
    # scripts share no comment id, so their store lost nothing under either key, and its
    # report has the checks it always had.
    service = make_service(tmp_path)
    scenarios = [load_scenario(path) for path in scenario_paths()]
    for script, last in zip(scenarios, ("A13", "B45", "C10"), strict=True):
        run_until(service, script["scenario_id"], last)
    healthy = _verify(service, scenarios, [])
    assert not [c for c in healthy if "every comment its records name" in c["check"]]

    # One more matter, of the script with the unread table. It gets a critical comment and
    # then a version whose document has no table, so that its coverage gap belongs to an
    # earlier version only. Nothing is lost yet, and the report is the same.
    _run(service, "specialist-revision", FIRST, "B10", skip=("B08",))
    api = PilotApi(service)
    view = _do(api, APPROVER_GC, FIRST, "comment", **SECTION, body=CRITICAL, severity="critical")
    [gap, critical] = [c["comment_id"] for c in view["comments"]]
    assert gap.startswith("cov-") and critical == "c-002"
    service.amend_matter(
        REQUESTER,
        FIRST,
        revision(service, FIRST),
        reason="The customer sent a draft without the order table.",
        document_name="synthetic-msa-routine.docx",
        document=build_synthetic_msa("routine"),
    )
    with service.store.reading() as connection:
        bodies = [
            service._version_body(row)
            for row in connection.execute(
                "SELECT * FROM matter_versions WHERE matter_id = ? ORDER BY version", (FIRST,)
            )
        ]
    assert [bool(body.coverage_problems) for body in bodies] == [True, True, False]
    assert _verify(service, scenarios, []) == healthy

    # Both comments are taken out of the store by hand. An event still says that the
    # critical comment was written, and the first two versions still have the coverage
    # problem.
    with service.store.transaction() as connection:
        assert (
            connection.execute("DELETE FROM comments WHERE matter_id = ?", (FIRST,)).rowcount == 2
        )
    assert _verify(service, scenarios, []) == [
        *healthy,
        {
            "check": CHECK.format(FIRST),
            "passed": False,
            "detail": f"not in the store: {critical}, {gap}",
        },
    ]
    # The export gate asks the version it has read, the current one, which has no coverage
    # problem. It holds the matter for the comment an event names.
    assert _no_unresolved_blockers(_view(api, OWNER, FIRST)) == (
        "fail",
        "unresolved: " + HOLD.format(critical),
    )


# -- the records ------------------------------------------------------------------------


def _one_line(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_runbook_says_what_a_comment_is_keyed_by_and_what_a_lost_one_shows() -> None:
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    versions = runbook.split("## 5. Versions, approvals and reassessment", 1)[1].split("\n## ", 1)[
        0
    ]
    assert (
        "- A comment belongs to its matter. Its id is made for that matter: a written "
        "comment is numbered within its matter (`c-001`, `c-002` and so on), and a coverage "
        "gap is named after the content it reports (`cov-<digest>`), which two matters can "
        "share. The store keys a comment by its matter together with its id, so a comment on "
        "one matter never replaces a comment on another.\n"
    ) in versions

    # The paragraph on the check of the rehearsal, in full: it is one paragraph of the
    # section, whatever stands before or after it. Until 2026-12-01 it was held as the end
    # of the section, so a paragraph added after it failed here although this one was as
    # it is.
    rehearse = runbook.split("## 2. Rehearse before every trial session", 1)[1].split("\n## ", 1)[0]
    assert (
        "The last process also looks at every matter of the store for a comment that the "
        "matter's records name and the store does not hold. It lists the check "
        f'"{CHECK.format("<matter>")}" only where it fails, with the ids, so the report of a '
        "store that lost no comment has the checks it always had. For a coverage gap it asks "
        "every version of the matter, where the export gate asks the current one. Section 9 "
        "says what a lost comment means."
    ) in rehearse.strip().split("\n\n")

    rows = runbook.split("## 9. Recovery and troubleshooting", 1)[1].splitlines()
    hold = HOLD.format("c-001")
    # The row on the hold, in full.
    [row] = [line for line in rows if line.startswith(f'| "Export eligibility" shows "{hold}" |')]
    assert row == f'| "Export eligibility" shows "{hold}" | ' + " ".join(LOST_COMMENT_ROW) + " |"

    # The row on an older store begins with what opening it does to the comments, in full.
    # What it says of an approval follows, and test_pilot_package_standing.py holds that
    # part up to the end of the row.
    [opened] = [line for line in rows if line.startswith("| A store written before 2026-11-30 ")]
    assert opened.startswith(
        "| A store written before 2026-11-30 is opened | "
        + " ".join(OLD_STORE_ROW)
        + " A final approval given before 2026-11-30 on a matter"
    )


# The runbook's row on a lost comment. The tests above run what each sentence says.
LOST_COMMENT_ROW = (
    "The matter's records name a comment that the store does not hold for it: an event says "
    "that the comment was written, or the current version of the matter has the coverage "
    "problem the comment was made for.",
    "A comment is never deleted, so it was lost.",
    "Until 2026-11-30 the store keyed a comment by its id alone, and the first comment on a "
    "second matter replaced the comment with the same id on the first.",
    "The row stayed with the first matter and held the text of the second. The first matter "
    "therefore shows the other matter's comment in place of its own, and the second matter "
    "does not show the comment it wrote. Both matters are held, and the second stays held "
    "when it writes a new comment under that id.",
    "A lost comment cannot be brought back: it is not in the file.",
    "No delivery package is prepared for the matter, and a package that was prepared and not "
    "yet accepted is no longer offered, because what the lost comment held open is not known.",
    "Where the reviewed state is still the one the package was prepared on, the room and the "
    'package route say "The package prepared earlier is no longer approved as the matter '
    'stands now.", which names no cause, because the comment can have been lost before the '
    "package was prepared.",
    "`approve` does not ask the export gate and is not refused for this reason.",
    "Preserve the store file and inform the pilot lead.",
    "The matter can be withdrawn and opened again as a new matter.",
)
OLD_STORE_ROW = (
    "Until then the store keyed a comment by its id alone (schema version 1).",
    "Opening it brings it to the new key (schema version 2 in the table `meta`): whichever "
    "command opens the store first does it, `serve` included, before it reads a matter.",
    "Every stored comment is kept as it is, with its matter, its id, its text and its place "
    "in the order.",
    "Nothing is repaired: a comment that was replaced under the old key is not in the file.",
    "A store with one matter, or whose matters share no comment id, lost nothing; the row on "
    "the hold says how a lost comment is recognised.",
    "Copy the store file first (the row on back-up).",
    "The pilot code from before 2026-11-30 cannot write a comment into a store that was "
    "brought over.",
)


def _changelog_section(version: str) -> str:
    """The changelog's section of a named version: what stands under ``## [version]``."""

    changelog = (ROOT.parent / "CHANGELOG.md").read_text(encoding="utf-8")
    [_, section] = changelog.split(f"\n## [{version}]", 1)
    return section.split("\n", 1)[1].split("\n## [", 1)[0]


def test_the_changelog_states_the_defect_and_its_consequence() -> None:
    # The entry stood under "Unreleased" until release 0.4.0 was prepared, and is part of
    # that release now.
    release = _changelog_section("0.4.0")
    [entry] = [
        line
        for line in release.split("### Fixed", 1)[1].splitlines()
        if line.startswith("- Pilot: a comment belongs to its matter. ")
    ]
    for sentence in (
        "The store keyed a comment by its id alone, but comment ids are made for one matter: "
        "a written comment is numbered within its matter (`c-001`, `c-002` and so on), and a "
        "coverage gap is named after the unread content (`cov-<digest>`), which two matters "
        "can share.",
        "In a store with more than one matter, the first comment written on a second matter "
        "therefore replaced the comment with the same id on the first.",
        "The worst case, reproduced on 2026-11-30: an open critical comment on one matter "
        "disappeared when another matter got its first comment.",
        "The final approval that the comment had blocked then went through and a delivery "
        "package was prepared, while the matter's event log still records the critical "
        "comment as written and never resolved.",
        "A second matter with the same unread table got no coverage gap, so nothing held its "
        "approval back until a person had recorded how the table was reviewed.",
        "A comment is now keyed by its matter together with its id, and every read and write "
        "of a comment is scoped to the matter.",
        "A store that already lost a comment this way cannot be repaired: the replaced "
        "comment is not in the file.",
        "The records are the events that wrote a comment and the coverage problems of the "
        "matter's current version, and an id that the events record as written more than "
        "once counts as lost as well.",
        f'"{HOLD.format("c-001")}"',
        f'"{CHECK.format("<matter>")}"',
        "For a coverage gap it asks every version of the matter.",
    ):
        assert sentence in entry, sentence
