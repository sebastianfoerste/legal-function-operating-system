"""Files a command cannot read, and outputs it cannot write, end in words and status 2."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from legal_function_os import bundled, mcp_server
from legal_function_os.bundled import (
    MAX_DIGITS,
    MAX_NESTING,
    JsonLimitError,
    RepeatedKeyError,
    bundled_path,
    check_limits,
    parse_json,
    repeated_keys,
    unwritable,
)
from legal_function_os.policy import default_policy
from legal_function_os.raas_cli import main as raas_main
from legal_function_os.validation import validate_requests
from tests.test_policy import run_cli

TOO_LONG = "has a whole number with too many digits to read"
TOO_DEEP = "nested too deeply to read"
SCENARIOS = str(bundled_path("capacity_scenarios.json"))
EVENTS = str(bundled_path("service_events.json"))
CONFIG = str(bundled_path("outcome_config.json"))


def nested(levels: int) -> str:
    return "[" * levels + "]" * levels


# What no command reads in a JSON file, as the value of a key, and why.
UNREADABLE = {
    "digits": ("9" * (MAX_DIGITS + 1), TOO_LONG),
    "minus": ("-" + "9" * (MAX_DIGITS + 1), TOO_LONG),
    "deep": (nested(100_000), TOO_DEEP),
    "deeper than some versions read": (nested(3_000), TOO_DEEP),
    # The one value that every version reads: the last, and nothing says that there was another.
    "repeated key": ('1, "x_note": 2', "the key 'x_note' is given more than once"),
    "repeated key inside": ('{"a": 1, "b": {"c": 1, "c": 1}}', "x_note: b: the key 'c' is given more than once"),
}
# Every option that takes a JSON file: how the command names the file, and the command.
READERS = {
    "triage requests": ("{path}", ["triage", "--input", "{path}"]),
    "board-pack requests": ("{path}", ["board-pack", "--input", "{path}"]),
    "validate requests": ("{path}", ["validate", "--input", "{path}"]),
    "all-in-one requests": ("{path}", ["--input", "{path}"]),
    "triage policy": ("{path}", ["triage", "--policy", "{path}"]),
    "policy show": ("{path}", ["policy", "show", "--policy", "{path}"]),
    "all-in-one policy": ("{path}", ["--policy", "{path}"]),
    "approvals": ("approvals {path}", ["board-pack", "--approvals", "{path}"]),
    "all-in-one approvals": (
        "approvals {path}", ["--shared-space-output", "{out}/s.json", "--approvals", "{path}"]
    ),
    "questions": ("{path}", ["intake-page", "--questions", "{path}"]),
    "guidance": ("{path}", ["intake-page", "--guidance", "{path}"]),
    "messages": ("{path}: line 1", ["message-drafts", "--input", "{path}"]),
    "agreements": ("DPA documents {path}", ["dpa-review", "--input", "{path}"]),
    "all-in-one agreements": (
        "DPA documents {path}", ["--dpa-input", "{path}", "--dpa-output", "{out}/d.json"]
    ),
    "scenarios": ("capacity scenarios {path}", ["capacity", "--scenarios", "{path}"]),
    "events": ("service event ledger {path}", ["control-tower", "--events", "{path}"]),
    "config": ("outcome configuration {path}", ["control-tower", "--config", "{path}"]),
}
SIDE_READERS = {
    "all-in-one scenarios": (
        "Invalid capacity simulation input: {path}",
        ["--capacity-scenarios", "{path}", "--capacity-output", "{out}"],
    ),
    "all-in-one events": (
        "Invalid outcome control tower input: {path}",
        ["--events-input", "{path}", "--outcome-config", CONFIG, "--outcome-output", "{out}"],
    ),
    "all-in-one config": (
        "Invalid outcome control tower input: {path}",
        ["--events-input", EVENTS, "--outcome-config", "{path}", "--outcome-output", "{out}"],
    ),
}


def run_raas(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = raas_main(argv)
    return code, out.getvalue(), err.getvalue()


class ReadingTests(unittest.TestCase):
    def test_the_limits_are_the_same_in_every_version(self) -> None:
        check_limits(10 ** (MAX_DIGITS - 1))
        check_limits([{"a": -(10 ** (MAX_DIGITS - 1))}, True, None, 1.5, "9" * 5000])
        for value in (10**MAX_DIGITS, -(10**MAX_DIGITS), [{"a": [10**MAX_DIGITS]}]):
            with self.assertRaisesRegex(JsonLimitError, TOO_LONG):
                check_limits(value)
        self.assertEqual(json.dumps(parse_json(nested(MAX_NESTING))), nested(MAX_NESTING))
        with self.assertRaisesRegex(JsonLimitError, TOO_DEEP):
            parse_json(nested(MAX_NESTING + 1))
        with self.assertRaisesRegex(JsonLimitError, TOO_DEEP):
            parse_json('{"a":' * (MAX_NESTING + 1) + "1" + "}" * (MAX_NESTING + 1))
        with self.assertRaises(json.JSONDecodeError):
            parse_json("{")
        # What a version's own reader refuses is worded the same, whatever its words are.
        for raised, words in ((RecursionError("x"), TOO_DEEP), (ValueError("x"), TOO_LONG)):
            with mock.patch.object(bundled.json, "loads", side_effect=raised):
                with self.assertRaisesRegex(JsonLimitError, words):
                    parse_json("1")

    def test_a_key_given_more_than_once_is_found_with_its_place(self) -> None:
        for text, places in (
            ('{"a": 1, "b": [{"a": 1}, {"a": 1}], "c": {"a": 1}}', []),
            ("[1, null]", []),
            ('{"a": 1, "a": 1}', ["the key 'a'"]),
            ('{"a": 1, "a": 2, "a": 3}', ["the key 'a'"]),
            ('[[], [{"a": {"b": 1, "c": 2, "b": 3}}]]', ["entry 2 1: a: the key 'b'"]),
            # Counted from 1 and named after the list, as the other messages on such a file do.
            ('{"agents": [{}, {"id": 1, "id": 2, "types": [{"a": {"b": 1, "b": 2}}]}]}',
             ["agent 2: the key 'id'", "agent 2: type 1: a: the key 'b'"]),
            ('{"a": {"b": 1, "b": 2}, "c": 1, "\\u0063": {"": 1, "": 2}}',
             ["the key 'c'", "a: the key 'b'", "c: the key ''"]),
        ):
            with self.subTest(text):
                self.assertEqual(repeated_keys(text), [f"{place} is given more than once" for place in places])
        self.assertEqual(repeated_keys(nested(MAX_NESTING)), [])

    def test_every_pair_of_an_object_can_be_read(self) -> None:
        text = '[{"a": 1, "b": {"c": [1], "c": null}, "a": "\u00fc"}, {}]'
        value = parse_json(text, every_pair=True)
        self.assertEqual(value, [{"a": "\u00fc", "b": {"c": None}}, {}])
        self.assertEqual([key for key, _value in value[0].items()], ["a", "b", "a"])
        self.assertEqual(json.dumps(value, ensure_ascii=False), text)
        # The value that another one under its key would hide is held to the limits as well.
        deep = f'{{"a": {nested(MAX_NESTING)}, "a": 1}}'
        for read in (lambda: parse_json(deep), lambda: parse_json(deep, every_pair=True), lambda: repeated_keys(deep)):
            with self.assertRaisesRegex(JsonLimitError, TOO_DEEP):
                read()

    def test_a_text_with_a_repeated_key_is_not_read_unless_every_pair_is_asked_for(self) -> None:
        once = '[{"a": 1, "b": {"a": 1}}, {"a": 1}]'
        self.assertEqual(parse_json(once), [{"a": 1, "b": {"a": 1}}, {"a": 1}])
        self.assertIs(type(parse_json(once)[0]), dict)
        # Keys are compared as they read, and the same value twice is no exception.
        for text, problems in (
            ('{"a": 1, "\\u0061": 1}', ["the key 'a' is given more than once"]),
            ('[{}, {"a": [{"b": 1, "b": 2}]}]', ["request 2: a 1: the key 'b' is given more than once"]),
        ):
            with self.subTest(text), self.assertRaises(RepeatedKeyError) as caught:
                parse_json(text, entry="request")
            self.assertEqual(caught.exception.problems, problems)
        # Many of them are all kept, and the message names the first five.
        with self.assertRaises(RepeatedKeyError) as caught:
            parse_json("[" + ", ".join(['{"a": 1, "a": 2}'] * 7) + "]")
        self.assertEqual(len(caught.exception.problems), 7)
        self.assertEqual(str(caught.exception).count("the key 'a'"), 5)
        self.assertTrue(str(caught.exception).endswith("entry 5: the key 'a' is given more than once; and 2 more"))
        self.assertTrue(str(RepeatedKeyError(*"abcde")).endswith("; e"))

    def test_a_value_given_twice_lowers_no_approval(self) -> None:
        # Until 0.5.3 the last one counted: one reviewer approved instead of four, up to the board.
        request = {"id": "R-1", "title": "T", "type": "commercial_contract", "value_band": ">1m"}
        policy = default_policy().to_dict()
        approvals = '{"R-1": {"approved_by": "A", "approved_by": "B"}, "R-1": {}}'
        with tempfile.TemporaryDirectory() as tmp:
            path, out = Path(tmp) / "file.json", Path(tmp) / "out"
            for argv, text, problems in (
                (["triage", "--input"], json.dumps([{}, request])[:-2] + ', "value_band": "<50k"}]',
                 ["request 2: the key 'value_band'"]),
                (["triage", "--policy"],
                 json.dumps(policy).replace('"board_note_from"', '"board_note_from": ">1m", "board_note_from"'),
                 ["approval: the key 'board_note_from'"]),
                (["board-pack", "--out", str(out), "--approvals"], approvals, ["the key 'R-1'"]),
                (["dpa-review", "--out", str(out), "--input"], '[{"id": "D-1", "id": "D-2"}]',
                 ["agreement 1: the key 'id'"]),
                (["capacity", "--out", str(out), "--scenarios"], '[{}, {"name": "a", "name": "b"}]',
                 ["scenario 2: the key 'name'"]),
                (["--out", str(out), "--capacity-output", str(out), "--capacity-scenarios"],
                 '[{}, {"name": "a", "name": "b"}]', ["scenario 2: the key 'name'"]),
            ):
                path.write_text(text, encoding="utf-8")
                with self.subTest(argv[0], problems=problems):
                    code, stdout, stderr = run_cli([*argv, str(path)])
                    self.assertEqual((code, stdout, out.exists()), (2, "", False))
                    for problem in problems:
                        self.assertIn(f"{path}: {problem} is given more than once", stderr)
        text = json.dumps([request])[:-2] + ', "value_band": "<50k"}]'
        with mock.patch("sys.stdin", io.StringIO(text)):
            code, stdout, stderr = run_cli(["validate", "--input", "-"])
        self.assertEqual((code, stdout), (2, ""))
        self.assertIn("standard input: request 1: the key 'value_band' is given more than once", stderr)

    def test_the_place_of_a_repeated_key_is_readable_and_short(self) -> None:
        twice = '{"a": 1, "a": 2}'
        # A name that would write to the terminal or start a line of its own is spelled out.
        for name, shown in (("x\x1b[2J", '"x\\u001b[2J"'), ("x\nerror: y", '"x\\nerror: y"'), ("x_note", "x_note")):
            with self.subTest(name):
                text = f"{{{json.dumps(name)}: {twice}}}"
                self.assertEqual(repeated_keys(text), [f"{shown}: the key 'a' is given more than once"])
        # Long names, deep down and many times: each problem would repeat all of them.
        many = "[" + ", ".join([twice] * 1000) + "]"
        for start, end in ((f'{{"{"n" * 1000}": ' * 400, "}" * 400), ("[" * 400, "]" * 400)):
            with self.subTest(start[:5]):
                problems = repeated_keys(start + many + end)
                self.assertEqual(len(problems), 1000)
                self.assertLess(max(map(len, problems)), 300)
                self.assertIn("...", problems[0])  # a place that is cut says so

    def test_a_caller_deep_in_the_stack_gets_an_answer_too(self) -> None:
        text = '{"a":' * 480 + '{"b": 1, "b": 2}' + "}" * 480

        def deeper(frames: int) -> str:
            if frames:
                return deeper(frames - 1)
            with self.assertRaises(JsonLimitError) as caught:
                parse_json(text)
            return str(caught.exception)

        self.assertIn("the key 'b' is given more than once", deeper(0))
        self.assertIn(deeper(700), (TOO_DEEP, deeper(0)))

    def test_a_command_that_lists_its_problems_gives_each_repeated_key_a_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "file.json"
            path.write_text('{"x_a": 1, "x_a": 2, "x_b": 1, "x_b": 2}', encoding="utf-8")
            for argv, where in (
                (["policy", "show", "--policy"], ""),
                (["agents", "show", "--registry"], ""),
                (["intake-page", "--questions"], ""),
                (["intake-page", "--guidance"], ""),
                (["message-drafts", "--input"], "line 1: "),
            ):
                with self.subTest(argv):
                    lines = run_cli([*argv, str(path)])[2].splitlines()
                    for key in ("x_a", "x_b"):
                        self.assertIn(f"error: {path}: {where}the key '{key}' is given more than once", lines)

    def test_every_command_names_the_file_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path, out = Path(tmp) / "file.json", Path(tmp) / "out"
            for kind, (value, reason) in UNREADABLE.items():
                path.write_text(f'{{"x_note": {value}}}', encoding="utf-8")
                for reader, (named, argv) in {**READERS, **SIDE_READERS}.items():
                    # --out makes sure that the command would have written something.
                    argv = [part.format(path=path, out=out) for part in (*argv, "--out", "{out}")]
                    if argv[0] in ("triage", "validate"):
                        argv = argv[:-2]
                    with self.subTest(reader, kind=kind):
                        code, stdout, stderr = run_cli(argv)
                        self.assertEqual((code, stdout), (2, ""))
                        prefix = "" if reader in SIDE_READERS else "error: "
                        self.assertIn(f"{prefix}{named.format(path=path)}: {reason}\n", stderr)
                        self.assertFalse(out.exists())
                with self.subTest("raas-deal-desk", kind=kind):
                    code, stdout, stderr = run_raas(["--input", str(path), "--out", str(out)])
                    self.assertEqual((code, stdout, stderr), (2, "", f"{path}: {reason}\n"))
                    self.assertFalse(out.exists())

    def test_the_all_in_one_command_reads_every_file_before_it_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path, out = Path(tmp) / "file.json", Path(tmp) / "out"
            for content in ("{", None):
                path.unlink(missing_ok=True)
                if content is not None:
                    path.write_text(content, encoding="utf-8")
                for reader, (named, argv) in SIDE_READERS.items():
                    argv = [part.format(path=path, out=out) for part in (*argv, "--out", "{out}")]
                    with self.subTest(reader, content=content):
                        code, stdout, stderr = run_cli(argv)
                        self.assertEqual((code, stdout), (2, ""))
                        self.assertIn(named.split(" {path}")[0], stderr)
                        self.assertFalse(out.exists())

    def test_the_mcp_tools_refuse_the_same_inline(self) -> None:
        requests = [{"id": "R-1", "title": "T"}]
        policy = default_policy().to_dict()
        deep = json.loads(nested(MAX_NESTING + 1))
        for tool in (mcp_server.triage_requests, mcp_server.board_pack):
            for value, reason in ((-(10**MAX_DIGITS), TOO_LONG), (deep, TOO_DEEP)):
                with self.subTest(tool.__name__, reason=reason):
                    with self.assertRaises(mcp_server.InputRejected) as caught:
                        tool(requests, policy={**policy, "x_note": value})
                    self.assertEqual(str(caught.exception), f"policy: {reason}")
                    with self.assertRaises(mcp_server.InputRejected) as caught:
                        tool([{**requests[0], "personal_data": value}])
                    self.assertEqual(str(caught.exception), f"requests: {reason}")


class SurrogateTests(unittest.TestCase):
    def test_an_unpaired_surrogate_is_found_at_any_depth(self) -> None:
        half, words = "\ud800", "contains an unpaired surrogate, which is not a character"
        for field, value, places in (
            ("dependencies", ["R-2", half], ["dependencies[1] "]),
            ("dependencies", [["R-2" + half]], ["dependencies[0][0] "]),
            ("dependencies", [{"R" + half: 1}], ["dependencies[0].R\\ud800 "]),
            ("dependencies", [{"r": [1.5, {"n": half}]}, half], ["dependencies[0].r[1].n ", "dependencies[1] "]),
            ("facts", ["a", half], ["facts[1] "]),
            ("title", half, [""]),
            ("deadline", half, [""]),
        ):
            with self.subTest(field, value=value):
                report = validate_requests([{"id": "R-1", "title": "T", "type": "dpa", field: value}])
                self.assertEqual(
                    report.lines(),
                    [f"error: request 1 (R-1): {field}: {place}{words}" for place in places],
                )
        # An item can be anything else, and what no output repeats is not looked at.
        for fields in (
            {"dependencies": [1.5, 2**60, {"\U0001f600": None}, [[]]]},
            {"x_note": [half], "notes": half},
        ):
            self.assertTrue(validate_requests([{"id": "R-1", "title": "T", "type": "dpa", **fields}]).ok)

    def test_the_command_that_writes_the_item_stops_before_it_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log, out = Path(tmp) / "r.json", Path(tmp) / "out"
            log.write_text('[{"id": "R-1", "title": "T", "dependencies": [["\\ud800"]]}]', encoding="utf-8")
            code, _, stderr = run_cli(
                ["--input", str(log), "--out", str(out), "--collaboration-output-dir", str(out)]
            )
            self.assertEqual(code, 2)
            self.assertIn("error: request 1 (R-1): dependencies: dependencies[0][0] contains", stderr)
            self.assertFalse(out.exists())


class WritingTests(unittest.TestCase):
    COMMANDS = (
        ["board-pack"], ["intake-page"], ["message-drafts"], ["dpa-review"], ["capacity"],
        ["control-tower"], ["approval-matrix"], ["policy", "show"], [],
    )
    FOLDERS = {
        "--collaboration-output-dir": [],
        "--capacity-output": ["--capacity-scenarios", SCENARIOS],
        "--outcome-output": ["--events-input", EVENTS, "--outcome-config", CONFIG],
        "--approval-matrix-output": [],
    }
    FILES = {
        "--workspace-output": [],
        "--agent-runs-output": [],
        "--shared-space-output": [],
        "--dpa-output": ["--dpa-input", str(bundled_path("dpa_documents.json"))],
    }

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.file = self.tmp / "report"
        self.file.write_text("kept", encoding="utf-8")

    def assert_refused(self, result: tuple[int, str, str], message: str) -> None:
        self.assertEqual(result, (2, "", f"error: {message}\n"))
        self.assertEqual([path.name for path in self.tmp.iterdir()], ["report"])
        self.assertEqual(self.file.read_text(encoding="utf-8"), "kept")

    def test_out_that_names_an_existing_file_is_refused_by_every_command(self) -> None:
        for path in (self.file, self.file / "below"):
            message = f"cannot write to {path}: {self.file} is not a folder"
            for command in self.COMMANDS:
                with self.subTest(command, path=path.name):
                    self.assert_refused(run_cli([*command, "--out", str(path)]), message)
            code, stdout, stderr = run_raas(["--out", str(path)])
            self.assertEqual((code, stdout, stderr), (2, "", message + "\n"))

    def test_the_other_outputs_are_checked_before_the_first_is_written(self) -> None:
        out = ["--out", str(self.tmp / "out")]
        below = self.file / "below"
        for option, more in self.FOLDERS.items():
            with self.subTest(option):
                self.assert_refused(
                    run_cli([*out, option, str(self.file), *more]),
                    f"cannot write to {self.file}: {self.file} is not a folder",
                )
        for option, more in self.FILES.items():
            with self.subTest(option):
                self.assert_refused(
                    run_cli([*out, option, str(below), *more]),
                    f"cannot write to {below}: {self.file} is not a folder",
                )
                self.assert_refused(
                    run_cli([*out, option, str(self.tmp), *more]),
                    f"cannot write {self.tmp}: it is a folder",
                )

    def test_what_shows_only_while_writing_ends_in_words_too(self) -> None:
        # A folder that already has the name of one of the files.
        for number, (command, name) in enumerate((
            (["board-pack"], "board-pack.json"),
            (["approval-matrix"], "approval-matrix.md"),
            (["policy", "show"], "decision-table.md"),
            (["--quiet"], "board-pack.md"),
            (["control-tower"], "legal-outcome-control-tower.html"),
        )):
            out = self.tmp / f"out{number}"
            taken = out / name
            taken.mkdir(parents=True)
            with self.subTest(command):
                code, stdout, stderr = run_cli([*command, "--out", str(out)])
                self.assertEqual((code, stdout), (2, ""))
                self.assertIn(f"error: cannot write {taken}: ", stderr.splitlines()[-1])
        (out / "raas-deal-pack.json").mkdir()
        code, _, stderr = run_raas(["--quiet", "--out", str(out)])
        self.assertEqual((code, stderr.split(": ")[0]), (2, f"cannot write {out / 'raas-deal-pack.json'}"))
        # An error that names no file is not taken for one of writing.
        with mock.patch("legal_function_os.cli._emit", side_effect=BrokenPipeError(32, "closed")):
            with self.assertRaises(BrokenPipeError):
                run_cli(["board-pack"])

    def test_the_folder_of_a_single_file_is_created(self) -> None:
        for option, more in self.FILES.items():
            path = self.tmp / option.strip("-") / "deeper" / "output.json"
            with self.subTest(option):
                self.assertEqual(run_cli(["--quiet", option, str(path), *more]), (0, "", ""))
                first = path.read_bytes()
                self.assertTrue(json.loads(first))
                # A file that is there is written over, as before.
                path.write_text("old", encoding="utf-8")
                self.assertEqual(run_cli(["--quiet", option, str(path), *more]), (0, "", ""))
                self.assertEqual(path.read_bytes(), first)

    def test_init_checks_its_file_before_it_asks(self) -> None:
        below = self.file / "policy.json"
        for argv, message in (
            (["--out", str(below)], f"cannot write to {below}: {self.file} is not a folder"),
            (["--out", str(self.tmp), "--force"], f"cannot write {self.tmp}: it is a folder"),
        ):
            with self.subTest(argv):
                self.assert_refused(run_cli(["init", *argv], stdin=""), message)

    def test_a_missing_permission_is_named_where_it_is_certain(self) -> None:
        new = self.tmp / "new" / "deeper"
        with mock.patch.object(os, "access", return_value=False):
            for given, reason in (
                (([str(new)], []), f"cannot write to {new}: no permission to write in {self.tmp}"),
                (([], [str(new)]), f"cannot write to {new}: no permission to write in {self.tmp}"),
                (([], [str(self.file)]), f"cannot write {self.file}: no permission"),
                # The files in a folder that is there may be writable all the same.
                (([str(self.tmp)], []), None),
                (([None, ""], [None, ""]), None),
            ):
                with self.subTest(given):
                    self.assertEqual(unwritable(*given), reason)
        self.assertIsNone(unwritable([str(new), str(self.tmp)], [str(new), str(self.file)]))
        self.assertFalse(new.parent.exists())


if __name__ == "__main__":
    unittest.main()
