import argparse
import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from legal_function_os.board_pack import build_board_pack, render_markdown
from legal_function_os.canonical import canonical_digest
from legal_function_os.cli import command_parser, legacy_parser
from legal_function_os.mcp_server import triage_requests
from legal_function_os.policy import default_policy, parse_policy
from legal_function_os.rules import decide
from legal_function_os.shared_space import (
    BINDING_NOTES,
    SHARE_FIELDS,
    build_shared_space,
    share_digest,
)
from tests.test_policy import run_cli

ROOT = Path(__file__).resolve().parents[1]
VECTOR = json.loads(
    (ROOT / "contracts" / "digest-test-vector.v1.json").read_text(encoding="utf-8")
)


def request(request_id="REQ-1", **overrides):
    base = {"id": request_id, "title": "DPA für neuen Subprozessor", "type": "dpa", "description": "Neuer Auftragsverarbeiter.", "facts": ["Vendor: HelpDeskCo"], "deadline": "2026-08-01"}
    base.update(overrides)
    return base


UNBOUND = {"approved_by": "GC", "note": "Statusfreigabe geprüft, keine vertraulichen Details enthalten."}
APPROVAL = {**UNBOUND, "share_digest": share_digest(request())}


class SharedSpaceTests(unittest.TestCase):
    def test_unapproved_requests_expose_nothing_but_identity(self):
        entry = build_shared_space([request()], approvals={})["entries"][0]
        self.assertFalse(entry["shared"])
        self.assertIsNone(entry["owner_queue"])
        self.assertIsNone(entry["sla_response_hours"])

    def test_documented_approval_shares_requester_safe_fields(self):
        entry = build_shared_space([request()], approvals={"REQ-1": APPROVAL})["entries"][0]
        self.assertTrue(entry["shared"])
        self.assertEqual(entry["status"], "in_review")
        self.assertEqual(entry["next_update_due"], "2026-08-01")

    def test_short_note_does_not_count_as_documented(self):
        space = build_shared_space([request()], approvals={"REQ-1": {"approved_by": "GC", "note": "ok"}})
        self.assertFalse(space["entries"][0]["shared"])

    def test_internal_fields_never_leak(self):
        payload = json.dumps(build_shared_space([request()], approvals={"REQ-1": APPROVAL}))
        for forbidden in ("rationale", "escalations", "approval_chain", "external_counsel", '"risk"'):
            self.assertNotIn(forbidden, payload)

    def test_external_action_stays_blocked(self):
        space = build_shared_space([request()], approvals={"REQ-1": APPROVAL})
        self.assertFalse(space["external_action_allowed"])
        self.assertEqual(space["schema"], "legal-function-os.shared-space.v1")


def entry_for(approval, item=None, policy=None):
    item = request() if item is None else item
    return build_shared_space([item], {"REQ-1": approval}, policy=policy)["entries"][0]


