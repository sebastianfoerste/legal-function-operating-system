"""Read legal requests from a JSON or CSV file, standard input or the bundled synthetic set."""

from __future__ import annotations

import codecs
import csv
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from legal_function_os.bundled import (
    JsonLimitError,
    bundled_path,
    decode_utf8,
    not_utf8,
    parse_json,
    read_utf8,
)
from legal_function_os.intake_csv import CsvFormatError, parse_csv


class InputError(ValueError):
    """The requests could not be read. The message is meant for the person running the CLI."""


@dataclass
class RequestInput:
    requests: Any
    source: str
    # Human labels for each request, e.g. "row 4" for a CSV line; defaults to "request N".
    labels: list[str] = field(default_factory=list)
    # Things the person running the CLI should know about how the input was read.
    notes: list[str] = field(default_factory=list)

    def locate(self, index: int) -> str:
        if index < len(self.labels):
            return self.labels[index]
        return f"request {index + 1}"


def _parse_json(text: str, source: str) -> Any:
    try:
        return parse_json(text, entry="request")
    except json.JSONDecodeError as exc:
        raise InputError(f"{source} is not valid JSON: {exc}") from None
    except JsonLimitError as exc:
        raise InputError(f"{source}: {exc}") from None


def read_csv_text(path: str) -> tuple[str, list[str]]:
    """The text of a CSV file as a spreadsheet saves it, and a note where it is not UTF-8.
    Raises OSError when the file cannot be read."""

    data = Path(path).read_bytes()
    try:
        if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            # Excel's "Unicode Text" export.
            return data.decode("utf-16"), []
        return data.decode("utf-8-sig"), []
    except UnicodeDecodeError:
        # Excel's plain "CSV" export uses the Windows code page, not UTF-8.
        return data.decode("cp1252", errors="replace"), [
            f"{path} is not UTF-8; it was read as Windows-1252 (Excel's CSV default)"
        ]


def _load_csv(path: str) -> RequestInput:
    try:
        text, notes = read_csv_text(path)
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc.strerror or exc}") from None
    try:
        table = parse_csv(text)
    except (CsvFormatError, csv.Error) as exc:
        raise InputError(f"{path} is not a usable request table: {exc}") from None
    return RequestInput(table.requests, path, table.labels, [*notes, *table.notes])


CSV_SUFFIXES = (".csv", ".tsv")
SPREADSHEET_SUFFIXES = (".xlsx", ".xlsm", ".xls", ".ods", ".numbers")


def load_requests(path: str | None) -> RequestInput:
    """Load requests from ``path``.

    A ``.csv`` (or ``.tsv``) file holds one request per row; any other file holds a
    JSON array. ``-`` reads JSON from standard input, and None the bundled synthetic set.
    """

    if path is None:
        source = bundled_path("sample_requests.json")
        return RequestInput(_parse_json(source.read_text(encoding="utf-8"), str(source)), str(source))
    if path == "-":
        # The bytes, decoded here: the locale decides how sys.stdin decodes, and under a C
        # or UTF-8-mode locale it turns bytes that are not UTF-8 into surrogates silently.
        stream = getattr(sys.stdin, "buffer", None)
        try:
            text = sys.stdin.read() if stream is None else decode_utf8(stream.read())
        except UnicodeDecodeError as exc:
            raise InputError(f"cannot read standard input: {not_utf8(exc)}") from None
        return RequestInput(_parse_json(text, "standard input"), "standard input")
    if path.lower().endswith(CSV_SUFFIXES):
        return _load_csv(path)
    if path.lower().endswith(SPREADSHEET_SUFFIXES):
        raise InputError(
            f"{path} is a spreadsheet workbook; save the sheet as CSV (CSV UTF-8 in Excel) "
            "and pass the .csv file"
        )
    try:
        text = read_utf8(path)
    except OSError as exc:
        raise InputError(f"cannot read {path}: {exc.strerror or exc}") from None
    except UnicodeDecodeError as exc:
        raise InputError(f"cannot read {path}: {not_utf8(exc)}") from None
    return RequestInput(_parse_json(text, path), path)
