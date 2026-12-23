"""The canonical JSON form, the policy digest and the decision digest (ADR 0016).

``contracts/digest-test-vector.v1.json`` holds the expected values. They are computed by
``scripts/build_digest_test_vector.js`` without this package, so these tests compare two
implementations.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import unittest
import unittest.mock
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

from legal_function_os import mcp_server, rules
from legal_function_os.canonical import (
    MAX_INTEGER,
    canonical_digest,
    canonical_json,
    canonical_problems,
)
from legal_function_os.intake_page import guidance_digest
from legal_function_os.policy import PolicyError, default_policy, parse_policy, policy_digest
from legal_function_os.policy_coverage import decision_inputs
from legal_function_os.rules import DECISION_FIELDS, RULES_VERSION, decide, decision_digest
from legal_function_os.validation import validate_requests
from tests.test_policy import run_cli

ROOT = Path(__file__).resolve().parents[1]
VECTOR = json.loads(
    (ROOT / "contracts" / "digest-test-vector.v1.json").read_text(encoding="utf-8")
)
RAW = default_policy().to_dict()
BASE = {"id": "R-1", "title": "T", "type": "commercial_contract", "value_band": "<50k"}

# What decide() returns over ``_recorded_inputs``, by rules version. A change of a rule, a
# wording included, gives another value and fails the test below. Then raise RULES_VERSION
# in rules.py and in the script below, write the test vector again and add the new value
# here; approvals given under the earlier rules no longer match (ADR 0016, Decision 3).
RECORDED_DECISIONS = {
    1: "37b606d4e46c542314288eaf92b4ff5dd3ab80dbb5647f4b6403fc5e9def2ecb",
}


def _leaves(value: Any, place: tuple = ()) -> Iterator[tuple[tuple, Any]]:
    """Every string and number in a policy document, with its place."""

    if isinstance(value, dict):
        for key, inner in value.items():
            yield from _leaves(inner, (*place, key))
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from _leaves(inner, (*place, index))
    else:
        yield place, value


@unittest.skipUnless(
    shutil.which("node") or os.environ.get("REQUIRE_JS_TESTS") == "1", "node is not installed"
)
class SecondImplementation(unittest.TestCase):
    def test_the_committed_vector_is_what_the_script_prints(self) -> None:
        script = ROOT / "scripts" / "build_digest_test_vector.js"
        result = subprocess.run(["node", str(script)], capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
        committed = (ROOT / "contracts" / "digest-test-vector.v1.json").read_bytes()
        # A checkout on Windows can end its lines with CR LF.
        self.assertEqual(result.stdout, committed.replace(b"\r\n", b"\n"))


class CanonicalForm(unittest.TestCase):
    def test_the_vector_is_met(self) -> None:
        self.assertGreater(len(VECTOR["canonical_json"]), 5)
        for sample in VECTOR["canonical_json"]:
            with self.subTest(sample["canonical"]):
                self.assertEqual(canonical_json(sample["value"]), sample["canonical"])
                self.assertEqual(canonical_digest(sample["value"]), sample["sha256"])

    def test_formatting_and_key_order_do_not_matter(self) -> None:
        one = json.loads('{"b": [1, 2], "a": "Prüfung"}')
        other = json.loads('{\n  "a": "Pr\\u00fcfung",\n  "b": [1,2]\n}')
        self.assertEqual(canonical_json(one), '{"a":"Prüfung","b":[1,2]}')
        self.assertEqual(canonical_digest(one), canonical_digest(other))
        # The order of an array is part of the value.
        self.assertNotEqual(canonical_digest([1, 2]), canonical_digest([2, 1]))

    def test_what_json_implementations_write_differently_is_refused(self) -> None:
        for value, words in (
            (1.0, "a number with a decimal point or an exponent"),
            ({"a": [1, {"b": 2.5}]}, "a[1].b: "),
            (float("nan"), "a number with a decimal point or an exponent"),
            (MAX_INTEGER + 1, "a whole number beyond 9007199254740991"),
            (-MAX_INTEGER - 1, "a whole number beyond 9007199254740991"),
            ({"\U0001f600": 1}, "a character above U+FFFF"),
            ("\ud800", "an unpaired surrogate"),
            ({"a\udfff": 1}, "an unpaired surrogate"),
            ({1: "a"}, "a key that is not text"),
            (b"a", "bytes"),
            ({"a": {1}}, "set"),
        ):
            with self.subTest(repr(value)):
                self.assertTrue(canonical_problems(value))
                with self.assertRaises(ValueError) as caught:
                    canonical_json(value)
                self.assertIn(words, str(caught.exception))
                # The message itself can be written, whatever the value holds.
                str(caught.exception).encode("utf-8")
        for value in (MAX_INTEGER, -MAX_INTEGER, True, None, "\U0001f600", ("a", 1)):
            self.assertEqual(canonical_problems(value), [], value)

    def test_a_guidance_review_digest_has_the_same_form(self) -> None:
        # ADR 0012 bound a review to a text with this form before it had a name.
        shown = {"type": "dpa", "title": "Überblick", "passage": "A \"B\"", "source_ref": "§ 1"}
        self.assertEqual(guidance_digest({**shown, "id": "x"}), canonical_digest(shown))


class PolicyDigest(unittest.TestCase):
    def test_the_vector_is_met(self) -> None:
        self.assertEqual(policy_digest(parse_policy(VECTOR["policy"])), VECTOR["policy_digest"])

    def test_it_is_the_hash_of_the_policy_document(self) -> None:
        text = json.dumps(RAW, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(
            policy_digest(default_policy()), hashlib.sha256(text.encode("utf-8")).hexdigest()
        )

    def test_own_keys_and_the_order_of_the_file_do_not_change_it(self) -> None:
        raw = copy.deepcopy(RAW)
        raw["x_approved_by"] = "Kim Example, 2026-12-01"
        raw["_note"] = {"anything": [1.5]}
        raw["$schema"] = "../contracts/legal-function-policy.v1.schema.json"
        raw["approval"]["x_reason"] = "Board minute 7"
        raw["sla"]["x_note"] = "business hours"
        raw["risk"]["high_from"]["_why"] = "note"
        shuffled = json.loads(json.dumps(raw, sort_keys=True))
        shuffled["routing"]["by_type"] = dict(reversed(raw["routing"]["by_type"].items()))
        for document in (raw, shuffled):
            policy = parse_policy(document, "elsewhere/policy.json")
            self.assertEqual(policy_digest(policy), policy_digest(default_policy()))

    def test_every_value_of_the_policy_changes_it(self) -> None:
        # Each threshold, queue, sentence and service level, one at a time.
        seen = {policy_digest(default_policy())}
        changed = 0
        for place, value in _leaves(RAW):
            if place == ("schema",) or place[0] == "value_bands":
                continue
            if isinstance(value, int):
                others: list[Any] = [value + 1]
            elif value in RAW["value_bands"]:
                others = [band for band in RAW["value_bands"] if band != value]
            else:
                others = [value + "x"]
            with self.subTest(place):
                accepted = 0
                for other in others:
                    raw = copy.deepcopy(RAW)
                    holder = raw
                    for key in place[:-1]:
                        holder = holder[key]
                    holder[place[-1]] = other
                    try:
                        digest = policy_digest(parse_policy(raw))
                    except PolicyError:  # a tier above the one that follows it
                        continue
                    accepted += 1
                    self.assertNotIn(digest, seen)
                    seen.add(digest)
                self.assertTrue(accepted)
                changed += 1
        self.assertGreater(changed, 30)

    def test_the_bands_and_their_order_change_it(self) -> None:
        policy = default_policy()
        longer = replace(policy, value_bands=(*policy.value_bands, ">10m"))
        self.assertNotEqual(policy_digest(longer), policy_digest(policy))

    def test_a_policy_with_no_portable_digest_is_refused_with_its_place(self) -> None:
        raw = copy.deepcopy(RAW)
        raw["routing"]["by_type"]["\U0001f600"] = "Commercial"
        raw["name"] = "Team \ud800"
        raw["sla"]["P4_low"]["response_hours"] = 2**53
        raw["value_bands"][0] = "no\udc00ne"
        with self.assertRaises(PolicyError) as caught:
            parse_policy(raw)
        problems = "\n".join(caught.exception.problems)
        for words in (
            "name: contains an unpaired surrogate",
            "value_bands[0]: contains an unpaired surrogate",
            "routing.by_type.\U0001f600: contains a character above U+FFFF",
            "sla.P4_low.response_hours: is a whole number beyond 9007199254740991",
        ):
            self.assertIn(words, problems)
        self.assertEqual(len(caught.exception.problems), 4)
        problems.encode("utf-8")

    def test_the_outputs_that_apply_a_policy_name_it_and_print_one_digest(self) -> None:
        digest = policy_digest(default_policy())
        for argv in (["triage"], ["board-pack"], ["policy", "show"], ["validate", "--coverage"]):
            with self.subTest(argv):
                code, stdout, _ = run_cli([*argv, "--format", "json"])
                self.assertEqual(code, 0)
                payload = json.loads(stdout)
                self.assertEqual(
                    (payload["policy"], payload["policy_digest"]), (RAW["name"], digest)
                )
                if argv[0] != "validate":
                    self.assertEqual(payload["rules_version"], RULES_VERSION)
                code, stdout, _ = run_cli(argv)
                self.assertEqual(code, 0)
                self.assertIn(RAW["name"], stdout)
                self.assertEqual(stdout.count(digest), 1)
        requests = json.loads(
            (ROOT / "src/legal_function_os/data/sample_requests.json").read_text(encoding="utf-8")
        )
        for tool in (mcp_server.triage_requests, mcp_server.board_pack):
            out = tool(requests)
            self.assertEqual((out["policy"], out["policy_digest"]), (RAW["name"], digest))
            self.assertEqual(out["rules_version"], RULES_VERSION)
            custom = tool(requests, policy={**RAW, "name": "Other"})
            self.assertEqual(custom["policy"], "Other")
            self.assertNotEqual(custom["policy_digest"], digest)


class _Recorder(dict):
    """A request that records which of its fields are read."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.read: set[str] = set()

    def get(self, key: Any, default: Any = None) -> Any:
        self.read.add(key)
        return super().get(key, default)

    def __getitem__(self, key: Any) -> Any:
        self.read.add(key)
        return super().__getitem__(key)

    def __contains__(self, key: Any) -> bool:
        self.read.add(key)
        return super().__contains__(key)


