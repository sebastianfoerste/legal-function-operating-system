from __future__ import annotations

import json
import re
import tempfile
import unittest
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any
from unittest import mock

from legal_function_os.cli import main as cli_main
from legal_function_os.design_tokens import PRINT_CSS, TOKENS_CSS
from legal_function_os.outcome_control_tower import (
    ServiceCalendar,
    _parse_utc,
    build_outcome_control_tower,
    kpi_status_text,
    render_outcome_html,
    render_outcome_markdown,
)
from tests.test_policy import run_cli

ROOT = Path(__file__).resolve().parents[1]
RATES = "value_assumptions.internal_role_hourly_cost_eur"
RATE = f"{RATES}.Legal Counsel"
EXTERNAL = "value_assumptions.external_reference_hourly_rate_eur"
MINUTES = "value_assumptions.baseline_effort_minutes_by_request_type"
UP_TO = "must be a number from 0 to 1,000,000,000"
HALF = "contains an unpaired surrogate, which is not a character"
CLOCK = "workday_start and workday_end must use HH:MM"
ZERO_TO_SIX = "working_weekdays must be a number from 0 to 6"
# Where a wrong value stands in the config, or in the ledger, and what is said of it.
WRONG_CONFIG: tuple[tuple[str, Any, str], ...] = (
    ("calendar", [], "calendar must be a JSON object"),
    ("calendar", None, "calendar must be a JSON object"),
    ("calendar.workday_start", 9, CLOCK),
    ("calendar.workday_start", "9am", CLOCK),
    ("calendar.workday_end", "18:00+01:00", CLOCK),
    ("calendar.workday_end", "24:01", CLOCK),
    ("calendar.workday_end", "09:00", "workday_end must be after workday_start"),
    ("calendar.workday_end", "24:00", "workday_end must be after workday_start"),
    ("calendar.working_weekdays", 5, "working_weekdays must be a JSON array"),
    ("calendar.working_weekdays", [], "working_weekdays must contain values from 0 to 6"),
    ("calendar.working_weekdays", [0, None], ZERO_TO_SIX),
    ("calendar.working_weekdays", [float("inf")], ZERO_TO_SIX),
    ("calendar.working_weekdays", [7], ZERO_TO_SIX),
    ("calendar.excluded_dates", None, "excluded_dates must be a JSON array"),
    ("calendar.excluded_dates", ["2026-1-1"], "excluded_dates must contain ISO dates"),
    ("calendar.excluded_dates", [None], "excluded_dates must contain ISO dates"),
    ("stalled_after_business_hours", float("inf"), "stalled_after_business_hours must be a number from 1 to"),
    ("stalled_after_business_hours", [16], "stalled_after_business_hours must be a number from 1 to"),
    ("stalled_after_business_hours", 0, "stalled_after_business_hours must be a number from 1 to"),
    ("value_assumptions", ["currency"], "value_assumptions must be a JSON object"),
    ("value_assumptions.currency", "\ud800", f"value_assumptions.currency {HALF}"),
    (RATES, [], f"{RATES} must be a JSON object"),
    (RATES, None, f"{RATES} must be a JSON object"),
    (RATES, {"Privacy Counsel": 1}, "non-negative rates including default_internal_role"),
    (RATE, None, f"{RATE} {UP_TO}"),
    (RATE, [145], f"{RATE} {UP_TO}"),
    (RATE, True, f"{RATE} {UP_TO}"),
    (RATE, -1, f"{RATE} {UP_TO}"),
    (RATE, 10**400, f"{RATE} {UP_TO}"),
    (RATE, float("nan"), f"{RATE} {UP_TO}"),
    (RATE, "Infinity", f"{RATE} {UP_TO}"),
    (EXTERNAL, 10**400, f"{EXTERNAL} {UP_TO}"),
    (EXTERNAL, 10**9 + 1, f"{EXTERNAL} {UP_TO}"),
    (EXTERNAL, {}, f"{EXTERNAL} {UP_TO}"),
    (EXTERNAL, -0.5, f"{EXTERNAL} {UP_TO}"),
    (MINUTES, [], f"{MINUTES} must be a JSON object"),
    (f"{MINUTES}.dpa", float("inf"), f"{MINUTES}.dpa {UP_TO}"),
    (f"{MINUTES}.dpa", "six hours", f"{MINUTES}.dpa {UP_TO}"),
    (f"{MINUTES}.dpa", -1, f"{MINUTES}.dpa {UP_TO}"),
)
WRONG_LEDGER: tuple[tuple[str, Any, str], ...] = (
    ("as_of_utc", "9999-12-31T23:59:59Z", "as_of_utc must lie in the years 1900 to 2999"),
    ("as_of_utc", "2999-12-31T24:00Z", "as_of_utc must lie in the years 1900 to 2999"),
    ("as_of_utc", 2026, "as_of_utc must be an ISO-8601 timestamp"),
    ("as_of_utc", "2026-07-17T16:00:00z", "as_of_utc must be an ISO-8601 timestamp"),
    ("as_of_utc", "20260717T160000", "as_of_utc must include a timezone"),
    ("events", {}, "event ledger must contain at least one event"),
    ("events.0.occurred_at_utc", "0001-01-01T00:00:00+23:00",
     "EVT-1001-01.occurred_at_utc must lie in the years 1900 to 2999"),
    ("events.1.effort_minutes", 10**400, f"event EVT-1001-02 effort_minutes {UP_TO}"),
    ("events.1.effort_minutes", True, "event EVT-1001-02 effort_minutes must be a non-negative integer"),
    ("events.1.effort_minutes", 1.5, "event EVT-1001-02 effort_minutes must be a non-negative integer"),
    ("events.1.note", "\ud800", f"events[1].note {HALF}"),
)


