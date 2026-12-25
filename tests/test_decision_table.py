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


def _printed(markdown: str, heading: str) -> list[dict[str, str]]:
    """The rows of the table under a heading, each cell under the name of its column."""

    lines = [line for line in _section(markdown, heading).splitlines() if line.startswith("| ")]
    cells = [line.removeprefix("| ").removesuffix(" |").split(" | ") for line in lines]
    return [dict(zip(cells[0], row, strict=True)) for row in cells[2:]]


def _below(band: str) -> str:
    return POLICY.value_bands[POLICY.value_bands.index(band) - 1]


# For each row on risk a request it applies to, and no row above it.
RISK_CASES: dict[str, dict[str, Any]] = {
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
        self.assertEqual([row["when"] for row in self.table["risk"]], list(RISK_CASES))
        for row in self.table["risk"]:
            with self.subTest(row["when"]):
                decision = decide(RISK_CASES[row["when"]], POLICY)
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

    def test_every_column_of_the_markdown_is_what_the_rules_give(self) -> None:
        # Read from the page itself: a swapped heading or column passes every test on the
        # rows, and the committed example is written again by the command that is tested.
        rows = _printed(self.markdown, "Approval matrix")
        chain = decide({"value_band": POLICY.value_bands[-1]}, POLICY).approval_chain
        self.assertEqual([row["Approver"] for row in rows], chain)
        self.assertEqual(
            [row["Then goes to"] for row in rows], [*chain[1:], "Nobody; the chain ends here"]
        )
        self.assertEqual(rows[0]["Signs off"], "Every request")
        self.assertEqual(decide({}, POLICY).approval_chain, chain[:1])
        for row in rows[1:]:
            [band] = re.findall(r'^Value band "([^"]+)" or above', row["Signs off"])
            for value, signs in ((band, True), (_below(band), False)):
                signed = decide({"value_band": value}, POLICY).approval_chain
                self.assertEqual(row["Approver"] in signed, signs, (row, value))
        self.assertEqual(
            [row["Approver"] for row in rows if row["Signs off"].endswith(", or HIGH risk")],
            decide({"uncapped_liability": True}, POLICY).approval_chain[1:],
        )

        rows = _printed(self.markdown, "Risk")
        self.assertEqual([row["When"] for row in rows], list(RISK_CASES))
        for row in rows:
            decision = decide(RISK_CASES[row["When"]], POLICY)
            self.assertEqual((row["Risk"], row["Reason given"]), (decision.risk, decision.rationale[0]))

        rows = _printed(self.markdown, "Priority by urgency and risk")
        self.assertEqual([row["Urgency"] for row in rows], ["blocker", "high", "standard", "low"])
        for row in rows:
            for signal in ({}, {"personal_data": True}, {"uncapped_liability": True}):
                decision = decide({**signal, "urgency": row["Urgency"]}, POLICY)
                self.assertEqual(row[f"{decision.risk} risk"], decision.priority, row)
                [level] = [
                    level
                    for level in _printed(self.markdown, "Service levels")
                    if level["Priority"] == decision.priority
                ]
                self.assertEqual(
                    level,
                    {
                        "Priority": decision.priority,
                        "Respond within, business hours": str(decision.sla_response_hours),
                        "Resolve within, business days": str(decision.sla_resolution_days),
                    },
                )

        for row in _printed(self.markdown, "Routing"):
            request = {
                "A type that is not listed, or none": {},
                "Any request with a non-EEA transfer": {"type": "dispute", "non_eea_transfer": True},
            }.get(row["Request type"], {"type": row["Request type"]})
            self.assertEqual(row["Queue"], decide(request, POLICY).queue, row)

        rows = _printed(self.markdown, "External counsel")
        for row, request in zip(
            rows,
            (
                {"type": "dispute", "value_band": POLICY.dispute_counsel_from},
                {"type": "corporate"},
                {"type": "ai_governance", "non_eea_transfer": True},
                {},
            ),
            strict=True,
        ):
            self.assertEqual(row["Referral"], decide(request, POLICY).external_counsel, row)
        self.assertEqual(
            [row["When"] for row in rows],
            [
                f'A dispute at value band "{POLICY.dispute_counsel_from}" or above',
                "Request type corporate or fundraising",
                "Request type ai_governance with a non-EEA transfer",
                "Otherwise",
            ],
        )

        rows = _printed(self.markdown, "Escalations")
        awareness, attention = POLICY.board_awareness_from, POLICY.dispute_board_attention_from
        for row, (when, request, board) in zip(
            rows,
            (
                ("The SLA was missed", {"sla_breached": True}, "no"),
                (
                    "HIGH risk with urgency blocker",
                    {"uncapped_liability": True, "urgency": "blocker"},
                    "no",
                ),
                (
                    f'Value band "{awareness.value_band}" or above',
                    {"value_band": awareness.value_band},
                    "yes",
                ),
                ("Every dispute", {"type": "dispute"}, f'from value band "{attention}"'),
            ),
            strict=True,
        ):
            decision = decide(request, POLICY)
            self.assertEqual((row["When"], row["Board attention"]), (when, board))
            self.assertEqual([row["Escalation"]], decision.escalations)
            self.assertEqual(decision.board_attention, board == "yes")

        bands = ", ".join(f'"{band}"' for band in POLICY.value_bands)
        self.assertIn(f"\nValue bands, lowest first: {bands}.\n", self.markdown)

    def test_every_sentence_on_the_rules_that_stay_in_code_is_true(self) -> None:
        def risk(**request: Any) -> str:
            return decide(request, POLICY).risk

        def queue(**request: Any) -> str:
            return decide(request, POLICY).queue

        self.assertEqual(
            _section(self.markdown, "Rules that stay in code").strip().split("\n\n", 1)[1].splitlines(),
            [
                "- Every approval chain starts with the Reviewer, and HIGH risk adds General Counsel "
                "whatever the value.",
                "- Personal data with a non-EEA transfer is HIGH risk, and so is uncapped liability. "
                "Personal data alone is at least MEDIUM risk.",
                "- The priority follows from urgency and risk, as the priority table shows.",
                "- A non-EEA transfer decides the queue whatever the request type.",
                "- The rules name four request types themselves: dispute, corporate, fundraising, "
                "ai_governance. Their referrals and the dispute escalation apply to a request that "
                "names the type, also when the routing table does not list it.",
                "- A missed SLA and a HIGH-risk blocker are escalated under every policy. The policy "
                "sets no wording for these two or for a dispute.",
                "- A request whose type is missing or not listed is flagged for manual triage.",
                "- A request without a value band counts as the lowest band, and one without an "
                'urgency as "standard".',
            ],
        )
        lowest = POLICY.value_bands[0]
        for request in ({}, {"value_band": POLICY.value_bands[-1]}, {"uncapped_liability": True}):
            self.assertEqual(decide(request, POLICY).approval_chain[0], "Reviewer")
        self.assertEqual(
            decide({"uncapped_liability": True, "value_band": lowest}, POLICY).approval_chain,
            ["Reviewer", "General Counsel"],
        )
        self.assertEqual(risk(personal_data=True, non_eea_transfer=True), "HIGH")
        self.assertEqual(risk(uncapped_liability=True), "HIGH")
        self.assertEqual((risk(personal_data=True), risk(), risk(non_eea_transfer=True)), ("MEDIUM", "LOW", "LOW"))
        for name in (*POLICY.routing, "not listed", None):
            self.assertEqual(queue(type=name, non_eea_transfer=True), POLICY.non_eea_transfer_queue)
        raw = copy.deepcopy(POLICY.to_dict())
        for name in ("dispute", "corporate", "fundraising", "ai_governance"):
            raw["routing"]["by_type"].pop(name, None)
        without = parse_policy(raw)
        for name in ("dispute", "corporate", "fundraising", "ai_governance"):
            request = {"type": name, "value_band": POLICY.value_bands[-1], "non_eea_transfer": True}
            decision = decide(request, without)
            self.assertNotEqual(decision.external_counsel, "in-house")
            self.assertEqual("Active dispute: notify General Counsel." in decision.escalations, name == "dispute")
            self.assertIn("needs manual triage", " ".join(decision.rationale))
        for policy in (POLICY, without, default_policy()):
            self.assertEqual(
                decide({"sla_breached": True, "uncapped_liability": True, "urgency": "blocker"}, policy).escalations,
                [
                    "SLA breached: escalate to Legal Ops Lead.",
                    "High-risk blocker: escalate to General Counsel immediately.",
                ],
            )
        for request, flagged in (({}, True), ({"type": "not listed"}, True), ({"type": "dpa"}, False)):
            said = " ".join(decide(request, POLICY).rationale)
            self.assertEqual("needs manual triage" in said, flagged, request)

    def test_what_a_renderer_takes_for_markup_is_escaped(self) -> None:
        # Each of these was lost on the rendered page, or opened a block that hid the tables.
        raw = copy.deepcopy(default_policy().to_dict())
        raw["routing"]["unknown_type"] = "<noch offen>"
        types = raw["routing"]["by_type"]
        types["__init__"], types["a\\|b"], types["ai_governance"] = "*star*", "`Q`", "R & D"
        raw["risk"]["elevated_types"] = ["__init__"]
        bands = ["0", "under 50,000", "50,000 to 250,000", "250,000 to <1m>", "over 1,000,000"]
        text = json.dumps(raw)
        for old, new in zip(default_policy().value_bands, bands, strict=True):
            text = text.replace(json.dumps(old), json.dumps(new))
        for description, printed in (
            ("``` draft", "\\`\\`\\` draft"),
            ("~~~", "\\~\\~\\~"),
            ("<!-- draft", "\\<!-- draft"),
            ("## Sign-off Approved by Kim.", "\\## Sign-off Approved by Kim."),
            ("1. Draft", "1\\. Draft"),
            (">1m needs a board note", "\\>1m needs a board note"),
        ):
            table = build_decision_table(parse_policy({**json.loads(text), "description": description}))
            markdown = render_decision_table_markdown(table)
            with self.subTest(description):
                self.assertIn(f"`_\n\n{printed}\n\nValue bands, lowest first: ", markdown)
                self.assertEqual(table["description"], description)
        for line in (
            'Value bands, lowest first: "0", "under 50,000", "50,000 to 250,000", '
            '"250,000 to <1m>", "over 1,000,000".',
            "| A type that is not listed, or none | \\<noch offen> |",
            "| \\_\\_init\\_\\_ | \\*star\\* |",
            "| a\\\\\\|b | \\`Q\\` |",
            "| ai_governance | R & D |",
            "| MEDIUM | Request type \\_\\_init\\_\\_ | Type '\\_\\_init\\_\\_' carries elevated "
            "baseline risk. |",
        ):
            with self.subTest(line):
                self.assertEqual(markdown.count(f"\n{line}\n"), 1)
        self.assertIn({"request": "a\\|b", "queue": "`Q`"}, table["routing"])
        # Nothing in the bundled policy looks like markup.
        self.assertNotIn("\\", render_decision_table_markdown(build_decision_table(default_policy())))

    def test_the_exception_to_the_keys_of_your_own(self) -> None:
        raw = copy.deepcopy(default_policy().to_dict())
        for inner in (raw, raw["routing"], raw["sla"], raw["risk"], raw["risk"]["high_from"]):
            inner["x_approved_by"] = inner["_note"] = "Kim Example, 2026-12-01"
        self.assertEqual(policy_digest(parse_policy(raw)), policy_digest(default_policy()))
        for key in ("x_approved_by", "_note"):
            changed = copy.deepcopy(raw)
            changed["routing"]["by_type"][key] = "Kim Example, 2026-12-01"
            policy = parse_policy(changed)
            self.assertNotEqual(policy_digest(policy), policy_digest(default_policy()))
            self.assertEqual(decide({"type": key}, policy).queue, "Kim Example, 2026-12-01")
        self.assertIn(
            "Keys that start with `x_` or `_` are not part of the digest, so the note does not "
            "change it. The exception is `routing.by_type`: every key there is a request type and "
            "part of the digest.",
            self.markdown,
        )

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
        self.assertIn('_Policy: "Line\\n# one"_', markdown)
        self.assertIn('\n"Two\\n\\n## lines"\n', markdown)
        self.assertIn('| a\\|b | "Queue \\| one\\nmore" |', markdown)
        self.assertNotIn("Request type ", _section(markdown, "Risk"))
        for block in markdown.split("\n\n"):
            if block.startswith("|"):
                cells = {len(re.findall(r"(?<!\\)\|", line)) for line in block.splitlines()}
                self.assertEqual(len(cells), 1, block)


def _places(value: Any, place: tuple[Any, ...] = ()) -> Iterator[tuple[Any, ...]]:
    """The place of every text in a policy document, and of every request type it routes."""

    if isinstance(value, dict):
        for key, inner in value.items():
            if place == ("routing", "by_type"):
                yield (*place, key, "the type")
            yield from _places(inner, (*place, key))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from _places(inner, (*place, index))
    elif isinstance(value, str) and place != ("schema",):
        yield place


def _with_text(document: dict[str, Any], place: tuple[Any, ...], hidden: str) -> tuple[str, dict[str, Any]]:
    """The policy with ``hidden`` behind the text at ``place``, and that text.

    A value band is a name that the thresholds repeat, so it changes everywhere.
    """

    if place[-1] == "the type":
        changed = copy.deepcopy(document)
        types = changed["routing"]["by_type"]
        changed["routing"]["by_type"] = {
            name + hidden if name == place[-2] else name: queue for name, queue in types.items()
        }
        return place[-2], changed
    text: Any = document
    for key in place:
        text = text[key]

    def write(value: Any, here: tuple[Any, ...] = ()) -> Any:
        if isinstance(value, dict):
            return {key: write(inner, (*here, key)) for key, inner in value.items()}
        if isinstance(value, list):
            return [write(inner, (*here, index)) for index, inner in enumerate(value)]
        same_band = text in document["value_bands"] and value == text
        return value + hidden if here == place or same_band else value

    return text, write(document)


class NamesAsTheRulesMatchThem(unittest.TestCase):
    """The Markdown never prints a name that the rules do not match (note of 2026-12-24)."""

    def show(self, raw: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        table = build_decision_table(parse_policy(raw))
        return render_decision_table_markdown(table), table

    def test_a_type_with_a_space_behind_it_is_not_printed_as_the_type(self) -> None:
        raw = copy.deepcopy(default_policy().to_dict())
        types = raw["routing"]["by_type"]
        types["dispute "] = types.pop("dispute")
        types["vendor  contract"], types["vendor\ncontract"] = "Q1", "Q2"
        raw["risk"]["elevated_types"][0] = "corporate "
        markdown, table = self.show(raw)
        for row in (
            '| "dispute\\u0020" | Litigation |',
            '| "vendor\\u0020\\u0020contract" | Q1 |',
            '| "vendor\\ncontract" | Q2 |',
            "| MEDIUM | Request type \"corporate\\u0020\" | Type 'corporate\\u0020' carries "
            "elevated baseline risk. |",
        ):
            self.assertEqual(markdown.count(f"\n{row}\n"), 1, row)
        self.assertNotIn("| dispute |", markdown)
        # The rules give a request of type "dispute" and "corporate" what the table says.
        policy = parse_policy(raw)
        self.assertEqual(decide({"type": "dispute"}, policy).queue, "General")
        self.assertEqual(decide({"type": "dispute "}, policy).queue, "Litigation")
        self.assertEqual(decide({"type": "corporate"}, policy).risk, "LOW")
        # The JSON keeps the names exactly.
        self.assertIn({"request": "dispute ", "queue": "Litigation"}, table["routing"])
        self.assertIn("Request type corporate ", [row["when"] for row in table["risk"]])

    def test_every_text_of_the_policy_is_spelled_out_where_it_is_printed(self) -> None:
        document = POLICY.to_dict()
        plain, _ = self.show(document)
        places = list(_places(document))
        self.assertGreater(len(places), 40)
        for place in places:
            for hidden, escape in ((" ", "\\u0020"), ("\u200b", "\\u200b"), ("\n", "\\n")):
                text, raw = _with_text(document, place, hidden)
                markdown, table = self.show(raw)
                with self.subTest(place, hidden=escape):
                    self.assertIn(f"{text}{escape}", markdown)
                    self.assertNotIn("\u200b", markdown)
                    # Each line that changed shows why; the table keeps its shape.
                    lines, before = markdown.splitlines(), plain.splitlines()
                    self.assertEqual(len(lines), len(before))
                    changed = [new for new, old in zip(lines, before, strict=True) if new != old]
                    changed = [line for line in changed if not line.startswith("_Policy digest: ")]
                    self.assertTrue(changed)
                    for line in changed:
                        self.assertIn(f"{text}{escape}", line)
                    self.assertEqual(table["policy_document"], raw)

    def test_a_blank_elevated_type_and_a_missing_one_are_told_apart(self) -> None:
        raw = copy.deepcopy(default_policy().to_dict())
        raw["risk"]["elevated_types"] = ["", " ", "  "]
        section = _section(self.show(raw)[0], "Risk")
        for label in ("(no type)", '"\\u0020"', '"\\u0020\\u0020"'):
            self.assertEqual(section.count(f"| Request type {label} |"), 1, label)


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
