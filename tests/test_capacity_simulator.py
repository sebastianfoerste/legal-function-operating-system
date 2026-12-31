import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from legal_function_os.capacity_simulator import (
    build_capacity_simulation,
    render_capacity_markdown,
)
from tests.test_outcome_control_tower import HALF, UP_TO, changed
from tests.test_policy import run_cli

ROOT = Path(__file__).resolve().parents[1]
QUEUES = "queue_capacity_points"
AT_MOST = "must be a number of at most 1,000,000,000"
SECOND = "scenario 2 (protected_focus_model): "
# Where a wrong value stands in the scenario file, and what is said of it.
WRONG = (
    ("1", 5, "scenario 2 must be a JSON object"),
    ("1", None, "scenario 2 must be a JSON object"),
    ("0", {}, "scenario 1: name must be text"),
    ("0", {"name": "bare"}, "scenario 1 (bare): queue_capacity_points must name at least one queue"),
    ("0.name", None, "scenario 1: name must be text"),
    ("0.name", ["current"], "scenario 1: name must be text"),
    ("0.name", 2027, "scenario 1: name must be text"),
    ("0.name", "a\ud800", f"scenario 1 (a\\ud800): name {HALF}"),
    ("1.label", None, f"{SECOND}label must be text"),
    ("1.label", "\udfff", f"{SECOND}label {HALF}"),
    (f"1.{QUEUES}", ["Commercial"], f"{SECOND}{QUEUES} must be a JSON object"),
    (f"1.{QUEUES}", None, f"{SECOND}{QUEUES} must be a JSON object"),
    (f"1.{QUEUES}", {}, f"{SECOND}{QUEUES} must name at least one queue"),
    (f"1.{QUEUES}", {"Q\ud800": 3}, f"{SECOND}{QUEUES}.Q\\ud800 {HALF}"),
    (f"1.{QUEUES}.Privacy", -1, f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", None, f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", [8], f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", True, f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", "eight", f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", float("nan"), f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", float("inf"), f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", 10**9 + 1, f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    (f"1.{QUEUES}.Privacy", 10**400, f"{SECOND}{QUEUES}.Privacy {UP_TO}"),
    ("1.gc_approval_slots", None, f"{SECOND}gc_approval_slots {AT_MOST}"),
    ("1.gc_approval_slots", False, f"{SECOND}gc_approval_slots {AT_MOST}"),
    ("1.gc_approval_slots", {}, f"{SECOND}gc_approval_slots {AT_MOST}"),
    ("1.gc_approval_slots", 10**9 + 1, f"{SECOND}gc_approval_slots {AT_MOST}"),
    ("1.external_counsel_slots", float("inf"), f"{SECOND}external_counsel_slots {AT_MOST}"),
    ("1.external_counsel_slots", float("-inf"), f"{SECOND}external_counsel_slots {AT_MOST}"),
    ("1.external_counsel_slots", float("nan"), f"{SECOND}external_counsel_slots {AT_MOST}"),
    ("1.external_counsel_slots", "many", f"{SECOND}external_counsel_slots {AT_MOST}"),
)


class CapacitySimulationTests(unittest.TestCase):
    def setUp(self):
        self.requests = json.loads(
            (ROOT / "src" / "legal_function_os" / "data" / "sample_requests.json").read_text(encoding="utf-8")
        )
        self.scenarios = json.loads(
            (ROOT / "src" / "legal_function_os" / "data" / "capacity_scenarios.json").read_text(encoding="utf-8")
        )

    def test_simulation_surfaces_and_reduces_constraints(self):
        simulation = build_capacity_simulation(self.requests, self.scenarios)

        current, protected = simulation["scenarios"]
        self.assertEqual(simulation["schema"], "legal-function-os.capacity-simulation.v1")
        self.assertEqual(current["status"], "CONSTRAINED")
        self.assertEqual(protected["status"], "WITHIN_ASSUMPTIONS")
        self.assertGreater(current["summary"]["backlog_points"], 0)
        self.assertEqual(protected["summary"]["backlog_points"], 0)
        self.assertGreater(current["summary"]["binding_constraints"], 0)
        self.assertEqual(protected["binding_constraints"], [])
        self.assertEqual(
            simulation["decision_brief"]["decision_status"],
            "HUMAN_REVIEW_REQUIRED",
        )
        self.assertEqual(
            simulation["decision_brief"]["scenarios_within_assumptions"],
            ["protected_focus_model"],
        )
        self.assertFalse(simulation["external_action_allowed"])

    def test_request_queue_is_deterministic_and_p1_first(self):
        first = build_capacity_simulation(self.requests, self.scenarios)
        second = build_capacity_simulation(self.requests, self.scenarios)

        self.assertEqual(first, second)
        self.assertEqual(
            first["scenarios"][0]["priority_review_queue"][0]["priority"],
            "P1_blocker",
        )

    def test_markdown_keeps_assumptions_and_review_gate_visible(self):
        markdown = render_capacity_markdown(
            build_capacity_simulation(self.requests, self.scenarios)
        )

        self.assertIn("illustrative management assumptions", markdown)
        self.assertIn("Binding constraints", markdown)
        self.assertIn("Minimum uplift", markdown)
        self.assertIn("Review gate", markdown)
        self.assertIn("No staffing change", markdown)

    def test_invalid_scenario_shape_fails_visibly(self):
        with self.assertRaisesRegex(ValueError, "JSON array of objects"):
            build_capacity_simulation(self.requests, {"scenario": "invalid"})

    def test_a_wrong_value_is_refused_with_its_scenario_and_field(self):
        for place, value, message in WRONG:
            with self.subTest(place=place, value=str(value)[:20]):
                with self.assertRaises(ValueError) as caught:
                    build_capacity_simulation(self.requests, changed(self.scenarios, place, value))
                self.assertEqual(str(caught.exception), message)
        # A name that would not read as itself is spelled out, and an empty one is none.
        for name, where in (("two\nlines", 'scenario 2 ("two\\nlines"): '), ("", "scenario 2: ")):
            scenarios = changed(changed(self.scenarios, "1.name", name), "1.label", 5)
            with self.assertRaises(ValueError) as caught:
                build_capacity_simulation(self.requests, scenarios)
            self.assertEqual(str(caught.exception), f"{where}label must be text")
        # So is the name of a queue: the message stays on one line and holds no terminal escape.
        for queue, points, words in (
            ("Q\nerror: x\x1b[31m", -1, f'"Q\\nerror: x\\u001b[31m" {UP_TO}'),
            ("Q\nerror: x\ud800", 3, f'"Q\\nerror: x\\\\ud800" {HALF}'),
        ):
            with self.assertRaises(ValueError) as caught:
                build_capacity_simulation(self.requests, changed(self.scenarios, f"1.{QUEUES}", {queue: points}))
            self.assertEqual(str(caught.exception), f"{SECOND}{QUEUES}.{words}")

    def test_what_was_read_before_still_is(self):
        def built(place, value):
            return build_capacity_simulation(self.requests, changed(self.scenarios, place, value))

        for place, values in (
            (f"0.{QUEUES}.Commercial", (8, "8", " 8 ", 8.0, 8.7, "0_8")),
            (f"0.{QUEUES}.Commercial", (0, "0", -0.0, -0.5)),
            (f"0.{QUEUES}.Commercial", (10**9, float(10**9), "1000000000")),
            ("0.gc_approval_slots", (3, "3", 3.9)),
            ("0.gc_approval_slots", (0, -1, "-2", -0.5, -(10**9) - 1, -(10**400))),
            ("0.gc_approval_slots", (10**9, "1000000000")),
            ("0.x_note", (None, "\ud800", [float("inf")])),
        ):
            plain, *others = (built(place, value) for value in values)
            for value, other in zip(values[1:], others, strict=True):
                with self.subTest(place=place, value=str(value)[:20]):
                    self.assertEqual(other, plain)
        # A label that is missing is the name, and slots that are missing are none.
        short = {"name": "short", QUEUES: {"Privacy": 3}}
        full = {**short, "label": "short", "gc_approval_slots": 0, "external_counsel_slots": 0}
        self.assertEqual(
            build_capacity_simulation(self.requests, [short, short]),
            build_capacity_simulation(self.requests, [full, full]),
        )

    def test_every_command_refuses_a_wrong_value_before_it_prints_or_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, file = Path(tmp) / "out", Path(tmp) / "scenarios.json"

            def refused(message):
                for argv, lead in (
                    (["capacity", "--scenarios", str(file), "--out", str(out)], "error: invalid"),
                    (["capacity", "--scenarios", str(file)], "error: invalid"),
                    (["--capacity-scenarios", str(file), "--capacity-output", str(out), "--out", str(out)], "Invalid"),
                ):
                    with self.subTest(argv=argv[0], message=message):
                        code, stdout, stderr = run_cli(argv)
                        self.assertEqual((code, stdout, out.exists()), (2, "", False))
                        self.assertEqual(stderr, f"{lead} capacity simulation input: {message}\n")

            for place, value, message in WRONG:
                file.write_text(json.dumps(changed(self.scenarios, place, value)), encoding="utf-8")
                refused(message)
            file.write_text(json.dumps(self.scenarios[:1]), encoding="utf-8")
            refused("capacity simulation requires at least two scenarios")
            # What nobody thought of does not end in a traceback either.
            for error in (AttributeError, OverflowError, ZeroDivisionError, IndexError, TypeError, RecursionError):
                with mock.patch("legal_function_os.cli.build_capacity_simulation", side_effect=error("words")):
                    refused("words")

    def test_each_capacity_option_needs_the_other(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            capacity = "--capacity-scenarios and --capacity-output"
            outcome = "--events-input, --outcome-config, and --outcome-output"
            for option, named in (
                *((option, capacity) for option in capacity.split(" and ")),
                *((option, outcome) for option in outcome.replace(" and", "").split(", ")),
                (f"--events-input={tmp}", outcome),  # two of the three, with the next one
            ):
                given = [option, "--outcome-config", tmp] if "=" in option else [option, tmp]
                code, stdout, stderr = run_cli(["--out", str(out), *given])
                self.assertEqual((code, stdout, out.exists()), (2, "", False))
                self.assertEqual(stderr, f"{named} must be supplied together.\n")


if __name__ == "__main__":
    unittest.main()
