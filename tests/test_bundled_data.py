"""The demo must run from an installed wheel, with no repository checkout."""

from __future__ import annotations

import contextlib
import io
import json
import unittest

from legal_function_os.bundled import bundled_path
from legal_function_os.cli import main as cli_main
from legal_function_os.raas_cli import main as raas_main

BUNDLED = (
    "sample_requests.json",
    "capacity_scenarios.json",
    "outcome_config.json",
    "service_events.json",
    "service_events_v2.json",
    "raas_deal.json",
    "dpa_documents.json",
    "default_policy.json",
    "intake_questions.json",
    "agent_registry.json",
    "agent_actions.json",
)


class BundledDataTest(unittest.TestCase):
    def test_every_bundled_file_resolves_and_parses(self) -> None:
        for name in BUNDLED:
            with self.subTest(name=name):
                path = bundled_path(name)
                self.assertTrue(path.is_file())
                json.loads(path.read_text(encoding="utf-8"))

    def test_bundled_message_export_is_json_lines(self) -> None:
        path = bundled_path("sample_messages.jsonl")
        lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(len(lines), 6)
        for line in lines:
            with self.subTest(line=line[:40]):
                self.assertIsInstance(json.loads(line), dict)

    def test_missing_bundled_file_is_reported(self) -> None:
        with self.assertRaises(FileNotFoundError):
            bundled_path("not_a_real_fixture.json")

    def test_both_entry_points_run_without_an_input_path(self) -> None:
        self.assertEqual(cli_main(["--quiet"]), 0)
        self.assertEqual(raas_main(["--quiet"]), 0)

    def test_message_drafts_run_without_an_input_path(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli_main(["message-drafts"]), 0)

    def test_the_other_file_commands_run_without_an_input_path(self) -> None:
        for argv in (["request-import"], ["audit-trail", "export"], ["agents", "show"], ["agents", "log"]):
            with self.subTest(argv=argv), contextlib.redirect_stdout(io.StringIO()):
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(cli_main(argv), 0)


if __name__ == "__main__":
    unittest.main()
