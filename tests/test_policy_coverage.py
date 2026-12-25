"""`validate --coverage`: which outcomes of the rules a policy can reach."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from legal_function_os.policy import default_policy, parse_policy, policy_digest
from legal_function_os.policy_coverage import (
    build_policy_coverage,
    decision_inputs,
    render_coverage_markdown,
)
from legal_function_os.rules import NAMED_TYPES, decide
from tests.test_policy import run_cli

ROOT = Path(__file__).resolve().parents[1]
RAW = default_policy().to_dict()


def _without(*types: str) -> dict[str, Any]:
    """The default policy with these routes removed."""

    raw = copy.deepcopy(RAW)
    for name in types:
        del raw["routing"]["by_type"][name]
    return raw


def _not_reached(raw: dict[str, Any]) -> list[tuple[str, str]]:
    coverage = build_policy_coverage(parse_policy(raw))
    return [(o["group"], o["outcome"]) for o in coverage["outcomes"] if not o["reached"]]


class PolicyCoverageTests(unittest.TestCase):
    def test_the_default_policy_reaches_every_outcome(self) -> None:
        coverage = build_policy_coverage(default_policy())
        # 5 bands, 4 flags, 4 urgencies, 10 request types and one that is not listed.
        self.assertEqual(coverage["combinations"], 5 * 2**4 * 4 * 11)
        self.assertEqual((coverage["not_reached_count"], _not_reached(RAW)), (0, []))
        self.assertEqual(coverage["outcome_count"], len(coverage["outcomes"]))
        by_group: dict[str, list[str]] = {}
        for item in coverage["outcomes"]:
            self.assertIsNone(item["reason"])
            by_group.setdefault(item["group"], []).append(item["outcome"])
        self.assertEqual(by_group["queue"], default_policy().queues())
        self.assertEqual(
            by_group["approval_tier"], ["Reviewer", "Legal Ops Lead", "General Counsel", "Board note"]
        )
        self.assertEqual(
            by_group["external_counsel"],
            [
                "External: litigation counsel",
                "External: corporate counsel",
                "External: cross-border AI/privacy specialist",
            ],
        )
        self.assertEqual(len(by_group["escalation"]), 4)
        self.assertIn("Every queue, approval tier, referral and escalation is reached.", render_coverage_markdown(coverage))

    def test_every_outcome_a_decision_can_have_is_in_the_catalogue(self) -> None:
        listed = {
            (item["group"], item["outcome"])
            for item in build_policy_coverage(default_policy())["outcomes"]
        }
        for request in decision_inputs(default_policy()):
            decision = decide(request)
            self.assertIn(("queue", decision.queue), listed)
            for tier in decision.approval_chain:
                self.assertIn(("approval_tier", tier), listed)
            if decision.external_counsel != "in-house":
                self.assertIn(("external_counsel", decision.external_counsel), listed)
            for escalation in decision.escalations:
                self.assertIn(("escalation", escalation), listed)

    def test_without_the_dispute_route_the_litigation_outcomes_drop_out(self) -> None:
        raw = _without("dispute")
        self.assertEqual(
            _not_reached(raw),
            [
                ("external_counsel", "External: litigation counsel"),
                ("escalation", "Active dispute: notify General Counsel."),
            ],
        )
        coverage = build_policy_coverage(parse_policy(raw))
        self.assertEqual(coverage["policy_digest"], policy_digest(parse_policy(raw)))
        [litigation] = [o for o in coverage["outcomes"] if o["outcome"].endswith("litigation counsel")]
        self.assertIn('It needs a request of type "dispute"', litigation["reason"])
        self.assertIn('the queue "General"', litigation["reason"])
        # The reason says that the rules still give it, and they do.
        decision = decide(
            {"type": "dispute", "value_band": ">1m"}, parse_policy(raw)
        )
        self.assertEqual(decision.external_counsel, "External: litigation counsel")
        self.assertEqual(decision.queue, "General")
        self.assertIn("needs manual triage", " ".join(decision.rationale))

    def test_an_outcome_of_two_types_needs_both_to_be_missing(self) -> None:
        self.assertEqual(_not_reached(_without("corporate")), [])
        coverage = build_policy_coverage(parse_policy(_without("corporate", "fundraising")))
        [corporate] = [o for o in coverage["outcomes"] if not o["reached"]]
        self.assertEqual(corporate["outcome"], "External: corporate counsel")
        self.assertIn('of type "corporate" or "fundraising"', corporate["reason"])
        self.assertEqual(len(_not_reached(_without(*NAMED_TYPES))), 4)

    def test_the_report_in_the_docs_is_the_one_the_command_prints(self) -> None:
        docs = (ROOT / "docs" / "CUSTOMIZE.md").read_text(encoding="utf-8")
        printed = render_coverage_markdown(build_policy_coverage(parse_policy(_without("dispute"))))
        excerpt = printed[printed.index("## Not reached") : printed.index("\n## All outcomes")]
        self.assertIn(f"```text\n{excerpt}```\n", docs)
        combinations = build_policy_coverage(default_policy())["combinations"]
        self.assertIn(f"({combinations:,} for the default one)", docs)

    def test_a_policy_text_that_reads_like_markdown_stays_on_its_line(self) -> None:
        raw = _without("dispute")
        raw["name"] = "A\n# B"
        raw["routing"]["unknown_type"] = "In|box\n- x"
        markdown = render_coverage_markdown(build_policy_coverage(parse_policy(raw)))
        self.assertIn('_Policy: "A\\n# B"_', markdown)
        self.assertIn('| Queue | "In\\|box\\n- x" | yes |', markdown)
        self.assertIn("## Not reached: 2 of ", markdown)
        self.assertEqual(sum(line.startswith("- ") for line in markdown.splitlines()), 2)

    def test_the_markdown_spells_out_what_a_reader_cannot_see(self) -> None:
        # "Litigation" with a space behind it is another queue than "Litigation".
        raw = _without("dispute")
        raw["routing"]["by_type"]["dpa"] = "Privacy "
        raw["routing"]["unknown_type"] = 'The "new" queue\u200b'
        raw["escalation"]["board_awareness_from"]["message"] = "Tell  the board."
        coverage = build_policy_coverage(parse_policy(raw))
        markdown = render_coverage_markdown(coverage)
        self.assertIn('| Queue | "Privacy\\u0020" | yes |', markdown)
        self.assertIn("| Queue | Privacy | yes |", markdown)
        self.assertIn('| Queue | "The \\\\"new\\\\" queue\\u200b" | yes |', markdown)
        self.assertIn('| Escalation | "Tell\\u0020\\u0020the board." | yes |', markdown)
        self.assertEqual(
            markdown.count(
                'goes to the queue "The \\\\"new\\\\" queue\\u200b" for unknown types, unless'
            ),
            2,
        )
        self.assertNotIn("\u200b", markdown)
        # The JSON keeps the texts exactly.
        self.assertIn("Privacy ", [item["outcome"] for item in coverage["outcomes"]])
        [litigation] = [o for o in coverage["outcomes"] if o["outcome"].endswith("litigation counsel")]
        self.assertIn('the queue "The "new" queue\u200b" for unknown types', litigation["reason"])

    def test_what_a_renderer_takes_for_markup_is_escaped(self) -> None:
        raw = _without("dispute")
        raw["name"] = "*Draft*"
        raw["routing"]["by_type"]["dpa"] = "__init__"
        raw["routing"]["unknown_type"] = "<noch offen>|`x`"
        coverage = build_policy_coverage(parse_policy(raw))
        markdown = render_coverage_markdown(coverage)
        self.assertIn("\n_Policy: \\*Draft\\*_\n", markdown)
        self.assertIn("\n| Queue | \\_\\_init\\_\\_ | yes |\n", markdown)
        self.assertIn("\n| Queue | \\<noch offen>\\|\\`x\\` | yes |\n", markdown)
        self.assertEqual(markdown.count('to the queue "\\<noch offen>|\\`x\\`" for unknown types'), 2)
        self.assertIn("<noch offen>|`x`", [item["outcome"] for item in coverage["outcomes"]])
        coverage["outcomes"][0].update(outcome="[a](b)", reached=False, reason="No combination.")
        self.assertIn('\n- Queue "\\[a\\](b)": No combination.\n', render_coverage_markdown(coverage))
        self.assertNotIn("\\", render_coverage_markdown(build_policy_coverage(default_policy())))

    def test_an_outcome_that_is_not_reached_is_spelled_out(self) -> None:
        # Today a request reaches every outcome the policy names itself, so the report is
        # changed here to one where it does not.
        coverage = build_policy_coverage(parse_policy(RAW))
        coverage["outcomes"][0].update(
            outcome="Commercial ",
            reached=False,
            reason="No combination of request details gives it under this policy.",
        )
        self.assertIn(
            '- Queue "Commercial\\u0020": No combination of request details',
            render_coverage_markdown(coverage),
        )


class ValidateCoverageCommand(unittest.TestCase):
    def _policy(self, folder: str, raw: dict[str, Any]) -> str:
        path = Path(folder) / "policy.json"
        path.write_text(json.dumps(raw), encoding="utf-8")
        return str(path)

    def test_a_policy_is_checked_without_requests(self) -> None:
        # The bundled requests use the default bands, so they do not fit every policy.
        raw = _without("dispute")
        with tempfile.TemporaryDirectory() as tmp:
            path = self._policy(tmp, raw)
            code, stdout, stderr = run_cli(["validate", "--policy", path, "--coverage"])
            self.assertEqual(code, 0)
            self.assertIn("no --input given, so only the policy is checked", stderr)
            self.assertTrue(stdout.startswith("# Policy coverage\n"))
            self.assertIn('- External counsel "External: litigation counsel": ', stdout)
            code, stdout, _ = run_cli(["validate", "--policy", path, "--coverage", "--format", "json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout), build_policy_coverage(parse_policy(raw)))

    def test_with_requests_both_checks_are_reported(self) -> None:
        sample = str(ROOT / "src/legal_function_os/data/sample_requests.json")
        code, stdout, _ = run_cli(["validate", "--input", sample, "--coverage"])
        self.assertEqual(code, 0)
        self.assertIn("valid (0 errors", stdout)
        self.assertIn("\n\n# Policy coverage\n", stdout)
        code, stdout, _ = run_cli(["validate", "--input", sample, "--coverage", "--format", "json"])
        payload = json.loads(stdout)
        self.assertEqual(payload["schema"], "legal-function-os.validation-report.v1")
        self.assertTrue(payload["valid"])
        self.assertEqual(payload["coverage"], build_policy_coverage(default_policy()))
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "requests.json"
            broken.write_text('[{"id": "R-1"}]', encoding="utf-8")
            code, stdout, _ = run_cli(["validate", "--input", str(broken), "--coverage"])
        self.assertEqual(code, 2)
        self.assertIn("# Policy coverage", stdout)

    def test_without_the_flag_nothing_changes(self) -> None:
        code, stdout, _ = run_cli(["validate", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertNotIn("coverage", json.loads(stdout))


if __name__ == "__main__":
    unittest.main()
