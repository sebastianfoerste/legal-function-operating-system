"""The audit trail: a hash-chained log of what the rules decided, and its check.

The log copies the decisions of ``decide`` and adds nothing to them. Its check has to find
a record that was changed, removed, added or moved, and, with the noted head, a log whose
hashes were recomputed from the change to the end.
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from legal_function_os.audit_trail import (
    RECORD_KEYS,
    ROUTING_FIELDS,
    SCHEMA,
    AuditTrailError,
    build_decision_log,
    build_log,
    log_head,
    problem_line,
    read_verified_log,
    render_log,
    render_verification_markdown,
    verify_log,
)
from legal_function_os.bundled import MAX_NESTING
from legal_function_os.canonical import canonical_digest, canonical_json
from legal_function_os.cli import main as cli_main
from legal_function_os.policy import default_policy, parse_policy, policy_digest
from legal_function_os.rules import RULES_VERSION, decide
from legal_function_os.shared_space import share_digest
from legal_function_os.validation import validate_requests

ROOT = Path(__file__).resolve().parents[1]
REQUESTS = json.loads(
    (ROOT / "src" / "legal_function_os" / "data" / "sample_requests.json").read_text(encoding="utf-8")
)
NOTE = "Status checked against the register."


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(argv)
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, out.getvalue(), err.getvalue()


def rechain(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The records with every hash recomputed, as someone who rewrites the whole file would."""

    previous = None
    chained = []
    for record in records:
        content = {key: value for key, value in record.items() if key != "record_hash"}
        content["previous_hash"] = previous
        previous = canonical_digest(content)
        chained.append({**content, "record_hash": previous})
    return chained


def said(result: dict[str, Any]) -> str:
    return "\n".join(f"{p['line']}: {p['problem']}" for p in result["problems"])


class DecisionLog(unittest.TestCase):
    def setUp(self) -> None:
        self.records = build_decision_log(REQUESTS)

    def test_a_header_then_three_records_per_request(self) -> None:
        self.assertEqual(len(self.records), 1 + 3 * len(REQUESTS))
        self.assertEqual(
            [record["kind"] for record in self.records], ["header", *["intake", "routing", "approval"] * 8]
        )
        self.assertEqual([record["sequence"] for record in self.records], list(range(1, 26)))
        header = self.records[0]["payload"]
        self.assertEqual((header["record_count"], header["request_count"]), (25, 8))

    def test_every_record_carries_the_policy_digest_and_the_hash_before_it(self) -> None:
        previous = None
        for record in self.records:
            with self.subTest(sequence=record["sequence"]):
                self.assertEqual(sorted(record), sorted(RECORD_KEYS))
                self.assertEqual(record["schema"], SCHEMA)
                self.assertEqual(record["policy_digest"], policy_digest(default_policy()))
                self.assertEqual(record["rules_version"], RULES_VERSION)
                self.assertEqual(record["previous_hash"], previous)
                content = {key: value for key, value in record.items() if key != "record_hash"}
                self.assertEqual(record["record_hash"], canonical_digest(content))
                previous = record["record_hash"]

    def test_the_records_hold_what_the_rules_decided(self) -> None:
        for index, request in enumerate(REQUESTS):
            decision = decide(request)
            intake, routing, approval = self.records[1 + 3 * index : 4 + 3 * index]
            with self.subTest(request=request["id"]):
                for record in (intake, routing, approval):
                    self.assertEqual(record["request_id"], decision.request_id)
                    self.assertEqual(record["decision_digest"], decision.decision_digest)
                self.assertEqual(intake["payload"]["title"], decision.title)
                self.assertEqual(
                    routing["payload"], {name: getattr(decision, name) for name in ROUTING_FIELDS}
                )
                self.assertEqual(approval["payload"]["approval_chain"], decision.approval_chain)
                self.assertEqual(approval["payload"]["binding_approver"], decision.approval_chain[-1])

    def test_the_same_input_gives_the_same_bytes(self) -> None:
        self.assertEqual(render_log(self.records), render_log(build_decision_log(REQUESTS)))

    def test_warnings_go_into_the_intake_record_of_their_request(self) -> None:
        requests = [{"id": "REQ-1", "title": "A", "type": "ip"}, {"id": "REQ-2", "title": "B"}]
        records = build_decision_log(requests, warnings=validate_requests(requests).warnings)
        self.assertEqual(records[1]["payload"]["warnings"], [])
        self.assertEqual([w["field"] for w in records[4]["payload"]["warnings"]], ["type"])

    def test_another_policy_gives_another_digest_in_every_record(self) -> None:
        data = default_policy().to_dict()
        data["name"] = "Another policy (synthetic)"
        policy = parse_policy(data, "another")
        records = build_decision_log(REQUESTS, policy)
        self.assertEqual({record["policy_digest"] for record in records}, {policy_digest(policy)})
        self.assertNotEqual(log_head(records), log_head(self.records))

    def test_share_approvals_are_recorded_without_the_approver_or_the_note(self) -> None:
        first = REQUESTS[0]
        approvals = {
            first["id"]: {"approved_by": "Approver A", "note": NOTE, "share_digest": share_digest(first)}
        }
        records = build_decision_log(REQUESTS, approvals=approvals)
        shares = [record for record in records if record["kind"] == "share_approval"]
        self.assertEqual(len(shares), len(REQUESTS))
        self.assertEqual(
            shares[0]["payload"],
            {"share_digest": share_digest(first), "approval_binding": "matches", "shared": True},
        )
        self.assertEqual(
            (shares[1]["payload"]["approval_binding"], shares[1]["payload"]["shared"]), (None, False)
        )
        text = render_log(records)
        self.assertNotIn("Approver A", text)
        self.assertNotIn(NOTE, text)
        self.assertTrue(verify_log(text)["verified"])

    def test_an_empty_input_is_a_log_of_its_header(self) -> None:
        records = build_decision_log([])
        self.assertEqual(len(records), 1)
        self.assertTrue(verify_log(render_log(records))["verified"])


