"""A matter closed without delivery closes its row in the parent outcome view.

The owner decided it on 2026-12-01, and it was built on 2026-12-10 (ADR 0015 in the
parent repository, `docs/adr/0015-ledger-closed-without-completion.md`). Until then the
parent's ledger had no event for closing without completion: the row of a withdrawn,
declined or duplicate matter stayed open in the parent outcome view and was counted as
stalled once it had been inactive for the configured time.

The parent's second ledger format has the event `closed_without_completion`, with a
reason category and no text. The bridge writes it at the scripted time of the closing
event, after whatever that event was reported as before, and writes the second format
only when the ledger holds one. A store without such a matter is written in the first
format exactly as before. Since 2026-12-14 it writes no closing entry at a time the
parent would refuse the whole ledger for: a closing stamped before the latest ledger
entry of its matter leaves the row open, as before (the note of that day in ADR 0015).
Since the same day a ledger with a closing entry is read one hour after its latest entry
as a time, and a ledger without one is read at the time it was read at.
Everything here is synthetic.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import src.pilot.timing as timing_module
from src.pilot import ledger as ledger_module
from src.pilot.cli import main as pilot_cli
from src.pilot.ledger import CLOSED_WITHOUT_COMPLETION, CLOSING_REASON_CATEGORY, matter_ledger
from src.pilot.metrics import build_parent_outcome_view, to_parent_ledger
from src.pilot.models import PilotIntake
from src.pilot.parent_bridge import parent_module, parent_request
from src.pilot.scenario_runner import ScenarioRunner
from src.pilot.service import PilotService, Stamp
from src.pilot.state_machine import TERMINAL_STATES
from tests.pilot_support import OWNER, REQUESTER, make_service, revision, scenario, state

V1 = "legal-function-os.service-event-ledger.v1"
V2 = "legal-function-os.service-event-ledger.v2"
CLOSED = "closed_without_completion"
NOTE = "Customer paused the deal; closing without delivery."
REASON = "Outside the pilot charter: the customer asks for uncapped liability."
PAUSE = "Waiting for the signed order form from the sales team."
QUESTION = "Which order form does this draft belong to?"
ANSWER = "Order form OF-2026-118."
DOCS = Path(__file__).resolve().parents[1] / "docs"


def _run(
    service: PilotService,
    scenario_id: str,
    last_step: str,
    matter_id: str | None = None,
    stamped: dict[str, str] | None = None,
) -> str:
    """Run a script up to ``last_step``; ``matter_id`` runs it as another matter.

    ``stamped`` gives a step another scripted time, by its id.
    """

    script = scenario(scenario_id)
    if matter_id is not None:
        script = {**script, "matter_id": matter_id}
    runner = ScenarioRunner(service)
    for step in script["steps"]:
        if step.get("restart"):
            continue
        if stamped and step.get("id") in stamped:
            step = {**step, "at": stamped[step["id"]]}
        record = runner.run_step(script, step)
        assert record["passed"], record
        if step.get("id") == last_step:
            return str(script["matter_id"])
    raise AssertionError(f"scenario {scenario_id} has no step {last_step}")


def _command(
    service: PilotService,
    actor: str,
    command: str,
    matter_id: str,
    at: str,
    effort: int | None = None,
    **args: str,
) -> None:
    """One command at a scripted time, as a scenario step gives it."""

    stamp = Stamp(fixture_at=at, effort_minutes=effort) if effort else Stamp(fixture_at=at)
    service.execute(actor, matter_id, command, revision(service, matter_id), args, stamp)


def _entries(service: PilotService, matter_id: str) -> list[dict[str, Any]]:
    _, ledger = to_parent_ledger(service.store)
    return [e for e in ledger["events"] if e["request_id"] == matter_id]


def _kinds(entries: list[dict[str, Any]]) -> list[str]:
    return [e["event_type"] for e in entries]


def _row(service: PilotService, matter_id: str) -> dict[str, Any]:
    [row] = [
        r
        for r in build_parent_outcome_view(service.store)["requests"]
        if r["request_id"] == matter_id
    ]
    return row


def _timing(service: PilotService, matter_id: str) -> dict[str, Any]:
    """The room's timing of a matter, read as the service reads it for a reviewer."""

    with service.store.reading() as connection:
        matter = service._matter(connection, matter_id)
        body, _ = service._version(connection, matter_id, matter["current_version"])
        _, events, now = service._events_and_now(connection, matter_id)
    return timing_module.matter_timing(
        matter_id,
        body.intake,
        events,
        closed=matter["state"] in TERMINAL_STATES,
        withdrawn=matter["state"] in {"declined", "duplicate"}
        or matter["closed_outcome"] == "withdrawn_without_delivery",
        now=now,
    )


# -- the problem, and the decision ---------------------------------------------------------


def _one_of_each(service: PilotService) -> dict[str, str]:
    """A delivered matter and one withdrawn, one declined and one duplicate matter."""

    delivered = _run(service, "specialist-revision", "B45")
    withdrawn = _run(service, "routine", "A06", matter_id="PM-WITHDRAWN-004")
    _command(service, REQUESTER, "withdraw", withdrawn, "2026-09-07T09:40:00Z", note=NOTE)
    declined = _run(service, "blocked", "C03")
    _command(service, OWNER, "decline", declined, "2026-09-08T11:30:00Z", reason=REASON)
    duplicate = _run(service, "routine", "A02", matter_id="PM-DUPLICATE-005")
    _command(
        service,
        OWNER,
        "mark_duplicate",
        duplicate,
        "2026-09-07T09:00:00Z",
        original_matter_id=delivered,
        reason=REASON,
    )
    assert [state(service, m) for m in (delivered, withdrawn, declined, duplicate)] == [
        "closed",
        "closed",
        "declined",
        "duplicate",
    ]
    return {
        "delivered": delivered,
        "withdrawn": withdrawn,
        "declined": declined,
        "duplicate": duplicate,
    }