class ApprovalBindingTests(unittest.TestCase):
    """An approval releases the request as it was when the approval was given (ADR 0016)."""

    STALE = (
        "approval does not match the current digest: the request, the policy or the rules "
        "differ from what was approved"
    )
    UNVERIFIABLE = "approval records no digest; approve again against the current digest"
    RELEASED = ("status", "owner_queue", "sla_response_hours", "next_update_due", "requester_action")

    def assert_withheld(self, entry, binding, note):
        self.assertFalse(entry["shared"])
        self.assertEqual([entry[field] for field in self.RELEASED], [None] * 5)
        self.assertEqual((entry["approval_binding"], entry["approval_note"]), (binding, note))

    def test_the_vector_is_met(self):
        policy = parse_policy(VECTOR["policy"])
        for sample in VECTOR["requests"]:
            with self.subTest(sample["request"]["id"]):
                self.assertEqual(
                    canonical_digest(sample["share_digest_input"]), sample["share_digest"]
                )
                self.assertEqual(share_digest(sample["request"], policy), sample["share_digest"])

    def test_a_matching_digest_releases_the_entry(self):
        entry = entry_for(APPROVAL)
        self.assertTrue(entry["shared"])
        self.assertEqual((entry["approval_binding"], entry["approval_note"]), ("matches", None))

    def test_only_a_blocker_or_a_missed_service_level_reads_as_blocked(self):
        # The status rule is not part of decide(), so the recorded decisions do not show a
        # change of it. An approval released the entry as it reads now, so a change needs a
        # new RULES_VERSION all the same (ADR 0016, Decision 3).
        for fields, risk, status in (
            ({"uncapped_liability": True}, "HIGH", "in_review"),
            ({"value_band": ">1m", "urgency": "high"}, "HIGH", "in_review"),
            ({}, "LOW", "in_review"),
            ({"urgency": "blocker"}, "LOW", "blocked"),
            ({"sla_breached": True}, "LOW", "blocked"),
        ):
            with self.subTest(fields):
                item = request(**fields)
                self.assertEqual(decide(item).risk, risk)
                entry = entry_for({**UNBOUND, "share_digest": share_digest(item)}, item)
                self.assertEqual((entry["shared"], entry["status"]), (True, status))

    def test_an_approval_does_not_cover_a_request_that_grew(self):
        # An approval of a request below EUR 50,000 used to release it above EUR 1 million.
        small = request(value_band="<50k")
        approval = {**UNBOUND, "share_digest": share_digest(small)}
        self.assertTrue(entry_for(approval, small)["shared"])
        grown = request(value_band=">1m", uncapped_liability=True)
        self.assert_withheld(entry_for(approval, grown), "stale", self.STALE)

    def test_everything_an_entry_releases_is_covered(self):
        for change in (
            {"title": "Another title"},
            {"type": "dispute"},
            {"urgency": "blocker"},
            {"sla_breached": True},
            {"deadline": "2026-08-02"},
            {"deadline": None},
            {"awaiting_business_input": True},
        ):
            with self.subTest(change):
                self.assert_withheld(entry_for(APPROVAL, request(**change)), "stale", self.STALE)
        moved = copy.deepcopy(default_policy().to_dict())
        moved["routing"]["by_type"]["dpa"] = "Another queue"
        self.assert_withheld(entry_for(APPROVAL, policy=parse_policy(moved)), "stale", self.STALE)

    def test_the_request_fields_an_entry_reads_are_the_ones_the_digest_covers(self):
        # Beside the fields decide() reads. A field released later has to join SHARE_FIELDS.
        self.assertEqual(SHARE_FIELDS, ("awaiting_business_input", "deadline"))
        sample = VECTOR["requests"][0]
        self.assertEqual(set(sample["share_digest_input"]["released"]), set(SHARE_FIELDS))

        class Recorder(dict):
            read = set()

            def get(self, key, default=None):
                self.read.add(key)
                return super().get(key, default)

            def __getitem__(self, key):
                self.read.add(key)
                return super().__getitem__(key)

        item = Recorder(request())
        self.assertTrue(entry_for(APPROVAL, item)["shared"])
        covered = {*SHARE_FIELDS, *sample["decision_digest_input"]["request"]}
        self.assertEqual(Recorder.read - covered, set())

    def test_what_an_entry_does_not_release_leaves_the_approval_alone(self):
        for change in ({"description": "Reworded."}, {"facts": []}, {"x_note": "internal"}):
            self.assertTrue(entry_for(APPROVAL, request(**change))["shared"], change)
        # Left out and false are the same fact.
        self.assertTrue(entry_for(APPROVAL, request(awaiting_business_input=False))["shared"])

    def test_an_approval_without_a_digest_is_withheld(self):
        for approval in (UNBOUND, {**UNBOUND, "share_digest": None}, {**UNBOUND, "share_digest": ""}):
            self.assert_withheld(entry_for(approval), "unverifiable", self.UNVERIFIABLE)

    def test_an_approval_that_is_not_documented_is_no_approval(self):
        for approval in (None, {}, {**APPROVAL, "note": "ok"}, {**APPROVAL, "approved_by": " "}):
            self.assert_withheld(entry_for(approval), None, None)
        # A null name used to count as the text "None" and released the entry.
        for approved_by in (None, False, [], 7):
            self.assert_withheld(entry_for({**APPROVAL, "approved_by": approved_by}), None, None)
        for note in (None, [APPROVAL["note"]], {"text": APPROVAL["note"]}):
            self.assert_withheld(entry_for({**APPROVAL, "note": note}), None, None)

    def test_a_name_and_a_note_are_documented_by_what_a_reader_sees(self):
        def released(**fields):
            return entry_for({**APPROVAL, **fields})["shared"]

        # Twenty characters are enough and nineteen are not, and white space cannot fill up.
        twenty = "abcdefghij klmnopqrs"
        self.assertEqual(len(twenty), 20)
        for note, enough in (
            (twenty, True),
            (twenty[:-1], False),
            (f"  {twenty[:-1]}\n", False),
            ("abcdefghij" + " " * 10, False),
            ("abcdefghij  \t\n klmnopqr", False),
            ("abcdefghij  \t\n klmnopqrs", True),
        ):
            with self.subTest(note):
                self.assertEqual(released(note=note), enough)
        # A name or a note of characters nobody sees released the entry with nobody named.
        unseen = "\u200b\ufeff\u2060\u3164\u00ad\x00\x1f\x85\u0891\u2800\ufffc\ue000\U0010fffd\U000e0020"
        for hidden in unseen:
            with self.subTest(f"U+{ord(hidden):04X}"):
                for name in (hidden, f" {hidden * 3} "):
                    self.assert_withheld(entry_for({**APPROVAL, "approved_by": name}), None, None)
                for note in (hidden * 20, "ok" + hidden * 18, twenty[:-1] + hidden):
                    self.assert_withheld(entry_for({**APPROVAL, "note": note}), None, None)
                self.assertTrue(released(approved_by=f"K{hidden}", note=twenty + hidden))
        self.assertTrue(released(approved_by="K"))

    def test_the_summary_counts_what_is_withheld_and_why(self):
        requests = [request(f"REQ-{n}") for n in range(1, 6)]
        approvals = {
            "REQ-1": {**UNBOUND, "share_digest": share_digest(requests[0])},
            "REQ-2": {**UNBOUND, "share_digest": share_digest(requests[0])},
            "REQ-3": UNBOUND,
            "REQ-4": {"approved_by": "GC", "note": "ok"},
        }
        space = build_shared_space(requests, approvals)
        summary = {
            "total": 5,
            "shared": 1,
            "withheld": 4,
            "approval_stale": 1,
            "approval_unverifiable": 1,
        }
        self.assertEqual(space["summary"], summary)
        pack = build_board_pack(requests, approvals=approvals)
        self.assertEqual(pack.to_dict()["share_approvals"], summary)
        markdown = render_markdown(pack)
        self.assertIn("## Share approvals\n", markdown)
        self.assertIn("**1** of 5 requests released", markdown)
        self.assertIn(
            "\n- **1** approval does not match the current digest · **1** approval records no digest\n",
            markdown,
        )
        # What to do is right for a value that changed and for a digest of another policy.
        withheld = (
            "- Such a request is withheld until it is approved again against its current digest, "
            "the one `legal-function-os triage` prints under the policy of this pack\n"
        )
        self.assertIn(withheld, markdown)
        # Each of the two alone is followed by what to do.
        for request_id in ("REQ-2", "REQ-3"):
            alone = build_board_pack(requests, approvals={request_id: approvals[request_id]})
            self.assertIn(withheld, render_markdown(alone))
        released = render_markdown(
            build_board_pack(requests[:1], approvals={"REQ-1": approvals["REQ-1"]})
        )
        self.assertNotIn(withheld, released)
        self.assertIn(
            "\n- **0** approvals do not match the current digest · **0** approvals record no digest\n",
            released,
        )

    def test_the_records_quote_the_notes_the_entries_show(self):
        self.assertEqual(
            BINDING_NOTES, {"matches": None, "stale": self.STALE, "unverifiable": self.UNVERIFIABLE}
        )
        record = "docs/adr/0016-digests-and-share-approvals.md"
        for name, quote in (("docs/CLI.md", '"'), ("CHANGELOG.md", '"'), (record, " | ")):
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            for note in (self.STALE, self.UNVERIFIABLE):
                with self.subTest(name, note=note):
                    self.assertIn(f"{quote}{note}{quote}", text)

    def test_the_board_pack_counts_share_approvals_only_when_it_is_given_some(self):
        pack = build_board_pack([request()])
        self.assertIsNone(pack.to_dict()["share_approvals"])
        self.assertNotIn("Share approvals", render_markdown(pack))

    def test_the_output_shows_neither_a_digest_nor_who_approved(self):
        # A requester could guess internal values and compare digests.
        old = {**UNBOUND, "share_digest": "0" * 64}
        for approval in (APPROVAL, UNBOUND, old):
            text = json.dumps(build_shared_space([request()], {"REQ-1": approval}), ensure_ascii=False)
            self.assertIsNone(re.search(r"[0-9a-f]{64}", text))
            self.assertNotIn("GC", text)
            self.assertNotIn("Statusfreigabe", text)

    def test_the_values_of_v1_are_unchanged(self):
        # ADR 0011, amended by ADR 0016: fields are added, and none is renamed or removed.
        space = build_shared_space([request()], {"REQ-1": APPROVAL})
        self.assertEqual(
            {key: space["entries"][0][key] for key in list(space["entries"][0])[:8]},
            {
                "request_id": "REQ-1",
                "title": "DPA für neuen Subprozessor",
                "shared": True,
                "status": "in_review",
                "owner_queue": "Privacy",
                "sla_response_hours": 16,
                "next_update_due": "2026-08-01",
                "requester_action": "Keine Aktion erforderlich.",
            },
        )
        self.assertEqual(
            space["share_gate"], "Documented approval (name + note >= 20 chars) required per request."
        )
        self.assertEqual(
            set(space),
            {"schema", "period", "entries", "summary", "share_gate", "external_action_allowed"}
            | {"approval_binding_rule"},
        )
        self.assertIn("share digest", space["approval_binding_rule"])


