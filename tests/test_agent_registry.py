"""The agent registry: who may do what, and a chained log of what was asked for.

The registry limits agents and never touches a decision. Every action an agent asked for
gets an outcome and its reasons in the log, and only the documented approval of a person at
the right tier, for the request as it is now, makes it approved.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from legal_function_os.agent_registry import (
    ACTIONS,
    NEVER_ACTIONS,
    OUTCOMES,
    AgentFileError,
    assisted_requests,
    build_action_log,
    build_registry_view,
    decide_action,
    load_actions,
    load_registry,
    names_agent,
    outcome_counts,
    parse_actions,
    parse_registry,
    registry_digest,
    registry_notes,
    render_registry_markdown,
)
from legal_function_os.audit_trail import (
    AuditTrailError,
    build_decision_log,
    log_head,
    render_log,
    verify_log,
)
from legal_function_os.bundled import bundled_path
from legal_function_os.cli import main as cli_main
from legal_function_os.policy import default_policy, parse_policy
from legal_function_os.rules import APPROVAL_TIERS, decide

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
SAMPLE = bundled_path("sample_requests.json")
REQUESTS = json.loads(SAMPLE.read_text(encoding="utf-8"))
REGISTRY = json.loads(bundled_path("agent_registry.json").read_text(encoding="utf-8"))
ACTION_FILE = json.loads(bundled_path("agent_actions.json").read_text(encoding="utf-8"))
NOTE = "Draft compared with the template."


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(argv)
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, out.getvalue(), err.getvalue()


def request(request_id: str) -> dict[str, Any]:
    return next(item for item in REQUESTS if item["id"] == request_id)


def registry_problems(change: Any) -> list[str]:
    payload = copy.deepcopy(REGISTRY)
    change(payload)
    with unittest.TestCase().assertRaises(AgentFileError) as caught:
        parse_registry(payload, "registry.json")
    return caught.exception.problems


class Registry(unittest.TestCase):
    def test_the_bundled_registry_is_valid_and_routes_known_types(self) -> None:
        registry = load_registry()
        self.assertEqual(len(registry.agents), 4)
        self.assertEqual(registry_notes(registry, default_policy()), [])

    def test_no_registry_can_give_an_agent_what_stays_with_people(self) -> None:
        self.assertEqual(set(ACTIONS) & set(NEVER_ACTIONS), set())
        for action in NEVER_ACTIONS:
            def give(payload: dict[str, Any], action: str = action) -> None:
                payload["agents"][0]["permissions"][action] = "General Counsel"

            with self.subTest(action=action):
                [problem] = registry_problems(give)
                self.assertIn(f"permissions.{action}: no agent can be given this", problem)

    def test_every_problem_is_reported_with_its_agent(self) -> None:
        def damage(payload: dict[str, Any]) -> None:
            first, second = payload["agents"][:2]
            first.update(agent_id="Drafter", status="on", max_risk="high", purpose=" ", colour="red")
            first["permissions"] = {"draft_documents": "Reviewer", "review_clauses": "Counsel"}
            second.update(accountable_role="agent-boss", request_types=[])
            del second["max_risk"]
            payload["agents"][3]["agent_id"] = payload["agents"][2]["agent_id"]

        text = "\n".join(registry_problems(damage))
        for expected in (
            "agent 1 (Drafter): agent_id: expected agent-",
            "agent 1 (Drafter): status: 'on' is not one of active, suspended",
            "agent 1 (Drafter): max_risk: 'high' is not one of LOW, MEDIUM, HIGH (did you mean 'HIGH'?)",
            "agent 1 (Drafter): purpose: expected a text",
            "agent 1 (Drafter): unknown key 'colour'",
            "permissions.draft_documents: not an action (did you mean 'draft_document'?)",
            "permissions.review_clauses: 'Counsel' is not one of Reviewer",
            "agent 2 (agent-dpa-checker): accountable_role: expected the role of a person",
            "agent 2 (agent-dpa-checker): request_types: expected an array",
            "agent 2 (agent-dpa-checker): max_risk: missing",
            "agent 4 (agent-intake-helper): agent_id repeats agent 3",
        ):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)

    def test_the_accountable_role_is_no_agent_however_it_is_written(self) -> None:
        def answer(role: str) -> Any:
            return lambda payload: payload["agents"][0].update(accountable_role=role)

        for role in ("\u200bagent-boss", "Agent_Boss", "agent_dpa_checker", "Lead of agent intake helper"):
            with self.subTest(role=role):
                [problem] = registry_problems(answer(role))
                self.assertIn("(agent-contract-drafter): accountable_role: expected the role of a person", problem)
        # The ids of the file are what counts, and an id that is none is no name of an agent.
        for role in ("Head of Legal (agents)", "Agent Desk Lead", "Contract Drafter"):
            payload = copy.deepcopy(REGISTRY)
            answer(role)(payload)
            with self.subTest(role=role):
                self.assertEqual(parse_registry(payload, "r").agents[0].accountable_role, role)
        [problem] = registry_problems(lambda payload: payload["agents"][3].update(agent_id="legal"))
        self.assertIn("agent 4 (legal): agent_id: expected agent-", problem)

    def test_a_file_of_another_form_is_refused(self) -> None:
        for payload in ([], {"schema": "other", "name": "N", "agents": []}, {"schema": REGISTRY["schema"]},
                        {**REGISTRY, "agents": {}}, {**REGISTRY, "agents": ["agent-a"]},
                        {**REGISTRY, "name": "\ud800"}):
            with self.subTest(payload=str(payload)[:40]), self.assertRaises(AgentFileError):
                parse_registry(payload, "registry.json")

    def test_the_description_can_be_left_out_and_the_other_keys_cannot(self) -> None:
        payload = {key: value for key, value in REGISTRY.items() if key != "description"}
        self.assertEqual(parse_registry(payload, "registry.json"), load_registry())
        for key in ("schema", "name", "agents"):
            with self.subTest(key=key):
                self.assertEqual(registry_problems(lambda p, key=key: p.pop(key)), [f"{key}: missing"])

    def test_values_of_another_kind_are_reported_and_never_end_in_a_traceback(self) -> None:
        def damage(payload: dict[str, Any]) -> None:
            payload["agents"][0].update(
                agent_id=["a"], purpose=1, status={}, accountable_role=None, request_types=[["x"]],
                max_risk=[], permissions={"draft_document": ["Reviewer"]},
            )

        text = "\n".join(registry_problems(damage))
        for key in ("agent_id", "purpose", "status", "accountable_role", "request_types", "max_risk",
                    "permissions.draft_document"):
            with self.subTest(key=key):
                self.assertIn(f"agent 1: {key}: ", text)

    def test_a_type_the_policy_does_not_route_is_a_note(self) -> None:
        payload = copy.deepcopy(REGISTRY)
        payload["agents"][0]["request_types"] = ["comercial_contract"]
        [note] = registry_notes(parse_registry(payload, "r"), default_policy())
        self.assertIn("did you mean 'commercial_contract'?", note)

    def test_the_digest_covers_values_and_not_own_keys(self) -> None:
        digest = registry_digest(load_registry())
        payload = copy.deepcopy(REGISTRY)
        payload["x_signed_off"] = "yes"
        payload["agents"][0]["x_note"] = {"budget_share": 0.5}
        self.assertEqual(registry_digest(parse_registry(payload, "r")), digest)
        payload["agents"][0]["max_risk"] = "MEDIUM"
        self.assertNotEqual(registry_digest(parse_registry(payload, "r")), digest)


class Outcomes(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = load_registry()
        self.decision = decide(request("REQ-1003"))
        self.action: dict[str, Any] = {
            "agent_id": "agent-contract-drafter",
            "request_id": "REQ-1003",
            "action": "draft_document",
            "approval": {
                "tier": "Reviewer",
                "approved_by": "Approver A",
                "note": NOTE,
                "decision_digest": self.decision.decision_digest,
            },
        }

    def outcome(self, decision: Any = "own", approval: Any = "own", **changes: Any) -> tuple[str, str]:
        action = {**self.action, **changes}
        if approval is None:
            action["approval"] = None
        elif approval != "own":
            action["approval"] = {**self.action["approval"], **approval}
        result = decide_action(self.registry, action, self.decision if decision == "own" else decision)
        return result["outcome"], "; ".join(result["reasons"])

    def test_approved_by_a_person_at_the_tier_or_above(self) -> None:
        for tier in APPROVAL_TIERS:
            with self.subTest(tier=tier):
                self.assertEqual(self.outcome(approval={"tier": tier}), ("approved", ""))

    def test_refused_with_every_reason(self) -> None:
        high = decide(request("REQ-1001"))
        for changes, reason in (
            ({"agent_id": "agent-nobody"}, "the agent is not registered"),
            ({"agent_id": "agent-old-summariser", "action": "summarise_request"}, "the agent is suspended"),
            ({"action": "review_clauses"}, "the agent was not given this action"),
            ({"action": "delete_everything"}, "the agent was not given this action"),
            ({"action": "sign_document"}, "no agent can be given this action; a person signs"),
            ({"decision": None}, "the request is not in the input"),
            ({"decision": high}, "the risk HIGH is above the agent's highest, LOW"),
            ({"decision": decide(request("REQ-1007"))}, "does not handle requests of type 'dispute'"),
        ):
            with self.subTest(changes=str(changes)[:60]):
                outcome, reasons = self.outcome(**changes)
                self.assertEqual(outcome, "refused")
                self.assertIn(reason, reasons)
        _, reasons = self.outcome(agent_id="agent-old-summariser", action="review_clauses", decision=high)
        self.assertEqual(reasons.count(";"), 2)

    def test_an_approval_that_does_not_count_leaves_the_action_waiting(self) -> None:
        for approval, reason in (
            (None, "no approval is recorded"),
            ({"note": "ok"}, "a note of at least 20 visible characters"),
            ({"approved_by": None}, "needs a name"),
            ({"approved_by": "agent-dpa-checker"}, "an agent cannot approve"),
            ({"approved_by": " Agent-Somebody-Else "}, "an agent cannot approve"),
            ({"decision_digest": None}, "records no decision digest"),
            ({"decision_digest": "0" * 64}, "does not match the current decision digest"),
        ):
            with self.subTest(approval=approval):
                outcome, reasons = self.outcome(approval=approval)
                self.assertEqual(outcome, "awaiting_approval")
                self.assertIn(reason, reasons)

    def test_an_approval_in_the_name_of_an_agent_does_not_count_however_it_is_written(self) -> None:
        for name in (
            "agent-contract-drafter",
            "AGENT-CONTRACT-DRAFTER",
            "agent_contract_drafter",
            "Agent Contract Drafter",
            "agent-contract-drafter.",
            "agent-contract-drafter (Reviewer)",
            "Approved by agent-contract-drafter",
            "[agent / contract: drafter]",
            "Agent Old Summariser",  # suspended, and an agent all the same
            "agent-contract-drafter\u200b",
            "agent-con\u00adtract-dra\u2060fter",
            "agent\u2011contract\u2011drafter",
            "agent\u2800contract\u3164dra\u200bfter",  # blanks that are no white space
            "for agent-contract-dra\u3164fter",
            # What nobody sees can also stand where the hyphens of the id are.
            "agent\u200bcontract\u200bdrafter",
            "agent\u2060contract\ufeffdrafter",
            "agent\u00adcontract\u00addrafter",
            "Approved by agent\x0bcontract\x0cdrafter",
            "agent\x85contract\x1cdrafter",
            "for\u200bagent-contract-drafter\u200bKim",
            # Written together, or split elsewhere than the id is.
            "AgentContractDrafter",
            "agentContractDrafter",
            "AGENTCONTRACTDRAFTER",
            "Agent ContractDrafter",
            "ApprovedByAgentContractDrafter",
            "agent con-tract drafter",
            "agent contract drafter\u2122",
            # Underlined, struck through and in a circle.
            "a\u0332gent-contract-drafter",
            "agent contract drafte\u0336r",
            "agent contract dr\u20ddafter\u0338",
            "\uff21\uff27\uff25\uff2e\uff34-contract-drafter",
            # No agent of the registry, and the form of an id.
            "agent-somebody-else for Kim",
            "\u200bagent_somebody_else",
            "agent\u2212somebody",
            "agent\u2014somebody",
            "agent\u301csomebody",
            "agent\u3030somebody",
            "agent\u30a0somebody",
        ):
            with self.subTest(name=name):
                self.assertEqual(
                    self.outcome(approval={"approved_by": name}),
                    ("awaiting_approval", "an agent cannot approve; the approval names one"),
                )

    def test_a_person_whose_name_only_resembles_one_can_approve(self) -> None:
        for name in (
            "Approver A (synthetic)",
            "Agent Smith",
            "Kim Agent, legal, contract drafter",
            "Agent Contract Drafters",
            "Reagent Contract Drafter",
            "Agent Contract, Senior Drafter",
            "contract-drafter",
            "Non-agent-somebody",
            "Agent",
            "Contract Drafter, Agent",
            # The stated limits: a Cyrillic letter that looks like a Latin one, and an id that is
            # joined to another word.
            "\u0430gent-contract-drafter",
            "agentcontractdrafterbot",
            "reagentcontractdrafter",
        ):
            with self.subTest(name=name):
                self.assertEqual(self.outcome(approval={"approved_by": name}), ("approved", ""))

    def test_a_digit_belongs_to_the_words_of_an_id(self) -> None:
        for name in ("Approved by agent 2 drafter", "Agent2Drafter", "agent 2drafter"):
            with self.subTest(name=name):
                self.assertTrue(names_agent(name, ["agent-old", "agent-2-drafter"]))
        for name in ("Agent Drafter", "Agent 3 Drafter", "Agent 2", "Agent Two Drafter"):
            with self.subTest(name=name):
                self.assertFalse(names_agent(name, ["agent-old", "agent-2-drafter"]))
        self.assertFalse(names_agent("Agent Smith", []))
        self.assertTrue(names_agent("Agent Smith", ["agent-smith"]))

    def test_a_name_is_read_the_same_in_every_version_of_python(self) -> None:
        # Unicode 4.0 made U+0221 a letter and U+1D43 a form of the letter a. Later versions add
        # more of both, and the versions of Python know different ones. None of them counts.
        self.assertTrue(names_agent("\u0221agent-contract-drafter", ["agent-contract-drafter"]))
        self.assertFalse(names_agent("\u1d43gent-contract-drafter", ["agent-contract-drafter"]))
        self.assertFalse(names_agent("\u00e9agent-contract-drafter", ["agent-contract-drafter"]))

    def test_a_lower_tier_is_not_enough(self) -> None:
        decision = decide(request("REQ-1002"))
        outcome, reasons = self.outcome(
            agent_id="agent-dpa-checker", action="review_clauses", decision=decision,
            approval={"tier": "Legal Ops Lead", "decision_digest": decision.decision_digest},
        )
        self.assertEqual(outcome, "awaiting_approval")
        self.assertEqual(reasons, "approved by Legal Ops Lead; it needs General Counsel or a higher tier")

    def test_an_approval_ends_when_the_request_changes(self) -> None:
        changed = decide({**request("REQ-1003"), "title": "Another title (synthetic)"})
        self.assertEqual(changed.risk, "LOW")
        self.assertEqual(self.outcome(decision=changed)[0], "awaiting_approval")

    def test_an_approval_does_not_cover_what_the_decision_digest_leaves_out(self) -> None:
        # docs/AGENT_REGISTRY.md, "What it does not do".
        reworded = decide(
            {**request("REQ-1003"), "description": "D", "counterparty": "C", "facts": ["F"], "deadline": "2027-01-01"}
        )
        self.assertEqual(self.outcome(decision=reworded), ("approved", ""))
        # It names no action either: the same approval counts for another action.
        self.assertEqual(self.outcome(action="summarise_request"), ("approved", ""))

    def test_an_approval_never_lifts_a_refusal(self) -> None:
        self.assertEqual(self.outcome(action="approve_request", approval={"tier": "Board note"})[0], "refused")


class ActionLog(unittest.TestCase):
    def setUp(self) -> None:
        self.records = build_action_log(load_registry(), load_actions(), REQUESTS)

    def test_every_action_is_logged_in_order_and_chained(self) -> None:
        self.assertEqual(outcome_counts(self.records), {"approved": 2, "awaiting_approval": 1, "refused": 3})
        self.assertEqual(
            [(r["request_id"], r["payload"]["action"]) for r in self.records[1:]],
            [(a["request_id"], a["action"]) for a in ACTION_FILE["actions"]],
        )
        result = verify_log(render_log(self.records), expected_head=log_head(self.records))
        self.assertTrue(result["verified"])
        self.assertEqual(self.records[0]["payload"]["registry_digest"], registry_digest(load_registry()))

    def test_a_removed_refusal_is_found(self) -> None:
        lines = render_log(self.records).splitlines()
        self.assertIn('"outcome":"refused"', lines[4])
        self.assertFalse(verify_log("\n".join(lines[:4] + lines[5:]))["verified"])

    def test_the_approver_and_the_note_are_not_copied(self) -> None:
        text = render_log(self.records)
        for item in ACTION_FILE["actions"]:
            if item.get("approval"):
                self.assertNotIn(item["approval"]["approved_by"], text)
                self.assertNotIn(item["approval"]["note"], text)

    def test_no_decision_changes(self) -> None:
        before = [decide(item).to_dict() for item in REQUESTS]
        view = build_registry_view(load_registry(), REQUESTS)
        build_action_log(load_registry(), load_actions(), REQUESTS)
        self.assertEqual([decide(item).to_dict() for item in REQUESTS], before)
        self.assertEqual([row["owner_queue"] for row in view["requests"]], [d["queue"] for d in before])
        self.assertEqual(
            [row["binding_approver"] for row in view["requests"]], [d["approval_chain"][-1] for d in before]
        )

    def test_a_handler_is_what_an_approved_action_allows(self) -> None:
        registry = load_registry()
        for item in REQUESTS:
            decision = decide(item)
            for agent in registry.agents:
                for action in agent.permissions:
                    result = decide_action(
                        registry, {"agent_id": agent.agent_id, "request_id": item["id"], "action": action}, decision
                    )
                    with self.subTest(request=item["id"], agent=agent.agent_id):
                        self.assertEqual(
                            result["outcome"] != "refused", agent.agent_id in registry.handlers(decision)
                        )

    def test_actions_of_another_form_are_refused(self) -> None:
        actions = [
            {"agent_id": "agent-a", "request_id": "REQ-1"},
            {"agent_id": "agent-a", "request_id": 7, "action": "x", "aproval": {}},
            {"agent_id": "agent-a", "request_id": "R", "action": "x", "approval": {"tier": "Boss", "decision_digest": "a"}},
            "text",
        ]
        with self.assertRaises(AgentFileError) as caught:
            parse_actions({"schema": ACTION_FILE["schema"], "actions": actions}, "a.json")
        text = "\n".join(caught.exception.problems)
        for expected in ("action 1: action: missing", "action 2: request_id: expected a text",
                         "unknown key 'aproval' (did you mean 'approval'?)", "action 3: approval.tier: 'Boss'",
                         "action 3: approval.decision_digest: expected 64", "action 4: expected a JSON object"):
            with self.subTest(expected=expected):
                self.assertIn(expected, text)

    def test_the_outcomes_are_the_documented_ones(self) -> None:
        text = (ROOT / "docs" / "AGENT_REGISTRY.md").read_text(encoding="utf-8")
        for name in (*OUTCOMES, *ACTIONS, *NEVER_ACTIONS):
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", text)


class AssistedRequests(unittest.TestCase):
    def setUp(self) -> None:
        self.text = render_log(build_action_log(load_registry(), load_actions(), REQUESTS))

    def test_only_approved_actions_count(self) -> None:
        self.assertEqual(assisted_requests(self.text, REQUESTS), {"REQ-1002", "REQ-1003"})

    def test_a_record_counts_only_for_the_request_as_it_is_now(self) -> None:
        changed = [{**r, "title": "Changed"} if r["id"] == "REQ-1003" else r for r in REQUESTS]
        self.assertEqual(assisted_requests(self.text, changed), {"REQ-1002"})

    def test_a_log_that_does_not_fit_is_refused(self) -> None:
        with self.assertRaises(AuditTrailError):
            assisted_requests(self.text.replace('"approved"', '"refused"', 1), REQUESTS)
        with self.assertRaises(AgentFileError):
            assisted_requests(render_log(build_decision_log(REQUESTS)), REQUESTS)
        data = default_policy().to_dict()
        data["name"] = "Another policy (synthetic)"
        with self.assertRaises(AgentFileError) as caught:
            assisted_requests(self.text, REQUESTS, parse_policy(data, "another"))
        self.assertIn("written under another policy", caught.exception.problems[0])


class Cli(unittest.TestCase):
    def test_out_writes_the_committed_examples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_cli(["agents", "show", "--out", tmp])[:2], (0, ""))
            code, stdout, stderr = run_cli(["agents", "log", "--out", tmp])
            self.assertEqual((code, stdout), (0, ""))
            for name in ("agent-registry.md", "agent-registry.json", "agent-actions.jsonl"):
                with self.subTest(name=name):
                    self.assertEqual((Path(tmp) / name).read_bytes(), (EXAMPLES / name).read_bytes())
            self.assertIn("6 actions: 2 approved, 1 awaiting approval, 3 refused", stderr)
            code, _, _ = run_cli(["audit-trail", "verify", str(Path(tmp) / "agent-actions.jsonl")])
            self.assertEqual(code, 0)

    def test_own_requests_need_their_own_files(self) -> None:
        for argv, option in (
            (["agents", "show", "--input", str(SAMPLE)], "--registry"),
            (["agents", "log", "--input", str(SAMPLE), "--registry", "r.json"], "--actions"),
        ):
            with self.subTest(option=option):
                code, stdout, stderr = run_cli(argv)
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn(f"{option} is required with --input", stderr)

    def test_a_registry_that_cannot_be_used_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken, out = Path(tmp) / "r.json", Path(tmp) / "out"
            for data, message in ((b"{", "not valid JSON"), (b"\xe4", "not UTF-8"), (b"[]", "expected a JSON object")):
                broken.write_bytes(data)
                with self.subTest(message=message):
                    code, stdout, stderr = run_cli(["agents", "show", "--registry", str(broken), "--out", str(out)])
                    self.assertEqual((code, stdout, out.exists()), (2, "", False))
                    self.assertIn(message, stderr)
            for path in ("-", str(Path(tmp) / "missing.json")):
                self.assertEqual(run_cli(["agents", "show", "--registry", path])[0], 2)

    def test_a_key_given_twice_is_refused_in_both_files(self) -> None:
        registry = bundled_path("agent_registry.json").read_text(encoding="utf-8")
        actions = bundled_path("agent_actions.json").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            file, out = Path(tmp) / "f.json", Path(tmp) / "out"
            for option, text, old, new, problem in (
                # Python's reader keeps the last value: the suspended agent would be active.
                ("--registry", registry, '"status": "suspended"', '"status": "suspended", "status": "active"',
                 "agent 4: the key 'status' is given more than once"),
                ("--registry", registry, '"review_clauses": "General Counsel"',
                 '"review_clauses": "General Counsel", "review_clauses": "Reviewer"',
                 "agent 2: permissions: the key 'review_clauses' is given more than once"),
                ("--registry", registry, '"name": ', '"name": "Another", "name": ',
                 "the key 'name' is given more than once"),
                ("--actions", actions, '"tier": "Reviewer"', '"tier": "Reviewer", "tier": "Board note"',
                 "action 1: approval: the key 'tier' is given more than once"),
            ):
                self.assertEqual(text.count(old), 1)
                file.write_text(text.replace(old, new), encoding="utf-8")
                with self.subTest(problem=problem):
                    code, stdout, stderr = run_cli(["agents", "log", option, str(file), "--out", str(out)])
                    self.assertEqual((code, stdout, out.exists()), (2, "", False))
                    self.assertIn(f"error: {file}: {problem}\n", stderr)
            # A value is held to the limits also where the last one of its key hides it.
            deep = '{"a":' * 600 + "1" + "}" * 600
            file.write_text(f'{{"name": {deep}, "name": 1}}', encoding="utf-8")
            code, stdout, stderr = run_cli(["agents", "show", "--registry", str(file)])
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn(f"error: {file}: nested too deeply to read\n", stderr)

    def test_the_markdown_escapes_what_a_file_says(self) -> None:
        payload = copy.deepcopy(REGISTRY)
        payload["agents"][0]["purpose"] = "<b>x</b> | y\n# z"
        text = render_registry_markdown(build_registry_view(parse_registry(payload, "r"), REQUESTS))
        self.assertIn("\\<b>x\\</b> \\| y # z", text)


if __name__ == "__main__":
    unittest.main()
