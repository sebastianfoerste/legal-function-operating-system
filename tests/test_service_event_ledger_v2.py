"""The second ledger format closes a request without completion (ADR 0015).

``legal-function-os.service-event-ledger.v2`` is v1 plus one event,
``closed_without_completion``, with a reason category. These tests hold the format rules,
what each number of the tower does with a row closed so, that a v1 ledger and its output
are what they were, and the bundled example with the output ``make demo`` writes for it.
Everything here is synthetic.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

from legal_function_os import outcome_control_tower as tower_module
from legal_function_os.bundled import bundled_path
from legal_function_os.cli import main as cli_main
from legal_function_os.outcome_control_tower import (
    ALLOWED_TRANSITIONS,
    ALLOWED_TRANSITIONS_V2,
    CLOSED_WITHOUT_COMPLETION,
    CLOSING_REASON_CATEGORIES,
    EVENT_TYPES,
    EVENT_TYPES_V2,
    LEDGER_SCHEMA,
    LEDGER_SCHEMA_V2,
    OUTPUT_SCHEMA,
    OUTPUT_SCHEMA_V2,
    STATE_EVENTS,
    build_outcome_control_tower,
    ledger_schema_for,
    render_outcome_html,
    render_outcome_markdown,
)

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src" / "legal_function_os" / "data"
EXAMPLES = ROOT / "examples"
V2_EXAMPLES = EXAMPLES / "service-event-ledger-v2"
ARTIFACTS = (
    "legal-outcome-control-tower.json",
    "legal-outcome-control-tower.md",
    "legal-outcome-control-tower.html",
)

V1 = "legal-function-os.service-event-ledger.v1"
V2 = "legal-function-os.service-event-ledger.v2"
CLOSED = "closed_without_completion"

# The v1 rules, written out: what v1 allowed before the second format existed.
V1_EVENT_TYPES = {
    "submitted",
    "acknowledged",
    "assigned",
    "work_started",
    "waiting_on_business",
    "resumed",
    "approval_requested",
    "approved",
    "completed",
    "reopened",
    "external_counsel_referred",
}
V1_TRANSITIONS = {
    None: {"submitted"},
    "submitted": {"acknowledged"},
    "acknowledged": {"assigned"},
    "assigned": {"work_started"},
    "work_started": {"waiting_on_business", "approval_requested", "completed"},
    "waiting_on_business": {"resumed"},
    "resumed": {"work_started", "waiting_on_business", "approval_requested", "completed"},
    "approval_requested": {"approved", "waiting_on_business"},
    "approved": {"completed"},
    "completed": {"reopened"},
    "reopened": {"work_started", "waiting_on_business"},
}
# A shortest valid path to each state a request can be in, as (event type, hour of day).
PATH_TO = {
    "submitted": ["submitted"],
    "acknowledged": ["submitted", "acknowledged"],
    "assigned": ["submitted", "acknowledged", "assigned"],
    "work_started": ["submitted", "acknowledged", "assigned", "work_started"],
    "waiting_on_business": [
        "submitted",
        "acknowledged",
        "assigned",
        "work_started",
        "waiting_on_business",
    ],
    "resumed": [
        "submitted",
        "acknowledged",
        "assigned",
        "work_started",
        "waiting_on_business",
        "resumed",
    ],
    "approval_requested": [
        "submitted",
        "acknowledged",
        "assigned",
        "work_started",
        "approval_requested",
    ],
    "approved": [
        "submitted",
        "acknowledged",
        "assigned",
        "work_started",
        "approval_requested",
        "approved",
    ],
    "completed": ["submitted", "acknowledged", "assigned", "work_started", "completed"],
    "reopened": [
        "submitted",
        "acknowledged",
        "assigned",
        "work_started",
        "completed",
        "reopened",
    ],
}
# The states the closing event may follow, and the two it may not.
MAY_CLOSE_AFTER = (
    "submitted",
    "acknowledged",
    "assigned",
    "work_started",
    "waiting_on_business",
    "resumed",
    "approval_requested",
    "approved",
    "reopened",
)


def _load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def _events(request_id: str, kinds: list[str], **closing: Any) -> list[dict[str, Any]]:
    """Events of one request, one per hour from 07:00 UTC on Monday 2026-07-13.

    A closing event gets the reason category ``withdrawn`` unless ``closing`` names its
    keys.
    """

    events: list[dict[str, Any]] = []
    for index, kind in enumerate(kinds):
        event: dict[str, Any] = {
            "event_id": f"{request_id}-{index + 1:02d}",
            "request_id": request_id,
            "event_type": kind,
            "occurred_at_utc": f"2026-07-13T{7 + index:02d}:00:00Z",
            "actor_role": "Legal Counsel",
        }
        if kind == CLOSED:
            event.update(closing or {"reason_category": "withdrawn"})
        events.append(event)
    return events


def _ledger(schema: str, events: list[dict[str, Any]], as_of: str) -> dict[str, Any]:
    return {"schema": schema, "as_of_utc": as_of, "events": events}


class FormatRulesTest(unittest.TestCase):
    """What each format accepts and refuses."""

    def setUp(self) -> None:
        self.request = _load("sample_requests.json")[2]  # REQ-1003
        self.config = _load("outcome_config.json")

    def _read(self, schema: Any, kinds: list[str], **closing: Any) -> dict[str, Any]:
        ledger = _ledger(schema, _events(self.request["id"], kinds, **closing), "2026-07-17T16:00:00Z")
        return build_outcome_control_tower([self.request], ledger, self.config)

    def test_the_names_of_the_two_formats(self) -> None:
        self.assertEqual((LEDGER_SCHEMA, LEDGER_SCHEMA_V2), (V1, V2))
        self.assertEqual(CLOSED_WITHOUT_COMPLETION, CLOSED)
        self.assertEqual(
            (OUTPUT_SCHEMA, OUTPUT_SCHEMA_V2),
            (
                "legal-function-os.outcome-control-tower.v1",
                "legal-function-os.outcome-control-tower.v2",
            ),
        )

    def test_the_v1_rules_are_what_they_were(self) -> None:
        self.assertEqual(EVENT_TYPES, V1_EVENT_TYPES)
        self.assertEqual(STATE_EVENTS, V1_EVENT_TYPES - {"external_counsel_referred"})
        self.assertEqual(ALLOWED_TRANSITIONS, V1_TRANSITIONS)

    def test_v2_is_v1_plus_one_event_type(self) -> None:
        self.assertEqual(EVENT_TYPES_V2, V1_EVENT_TYPES | {CLOSED})
        self.assertEqual(set(ALLOWED_TRANSITIONS_V2), set(V1_TRANSITIONS))
        for state, allowed in V1_TRANSITIONS.items():
            with self.subTest(state=state):
                added = {CLOSED} if state in MAY_CLOSE_AFTER else set()
                self.assertEqual(ALLOWED_TRANSITIONS_V2[state], allowed | added)
        self.assertEqual(set(V1_TRANSITIONS) - set(MAY_CLOSE_AFTER), {None, "completed"})
        self.assertEqual(CLOSING_REASON_CATEGORIES, ("declined", "duplicate", "withdrawn"))

    def test_a_v1_ledger_refuses_the_closing_event(self) -> None:
        for state in MAY_CLOSE_AFTER:
            with self.subTest(state=state):
                with self.assertRaises(ValueError) as refused:
                    self._read(V1, [*PATH_TO[state], CLOSED])
                self.assertEqual(
                    str(refused.exception),
                    f"event REQ-1003-{len(PATH_TO[state]) + 1:02d} has unsupported event_type "
                    "closed_without_completion",
                )
                # The same events without it are a v1 ledger, as before.
                self.assertEqual(self._read(V1, PATH_TO[state])["schema"], OUTPUT_SCHEMA)

    def test_a_v2_ledger_takes_the_closing_event_after_each_open_state(self) -> None:
        for state in MAY_CLOSE_AFTER:
            with self.subTest(state=state):
                tower = self._read(V2, [*PATH_TO[state], CLOSED])
                [row] = tower["requests"]
                self.assertEqual(row["state"], CLOSED)
                self.assertEqual(tower["executive_summary"]["closed_without_completion_requests"], 1)

    def test_a_v2_ledger_refuses_the_closing_event_elsewhere(self) -> None:
        for kinds, message in (
            ([CLOSED], "REQ-1003 invalid transition start -> closed_without_completion"),
            (
                [*PATH_TO["completed"], CLOSED],
                "REQ-1003 invalid transition completed -> closed_without_completion",
            ),
            (
                ["submitted", CLOSED, CLOSED],
                "REQ-1003 invalid transition closed_without_completion -> "
                "closed_without_completion",
            ),
        ):
            with self.subTest(kinds=kinds):
                with self.assertRaises(ValueError) as refused:
                    self._read(V2, kinds)
                self.assertEqual(str(refused.exception), message)

    def test_nothing_follows_the_closing_event(self) -> None:
        for state in MAY_CLOSE_AFTER:
            for later in sorted(V1_EVENT_TYPES):
                with self.subTest(state=state, later=later):
                    with self.assertRaises(ValueError) as refused:
                        self._read(V2, [*PATH_TO[state], CLOSED, later])
                    expected = (
                        "REQ-1003 external counsel referral is invalid while state is "
                        "closed_without_completion"
                        if later == "external_counsel_referred"
                        else f"REQ-1003 invalid transition closed_without_completion -> {later}"
                    )
                    self.assertEqual(str(refused.exception), expected)

    def test_the_closing_event_needs_one_of_the_three_reason_categories(self) -> None:
        for reason in CLOSING_REASON_CATEGORIES:
            with self.subTest(reason=reason):
                [row] = self._read(V2, ["submitted", CLOSED], reason_category=reason)["requests"]
                self.assertEqual(row["closed_without_completion_reason"], reason)
        refused_values: tuple[Any, ...] = (
            None,
            "",
            "Withdrawn",
            "withdrawn ",
            "cancelled",
            "The customer paused the deal.",
            ["withdrawn"],
            {"withdrawn": True},
            0,
            True,
        )
        message = "event REQ-1003-02 reason_category must be one of declined, duplicate, withdrawn"
        for value in refused_values:
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as refused:
                    self._read(V2, ["submitted", CLOSED], reason_category=value)
                self.assertEqual(str(refused.exception), message)
        # A closing event that names no category at all.
        with self.assertRaises(ValueError) as refused:
            self._read(V2, ["submitted", CLOSED], note="No category given.")
        self.assertEqual(str(refused.exception), message)

    def test_the_reason_category_is_read_on_the_closing_event_only(self) -> None:
        # v1 reads no key it does not know and copies it to the timeline. So does v2, for
        # every event but the closing one: the same ledger is read the same in both.
        events = _events("REQ-1003", PATH_TO["work_started"])
        events[1]["reason_category"] = "not a category"
        rows = {}
        for schema in (V1, V2):
            ledger = _ledger(schema, deepcopy(events), "2026-07-17T16:00:00Z")
            [rows[schema]] = build_outcome_control_tower([self.request], ledger, self.config)[
                "requests"
            ]
            self.assertEqual(rows[schema]["timeline"][1]["reason_category"], "not a category")
        self.assertIsNone(rows[V2].pop("closed_without_completion_reason"))
        self.assertEqual(rows[V1], rows[V2])

    def test_an_unknown_format_is_refused(self) -> None:
        message = (
            "event ledger schema must be legal-function-os.service-event-ledger.v1 or "
            "legal-function-os.service-event-ledger.v2"
        )
        unknown: tuple[Any, ...] = (
            "legal-function-os.service-event-ledger.v3",
            "legal-function-os.service-event-ledger.v0",
            "legal-function-os.service-event-ledger",
            "legal-function-os.service-event-ledger.V2",
            "legal-function-os.outcome-control-tower.v2",
            "",
            None,
            2,
            [V2],
        )
        for schema in unknown:
            with self.subTest(schema=schema):
                with self.assertRaises(ValueError) as refused:
                    self._read(schema, ["submitted"])
                self.assertEqual(str(refused.exception), message)
        ledger = _ledger(V2, _events("REQ-1003", ["submitted"]), "2026-07-17T16:00:00Z")
        del ledger["schema"]
        with self.assertRaises(ValueError) as refused:
            build_outcome_control_tower([self.request], ledger, self.config)
        self.assertEqual(str(refused.exception), message)

    def test_a_writer_writes_v1_unless_an_event_closes_without_completion(self) -> None:
        bundled = _load("service_events.json")["events"]
        self.assertEqual(ledger_schema_for(bundled), V1)
        self.assertEqual(ledger_schema_for([]), V1)
        self.assertEqual(ledger_schema_for(iter(bundled)), V1)
        for state in MAY_CLOSE_AFTER:
            with self.subTest(state=state):
                self.assertEqual(ledger_schema_for(_events("R", PATH_TO[state])), V1)
                self.assertEqual(ledger_schema_for(_events("R", [*PATH_TO[state], CLOSED])), V2)
        # One closing event among the events of other requests is enough.
        self.assertEqual(ledger_schema_for([*bundled, *_events("R", ["submitted", CLOSED])]), V2)
        # An event of another kind that only carries the key is not one.
        self.assertEqual(ledger_schema_for([{**bundled[0], "reason_category": "withdrawn"}]), V1)
        self.assertEqual(ledger_schema_for([{"note": "an event without a type"}]), V1)


# One request of each kind: completed, open and stalled, open and not stalled, and one
# closed without completion for each reason category. Times are UTC; the bundled calendar
# works 07:00 to 16:00 UTC in July, Monday to Friday. The ledger is read on Friday
# 2026-07-17 at 16:00, the end of the working day.
AS_OF = "2026-07-17T16:00:00Z"


def _event(
    request_id: str,
    number: int,
    kind: str,
    at: str,
    role: str = "Legal Counsel",
    effort: int | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "event_id": f"E-{request_id[-4:]}-{number:02d}",
        "request_id": request_id,
        "event_type": kind,
        "occurred_at_utc": at,
        "actor_role": role,
    }
    if effort is not None:
        event["effort_minutes"] = effort
    if reason is not None:
        event["reason_category"] = reason
    return event


OPEN_EVENTS = [
    # REQ-1003, Commercial: completed on Monday after three hours.
    _event("REQ-1003", 1, "submitted", "2026-07-13T07:00:00Z", "Business Requester"),
    _event("REQ-1003", 2, "acknowledged", "2026-07-13T08:00:00Z", "Legal Operations", 10),
    _event("REQ-1003", 3, "assigned", "2026-07-13T08:30:00Z", "Legal Operations", 5),
    _event("REQ-1003", 4, "work_started", "2026-07-13T09:00:00Z", effort=60),
    _event("REQ-1003", 5, "completed", "2026-07-13T10:00:00Z", effort=15),
    # REQ-1001, Commercial: acknowledged on Monday and untouched since: stalled.
    _event("REQ-1001", 1, "submitted", "2026-07-13T07:00:00Z", "Business Requester"),
    _event("REQ-1001", 2, "acknowledged", "2026-07-13T08:00:00Z", "Legal Operations", 10),
    # REQ-1002, Privacy: acknowledged on Friday morning: open and not stalled.
    _event("REQ-1002", 1, "submitted", "2026-07-17T07:00:00Z", "Business Requester"),
    _event("REQ-1002", 2, "acknowledged", "2026-07-17T08:00:00Z", "Legal Operations", 10),
    # REQ-1006, Commercial: legal responds on Tuesday and declines an hour later.
    _event("REQ-1006", 1, "submitted", "2026-07-14T07:00:00Z", "Business Requester"),
    _event("REQ-1006", 2, "acknowledged", "2026-07-14T09:00:00Z", "Legal Operations", 10),
    # REQ-1008, Employment: closed as a duplicate before any response.
    _event("REQ-1008", 1, "submitted", "2026-07-14T07:00:00Z", "Business Requester"),
    # REQ-1004, Privacy: worked on, waiting on the business since Monday 11:00, with an
    # approval requested before the wait.
    _event("REQ-1004", 1, "submitted", "2026-07-13T07:00:00Z", "Business Requester"),
    _event("REQ-1004", 2, "acknowledged", "2026-07-13T07:30:00Z", "Legal Operations", 10),
    _event("REQ-1004", 3, "assigned", "2026-07-13T08:00:00Z", "Legal Operations", 5),
    _event("REQ-1004", 4, "work_started", "2026-07-13T08:00:00Z", "Privacy Counsel", 120),
    _event("REQ-1004", 5, "approval_requested", "2026-07-13T10:00:00Z", "Privacy Counsel"),
    _event("REQ-1004", 6, "waiting_on_business", "2026-07-13T11:00:00Z", "Privacy Counsel"),
]
CLOSING_EVENTS = [
    _event("REQ-1006", 3, CLOSED, "2026-07-14T10:00:00Z", "Legal Counsel", 6, "declined"),
    _event("REQ-1008", 2, CLOSED, "2026-07-14T08:00:00Z", "Legal Operations", 4, "duplicate"),
    _event("REQ-1004", 7, CLOSED, "2026-07-14T09:00:00Z", "Business Requester", None, "withdrawn"),
]
CLOSED_IDS = {"REQ-1006": "declined", "REQ-1008": "duplicate", "REQ-1004": "withdrawn"}
REQUEST_IDS = ("REQ-1001", "REQ-1002", "REQ-1003", "REQ-1004", "REQ-1006", "REQ-1008")


class TowerNumbersTest(unittest.TestCase):
    """What each number does with a row closed without completion."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.requests = [r for r in _load("sample_requests.json") if r["id"] in REQUEST_IDS]
        cls.config = _load("outcome_config.json")
        cls.closed = build_outcome_control_tower(
            cls.requests, _ledger(V2, [*OPEN_EVENTS, *CLOSING_EVENTS], AS_OF), cls.config
        )
        # The same requests in v1, which has no closing event: the rows stay open.
        cls.open = build_outcome_control_tower(
            cls.requests, _ledger(V1, list(OPEN_EVENTS), AS_OF), cls.config
        )
        cls.rows = {row["request_id"]: row for row in cls.closed["requests"]}
        cls.open_rows = {row["request_id"]: row for row in cls.open["requests"]}

    def test_without_the_closing_event_the_three_rows_are_open_and_stalled(self) -> None:
        # The problem the format answers, on a v1 ledger: nothing closes these rows.
        summary = self.open["executive_summary"]
        self.assertEqual(
            (summary["requests"], summary["completed_requests"], summary["open_requests"]),
            (6, 1, 5),
        )
        self.assertEqual(summary["stalled_requests"], 4)
        for request_id in CLOSED_IDS:
            with self.subTest(request_id):
                row = self.open_rows[request_id]
                self.assertTrue(row["stalled"])
                self.assertEqual(row["resolution_sla"], "open")
        self.assertEqual(
            sorted(item["request_id"] for item in self.open["action_queue"]),
            ["REQ-1001", "REQ-1004", "REQ-1006", "REQ-1008"],
        )

    def test_the_rows_are_closed_and_counted_on_their_own(self) -> None:
        summary = self.closed["executive_summary"]
        self.assertEqual(
            list(summary),
            [
                "requests",
                "completed_requests",
                "open_requests",
                "closed_without_completion_requests",
                "closed_without_completion_by_reason",
                "stalled_requests",
                "throughput_rate",
                "reopen_count",
                "response_sla_attainment",
                "resolution_sla_attainment",
                "states",
                "binding_queue",
            ],
        )
        self.assertEqual(summary["requests"], 6)
        self.assertEqual(summary["completed_requests"], 1)
        self.assertEqual(summary["open_requests"], 2)
        self.assertEqual(summary["closed_without_completion_requests"], 3)
        self.assertEqual(
            summary["closed_without_completion_by_reason"],
            {"declined": 1, "duplicate": 1, "withdrawn": 1},
        )
        self.assertEqual(
            list(summary["closed_without_completion_by_reason"]),
            ["declined", "duplicate", "withdrawn"],
        )
        self.assertEqual(
            summary["states"], {"acknowledged": 2, "closed_without_completion": 3, "completed": 1}
        )
        for request_id, reason in CLOSED_IDS.items():
            with self.subTest(request_id):
                row = self.rows[request_id]
                self.assertEqual(row["state"], CLOSED)
                self.assertEqual(row["closed_without_completion_reason"], reason)
                self.assertEqual(row["timeline"][-1]["event_type"], CLOSED)
                self.assertEqual(row["timeline"][-1]["reason_category"], reason)
        for request_id in ("REQ-1001", "REQ-1002", "REQ-1003"):
            with self.subTest(request_id):
                self.assertIsNone(self.rows[request_id]["closed_without_completion_reason"])
        self.assertEqual(self.closed["schema"], OUTPUT_SCHEMA_V2)
        self.assertEqual(self.closed["source"]["ledger_schema"], V2)
        self.assertEqual(self.closed["source"]["event_count"], 21)

    def test_they_are_not_completed_work(self) -> None:
        summary = self.closed["executive_summary"]
        # One request of six is completed: the three are in the denominator, as requests,
        # and not in the numerator.
        self.assertEqual(summary["completed_requests"], 1)
        self.assertEqual(summary["throughput_rate"], 0.167)
        tile = {tile["kpi"]: tile for tile in self.closed["kpi_tiles"]}["throughput_rate"]
        self.assertEqual((tile["value"], tile["display"]), (0.167, "1/6"))
        self.assertEqual(self.open["executive_summary"]["throughput_rate"], 0.167)

    def test_they_are_not_measured_against_the_resolution_target(self) -> None:
        for request_id in CLOSED_IDS:
            with self.subTest(request_id):
                self.assertEqual(self.rows[request_id]["resolution_sla"], "not_applicable")
        # Only the completed request is measured, and it met its target.
        self.assertEqual(self.rows["REQ-1003"]["resolution_sla"], "met")
        self.assertEqual(self.closed["executive_summary"]["resolution_sla_attainment"], 1.0)
        self.assertEqual(
            [self.rows[r]["resolution_sla"] for r in ("REQ-1001", "REQ-1002")], ["open", "open"]
        )
        # A ledger of closed rows alone measures no resolution at all.
        only = [e for e in [*OPEN_EVENTS, *CLOSING_EVENTS] if e["request_id"] in CLOSED_IDS]
        tower = build_outcome_control_tower(
            [r for r in self.requests if r["id"] in CLOSED_IDS], _ledger(V2, only, AS_OF), self.config
        )
        self.assertIsNone(tower["executive_summary"]["resolution_sla_attainment"])
        self.assertEqual(tower["executive_summary"]["open_requests"], 0)

    def test_they_are_not_stalled(self) -> None:
        summary = self.closed["executive_summary"]
        self.assertEqual(summary["stalled_requests"], 1)
        self.assertEqual([item["request_id"] for item in self.closed["action_queue"]], ["REQ-1001"])
        for request_id in CLOSED_IDS:
            with self.subTest(request_id):
                row = self.rows[request_id]
                self.assertFalse(row["stalled"])
                self.assertEqual(row["inactive_business_hours"], 0.0)
                # Read on the same day in v1, the open row had been inactive for longer
                # than the 16 business hours of the bundled config.
                self.assertGreaterEqual(self.open_rows[request_id]["inactive_business_hours"], 16)
        tile = {tile["kpi"]: tile for tile in self.closed["kpi_tiles"]}["stalled_requests"]
        self.assertEqual((tile["value"], tile["display"]), (1, "1"))
        self.assertTrue(self.rows["REQ-1001"]["stalled"])
        self.assertFalse(self.rows["REQ-1002"]["stalled"])

    def test_the_clocks_stop_at_the_closing_event(self) -> None:
        declined, duplicate, withdrawn = (self.rows[r] for r in CLOSED_IDS)
        # Declined on Tuesday 10:00, three business hours after it was submitted.
        self.assertEqual(declined["last_event_at_utc"], "2026-07-14T10:00:00+00:00")
        self.assertEqual(
            (
                declined["gross_cycle_business_hours"],
                declined["business_wait_hours"],
                declined["legal_controlled_hours"],
            ),
            (3.0, 0.0, 3.0),
        )
        self.assertEqual(duplicate["gross_cycle_business_hours"], 1.0)
        # Withdrawn on Tuesday 09:00: eleven business hours after Monday 07:00. The wait
        # that was running since Monday 11:00 ends there, after seven hours, and so does
        # the approval requested at 10:00, after eight.
        self.assertEqual(
            (
                withdrawn["gross_cycle_business_hours"],
                withdrawn["business_wait_hours"],
                withdrawn["legal_controlled_hours"],
                withdrawn["approval_dwell_hours"],
            ),
            (11.0, 7.0, 4.0, 8.0),
        )
        # The same rows in v1 run on to the time the ledger is read.
        self.assertEqual(self.open_rows["REQ-1004"]["gross_cycle_business_hours"], 45.0)
        self.assertEqual(self.open_rows["REQ-1004"]["business_wait_hours"], 41.0)
        self.assertEqual(self.open_rows["REQ-1006"]["gross_cycle_business_hours"], 36.0)

    def test_the_response_target_is_measured_where_a_first_response_was_given(self) -> None:
        declined, duplicate, withdrawn = (self.rows[r] for r in CLOSED_IDS)
        self.assertEqual(
            (declined["first_response_business_hours"], declined["response_sla"]), (2.0, "met")
        )
        self.assertEqual(
            (withdrawn["first_response_business_hours"], withdrawn["response_sla"]), (0.5, "met")
        )
        # Closed before any response: there is none to measure.
        self.assertEqual(
            (duplicate["first_response_business_hours"], duplicate["response_sla"]),
            (None, "unmeasured"),
        )
        # Five of the six rows got a first response, each within its target; the row
        # without one is in neither count.
        self.assertEqual(self.closed["executive_summary"]["response_sla_attainment"], 1.0)
        for request_id in REQUEST_IDS:
            with self.subTest(request_id):
                for key in ("first_response_business_hours", "response_sla"):
                    self.assertEqual(self.rows[request_id][key], self.open_rows[request_id][key])
        # A response given too late is a breach on a closed row as on any other.
        late = [dict(event) for event in [*OPEN_EVENTS, *CLOSING_EVENTS]]
        for event in late:
            if event["request_id"] == "REQ-1006" and event["event_type"] != "submitted":
                event["occurred_at_utc"] = "2026-07-16T15:00:00Z"
        tower = build_outcome_control_tower(self.requests, _ledger(V2, late, AS_OF), self.config)
        row = {r["request_id"]: r for r in tower["requests"]}["REQ-1006"]
        self.assertEqual((row["state"], row["response_sla"]), (CLOSED, "breached"))
        self.assertEqual(tower["executive_summary"]["response_sla_attainment"], 0.8)

    def test_the_effort_is_a_cost_and_no_saving_is_claimed(self) -> None:
        declined, duplicate, withdrawn = (self.rows[r] for r in CLOSED_IDS)
        # Ten minutes of Legal Operations at EUR 105 and six of Legal Counsel at EUR 145.
        self.assertEqual(declined["observed_effort_minutes"], 16)
        self.assertEqual(
            declined["value_proxy"],
            {
                "baseline_effort_minutes": 240,
                "estimated_minutes_avoided": 0,
                "estimated_internal_cost_eur": 32.0,
                "estimated_labour_efficiency_value_eur": 0.0,
                "estimated_external_spend_avoidance_eur": 0.0,
            },
        )
        self.assertEqual(duplicate["observed_effort_minutes"], 4)
        self.assertEqual(duplicate["value_proxy"]["estimated_internal_cost_eur"], 7.0)
        self.assertEqual(withdrawn["observed_effort_minutes"], 135)
        for row in (declined, duplicate, withdrawn):
            with self.subTest(row["request_id"]):
                self.assertEqual(row["value_proxy"]["estimated_minutes_avoided"], 0)
                self.assertEqual(row["value_proxy"]["estimated_labour_efficiency_value_eur"], 0.0)
                self.assertEqual(row["value_proxy"]["estimated_external_spend_avoidance_eur"], 0.0)
                self.assertGreater(self.open_rows[row["request_id"]]["planned_effort_points"], 0)
                self.assertEqual(
                    row["planned_effort_points"],
                    self.open_rows[row["request_id"]]["planned_effort_points"],
                )
        # As an open row in v1, the declined request claimed 230 of its 240 baseline
        # minutes as avoided, and a saving against outside counsel.
        before = self.open_rows["REQ-1006"]["value_proxy"]
        self.assertEqual(before["estimated_minutes_avoided"], 230)
        self.assertGreater(before["estimated_labour_efficiency_value_eur"], 0)
        self.assertGreater(before["estimated_external_spend_avoidance_eur"], 0)
        # The totals hold the savings of the other rows only: they are the totals of a
        # ledger that holds those rows alone. The cost of every row is in the total cost.
        others = [e for e in OPEN_EVENTS if e["request_id"] not in CLOSED_IDS]
        alone = build_outcome_control_tower(
            [r for r in self.requests if r["id"] not in CLOSED_IDS],
            _ledger(V1, others, AS_OF),
            self.config,
        )["value_proxy"]
        totals = self.closed["value_proxy"]
        for key in (
            "estimated_labour_efficiency_value_eur",
            "estimated_external_spend_avoidance_eur",
        ):
            with self.subTest(key):
                self.assertEqual(totals[key], alone[key])
                self.assertGreater(totals[key], 0)
                self.assertGreater(self.open["value_proxy"][key], totals[key])
        self.assertEqual(
            totals["estimated_internal_cost_eur"],
            round(alone["estimated_internal_cost_eur"] + 32.0 + 7.0 + 376.25, 2),
        )
        self.assertEqual(withdrawn["value_proxy"]["estimated_internal_cost_eur"], 376.25)

    def test_the_queue_counts_the_row_and_leaves_it_out_of_the_calibration(self) -> None:
        queues = {row["queue"]: row for row in self.closed["queue_calibration"]}
        before = {row["queue"]: row for row in self.open["queue_calibration"]}
        self.assertEqual(sorted(queues), ["Commercial", "Employment", "Privacy"])
        for row in queues.values():
            self.assertEqual(
                list(row),
                [
                    "queue",
                    "requests",
                    "planned_effort_points",
                    "observed_effort_minutes",
                    "observed_minutes_per_point",
                    "open_requests",
                    "stalled_requests",
                    "closed_without_completion_requests",
                ],
            )
        counts = {
            name: (
                row["requests"],
                row["open_requests"],
                row["closed_without_completion_requests"],
                row["stalled_requests"],
            )
            for name, row in queues.items()
        }
        self.assertEqual(
            counts,
            {"Commercial": (3, 1, 1, 1), "Employment": (1, 0, 1, 0), "Privacy": (2, 1, 1, 0)},
        )
        # The planned points and the effort of the closed row are not in the calibration:
        # the queue holds those of its other rows.
        points = {r: self.rows[r]["planned_effort_points"] for r in REQUEST_IDS}
        self.assertEqual(
            queues["Commercial"]["planned_effort_points"], points["REQ-1001"] + points["REQ-1003"]
        )
        self.assertEqual(queues["Commercial"]["observed_effort_minutes"], 10 + 90)
        self.assertEqual(queues["Privacy"]["planned_effort_points"], points["REQ-1002"])
        self.assertEqual(queues["Privacy"]["observed_effort_minutes"], 10)
        self.assertEqual(
            (
                queues["Employment"]["planned_effort_points"],
                queues["Employment"]["observed_effort_minutes"],
                queues["Employment"]["observed_minutes_per_point"],
            ),
            (0, 0, None),
        )
        # While the rows were open, v1 counted both.
        self.assertEqual(
            before["Commercial"]["planned_effort_points"],
            points["REQ-1001"] + points["REQ-1003"] + points["REQ-1006"],
        )
        self.assertEqual(before["Employment"]["planned_effort_points"], points["REQ-1008"])
        self.assertNotIn("closed_without_completion_requests", before["Commercial"])
        # The binding queue is read from the same rows: most stalled, then most open.
        self.assertEqual(self.closed["executive_summary"]["binding_queue"], "Commercial")
        self.assertEqual(
            [row["queue"] for row in self.closed["bottlenecks"]],
            ["Commercial", "Privacy", "Employment"],
        )

    def test_effort_on_the_closing_event_and_reopenings_count_as_for_any_row(self) -> None:
        request = next(r for r in self.requests if r["id"] == "REQ-1003")
        kinds = [*PATH_TO["reopened"], CLOSED]
        events = _events("REQ-1003", kinds, reason_category="declined", effort_minutes=25)
        tower = build_outcome_control_tower([request], _ledger(V2, events, AS_OF), self.config)
        [row] = tower["requests"]
        self.assertEqual((row["state"], row["reopen_count"]), (CLOSED, 1))
        self.assertEqual(row["observed_effort_minutes"], 25)
        self.assertEqual(tower["executive_summary"]["reopen_count"], 1)
        # It was completed once and is not completed now.
        self.assertEqual(tower["executive_summary"]["completed_requests"], 0)
        self.assertEqual(row["resolution_sla"], "not_applicable")

    def test_the_markdown_and_the_html_show_the_count_and_the_reasons(self) -> None:
        markdown = render_outcome_markdown(self.closed)
        lines = markdown.splitlines()
        self.assertIn("- Closed without completion: 3 (declined 1, duplicate 1, withdrawn 1)", lines)
        self.assertEqual(
            lines[lines.index("- Open: 2") + 1],
            "- Closed without completion: 3 (declined 1, duplicate 1, withdrawn 1)",
        )
        self.assertIn(
            "| Queue | Requests | Open | Closed without completion | Stalled | Planned points "
            "| Observed minutes | Minutes per point |",
            lines,
        )
        self.assertIn("| Employment | 1 | 0 | 1 | 0 | 0 | 0 | n/a |", lines)
        self.assertIn(
            "| REQ-1006 | Commercial | closed_without_completion (declined) | 3.00 | 0.00 | 3.00 "
            "| met | not_applicable |",
            lines,
        )
        self.assertIn(
            "| REQ-1008 | Employment | closed_without_completion (duplicate) | 1.00 | 0.00 | 1.00 "
            "| unmeasured | not_applicable |",
            lines,
        )
        self.assertIn("| REQ-1001 | Commercial | acknowledged |", markdown)
        rendered = render_outcome_html(self.closed)
        self.assertIn(
            "<section><h2>Closed without completion</h2><p>Requests closed without being "
            "completed: <strong>3 (declined 1, duplicate 1, withdrawn 1)</strong>. They are "
            "counted on their own: not as completed, open or stalled, and no resolution target "
            "applies to them.</p></section>",
            rendered,
        )
        self.assertIn("<th>Open</th><th>Closed without completion</th><th>Stalled</th>", rendered)
        self.assertIn(
            "<tr><td>Employment</td><td>1</td><td>0</td><td>1</td><td>0</td><td>0</td><td>0</td>"
            "<td>n/a</td></tr>",
            rendered,
        )
        self.assertIn("<td>closed_without_completion (withdrawn)</td>", rendered)
        self.assertIn("<td>not_applicable</td>", rendered)
        # The page stays self-contained: two tables, no link, no script.
        self.assertEqual(rendered.count("<table>"), 2)
        for forbidden in ("http://", "https://", "<script", "innerHTML", "<a "):
            self.assertNotIn(forbidden, rendered)
        # The v1 output of the open rows shows none of it.
        for text in (render_outcome_markdown(self.open), render_outcome_html(self.open)):
            self.assertNotIn("Closed without completion", text)
            self.assertNotIn("closed_without_completion", text)


