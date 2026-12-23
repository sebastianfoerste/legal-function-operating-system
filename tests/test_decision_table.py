"""`policy show`: the rules a policy applies, as a table that can be signed off."""

from __future__ import annotations

import copy
import json
import re
import tempfile
import unittest
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from legal_function_os.approval_matrix import build_approval_matrix
from legal_function_os.canonical import canonical_digest
from legal_function_os.decision_table import build_decision_table, render_decision_table_markdown
from legal_function_os.policy import default_policy, parse_policy, policy_digest
from legal_function_os.rules import RULES_VERSION, decide
from tests.test_policy import run_cli

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
VECTOR = json.loads(
    (ROOT / "contracts" / "digest-test-vector.v1.json").read_text(encoding="utf-8")
)
# Every threshold starts at a band of its own, so a mix-up of two of them shows.
POLICY = parse_policy(VECTOR["policy"])


def _texts(value: Any) -> Iterator[str]:
    """Every key and value a policy document sets, as text; the names of its fields left out."""

    if isinstance(value, dict):
        for inner in value.values():
            yield from _texts(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _texts(inner)
    else:
        yield str(value)


def _section(markdown: str, heading: str) -> str:
    return markdown.split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]


class DecisionTableTests(unittest.TestCase):
    def setUp(self) -> None:
        self.table = build_decision_table(POLICY)
        self.markdown = render_decision_table_markdown(self.table)

    def test_every_value_of_the_policy_is_printed(self) -> None:
        # Whoever signs the table off has read everything the digest covers.
        document = POLICY.to_dict()
        for text in (*_texts({**document, "schema": ""}), *document["routing"]["by_type"]):
            with self.subTest(text):
                self.assertIn(text, self.markdown)

    def test_it_names_the_policy_its_digest_and_the_rules_version(self) -> None:
        self.assertEqual(self.table["schema"], "legal-function-os.decision-table.v1")
        self.assertEqual(self.table["policy"], POLICY.name)
        self.assertEqual(self.table["policy_digest"], policy_digest(POLICY))
        self.assertEqual(self.table["rules_version"], RULES_VERSION)
        self.assertIn(f"_Policy digest: `{policy_digest(POLICY)}`_", self.markdown)
        # The digest can be computed again from the output alone.
        self.assertEqual(
            canonical_digest(self.table["policy_document"]), self.table["policy_digest"]
        )

    def test_the_approval_rows_are_what_the_rules_do(self) -> None:
        rows = {row["approver"]: row for row in self.table["approval"]}
        self.assertEqual(list(rows), ["Reviewer", "Legal Ops Lead", "General Counsel", "Board note"])
        for approver, threshold in (
            ("Legal Ops Lead", POLICY.legal_ops_lead_from),
            ("General Counsel", POLICY.general_counsel_from),
            ("Board note", POLICY.board_note_from),
        ):
            self.assertIn(f'"{threshold}"', rows[approver]["signs_off"])
            index = POLICY.value_bands.index(threshold)
            for band, signs in ((threshold, True), (POLICY.value_bands[index - 1], False)):
                chain = decide({"type": "dpa", "value_band": band}, POLICY).approval_chain
                self.assertEqual(approver in chain, signs, (approver, band))
        self.assertIn("HIGH risk", rows["General Counsel"]["signs_off"])
        self.assertEqual(
            [row["next"] for row in rows.values()],
            ["Legal Ops Lead", "General Counsel", "Board note", None],
        )

    def test_the_approval_matrix_uses_the_same_ladder(self) -> None:
        ladder = build_approval_matrix([], POLICY)["approval_ladder"]
        self.assertEqual(
            [(step["adds"], step["when"]) for step in ladder],
            [(row["approver"], row["signs_off"]) for row in self.table["approval"]],
        )

    def test_each_risk_row_gives_the_risk_and_the_reason_it_names(self) -> None:
        cases = {
            "Personal data transferred outside the EEA": {"personal_data": True, "non_eea_transfer": True},
            f'Value band "{POLICY.high_risk_from.value_band}" or above': {
                "value_band": POLICY.high_risk_from.value_band
            },
            "Uncapped liability": {"uncapped_liability": True},
            f'A dispute at value band "{POLICY.dispute_high_risk_from.value_band}" or above': {
                "type": "dispute",
                "value_band": POLICY.dispute_high_risk_from.value_band,
            },
            f'Value band "{POLICY.medium_risk_from.value_band}" or above': {
                "value_band": POLICY.medium_risk_from.value_band
            },
            "Personal data processed": {"personal_data": True},
            "Request type corporate": {"type": "corporate"},
            "Request type ai_governance": {"type": "ai_governance"},
            "Otherwise": {},
        }
        self.assertEqual([row["when"] for row in self.table["risk"]], list(cases))
        for row in self.table["risk"]:
            with self.subTest(row["when"]):
                decision = decide(cases[row["when"]], POLICY)
                self.assertEqual(decision.risk, row["risk"])
                self.assertIn(row["reason"], decision.rationale)

    def test_the_priority_table_is_what_the_rules_give(self) -> None:
        for row in self.table["priority"]:
            for risk, request in (
                ("LOW", {}),
                ("MEDIUM", {"personal_data": True}),
                ("HIGH", {"uncapped_liability": True}),
            ):
                decision = decide({**request, "urgency": row["urgency"]}, POLICY)
                self.assertEqual(decision.risk, risk)
                self.assertEqual(row[risk], decision.priority)
        self.assertEqual(
            [row["urgency"] for row in self.table["priority"]],
            ["blocker", "high", "standard", "low"],
        )

    def test_routing_and_service_levels_are_what_a_request_gets(self) -> None:
        routing = {row["request"]: row["queue"] for row in self.table["routing"]}
        self.assertEqual(len(routing), len(POLICY.routing) + 2)
        for name in POLICY.routing:
            self.assertEqual(routing[name], decide({"type": name}, POLICY).queue)
        self.assertEqual(routing["A type that is not listed, or none"], decide({}, POLICY).queue)
        self.assertEqual(
            routing["Any request with a non-EEA transfer"],
            decide({"type": "dispute", "non_eea_transfer": True}, POLICY).queue,
        )
        levels = {row["priority"]: row for row in self.table["sla"]}
        self.assertEqual(list(levels), ["P1_blocker", "P2_high", "P3_standard", "P4_low"])
        for urgency in ("blocker", "high", "standard", "low"):
            decision = decide({"urgency": urgency}, POLICY)
            level = levels[decision.priority]
            self.assertEqual(level["response_hours"], decision.sla_response_hours)
            self.assertEqual(level["resolution_days"], decision.sla_resolution_days)

    def test_each_referral_and_escalation_row_is_what_the_rules_give(self) -> None:
        referrals = [
            {"type": "dispute", "value_band": POLICY.dispute_counsel_from},
            {"type": "corporate"},
            {"type": "ai_governance", "non_eea_transfer": True},
            {"type": "ai_governance"},
        ]
        rows = self.table["external_counsel"]
        self.assertEqual(
            [row["referral"] for row in rows],
            [decide(request, POLICY).external_counsel for request in referrals],
        )
        self.assertEqual(decide({"type": "fundraising"}, POLICY).external_counsel, rows[1]["referral"])
        self.assertIn(f'"{POLICY.dispute_counsel_from}"', rows[0]["when"])
        below = POLICY.value_bands[POLICY.value_bands.index(POLICY.dispute_counsel_from) - 1]
        self.assertEqual(
            decide({"type": "dispute", "value_band": below}, POLICY).external_counsel, "in-house"
        )
        escalations = [
            {"sla_breached": True},
            {"uncapped_liability": True, "urgency": "blocker"},
            {"value_band": POLICY.board_awareness_from.value_band},
            {"type": "dispute"},
        ]
        rows = self.table["escalations"]
        self.assertEqual(
            [[row["escalation"]] for row in rows],
            [decide(request, POLICY).escalations for request in escalations],
        )
        self.assertEqual(
            [row["board_attention"] for row in rows],
            ["no", "no", "yes", f'from value band "{POLICY.dispute_board_attention_from}"'],
        )
        awareness = POLICY.board_awareness_from
        self.assertEqual(
            [row["when"] for row in rows],
            [
                "The SLA was missed",
                "HIGH risk with urgency blocker",
                f'Value band "{awareness.value_band}" or above',
                "Every dispute",
            ],
        )
        below = POLICY.value_bands[POLICY.value_bands.index(awareness.value_band) - 1]
        self.assertEqual(decide({"value_band": below}, POLICY).escalations, [])
        # The awareness band is below the one for a dispute here and reaches both kinds.
        self.assertTrue(decide(escalations[2], POLICY).board_attention)
        self.assertFalse(decide(escalations[3], POLICY).board_attention)

    def test_the_rules_that_no_policy_sets_are_listed(self) -> None:
        section = _section(self.markdown, "Rules that stay in code")
        self.assertIn(f"rules version {RULES_VERSION}", section)
        self.assertEqual(section.count("\n- "), len(self.table["rules_in_code"]))
        for words in ("Reviewer", "HIGH risk", "non-EEA transfer", "manual triage", "lowest", '"standard"'):
            self.assertIn(words, section)
        # What the list says of a request that leaves a detail out.
        self.assertEqual(
            decide({"type": "dpa"}, POLICY).to_dict() | {"decision_digest": ""},
            decide({"type": "dpa", "value_band": POLICY.value_bands[0], "urgency": "standard"}, POLICY).to_dict()
            | {"decision_digest": ""},
        )
        self.assertIn("General Counsel", decide({"uncapped_liability": True}, POLICY).approval_chain)

    def test_it_records_no_sign_off_and_says_where_one_goes(self) -> None:
        self.assertIn("records no sign-off and approves nothing", self.markdown)
        self.assertIn('`"x_approved_by"`', self.markdown)
        # The note in the vector's policy file is not taken over: nothing checked it.
        self.assertNotIn("Kim Example", self.markdown + json.dumps(self.table))

    def test_text_of_a_policy_stays_in_its_cell(self) -> None:
        raw = copy.deepcopy(default_policy().to_dict())
        raw["name"] = "Line\n# one"
        raw["description"] = "Two\n\n## lines"
        raw["routing"]["by_type"]["a|b"] = "Queue | one\nmore"
        raw["risk"]["elevated_types"] = []
        markdown = render_decision_table_markdown(build_decision_table(parse_policy(raw)))
        self.assertIn("_Policy: Line # one_", markdown)
        self.assertIn("\nTwo ## lines\n", markdown)
        self.assertIn("| a\\|b | Queue \\| one more |", markdown)
        self.assertNotIn("Request type ", _section(markdown, "Risk"))
        for block in markdown.split("\n\n"):
            if block.startswith("|"):
                cells = {len(re.findall(r"(?<!\\)\|", line)) for line in block.splitlines()}
                self.assertEqual(len(cells), 1, block)


