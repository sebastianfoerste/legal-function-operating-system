"""Turn an export of a form or a ticketing tool into a request CSV for legal to check.

``legal-function-os request-import`` reads one local file, a CSV or a JSON array, with a
column for the title, the description, the requester's role and the date received, and
writes two things: a request file in the CSV request format (``intake_csv.py``) and a
review that lists, per request, each value that was copied and from which column, each
value that was not, and each one a person has to look at.

- A column is matched by its name, spelled the way a CSV header is ("Requester role",
  "requester-role" and "requesterRole" are one). ``COLUMNS`` is the whole list. Nothing is
  read from the title or the description, and no column is guessed: one that is not in the
  list is named in the review with its values and copied nowhere.
- A value is copied as written, so ``>1M`` stays ``>1M`` and validation names it. A character
  that cannot be kept, such as a NUL, becomes U+FFFD, and the review lists the value.
- A field a decision reads that the export does not state is written as ``TO CHECK``. An
  empty cell of a request CSV means the default (false or none), which can lower the risk
  without a word; ``TO CHECK`` is refused by ``validate`` and ``triage`` in every such field
  but ``type``, where it is a warning, as an unknown type is. A title that is missing stays
  empty, which validation refuses too.
- Requests are numbered ``REQ-DRAFT-1`` and so on in the order of the export. The tool's
  own number goes to ``x_source_reference`` and the date received to ``x_received_date``;
  legal gives the register number.

It connects to no form, mail or ticketing service, sends nothing and decides nothing.
Deterministic: nothing reads a clock. docs/INPUT_FORMAT.md describes the export.
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from legal_function_os.bundled import JsonLimitError, bundled_path, not_utf8, parse_json, read_utf8
from legal_function_os.intake import CSV_SUFFIXES, SPREADSHEET_SUFFIXES, read_csv_text
from legal_function_os.intake_csv import _delimiter, parse_csv
from legal_function_os.intake_page import ALWAYS_ASKED, NOT_ASKED, clean_text
from legal_function_os.policy import Policy, default_policy
from legal_function_os.validation import (
    BOOLEAN_FIELDS,
    BOOLEAN_WORDS,
    misspelled_field,
    normalise_field_name,
    validate_requests,
)
from legal_function_os.visible_text import in_markdown

REVIEW_SCHEMA = "legal-function-os.request-import-review.v1"
EXPORT_FILE = "sample_ticket_export.csv"
BUNDLED_SOURCE = "bundled synthetic ticket export"
REQUESTS_FILE = "imported-requests.csv"
REVIEW_JSON_FILE = "import-review.json"
REVIEW_MARKDOWN_FILE = "import-review.md"
DRAFT_PREFIX = "REQ-DRAFT-"
TO_CHECK = "TO CHECK"
REFERENCE, RECEIVED = "x_source_reference", "x_received_date"

# Every column that is read, by its normalised name, and the request field it fills.
COLUMNS = {
    "title": "title",
    "subject": "title",
    "description": "description",
    "details": "description",
    "requester_role": "requested_by",
    "requester_team": "requested_by",
    "requested_by": "requested_by",
    "received_date": RECEIVED,
    "received": RECEIVED,
    "received_on": RECEIVED,
    "received_at": RECEIVED,
    "created": RECEIVED,
    "created_on": RECEIVED,
    "created_at": RECEIVED,
    "reference": REFERENCE,
    "ticket": REFERENCE,
    "ticket_id": REFERENCE,
    "ticket_number": REFERENCE,
    "request_id": REFERENCE,
    "id": REFERENCE,
    "type": "type",
    "request_type": "type",
    "counterparty": "counterparty",
    "value_band": "value_band",
    "personal_data": "personal_data",
    "non_eea_transfer": "non_eea_transfer",
    "uncapped_liability": "uncapped_liability",
    "urgency": "urgency",
    "deadline": "deadline",
}
# Columns such an export often has that look like a request field and are none: why each is
# left to a person.
LEFT_TO_A_PERSON = {
    "priority": "the priority of the other tool is not the urgency of a request; set urgency by hand",
    "requester": "it can name a person; give the role or team as requested_by",
    "value": "an amount is not a value band; choose the band",
    "amount": "an amount is not a value band; choose the band",
    "contract_value": "an amount is not a value band; choose the band",
    "due_date": "it can be the due date of the ticket; set deadline by hand",
    "summary": "it can be the title or a short description; copy it by hand",
}
NOT_A_FIELD = "not a request field"
SET_BY_LEGAL = "set by legal"
# The columns of the request file; the export's own x_ columns follow them.
FILE_FIELDS = (
    "id",
    "title",
    "type",
    "counterparty",
    "value_band",
    "personal_data",
    "non_eea_transfer",
    "uncapped_liability",
    "urgency",
    "requested_by",
    "description",
    "deadline",
    REFERENCE,
    RECEIVED,
)
DATE_FIELDS = (RECEIVED, "deadline")
# YYYY-MM-DD, alone or with a complete ISO 8601 time: hours and minutes, seconds and a fraction
# if given, Z or an offset if given. Python's own reader takes other forms in each version.
_ISO_DATE = re.compile(
    r"([0-9]{4})-([0-9]{2})-([0-9]{2})"
    r"(?:[T ](?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9](?:[.,][0-9]+)?)?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3])(?::?[0-5][0-9])?)?)?"
)
# A spreadsheet runs a cell that starts with one of these as a formula, and the export holds
# what anyone typed into a form.
FORMULA_START = ("=", "+", "-", "@")
# A spreadsheet that splits the file at semicolons, as a German Excel does, starts a new cell
# inside a value: after each semicolon, and after a line break, because the quotation marks of
# the file do not hold for it. One that splits at tabs does it after a tab. A line of a list
# often starts with a hyphen, so after a line break only "=" and "@" count.
_FORMULA_INSIDE = re.compile(r"""[;\t][ "]*[=+\-@]|\n[ "]*[=@]""")
MARKDOWN_VALUE_LENGTH = 200
# A NUL, at which the CSV reader of some Python versions stops, and half of a character (an
# unpaired surrogate), which is no text and cannot be written.
_NOT_KEPT = re.compile("[\x00\ud800-\udfff]")
# Stands for a character that is lost before the export is read as a table. No decoded text
# holds it, so ``_kept`` finds it afterwards.
_LOST = "\ud800"
REPLACED = "a character that cannot be kept was replaced by U+FFFD"


class ImportFormatError(ValueError):
    """An export that cannot be read; ``problems`` lists every reason."""

    def __init__(self, source: str, problems: list[str]) -> None:
        super().__init__(f"{source}: " + "; ".join(problems))
        self.source = source
        self.problems = problems


@dataclass(frozen=True)
class Item:
    """One request of the export: where it stands and its values, each with its column."""

    label: str
    values: tuple[tuple[str, Any], ...]


@dataclass(frozen=True)
class Export:
    source: str
    columns: tuple[str, ...]
    items: tuple[Item, ...]
    notes: tuple[str, ...] = field(default=())


# --- Reading -----------------------------------------------------------------


def _kept(text: str) -> str:
    return _NOT_KEPT.sub("\ufffd", text)


def _renamed(names: list[str]) -> list[str]:
    return [
        f"{REPLACED} in the name of the column {_cut(clean_text(_kept(name)))}"
        for name in dict.fromkeys(names)
        if _NOT_KEPT.search(name)
    ]


def _csv_export(text: str, source: str, notes: list[str]) -> Export:
    first = next(iter(text.splitlines()), "")
    if not first.strip():
        raise ImportFormatError(source, ["the first row must name the columns, for example Title,Description"])
    # A text that was read as Windows-1252, which its note says, holds U+FFFD only where that
    # code page has no character for a byte.
    for lost in ("\x00", "\ufffd") if notes else ("\x00",):
        text = text.replace(lost, _LOST)
    try:
        # strict: a quotation mark in the wrong place is an error, not a shifted value.
        rows = list(csv.reader(io.StringIO(text), delimiter=_delimiter(first), strict=True))
    except csv.Error as exc:
        raise ImportFormatError(source, [f"not a usable table: {exc}"]) from None
    header = [clean_text(cell) or f"(column {number}, no header)" for number, cell in enumerate(rows[0], 1)]
    problems, items = [], []
    for number, row in enumerate(rows[1:], start=2):
        if any(cell.strip() for cell in row[len(header) :]):
            problems.append(
                f"row {number} has {len(row)} cells but the header names {len(header)} columns; "
                "check for an unquoted delimiter in a cell"
            )
            continue
        items.append(Item(f"row {number}", tuple(zip(header, row, strict=False))))
    if problems:
        raise ImportFormatError(source, problems)
    return Export(source, tuple(header), tuple(items), (*notes, *_renamed(rows[0])))


def _number(text: str) -> float | str:
    """A JSON number with a point or an exponent, or its text where a float is another number."""

    value = float(text)
    try:
        return value if Decimal(repr(value)) == Decimal(text) else text
    except InvalidOperation:  # an exponent that is too large for a Decimal too
        return text


def _json_export(text: str, source: str) -> Export:
    try:
        payload = parse_json(text, every_pair=True, parse_float=_number)
    except json.JSONDecodeError as exc:
        raise ImportFormatError(source, [f"not valid JSON: {exc}"]) from None
    except JsonLimitError as exc:
        raise ImportFormatError(source, [str(exc)]) from None
    if not isinstance(payload, list):
        raise ImportFormatError(source, ["expected a JSON array with one object per request"])
    problems = [
        f"item {number}: expected a JSON object"
        for number, item in enumerate(payload, start=1)
        if not isinstance(item, dict)
    ]
    if problems:
        raise ImportFormatError(source, problems)
    items = tuple(
        Item(f"item {number}", tuple((clean_text(_kept(key)) or "(no name)", value) for key, value in item.items()))
        for number, item in enumerate(payload, start=1)
    )
    columns = tuple(dict.fromkeys(column for item in items for column, _value in item.values))
    return Export(source, columns, items, tuple(_renamed([key for item in payload for key in item])))


def load_export(path: str | None = None) -> Export:
    """The export at ``path``, or the bundled synthetic one: a table for a ``.csv`` or
    ``.tsv`` file, a JSON array for any other. Raises ImportFormatError."""

    if path == "-":
        raise ImportFormatError(
            "standard input", ["standard input is not read; save the export as a file and pass its path"]
        )
    if path is None:
        text = bundled_path(EXPORT_FILE).read_text(encoding="utf-8")
        return _csv_export(text, BUNDLED_SOURCE, [])
    if path.lower().endswith(SPREADSHEET_SUFFIXES):
        raise ImportFormatError(path, ["this is a spreadsheet workbook; save the sheet as CSV and pass the .csv file"])
    table = path.lower().endswith(CSV_SUFFIXES)
    try:
        text, notes = read_csv_text(path) if table else (read_utf8(path), [])
    except OSError as exc:
        raise ImportFormatError(path, [f"cannot read the file: {exc.strerror or exc}"]) from None
    except UnicodeDecodeError as exc:
        raise ImportFormatError(path, [f"cannot read the file: {not_utf8(exc)}"]) from None
    return _csv_export(text, path, notes) if table else _json_export(text, path)


# --- Mapping -----------------------------------------------------------------


def field_of(column: str) -> tuple[str | None, str | None]:
    """The request field a column fills, or None and why the column is not copied."""

    name = normalise_field_name(column)
    if name in COLUMNS:
        return COLUMNS[name], None
    if name.startswith("x_"):
        return name, None
    if name in LEFT_TO_A_PERSON:
        return None, LEFT_TO_A_PERSON[name]
    if name in (*NOT_ASKED, "facts"):
        return None, SET_BY_LEGAL
    meant = misspelled_field(name)
    return None, f"looks like {meant!r}; rename the column if it is" if meant else NOT_A_FIELD


def _text(value: Any) -> tuple[str, bool, bool]:
    """A value of the export as the text of a cell, whether it is one value, and whether a
    character of it was replaced."""

    if value is None:
        return "", True, False
    if isinstance(value, bool):
        return str(value).lower(), True, False
    plain = isinstance(value, (str, int, float))
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    kept = _kept(text)
    # A lone carriage return ends a row.
    return clean_text(kept.replace("\r\n", "\n").replace("\r", "\n")), plain, kept != text


def _is_iso_date(text: str) -> bool:
    match = _ISO_DATE.fullmatch(text)
    if not match:
        return False
    try:
        date(*map(int, match.groups()))
    except ValueError:
        return False
    return True


def _reads_as(name: str, text: str) -> Any:
    return BOOLEAN_WORDS.get(text.lower(), text) if name in BOOLEAN_FIELDS else text


def _import_item(position: int, item: Item) -> tuple[dict[str, str], dict[str, Any]]:
    """The row of the request file for one item of the export, and its entry in the review."""

    given: dict[str, list[tuple[str, str]]] = {}
    not_plain: set[str] = set()
    replaced: list[tuple[str, str, str]] = []
    unmapped: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []

    def doubt(name: str, column: str, value: str, reason: str, copied: bool) -> None:
        ambiguous.append(
            {"field": name, "column": column, "value": value, "reason": reason, "copied": copied}
        )

    for column, raw in item.values:
        text, plain, changed = _text(raw)
        if not text:
            continue  # an empty cell states nothing
        name, reason = field_of(column)
        if name is None:
            reason = f"{reason}; {REPLACED}" if changed else reason
            unmapped.append({"column": column, "value": text, "reason": reason})
            continue
        if changed:
            replaced.append((name, column, text))
        if not plain:
            doubt(name, column, text, "a list or an object, not one value", False)
            not_plain.add(name)
        else:
            given.setdefault(name, []).append((column, text))

    row = {"id": f"{DRAFT_PREFIX}{position}"}
    mapped: list[dict[str, Any]] = []
    for name, found in given.items():
        column, text = found[0]
        if name in not_plain or len({_reads_as(name, value) for _column, value in found}) > 1:
            for each, value in found:
                doubt(name, each, value, f"{name} is given in more than one way", False)
            continue
        if name == "requested_by" and "@" in text:
            doubt(name, column, text, "looks like the address of a person; give the role or team", False)
            continue
        if name in DATE_FIELDS and not _is_iso_date(text):
            wrong = (
                "what follows the date is not a complete time; check it"
                if _is_iso_date(text[:10])
                else "not a date written YYYY-MM-DD; check the day and the month"
            )
            doubt(name, column, text, wrong, True)
        if _FORMULA_INSIDE.search(text):
            doubt(
                name, column, text,
                "a spreadsheet that splits at semicolons or tabs would run a part of it as a formula; "
                "that part is copied as it is", True,
            )
        if text.startswith(FORMULA_START):
            doubt(
                name, column, text,
                "a spreadsheet would run it as a formula; written with an apostrophe before it", True,
            )
            text = "'" + text
        row[name] = text
        read = _reads_as(name, text)
        entry: dict[str, Any] = {"field": name, "column": column, "value": text}
        if isinstance(read, bool):
            entry["read_as"] = read
        mapped.append(entry)
    for name, column, text in replaced:
        doubt(name, column, text, f"{REPLACED}; look it up in the export", name in row)

    to_check = [name for name in ALWAYS_ASKED if name not in row]
    # An empty title is refused by validation, and a marker would pass as a title.
    row.update({name: TO_CHECK for name in to_check if name != "title"})
    return row, {
        "request_id": row["id"],
        "source": item.label,
        "title": row.get("title", ""),
        "mapped": mapped,
        "unmapped": unmapped,
        "ambiguous": ambiguous,
        "to_check": to_check,
    }


def render_request_csv(rows: list[dict[str, str]]) -> str:
    """The request file: the columns of ``FILE_FIELDS``, then the export's own x_ columns."""

    own = dict.fromkeys(name for row in rows for name in row if name not in FILE_FIELDS)
    out = io.StringIO()
    writer = csv.DictWriter(out, [*FILE_FIELDS, *own], restval="", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def build_request_import(export: Export, policy: Policy | None = None) -> dict[str, Any]:
    """The request file (``csv``) for an export and its ``review``.

    ``check`` of a request holds what validation says about the values that were copied,
    under ``policy``. It is taken from the request file itself, read as ``validate`` reads
    it; the fields in ``to_check`` are left out of it, because a person fills them. Raises
    ImportFormatError for a value or a column name that the request file cannot hold.
    """

    rules = policy if policy is not None else default_policy()
    filled = [item for item in export.items if any(_text(value)[0] for _column, value in item.values)]
    pairs = [_import_item(position, item) for position, item in enumerate(filled, start=1)]
    # A string of a JSON export can be longer than the CSV reader takes, here and in validate.
    limit = csv.field_size_limit()
    too_long = [
        f"{entry['source']}: {name}: {len(value)} characters; a cell of a request CSV holds at most {limit}"
        for row, entry in pairs
        for name, value in row.items()
        if len(value) > limit
    ]
    names = dict.fromkeys(name for row, _entry in pairs for name in row)
    too_long += [
        f"column {_cut(name)}: a column name of a request CSV holds at most {limit} characters"
        for name in names
        if len(name) > limit
    ]
    if too_long:
        raise ImportFormatError(export.source, too_long)
    text = render_request_csv([row for row, _entry in pairs])
    if _delimiter(text.split("\n", 1)[0]) != ",":
        most = max(names, key=lambda name: name.count(";"))
        raise ImportFormatError(
            export.source,
            [f"column {_cut(most)}: with so many semicolons in the column names the request file "
             "would be split at the semicolons, not at the commas; rename the column"],
        )
    entries = [entry for _row, entry in pairs]
    report = validate_requests(parse_csv(text).requests, rules)
    for index, entry in enumerate(entries):
        entry["check"] = [
            {"severity": issue.severity, "field": issue.field, "message": issue.message}
            for issue in report.issues
            if issue.index == index and issue.field not in entry["to_check"]
        ]
    columns = []
    for column in export.columns:
        name, reason = field_of(column)
        columns.append({"column": column, "field": name, "reason": reason})
    notes = [_kept(note) for note in export.notes]
    notes += [
        f"a spreadsheet that splits at semicolons would run a part of the column name {_cut(name)} as a formula"
        for name in names
        if _FORMULA_INSIDE.search(name)
    ]
    skipped = len(export.items) - len(filled)
    if skipped:
        notes.append(f"{_plural(skipped, 'row')} without a value skipped")
    if not entries:
        notes.append("the export holds no requests")
    elif not any(column["field"] == "title" for column in columns):
        notes.append("no column is read as the title; name it Title or Subject")
    return {
        "csv": text,
        "review": {
            "schema": REVIEW_SCHEMA,
            # The name of a file can hold bytes that are no text.
            "source": _kept(export.source),
            "policy": rules.name,
            "request_file": REQUESTS_FILE,
            "request_count": len(entries),
            "columns": columns,
            "requests": entries,
            "notes": notes,
        },
    }


# --- Reporting ---------------------------------------------------------------


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}{'' if count == 1 else 's'}"