class SameLedgerInBothFormatsTest(unittest.TestCase):
    """A v2 ledger without the closing event is read as the same ledger in v1."""

    def setUp(self) -> None:
        self.requests = _load("sample_requests.json")
        self.ledger = _load("service_events.json")
        self.config = _load("outcome_config.json")

    def test_every_number_of_the_v1_output_is_the_same(self) -> None:
        self.assertEqual(self.ledger["schema"], V1)
        v1 = build_outcome_control_tower(self.requests, self.ledger, self.config)
        relabelled = {**deepcopy(self.ledger), "schema": V2}
        v2 = build_outcome_control_tower(self.requests, relabelled, self.config)
        # What the v2 output adds, each at nothing: taken out, the rest is the v1 output.
        self.assertEqual(v2.pop("schema"), OUTPUT_SCHEMA_V2)
        self.assertEqual(v1.pop("schema"), OUTPUT_SCHEMA)
        self.assertEqual(v2["source"].pop("ledger_schema"), V2)
        self.assertEqual(v1["source"].pop("ledger_schema"), V1)
        summary = v2["executive_summary"]
        self.assertEqual(summary.pop("closed_without_completion_requests"), 0)
        self.assertEqual(
            summary.pop("closed_without_completion_by_reason"),
            {"declined": 0, "duplicate": 0, "withdrawn": 0},
        )
        for row in v2["requests"]:
            self.assertIsNone(row.pop("closed_without_completion_reason"))
        for row in v2["queue_calibration"]:
            self.assertEqual(row.pop("closed_without_completion_requests"), 0)
        # `bottlenecks` holds the queue rows themselves, so they are stripped already.
        self.assertEqual(json.dumps(v2), json.dumps(v1))

    def test_the_same_rules_refuse_the_same_ledgers(self) -> None:
        broken = deepcopy(self.ledger)
        broken["events"][1]["event_type"] = "completed"
        messages = set()
        for schema in (V1, V2):
            with self.assertRaises(ValueError) as refused:
                build_outcome_control_tower(self.requests, {**broken, "schema": schema}, self.config)
            messages.add(str(refused.exception))
        self.assertEqual(messages, {"REQ-1001 invalid transition submitted -> completed"})