def changed(payload: dict[str, Any], place: str, value: Any) -> dict[str, Any]:
    """A copy of ``payload`` with ``value`` at a place such as ``events.0.note``."""

    payload = deepcopy(payload)
    *way, last = (int(step) if step.isdigit() else step for step in place.split("."))
    inner: Any = payload
    for step in way:
        inner = inner[step]
    inner[last] = value
    return payload


class OutcomeControlTowerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.requests = json.loads(
            (ROOT / "src" / "legal_function_os" / "data" / "sample_requests.json").read_text(encoding="utf-8")
        )
        self.ledger = json.loads(
            (ROOT / "src" / "legal_function_os" / "data" / "service_events.json").read_text(encoding="utf-8")
        )
        self.config = json.loads(
            (ROOT / "src" / "legal_function_os" / "data" / "outcome_config.json").read_text(encoding="utf-8")
        )

    def test_seeded_tower_reconciles_and_surfaces_bottleneck(self) -> None:
        tower = build_outcome_control_tower(self.requests, self.ledger, self.config)

        self.assertEqual(tower["schema"], "legal-function-os.outcome-control-tower.v1")
        self.assertEqual(tower["executive_summary"]["requests"], 8)
        self.assertEqual(tower["executive_summary"]["binding_queue"], "Commercial")
        self.assertGreaterEqual(tower["executive_summary"]["stalled_requests"], 2)
        self.assertFalse(tower["external_action_allowed"])
        for row in tower["requests"]:
            self.assertAlmostEqual(
                row["gross_cycle_business_hours"],
                row["business_wait_hours"] + row["legal_controlled_hours"],
                places=2,
            )
        self.assertIn(
            "assumption-based management proxies",
            tower["value_proxy"]["assumption_notice"],
        )

    def test_business_calendar_handles_weekend_and_excluded_date(self) -> None:
        calendar = ServiceCalendar.from_dict(self.config["calendar"])
        start = datetime.fromisoformat("2026-07-09T15:00:00+00:00")
        end = datetime.fromisoformat("2026-07-13T09:00:00+00:00")

        self.assertEqual(calendar.business_minutes(start, end), 180)

    def test_each_end_of_the_working_day_keeps_its_own_offset(self) -> None:
        calendar = ServiceCalendar.from_dict({"workday_start": "09:00+02:00", "workday_end": "18:00+01:00"})
        monday, tuesday = (_parse_utc(f"2026-07-0{day}T00:00:00Z", "at") for day in (6, 7))

        self.assertEqual(calendar.minutes_per_day, 600)
        # The calendar's own time zone counts for both ends, so these are nine hours.
        self.assertEqual(calendar.business_minutes(monday, tuesday), 540)

    def test_unknown_request_and_invalid_transition_fail(self) -> None:
        unknown = deepcopy(self.ledger)
        unknown["events"][0]["request_id"] = "REQ-UNKNOWN"
        with self.assertRaisesRegex(ValueError, "unknown request"):
            build_outcome_control_tower(self.requests, unknown, self.config)

        invalid = deepcopy(self.ledger)
        invalid["events"][1]["event_type"] = "completed"
        with self.assertRaisesRegex(ValueError, "invalid transition"):
            build_outcome_control_tower(self.requests, invalid, self.config)

        unordered = deepcopy(self.ledger)
        unordered["events"][1], unordered["events"][2] = (
            unordered["events"][2],
            unordered["events"][1],
        )
        with self.assertRaisesRegex(ValueError, "chronological order"):
            build_outcome_control_tower(self.requests, unordered, self.config)

    def test_renderers_are_deterministic_and_escape_html(self) -> None:
        requests = deepcopy(self.requests)
        requests[0]["title"] = "Enterprise <script>alert(1)</script>"
        tower = build_outcome_control_tower(requests, self.ledger, self.config)

        self.assertEqual(
            render_outcome_markdown(tower),
            render_outcome_markdown(
                build_outcome_control_tower(requests, self.ledger, self.config)
            ),
        )
        rendered = render_outcome_html(tower)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)

    def _tiles(self, tower: dict) -> dict:
        return {tile["kpi"]: tile for tile in tower["kpi_tiles"]}

    def test_html_uses_shared_tokens_and_focusable_tables(self) -> None:
        tower = build_outcome_control_tower(self.requests, self.ledger, self.config)
        rendered = render_outcome_html(tower)
        style = rendered.split("<style>\n", 1)[1].split("</style>", 1)[0]

        self.assertTrue(style.startswith(TOKENS_CSS))
        self.assertTrue(style.endswith(PRINT_CSS))
        own = style[len(TOKENS_CSS) : -len(PRINT_CSS)]
        self.assertNotRegex(own, r"#[0-9a-fA-F]{3,6}\b")
        self.assertNotRegex(own, r"(?<![-\w])white(?![-\w])")
        for retired in ("Inter", "rgba(", "--teal"):
            self.assertNotIn(retired, own)
        self.assertIn(":focus-visible", own)
        # A table wider than a phone scrolls inside a region the keyboard can reach,
        # named by its section heading.
        tables = re.findall(r'(<div[^>]*>)<table>', rendered)
        self.assertEqual(len(tables), rendered.count("<table>"))
        self.assertEqual(len(tables), 2)
        for wrapper in tables:
            label = re.fullmatch(
                r'<div class="table-scroll" role="region" aria-labelledby="([a-z-]+)" tabindex="0">',
                wrapper,
            )
            assert label is not None, wrapper
            self.assertIn(f'<h2 id="{label.group(1)}">', rendered)
        self.assertNotIn("overflow:auto", own)

    def test_kpi_tiles_show_target_delta_as_of_and_source(self) -> None:
        tower = build_outcome_control_tower(self.requests, self.ledger, self.config)
        tiles = self._tiles(tower)
        self.assertEqual(
            [tile["title"] for tile in tower["kpi_tiles"]],
            ["Completed requests", "Response SLA attainment", "Stalled requests", "Binding queue"],
        )
        expected = {
            "throughput_rate": ("6/8", "70.0%", "+5.0 pp", "on_target", "+5.0 pp against target 70.0%: on target"),
            "response_sla_attainment": ("87.5%", "90.0%", "-2.5 pp", "off_target", "-2.5 pp against target 90.0%: below target"),
            "stalled_requests": ("2", "0", "+2", "off_target", "+2 against target 0: above target"),
            "binding_queue": ("Commercial", None, None, "no_target", "No target set"),
        }
        for kpi, (display, target, delta, status, words) in expected.items():
            tile = tiles[kpi]
            self.assertEqual(
                (tile["display"], tile["target_display"], tile["delta_display"], tile["status"]),
                (display, target, delta, status),
                kpi,
            )
            self.assertEqual(kpi_status_text(tile), words)
            self.assertEqual(tile["as_of_utc"], "2026-07-17T16:00:00+00:00")
        self.assertIn("52 events over 8 requests", tiles["response_sla_attainment"]["source"])
        self.assertTrue(tiles["stalled_requests"]["source"].endswith("target from the outcome config"))
        self.assertNotIn("target from", tiles["binding_queue"]["source"])
        rendered = render_outcome_html(tower)
        self.assertIn("✗ -2.5 pp against target 90.0%: below target", rendered)
        self.assertIn("✓ +5.0 pp against target 70.0%: on target", rendered)
        self.assertIn(
            "| Stalled requests | 2 | +2 against target 0: above target | 2026-07-17T16:00:00+00:00 |",
            render_outcome_markdown(tower),
        )

    def test_as_of_comes_from_the_ledger_only(self) -> None:
        later = deepcopy(self.ledger)
        later["as_of_utc"] = "2026-07-20T09:00:00Z"
        tiles = self._tiles(build_outcome_control_tower(self.requests, later, self.config))
        self.assertEqual(
            {tile["as_of_utc"] for tile in tiles.values()}, {"2026-07-20T09:00:00+00:00"}
        )
        self.assertNotEqual(tiles["stalled_requests"]["display"], "")

    def test_a_target_met_exactly_is_on_target_in_either_direction(self) -> None:
        config = deepcopy(self.config)
        config["kpi_targets"] = {"response_sla_attainment": 0.875, "stalled_requests": 2}
        tiles = self._tiles(build_outcome_control_tower(self.requests, self.ledger, config))
        self.assertEqual(
            (tiles["response_sla_attainment"]["delta_display"], tiles["response_sla_attainment"]["status"]),
            ("+0.0 pp", "on_target"),
        )
        self.assertEqual(
            (tiles["stalled_requests"]["delta_display"], tiles["stalled_requests"]["status"]),
            ("+0", "on_target"),
        )
        self.assertEqual(tiles["throughput_rate"]["status"], "no_target")

    def test_kpi_targets_are_optional_and_checked(self) -> None:
        config = deepcopy(self.config)
        del config["kpi_targets"]
        tower = build_outcome_control_tower(self.requests, self.ledger, config)
        self.assertEqual({tile["status"] for tile in tower["kpi_tiles"]}, {"no_target"})
        self.assertEqual(tower["kpi_targets"], {})
        bad = [
            ([], "must be a JSON object"),
            ({"first_response_hours": 4}, "unknown KPI: first_response_hours"),
            ({"response_sla_attainment": 1.5}, "between 0 and 1"),
            ({"response_sla_attainment": -0.1}, "between 0 and 1"),
            ({"throughput_rate": "90%"}, "must be a number"),
            ({"throughput_rate": True}, "must be a number"),
            ({"throughput_rate": float("nan")}, "must be a number"),
            ({"stalled_requests": float("inf")}, "must be a number"),
            ({"stalled_requests": -1}, "whole number of at least 0"),
            ({"stalled_requests": 1.5}, "whole number of at least 0"),
            ({"response_sla_attainment": 0.8755}, "at most 3 decimal places"),
            ({"throughput_rate": 10**400}, "between 0 and 1"),
        ]
        for targets, message in bad:
            config["kpi_targets"] = targets
            with self.assertRaisesRegex(ValueError, message, msg=repr(targets)):
                build_outcome_control_tower(self.requests, self.ledger, config)

    def test_odd_but_valid_targets_render_plainly(self) -> None:
        config = deepcopy(self.config)
        config["kpi_targets"] = {"throughput_rate": -0.0, "stalled_requests": 10**400}
        tiles = self._tiles(build_outcome_control_tower(self.requests, self.ledger, config))
        self.assertEqual(tiles["throughput_rate"]["target_display"], "0.0%")
        self.assertEqual(tiles["stalled_requests"]["status"], "on_target")

    def test_a_pipe_in_a_tile_does_not_break_the_markdown_table(self) -> None:
        tower = build_outcome_control_tower(self.requests, self.ledger, self.config)
        tower["kpi_tiles"][3]["display"] = "Commercial | EMEA"
        row = next(
            line
            for line in render_outcome_markdown(tower).splitlines()
            if line.startswith("| Binding queue")
        )
        self.assertIn("Commercial \\| EMEA", row)
        self.assertEqual(row.replace("\\|", "").count("|"), 6)

    def test_an_unmeasured_attainment_renders_as_not_measured(self) -> None:
        request = deepcopy(self.requests[0])
        ledger = {
            "schema": self.ledger["schema"],
            "as_of_utc": "2026-07-06T12:00:00Z",
            "events": [
                {
                    "event_id": "E-1",
                    "request_id": request["id"],
                    "event_type": "submitted",
                    "occurred_at_utc": "2026-07-06T09:00:00Z",
                    "actor_role": "Business Requester",
                }
            ],
        }
        tower = build_outcome_control_tower([request], ledger, self.config)
        tile = self._tiles(tower)["response_sla_attainment"]
        self.assertEqual((tile["display"], tile["status"]), ("n/a", "unmeasured"))
        self.assertEqual(kpi_status_text(tile), "Target 90.0%; not measured yet")
        self.assertIn("Response SLA attainment: n/a", render_outcome_markdown(tower))
        self.assertIn("Target 90.0%; not measured yet", render_outcome_html(tower))

    def test_request_rows_carry_their_service_level_targets(self) -> None:
        tower = build_outcome_control_tower(self.requests, self.ledger, self.config)
        for row in tower["requests"]:
            self.assertGreater(row["response_target_business_hours"], 0)
            self.assertGreater(row["resolution_target_business_hours"], 0)
            if row["first_response_business_hours"] is not None:
                met = row["first_response_business_hours"] <= row["response_target_business_hours"]
                self.assertEqual(row["response_sla"], "met" if met else "breached", row["request_id"])

    def test_a_wrong_value_is_refused_with_its_field(self) -> None:
        for wrong, refused in (
            (WRONG_CONFIG, lambda place, value: (self.ledger, changed(self.config, place, value))),
            (WRONG_LEDGER, lambda place, value: (changed(self.ledger, place, value), self.config)),
        ):
            for place, value, message in wrong:
                with self.subTest(place=place, value=str(value)[:20]):
                    with self.assertRaises(ValueError) as caught:
                        build_outcome_control_tower(self.requests, *refused(place, value))
                    self.assertIn(message, str(caught.exception))
        # Two events of one moment are read in the order of their ids.
        ledger = changed(self.ledger, "events.1.event_id", 7)
        ledger["events"][1]["occurred_at_utc"] = ledger["events"][0]["occurred_at_utc"]
        with self.assertRaisesRegex(ValueError, "REQ-1001 event_id must be text in every event"):
            build_outcome_control_tower(self.requests, ledger, self.config)

    def test_what_was_read_as_a_number_still_is(self) -> None:
        plain = build_outcome_control_tower(self.requests, self.ledger, self.config)
        for place, value in (
            (RATE, "145"), (RATE, 145.0), (EXTERNAL, "475.0"), (f"{MINUTES}.dpa", 360.9),
            ("stalled_after_business_hours", "16"), ("stalled_after_business_hours", 16.5),
            ("calendar.working_weekdays", ["0", 1.0, 2, 3, 4, 4]),
            ("calendar.workday_end", "18"), ("calendar.workday_end", 18),
        ):
            with self.subTest(place=place, value=value):
                tower = build_outcome_control_tower(
                    self.requests, self.ledger, changed(self.config, place, value)
                )
                for key in ("requests", "queue_calibration", "kpi_tiles", "executive_summary"):
                    self.assertEqual(tower[key], plain[key])
        # A whole hour can be given as a number.
        [ten, *others] = [
            build_outcome_control_tower(self.requests, self.ledger, changed(self.config, "calendar.workday_start", start))
            for start in ("10:00", "10", 10)
        ]
        self.assertNotEqual(ten["requests"], plain["requests"])
        self.assertEqual([tower["requests"] for tower in others], [ten["requests"]] * 2)
        # The ends of the range.
        for place, value in (
            (RATE, 0), (RATE, 10**9), (EXTERNAL, -0.0), (EXTERNAL, 10**9), (f"{MINUTES}.dpa", 10**9),
            ("stalled_after_business_hours", 1), ("stalled_after_business_hours", 10**9),
        ):
            with self.subTest(place=place, value=value):
                build_outcome_control_tower(self.requests, self.ledger, changed(self.config, place, value))
        for day, taken in (
            ("1899-12-31", False), ("1900-01-01", True), ("2999-12-31", True), ("3000-01-01", False)
        ):
            with self.subTest(day=day):
                if taken:
                    self.assertEqual(_parse_utc(f"{day}T12:00:00Z", "at").date().isoformat(), day)
                else:
                    with self.assertRaisesRegex(ValueError, "at must lie in the years"):
                        _parse_utc(f"{day}T12:00:00Z", "at")

    def test_a_time_is_read_alike_under_every_python_version(self) -> None:
        # Python's own reader refuses some of these in 3.10, some up to 3.13 and some from 3.14 on.
        def built(place: str, value: Any) -> dict[str, Any]:
            calendar = place.startswith("calendar.")
            ledger = self.ledger if calendar else changed(self.ledger, place, value)
            config = changed(self.config, place, value) if calendar else self.config
            return build_outcome_control_tower(self.requests, ledger, config)

        for place, plain, others in (
            ("as_of_utc", "2026-07-17T16:00:00Z", ("20260717T160000Z", "2026-07-17T16:00:00,0Z", "2026-07-17T16:00.0Z")),
            ("as_of_utc", "2026-07-18T00:00:00+02:00", ("2026-07-17T24:00:00+02:00", "2026-W29-5T24+0200")),
            ("events.0.occurred_at_utc", "2026-07-06T00:00:00Z", ("2026-07-05T24:00:00Z", "20260706T00Z", "2026-07-06T00:00.0Z")),
            ("calendar.workday_start", "00:00", ("0000", "24:00", "00:00.0")),
            ("calendar.workday_end", "17:30", ("1730", "17:30:00.0", "17:30.0")),
            ("calendar.excluded_dates", ["2026-07-10", "2026-07-13"], (["20260710", "2026W291"], ["2026-W28-5", "2026-W29"])),
        ):
            expected = built(place, plain)
            for value in others:
                with self.subTest(place=place, value=value):
                    tower = built(place, value)
                    # The output repeats the text of an event and of the working day as it was given.
                    *_, key = place.split(".")
                    holder: dict[str, Any] = {key: value}
                    if key == "occurred_at_utc":
                        holder = next(row for row in tower["requests"] if row["request_id"] == "REQ-1001")["timeline"][0]
                    elif key in ("workday_start", "workday_end"):
                        holder = tower["calendar"]
                    self.assertEqual(holder[key], value)
                    holder[key] = plain
                    self.assertEqual(tower, expected)

    def test_every_command_refuses_a_wrong_value_before_it_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out, config, ledger = Path(tmp) / "out", Path(tmp) / "config.json", Path(tmp) / "ledger.json"

            def refused(message: str) -> None:
                files = ["--events", str(ledger), "--config", str(config), "--out", str(out)]
                old = ["--events-input", str(ledger), "--outcome-config", str(config), "--outcome-output", str(out)]
                for argv, lead in (
                    (["board-pack", *files], "error: invalid"),
                    (["control-tower", *files], "error: invalid"),
                    ([*old, "--out", str(out)], "Invalid"),
                ):
                    with self.subTest(argv[0], message=message):
                        code, stdout, stderr = run_cli(argv)
                        self.assertEqual((code, stdout, out.exists()), (2, "", False))
                        self.assertEqual(stderr, f"{lead} outcome control tower input: {message}\n")

            for place, value, message in (
                (RATES, [], f"{RATES} must be a JSON object"),
                (EXTERNAL, 10**400, f"{EXTERNAL} {UP_TO}"),
                (EXTERNAL, float("inf"), f"{EXTERNAL} {UP_TO}"),
            ):
                config.write_text(json.dumps(changed(self.config, place, value)), encoding="utf-8")
                ledger.write_text(json.dumps(self.ledger), encoding="utf-8")
                refused(message)
            config.write_text(json.dumps(self.config), encoding="utf-8")
            ledger.write_text(json.dumps(changed(self.ledger, "events.1.note", "\ud800")), encoding="utf-8")
            refused(f"events[1].note {HALF}")
            # What nobody thought of does not end in a traceback either.
            ledger.write_text(json.dumps(self.ledger), encoding="utf-8")
            for error in (AttributeError, OverflowError, ZeroDivisionError, IndexError, TypeError, RecursionError):
                with mock.patch("legal_function_os.cli.build_outcome_control_tower", side_effect=error("words")):
                    refused("words")

    def test_cli_requires_all_outcome_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            status = cli_main(
                [
                    "--input",
                    str(ROOT / "src" / "legal_function_os" / "data" / "sample_requests.json"),
                    "--events-input",
                    str(ROOT / "src" / "legal_function_os" / "data" / "service_events.json"),
                    "--out",
                    tmp,
                    "--quiet",
                ]
            )
        self.assertEqual(status, 2)


if __name__ == "__main__":
    unittest.main()