class PolicyShowCommand(unittest.TestCase):
    def test_the_default_policy_as_markdown_and_json(self) -> None:
        code, stdout, _ = run_cli(["policy", "show"])
        self.assertEqual(code, 0)
        self.assertEqual(stdout, (EXAMPLES / "decision-table.md").read_text(encoding="utf-8"))
        code, stdout, _ = run_cli(["policy", "show", "--format", "json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout), build_decision_table(default_policy()))

    def test_out_writes_both_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text(json.dumps(VECTOR["policy"]), encoding="utf-8")
            code, stdout, stderr = run_cli(
                ["policy", "show", "--policy", str(path), "--out", str(Path(tmp) / "out")]
            )
            self.assertEqual((code, stdout), (0, ""))
            self.assertIn("decision-table.md", stderr)
            table = json.loads((Path(tmp) / "out" / "decision-table.json").read_text(encoding="utf-8"))
            self.assertEqual(table["policy_digest"], VECTOR["policy_digest"])
            markdown = (Path(tmp) / "out" / "decision-table.md").read_text(encoding="utf-8")
            self.assertIn(VECTOR["policy_digest"], markdown)

    def test_a_policy_that_cannot_be_applied_is_not_shown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "policy.json"
            path.write_text("{}", encoding="utf-8")
            code, stdout, stderr = run_cli(["policy", "show", "--policy", str(path)])
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("The policy cannot be applied.", stderr)

    def test_the_command_needs_show(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            run_cli(["policy"])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
