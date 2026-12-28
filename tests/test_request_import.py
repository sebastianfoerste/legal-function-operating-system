"""Request import: a form or ticket export becomes a request CSV and a review for legal.

Values are copied by column name and as written. A decision field the export does not state
is marked, so validate and triage refuse it instead of taking the default, and the review
names every value that was copied, not copied or ambiguous. The command reads one file.
"""

from __future__ import annotations

import ast
import contextlib
import csv
import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from typing import Any

import legal_function_os.request_import as module
from legal_function_os import mcp_server
from legal_function_os.cli import main as cli_main
from legal_function_os.intake import load_requests
from legal_function_os.intake_page import ALWAYS_ASKED
from legal_function_os.request_import import (
    COLUMNS,
    FILE_FIELDS,
    LEFT_TO_A_PERSON,
    TO_CHECK,
    Export,
    ImportFormatError,
    Item,
    build_request_import,
    field_of,
    load_export,
    render_review_markdown,
    summary_line,
)
from legal_function_os.rules import DECISION_FIELDS, decide
from legal_function_os.validation import normalise_field_name, validate_requests

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
OUTPUTS = ("imported-requests.csv", "import-review.md", "import-review.json")


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(argv)
        except SystemExit as exit_:
            code = int(exit_.code or 0)
    return code, out.getvalue(), err.getvalue()


def imported(content: str | bytes, name: str = "export.csv") -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return build_request_import(load_export(str(path)))


def of(*objects: dict[str, Any]) -> dict[str, Any]:
    return imported(json.dumps(objects), "export.json")


def rows(result: dict[str, Any]) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(result["csv"], newline="")))


def problems(content: str | bytes, name: str = "export.csv") -> list[str]:
    with unittest.TestCase().assertRaises(ImportFormatError) as caught:
        imported(content, name)
    return caught.exception.problems