def test_matters_closed_without_delivery_close_in_the_parent_outcome_view(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    matters = _one_of_each(service)

    requests, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V2
    # The ledger is read one hour after its latest entry, the accepted delivery.
    assert ledger["as_of_utc"] == "2026-09-10T10:00:00Z"
    view = build_parent_outcome_view(service.store)
    assert view["schema"] == "legal-function-os.outcome-control-tower.v2"
    assert view["source"]["ledger_schema"] == V2
    summary = view["executive_summary"]
    assert (
        summary["requests"],
        summary["completed_requests"],
        summary["open_requests"],
        summary["stalled_requests"],
    ) == (4, 1, 0, 0)
    assert summary["closed_without_completion_requests"] == 3
    assert summary["closed_without_completion_by_reason"] == {
        "declined": 1,
        "duplicate": 1,
        "withdrawn": 1,
    }
    assert summary["states"] == {"closed_without_completion": 3, "completed": 1}
    assert view["action_queue"] == []
    rows = {row["request_id"]: row for row in view["requests"]}
    for reason in ("withdrawn", "declined", "duplicate"):
        row = rows[matters[reason]]
        assert (row["state"], row["closed_without_completion_reason"]) == (CLOSED, reason)
        assert (row["stalled"], row["inactive_business_hours"]) == (False, 0.0)
        assert row["resolution_sla"] == "not_applicable"
        # Each got a first response from legal, and it is measured.
        assert row["response_sla"] == "met"
    delivered = rows[matters["delivered"]]
    assert (delivered["state"], delivered["closed_without_completion_reason"]) == (
        "completed",
        None,
    )
    assert delivered["resolution_sla"] == "met"
    # Not completed work: one request of four is completed.
    assert summary["throughput_rate"] == 0.25
    assert summary["resolution_sla_attainment"] == 1.0
    assert summary["response_sla_attainment"] == 1.0


def test_without_the_closing_entries_the_three_rows_were_open_and_stalled(tmp_path: Path) -> None:
    # What the view showed until 2026-12-10: the ledger of the same store without its
    # closing entries, in the first format, read at the same time.
    service = make_service(tmp_path)
    matters = _one_of_each(service)
    requests, ledger = to_parent_ledger(service.store)
    before = {
        "schema": V1,
        "as_of_utc": ledger["as_of_utc"],
        "events": [e for e in ledger["events"] if e["event_type"] != CLOSED],
    }
    assert len(before["events"]) == len(ledger["events"]) - 3

    tower = parent_module("outcome_control_tower")
    config = json.loads(
        parent_module("bundled").bundled_path("outcome_config.json").read_text("utf-8")
    )
    view = tower.build_outcome_control_tower(requests, before, config)

    assert view["schema"] == "legal-function-os.outcome-control-tower.v1"
    summary = view["executive_summary"]
    assert (summary["completed_requests"], summary["open_requests"]) == (1, 3)
    assert summary["stalled_requests"] == 3
    assert sorted(item["request_id"] for item in view["action_queue"]) == sorted(
        matters[reason] for reason in ("withdrawn", "declined", "duplicate")
    )
    rows = {row["request_id"]: row for row in view["requests"]}
    assert [rows[matters[r]]["state"] for r in ("withdrawn", "declined", "duplicate")] == [
        "work_started",
        "acknowledged",
        "acknowledged",
    ]
    assert all(rows[matters[r]]["resolution_sla"] == "open" for r in ("withdrawn", "declined"))
    # The first format has no closing event: it refuses the ledger as it is written now.
    with pytest.raises(ValueError, match="unsupported event_type closed_without_completion"):
        tower.build_outcome_control_tower(requests, {**ledger, "schema": V1}, config)


# -- each state a matter can be closed in --------------------------------------------------

# A withdrawal: (script, last step before it, pilot state, time, what the ledger ends with
# before the withdrawal, what the withdrawal adds).
WITHDRAWALS = {
    "triage": ("routine", "A02", "triage", "2026-09-07T08:30:00Z", "submitted", [CLOSED]),
    "assignment": (
        "routine",
        "A05",
        "assignment",
        "2026-09-07T09:17:00Z",
        "acknowledged",
        [CLOSED],
    ),
    "review": ("routine", "A06", "review", "2026-09-07T09:40:00Z", "work_started", [CLOSED]),
    "review, a question to the requester open": (
        "specialist-revision",
        "B22",
        "review",
        "2026-09-08T16:00:00Z",
        "waiting_on_business",
        [CLOSED],
    ),
    "review, the question answered": (
        "specialist-revision",
        "B26",
        "review",
        "2026-09-09T10:00:00Z",
        "resumed",
        [CLOSED],
    ),
    "revision_requested": (
        "specialist-revision",
        "B30",
        "revision_requested",
        "2026-09-09T11:45:00Z",
        "resumed",
        [CLOSED],
    ),
    "revised": (
        "specialist-revision",
        "B31",
        "revised",
        "2026-09-09T11:55:00Z",
        "resumed",
        [CLOSED],
    ),
    "approved": ("routine", "A11", "approved", "2026-09-07T14:05:00Z", "approved", [CLOSED]),
    "ready_for_delivery": (
        "routine",
        "A12",
        "ready_for_delivery",
        "2026-09-07T14:20:00Z",
        "approved",
        [CLOSED],
    ),
}


# The requester can withdraw in every state. A matter owner is on a matter only once triage
# is completed, so in triage the owner closes it with a triage verb (the next test).
WITHDRAWN_BY = [
    pytest.param(case, actor, id=f"{case}, by the {who}")
    for case in sorted(WITHDRAWALS)
    for who, actor in (("requester", REQUESTER), ("matter owner", OWNER))
    if (case, actor) != ("triage", OWNER)
]


@pytest.mark.parametrize(("case", "actor"), WITHDRAWN_BY)
def test_a_withdrawal_closes_the_row_from_each_state(tmp_path: Path, case: str, actor: str) -> None:
    script, last, reached, at, ends_with, added = WITHDRAWALS[case]
    service = make_service(tmp_path)
    matter_id = _run(service, script, last)
    assert state(service, matter_id) == reached
    _, before = to_parent_ledger(service.store)
    assert before["schema"] == V1
    assert _kinds(before["events"])[-1] == ends_with
    open_row = _row(service, matter_id)
    assert open_row["state"] == ends_with and open_row["resolution_sla"] == "open"

    _command(service, actor, "withdraw", matter_id, at, effort=7, note=NOTE)

    assert state(service, matter_id) == "closed"
    _, after = to_parent_ledger(service.store)
    assert after["schema"] == V2
    # What stood in the ledger stands there unchanged, and the closing entry follows it.
    assert after["events"][: len(before["events"])] == before["events"]
    # The ledger is read one hour after its latest entry, which is now the closing entry.
    read_at = datetime.fromisoformat(at.replace("Z", "+00:00")) + timedelta(hours=1)
    assert after["as_of_utc"] == read_at.isoformat().replace("+00:00", "Z")
    assert after["as_of_utc"] > before["as_of_utc"]
    tail = after["events"][len(before["events"]) :]
    assert _kinds(tail) == added
    closing = tail[-1]
    assert closing == {
        "event_id": f"{matter_id}-{len(after['events']):02d}",
        "request_id": matter_id,
        "event_type": CLOSED,
        "occurred_at_utc": at,
        "actor_role": "Business Requester" if actor == REQUESTER else "Legal Counsel",
        "note": "Pilot event matter_withdrawn (synthetic).",
        "reason_category": "withdrawn",
        # Effort recorded since the last reported event travels with the closing entry.
        "effort_minutes": closing["effort_minutes"],
    }
    assert closing["effort_minutes"] >= 7
    row = _row(service, matter_id)
    assert (row["state"], row["closed_without_completion_reason"]) == (CLOSED, "withdrawn")
    assert (row["stalled"], row["resolution_sla"]) == (False, "not_applicable")
    assert row["last_event_at_utc"] == at.replace("Z", "+00:00")
    # The response target is measured as it was before the withdrawal.
    assert (row["response_sla"], row["first_response_business_hours"]) == (
        open_row["response_sla"],
        open_row["first_response_business_hours"],
    )
    assert (row["response_sla"] == "unmeasured") is (case == "triage")
    # The room's timing reads the closed row: measured to the withdrawal, no target.
    timing = _timing(service, matter_id)
    assert (timing["available"], timing["open"], timing["measured_to"]) == (True, False, at)
    assert timing["resolution_sla"] == "not_applicable"
    assert timing["business_hours"] == row["gross_cycle_business_hours"]
    assert timing["business_wait_hours"] == row["business_wait_hours"]


def _snooze_question(service: PilotService, matter_id: str) -> None:
    _command(
        service, OWNER, "snooze", matter_id, "2026-09-08T11:10:00Z", reason=PAUSE, question=QUESTION
    )


def _snooze_until(until: str) -> Any:
    def snooze(service: PilotService, matter_id: str) -> None:
        _command(
            service, OWNER, "snooze", matter_id, "2026-09-08T11:10:00Z", reason=PAUSE, until=until
        )

    return snooze


def _snooze_answered(service: PilotService, matter_id: str) -> None:
    _snooze_question(service, matter_id)
    _command(service, REQUESTER, "answer_snooze", matter_id, "2026-09-08T13:10:00Z", answer=ANSWER)


# A matter in triage: (what happens before the closing, time of the closing, what the
# ledger ends with before it, what the closing adds as (event type, time)).
IN_TRIAGE = {
    "not acknowledged": (None, "2026-09-08T11:30:00Z", "submitted", ["acknowledged", CLOSED]),
    "snoozed with a question": (
        _snooze_question,
        "2026-09-08T15:30:00Z",
        "waiting_on_business",
        ["resumed", CLOSED],
    ),
    "snoozed until a time not yet reached": (
        _snooze_until("2026-09-10T09:00:00Z"),
        "2026-09-09T15:30:00Z",
        "waiting_on_business",
        ["resumed", CLOSED],
    ),
    "snoozed until a time that has passed": (
        _snooze_until("2026-09-09T09:00:00Z"),
        "2026-09-09T15:30:00Z",
        "waiting_on_business",
        ["resumed", CLOSED],
    ),
    "snooze answered": (_snooze_answered, "2026-09-08T15:30:00Z", "resumed", [CLOSED]),
}
TRIAGE_VERBS = {
    "decline": ("matter_declined", "declined", "declined"),
    "mark_duplicate": ("matter_marked_duplicate", "duplicate", "duplicate"),
    "withdraw": ("matter_withdrawn", "closed", "withdrawn"),
}


@pytest.mark.parametrize("verb", sorted(TRIAGE_VERBS))
@pytest.mark.parametrize("case", sorted(IN_TRIAGE))
def test_a_closing_in_triage_closes_the_row(tmp_path: Path, case: str, verb: str) -> None:
    before_closing, at, ends_with, added = IN_TRIAGE[case]
    event_name, final_state, reason = TRIAGE_VERBS[verb]
    if verb == "withdraw" and case == "not acknowledged":
        # A withdrawal is no response of legal: the request closes from `submitted`.
        added = [CLOSED]
    service = make_service(tmp_path)
    original = _run(service, "routine", "A13")
    matter_id = _run(service, "blocked", "C03")
    assert state(service, matter_id) == "triage"
    if before_closing is not None:
        before_closing(service, matter_id)
    before = _entries(service, matter_id)
    assert _kinds(before)[-1] == ends_with

    if verb == "decline":
        _command(service, OWNER, "decline", matter_id, at, effort=4, reason=REASON)
    elif verb == "mark_duplicate":
        _command(
            service, OWNER, "mark_duplicate", matter_id, at, effort=4,
            original_matter_id=original, reason=REASON,
        )  # fmt: skip
    else:
        _command(service, REQUESTER, "withdraw", matter_id, at, effort=4, note=NOTE)

    assert state(service, matter_id) == final_state
    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V2
    after = [e for e in ledger["events"] if e["request_id"] == matter_id]
    tail = after[len(before) :]
    if case == "snoozed until a time that has passed":
        # The snooze ran out at its time, before the closing: the wait ended there, as it
        # did before, and the request closes from `resumed` at the time of the closing.
        assert after[: len(before)] == before
        assert [(e["event_type"], e["occurred_at_utc"]) for e in tail] == [
            ("resumed", "2026-09-09T09:00:00Z"),
            (CLOSED, at),
        ]
    else:
        assert after[: len(before)] == before
        assert [(e["event_type"], e["occurred_at_utc"]) for e in tail] == [
            (kind, at) for kind in added
        ]
    closing = tail[-1]
    assert closing["reason_category"] == reason
    assert closing["note"] == f"Pilot event {event_name} (synthetic)."
    assert closing["event_id"] == f"{matter_id}-{len(after):02d}"
    # The effort of the closing command travels with the first entry it writes.
    efforts = [e.get("effort_minutes") for e in tail]
    if case != "snoozed until a time that has passed":
        assert efforts[0] is not None and efforts[0] >= 4
        assert efforts[1:] == [None] * (len(tail) - 1)
    row = _row(service, matter_id)
    assert (row["state"], row["closed_without_completion_reason"]) == (CLOSED, reason)
    assert (row["stalled"], row["resolution_sla"]) == (False, "not_applicable")
    # A decline or a duplicate is legal's response; a snooze was one already. A request
    # withdrawn before any response has none.
    responded = not (verb == "withdraw" and case == "not acknowledged")
    assert (row["response_sla"] != "unmeasured") is responded
    assert (row["first_response_business_hours"] is not None) is responded
    # The delivered matter beside it is a completed row, as before.
    assert _row(service, original)["state"] == "completed"
    timing = _timing(service, matter_id)
    assert (timing["available"], timing["open"], timing["measured_to"]) == (True, False, at)
    assert timing["resolution_sla"] == "not_applicable"


def test_a_closing_long_past_closes_a_row_that_would_be_stalled(tmp_path: Path) -> None:
    # The declined matter closed two working days before the ledger is read. Until
    # 2026-12-10 its row was open and counted as stalled by then.
    service = make_service(tmp_path)
    declined = _run(service, "blocked", "C03")
    _command(service, OWNER, "decline", declined, "2026-09-08T11:30:00Z", reason=REASON)
    delivered = _run(service, "specialist-revision", "B45")  # accepted on 2026-09-10
    view = build_parent_outcome_view(service.store)
    assert view["executive_summary"]["stalled_requests"] == 0
    rows = {row["request_id"]: row for row in view["requests"]}
    assert rows[declined]["gross_cycle_business_hours"] == 1.42  # 10:05 to 11:30
    assert rows[delivered]["state"] == "completed"


# -- what is left out -----------------------------------------------------------------------


def test_a_draft_withdrawn_before_it_reached_legal_writes_nothing(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    delivered = _run(service, "routine", "A13")
    _, before = to_parent_ledger(service.store)
    draft = _run(service, "blocked", "C01")
    _command(service, REQUESTER, "withdraw", draft, "2026-09-08T10:02:00Z", note=NOTE)
    assert state(service, draft) == "closed"

    requests, ledger = to_parent_ledger(service.store)
    assert [r["id"] for r in requests] == [delivered]
    assert ledger == before and ledger["schema"] == V1


def test_a_closing_without_a_scripted_time_leaves_the_row_open(tmp_path: Path) -> None:
    # The rehearsal's ledger holds scripted events only. A closing command without a
    # scripted time is not in it, so the row stays open there, as before. The room
    # measures the matter on the recorded clock, where the closing has a time.
    service = make_service(tmp_path)
    matter_id = _run(service, "routine", "A06")
    _, before = to_parent_ledger(service.store)
    service.withdraw(OWNER, matter_id, revision(service, matter_id), note=NOTE)
    assert state(service, matter_id) == "closed"

    _, ledger = to_parent_ledger(service.store)
    assert ledger == before and ledger["schema"] == V1
    assert _row(service, matter_id)["state"] == "work_started"
    timing = _timing(service, matter_id)
    assert (timing["clock"], timing["open"]) == ("recorded", False)
    assert timing["resolution_sla"] == "not_applicable"


# -- a closing at a time the parent would not take (2026-12-14) ----------------------------

# The parent refuses a whole ledger in which an entry of a request is earlier than the
# entry before it. A closing stamped before the latest ledger entry of its matter:
# (script, last step before it, its scripted time, the latest entry and its time).
STAMPED_EARLY = {
    # The store the defect was shown on: the first script up to A06, where the ledger
    # ends with `work_started` at 09:20, and a withdrawal stamped 09:00.
    "in review, before work started": (
        "routine",
        "A06",
        "2026-09-07T09:00:00Z",
        ("work_started", "2026-09-07T09:20:00Z"),
    ),
    # One minute before that entry, written with another offset: 09:19 in UTC. Times are
    # compared as times and not as text.
    "in review, one minute before, written with an offset": (
        "routine",
        "A06",
        "2026-09-07T11:19:00+02:00",
        ("work_started", "2026-09-07T09:20:00Z"),
    ),
    "a question to the requester open, before the wait began": (
        "specialist-revision",
        "B22",
        "2026-09-08T09:00:00Z",
        ("waiting_on_business", "2026-09-08T12:00:00Z"),
    ),
    "in triage, before the submission": (
        "blocked",
        "C03",
        "2026-09-08T09:00:00Z",
        ("submitted", "2026-09-08T10:05:00Z"),
    ),
}


@pytest.mark.parametrize("case", sorted(STAMPED_EARLY))
def test_a_closing_stamped_before_the_latest_entry_leaves_the_row_open(
    tmp_path: Path, case: str
) -> None:
    script, last, at, latest = STAMPED_EARLY[case]
    service = make_service(tmp_path)
    matter_id = _run(service, script, last)
    _, before = to_parent_ledger(service.store)
    assert before["schema"] == V1
    assert (before["events"][-1]["event_type"], before["events"][-1]["occurred_at_utc"]) == latest
    assert datetime.fromisoformat(at.replace("Z", "+00:00")) < datetime.fromisoformat(
        latest[1].replace("Z", "+00:00")
    )
    view_before = build_parent_outcome_view(service.store)

    _command(service, REQUESTER, "withdraw", matter_id, at, effort=7, note=NOTE)

    assert state(service, matter_id) == "closed"
    # No closing entry: the ledger is the one it was, in the first format, text for text.
    _, after = to_parent_ledger(service.store)
    assert json.dumps(after) == json.dumps(before)
    assert CLOSED not in _kinds(after["events"])
    # The view of the store is built, and it is the view the store gave before the
    # closing. Until 2026-12-14 the closing entry was written at its scripted time, and
    # the parent refused the ledger: "event ... is out of chronological order".
    view = build_parent_outcome_view(service.store)
    assert view == view_before
    assert view["schema"] == "legal-function-os.outcome-control-tower.v1"
    row = _row(service, matter_id)
    assert (row["state"], row["resolution_sla"]) == (latest[0], "open")
    # The room has no timing for it, as before: it reads a closed matter at the time of
    # its closing event, and the parent refuses an entry after the time a ledger is read.
    timing = _timing(service, matter_id)
    assert (timing["clock"], timing["available"]) == ("scripted", False)
    assert re.fullmatch(rf"event {matter_id}-0\d occurs after as_of_utc", timing["reason"])


def test_a_row_left_open_so_stands_beside_a_row_that_closes(tmp_path: Path) -> None:
    # Another matter of the store closes at a time the parent takes: the ledger is
    # written in the second format for it, and the matter stamped early keeps its row.
    service = make_service(tmp_path)
    declined = _run(service, "blocked", "C03")
    _command(service, OWNER, "decline", declined, "2026-09-08T11:30:00Z", reason=REASON)
    early = _run(service, "routine", "A06")
    _command(service, REQUESTER, "withdraw", early, "2026-09-07T09:00:00Z", note=NOTE)

    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V2
    assert _kinds(_entries(service, early))[-1] == "work_started"
    assert _kinds(_entries(service, declined))[-2:] == ["acknowledged", CLOSED]
    view = build_parent_outcome_view(service.store)
    summary = view["executive_summary"]
    assert (summary["requests"], summary["open_requests"]) == (2, 1)
    assert summary["closed_without_completion_requests"] == 1
    rows = {row["request_id"]: row for row in view["requests"]}
    assert (rows[early]["state"], rows[early]["closed_without_completion_reason"]) == (
        "work_started",
        None,
    )
    assert (rows[declined]["state"], rows[declined]["closed_without_completion_reason"]) == (
        CLOSED,
        "declined",
    )


@pytest.mark.parametrize("at", ["2026-09-07T09:20:00Z", "2026-09-07T11:20:00+02:00"])
def test_a_closing_at_the_time_of_the_latest_entry_closes_the_row(tmp_path: Path, at: str) -> None:
    # The parent takes two entries of a request at the same time: the first format
    # already holds `assigned` and `work_started` so. A closing stamped at exactly the
    # time of the latest entry is therefore written, and the row closes.
    service = make_service(tmp_path)
    matter_id = _run(service, "routine", "A06")
    _, before = to_parent_ledger(service.store)
    assert [(e["event_type"], e["occurred_at_utc"]) for e in before["events"][-2:]] == [
        ("assigned", "2026-09-07T09:20:00Z"),
        ("work_started", "2026-09-07T09:20:00Z"),
    ]

    _command(service, REQUESTER, "withdraw", matter_id, at, note=NOTE)

    _, after = to_parent_ledger(service.store)
    assert after["schema"] == V2
    assert after["events"][: len(before["events"])] == before["events"]
    [closing] = after["events"][len(before["events"]) :]
    assert (closing["event_type"], closing["occurred_at_utc"]) == (CLOSED, at)
    assert closing["reason_category"] == "withdrawn"
    row = _row(service, matter_id)
    assert (row["state"], row["closed_without_completion_reason"]) == (CLOSED, "withdrawn")
    # The same moment in either offset: 09:20 in UTC, the time of the entry before it.
    assert datetime.fromisoformat(row["last_event_at_utc"]) == datetime.fromisoformat(
        "2026-09-07T09:20:00+00:00"
    )
    assert (row["stalled"], row["resolution_sla"]) == (False, "not_applicable")
    timing = _timing(service, matter_id)
    assert (timing["available"], timing["open"]) == (True, False)
    assert timing["measured_to"] == "2026-09-07T09:20:00Z"


@pytest.mark.parametrize("at", ["not a time", "2026-09-07T09:40:00"])
def test_a_closing_whose_scripted_time_is_no_time_with_a_zone_leaves_the_row_open(
    tmp_path: Path, at: str
) -> None:
    # The parent refuses a time it cannot read and a time without a zone, and the
    # rehearsal reads its ledger one hour after the latest entry. No time is made up for
    # such a closing: it writes no entry, like a closing without a scripted time.
    service = make_service(tmp_path)
    matter_id = _run(service, "routine", "A06")
    _, before = to_parent_ledger(service.store)
    view_before = build_parent_outcome_view(service.store)

    _command(service, REQUESTER, "withdraw", matter_id, at, note=NOTE)

    assert state(service, matter_id) == "closed"
    _, after = to_parent_ledger(service.store)
    assert json.dumps(after) == json.dumps(before) and after["schema"] == V1
    assert build_parent_outcome_view(service.store) == view_before
    assert _row(service, matter_id)["state"] == "work_started"


def _snoozed_then(verb: str) -> Any:
    def close(service: PilotService, matter_id: str, original: str) -> None:
        _snooze_question(service, matter_id)  # the wait begins at 11:10
        if verb == "withdraw":
            _command(service, REQUESTER, verb, matter_id, "2026-09-08T10:30:00Z", note=NOTE)
        else:
            _command(service, OWNER, verb, matter_id, "2026-09-08T10:30:00Z", reason=REASON)

    return close


def _unacknowledged(verb: str) -> Any:
    def close(service: PilotService, matter_id: str, original: str) -> None:
        at = "2026-09-08T09:00:00Z"  # the request was submitted at 10:05
        if verb == "mark_duplicate":
            _command(
                service, OWNER, verb, matter_id, at, original_matter_id=original, reason=REASON
            )
        else:
            _command(service, OWNER, verb, matter_id, at, reason=REASON)

    return close


# Known and unchanged (ADR 0015, "What stays out"): a closing that is reported as an entry
# of its own before it closes, stamped before the entry before it. (what happens, how the
# ledger of the matter ends, the entry the parent refuses.)
OUT_OF_ORDER_AS_BEFORE = {
    "a decline on a request that was never acknowledged, before the submission": (
        _unacknowledged("decline"),
        [("submitted", "2026-09-08T10:05:00Z"), ("acknowledged", "2026-09-08T09:00:00Z")],
        "02",
    ),
    "a duplicate on a request that was never acknowledged, before the submission": (
        _unacknowledged("mark_duplicate"),
        [("submitted", "2026-09-08T10:05:00Z"), ("acknowledged", "2026-09-08T09:00:00Z")],
        "02",
    ),
    "a withdrawal that ends a snooze, before the snooze": (
        _snoozed_then("withdraw"),
        [("waiting_on_business", "2026-09-08T11:10:00Z"), ("resumed", "2026-09-08T10:30:00Z")],
        "06",
    ),
    "a decline that ends a snooze, before the snooze": (
        _snoozed_then("decline"),
        [("waiting_on_business", "2026-09-08T11:10:00Z"), ("resumed", "2026-09-08T10:30:00Z")],
        "06",
    ),
}


@pytest.mark.parametrize("case", sorted(OUT_OF_ORDER_AS_BEFORE))
def test_an_entry_stamped_before_the_entry_before_it_stops_the_view_as_before(
    tmp_path: Path, case: str
) -> None:
    # Not changed on 2026-12-14, and so before the second format: the entry the closing
    # is reported as is written at the scripted time of the closing, the parent refuses
    # the ledger for it, and the store has no parent outcome view. The closing entry
    # would lie before the latest entry as well and is not written, so the ledger is the
    # one it was before the second format: in the first format, with no closing entry.
    close, ends_with, refused = OUT_OF_ORDER_AS_BEFORE[case]
    service = make_service(tmp_path)
    original = _run(service, "routine", "A13")
    matter_id = _run(service, "blocked", "C03")
    close(service, matter_id, original)
    assert state(service, matter_id) in {"closed", "declined", "duplicate"}

    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V1
    entries = [e for e in ledger["events"] if e["request_id"] == matter_id]
    assert [(e["event_type"], e["occurred_at_utc"]) for e in entries[-2:]] == ends_with
    assert CLOSED not in _kinds(ledger["events"])
    with pytest.raises(ValueError) as refusal:
        build_parent_outcome_view(service.store)
    assert str(refusal.value) == (
        f"event {matter_id}-{refused} is out of chronological order for {matter_id}"
    )


# -- the time a rehearsal ledger is read at (2026-12-14) -----------------------------------

# The rehearsal reads its ledger one hour after the latest entry. Until 2026-12-14 it found
# the latest entry of every ledger by comparing the times as text, and the note of that day
# in ADR 0015 recorded it as a limit. The owner's delegate decided it the same day: a ledger
# with a closing entry, which is written in the second format, compares the times as times,
# and a ledger without one, which is written in the first format, is written as it was.
#
# A withdrawal of the first script's matter in review, where the ledger ends with
# `work_started` at 09:20:00Z: (its scripted time, the time the ledger is read at).
READ_AT = {
    # A whole second in UTC that ends in `Z`, as every scripted time of the three scripts
    # is: the read time is written as it was.
    "after the latest entry, in UTC": ("2026-09-07T09:40:00Z", "2026-09-07T10:40:00Z"),
    # The store the limit was shown on. 08:00 at -05:00 is 13:00 in UTC, and as text it
    # stands before 09:20 in UTC. The read time carries the offset of the latest entry.
    "after it, with another offset": ("2026-09-07T08:00:00-05:00", "2026-09-07T09:00:00-05:00"),
    # 10:00 in UTC. Until 2026-12-14 this ledger was read at 10:20:00Z, twenty minutes
    # after its latest entry, and the view was built.
    "after it and within the hour, with another offset": (
        "2026-09-07T05:00:00-05:00",
        "2026-09-07T06:00:00-05:00",
    ),
    # A fraction of a second is kept. As text, a time that ends in `.500000Z` stands
    # before the same second that ends in `Z`, so this ledger was read at 10:20:00Z.
    "half a second after it": ("2026-09-07T09:20:00.500000Z", "2026-09-07T10:20:00.500000Z"),
    # An offset of zero is written `Z`.
    "after it, with an offset of zero": ("2026-09-07T09:40:00+00:00", "2026-09-07T10:40:00Z"),
    # The moment of the latest entry in another offset. Of entries at one moment the
    # latest as text is taken, here the closing entry, as it was before that day.
    "at its moment, with another offset": (
        "2026-09-07T11:20:00+02:00",
        "2026-09-07T12:20:00+02:00",
    ),
    "at its moment, with an offset of zero": ("2026-09-07T09:20:00+00:00", "2026-09-07T10:20:00Z"),
}


def _moment(at: str) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00"))


@pytest.mark.parametrize("case", sorted(READ_AT))
def test_a_ledger_with_a_closing_entry_is_read_one_hour_after_its_latest_entry_as_a_time(
    tmp_path: Path, case: str
) -> None:
    at, read_at = READ_AT[case]
    service = make_service(tmp_path)
    matter_id = _run(service, "routine", "A06")
    _command(service, REQUESTER, "withdraw", matter_id, at, note=NOTE)

    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V2
    assert [(e["event_type"], e["occurred_at_utc"]) for e in ledger["events"][-2:]] == [
        ("work_started", "2026-09-07T09:20:00Z"),
        (CLOSED, at),
    ]
    assert ledger["as_of_utc"] == read_at
    # It is one hour after the closing entry, which no entry of the ledger is later than,
    # so it lies before no entry.
    assert _moment(read_at) - _moment(at) == timedelta(hours=1)
    assert all(_moment(e["occurred_at_utc"]) <= _moment(at) for e in ledger["events"])
    # The parent reads the ledger at that time: the view is built, and the row is closed
    # as withdrawn.
    view = build_parent_outcome_view(service.store)
    assert view["schema"] == "legal-function-os.outcome-control-tower.v2"
    assert view["generated_at_utc"] == _moment(read_at).isoformat()
    [row] = view["requests"]
    assert (row["state"], row["closed_without_completion_reason"]) == (CLOSED, "withdrawn")
    assert (row["stalled"], row["resolution_sla"]) == (False, "not_applicable")
    assert datetime.fromisoformat(row["last_event_at_utc"]) == _moment(at)


def test_the_store_the_limit_was_shown_on_has_a_view_with_the_row_closed(tmp_path: Path) -> None:
    # The first script up to `work_started` at 09:20:00Z, then a withdrawal stamped 08:00
    # at -05:00, which is 13:00 in UTC. As text the entry at 09:20 is the latest, as a time
    # the closing entry is.
    other_offset = "2026-09-07T08:00:00-05:00"
    as_text, as_time = (
        sorted([other_offset, "2026-09-07T09:20:00Z"], key=key)[-1] for key in (str, _moment)
    )
    assert (as_text, as_time) == ("2026-09-07T09:20:00Z", other_offset)
    service = make_service(tmp_path)
    matter_id = _run(service, "routine", "A06")
    _, before = to_parent_ledger(service.store)
    assert (before["schema"], before["as_of_utc"]) == (V1, "2026-09-07T10:20:00Z")
    _command(service, REQUESTER, "withdraw", matter_id, other_offset, note=NOTE)

    requests, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V2
    assert ledger["events"][:-1] == before["events"]
    assert (ledger["events"][-1]["event_type"], ledger["events"][-1]["occurred_at_utc"]) == (
        CLOSED,
        other_offset,
    )
    # Read one hour after the closing entry: 14:00 in UTC, written with its offset.
    assert ledger["as_of_utc"] == "2026-09-07T09:00:00-05:00"
    assert _moment(ledger["as_of_utc"]) == _moment("2026-09-07T14:00:00Z")
    view = build_parent_outcome_view(service.store)
    assert view["schema"] == "legal-function-os.outcome-control-tower.v2"
    summary = view["executive_summary"]
    assert (summary["requests"], summary["open_requests"]) == (1, 0)
    assert summary["closed_without_completion_by_reason"] == {
        "declined": 0,
        "duplicate": 0,
        "withdrawn": 1,
    }
    row = _row(service, matter_id)
    assert (row["state"], row["closed_without_completion_reason"]) == (CLOSED, "withdrawn")
    assert (row["stalled"], row["resolution_sla"]) == (False, "not_applicable")
    assert datetime.fromisoformat(row["last_event_at_utc"]) == _moment(other_offset)
    # Until 2026-12-14 this ledger was read at 10:20:00Z, one hour after the latest entry
    # as text. The parent refuses the same ledger read at that time, and the store had no
    # parent outcome view.
    tower = parent_module("outcome_control_tower")
    config = json.loads(
        parent_module("bundled").bundled_path("outcome_config.json").read_text("utf-8")
    )
    with pytest.raises(ValueError) as refusal:
        tower.build_outcome_control_tower(
            requests, {**ledger, "as_of_utc": "2026-09-07T10:20:00Z"}, config
        )
    assert str(refusal.value) == f"event {matter_id}-05 occurs after as_of_utc"
    # The room's ledger of one matter has no such comparison: it reads a closed matter at
    # the time of its closing event, in UTC, and had a timing for this matter before.
    timing = _timing(service, matter_id)
    assert (timing["available"], timing["open"]) == (True, False)
    assert (timing["as_of"], timing["measured_to"]) == (
        "2026-09-07T13:00:00Z",
        "2026-09-07T13:00:00Z",
    )


def test_every_entry_of_a_ledger_with_a_closing_entry_is_compared_as_a_time(
    tmp_path: Path,
) -> None:
    # The comparison is the ledger's, not the closing entry's. A declined matter closes at
    # 11:30:00Z, and the review of another matter starts at 08:00 at -05:00 the same day,
    # which is 13:00 in UTC. As text the closing entry is the latest, as a time the start
    # of the review is. Until 2026-12-14 the ledger was read at 12:30:00Z and refused
    # ("event PM-ROUTINE-001-03 occurs after as_of_utc").
    other_offset = "2026-09-08T08:00:00-05:00"
    service = make_service(tmp_path / "another entry")
    declined = _run(service, "blocked", "C03")
    _command(service, OWNER, "decline", declined, "2026-09-08T11:30:00Z", reason=REASON)
    open_matter = _run(service, "routine", "A06", stamped={"A06": other_offset})
    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V2
    assert max(e["occurred_at_utc"] for e in ledger["events"]) == "2026-09-08T11:30:00Z"
    assert ledger["as_of_utc"] == "2026-09-08T09:00:00-05:00"
    rows = {row["request_id"]: row for row in build_parent_outcome_view(service.store)["requests"]}
    assert (rows[declined]["state"], rows[declined]["closed_without_completion_reason"]) == (
        CLOSED,
        "declined",
    )
    assert rows[open_matter]["state"] == "work_started"
    assert datetime.fromisoformat(rows[open_matter]["last_event_at_utc"]) == _moment(other_offset)

    # An entry whose time is no time with a time zone is not compared. The ledger is read
    # one hour after the latest entry that has a time, and the parent refuses it for the
    # entry it cannot read, by its id. Such an entry stopped the view before as well.
    for name, stamp, refusal in (
        ("no zone", "2026-09-08T12:00:00", "must include a timezone"),
        ("no time", "not a time", "must be an ISO-8601 timestamp"),
    ):
        service = make_service(tmp_path / name)
        declined = _run(service, "blocked", "C03")
        _command(service, OWNER, "decline", declined, "2026-09-08T11:30:00Z", reason=REASON)
        unread = _run(service, "routine", "A06", stamped={"A06": stamp})
        _, ledger = to_parent_ledger(service.store)
        assert (ledger["schema"], ledger["as_of_utc"]) == (V2, "2026-09-08T12:30:00Z")
        with pytest.raises(ValueError) as refused:
            build_parent_outcome_view(service.store)
        assert str(refused.value) == f"{unread}-03.occurred_at_utc {refusal}"


# Four ledgers of the first format as `json.dumps(ledger, indent=2)` wrote them before the
# second format and writes them now: their SHA-256. (the scripted time of the start of the
# review in place of 09:20:00Z, or None; the time the ledger is read at; the hash.) In the
# first three the latest entry as text is not the latest as a time.
READ_AT_V1 = {
    # Entries at 09:20:00Z and, in a second matter, at 09:20:00.500000Z. As text the whole
    # second is the later one. As times the ledger would be read at 10:20:00.500000Z.
    "a whole second and half a second later": (
        None,
        "2026-09-07T10:20:00Z",
        "55855eee6155202ee8285edae99bd91df253c93ef3e95632d6b1b96e01debb85",
    ),
    # 04:40 at -05:00 is 09:40 in UTC, the latest entry as a time. As text the entry
    # before it, at 09:10:00Z, is the latest. As times the ledger would be read at
    # 05:40:00-05:00.
    "another offset, within the hour": (
        "2026-09-07T04:40:00-05:00",
        "2026-09-07T10:10:00Z",
        "51a5b6421f5455a3420b4fcf39057fb8a8720fd853cd6f73fe199c66ea57e9fd",
    ),
    # 08:00 at -05:00 is 13:00 in UTC: the ledger is read before that entry.
    "another offset, more than an hour later": (
        "2026-09-07T08:00:00-05:00",
        "2026-09-07T10:10:00Z",
        "8112819cd8066bce343fff60144858726b625fbf0a3f38887f22d9b5ee61d07f",
    ),
    # 11:20 at +02:00 is 09:20 in UTC, the latest entry as text and as a time. The read
    # time carries the offset of that entry, in the first format as in the second.
    "another offset, the latest as text too": (
        "2026-09-07T11:20:00+02:00",
        "2026-09-07T12:20:00+02:00",
        "8d737b4b28348c4f282a52fff44f98caeb462bdc6f792f601ea67932da0efde4",
    ),
}


@pytest.mark.parametrize("case", sorted(READ_AT_V1))
def test_a_ledger_without_a_closing_entry_is_read_at_the_time_it_was_read_at(
    tmp_path: Path, case: str
) -> None:
    # Known and unchanged (ADR 0015, "What stays out"): a ledger without a closing entry
    # is written in the first format, and a v1 writer writes what it wrote. It finds its
    # latest entry by comparing the times as text, as before the second format.
    review_started, read_at, sha256 = READ_AT_V1[case]
    service = make_service(tmp_path)
    matter_id = _run(
        service, "routine", "A06", stamped={"A06": review_started} if review_started else None
    )
    if review_started is None:
        half = "2026-09-07T09:20:00.500000Z"
        _run(service, "routine", "A02", matter_id="PM-HALF-002", stamped={"A02": half})
    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V1 and CLOSED not in _kinds(ledger["events"])
    times = [e["occurred_at_utc"] for e in ledger["events"]]
    as_text, as_time = max(times), max(times, key=_moment)
    agree = case == "another offset, the latest as text too"
    assert (_moment(as_text) < _moment(as_time)) is not agree
    assert ledger["as_of_utc"] == read_at
    assert _moment(read_at) == _moment(as_text) + timedelta(hours=1)
    text = json.dumps(ledger, indent=2)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == sha256

    if case == "another offset, more than an hour later":
        # The failure of the first format stays as recorded: the ledger is read before its
        # latest entry as a time, and the parent refuses it.
        assert ledger["events"][-1]["occurred_at_utc"] == review_started
        with pytest.raises(ValueError) as refusal:
            build_parent_outcome_view(service.store)
        assert str(refusal.value) == f"event {matter_id}-03 occurs after as_of_utc"
    else:
        view = build_parent_outcome_view(service.store)
        assert view["schema"] == "legal-function-os.outcome-control-tower.v1"
        assert view["generated_at_utc"] == _moment(read_at).isoformat()
        assert _row(service, matter_id)["state"] == "work_started"


def test_verify_writes_the_view_of_a_store_with_a_closing_stamped_early(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # `pilot verify` on the store of the three scripts with one more matter, withdrawn at
    # a scripted time before its latest entry. Until 2026-12-14 it ended in a traceback
    # there and wrote no `parent-outcome-view.json`. No step record is given, so the
    # checks on the steps fail and the result is "failed"; the view is written all the same.
    monkeypatch.delenv("PILOT_EXPORT_ROOT", raising=False)
    service = make_service(tmp_path)
    for scenario_id in ("routine", "specialist-revision", "blocked"):
        _run(service, scenario_id, scenario(scenario_id)["steps"][-1]["id"])
    early = _run(service, "routine", "A06", matter_id="PM-EARLY-006")
    _command(service, REQUESTER, "withdraw", early, "2026-09-07T09:00:00Z", note=NOTE)
    out = tmp_path / "reports"
    out.mkdir()
    (out / "rehearsal-steps.json").write_text("[]", encoding="utf-8")
    db = str(service.store.path)

    assert pilot_cli(["verify", "--db", db, "--out", str(out)]) == 1
    said, errors = capsys.readouterr()
    assert errors == "" and said.startswith("rehearsal failed: ") and "Traceback" not in said
    view = json.loads((out / "parent-outcome-view.json").read_text(encoding="utf-8"))
    assert view["schema"] == "legal-function-os.outcome-control-tower.v1"
    rows = {row["request_id"]: row for row in view["requests"]}
    assert sorted(rows) == ["PM-BLOCKED-003", early, "PM-ROUTINE-001", "PM-SPECIALIST-002"]
    assert (rows[early]["state"], rows[early]["resolution_sla"]) == ("work_started", "open")

    # Known and unchanged: `verify` catches no error of the parent tower. Where the view
    # cannot be built, as for a decline stamped before the submission of a request that
    # was never acknowledged, it ends in the tower's `ValueError` (a traceback on the
    # command line) and writes no view. It was so before the second format.
    refused = _run(service, "blocked", "C03", matter_id="PM-REFUSED-007")
    _command(service, OWNER, "decline", refused, "2026-09-08T09:00:00Z", reason=REASON)
    (out / "parent-outcome-view.json").unlink()
    with pytest.raises(ValueError, match=f"event {refused}-02 is out of chronological order"):
        pilot_cli(["verify", "--db", db, "--out", str(out)])
    assert not (out / "parent-outcome-view.json").exists()


# -- a store without such a matter ----------------------------------------------------------

# The ledger of the routine matter as it was written before 2026-12-10, key for key.
ROUTINE_LEDGER = {
    "schema": V1,
    "as_of_utc": "2026-09-07T16:30:00Z",
    "events": [
        {
            "event_id": "PM-ROUTINE-001-01",
            "request_id": "PM-ROUTINE-001",
            "event_type": "submitted",
            "occurred_at_utc": "2026-09-07T08:05:00Z",
            "actor_role": "Business Requester",
            "note": "Pilot event intake_submitted (synthetic).",
            "effort_minutes": 12,
        },
        {
            "event_id": "PM-ROUTINE-001-02",
            "request_id": "PM-ROUTINE-001",
            "event_type": "acknowledged",
            "occurred_at_utc": "2026-09-07T09:10:00Z",
            "actor_role": "Legal Counsel",
            "note": "Pilot event triage_completed (synthetic).",
            "effort_minutes": 10,
        },
        {
            "event_id": "PM-ROUTINE-001-03",
            "request_id": "PM-ROUTINE-001",
            "event_type": "assigned",
            "occurred_at_utc": "2026-09-07T09:20:00Z",
            "actor_role": "Legal Counsel",
            "note": "Pilot event review_started (synthetic).",
            "effort_minutes": 3,
        },
        {
            "event_id": "PM-ROUTINE-001-04",
            "request_id": "PM-ROUTINE-001",
            "event_type": "work_started",
            "occurred_at_utc": "2026-09-07T09:20:00Z",
            "actor_role": "Legal Counsel",
            "note": "Pilot event review_started (synthetic).",
        },
        {
            "event_id": "PM-ROUTINE-001-05",
            "request_id": "PM-ROUTINE-001",
            "event_type": "approval_requested",
            "occurred_at_utc": "2026-09-07T14:00:00Z",
            "actor_role": "General Counsel",
            "note": "Pilot event approved (synthetic).",
            "effort_minutes": 55,
        },
        {
            "event_id": "PM-ROUTINE-001-06",
            "request_id": "PM-ROUTINE-001",
            "event_type": "approved",
            "occurred_at_utc": "2026-09-07T14:00:00Z",
            "actor_role": "General Counsel",
            "note": "Pilot event approved (synthetic).",
        },
        {
            "event_id": "PM-ROUTINE-001-07",
            "request_id": "PM-ROUTINE-001",
            "event_type": "completed",
            "occurred_at_utc": "2026-09-07T15:30:00Z",
            "actor_role": "Business Requester",
            "note": "Pilot event delivery_accepted (synthetic).",
            "effort_minutes": 10,
        },
    ],
}
# The ledger of the three scenario scripts in one store, as `json.dumps(ledger, indent=2)`
# wrote it before 2026-12-10: its SHA-256.
THREE_SCRIPTS_LEDGER_SHA256 = "b039d8ba22dd965e366e0f3b4b99694914b28abe3b20d718be21f9cd6982d92a"


def test_a_store_without_such_a_matter_is_written_in_v1_exactly_as_before(tmp_path: Path) -> None:
    service = make_service(tmp_path / "routine")
    _run(service, "routine", "A13")
    _, ledger = to_parent_ledger(service.store)
    # Key for key and in the same order: the text of the ledger is what it was.
    assert json.dumps(ledger) == json.dumps(ROUTINE_LEDGER)

    service = make_service(tmp_path / "three")
    for scenario_id in ("routine", "specialist-revision", "blocked"):
        _run(service, scenario_id, scenario(scenario_id)["steps"][-1]["id"])
    _, ledger = to_parent_ledger(service.store)
    assert ledger["schema"] == V1
    assert CLOSED not in _kinds(ledger["events"])
    assert not any("reason_category" in e for e in ledger["events"])
    text = json.dumps(ledger, indent=2)
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == THREE_SCRIPTS_LEDGER_SHA256
    view = build_parent_outcome_view(service.store)
    assert view["schema"] == "legal-function-os.outcome-control-tower.v1"
    assert "closed_without_completion_requests" not in view["executive_summary"]
    assert not any("closed_without_completion_reason" in row for row in view["requests"])


def test_the_rooms_ledger_of_one_matter_is_v1_unless_the_matter_was_closed_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The writer rule (ADR 0015, Decision 7) for the room's timing: v1 whenever no event
    # closes the request without completion. The room writes its ledger of one matter
    # nowhere, and the timing a reviewer reads is the same from either format, so until
    # 2026-12-14 no test held the rule there: a room that wrote v2 always passed. Here
    # the ledger is taken as the room hands it to the parent tower.
    service = make_service(tmp_path)
    matters = _one_of_each(service)
    matters["open"] = _run(service, "routine", "A06", matter_id="PM-OPEN-006")
    # A closing that is not written (stamped before the latest entry) leaves v1 as well.
    matters["stamped early"] = _run(service, "routine", "A06", matter_id="PM-EARLY-007")
    _command(
        service, REQUESTER, "withdraw", matters["stamped early"], "2026-09-07T09:00:00Z", note=NOTE
    )
    tower = parent_module("outcome_control_tower")
    read = tower.build_outcome_control_tower
    handed: list[dict[str, Any]] = []

    def taken(requests: list[dict[str, Any]], ledger: dict[str, Any], config: Any) -> Any:
        handed.append(ledger)
        return read(requests, ledger, config)

    monkeypatch.setattr(tower, "build_outcome_control_tower", taken)
    formats = {}
    for name, matter_id in matters.items():
        handed.clear()
        timing = _timing(service, matter_id)
        [ledger] = handed
        assert {entry["request_id"] for entry in ledger["events"]} == {matter_id}, name
        assert (CLOSED in _kinds(ledger["events"])) is (ledger["schema"] == V2), name
        assert timing["available"] is (name != "stamped early"), name
        formats[name] = ledger["schema"]
    assert formats == {
        "delivered": V1,
        "open": V1,
        "stamped early": V1,
        "withdrawn": V2,
        "declined": V2,
        "duplicate": V2,
    }


def test_no_scenario_script_closes_a_matter_without_delivery() -> None:
    for scenario_id in ("routine", "specialist-revision", "blocked"):
        commands = {step.get("command") for step in scenario(scenario_id)["steps"]}
        assert not commands & {"withdraw", "decline", "mark_duplicate"}, scenario_id


def test_no_scenario_script_stamps_a_step_before_the_step_before_it() -> None:
    # The bridge compares the time of a closing only (ADR 0015, "What stays out"). The
    # three scripts give it nothing else to compare: every scripted time is a whole second
    # in UTC that ends in `Z`, so text and time agree, and none lies before the one
    # before it.
    for scenario_id in ("routine", "specialist-revision", "blocked"):
        stamped = [step["at"] for step in scenario(scenario_id)["steps"] if step.get("at")]
        assert len(stamped) > 9, scenario_id
        for at in stamped:
            assert re.fullmatch(r"2026-09-\d\dT\d\d:\d\d:\d\dZ", at), (scenario_id, at)
        times = [datetime.fromisoformat(at.replace("Z", "+00:00")) for at in stamped]
        assert times == sorted(times) and stamped == sorted(stamped), scenario_id


# -- the mapping, one event at a time -------------------------------------------------------


def _event(
    event_type: str, at: str, role: str = "matter_owner", note: str = "", **payload: Any
) -> dict[str, Any]:
    return {
        "event_type": event_type,
        "fixture_at": at,
        "role": role,
        "actor_id": "syn-x",
        "note": note,
        "effort_minutes": None,
        "payload": payload,
    }


SUBMITTED = [
    _event("matter_created", "2026-11-02T08:00:00Z", role="business_requester"),
    _event("intake_submitted", "2026-11-02T08:30:00Z", role="business_requester"),
]
DELIVERED = [
    *SUBMITTED,
    _event("triage_completed", "2026-11-02T09:00:00Z"),
    _event("review_started", "2026-11-02T10:00:00Z"),
    _event("approved", "2026-11-02T11:00:00Z", role="final_approver"),
    _event("delivery_accepted", "2026-11-02T12:00:00Z", role="business_requester"),
]


def test_the_three_closing_events_and_their_reason_categories() -> None:
    assert CLOSED_WITHOUT_COMPLETION == CLOSED
    assert CLOSING_REASON_CATEGORY == {
        "matter_withdrawn": "withdrawn",
        "matter_declined": "declined",
        "matter_marked_duplicate": "duplicate",
    }
    # They are the parent's own names: its event, and no category it does not take.
    tower = parent_module("outcome_control_tower")
    assert tower.CLOSED_WITHOUT_COMPLETION == CLOSED
    assert sorted(CLOSING_REASON_CATEGORY.values()) == sorted(tower.CLOSING_REASON_CATEGORIES)
    assert (tower.LEDGER_SCHEMA, tower.LEDGER_SCHEMA_V2) == (V1, V2)
    for name, reason in CLOSING_REASON_CATEGORY.items():
        entries = matter_ledger("M", [*SUBMITTED, _event(name, "2026-11-02T09:00:00Z", note=NOTE)])
        closing = entries[-1]
        assert (closing["event_type"], closing["reason_category"]) == (CLOSED, reason), name
        assert closing["occurred_at_utc"] == "2026-11-02T09:00:00Z"
        assert tower.ledger_schema_for(entries) == V2
        # Only the closing entry carries a category.
        assert ["reason_category" in e for e in entries] == [False] * (len(entries) - 1) + [True]


def test_the_typed_reason_is_not_in_the_ledger(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    matters = _one_of_each(service)
    requests, ledger = to_parent_ledger(service.store)
    text = json.dumps(ledger, ensure_ascii=False)
    # The reasons were typed and are in the pilot's own records.
    for matter_id, typed in ((matters["withdrawn"], NOTE), (matters["declined"], REASON)):
        with service.store.reading() as connection:
            notes = [
                row["note"]
                for row in connection.execute(
                    "SELECT note FROM events WHERE matter_id = ?", (matter_id,)
                )
            ]
        assert typed in notes
    for typed in (NOTE, REASON, "Customer paused", "uncapped liability"):
        assert typed not in text
    # Every note of the ledger is the fixed sentence that names the pilot event, and no
    # entry has a key for more.
    for entry in ledger["events"]:
        assert set(entry) <= {
            "event_id",
            "request_id",
            "event_type",
            "occurred_at_utc",
            "actor_role",
            "note",
            "reason_category",
            "effort_minutes",
        }
        assert re.fullmatch(r"Pilot event [a-z_]+ \(synthetic\)\.", entry["note"]), entry
    assert sorted({e["reason_category"] for e in ledger["events"] if "reason_category" in e}) == [
        "declined",
        "duplicate",
        "withdrawn",
    ]


def test_a_request_that_is_not_open_is_not_closed_again() -> None:
    def mapped(events: list[dict[str, Any]]) -> list[str]:
        return [e["event_type"] for e in matter_ledger("M", events)]

    # A draft never reached legal: no request, so nothing to close.
    draft = [SUBMITTED[0], _event("matter_withdrawn", "2026-11-02T08:10:00Z", note=NOTE)]
    assert mapped(draft) == []
    # An accepted delivery is completed work. A closing event after it cannot come from a
    # command, since a closed matter accepts none; the ledger would not take it either.
    assert mapped(DELIVERED)[-1] == "completed"
    for name in CLOSING_REASON_CATEGORY:
        late = [*DELIVERED, _event(name, "2026-11-02T13:00:00Z", note=NOTE)]
        assert mapped(late) == mapped(DELIVERED), name
        # One closing entry, whatever follows it.
        twice = [
            *SUBMITTED,
            _event(name, "2026-11-02T09:00:00Z", note=NOTE),
            _event("matter_withdrawn", "2026-11-02T10:00:00Z", note=NOTE),
            _event("triage_completed", "2026-11-02T11:00:00Z"),
        ]
        assert mapped(twice).count(CLOSED) == 1 and mapped(twice)[-1] == CLOSED, name
    assert ledger_module._NOT_CLOSED_AGAIN == {None, "completed", CLOSED}


def test_the_closing_entry_is_written_only_at_a_time_the_parent_takes() -> None:
    # The ledger of the matter ends with `assigned` and `work_started` at 10:00.
    open_matter = DELIVERED[:4]
    without = matter_ledger("M", open_matter)
    assert [(e["event_type"], e["occurred_at_utc"]) for e in without[-2:]] == [
        ("assigned", "2026-11-02T10:00:00Z"),
        ("work_started", "2026-11-02T10:00:00Z"),
    ]

    def closed_at(at: str) -> list[dict[str, Any]]:
        closing = _event("matter_withdrawn", at, role="business_requester", note=NOTE)
        return matter_ledger("M", [*open_matter, closing])

    # Written: at the time of the latest entry and after it, in any offset.
    for at in (
        "2026-11-02T10:00:00Z",
        "2026-11-02T12:00:00+02:00",
        "2026-11-02T10:00:01Z",
        "2026-11-02T05:30:00-05:00",
    ):
        entries = closed_at(at)
        assert entries[:-1] == without, at
        assert (entries[-1]["event_type"], entries[-1]["occurred_at_utc"]) == (CLOSED, at)
    # Not written: before the latest entry, even by a second, and where the time is not
    # a time with a zone. The ledger is the one of the matter without the closing.
    for at in (
        "2026-11-02T09:59:59Z",
        "2026-11-02T11:59:59+02:00",
        "2026-11-02T09:30:00Z",
        "2026-11-02T08:00:00Z",
        "2026-11-02T10:30:00",
        "not a time",
        "",
    ):
        assert closed_at(at) == without, at
    # The latest entry is the latest in time, wherever it stands: a decline stamped
    # before the submission is reported as `acknowledged` at its time, as before, and
    # the closing entry would lie before `submitted`.
    declined = [*SUBMITTED, _event("matter_declined", "2026-11-02T08:10:00Z", note=NOTE)]
    assert [(e["event_type"], e["occurred_at_utc"]) for e in matter_ledger("M", declined)] == [
        ("submitted", "2026-11-02T08:30:00Z"),
        ("acknowledged", "2026-11-02T08:10:00Z"),
    ]
    # A closing that was not written leaves the request open in the ledger: a closing
    # event after it, at a time the parent takes, closes it.
    later = [
        *open_matter,
        _event("matter_withdrawn", "2026-11-02T09:00:00Z", role="business_requester"),
        _event("matter_withdrawn", "2026-11-02T11:00:00Z", role="business_requester"),
    ]
    entries = matter_ledger("M", later)
    assert entries[:-1] == without
    assert (entries[-1]["event_type"], entries[-1]["occurred_at_utc"]) == (
        CLOSED,
        "2026-11-02T11:00:00Z",
    )
    # An entry whose own time cannot be read is not later than the closing. The parent
    # refuses that ledger for the entry, with the closing entry or without it.
    unread = [
        SUBMITTED[0],
        _event("intake_submitted", "not a time", role="business_requester"),
        _event("matter_withdrawn", "2026-11-02T09:00:00Z", role="business_requester"),
    ]
    assert [(e["event_type"], e["occurred_at_utc"]) for e in matter_ledger("M", unread)] == [
        ("submitted", "not a time"),
        (CLOSED, "2026-11-02T09:00:00Z"),
    ]


def test_the_parent_reads_the_closing_entry_after_each_state_the_mapping_leaves() -> None:
    # Every state the mapping can leave a request in when it closes, read by the parent.
    tower = parent_module("outcome_control_tower")
    config = json.loads(
        parent_module("bundled").bundled_path("outcome_config.json").read_text("utf-8")
    )
    intake = PilotIntake.model_validate(scenario("routine")["intake"])
    question = _event(
        "change_decided",
        "2026-11-02T10:30:00Z",
        comment_id="c-1",
        outcome="clarification_requested",
    )
    paths = {
        "submitted": SUBMITTED,
        "acknowledged": [*SUBMITTED, _event("triage_completed", "2026-11-02T09:00:00Z")],
        "work_started": DELIVERED[:4],
        "waiting_on_business": [*DELIVERED[:4], question],
        "resumed": [
            *DELIVERED[:4],
            question,
            _event(
                "comment_response_added", "2026-11-02T10:45:00Z", role="business_requester",
                comment_id="c-1",
            ),
        ],  # fmt: skip
        "approved": DELIVERED[:5],
    }
    for ends_with, events in paths.items():
        closing = _event("matter_withdrawn", "2026-11-02T15:00:00Z", role="business_requester")
        entries = matter_ledger("M", [*events, closing], as_of="2026-11-02T15:00:00Z")
        assert _kinds(entries)[-2:] == [ends_with, CLOSED], ends_with
        ledger = {
            "schema": tower.ledger_schema_for(entries),
            "as_of_utc": "2026-11-06T15:00:00Z",
            "events": entries,
        }
        [row] = tower.build_outcome_control_tower([parent_request("M", intake)], ledger, config)[
            "requests"
        ]
        assert (row["state"], row["stalled"]) == (CLOSED, False), ends_with
        assert row["last_event_at_utc"] == "2026-11-02T15:00:00+00:00"


# -- the records -----------------------------------------------------------------------------

CAPABILITY_SENTENCES = (
    "A submitted matter that was withdrawn, declined or marked a duplicate closes in the ledger "
    "with the event `closed_without_completion` and its reason category (`withdrawn`, "
    "`declined` or `duplicate`), at the scripted time of the closing event, and its row in the "
    "parent outcome view is closed: not completed, not stalled, and with no resolution target.",
    "The first ledger format has no such event, so the ledger is written in "
    "`legal-function-os.service-event-ledger.v2` when a matter of the store was closed so, "
    "and in `legal-function-os.service-event-ledger.v1`, exactly as before, when none was.",
    "A closing without a scripted time is not in the ledger, and the row of that matter stays "
    "open.",
    "The reason a person typed is not in the ledger.",
    "The owner decided it on 2026-12-01 and it was built on 2026-12-10 "
    "(`docs/adr/0015-ledger-closed-without-completion.md` in the parent repository).",
    # Added on 2026-12-14, below the sentences of 2026-12-10, which stand as they stood.
    "Since 2026-12-14 a closing whose scripted time lies before the latest ledger entry of "
    "its matter, or is not a time with a time zone, is not in the ledger either, and the row "
    "of that matter stays open: the parent tower would refuse the whole ledger for such an "
    "entry.",
    "A closing stamped at exactly the time of the latest entry is in the ledger.",
)
RUNBOOK_SENTENCES = (
    "Since 2026-12-10 a submitted matter that was withdrawn, declined or marked a duplicate is "
    "closed in `parent-outcome-view.json`.",
    "Its row reads `closed_without_completion` with the reason category `withdrawn`, "
    "`declined` or `duplicate`, is counted on its own under "
    "`closed_without_completion_requests`, and is not counted as completed or as stalled; "
    "its resolution target reads `not_applicable`.",
    "The file then names the second formats, `legal-function-os.service-event-ledger.v2` "
    "and `legal-function-os.outcome-control-tower.v2`.",
    "A store in which no matter was closed so gives the file it gave before, in the first "
    "formats.",
    "Until that day such a row stayed open and was counted as stalled once it had been "
    "inactive for 16 business hours.",
    "A matter closed by a command without a scripted time keeps its row open there, because "
    "the rehearsal's ledger holds scripted events only.",
)
# The paragraph of 2026-12-14, which stands below the one of 2026-12-10.
RUNBOOK_STAMPED_EARLY = (
    "Since 2026-12-14 a matter also keeps its row open there when its closing carries a "
    "scripted time that lies before the latest ledger entry of the matter, or that is not a "
    "time with a time zone.",
    "The parent tower refuses a whole ledger in which an entry of a request is earlier than "
    "the entry before it, so no closing entry is written for that matter and no time is "
    "moved: the file is the one the store gave before that closing.",
    "A closing stamped at exactly the time of the latest entry is written, and its row is "
    "closed.",
    "The owner's delegate decided this case on 2026-12-14 (the note of that day in "
    "`docs/adr/0015-ledger-closed-without-completion.md` in the parent repository).",
)


def test_the_records_say_how_such_a_matter_is_reported() -> None:
    record = (DOCS / "pilot" / "CAPABILITY_RECORD.md").read_text(encoding="utf-8")
    [row] = [
        line
        for line in record.splitlines()
        if line.startswith("| `legal-function-os.service-event-ledger.v1`")
    ]
    # The row ends with these sentences, in this order and with nothing between them.
    assert row.endswith(" " + " ".join(CAPABILITY_SENTENCES) + " |")
    for sentence in CAPABILITY_SENTENCES:
        assert row.count(sentence) == 1, sentence
    runbook = (DOCS / "pilot" / "RUNBOOK.md").read_text(encoding="utf-8")
    [paragraph] = [
        line
        for line in runbook.splitlines()
        if line.startswith("Since 2026-12-10 a submitted matter that")
    ]
    assert paragraph == " ".join(
        (
            *RUNBOOK_SENTENCES,
            "The decision is the owner's, of 2026-12-01 "
            "(`docs/adr/0015-ledger-closed-without-completion.md` in the parent repository).",
        )
    )
    # The paragraph stands in section 2, below the table of the files a rehearsal writes.
    section = runbook.split("## 2. Rehearse before every trial session", 1)[1].split("\n## ", 1)[0]
    assert paragraph in section
    assert section.index("| `parent-outcome-view.json` |") < section.index(paragraph)
    # The paragraph of 2026-12-14 is the next one, and the one of 2026-12-10 is as it was.
    stamped_early = " ".join(RUNBOOK_STAMPED_EARLY)
    assert runbook.count(stamped_early) == 1
    assert f"{paragraph}\n\n{stamped_early}\n\n" in section
    assert [line for line in runbook.splitlines() if line.startswith("Since 2026-12-14")] == [
        stamped_early
    ]