def needs_a_person(entry: dict[str, Any]) -> bool:
    return any(entry[key] for key in ("unmapped", "ambiguous", "to_check", "check"))


def summary_line(review: dict[str, Any]) -> str:
    """How many requests were imported and how many a person has to work on before intake."""

    head = f"{_plural(review['request_count'], 'request')} imported"
    waiting = sum(1 for entry in review["requests"] if needs_a_person(entry))
    if not review["requests"]:
        return f"{head}."
    return f"{head}; {waiting} with something to check before intake."


def _cut(text: str) -> str:
    if len(text) <= MARKDOWN_VALUE_LENGTH:
        return text
    return f"{text[:MARKDOWN_VALUE_LENGTH]}… ({len(text)} characters)"


def _shown(value: Any) -> str:
    return in_markdown(_cut(" ".join(str(value).split()))).replace("|", "\\|")


def _field(name: str) -> str:
    """The name of a field as code, or as text where a character of it would end the code or
    the cell, as the name of an own x_ column can."""

    return _shown(name) if "`" in name or "|" in name else f"`{name}`"


def _table(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    return [*lines, *("| " + " | ".join(row) + " |" for row in rows), ""]


def _request_section(entry: dict[str, Any]) -> list[str]:
    title = _shown(entry["title"]) or "(no title)"
    lines = [f"## {entry['request_id']} ({entry['source']}): {title}", ""]
    if entry["to_check"]:
        names = ", ".join(f"`{name}`" for name in entry["to_check"])
        lines += [f"**To fill, not stated in the export:** {names}.", ""]
    if entry["ambiguous"]:
        lines += ["**Ambiguous:**", ""]
        lines += _table(
            ("Field", "Column", "Value", "Why", "In the request file"),
            [
                (_field(each["field"]), _shown(each["column"]), _shown(each["value"]), each["reason"],
                 "yes" if each["copied"] else "no")
                for each in entry["ambiguous"]
            ],
        )
    if entry["unmapped"]:
        lines += ["**Not mapped, so not in the request file:**", ""]
        lines += _table(
            ("Column", "Value", "Why"),
            [(_shown(e["column"]), _shown(e["value"]), _shown(e["reason"])) for e in entry["unmapped"]],
        )
    if entry["check"]:
        lines += ["**What `validate` says of the copied values:**", ""]
        lines += [f"- {e['severity']}: `{e['field']}`: {_shown(e['message'])}" for e in entry["check"]]
        lines += [""]
    lines += ["Mapped:", ""]
    return lines + _table(
        ("Field", "Column", "Value"),
        [
            (_field(e["field"]), _shown(e["column"]),
             _shown(e["value"]) + (f" (read as {str(e['read_as']).lower()})" if "read_as" in e else ""))
            for e in entry["mapped"]
        ],
    )


def render_review_markdown(review: dict[str, Any]) -> str:
    """The review for a person: what to fill and to check first, then what was copied."""

    lines = [
        "# Request import: review before intake",
        "",
        f"Source: {_shown(review['source'])}. Policy: {_shown(review['policy'])}. {summary_line(review)}",
        "",
        "Nothing was sent and nothing was decided. Values were copied by column name and as "
        "written; nothing was read from a title or a description. Not legal advice.",
        "",
    ]
    lines += [f"- Note: {_shown(note)}" for note in review["notes"]]
    lines += [""] if review["notes"] else []
    lines += ["## Columns", ""]
    lines += _table(
        ("Column", "Request field", "Why not"),
        [
            (_shown(c["column"]), _field(c["field"]) if c["field"] else "none", _shown(c["reason"] or ""))
            for c in review["columns"]
        ],
    )
    for entry in review["requests"]:
        lines += _request_section(entry)
    lines += [
        "## Before intake",
        "",
        f"1. In `{review['request_file']}`, replace every `{TO_CHECK}` and fill every missing title, "
        "from the request or by asking its requester. Do not empty the cell: an empty cell takes "
        "the default (false or none), which can lower the risk.",
        "2. Fill `type` as well. `validate` only warns about a type it does not know, and `triage` "
        "then decides without the type's own rules, which can lower the risk.",
        "3. `sla_breached` is not taken from an export; legal sets it by hand. Where a service level "
        "was missed, add a column `sla_breached` with `yes`. Without it the decision has no "
        "escalation for the missed level.",
        "4. Go through the ambiguous values and the ones that were not mapped.",
        f"5. Give each request a register number in place of its `{DRAFT_PREFIX}` id.",
        "6. Save the file under another name, because another import overwrites it. Then run "
        "`legal-function-os validate`, then `triage`.",
    ]
    return "\n".join(lines) + "\n"


def render_review_json(review: dict[str, Any]) -> str:
    return json.dumps(review, indent=2, ensure_ascii=False) + "\n"


def write_request_import(result: dict[str, Any], output_dir: Path) -> list[Path]:
    """Write the request file and its review, all rendered before the first is written."""

    files = {
        REQUESTS_FILE: result["csv"].encode("utf-8"),
        REVIEW_MARKDOWN_FILE: render_review_markdown(result["review"]).encode("utf-8"),
        REVIEW_JSON_FILE: render_review_json(result["review"]).encode("utf-8"),
    }
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (output_dir / name).write_bytes(data)
    return [output_dir / name for name in files]