class BundledExport(unittest.TestCase):
    def setUp(self) -> None:
        self.result = build_request_import(load_export())
        self.review = self.result["review"]

    def test_the_four_documented_columns_are_read(self) -> None:
        first = rows(self.result)[0]
        self.assertEqual(first["title"], "NDA: design agency (synthetic)")
        self.assertEqual(first["description"], "Standard NDA before a first workshop.")
        self.assertEqual(first["requested_by"], "Sales team")
        self.assertEqual(first["x_received_date"], "2026-12-01")
        self.assertEqual(first["x_source_reference"], "TICKET-001")

    def test_a_complete_request_validates_and_is_decided(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.csv"
            path.write_text(self.result["csv"], encoding="utf-8")
            requests = load_requests(str(path)).requests
        self.assertEqual(validate_requests(requests[:1]).issues, ())
        self.assertEqual(decide(requests[0]).risk, "LOW")

    def test_every_value_of_the_export_is_in_the_review_once(self) -> None:
        export = load_export()
        for item, entry in zip(export.items, self.review["requests"], strict=True):
            given = [column for column, value in item.values if value.strip()]
            named = {e["column"] for key in ("mapped", "unmapped", "ambiguous") for e in entry[key]}
            with self.subTest(request=entry["request_id"]):
                self.assertEqual(named, set(given))
                self.assertEqual(entry["source"], item.label)

    def test_fields_the_export_does_not_state_are_marked_and_refused(self) -> None:
        entry = self.review["requests"][1]
        self.assertEqual(
            entry["to_check"], ["type", "value_band", "non_eea_transfer", "uncapped_liability", "urgency"]
        )
        row = rows(self.result)[1]
        self.assertEqual({row[name] for name in entry["to_check"]}, {TO_CHECK})

    def test_the_samples_name_no_person(self) -> None:
        text = (ROOT / "src" / "legal_function_os" / "data" / "sample_ticket_export.csv").read_text("utf-8")
        self.assertNotIn("@", text)
        roles = {row["requested_by"] for row in rows(self.result)}
        self.assertEqual(roles, {"Sales team", "Product team", "Finance team", "Executive office"})

    def test_summary(self) -> None:
        self.assertEqual(
            summary_line(self.review), "4 requests imported; 3 with something to check before intake."
        )


class NothingIsGuessed(unittest.TestCase):
    def test_a_request_with_only_the_four_columns_cannot_be_decided(self) -> None:
        result = imported("Title,Description,Requester role,Received date\nT,Uncapped liability!,Sales,2026-12-01\n")
        [entry] = result["review"]["requests"]
        self.assertEqual(entry["to_check"], [name for name in ALWAYS_ASKED if name != "title"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.csv"
            path.write_text(result["csv"], encoding="utf-8")
            code, stdout, stderr = run_cli(["triage", "--input", str(path)])
        self.assertEqual((code, stdout), (2, ""))
        for name in ("value_band", "personal_data", "non_eea_transfer", "uncapped_liability", "urgency"):
            self.assertIn(f"row 2 (REQ-DRAFT-1): {name}: ", stderr)

    def test_every_field_a_decision_reads_is_asked_or_set_by_legal(self) -> None:
        # A decision field added to the rules has to be marked here when it is not stated.
        self.assertEqual(set(DECISION_FIELDS) - set(ALWAYS_ASKED), {"id", "sla_breached"})

    def test_a_missed_service_level_is_neither_copied_nor_marked(self) -> None:
        # Legal adds the column by hand, as docs/INPUT_FORMAT.md says.
        header = "Title,Type,Value band,Personal data,Non-EEA transfer,Uncapped liability,Urgency"
        cells = "T (synthetic),dpa,none,no,no,no,low"
        for export, columns in (
            (f"{header}\n{cells}\n", []),
            (f"{header},SLA breached\n{cells},yes\n", ["SLA breached"]),
        ):
            result = imported(export)
            [row], [entry] = rows(result), result["review"]["requests"]
            with self.subTest(columns=columns):
                self.assertNotIn("sla_breached", row)
                self.assertNotIn(TO_CHECK, row.values())
                self.assertEqual(entry["to_check"], [])
                self.assertEqual([each["column"] for each in entry["unmapped"]], columns)
        for added, escalated in ({}, False), ({"sla_breached": "yes"}, True):
            with tempfile.TemporaryDirectory() as tmp, self.subTest(added=added):
                path = Path(tmp) / "r.csv"
                with path.open("w", encoding="utf-8", newline="") as file:
                    writer = csv.DictWriter(file, [*row, *added])
                    writer.writeheader()
                    writer.writerow({**row, **added})
                [request] = load_requests(str(path)).requests
                self.assertEqual(validate_requests([request]).issues, ())
                self.assertEqual(bool(decide(request).escalations), escalated)

    def test_a_missing_title_stays_empty_and_is_refused(self) -> None:
        result = of({"description": "D"})
        self.assertEqual(rows(result)[0]["title"], "")
        self.assertIn("title", result["review"]["requests"][0]["to_check"])
        self.assertIn("no column is read as the title; name it Title or Subject", result["review"]["notes"])

    def test_values_are_copied_as_written_and_checked(self) -> None:
        result = of({"title": "T", "value band": ">1M", "urgency": "soon", "type": "Vendor Review"})
        row, [entry] = rows(result)[0], result["review"]["requests"]
        self.assertEqual((row["value_band"], row["urgency"], row["type"]), (">1M", "soon", "Vendor Review"))
        messages = {check["field"]: check["message"] for check in entry["check"]}
        self.assertIn("did you mean '>1m'?", messages["value_band"])
        self.assertIn("did you mean 'vendor_review'?", messages["type"])

    def test_columns_left_to_a_person_are_not_copied(self) -> None:
        for name, reason in LEFT_TO_A_PERSON.items():
            with self.subTest(column=name):
                self.assertNotIn(name, COLUMNS)
                [entry] = of({"title": "T", name: "something"})["review"]["requests"]
                self.assertEqual(entry["unmapped"], [{"column": name, "value": "something", "reason": reason}])

    def test_fields_legal_sets_and_misspelled_ones_are_not_copied(self) -> None:
        [entry] = of({"title": "T", "SLA breached": "yes", "facts": "f", "Value bnad": "none"})["review"]["requests"]
        self.assertEqual(
            [each["reason"] for each in entry["unmapped"]],
            ["set by legal", "set by legal", "looks like 'value_band'; rename the column if it is"],
        )
        self.assertIn("value_band", entry["to_check"])


class Columns(unittest.TestCase):
    def test_names_are_matched_like_csv_headers(self) -> None:
        for column in ("Requester role", "requester-role", "requesterRole", " REQUESTER ROLE "):
            with self.subTest(column=column):
                self.assertEqual(field_of(column), ("requested_by", None))

    def test_the_table_is_in_normal_form_and_fills_only_file_fields(self) -> None:
        for name, target in COLUMNS.items():
            with self.subTest(column=name):
                self.assertEqual(normalise_field_name(name), name)
                self.assertIn(target, FILE_FIELDS)

    def test_the_documentation_lists_every_column(self) -> None:
        text = (ROOT / "docs" / "INPUT_FORMAT.md").read_text(encoding="utf-8")
        section = text.split("## From a form or ticket export", 1)[1].split("\n## ", 1)[0]
        for name in (*COLUMNS, *LEFT_TO_A_PERSON):
            with self.subTest(column=name):
                self.assertIn(f"`{name}`", section)

    def test_own_x_columns_are_carried(self) -> None:
        result = of({"title": "T", "x_matter_number": 12}, {"title": "U", "x_cost_centre": "C"})
        self.assertEqual([row["x_matter_number"] for row in rows(result)], ["12", ""])
        self.assertEqual(rows(result)[1]["x_cost_centre"], "C")


class Ambiguous(unittest.TestCase):
    def one(self, **values: Any) -> tuple[dict[str, str], dict[str, Any]]:
        result = of({"title": "T", **values})
        return rows(result)[0], result["review"]["requests"][0]

    def test_a_field_given_in_two_ways_is_copied_nowhere(self) -> None:
        row, entry = self.one(type="dpa", request_type="ip", subject="Another title")
        self.assertEqual((row["type"], row["title"]), (TO_CHECK, ""))
        self.assertEqual([e["column"] for e in entry["ambiguous"]], ["title", "subject", "type", "request_type"])
        self.assertEqual({e["copied"] for e in entry["ambiguous"]}, {False})
        self.assertEqual(entry["to_check"][:2], ["title", "type"])

    def test_the_same_value_twice_is_one_value(self) -> None:
        result = imported("Title,Personal data,Personal data\nT,yes,ja\n")
        self.assertEqual(rows(result)[0]["personal_data"], "yes")
        self.assertEqual(result["review"]["requests"][0]["ambiguous"], [])

    def test_a_key_that_an_object_repeats_is_a_field_given_in_two_ways(self) -> None:
        # Python's reader keeps the last value: a risk could fall without a word in the review.
        text = (
            '[{"title": "T", "value_band": ">1m", "value_band": "none", "personal_data": true,'
            ' "personal_data": false, "status": "a", "status": "b", "labels": {"k": 1, "k": 2}}]'
        )
        result = imported(text, "export.json")
        row, [entry] = rows(result)[0], result["review"]["requests"]
        self.assertEqual((row["value_band"], row["personal_data"]), (TO_CHECK, TO_CHECK))
        self.assertEqual(
            [(e["field"], e["value"], e["copied"]) for e in entry["ambiguous"]],
            [("value_band", ">1m", False), ("value_band", "none", False),
             ("personal_data", "true", False), ("personal_data", "false", False)],
        )
        self.assertEqual({e["reason"].split(" ", 1)[1] for e in entry["ambiguous"]}, {"is given in more than one way"})
        # Nothing is lost where the column is not mapped, and nothing inside a value.
        self.assertEqual([e["value"] for e in entry["unmapped"]], ["a", "b", '{"k": 1, "k": 2}'])
        self.assertEqual([c["column"] for c in result["review"]["columns"]],
                         ["title", "value_band", "personal_data", "status", "labels"])

    def test_a_key_repeated_with_the_same_value_is_one_value(self) -> None:
        text = '[{"title": "T", "personal_data": true, "personal_data": "yes", "urgency": null, "urgency": "low"}]'
        result = imported(text, "export.json")
        self.assertEqual((rows(result)[0]["personal_data"], rows(result)[0]["urgency"]), ("true", "low"))
        self.assertEqual(result["review"]["requests"][0]["ambiguous"], [])

    def test_a_list_beside_a_value_is_another_way(self) -> None:
        for text in ('[{"urgency": ["high"], "urgency": "low"}]', '[{"Urgency": "low", "urgency": {"is": "high"}}]'):
            with self.subTest(text):
                result = imported(text, "export.json")
                self.assertEqual(rows(result)[0]["urgency"], TO_CHECK)
                self.assertEqual(len(result["review"]["requests"][0]["ambiguous"]), 2)

    def test_a_date_not_written_the_iso_way_is_copied_and_named(self) -> None:
        times = (
            "T09", "T24:00", "T09:60", "T09:12:60", "T9:12", "T0912", "T09:12:00.", "T09:12.5", "T09:12z", "t09:12",
            "T09:12+24:00", "T09:12+01:60", "T09:12+1", "T09:12+01:00Z", "T09:12 +01:00", "T09:12 UTC", "  09:12",
            " 99:99zz", "T09:12 and more", "T09:12Z\nmore", "T",
        )
        for text in (
            "03/04/2026", "3.4.2026", "2026-02-30", "2026-02-29", "2026-00-10", "2026-13-01", "0000-01-01", "next week",
            "20260403", "2026-W14-5", "2026-4-3", "\uff12\uff10\uff12\uff16-04-03", "2026-02-30T09:12",
            *(f"2026-04-03{time}" for time in times),
        ):
            with self.subTest(text=text):
                row, entry = self.one(received_date=text)
                self.assertEqual(row["x_received_date"], text)
                [listed] = entry["ambiguous"]
                self.assertEqual((listed["field"], listed["copied"]), ("x_received_date", True))
                # The reason names the part that is wrong.
                self.assertEqual(listed["reason"], (
                    "what follows the date is not a complete time; check it" if text.startswith("2026-04-03")
                    else "not a date written YYYY-MM-DD; check the day and the month"
                ))
        for text in (
            "2026-04-03", "2028-02-29", "2026-04-03T09:12:00Z", "2026-04-03 09:12", "2026-04-03T00:00", "2026-04-03 23:59:59",
            "2026-04-03T09:12Z", "2026-04-03T09:12:00.123456789+01:00", "2026-04-03T09:12:00,5-23:59",
            "2026-04-03T09:12:00.000+0100", "2026-04-03 09:12:00+00",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.one(received_date=text)[1]["ambiguous"], [])

    def test_an_address_is_no_role(self) -> None:
        row, entry = self.one(requester_role="requester-a@example.com")
        self.assertEqual(row["requested_by"], "")
        self.assertIn("give the role or team", entry["ambiguous"][0]["reason"])

    def test_a_list_or_an_object_is_no_value(self) -> None:
        row, entry = self.one(urgency=["high", "low"], labels=["a"], counterparty=None)
        self.assertEqual(row["urgency"], TO_CHECK)
        self.assertEqual(entry["ambiguous"][0]["value"], '["high", "low"]')
        self.assertEqual(entry["unmapped"][0]["value"], '["a"]')

    def test_json_booleans_and_numbers_are_read(self) -> None:
        row, entry = self.one(personal_data=True, non_eea_transfer=False, id=77)
        self.assertEqual((row["personal_data"], row["non_eea_transfer"], row["x_source_reference"]), ("true", "false", "77"))
        self.assertIs(next(e for e in entry["mapped"] if e["field"] == "personal_data")["read_as"], True)

    def test_a_number_that_a_float_does_not_hold_is_copied_as_its_text(self) -> None:
        for number, copied in (
            ("1E400", "1E400"), ("1e-400", "1e-400"), ("12345678901234567.89", "12345678901234567.89"),
            ("0.12345678901234567890123", "0.12345678901234567890123"), ("1e99999999999999999999", "1e99999999999999999999"),
            # The same number in the spelling of Python.
            ("1.10", "1.1"), ("1E2", "100.0"), ("0.1", "0.1"), ("5e-324", "5e-324"), ("0.0", "0.0"),
            ("9007199254740993", "9007199254740993"),
        ):
            with self.subTest(number=number):
                result = imported(f'[{{"title": "T", "x_n": {number}, "status": [{number}]}}]', "e.json")
                [entry] = result["review"]["requests"]
                self.assertEqual((rows(result)[0]["x_n"], entry["ambiguous"]), (copied, []))
                self.assertEqual(entry["unmapped"][0]["value"].strip('["]'), copied)

    def test_a_cell_a_spreadsheet_would_run_is_written_with_an_apostrophe(self) -> None:
        for text in ('=HYPERLINK("https://example.com")', "+1", "-1", "@SUM(A1)"):
            with self.subTest(text=text):
                row, entry = self.one(description=text)
                self.assertEqual(row["description"], "'" + text)
                [listed] = entry["ambiguous"]
                self.assertIn("as a formula; written with an apostrophe", listed["reason"])

    def test_a_formula_behind_a_semicolon_is_named_and_nothing_is_changed(self) -> None:
        for text in (
            "ok;=1+1", "ok; +1", "ok;-1", "ok;  @SUM(A1)", 'ok;"=1+1"', 'ok; ""=1+1', "a\tb\t=1", "a\t-1", "a;b;c;=1",
            "a\n=1+1", 'a\r\n "=1+1"', "a\r@b",
        ):
            with self.subTest(text=text):
                row, entry = self.one(description=text)
                written = text.replace("\r\n", "\n").replace("\r", "\n")
                self.assertEqual(row["description"], written)
                [listed] = entry["ambiguous"]
                self.assertEqual((listed["field"], listed["column"], listed["value"], listed["copied"]),
                                 ("description", "description", written, True))
                self.assertIn("would run a part of it as a formula", listed["reason"])
        for text in (
            "line one\n- item\n- item", "a\n+49 30 0000", "a; b", "a;b=1", "a;b;", "a ;, -1", "a-b @ c = d + e", "a\n\nb",
            "a, =1", "a;'=1", "a: -1", "a;\n- item",
        ):
            with self.subTest(text=text):
                row, entry = self.one(description=text)
                self.assertEqual((row["description"], entry["ambiguous"]), (text, []))

    def test_a_formula_at_the_start_and_inside_is_named_twice(self) -> None:
        row, entry = self.one(description="=1;=2")
        self.assertEqual(row["description"], "'=1;=2")
        self.assertEqual([e["value"] for e in entry["ambiguous"]], ["=1;=2", "=1;=2"])
        self.assertIn("a part of it", entry["ambiguous"][0]["reason"])
        self.assertIn("written with an apostrophe", entry["ambiguous"][1]["reason"])

    def test_a_formula_in_the_name_of_an_own_column_is_noted(self) -> None:
        notes = of({"title": "T", "x_a;=1+1": "v", "x_b;c": "w"}, {"title": "U", "x_a;=1+1": "v"})["review"]["notes"]
        self.assertEqual(notes, [
            "a spreadsheet that splits at semicolons would run a part of the column name x_a;=1+1 as a formula"
        ])

    def test_the_cells_that_such_a_spreadsheet_sees_are_all_named(self) -> None:
        # The request file as a reader sees it that splits at semicolons or tabs and ends a row
        # at every line break: a cell that starts a formula stands in a value that is listed.
        for character, starts in ((";", "=+-@"), ("\t", "=+-@"), ("\n", "=@")):
            for start in starts:
                for before in ("", " ", '"', ' "', '" '):
                    text = f"a{character}{before}{start}1"
                    with self.subTest(text=text):
                        result = of({"title": "T", "description": text})
                        cells = [cell.strip(' "') for cell in re.split(r"[;\t\n]", result["csv"])]
                        self.assertTrue(any(cell.startswith(start) for cell in cells))
                        self.assertEqual(len(result["review"]["requests"][0]["ambiguous"]), 1)


class Reading(unittest.TestCase):
    def test_csv_and_json_give_the_same_request_file(self) -> None:
        table = "Title;Requester role;Personal data\nT;Sales;yes\n"
        self.assertEqual(
            imported(table)["csv"], of({"Title": "T", "Requester role": "Sales", "Personal data": "yes"})["csv"]
        )

    def test_encodings_of_a_spreadsheet_are_read(self) -> None:
        text = "Title,Description\nPrüfung,Über\n"
        for data in (text.encode("utf-8-sig"), text.encode("utf-16")):
            self.assertEqual(rows(imported(data))[0]["title"], "Prüfung")
        result = imported(text.encode("cp1252"))
        self.assertEqual(rows(result)[0]["title"], "Prüfung")
        self.assertIn("read as Windows-1252", result["review"]["notes"][0])

    def test_line_breaks_and_quotes_in_a_cell_survive(self) -> None:
        value = 'One\r\n"two", three\rfour \u2028 five'
        result = of({"title": "T", "description": value})
        self.assertEqual(rows(result)[0]["description"], 'One\n"two", three\nfour \u2028 five')
        self.assertEqual(result["review"]["request_count"], 1)

    def test_a_character_that_cannot_be_kept_is_replaced_and_listed(self) -> None:
        reason = "a character that cannot be kept was replaced by U+FFFD"
        for content, name in (
            ("Title,Type,Status\nT \0 x,dpa,o\0k\n", "e.csv"),
            ('[{"title": "T \\u0000 x", "type": "dpa", "status": "o\\u0000k"}]', "e.json"),
            ('[{"title": "T \\ud83d x", "type": "dpa", "status": "o\\udc00k"}]', "e.json"),
            # Windows-1252 has no character for these bytes.
            (b"Title,Type,Status\nT \x81 x,dpa,o\x9dk\n", "e.csv"),
        ):
            with self.subTest(content):
                result = imported(content, name)
                [entry] = result["review"]["requests"]
                self.assertEqual(rows(result)[0]["title"], "T \ufffd x")
                [listed] = entry["ambiguous"]
                self.assertEqual((listed["field"], listed["value"], listed["copied"]), ("title", "T \ufffd x", True))
                self.assertEqual(listed["reason"], f"{reason}; look it up in the export")
                [unmapped] = entry["unmapped"]
                self.assertEqual((unmapped["value"], unmapped["reason"]), ("o\ufffdk", f"not a request field; {reason}"))
        # One that the export itself holds is copied as written.
        for content, name in (("Title\nT \ufffd x\n", "e.csv"), ('[{"title": "T \ufffd x"}]', "e.json")):
            with self.subTest(content):
                result = imported(content, name)
                self.assertEqual(rows(result)[0]["title"], "T \ufffd x")
                self.assertEqual(result["review"]["requests"][0]["ambiguous"], [])

    def test_a_value_that_is_not_copied_is_listed_with_its_replaced_character_too(self) -> None:
        [entry] = imported('[{"type": "a\\ud800", "Type": "b", "urgency": ["\\ud800"]}]', "e.json")["review"]["requests"]
        self.assertEqual({(e["field"], e["value"], e["copied"]) for e in entry["ambiguous"] if "U+FFFD" in e["reason"]},
                         {("type", "a\ufffd", False), ("urgency", '["\ufffd"]', False)})

    def test_a_column_name_is_held_to_what_a_value_is(self) -> None:
        for name in ("x_a\\u0000b", "x_a\\ud83db"):
            with self.subTest(name):
                result = imported(f'[{{"title": "T", "{name}": "v"}}, {{"title": "U", "{name}": "w"}}]', "e.json")
                self.assertEqual([row["x_a\ufffdb"] for row in rows(result)], ["v", "w"])
                self.assertEqual(result["review"]["notes"], [
                    "a character that cannot be kept was replaced by U+FFFD in the name of the column x_a\ufffdb"
                ])
        result = imported("Title,x_a\0b\nT,v\n")
        self.assertEqual(rows(result)[0]["x_a\ufffdb"], "v")
        self.assertEqual(len(result["review"]["notes"]), 1)
        # Two names that differ only in what is lost are one column with two values.
        [entry] = imported('[{"x_\\ud800": "v", "x_\\ud801": "w"}]', "e.json")["review"]["requests"]
        self.assertEqual([e["copied"] for e in entry["ambiguous"]], [False, False])

        limit = csv.field_size_limit()
        self.assertEqual(of({"title": "T", "x_" + "n" * (limit - 2): "v"})["review"]["request_count"], 1)
        [problem] = problems(json.dumps([{"title": "T", "x_" + "n" * (limit - 1): "v"}]), "e.json")
        self.assertIn(f"… ({limit + 1} characters): a column name of a request CSV holds at most {limit}", problem)
        self.assertLess(len(problem), 400)
        # The name of a column that is not copied can be of any length.
        self.assertEqual(of({"title": "T", "n" * (limit + 1): "v"})["review"]["request_count"], 1)

    def test_column_names_cannot_change_how_the_request_file_is_split(self) -> None:
        # validate and triage take the delimiter that the header holds most.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.csv"
            path.write_text(of({"title": "T", "x_a;b": "v"})["csv"], encoding="utf-8")
            self.assertEqual(load_requests(str(path)).requests[0]["x_a;b"], "v")
        [problem] = problems(json.dumps([{"title": "T", "x_a;b": "v", "x_c" + ";" * 20: "w"}]), "e.json")
        self.assertIn("column x_c;;;;;;;;;;;;;;;;;;;;: with so many semicolons", problem)

    def test_a_file_name_that_is_no_text_is_replaced_in_the_review(self) -> None:
        # A name with a byte that is not UTF-8 reaches the command as half of a character.
        export = Export("a\udcff.csv", ("Title",), (Item("row 2", (("Title", "T"),)),), ("a\udcff.csv is not UTF-8",))
        review = build_request_import(export)["review"]
        self.assertEqual((review["source"], review["notes"]), ("a\ufffd.csv", ["a\ufffd.csv is not UTF-8"]))

    def test_rows_without_a_value_are_skipped_and_counted(self) -> None:
        result = imported("Title,Description\nA,\n,\n \t,\nB,\n")
        self.assertEqual([entry["source"] for entry in result["review"]["requests"]], ["row 2", "row 5"])
        self.assertEqual(result["review"]["notes"], ["2 rows without a value skipped"])

    def test_a_value_under_no_header_is_named(self) -> None:
        [entry] = imported("Title,,Urgency\nT,stray,low\n")["review"]["requests"]
        self.assertEqual(entry["unmapped"][0]["column"], "(column 2, no header)")

    def test_what_cannot_be_read(self) -> None:
        self.assertIn("row 3 has 3 cells but the header names 2", problems("Title,Type\nA,ip\nB, C,ip\n")[0])
        self.assertIn("the first row must name the columns", problems("")[0])
        self.assertIn("not a usable table", problems('Title,Type\n"A"b,ip\n')[0])
        self.assertIn("not valid JSON", problems("{", "e.json")[0])
        self.assertIn("expected a JSON array", problems("{}", "e.json")[0])
        self.assertEqual(problems('[1, {"title": "T"}, "x"]', "e.json"),
                         ["item 1: expected a JSON object", "item 3: expected a JSON object"])
        self.assertIn("nested too deeply", problems("[" * 600 + "]" * 600, "e.json")[0])
        self.assertIn("not UTF-8", problems(b'["\xe4"]', "e.json")[0])
        self.assertIn("spreadsheet workbook", problems("", "e.xlsx")[0])

    def test_a_value_too_long_for_a_cell_is_refused_and_named(self) -> None:
        limit = csv.field_size_limit()
        [entry] = of({"title": "T", "description": "d" * limit})["review"]["requests"]
        self.assertEqual(len(entry["mapped"][1]["value"]), limit)
        [problem] = problems(json.dumps([{"title": "T"}, {"title": "U", "details": "d" * (limit + 1)}]), "e.json")
        self.assertIn(f"item 2: description: {limit + 1} characters", problem)
        # What is not copied into the request file can be of any length.
        self.assertEqual(of({"title": "T", "notes": "n" * (limit + 1)})["review"]["request_count"], 1)

    def test_an_empty_export_is_noted(self) -> None:
        self.assertEqual(imported("Title\n")["review"]["notes"], ["the export holds no requests"])


class Report(unittest.TestCase):
    def test_the_markdown_cannot_be_forged_by_a_value(self) -> None:
        text = render_review_markdown(
            of({"title": "T | x\n## Forged", "status": "<b>*ok*</b>", "description": "d" * 500})["review"]
        )
        self.assertNotIn("\n## Forged", text)
        self.assertIn("T \\| x ## Forged", text)
        self.assertIn("\\<b>\\*ok\\*\\</b>", text)
        self.assertIn("… (500 characters)", text)

    def test_the_name_of_an_own_column_cannot_add_a_cell_or_end_the_code(self) -> None:
        text = render_review_markdown(of({"title": "T", "x_a|b": "v", "x_c|d": ["w"], "x_e`<b>f": "u", "x_g": "t"})["review"])
        for line in (
            "| x_a\\|b | x_a\\|b |  |",
            "| x_c\\|d | x_c\\|d |  |",
            "| x_c\\|d | x_c\\|d | \\[\"w\"\\] | a list or an object, not one value | no |",
            "| x_a\\|b | x_a\\|b | v |",
            "| x_e\\`\\<b>f | x_e\\`\\<b>f | u |",
            "| `x_g` | x_g | t |",
        ):
            with self.subTest(line=line):
                self.assertIn(line, text.splitlines())

    def test_every_review_says_that_sla_breached_is_set_by_hand(self) -> None:
        for content in ("Title\nT\n", "Title,SLA breached\nT,yes\n", "Title\n"):
            with self.subTest(content):
                result = imported(content)
                [line] = [line for line in render_review_markdown(result["review"]).splitlines() if "`sla_breached`" in line]
                self.assertIn("`sla_breached` is not taken from an export; legal sets it by hand", line)
                self.assertNotIn("sla_breached", result["csv"])
        # What the line says to do is what the decision needs.
        header, first = build_request_import(load_export())["csv"].splitlines()[:2]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.csv"
            path.write_text(f"{header},sla_breached\n{first},yes\n{first.replace('-1', '-9', 1)},\n", encoding="utf-8")
            missed, met = (decide(request) for request in load_requests(str(path)).requests)
        self.assertEqual(met.escalations, [])
        self.assertEqual(len(missed.escalations), 1)

    def test_the_same_export_gives_the_same_bytes(self) -> None:
        self.assertEqual(build_request_import(load_export()), build_request_import(load_export()))


class Cli(unittest.TestCase):
    def test_out_writes_the_committed_examples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, stdout, stderr = run_cli(["request-import", "--out", tmp])
            self.assertEqual((code, stdout), (0, ""))
            for name in OUTPUTS:
                with self.subTest(name=name):
                    self.assertEqual((Path(tmp) / name).read_bytes(), (EXAMPLES / name).read_bytes())
                    self.assertIn(f"wrote {Path(tmp) / name}", stderr)

    def test_the_review_is_printed_without_out(self) -> None:
        self.assertTrue(run_cli(["request-import"])[1].startswith("# Request import: review before intake"))
        review = json.loads(run_cli(["request-import", "--format", "json"])[1])
        self.assertEqual(review["schema"], "legal-function-os.request-import-review.v1")

    def test_an_export_that_cannot_be_read_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out, long = Path(tmp) / "out", Path(tmp) / "long.json"
            long.write_text(json.dumps([{"title": "T" * (csv.field_size_limit() + 1)}]), encoding="utf-8")
            missing = [str(Path(tmp) / name) for name in ("no.csv", "no.json")]
            for argument, message in (("-", "standard input is not read"),
                                      # The file is named once.
                                      *((path, f"error: {path}: cannot read the file: No such file") for path in missing),
                                      (str(long), "item 1: title: ")):
                with self.subTest(argument=argument):
                    code, stdout, stderr = run_cli(["request-import", "--input", argument, "--out", str(out)])
                    self.assertEqual((code, stdout, out.exists()), (2, "", False))
                    self.assertIn(message, stderr)
                    self.assertIn("Nothing was written.", stderr)


class Boundary(unittest.TestCase):
    def test_imports_no_network_module(self) -> None:
        imported_names = set()
        for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported_names |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported_names.add((node.module or "").split(".")[0])
        self.assertLessEqual(
            imported_names,
            {"__future__", "csv", "io", "json", "re", "dataclasses", "datetime", "decimal", "pathlib", "typing",
             "legal_function_os"},
        )

    def test_not_an_mcp_tool(self) -> None:
        self.assertNotIn("request_import", Path(mcp_server.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