class BuildLog(unittest.TestCase):
    def test_an_entry_that_is_no_record_is_refused(self) -> None:
        good = {"kind": "note", "request_id": None, "decision_digest": None, "payload": {}}
        for change, reason in (
            ({"kind": " "}, "kind: expected a string that is not empty"),
            ({"kind": "header"}, "is the kind of the first record only"),
            ({"request_id": 7}, "request_id: expected a string or null, got 7"),
            ({"decision_digest": "abc"}, "decision_digest: expected 64 lower-case hex digits or null"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError) as caught:
                build_log("test", default_policy(), [{**good, **change}])
            self.assertIn(reason, str(caught.exception))
        with self.assertRaises(ValueError):
            build_log("test", default_policy(), [{**good, "payload": {"share": 0.5}}])

    def test_a_log_without_a_record_has_no_head(self) -> None:
        with self.assertRaises(ValueError):
            log_head([])


class Tampering(unittest.TestCase):
    def setUp(self) -> None:
        self.records = build_decision_log(REQUESTS)
        self.head = log_head(self.records)
        self.lines = render_log(self.records).splitlines()

    def verify(self, lines: list[str], head: str | None = None) -> dict[str, Any]:
        return verify_log("\n".join(lines) + "\n", expected_head=head)

    def test_the_log_as_written_verifies(self) -> None:
        result = self.verify(self.lines, self.head)
        self.assertEqual((result["verified"], result["problems"]), (True, []))
        self.assertEqual((result["record_count"], result["head"]), (25, self.head))

    def test_line_endings_a_byte_order_mark_and_blank_lines_do_not_matter(self) -> None:
        self.assertTrue(verify_log("\ufeff" + "\r\n".join(self.lines) + "\r\n\r\n")["verified"])

    def test_a_changed_value_is_found_in_every_record(self) -> None:
        for index, record in enumerate(self.records):
            changed = {**record, "payload": {**record["payload"], "added": True}}
            lines = [*self.lines]
            lines[index] = canonical_json(changed)
            with self.subTest(line=index + 1):
                result = self.verify(lines)
                self.assertFalse(result["verified"])
                self.assertIn(f"{index + 1}: record_hash: not the digest", said(result))

    def test_a_lowered_risk_is_found(self) -> None:
        self.assertIn('"risk":"HIGH"', self.lines[2])
        lines = [*self.lines]
        lines[2] = lines[2].replace('"risk":"HIGH"', '"risk":"LOW"')
        self.assertIn("3: record_hash: not the digest", said(self.verify(lines)))

    def test_a_changed_record_with_its_own_hash_recomputed_breaks_the_next_link(self) -> None:
        record = {**self.records[2], "payload": {**self.records[2]["payload"], "risk": "LOW"}}
        content = {key: value for key, value in record.items() if key != "record_hash"}
        lines = [*self.lines]
        lines[2] = canonical_json({**content, "record_hash": canonical_digest(content)})
        self.assertIn("4: previous_hash: not the record_hash", said(self.verify(lines)))

    def test_every_deletion_is_found(self) -> None:
        for index in range(len(self.lines)):
            with self.subTest(line=index + 1):
                self.assertFalse(self.verify(self.lines[:index] + self.lines[index + 1 :])["verified"])

    def test_records_cut_from_the_end_are_found_by_the_header(self) -> None:
        result = self.verify(self.lines[:-3])
        self.assertEqual([problem["line"] for problem in result["problems"]], [1])
        self.assertIn("the header counts 25 records and the file holds 22", said(result))

    def test_every_swap_of_neighbours_is_found(self) -> None:
        for index in range(len(self.lines) - 1):
            lines = [*self.lines]
            lines[index], lines[index + 1] = lines[index + 1], lines[index]
            with self.subTest(line=index + 1):
                self.assertFalse(self.verify(lines)["verified"])

    def test_a_repeated_record_is_found(self) -> None:
        self.assertIn("sequence: expected 4, got 3", said(self.verify(self.lines[:3] + self.lines[2:])))

    def test_a_log_rewritten_in_full_is_found_only_by_the_noted_head(self) -> None:
        # The known limit of a hash chain without a signature, stated in the documentation.
        records = [dict(record) for record in self.records]
        records[2] = {**records[2], "payload": {**records[2]["payload"], "risk": "LOW"}}
        lines = [canonical_json(record) for record in rechain(records)]
        self.assertTrue(self.verify(lines)["verified"])
        result = self.verify(lines, self.head)
        self.assertFalse(result["verified"])
        self.assertIn("is not the expected head", said(result))

    def test_hashes_recomputed_from_a_change_to_the_end_are_found_only_by_the_noted_head(self) -> None:
        # Nothing before the change differs. For the last record it is one line with one hash.
        for index in range(1, len(self.records)):
            records = [*self.records]
            records[index] = {**records[index], "payload": {**records[index]["payload"], "added": True}}
            lines = [canonical_json(record) for record in rechain(records)]
            with self.subTest(line=index + 1):
                self.assertEqual(lines[:index], self.lines[:index])
                self.assertTrue(self.verify(lines)["verified"])
                self.assertIn("is not the expected head", said(self.verify(lines, self.head)))

    def test_a_log_of_another_form_is_found_although_every_hash_is_right(self) -> None:
        # Each has one fault. The hashes and the sequence of all records are right.
        first, second, *_, last = self.records
        payload = first["payload"]
        for name, records, expected in (
            ("added at the end", [*self.records, last], "1: payload.record_count: the header counts 25 records"),
            ("no header", self.records[1:], "1: kind: the first record is not the header"),
            ("a second header", [first, {**second, "kind": "header"}, *self.records[2:]],
             "2: kind: a header is the first record of a log and stands nowhere else"),
            ("no count", [{**first, "payload": {**payload, "record_count": "25"}}, *self.records[1:]],
             "1: payload.record_count: expected a whole number"),
            ("another schema", [first, {**second, "schema": "another.v1"}, *self.records[2:]], "2: schema: expected"),
            ("an id that is no text", [first, {**second, "request_id": 7}, *self.records[2:]],
             "2: request_id: expected a string or null, got 7"),
        ):
            numbered = [{**record, "sequence": number} for number, record in enumerate(records, start=1)]
            with self.subTest(name):
                result = self.verify([canonical_json(record) for record in rechain(numbered)])
                self.assertEqual(len(result["problems"]), 1, said(result))
                self.assertIn(expected, said(result))

    def test_the_first_record_names_no_record_before_it_and_counts_from_one(self) -> None:
        for change, expected in (
            ({"previous_hash": self.head}, "1: previous_hash: expected null in the first record"),
            ({"sequence": True}, "1: sequence: expected 1, got a boolean"),
        ):
            content = {**self.records[0], **change}
            del content["record_hash"]
            line = canonical_json({**content, "record_hash": canonical_digest(content)})
            with self.subTest(expected):
                self.assertIn(expected, said(self.verify([line, *self.lines[1:]])))

    def test_a_record_that_cannot_be_read_leaves_what_follows_unchecked_and_no_head(self) -> None:
        result = self.verify([*self.lines[:2], "{", *self.lines[3:]])
        self.assertIn("4: previous_hash: not checked", said(result))
        result = self.verify([*self.lines[:-1], "{"], self.head)
        self.assertIsNone(result["head"])
        self.assertIn("25: the last record could not be read, so the log has no head", said(result))

    def test_another_spelling_of_the_same_record_is_found(self) -> None:
        spaced = json.dumps(self.records[1], sort_keys=True, ensure_ascii=False)
        for line in (spaced, self.lines[1] + " "):
            result = self.verify([self.lines[0], line, *self.lines[2:]])
            self.assertIn("2: not the canonical text", said(result))
        # A repeated key: a reader that keeps the first one sees another value.
        doubled = self.lines[1].replace('"kind":"intake"', '"kind":"forged","kind":"intake"')
        result = self.verify([self.lines[0], doubled, *self.lines[2:]])
        self.assertIn("2: not the canonical text", said(result))
        self.assertEqual(len(result["problems"]), 1)  # the record is read, so the next one is checked

    def test_lines_that_are_no_record_are_named_and_never_end_in_a_traceback(self) -> None:
        for line, reason in (
            ("{", "not valid JSON"),
            ("[]", "expected a JSON object"),
            ("{}", "expected exactly the ten keys of a record: missing schema"),
            ("[" * 100_000, "2: "),
            ('{"n": ' + "9" * 5000 + "}", "2: has a whole number with too many digits to read"),
            (self.lines[1].replace('"kind"', '"kinds"'), "unknown 'kinds'"),
        ):
            with self.subTest(line=line[:20]):
                result = self.verify([self.lines[0], line, *self.lines[2:]])
                self.assertFalse(result["verified"])
                self.assertIn(reason, said(result))

    def test_how_deep_a_record_can_be_does_not_depend_on_the_version_of_python(self) -> None:
        # The record and its payload are two levels. Every hash of the log is right.
        for lists, problems in (
            (MAX_NESTING - 2, []),
            (MAX_NESTING - 1, ["line 2: nested too deeply to read"]),
            (600, ["line 2: nested too deeply to read"]),
        ):
            deep: list[Any] = []
            for _ in range(lists - 1):
                deep = [deep]
            entry = {"kind": "note", "request_id": None, "decision_digest": None, "payload": {"x": deep}}
            text = render_log(build_log("test", default_policy(), [entry]))
            with self.subTest(lists=lists):
                self.assertEqual([problem_line(p) for p in verify_log(text)["problems"]], problems)

    def test_an_empty_file_does_not_verify(self) -> None:
        for text in ("", "\n \n"):
            with self.subTest(text=text):
                self.assertEqual(said(verify_log(text)), "None: the file holds no record")

    def test_a_line_separator_inside_a_title_does_not_cut_the_record(self) -> None:
        requests = [{"id": "REQ-1", "title": "One\u2028two\u0085three\u2029 (synthetic)", "type": "ip"}]
        self.assertTrue(verify_log(render_log(build_decision_log(requests)))["verified"])

    def test_read_verified_log_returns_the_records_or_every_problem(self) -> None:
        self.assertEqual(read_verified_log(render_log(self.records), expected_head=self.head), self.records)
        with self.assertRaises(AuditTrailError) as caught:
            read_verified_log("\n".join(self.lines[1:]))
        self.assertGreater(len(caught.exception.problems), 1)

    def test_the_markdown_gives_the_verdict_and_the_limit(self) -> None:
        text = render_verification_markdown(self.verify(self.lines))
        self.assertIn("Verified: 25 records.", text)
        self.assertIn("Without an expected head", text)
        self.assertIn("The hashes are not signatures.", text)
        text = render_verification_markdown(self.verify(self.lines[1:], self.head))
        self.assertIn("Not verified: ", text)
        self.assertIn("(the same)", text)

    def test_a_check_without_the_head_does_not_say_that_the_file_is_the_one_written(self) -> None:
        last = {**self.records[-1], "payload": {**self.records[-1]["payload"], "binding_approver": "Nobody"}}
        del last["record_hash"]
        lines = [*self.lines[:-1], canonical_json({**last, "record_hash": canonical_digest(last)})]
        limit = (
            "a changed record passes once the hashes from there to the end are recomputed, and for the "
            "last record that is one hash."
        )
        written = "This check shows whether the file is the one that was written"
        text = render_verification_markdown(self.verify(lines))
        self.assertIn("Verified: 25 records.", text)
        self.assertIn(f"Without an expected head, {limit} Pass `--head`", text)
        self.assertNotIn("the one that was written", text)
        text = render_verification_markdown(self.verify(lines, self.head))
        self.assertIn("Not verified: 1 problem", text)
        self.assertIn(written, text)
        text = render_verification_markdown(self.verify(self.lines, self.head))
        self.assertIn(written, text)
        self.assertNotIn(limit, text)


class Cli(unittest.TestCase):
    def test_export_then_verify_with_the_printed_head(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, stdout, stderr = run_cli(["audit-trail", "export", "--out", tmp])
            self.assertEqual((code, stdout), (0, ""))
            log = Path(tmp) / "audit-trail.jsonl"
            head = log_head(build_decision_log(REQUESTS))
            self.assertIn(f"head: {head} (25 records)", stderr)
            code, stdout, _ = run_cli(["audit-trail", "verify", str(log), "--head", head, "--format", "json"])
            self.assertEqual((code, json.loads(stdout)["verified"]), (0, True))
            lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
            log.write_text("".join(lines[:5] + lines[6:]), encoding="utf-8")
            code, stdout, _ = run_cli(["audit-trail", "verify", str(log)])
        self.assertEqual(code, 2)
        self.assertIn("Not verified", stdout)

    def test_the_help_promises_no_more_than_the_commands_do(self) -> None:
        for argv, expected in (
            (["audit-trail", "export"], "the routing and who must approve under the rules"),
            (["audit-trail", "verify"], "some of them only with --head"),
            (["audit-trail", "verify"], "for the last record that is one hash"),
            (["board-pack"], "is checked without its head here: run 'audit-trail verify --head' on it first."),
        ):
            with self.subTest(argv=argv, expected=expected):
                code, stdout, _ = run_cli([*argv, "--help"])
                self.assertEqual(code, 0)
                # argparse breaks a line at a hyphen as well.
                text = " ".join(stdout.split()).replace("- ", "-")
                self.assertIn(expected, text)
                self.assertNotIn("approval decisions", text)
                self.assertNotIn("rewritten in full", text)

    def test_export_prints_the_log_without_out(self) -> None:
        code, stdout, _ = run_cli(["audit-trail", "export"])
        self.assertEqual((code, stdout), (0, render_log(build_decision_log(REQUESTS))))

    def test_invalid_requests_write_no_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "r.json"
            source.write_text('[{"id": "REQ-1", "title": "T", "value_band": ">1M"}]', encoding="utf-8")
            out = Path(tmp) / "out"
            code, stdout, _ = run_cli(["audit-trail", "export", "--input", str(source), "--out", str(out)])
            self.assertEqual((code, stdout, out.exists()), (2, "", False))

    def test_an_approval_that_is_used_for_nothing_is_named(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            approvals = Path(tmp) / "approvals.json"
            approvals.write_text(
                json.dumps({"REQ-9999": {"approved_by": "Approver A", "note": NOTE}}), encoding="utf-8"
            )
            code, stdout, stderr = run_cli(["audit-trail", "export", "--approvals", str(approvals)])
        self.assertEqual(code, 0)
        self.assertIn('"kind":"share_approval"', stdout)
        self.assertIn("note: approval for REQ-9999 is not used: no such request in the log", stderr)

    def test_what_verify_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            latin = Path(tmp) / "latin.jsonl"
            latin.write_bytes(b'{"a": "\xe4"}\n')
            for argv, message in (
                (["-"], "standard input is not read"),
                (["/nonexistent.jsonl"], "cannot read audit trail /nonexistent.jsonl"),
                ([str(latin)], "it is not UTF-8 text"),
                ([str(latin), "--head", "ABC"], "--head: expected 64 lower-case hex digits"),
            ):
                with self.subTest(argv=argv):
                    code, stdout, stderr = run_cli(["audit-trail", "verify", *argv])
                    self.assertEqual((code, stdout), (2, ""))
                    self.assertIn(message, stderr)


if __name__ == "__main__":
    unittest.main()