class ExistingOutputTest(unittest.TestCase):
    """The output for a v1 ledger is what it was, byte for byte."""

    def test_the_committed_v1_examples_are_what_the_tower_writes(self) -> None:
        tower = build_outcome_control_tower(
            _load("sample_requests.json"), _load("service_events.json"), _load("outcome_config.json")
        )
        self.assertEqual(tower["schema"], OUTPUT_SCHEMA)
        self.assertEqual(tower["source"]["ledger_schema"], V1)
        written = {
            "legal-outcome-control-tower.json": json.dumps(tower, indent=2, ensure_ascii=False) + "\n",
            "legal-outcome-control-tower.md": render_outcome_markdown(tower),
            "legal-outcome-control-tower.html": render_outcome_html(tower),
        }
        for name in ARTIFACTS:
            with self.subTest(name):
                self.assertEqual(
                    written[name].encode("utf-8"), (EXAMPLES / name).read_bytes()
                )
                self.assertNotIn("closed_without_completion", written[name])
                self.assertNotIn("Closed without completion", written[name])

    def test_the_v1_output_has_the_keys_it_had(self) -> None:
        tower = build_outcome_control_tower(
            _load("sample_requests.json"), _load("service_events.json"), _load("outcome_config.json")
        )
        self.assertEqual(
            list(tower["executive_summary"]),
            [
                "requests",
                "completed_requests",
                "open_requests",
                "stalled_requests",
                "throughput_rate",
                "reopen_count",
                "response_sla_attainment",
                "resolution_sla_attainment",
                "states",
                "binding_queue",
            ],
        )
        for row in tower["requests"]:
            self.assertNotIn("closed_without_completion_reason", row)
            self.assertIn(row["resolution_sla"], {"open", "met", "breached"})
        for row in tower["queue_calibration"]:
            self.assertNotIn("closed_without_completion_requests", row)


