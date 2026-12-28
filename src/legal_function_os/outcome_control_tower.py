"""Observed legal-service outcomes over a synthetic request event ledger."""

from __future__ import annotations

import html
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from legal_function_os.canonical import UNPAIRED_SURROGATE, canonical_problems
from legal_function_os.capacity_simulator import _effort_points
from legal_function_os.design_tokens import PRINT_CSS, TOKENS_CSS
from legal_function_os.policy import Policy
from legal_function_os.rules import decide

LEDGER_SCHEMA = "legal-function-os.service-event-ledger.v1"
LEDGER_SCHEMA_V2 = "legal-function-os.service-event-ledger.v2"
CONFIG_SCHEMA = "legal-function-os.outcome-config.v1"
OUTPUT_SCHEMA = "legal-function-os.outcome-control-tower.v1"
OUTPUT_SCHEMA_V2 = "legal-function-os.outcome-control-tower.v2"

EVENT_TYPES = {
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
STATE_EVENTS = EVENT_TYPES - {"external_counsel_referred"}
ALLOWED_TRANSITIONS = {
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

# Ledger v2 is v1 plus one event: a request closed without being completed (ADR 0015).
# It carries a reason category and no text. It may follow every state event but
# `completed`, and nothing follows it. The names above stay the v1 rules.
CLOSED_WITHOUT_COMPLETION = "closed_without_completion"
CLOSING_REASON_CATEGORIES = ("declined", "duplicate", "withdrawn")
EVENT_TYPES_V2 = EVENT_TYPES | {CLOSED_WITHOUT_COMPLETION}
STATE_EVENTS_V2 = STATE_EVENTS | {CLOSED_WITHOUT_COMPLETION}
ALLOWED_TRANSITIONS_V2 = {
    state: allowed if state in {None, "completed"} else allowed | {CLOSED_WITHOUT_COMPLETION}
    for state, allowed in ALLOWED_TRANSITIONS.items()
}
# What a tower output holds for a ledger of each format. The v2 output is the v1 output
# plus the count of requests closed without completion.
OUTPUT_SCHEMAS = {LEDGER_SCHEMA: OUTPUT_SCHEMA, LEDGER_SCHEMA_V2: OUTPUT_SCHEMA_V2}
# A rate, an effort or a threshold above this is a mistake. Far above it a sum has no value.
MAX_NUMBER = 1_000_000_000
# The years a time of the ledger can lie in. The last day of the calendar has no next one.
FIRST_YEAR, LAST_YEAR = 1900, 2999


def ledger_schema_for(events: Iterable[Mapping[str, Any]]) -> str:
    """The format a writer gives a ledger of these events.

    v1 whenever no event closes a request without completion, so a ledger that could be
    written before v2 existed is written exactly as it was. v2 only when one does.
    """

    if any(event.get("event_type") == CLOSED_WITHOUT_COMPLETION for event in events):
        return LEDGER_SCHEMA_V2
    return LEDGER_SCHEMA


def _expect(value: Any, kind: type, field: str) -> Any:
    """``value`` where it is of the ``kind`` (dict or list), or ValueError with its field."""

    if not isinstance(value, kind):
        raise ValueError(f"{field} must be a JSON {'object' if kind is dict else 'array'}")
    return value


def _number(
    value: Any, read: Callable[[Any], Any], field: str, low: int = 0, high: int = MAX_NUMBER
) -> Any:
    """``value`` as ``read`` (float or int) gives it, or ValueError with its field."""

    try:
        number = math.nan if isinstance(value, bool) else read(value)
    except (TypeError, ValueError, OverflowError):
        number = math.nan
    if not low <= number <= high:  # and NaN lies nowhere
        raise ValueError(f"{field} must be a number from {low} to {high:,}")
    return number


def _parse_utc(value: str, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    if not FIRST_YEAR <= parsed.year <= LAST_YEAR:
        raise ValueError(f"{field} must lie in the years {FIRST_YEAR} to {LAST_YEAR}")
    return parsed


@dataclass(frozen=True)
class ServiceCalendar:
    timezone: str
    workday_start: str
    workday_end: str
    working_weekdays: tuple[int, ...]
    excluded_dates: frozenset[date]

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "ServiceCalendar":
        timezone = str(payload.get("timezone", "Europe/Berlin"))
        try:
            ZoneInfo(timezone)
        except Exception as exc:
            raise ValueError(f"unknown calendar timezone: {timezone}") from exc
        start = str(payload.get("workday_start", "09:00"))
        end = str(payload.get("workday_end", "18:00"))
        try:
            in_order = time.fromisoformat(start) < time.fromisoformat(end)
        except (TypeError, ValueError) as exc:  # a TypeError where only one of them has an offset
            raise ValueError("workday_start and workday_end must use HH:MM") from exc
        if not in_order:
            raise ValueError("workday_end must be after workday_start")
        days = _expect(payload.get("working_weekdays", [0, 1, 2, 3, 4]), list, "working_weekdays")
        if not days:
            raise ValueError("working_weekdays must contain values from 0 to 6")
        weekdays = tuple(_number(day, int, "working_weekdays", 0, 6) for day in days)
        dates = _expect(payload.get("excluded_dates", []), list, "excluded_dates")
        try:
            excluded = frozenset(date.fromisoformat(str(item)) for item in dates)
        except ValueError as exc:
            raise ValueError("excluded_dates must contain ISO dates") from exc
        return cls(timezone, start, end, weekdays, excluded)

    @property
    def minutes_per_day(self) -> int:
        start = datetime.combine(date.min, time.fromisoformat(self.workday_start))
        end = datetime.combine(date.min, time.fromisoformat(self.workday_end))
        return int((end - start).total_seconds() // 60)

    def business_minutes(self, start: datetime, end: datetime) -> int:
        if end < start:
            raise ValueError("business-time interval ends before it starts")
        zone = ZoneInfo(self.timezone)
        local_start = start.astimezone(zone)
        local_end = end.astimezone(zone)
        current = local_start.date()
        total_seconds = 0.0
        while current <= local_end.date():
            if current.weekday() in self.working_weekdays and current not in self.excluded_dates:
                day_start = datetime.combine(
                    current, time.fromisoformat(self.workday_start), tzinfo=zone
                )
                day_end = datetime.combine(
                    current, time.fromisoformat(self.workday_end), tzinfo=zone
                )
                overlap_start = max(local_start, day_start)
                overlap_end = min(local_end, day_end)
                if overlap_end > overlap_start:
                    total_seconds += (overlap_end - overlap_start).total_seconds()
            current += timedelta(days=1)
        return int(total_seconds // 60)


# A KPI's better direction is part of its meaning, so the config sets only the target.
KPI_TARGETS = {
    "throughput_rate": ("higher", "rate"),
    "response_sla_attainment": ("higher", "rate"),
    "stalled_requests": ("lower", "count"),
}


def _kpi_targets(config: dict[str, Any]) -> dict[str, float | int]:
    """The optional ``kpi_targets`` of the outcome config, checked."""

    targets = _expect(config.get("kpi_targets", {}), dict, "kpi_targets")
    unknown = sorted(set(targets) - set(KPI_TARGETS))
    if unknown:
        raise ValueError(f"kpi_targets has an unknown KPI: {', '.join(unknown)}")
    checked: dict[str, float | int] = {}
    for kpi, value in targets.items():
        kind = KPI_TARGETS[kpi][1]
        # An int is always finite; testing it with math.isfinite could overflow a float.
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or (isinstance(value, float) and not math.isfinite(value))
        ):
            raise ValueError(f"kpi_targets.{kpi} must be a number")
        if kind == "rate" and not 0 <= value <= 1:
            raise ValueError(f"kpi_targets.{kpi} must be between 0 and 1")
        # Rates are measured to 0.1 percentage point; a finer target could be shown as
        # met and missed at once.
        if kind == "rate" and round(value, 3) != value:
            raise ValueError(f"kpi_targets.{kpi} must have at most 3 decimal places")
        if kind == "count" and (value < 0 or value != int(value)):
            raise ValueError(f"kpi_targets.{kpi} must be a whole number of at least 0")
        checked[kpi] = float(value) + 0.0 if kind == "rate" else int(value)  # + 0.0: no -0.0
    return checked


def _md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _percent(rate: float | None) -> str:
    return "n/a" if rate is None else f"{rate * 100:.1f}%"


def _kpi_tile(
    kpi: str,
    title: str,
    value: Any,
    display: str,
    targets: dict[str, float | int],
    as_of: str,
    source: str,
) -> dict[str, Any]:
    """One KPI tile: value, target, delta against it, and where and when it was measured."""

    better, kind = KPI_TARGETS.get(kpi, (None, None))
    target = targets.get(kpi)
    tile: dict[str, Any] = {
        "kpi": kpi,
        "title": title,
        "value": value,
        "display": display,
        "better": better,
        "target": target,
        "target_display": None,
        "delta": None,
        "delta_display": None,
        "status": "no_target" if target is None else "unmeasured",
        "as_of_utc": as_of,
        "source": source + ("; target from the outcome config" if target is not None else ""),
    }
    if target is None:
        return tile
    tile["target_display"] = _percent(target) if kind == "rate" else str(target)
    if value is None:
        return tile
    if kind == "rate":
        delta: float | int = round(value - target, 3)
        tile["delta_display"] = f"{delta * 100:+.1f} pp"
    else:
        delta = int(value) - int(target)
        tile["delta_display"] = f"{delta:+d}"
    tile["delta"] = delta
    met = value >= target if better == "higher" else value <= target
    tile["status"] = "on_target" if met else "off_target"
    return tile


def kpi_status_text(tile: dict[str, Any]) -> str:
    """The tile's standing against its target, in words."""

    if tile["status"] == "no_target":
        return "No target set"
    if tile["status"] == "unmeasured":
        return f"Target {tile['target_display']}; not measured yet"
    words = "on target"
    if tile["status"] == "off_target":
        words = "below target" if tile["better"] == "higher" else "above target"
    return f"{tile['delta_display']} against target {tile['target_display']}: {words}"


def _validate_inputs(
    requests: list[dict[str, Any]],
    ledger: dict[str, Any],
    config: dict[str, Any],
) -> tuple[datetime, ServiceCalendar, dict[str, list[dict[str, Any]]]]:
    if not isinstance(ledger, dict) or not isinstance(config, dict):
        raise ValueError("event ledger and outcome config must be JSON objects")
    schema = ledger.get("schema")
    if schema == LEDGER_SCHEMA:
        event_types, transitions = EVENT_TYPES, ALLOWED_TRANSITIONS
    elif schema == LEDGER_SCHEMA_V2:
        event_types, transitions = EVENT_TYPES_V2, ALLOWED_TRANSITIONS_V2
    else:
        raise ValueError(f"event ledger schema must be {LEDGER_SCHEMA} or {LEDGER_SCHEMA_V2}")
    if config.get("schema") != CONFIG_SCHEMA:
        raise ValueError(f"outcome config schema must be {CONFIG_SCHEMA}")
    as_of = _parse_utc(str(ledger.get("as_of_utc", "")), "as_of_utc")
    calendar = ServiceCalendar.from_dict(_expect(config.get("calendar", {}), dict, "calendar"))
    if any(not request.get("id") for request in requests):
        raise ValueError("every request requires an ID")
    request_ids = {str(request["id"]) for request in requests}
    if len(request_ids) != len(requests):
        raise ValueError("requests must have unique IDs")
    events = ledger.get("events")
    if not isinstance(events, list) or not events:
        raise ValueError("event ledger must contain at least one event")
    # The output repeats both parts, and such text cannot be written to a file.
    for part, copied in (("events", events), ("value_assumptions", config.get("value_assumptions"))):
        for where, reason in canonical_problems(copied, part):
            if reason == UNPAIRED_SURROGATE:
                raise ValueError(f"{where} {reason}")

    seen_ids: set[str] = set()
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    last_timestamp: dict[str, datetime] = {}
    for raw in events:
        if not isinstance(raw, dict):
            raise ValueError("every event must be an object")
        event_id = str(raw.get("event_id", ""))
        request_id = str(raw.get("request_id", ""))
        event_type = str(raw.get("event_type", ""))
        if not event_id:
            raise ValueError("every event requires event_id")
        if event_id in seen_ids:
            raise ValueError(f"duplicate event_id: {event_id}")
        seen_ids.add(event_id)
        if request_id not in request_ids:
            raise ValueError(f"event {event_id} references unknown request {request_id}")
        if event_type not in event_types:
            raise ValueError(f"event {event_id} has unsupported event_type {event_type}")
        if (
            event_type == CLOSED_WITHOUT_COMPLETION
            and raw.get("reason_category") not in CLOSING_REASON_CATEGORIES
        ):
            raise ValueError(
                f"event {event_id} reason_category must be one of "
                f"{', '.join(CLOSING_REASON_CATEGORIES)}"
            )
        occurred_at = _parse_utc(str(raw.get("occurred_at_utc", "")), f"{event_id}.occurred_at_utc")
        if occurred_at > as_of:
            raise ValueError(f"event {event_id} occurs after as_of_utc")
        if request_id in last_timestamp and occurred_at < last_timestamp[request_id]:
            raise ValueError(
                f"event {event_id} is out of chronological order for {request_id}"
            )
        last_timestamp[request_id] = occurred_at
        effort_minutes = raw.get("effort_minutes", 0)
        if (
            isinstance(effort_minutes, bool)
            or not isinstance(effort_minutes, int)
            or effort_minutes < 0
        ):
            raise ValueError(f"event {event_id} effort_minutes must be a non-negative integer")
        _number(effort_minutes, int, f"event {event_id} effort_minutes")
        event = dict(raw)
        event["_occurred_at"] = occurred_at
        grouped[request_id].append(event)

    missing = sorted(request_ids - set(grouped))
    if missing:
        raise ValueError(f"event ledger is missing requests: {', '.join(missing)}")

    for request_id, request_events in grouped.items():
        try:
            request_events.sort(key=lambda event: (event["_occurred_at"], event["event_id"]))
        except TypeError:
            raise ValueError(f"{request_id} event_id must be text in every event") from None
        state: str | None = None
        waiting = False
        for event in request_events:
            event_type = str(event["event_type"])
            if event_type == "external_counsel_referred":
                if state in {
                    None,
                    "submitted",
                    "acknowledged",
                    "completed",
                    CLOSED_WITHOUT_COMPLETION,
                }:
                    raise ValueError(
                        f"{request_id} external counsel referral is invalid while state is {state}"
                    )
                continue
            allowed = transitions.get(state, set())
            if event_type not in allowed:
                raise ValueError(
                    f"{request_id} invalid transition {state or 'start'} -> {event_type}"
                )
            if event_type == "waiting_on_business":
                if waiting:
                    raise ValueError(f"{request_id} already has an active business wait")
                waiting = True
            elif event_type == "resumed":
                if not waiting:
                    raise ValueError(f"{request_id} cannot resume without an active business wait")
                waiting = False
            elif event_type == CLOSED_WITHOUT_COMPLETION:
                # Closing ends a wait on the business that was still running.
                waiting = False
            state = event_type
        if waiting and state != "waiting_on_business":
            raise ValueError(f"{request_id} has an inconsistent waiting state")
    return as_of, calendar, grouped


def _hours(minutes: int) -> float:
    return round(minutes / 60, 2)


def _money(value: float) -> float:
    return round(value, 2)


def build_outcome_control_tower(
    requests: list[dict[str, Any]],
    ledger: dict[str, Any],
    config: dict[str, Any],
    policy: Policy | None = None,
) -> dict[str, Any]:
    """Build a deterministic outcome and value-control snapshot."""

    as_of, calendar, grouped = _validate_inputs(requests, ledger, config)
    ledger_schema = str(ledger["schema"])
    v2 = ledger_schema == LEDGER_SCHEMA_V2
    state_types = STATE_EVENTS_V2 if v2 else STATE_EVENTS
    targets = _kpi_targets(config)
    value = dict(_expect(config.get("value_assumptions", {}), dict, "value_assumptions"))

    def by_name(key: str, read: Callable[[Any], Any]) -> dict[str, Any]:
        field = f"value_assumptions.{key}"
        listed = _expect(value.get(key, {}), dict, field)
        return {str(name): _number(each, read, f"{field}.{name}") for name, each in listed.items()}

    role_rates: dict[str, float] = by_name("internal_role_hourly_cost_eur", float)
    default_role = str(value.get("default_internal_role", "Legal Counsel"))
    if default_role not in role_rates:
        raise ValueError("value assumptions require non-negative rates including default_internal_role")
    rate_key = "external_reference_hourly_rate_eur"
    external_rate = _number(value.get(rate_key, 0), float, f"value_assumptions.{rate_key}")
    baseline_minutes: dict[str, int] = by_name("baseline_effort_minutes_by_request_type", int)
    stalled_key = "stalled_after_business_hours"
    stalled_after = _number(config.get(stalled_key, 16), int, stalled_key, 1)

    request_rows: list[dict[str, Any]] = []
    queue_effort: dict[str, dict[str, float]] = defaultdict(
        lambda: {"requests": 0, "planned_points": 0, "observed_minutes": 0}
    )
    completed_count = 0
    closed_by_reason = dict.fromkeys(CLOSING_REASON_CATEGORIES, 0)
    response_hits = 0
    resolved_hits = 0
    response_measured = 0
    resolution_measured = 0
    total_internal_cost = 0.0
    total_efficiency_value = 0.0
    total_spend_avoidance = 0.0
    reopen_total = 0

    for request in sorted(requests, key=lambda item: str(item["id"])):
        request_id = str(request["id"])
        events = grouped[request_id]
        decision = decide(request, policy)
        state_events = [event for event in events if event["event_type"] in state_types]
        first_by_type: dict[str, dict[str, Any]] = {}
        for event in state_events:
            first_by_type.setdefault(str(event["event_type"]), event)
        submitted = first_by_type["submitted"]["_occurred_at"]
        final_state = str(state_events[-1]["event_type"])
        is_complete = final_state == "completed"
        # Closed without completion (ledger v2 only): the request is closed, and it is not
        # completed work. Its clocks stop at the closing event, as a completed one's do.
        closing_reason = (
            str(state_events[-1]["reason_category"])
            if final_state == CLOSED_WITHOUT_COMPLETION
            else None
        )
        is_closed = is_complete or closing_reason is not None
        endpoint = state_events[-1]["_occurred_at"] if is_closed else as_of
        gross_minutes = calendar.business_minutes(submitted, endpoint)

        wait_minutes = 0
        wait_start: datetime | None = None
        approval_minutes = 0
        approval_start: datetime | None = None
        for event in state_events:
            event_type = str(event["event_type"])
            occurred_at = event["_occurred_at"]
            if event_type == "waiting_on_business":
                wait_start = occurred_at
            elif event_type == "resumed" and wait_start is not None:
                wait_minutes += calendar.business_minutes(wait_start, occurred_at)
                wait_start = None
            if event_type == "approval_requested":
                approval_start = occurred_at
            elif event_type == "approved" and approval_start is not None:
                approval_minutes += calendar.business_minutes(approval_start, occurred_at)
                approval_start = None
        if wait_start is not None:
            wait_minutes += calendar.business_minutes(wait_start, endpoint)
        if approval_start is not None:
            approval_minutes += calendar.business_minutes(approval_start, endpoint)
        controlled_minutes = max(0, gross_minutes - wait_minutes)

        acknowledgement = first_by_type.get("acknowledged")
        response_minutes = (
            calendar.business_minutes(submitted, acknowledgement["_occurred_at"])
            if acknowledgement
            else None
        )
        response_target = decision.sla_response_hours * 60
        resolution_target = decision.sla_resolution_days * calendar.minutes_per_day
        response_status = "unmeasured"
        if response_minutes is not None:
            response_measured += 1
            response_status = "met" if response_minutes <= response_target else "breached"
            response_hits += response_status == "met"
        resolution_status = "open"
        if is_complete:
            resolution_measured += 1
            resolution_status = "met" if controlled_minutes <= resolution_target else "breached"
            resolved_hits += resolution_status == "met"
            completed_count += 1
        elif closing_reason is not None:
            # No resolution target applies: the row is in neither count of that measure.
            resolution_status = "not_applicable"
            closed_by_reason[closing_reason] += 1

        effort_minutes = sum(int(event.get("effort_minutes", 0)) for event in events)
        internal_cost = 0.0
        for event in events:
            minutes = int(event.get("effort_minutes", 0))
            role = str(event.get("actor_role", default_role))
            internal_cost += minutes / 60 * role_rates.get(role, role_rates[default_role])
        baseline = baseline_minutes.get(str(request.get("type")), effort_minutes)
        avoided_minutes = max(0, baseline - effort_minutes)
        efficiency_value = avoided_minutes / 60 * role_rates[default_role]
        spend_avoidance = 0.0
        if decision.external_counsel == "in-house":
            spend_avoidance = max(0.0, effort_minutes / 60 * external_rate - internal_cost)
        if closing_reason is not None:
            # Nothing was delivered, so no saving is claimed. The recorded effort is a cost.
            avoided_minutes, efficiency_value, spend_avoidance = 0, 0.0, 0.0

        planned_points = _effort_points(decision, request)
        queue = queue_effort[decision.queue]
        queue["requests"] += 1
        if closing_reason is None:
            # The plan for a request closed without completion was not carried out, so
            # its points and its effort are left out of the queue's calibration.
            queue["planned_points"] += planned_points
            queue["observed_minutes"] += effort_minutes

        reopen_count = sum(event["event_type"] == "reopened" for event in events)
        reopen_total += reopen_count
        last_event = state_events[-1]["_occurred_at"]
        inactive_minutes = (
            0 if is_closed else calendar.business_minutes(last_event, as_of)
        )
        stalled = not is_closed and inactive_minutes >= stalled_after * 60
        total_internal_cost += internal_cost
        total_efficiency_value += efficiency_value
        total_spend_avoidance += spend_avoidance

        row: dict[str, Any] = (
            {
                "request_id": request_id,
                "title": decision.title,
                "request_type": decision.type,
                "queue": decision.queue,
                "priority": decision.priority,
                "risk": decision.risk,
                "state": final_state,
                "submitted_at_utc": submitted.isoformat(),
                "last_event_at_utc": last_event.isoformat(),
                "first_response_business_hours": (
                    _hours(response_minutes) if response_minutes is not None else None
                ),
                "response_target_business_hours": _hours(response_target),
                "gross_cycle_business_hours": _hours(gross_minutes),
                "business_wait_hours": _hours(wait_minutes),
                "legal_controlled_hours": _hours(controlled_minutes),
                "resolution_target_business_hours": _hours(resolution_target),
                "approval_dwell_hours": _hours(approval_minutes),
                "inactive_business_hours": _hours(inactive_minutes),
                "response_sla": response_status,
                "resolution_sla": resolution_status,
                "reopen_count": reopen_count,
                "stalled": stalled,
                "planned_effort_points": planned_points,
                "observed_effort_minutes": effort_minutes,
                "value_proxy": {
                    "baseline_effort_minutes": baseline,
                    "estimated_minutes_avoided": avoided_minutes,
                    "estimated_internal_cost_eur": _money(internal_cost),
                    "estimated_labour_efficiency_value_eur": _money(efficiency_value),
                    "estimated_external_spend_avoidance_eur": _money(spend_avoidance),
                },
                "timeline": [
                    {
                        key: value
                        for key, value in event.items()
                        if not key.startswith("_")
                    }
                    for event in events
                ],
            }
        )
        if v2:
            row["closed_without_completion_reason"] = closing_reason
        request_rows.append(row)

    closed_states = {"completed", CLOSED_WITHOUT_COMPLETION}
    queue_rows = []
    for queue_name, effort in sorted(queue_effort.items()):
        observed = int(effort["observed_minutes"])
        points = int(effort["planned_points"])
        queue_row: dict[str, Any] = {
            "queue": queue_name,
            "requests": int(effort["requests"]),
            "planned_effort_points": points,
            "observed_effort_minutes": observed,
            "observed_minutes_per_point": round(observed / points, 2) if points else None,
            "open_requests": sum(
                item["queue"] == queue_name and item["state"] not in closed_states
                for item in request_rows
            ),
            "stalled_requests": sum(
                item["queue"] == queue_name and item["stalled"] for item in request_rows
            ),
        }
        if v2:
            queue_row["closed_without_completion_requests"] = sum(
                item["queue"] == queue_name and item["state"] == CLOSED_WITHOUT_COMPLETION
                for item in request_rows
            )
        queue_rows.append(queue_row)

    stalled_rows = [row for row in request_rows if row["stalled"]]
    stalled_rows.sort(
        key=lambda row: (-float(row["inactive_business_hours"]), str(row["request_id"]))
    )
    bottlenecks = sorted(
        queue_rows,
        key=lambda row: (
            -int(row["stalled_requests"]),
            -int(row["open_requests"]),
            -int(row["observed_effort_minutes"]),
            str(row["queue"]),
        ),
    )
    state_counts = Counter(row["state"] for row in request_rows)
    response_rate = round(response_hits / response_measured, 3) if response_measured else None
    binding_queue = bottlenecks[0]["queue"] if bottlenecks else None
    as_of_text = as_of.isoformat()
    ledger_source = f"Service-event ledger, {len(ledger['events'])} events over {len(requests)} requests"
    kpi_tiles = [
        _kpi_tile(
            "throughput_rate",
            "Completed requests",
            round(completed_count / len(request_rows), 3),
            f"{completed_count}/{len(request_rows)}",
            targets,
            as_of_text,
            ledger_source,
        ),
        _kpi_tile(
            "response_sla_attainment",
            "Response SLA attainment",
            response_rate,
            _percent(response_rate),
            targets,
            as_of_text,
            ledger_source + "; first response in business hours against each service level",
        ),
        _kpi_tile(
            "stalled_requests",
            "Stalled requests",
            len(stalled_rows),
            str(len(stalled_rows)),
            targets,
            as_of_text,
            ledger_source + f"; open and inactive for {stalled_after} business hours or more",
        ),
        _kpi_tile(
            "binding_queue",
            "Binding queue",
            binding_queue,
            str(binding_queue),
            targets,
            as_of_text,
            "Queue calibration; most stalled, then most open requests",
        ),
    ]
    closed_count = sum(closed_by_reason.values())
    summary: dict[str, Any] = {
        "requests": len(request_rows),
        "completed_requests": completed_count,
        "open_requests": len(request_rows) - completed_count - closed_count,
    }
    if v2:
        summary["closed_without_completion_requests"] = closed_count
        summary["closed_without_completion_by_reason"] = closed_by_reason
    summary.update(
        {
            "stalled_requests": len(stalled_rows),
            "throughput_rate": round(completed_count / len(request_rows), 3),
            "reopen_count": reopen_total,
            "response_sla_attainment": response_rate,
            "resolution_sla_attainment": (
                round(resolved_hits / resolution_measured, 3) if resolution_measured else None
            ),
            "states": dict(sorted(state_counts.items())),
            "binding_queue": binding_queue,
        }
    )
    return {
        "schema": OUTPUT_SCHEMAS[ledger_schema],
        "generated_at_utc": as_of_text,
        "source": {
            "ledger_schema": ledger_schema,
            "config_schema": CONFIG_SCHEMA,
            "request_count": len(requests),
            "event_count": len(ledger["events"]),
        },
        "calendar": {
            **asdict(calendar),
            "working_weekdays": list(calendar.working_weekdays),
            "excluded_dates": sorted(item.isoformat() for item in calendar.excluded_dates),
        },
        "executive_summary": summary,
        "kpi_targets": targets,
        "kpi_tiles": kpi_tiles,
        "value_proxy": {
            "assumption_notice": (
                "All monetary figures are assumption-based management proxies over "
                "synthetic effort records. They are not realised savings or accounting conclusions."
            ),
            "assumptions": value,
            "estimated_internal_cost_eur": _money(total_internal_cost),
            "estimated_labour_efficiency_value_eur": _money(total_efficiency_value),
            "estimated_external_spend_avoidance_eur": _money(total_spend_avoidance),
        },
        "queue_calibration": queue_rows,
        "bottlenecks": bottlenecks,
        "action_queue": [
            {
                "request_id": row["request_id"],
                "title": row["title"],
                "queue": row["queue"],
                "state": row["state"],
                "inactive_business_hours": row["inactive_business_hours"],
                "recommended_action": (
                    "Confirm the next business input and owner."
                    if row["state"] == "waiting_on_business"
                    else "Review ownership, priority, and the next controlled step."
                ),
            }
            for row in stalled_rows
        ],
        "requests": request_rows,
        "review_gate": (
            "A human legal-operations owner must validate event completeness, calendar settings, "
            "effort records, value assumptions, and every staffing or external-counsel decision."
        ),
        "external_action_allowed": False,
    }


def _closed_without_completion_text(summary: dict[str, Any]) -> str | None:
    """The count of requests closed without completion and its reasons; None in a v1 output."""

    if "closed_without_completion_requests" not in summary:
        return None
    reasons = ", ".join(
        f"{reason} {count}"
        for reason, count in summary["closed_without_completion_by_reason"].items()
    )
    return f"{summary['closed_without_completion_requests']} ({reasons})"


def _state_text(row: dict[str, Any]) -> str:
    """A request's state, with the reason category where it closed without completion."""

    reason = row.get("closed_without_completion_reason")
    return f"{row['state']} ({reason})" if reason else str(row["state"])


def render_outcome_markdown(tower: dict[str, Any]) -> str:
    summary = tower["executive_summary"]
    value = tower["value_proxy"]
    closed = _closed_without_completion_text(summary)
    lines = [
        "# Legal Function Outcome Control Tower",
        "",
        f"**Observed at: {tower['generated_at_utc']}**",
        "",
        "## KPI tiles",
        "",
        "| KPI | Value | Against target | As of | Source |",
        "| --- | --- | --- | --- | --- |",
        *(
            f"| {_md_cell(tile['title'])} | {_md_cell(tile['display'])} "
            f"| {_md_cell(kpi_status_text(tile))} | {tile['as_of_utc']} | {_md_cell(tile['source'])} |"
            for tile in tower["kpi_tiles"]
        ),
        "",
        "## Executive outcome",
        "",
        f"- Requests: {summary['requests']}",
        f"- Completed: {summary['completed_requests']}",
        f"- Open: {summary['open_requests']}",
        *([] if closed is None else [f"- Closed without completion: {closed}"]),
        f"- Stalled: {summary['stalled_requests']}",
        f"- Response SLA attainment: {_percent(summary['response_sla_attainment'])}",
        f"- Resolution SLA attainment: {_percent(summary['resolution_sla_attainment'])}",
        f"- Binding queue: {summary['binding_queue']}",
        "",
        "## Queue calibration",
        "",
        "| Queue | Requests | Open | Stalled | Planned points | Observed minutes | Minutes per point |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    if closed is not None:
        lines[-2:] = [
            "| Queue | Requests | Open | Closed without completion | Stalled "
            "| Planned points | Observed minutes | Minutes per point |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    for row in tower["queue_calibration"]:
        per_point = "n/a" if row["observed_minutes_per_point"] is None else f"{row['observed_minutes_per_point']:.2f}"
        closed_cell = (
            "" if closed is None else f"| {row['closed_without_completion_requests']} "
        )
        lines.append(
            f"| {row['queue']} | {row['requests']} | {row['open_requests']} {closed_cell}"
            f"| {row['stalled_requests']} | {row['planned_effort_points']} "
            f"| {row['observed_effort_minutes']} | {per_point} |"
        )
    lines.extend(
        [
            "",
            "## Value proxies",
            "",
            value["assumption_notice"],
            "",
            f"- Estimated internal cost: EUR {value['estimated_internal_cost_eur']:.2f}",
            (
                "- Estimated labour-efficiency value: "
                f"EUR {value['estimated_labour_efficiency_value_eur']:.2f}"
            ),
            (
                "- Estimated external-spend avoidance: "
                f"EUR {value['estimated_external_spend_avoidance_eur']:.2f}"
            ),
            "",
            "## Stalled action queue",
            "",
        ]
    )
    if not tower["action_queue"]:
        lines.append("No request meets the configured stalled threshold.")
    else:
        for item in tower["action_queue"]:
            lines.append(
                f"- `{item['request_id']}` ({item['queue']}, {item['state']}, "
                f"{item['inactive_business_hours']:.2f}h): {item['recommended_action']}"
            )
    lines.extend(
        [
            "",
            "## Request outcomes",
            "",
            "| Request | Queue | State | Gross h | Business wait h | Legal-controlled h | Response SLA | Resolution SLA |",
            "| --- | --- | --- | ---: | ---: | ---: | --- | --- |",
        ]
    )
    for row in tower["requests"]:
        lines.append(
            f"| {row['request_id']} | {row['queue']} | {_state_text(row)} "
            f"| {row['gross_cycle_business_hours']:.2f} | {row['business_wait_hours']:.2f} "
            f"| {row['legal_controlled_hours']:.2f} | {row['response_sla']} "
            f"| {row['resolution_sla']} |"
        )
    lines.extend(["", "## Review gate", "", tower["review_gate"], ""])
    return "\n".join(lines)


def _tile_html(tile: dict[str, Any]) -> str:
    standing = "on" if tile["status"] == "on_target" else "off" if tile["status"] == "off_target" else ""
    mark = {"on": "✓ ", "off": "✗ "}.get(standing, "")
    return (
        '<div class="metric">'
        f'<span class="metric-title">{html.escape(str(tile["title"]))}</span>'
        f"<strong>{html.escape(str(tile['display']))}</strong>"
        f'<span class="kpi-status {standing}">{mark}{html.escape(kpi_status_text(tile))}</span>'
        f'<span class="kpi-meta">As of {html.escape(str(tile["as_of_utc"]))}. '
        f"{html.escape(str(tile['source']))}.</span>"
        "</div>"
    )


def render_outcome_html(tower: dict[str, Any]) -> str:
    closed = _closed_without_completion_text(tower["executive_summary"])
    # A v2 output has one more column in the queue table and one more section.
    closed_heading = "" if closed is None else "<th>Closed without completion</th>"
    closed_section = (
        ""
        if closed is None
        else (
            "<section><h2>Closed without completion</h2>"
            f"<p>Requests closed without being completed: <strong>{html.escape(closed)}</strong>. "
            "They are counted on their own: not as completed, open or stalled, and no "
            "resolution target applies to them.</p></section>\n"
        )
    )
    queue_rows = "".join(
        "<tr>"
        f"<td>{html.escape(str(row['queue']))}</td>"
        f"<td>{row['requests']}</td><td>{row['open_requests']}</td>"
        + ("" if closed is None else f"<td>{row['closed_without_completion_requests']}</td>")
        + f"<td>{row['stalled_requests']}</td><td>{row['planned_effort_points']}</td>"
        f"<td>{row['observed_effort_minutes']}</td>"
        f"<td>{row['observed_minutes_per_point'] if row['observed_minutes_per_point'] is not None else 'n/a'}</td>"
        "</tr>"
        for row in tower["queue_calibration"]
    )
    actions = "".join(
        "<li>"
        f"<strong>{html.escape(str(item['request_id']))}</strong> "
        f"{html.escape(str(item['title']))}<br>"
        f"<span>{html.escape(str(item['queue']))} · {html.escape(str(item['state']))} · "
        f"{item['inactive_business_hours']:.2f} business hours inactive</span><br>"
        f"{html.escape(str(item['recommended_action']))}</li>"
        for item in tower["action_queue"]
    ) or "<li>No request meets the stalled threshold.</li>"
    request_rows = "".join(
        "<tr>"
        f"<td>{html.escape(str(row['request_id']))}</td>"
        f"<td>{html.escape(str(row['queue']))}</td>"
        f"<td>{html.escape(_state_text(row))}</td>"
        f"<td>{row['gross_cycle_business_hours']:.2f}</td>"
        f"<td>{row['business_wait_hours']:.2f}</td>"
        f"<td>{row['legal_controlled_hours']:.2f}</td>"
        f"<td>{html.escape(str(row['response_sla']))}</td>"
        f"<td>{html.escape(str(row['resolution_sla']))}</td>"
        "</tr>"
        for row in tower["requests"]
    )
    value = tower["value_proxy"]
    embedded = html.escape(json.dumps(tower, indent=2, ensure_ascii=False))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Legal Function Outcome Control Tower</title>
<style>
{TOKENS_CSS}* {{ box-sizing:border-box; }}
body {{ margin:0; font:15px/1.5 var(--font); color:var(--ink); background:var(--bg); }}
main {{ max-width:1180px; margin:0 auto; padding:42px 24px 64px; }}
h1 {{ margin:0; font:700 35px/1.15 var(--font-head); }}
h2 {{ margin:34px 0 14px; font-size:19px; }}
.eyebrow {{ color:var(--accent); font-weight:700; letter-spacing:.08em; text-transform:uppercase; font-size:12px; }}
.muted {{ color:var(--muted); }}
.metrics {{ display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:12px; margin:24px 0; }}
.metric, section {{ background:var(--surface); border:1px solid var(--line); border-radius:10px; }}
.metric {{ padding:18px; min-width:0; overflow-wrap:anywhere; }}
.metric strong {{ display:block; font-size:28px; }}
.metric span {{ color:var(--muted); }}
.metric .metric-title {{ display:block; color:var(--ink); font-weight:600; }}
.metric .kpi-status {{ display:block; margin-top:6px; color:var(--ink); }}
.metric .kpi-status.on {{ color:var(--ok); }}
.metric .kpi-status.off {{ color:var(--bad); }}
.metric .kpi-meta {{ display:block; margin-top:6px; font-size:12.5px; }}
section {{ padding:22px; margin-top:18px; }}
.table-scroll {{ overflow-x:auto; }}
table {{ width:100%; border-collapse:collapse; min-width:760px; }}
th, td {{ padding:10px 9px; border-bottom:1px solid var(--line); text-align:left; }}
th {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.04em; }}
ul {{ padding-left:20px; }}
li {{ margin:12px 0; }}
code {{ font-family:var(--font-mono); background:var(--panel); padding:2px 5px; border-radius:4px; }}
details {{ margin-top:24px; }}
pre {{ font-family:var(--font-mono); white-space:pre-wrap; overflow-wrap:anywhere; }}
:focus-visible {{ outline:3px solid var(--focus); outline-offset:2px; }}
@media (max-width:900px) {{ .metrics {{ grid-template-columns:repeat(2,minmax(0,1fr)); }} }}
@media (max-width:480px) {{ .metrics {{ grid-template-columns:1fr; }} }}
{PRINT_CSS}</style>
</head>
<body>
<main>
<p class="eyebrow">Observed legal service delivery · synthetic demonstration</p>
<h1>Legal Function Outcome Control Tower</h1>
<p class="muted">Snapshot {html.escape(str(tower['generated_at_utc']))}. Local reviewer artifact with no external actions.</p>
<div class="metrics">
{"".join(_tile_html(tile) for tile in tower["kpi_tiles"])}
</div>
<section><h2>Stalled action queue</h2><ul>{actions}</ul></section>
{closed_section}<section><h2 id="calibration-h">Queue calibration</h2><div class="table-scroll" role="region" aria-labelledby="calibration-h" tabindex="0"><table><thead><tr><th>Queue</th><th>Requests</th><th>Open</th>{closed_heading}<th>Stalled</th><th>Planned points</th><th>Observed minutes</th><th>Minutes / point</th></tr></thead><tbody>{queue_rows}</tbody></table></div></section>
<section><h2>Value proxies</h2><p>{html.escape(str(value['assumption_notice']))}</p>
<p><strong>EUR {value['estimated_labour_efficiency_value_eur']:.2f}</strong> estimated labour-efficiency value · <strong>EUR {value['estimated_external_spend_avoidance_eur']:.2f}</strong> estimated external-spend avoidance</p></section>
<section><h2 id="outcomes-h">Request outcomes</h2><div class="table-scroll" role="region" aria-labelledby="outcomes-h" tabindex="0"><table><thead><tr><th>Request</th><th>Queue</th><th>State</th><th>Gross h</th><th>Business wait h</th><th>Controlled h</th><th>Response SLA</th><th>Resolution SLA</th></tr></thead><tbody>{request_rows}</tbody></table></div></section>
<section><h2>Review gate</h2><p>{html.escape(str(tower['review_gate']))}</p></section>
<details><summary>Machine-readable snapshot</summary><pre>{embedded}</pre></details>
</main>
</body>
</html>
"""


def write_outcome_artifacts(tower: dict[str, Any], output_dir: Path) -> dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "json": output_dir / "legal-outcome-control-tower.json",
        "markdown": output_dir / "legal-outcome-control-tower.md",
        "html": output_dir / "legal-outcome-control-tower.html",
    }
    paths["json"].write_text(
        json.dumps(tower, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    paths["markdown"].write_text(render_outcome_markdown(tower), encoding="utf-8")
    paths["html"].write_text(render_outcome_html(tower), encoding="utf-8")
    return paths
