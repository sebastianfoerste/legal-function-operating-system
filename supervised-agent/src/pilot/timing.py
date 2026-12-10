"""How long a matter has taken, measured by the parent's outcome control tower.

The matter's events go through the mapping behind ``metrics.to_parent_ledger``
(``ledger.matter_ledger``), and the parent tower measures them on its service calendar,
so business time, waiting time and the service levels are the parent's. Each matter is
measured on one clock and the two are never mixed: the scripted rehearsal time when
every event other than a refused command carries one, otherwise the time the server
recorded. Legal's time starts when the request is submitted to legal. No clock is added:
an open matter is measured up to the service clock's ``now``, which tests inject.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from src.pilot.ledger import matter_ledger
from src.pilot.models import PilotIntake
from src.pilot.parent_bridge import parent_module, parent_request


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _utc(value: str) -> str:
    return _parse(value).astimezone(UTC).isoformat().replace("+00:00", "Z")


def matter_timing(
    matter_id: str,
    intake: PilotIntake,
    events: list[dict[str, Any]],
    *,
    closed: bool,
    withdrawn: bool,
    now: str,
) -> dict[str, Any]:
    """Elapsed and business time for one matter, or why it cannot be measured.

    ``events`` are the matter's event rows in seq order, with parsed payloads. ``closed``
    means the matter is in a final state; ``withdrawn`` that it closed without delivery
    (withdrawn, declined or marked a duplicate), so no resolution target applies.
    """

    counted = [e for e in events if e["event_type"] != "command_refused"]
    scripted = bool(counted) and all(e["fixture_at"] for e in counted)
    clock = "fixture_at" if scripted else "occurred_at"
    base: dict[str, Any] = {"clock": "scripted" if scripted else "recorded"}
    try:
        # A closed matter is measured to its closing event. The scripted clock has no
        # "now", so an open rehearsal matter is measured to its latest scripted step,
        # refusals included. A snooze whose time has run out by then ends there.
        if not counted:
            as_of = None
        elif closed:
            as_of = _utc(counted[-1][clock])
        elif scripted:
            as_of = _utc(max((e[clock] for e in events if e[clock]), key=_parse))
        else:
            as_of = _utc(now)
        entries = matter_ledger(matter_id, counted, clock, as_of=as_of) if counted else []
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        # A stored event the parent cannot read (or a tampered one) leaves timing out;
        # it never stops the review room.
        return {**base, "available": False, "reason": str(error)}
    if not entries or as_of is None:
        return {**base, "available": False, "reason": "it has not been submitted to legal yet"}
    tower = parent_module("outcome_control_tower")
    try:
        config = json.loads(
            parent_module("bundled").bundled_path("outcome_config.json").read_text("utf-8")
        )
        result = tower.build_outcome_control_tower(
            [parent_request(matter_id, intake)],
            {
                "schema": tower.ledger_schema_for(entries),
                "as_of_utc": as_of,
                "events": entries,
            },
            config,
        )
        [row] = result["requests"]
        completed = row["state"] == "completed"
        measured_to = _utc(row["last_event_at_utc"]) if completed else as_of
        elapsed = (_parse(measured_to) - _parse(row["submitted_at_utc"])).total_seconds()
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError) as error:
        # A stored event the parent cannot read (or a tampered one) leaves timing out;
        # it never stops the review room.
        return {**base, "available": False, "reason": str(error)}
    response_sla, resolution_sla = row["response_sla"], row["resolution_sla"]
    if withdrawn and not completed:
        resolution_sla = "not_applicable"
    # An open matter already past a target has missed it, whatever happens next: both
    # counts start at submission and run in whole business minutes.
    if not closed and response_sla == "unmeasured":
        if row["gross_cycle_business_hours"] > row["response_target_business_hours"]:
            response_sla = "overdue"
    if not closed and resolution_sla == "open":
        if row["legal_controlled_hours"] > row["resolution_target_business_hours"]:
            resolution_sla = "overdue"
    return {
        **base,
        "available": True,
        "as_of": as_of,
        "measured_to": measured_to,
        "open": not closed,
        "elapsed_hours": round(elapsed / 3600, 2),
        "business_hours": row["gross_cycle_business_hours"],
        "legal_controlled_hours": row["legal_controlled_hours"],
        "business_wait_hours": row["business_wait_hours"],
        "first_response_business_hours": row["first_response_business_hours"],
        "response_target_business_hours": row["response_target_business_hours"],
        "response_sla": response_sla,
        "resolution_target_business_hours": row["resolution_target_business_hours"],
        "resolution_sla": resolution_sla,
        "calendar": result["calendar"],
    }