def _run(argv: list[str]) -> tuple[int, str, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        try:
            code = cli_main(argv)
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, stdout.getvalue(), stderr.getvalue()


def _script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BundledExampleTest(unittest.TestCase):
    """The bundled v2 ledger and the output `make demo` writes for it."""

    def test_the_example_is_the_v1_example_with_three_requests_closed(self) -> None:
        v1, v2 = _load("service_events.json"), _load("service_events_v2.json")
        self.assertEqual((v1["schema"], v2["schema"]), (V1, V2))
        self.assertEqual(v2["as_of_utc"], v1["as_of_utc"])
        self.assertEqual(bundled_path("service_events_v2.json"), DATA / "service_events_v2.json")
        closings = [e for e in v2["events"] if e["event_type"] == CLOSED]
        self.assertEqual(
            [(e["request_id"], e["reason_category"]) for e in closings],
            [("REQ-1002", "withdrawn"), ("REQ-1006", "declined"), ("REQ-1008", "duplicate")],
        )
        # A closing event of the example holds the category and no text.
        for event in closings:
            with self.subTest(event["event_id"]):
                self.assertLessEqual(
                    set(event),
                    {
                        "event_id",
                        "request_id",
                        "event_type",
                        "occurred_at_utc",
                        "actor_role",
                        "effort_minutes",
                        "reason_category",
                    },
                )
        # Every other event is an event of the v1 example, unchanged and in its order.
        rest = [e for e in v2["events"] if e["event_type"] != CLOSED]
        kept = [e for e in v1["events"] if e in rest]
        self.assertEqual(rest, kept)
        self.assertEqual(len(v2["events"]), 48)
        # The states the three were closed in: waiting, after a response, before one.
        last_before = {
            closing["request_id"]: [
                e["event_type"] for e in v2["events"] if e["request_id"] == closing["request_id"]
            ][-2]
            for closing in closings
        }
        self.assertEqual(
            last_before,
            {"REQ-1002": "waiting_on_business", "REQ-1006": "acknowledged", "REQ-1008": "submitted"},
        )
        # The file is written like the v1 file: two spaces, UTF-8, one final newline.
        raw = (DATA / "service_events_v2.json").read_text(encoding="utf-8")
        self.assertEqual(raw, json.dumps(v2, indent=2, ensure_ascii=False) + "\n")
        self.assertEqual(ledger_schema_for(v2["events"]), V2)

    def test_the_committed_v2_examples_are_what_the_command_writes(self) -> None:
        events = str(DATA / "service_events_v2.json")
        with tempfile.TemporaryDirectory() as tmp:
            code, _, stderr = _run(["control-tower", "--events", events, "--out", tmp])
            self.assertEqual(code, 0, stderr)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), sorted(ARTIFACTS))
            for name in ARTIFACTS:
                with self.subTest(name):
                    self.assertEqual(
                        (Path(tmp) / name).read_bytes(), (V2_EXAMPLES / name).read_bytes()
                    )
        self.assertEqual(sorted(p.name for p in V2_EXAMPLES.iterdir()), sorted(ARTIFACTS))
        tower = json.loads((V2_EXAMPLES / ARTIFACTS[0]).read_text(encoding="utf-8"))
        self.assertEqual(tower["schema"], OUTPUT_SCHEMA_V2)
        summary = tower["executive_summary"]
        self.assertEqual(
            (
                summary["requests"],
                summary["completed_requests"],
                summary["open_requests"],
                summary["closed_without_completion_requests"],
                summary["stalled_requests"],
            ),
            (8, 4, 1, 3, 1),
        )
        self.assertEqual(
            summary["closed_without_completion_by_reason"],
            {"declined": 1, "duplicate": 1, "withdrawn": 1},
        )
        # In the v1 example the withdrawn request is one of the two stalled rows.
        v1 = json.loads((EXAMPLES / ARTIFACTS[0]).read_text(encoding="utf-8"))
        self.assertEqual(
            sorted(item["request_id"] for item in v1["action_queue"]), ["REQ-1001", "REQ-1002"]
        )
        self.assertEqual([item["request_id"] for item in tower["action_queue"]], ["REQ-1001"])

    def test_the_command_reads_both_formats_and_refuses_an_unknown_one(self) -> None:
        requests = str(DATA / "sample_requests.json")
        config = str(DATA / "outcome_config.json")
        for name, expected in (
            ("service_events.json", OUTPUT_SCHEMA),
            ("service_events_v2.json", OUTPUT_SCHEMA_V2),
        ):
            with self.subTest(name):
                code, stdout, stderr = _run(
                    ["control-tower", "--input", requests, "--events", str(DATA / name),
                     "--config", config, "--format", "json"]
                )  # fmt: skip
                self.assertEqual(code, 0, stderr)
                self.assertEqual(json.loads(stdout)["schema"], expected)
        with tempfile.TemporaryDirectory() as tmp:
            unknown = Path(tmp) / "ledger-v3.json"
            ledger = _load("service_events_v2.json")
            ledger["schema"] = "legal-function-os.service-event-ledger.v3"
            unknown.write_text(json.dumps(ledger), encoding="utf-8")
            code, stdout, stderr = _run(
                ["control-tower", "--input", requests, "--events", str(unknown), "--config", config]
            )
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn(
                "invalid outcome control tower input: event ledger schema must be "
                "legal-function-os.service-event-ledger.v1 or "
                "legal-function-os.service-event-ledger.v2",
                stderr,
            )
            # The flags of the all-in-one command take the v2 ledger as well.
            out = Path(tmp) / "out"
            code, _, stderr = _run(
                ["--input", requests, "--out", str(out), "--events-input",
                 str(DATA / "service_events_v2.json"), "--outcome-config", config,
                 "--outcome-output", str(out), "--quiet"]
            )  # fmt: skip
            self.assertEqual(code, 0, stderr)
            self.assertEqual(
                (out / ARTIFACTS[0]).read_bytes(), (V2_EXAMPLES / ARTIFACTS[0]).read_bytes()
            )
            code, _, stderr = _run(
                ["--input", requests, "--out", str(out), "--events-input", str(unknown),
                 "--outcome-config", config, "--outcome-output", str(out), "--quiet"]
            )  # fmt: skip
            self.assertEqual(code, 2)
            self.assertIn("Invalid outcome control tower input: event ledger schema must be", stderr)

    def test_the_demo_and_its_check_write_the_v2_example(self) -> None:
        makefile = (ROOT / "Makefile").read_text(encoding="utf-8")
        self.assertIn(
            "legal_function_os.cli control-tower --events "
            "src/legal_function_os/data/service_events_v2.json --out "
            "examples/service-event-ledger-v2",
            makefile,
        )
        self.assertIn(
            "check-generated:\n\t@PYTHONPATH=$(PYTHONPATH) $(PYTHON) scripts/check_generated.py\n",
            makefile,
        )

    def test_the_check_of_the_generated_examples_compares_the_v2_example(self) -> None:
        # `make check-generated` runs scripts/check_generated.py, which writes every
        # example anew and compares it with the committed one. Until 2026-12-14 the test
        # above looked for two names in the text of that script and did not run it, so a
        # check that wrote the v2 example and compared none of its three files passed.
        # Here the check runs on a copy of the committed v2 example and of the bundled
        # data: it passes on the copy as it is, and it fails on each of the three files
        # when the file is changed and when it is missing. The names of the other
        # examples are taken out for these runs, so this test fails for the v2 example
        # only; the check still writes them. The repository's own files are only read.
        check = _script("check_generated")
        names = tuple(f"service-event-ledger-v2/{name}" for name in ARTIFACTS)
        self.assertEqual(sorted(check.LEDGER_V2_EXPECTED), sorted(names))
        self.assertIn("legal-outcome-control-tower.json", check.EXPECTED)
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "repository"
            (copy / "examples" / "service-event-ledger-v2").mkdir(parents=True)
            for name in names:
                shutil.copyfile(EXAMPLES / name, copy / "examples" / name)
            shutil.copytree(
                DATA,
                copy / "src" / "legal_function_os" / "data",
                ignore=shutil.ignore_patterns("__pycache__"),
            )

            def run() -> tuple[int, str]:
                said = io.StringIO()
                with contextlib.redirect_stdout(said), contextlib.redirect_stderr(io.StringIO()):
                    with mock.patch.multiple(check, ROOT=copy, EXPECTED=()):
                        code = check.main()
                return code, said.getvalue()

            code, said = run()
            self.assertEqual(code, 0, said)
            self.assertTrue(said.endswith("generated-artifact check passed\n"), said)
            for name in names:
                with self.subTest(name):
                    committed = copy / "examples" / name
                    kept = committed.read_bytes()
                    committed.write_bytes(kept + b"\n")
                    code, said = run()
                    self.assertEqual(code, 1, said)
                    self.assertIn(f"generated artifact drift: examples/{name}\n", said)
                    self.assertNotIn("generated-artifact check passed", said)
                    committed.unlink()
                    code, said = run()
                    self.assertEqual(code, 1, said)
                    self.assertIn(f"missing committed artifact: examples/{name}\n", said)
                    committed.write_bytes(kept)
            code, said = run()
            self.assertEqual(code, 0, said)

    def test_the_module_names_nothing_else_for_the_formats(self) -> None:
        # The tower's module is the one definition of both formats: no other module of the
        # core package names a ledger format.
        package = ROOT / "src" / "legal_function_os"
        naming = sorted(
            path.name
            for path in package.glob("*.py")
            if "service-event-ledger.v" in path.read_text(encoding="utf-8")
        )
        self.assertEqual(naming, ["outcome_control_tower.py"])
        # The ledger has one reader, and one module of the core reaches it: the command
        # line. The board pack, the capacity simulation and the MCP server do not.
        reaching = sorted(
            path.name
            for path in package.glob("*.py")
            if "outcome_control_tower" in path.read_text(encoding="utf-8")
            and path.name != "outcome_control_tower.py"
        )
        self.assertEqual(reaching, ["cli.py"])
        self.assertEqual(
            tower_module.OUTPUT_SCHEMAS, {V1: OUTPUT_SCHEMA, V2: OUTPUT_SCHEMA_V2}
        )


if __name__ == "__main__":
    unittest.main()