class ShareApprovalCommands(unittest.TestCase):
    def write(self, folder, name, value):
        path = Path(folder) / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return str(path)

    def test_the_digest_triage_prints_is_the_one_an_approval_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.write(tmp, "requests.json", [request()])
            code, stdout, _ = run_cli(["triage", "--input", log, "--format", "json"])
            self.assertEqual(code, 0)
            printed = json.loads(stdout)["share_digests"]
            self.assertEqual(printed, {"REQ-1": APPROVAL["share_digest"]})
            code, stdout, _ = run_cli(["triage", "--input", log])
            self.assertEqual(stdout.count(printed["REQ-1"]), 1)
            self.assertIn("records the share digest as `share_digest`", stdout)
            both = self.write(tmp, "both.json", [request(), request("REQ-2")])
            code, stdout, _ = run_cli(["triage", "--input", both, "--id", "REQ-1", "--format", "json"])
            self.assertEqual((code, json.loads(stdout)["share_digests"]), (0, printed))
            self.assertEqual(triage_requests([request()])["share_digests"], printed)

            approvals = self.write(tmp, "approvals.json", {"REQ-1": {**UNBOUND, "share_digest": printed["REQ-1"]}})
            space = Path(tmp) / "space.json"
            flags = ["--quiet", "--shared-space-output", str(space), "--approvals", approvals]
            code, _, stderr = run_cli(["--input", log, *flags, "--out", tmp])
            self.assertEqual((code, stderr), (0, ""))
            self.assertTrue(json.loads(space.read_text(encoding="utf-8"))["entries"][0]["shared"])
            pack = json.loads((Path(tmp) / "board-pack.json").read_text(encoding="utf-8"))
            self.assertEqual(pack["share_approvals"]["shared"], 1)

            # The request changes, the approval file does not.
            changed = self.write(tmp, "requests.json", [request(value_band=">1m")])
            code, _, stderr = run_cli(["--input", changed, *flags])
            self.assertEqual(code, 0)
            self.assertIn(f"note: REQ-1 is withheld: {ApprovalBindingTests.STALE}\n", stderr)
            entry = json.loads(space.read_text(encoding="utf-8"))["entries"][0]
            self.assertEqual((entry["shared"], entry["approval_binding"]), (False, "stale"))

    def test_under_a_policy_of_its_own_an_approval_records_the_digest_of_that_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            [sample] = [s for s in VECTOR["requests"] if s["request"]["id"] == "REQ-2001"]
            log = self.write(tmp, "requests.json", [sample["request"]])
            applied = ["--input", log, "--policy", self.write(tmp, "policy.json", VECTOR["policy"])]
            expected = {"REQ-2001": sample["share_digest"]}
            code, stdout, _ = run_cli(["triage", *applied, "--format", "json"])
            self.assertEqual((code, json.loads(stdout)["share_digests"]), (0, expected))
            result = triage_requests([sample["request"]], policy=VECTOR["policy"])
            self.assertEqual(result["share_digests"], expected)

            approval = {**UNBOUND, "share_digest": sample["share_digest"]}
            approvals = ["--approvals", self.write(tmp, "approvals.json", {"REQ-2001": approval})]
            code, stdout, _ = run_cli(["board-pack", *applied, *approvals, "--format", "json"])
            self.assertEqual((code, json.loads(stdout)["share_approvals"]["shared"]), (0, 1))
            space = Path(tmp) / "space.json"
            code, _, _ = run_cli(["--quiet", *applied, *approvals, "--shared-space-output", str(space)])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(space.read_text(encoding="utf-8"))["entries"][0]["shared"])

    def test_triage_and_the_command_that_reads_the_approvals_need_the_same_policy(self):
        # Nothing changed since the approval, so the note must not say that it did.
        with tempfile.TemporaryDirectory() as tmp:
            log = ["--input", self.write(tmp, "requests.json", [request(), request("REQ-2")])]
            own = ["--policy", self.write(tmp, "policy.json", {**default_policy().to_dict(), "name": "Own"})]
            space = Path(tmp) / "space.json"

            def entries(digests, *policy):
                approvals = {key: {**UNBOUND, "share_digest": value} for key, value in digests.items()}
                path = self.write(tmp, "approvals.json", approvals)
                code, _, stderr = run_cli(
                    ["--quiet", *log, *policy, "--approvals", path, "--shared-space-output", str(space)]
                )
                self.assertEqual(code, 0)
                read = json.loads(space.read_text(encoding="utf-8"))["entries"]
                return [entry["approval_binding"] for entry in read], stderr

            def printed(*policy):
                _, stdout, _ = run_cli(["triage", *log, *policy, "--format", "json"])
                return json.loads(stdout)["share_digests"]

            withheld = f"is withheld: {ApprovalBindingTests.STALE}\n"
            for taken, read in ((printed(), own), (printed(*own), [])):
                bindings, stderr = entries(taken, *read)
                self.assertEqual(bindings, ["stale", "stale"])
                self.assertEqual(stderr.count(withheld), 2)
            self.assertEqual(entries(printed(*own), *own)[0], ["matches", "matches"])
            # The digest of another request does not match either.
            digests = printed()
            bindings, stderr = entries({"REQ-1": digests["REQ-1"], "REQ-2": digests["REQ-1"]})
            self.assertEqual(bindings, ["matches", "stale"])
            self.assertEqual(stderr, f"note: REQ-2 {withheld}")

    def test_the_help_says_which_digest_an_approval_records(self):
        def approvals_help(parser):
            [action] = [a for a in parser._actions if "--approvals" in a.option_strings]
            return action.help

        [commands] = [
            a for a in command_parser()._actions if isinstance(a, argparse._SubParsersAction)
        ]
        board_pack = approvals_help(commands.choices["board-pack"])
        for text in (board_pack, approvals_help(legacy_parser())):
            self.assertIn("prints for the request with the same --policy", text)
            self.assertIn("a note of at least 20 visible characters", text)
        self.assertIn("released, not matching the current digest, or without a digest", board_pack)
        self.assertIn("the documented share approvals of requests in the log", board_pack)
        self.assertIn("not counted is named on standard error", board_pack)

    def test_the_approvals_file_in_the_docs_releases_the_bundled_request(self):
        docs = (ROOT / "docs" / "CLI.md").read_text(encoding="utf-8")
        [example] = re.findall(r"```json\n(.*?)```", docs.split("### Share approvals", 1)[1], re.S)
        with tempfile.TemporaryDirectory() as tmp:
            approvals = self.write(tmp, "approvals.json", json.loads(example))
            code, stdout, stderr = run_cli(["board-pack", "--approvals", approvals, "--format", "json"])
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(json.loads(stdout)["share_approvals"]["shared"], 1)

    def test_the_board_pack_command_counts_the_approvals_it_is_given(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = self.write(tmp, "requests.json", [request(), request("REQ-2")])
            approvals = self.write(tmp, "approvals.json", {"REQ-1": APPROVAL, "REQ-2": UNBOUND})
            code, stdout, stderr = run_cli(
                ["board-pack", "--input", log, "--approvals", approvals, "--format", "json"]
            )
            self.assertEqual(code, 0)
            self.assertIn(f"note: REQ-2 is withheld: {ApprovalBindingTests.UNVERIFIABLE}\n", stderr)
            counts = json.loads(stdout)["share_approvals"]
            self.assertEqual((counts["shared"], counts["approval_unverifiable"]), (1, 1))

    def test_an_approval_that_is_used_for_nothing_is_named(self):
        full = {**UNBOUND, "share_digest": "0" * 64}
        with tempfile.TemporaryDirectory() as tmp:
            log = self.write(tmp, "requests.json", [request(), request("REQ-2"), request("REQ-3")])
            approvals = self.write(tmp, "approvals.json", {
                "REQ-1": {**APPROVAL, "note": "Status is fine."},
                "REQ-2": {**APPROVAL, "approved_by": "\u200b"},
                "REQ-9": full,
                "REQ-3 ": full,
                "REQ-8\nnote: \ud800": {},
                "REQ-7\nnote: \ud800": {"note": "ok"},
                "REQ-3": None,
                "REQ-6": None,
                "REQ-5": "",
            })
            short = "it needs a name and a note of at least 20 visible characters"
            unknown = "no such request in the log"
            expected = [
                f"note: approval for REQ-1 is not used: {short}",
                f"note: approval for REQ-2 is not used: {short}",
                f"note: approval for REQ-9 is not used: {unknown}",
                f'note: approval for "REQ-3\\u0020" is not used: {unknown}',
                f'note: approval for "REQ-7\\nnote: \\\\ud800" is not used: {unknown}',
            ]
            space = str(Path(tmp) / "space.json")
            read = ["--input", log, "--approvals", approvals]
            for command in (["board-pack", *read], ["--quiet", *read, "--shared-space-output", space]):
                with self.subTest(command[0]):
                    code, _, stderr = run_cli(command)
                    self.assertEqual((code, stderr.splitlines()), (0, expected))
            counts = json.loads(Path(space).read_text(encoding="utf-8"))["summary"]
        self.assertEqual(
            counts,
            {"total": 3, "shared": 0, "withheld": 3, "approval_stale": 0, "approval_unverifiable": 0},
        )

    def test_an_empty_path_is_not_taken_for_no_approvals(self):
        # As from a shell variable that is not set. The pack used to leave the section out, and
        # the all-in-one command withheld every entry without a word.
        code, stdout, said = run_cli(["board-pack", "--approvals", ""])
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("cannot read approvals", said)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            for more in ([], ["--shared-space-output", str(Path(tmp) / "space.json")]):
                with self.subTest(more):
                    code, stdout, stderr = run_cli(["--out", str(out), "--approvals", "", *more])
                    self.assertEqual((code, stdout, stderr), (2, "", said))
                    self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_a_digest_that_cannot_be_one_is_refused_before_anything_is_written(self):
        # A shortened digest, for example, would read as an approval of something else.
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            digest = APPROVAL["share_digest"]
            shortened, longer = digest[:12], digest + "0"
            for value in ("abc", " ", 5, 0, False, [], digest.upper(), shortened, longer, digest + "\n"):
                approvals = self.write(tmp, "approvals.json", {"REQ-1": {**UNBOUND, "share_digest": value}})
                with self.subTest(value):
                    code, _, stderr = run_cli(
                        ["board-pack", "--approvals", approvals, "--out", str(out)]
                    )
                    self.assertEqual(code, 2)
                    self.assertIn("REQ-1: share_digest: expected 64 lower-case hex digits", stderr)
                    self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