class DecisionDigest(unittest.TestCase):
    def test_the_vector_is_met(self) -> None:
        policy = parse_policy(VECTOR["policy"])
        self.assertEqual(len(VECTOR["requests"]), 2)
        for sample in VECTOR["requests"]:
            with self.subTest(sample["request"]["id"]):
                self.assertEqual(
                    canonical_digest(sample["decision_digest_input"]), sample["decision_digest"]
                )
                self.assertEqual(
                    sample["decision_digest_input"]["rules_version"],
                    RULES_VERSION,
                    "the rules version was raised: write the test vector again",
                )
                self.assertEqual(
                    decide(sample["request"], policy).decision_digest, sample["decision_digest"]
                )
                self.assertEqual(
                    decision_digest(sample["request"], policy), sample["decision_digest"]
                )

    def test_it_covers_every_field_the_rules_read_and_no_other(self) -> None:
        read: set[str] = set()
        for request in decision_inputs(default_policy()):
            recorder = _Recorder({"id": "R-1", "title": "T", **request})
            decide(recorder)
            read |= recorder.read
        self.assertEqual(read, set(DECISION_FIELDS))

    def test_each_field_changes_it(self) -> None:
        digest = decide(BASE).decision_digest
        changes: dict[str, Any] = {
            "id": "R-2",
            "title": "U",
            "type": "dpa",
            "value_band": "50k-250k",
            "personal_data": True,
            "non_eea_transfer": True,
            "uncapped_liability": True,
            "urgency": "high",
            "sla_breached": True,
        }
        # A tenth field the rules read has to be hashed too, not only listed.
        self.assertEqual(set(changes), set(DECISION_FIELDS))
        for field, value in changes.items():
            with self.subTest(field):
                self.assertNotEqual(decide({**BASE, field: value}).decision_digest, digest)

    def test_a_default_that_is_left_out_null_or_written_gives_one_digest(self) -> None:
        # A log exported again from a spreadsheet or with every field written out holds the
        # same facts, so an approval of it stands.
        digest = decide({"id": "R-1", "title": "T", "type": "dpa"}).decision_digest
        written = {
            "value_band": "none",
            "urgency": "standard",
            **dict.fromkeys(("personal_data", "non_eea_transfer", "uncapped_liability", "sla_breached"), False),
        }
        for fields in (written, dict.fromkeys(written)):
            request = {"id": "R-1", "title": "T", "type": "dpa", **fields}
            self.assertEqual(decide(request).decision_digest, digest)
        # A missing type has no default: left out, null and empty all say that it is not known.
        digest = decide({"id": "R-1", "title": "T"}).decision_digest
        for missing in (None, ""):
            request = {"id": "R-1", "title": "T", "type": missing}
            self.assertEqual(decide(request).decision_digest, digest)

    def test_a_missing_type_is_decided_alike_however_it_is_written(self) -> None:
        # A policy can list "no type" as elevated. A null type then gave LOW risk and a
        # missing one MEDIUM, under one digest.
        raw = copy.deepcopy(RAW)
        raw["risk"]["elevated_types"].append("")
        for policy, risk in ((parse_policy(raw), "MEDIUM"), (default_policy(), "LOW")):
            for missing in ({}, {"type": None}, {"type": ""}):
                with self.subTest(risk=risk, request=missing):
                    decision = decide({"id": "R-1", "title": "T", **missing}, policy)
                    self.assertEqual(decision.risk, risk)

    def test_what_the_rules_do_not_read_does_not_change_it(self) -> None:
        digest = decide(BASE).decision_digest
        for extra in ({"counterparty": "A"}, {"deadline": "2027-01-01"}, {"x_note": 1.5}):
            self.assertEqual(decide({**BASE, **extra}).decision_digest, digest)

    def test_the_policy_and_the_rules_version_change_it(self) -> None:
        digest = decide(BASE).decision_digest
        other = parse_policy({**RAW, "description": "Another wording."})
        self.assertNotEqual(decide(BASE, other).decision_digest, digest)
        with unittest.mock.patch.object(rules, "RULES_VERSION", RULES_VERSION + 1):
            self.assertNotEqual(decide(BASE).decision_digest, digest)

    def test_requests_with_different_outcomes_never_share_a_digest(self) -> None:
        policy = parse_policy(VECTOR["policy"])
        outcomes: dict[str, str] = {}
        for request in _recorded_inputs():
            # One id for all of them: ids of their own would tell the digests apart.
            decision = decide({**request, "id": "R-1", "title": "T"}, policy).to_dict()
            digest = decision.pop("decision_digest")
            decision["rationale"] = []  # says "urgency 'None'" for a null urgency
            # A missing type is repeated as null, "" or "unknown", as the request writes it.
            decision["type"] = request.get("type") or ""
            text = json.dumps(decision, sort_keys=True)
            self.assertEqual(outcomes.setdefault(digest, text), text)
        self.assertGreater(len(outcomes), 5000)

    def test_a_change_of_the_rules_needs_a_new_rules_version(self) -> None:
        policy = parse_policy(VECTOR["policy"])
        decisions = []
        for request in _recorded_inputs():
            decision = decide(request, policy).to_dict()
            del decision["decision_digest"]
            decisions.append(decision)
        self.assertGreater(len(decisions), 5000)
        self.assertEqual(
            canonical_digest(decisions),
            RECORDED_DECISIONS.get(RULES_VERSION),
            "decide() returns something else than recorded for this rules version. Raise "
            "RULES_VERSION in rules.py and in scripts/build_digest_test_vector.js, record the "
            "value above for it in RECORDED_DECISIONS and write the test vector again.",
        )

    def test_text_that_cannot_be_written_is_a_problem_of_the_request(self) -> None:
        # It used to pass the check and stop triage with a traceback.
        request = {"id": "R-1", "title": "T", "type": "dpa"}
        for field in ("title", "type", "counterparty", "requested_by", "deadline", "description"):
            with self.subTest(field):
                report = validate_requests([{**request, field: "a\ud800"}])
                [issue] = report.errors
                self.assertEqual((issue.field, issue.request_id), (field, "R-1"))
                self.assertIn("unpaired surrogate", issue.message)
        for field in ("facts", "dependencies"):
            with self.subTest(field):
                report = validate_requests([{**request, field: ["fine", "a\ud800"]}])
                self.assertEqual([issue.field for issue in report.errors], [field])
        # A misspelled field name is repeated in the message.
        report = validate_requests([{**request, "counterparty\ud800": "A"}])
        self.assertFalse(report.ok)
        "\n".join(report.lines()).encode("utf-8")
        report = validate_requests([{**request, "id": "R\udc00"}, {**request, "id": "R\udc00"}])
        self.assertFalse(report.ok)
        "\n".join(report.lines()).encode("utf-8")
        json.dumps(report.to_dict(), ensure_ascii=False).encode("utf-8")


def _recorded_inputs() -> Iterator[dict[str, Any]]:
    """Requests that reach every branch of the rules under the vector's policy, whose
    thresholds each start at a band of their own."""

    yield {}
    for request_type in (None, "", "\t"):
        for band in (None, *VECTOR["policy"]["value_bands"]):
            yield {"id": "R-0", "title": "T", "type": request_type, "value_band": band, "urgency": None}
    for index, request in enumerate(decision_inputs(parse_policy(VECTOR["policy"]))):
        yield {"id": f"R-{index}", "title": "T", **request}


if __name__ == "__main__":
    unittest.main()
