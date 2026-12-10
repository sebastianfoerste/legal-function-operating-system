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
format exactly as before. Everything here is synthetic.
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
    service: PilotService, scenario_id: str, last_step: str, matter_id: str | None = None
) -> str:
    """Run a script up to ``last_step``; ``matter_id`` runs it as another matter."""

    script = scenario(scenario_id)
    if matter_id is not None:
        script = {**script, "matter_id": matter_id}
    runner = ScenarioRunner(service)
    for step in script["steps"]:
        if step.get("restart"):
            continue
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


def test_no_scenario_script_closes_a_matter_without_delivery() -> None:
    for scenario_id in ("routine", "specialist-revision", "blocked"):
        commands = {step.get("command") for step in scenario(scenario_id)["steps"]}
        assert not commands & {"withdraw", "decline", "mark_duplicate"}, scenario_id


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
