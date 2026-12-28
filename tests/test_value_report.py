"""Service outcomes in the board pack: what is not known is said to be unknown, never 0."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from legal_function_os.agent_registry import build_action_log, load_actions, load_registry
from legal_function_os.audit_trail import render_log
from legal_function_os.board_pack import build_board_pack, render_markdown
from legal_function_os.bundled import bundled_path
from legal_function_os.cli import main as cli_main
from legal_function_os.outcome_control_tower import build_outcome_control_tower
from legal_function_os.value_report import build_value_report, render_value_lines

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "board-pack-with-outcomes"


def data(name: str) -> Any:
    return json.loads(bundled_path(name).read_text(encoding="utf-8"))


REQUESTS = data("sample_requests.json")
LEDGER = data("service_events.json")
LEDGER_V2 = data("service_events_v2.json")
CONFIG = data("outcome_config.json")
TOWER = build_outcome_control_tower(REQUESTS, LEDGER, CONFIG)
EVENTS = ["--events", str(bundled_path("service_events.json")), "--config", str(bundled_path("outcome_config.json"))]


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(argv)
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, out.getvalue(), err.getvalue()


def text_of(report: dict[str, Any]) -> str:
    return "\n".join(render_value_lines(report))


class FromTheLedger(unittest.TestCase):
    def test_the_figures_are_the_ones_of_the_control_tower(self) -> None:
        for ledger in (LEDGER, LEDGER_V2):
            with self.subTest(schema=ledger["schema"]):
                report = build_value_report(REQUESTS, tower=build_outcome_control_tower(REQUESTS, ledger, CONFIG))
                summary = build_outcome_control_tower(REQUESTS, ledger, CONFIG)["executive_summary"]
                self.assertEqual(report["throughput"]["completed"], summary["completed_requests"])
                self.assertEqual(report["throughput"]["rate"], summary["throughput_rate"])
                self.assertEqual(report["response_sla"]["attainment"], summary["response_sla_attainment"])
                self.assertEqual(report["resolution_sla"]["attainment"], summary["resolution_sla_attainment"])

    def test_a_ledger_that_cannot_record_a_closing_leaves_it_unknown(self) -> None:
        first = build_value_report(REQUESTS, tower=TOWER)
        self.assertIsNone(first["throughput"]["closed_without_completion"])
        self.assertNotIn("closed without completion", text_of(first))
        second = build_value_report(REQUESTS, tower=build_outcome_control_tower(REQUESTS, LEDGER_V2, CONFIG))
        self.assertEqual(second["throughput"]["closed_without_completion"], 3)

    def test_a_rate_over_nothing_measured_has_no_value(self) -> None:
        ledger = {**LEDGER, "events": [e for e in LEDGER["events"] if e["event_type"] == "submitted"]}
        report = build_value_report(REQUESTS, tower=build_outcome_control_tower(REQUESTS, ledger, CONFIG))
        for key in ("response_sla", "resolution_sla"):
            self.assertEqual(report[key], {"met": 0, "measured": 0, "not_measured": 8, "attainment": None})
        self.assertIn("- Response SLA attainment: no request measured; **8** not measured", text_of(report))
        # Nothing completed is measured, and a real zero.
        self.assertEqual(report["throughput"]["rate"], 0.0)

    def test_no_monetary_figure_is_copied(self) -> None:
        report = build_value_report(REQUESTS, tower=TOWER)
        for word in ("eur", "cost", "rate_eur", "avoidance"):
            self.assertNotIn(word, (json.dumps(report) + text_of(report)).lower())


class AiAssisted(unittest.TestCase):
    def share(self, assisted: set[str]) -> dict[str, Any]:
        return build_value_report(REQUESTS, assisted=assisted)

    def test_a_request_without_a_record_is_unknown_and_not_zero(self) -> None:
        report = self.share({"REQ-1002", "REQ-1003"})
        self.assertEqual(
            report["ai_assisted"],
            {"requests": 8, "recorded": 2, "not_known": 6, "share": None, "share_at_least": 0.25},
        )
        self.assertIn("at least **25.0%**", text_of(report))
        self.assertIn("the other **6** are unknown, not zero", text_of(report))

    def test_the_lower_bound_is_never_above_what_is_known(self) -> None:
        for recorded, total, shown in ((1999, 2000, "99.9"), (2, 3, "66.6"), (999, 1000, "99.9"), (1, 7, "14.2")):
            requests = [{"id": str(number)} for number in range(total)]
            report = build_value_report(requests, assisted={str(number) for number in range(recorded)})
            with self.subTest(recorded=recorded, total=total):
                self.assertEqual(report["ai_assisted"]["share_at_least"], round(float(shown) / 100, 3))
                self.assertLessEqual(report["ai_assisted"]["share_at_least"], recorded / total)
                self.assertIn(f"at least **{shown}%** ({recorded} of {total} requests", text_of(report))
        # A bound that needs no rounding prints as it is and not a step lower.
        requests = [{"id": str(number)} for number in range(1000)]
        for recorded in range(1, 1000):
            part = build_value_report(requests, assisted={str(number) for number in range(recorded)})
            self.assertIn(f"at least **{recorded // 10}.{recorded % 10}%**", text_of(part))

    def test_no_record_at_all_gives_no_share(self) -> None:
        report = self.share(set())
        self.assertEqual((report["ai_assisted"]["share"], report["ai_assisted"]["share_at_least"]), (None, None))
        self.assertIn("AI-assisted share: not known (0 of 8", text_of(report))
        self.assertNotIn("0.0%", text_of(report))

    def test_a_share_is_given_once_every_request_has_a_record(self) -> None:
        report = self.share({request["id"] for request in REQUESTS})
        self.assertEqual((report["ai_assisted"]["share"], report["ai_assisted"]["not_known"]), (1.0, 0))
        self.assertIn("**100.0%**", text_of(report))

    def test_what_has_no_source_is_named_as_not_measured(self) -> None:
        text = text_of(self.share({"REQ-1002"}))
        self.assertEqual(text.count("not measured, no service-event ledger was given"), 3)
        text = text_of(build_value_report(REQUESTS, tower=TOWER))
        self.assertIn("AI-assisted share: not known, no log of agent actions was given", text)


class BoardPack(unittest.TestCase):
    def test_a_pack_without_sources_says_nothing_of_them(self) -> None:
        pack = build_board_pack(REQUESTS)
        self.assertIsNone(pack.to_dict()["value_report"])
        self.assertNotIn("Service outcomes", render_markdown(pack))

    def test_the_report_changes_nothing_else_in_the_pack(self) -> None:
        plain = build_board_pack(REQUESTS).to_dict()
        report = build_value_report(REQUESTS, tower=TOWER)
        self.assertEqual({**build_board_pack(REQUESTS, value_report=report).to_dict(), "value_report": None}, plain)

    def test_the_committed_example_is_what_the_command_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = str(ROOT / "examples" / "agent-actions.jsonl")
            code, _, stderr = run_cli(
                ["board-pack", "--period", "Q2 2026 (synthetic)", *EVENTS, "--agent-log", log, "--out", tmp]
            )
            self.assertEqual(code, 0, stderr)
            for name in ("board-pack.md", "board-pack.json"):
                self.assertEqual((Path(tmp) / name).read_bytes(), (EXAMPLE / name).read_bytes(), name)

    def test_events_and_config_belong_together(self) -> None:
        for argv in (EVENTS[:2], EVENTS[2:]):
            code, stdout, stderr = run_cli(["board-pack", *argv])
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn("--events and --config must be given together", stderr)

    def test_sources_that_cannot_be_used_write_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out, log, ledger = Path(tmp) / "out", Path(tmp) / "log.jsonl", Path(tmp) / "events.json"
            lines = render_log(build_action_log(load_registry(), load_actions(), REQUESTS)).splitlines(True)
            log.write_text("".join(lines[:3] + lines[4:]), encoding="utf-8")
            ledger.write_text("{}", encoding="utf-8")
            for argv, message in (
                (["--agent-log", str(log)], "a record was removed, added or moved"),
                (["--agent-log", str(Path(tmp) / "none")], "cannot read agent action log"),
                (["--events", str(ledger), "--config", EVENTS[3]], "invalid outcome control tower input"),
            ):
                with self.subTest(argv=argv[0]):
                    code, stdout, stderr = run_cli(["board-pack", *argv, "--out", str(out)])
                    self.assertEqual((code, stdout, out.exists()), (2, "", False))
                    self.assertIn(message, stderr)


if __name__ == "__main__":
    unittest.main()
