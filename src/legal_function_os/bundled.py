"""Locate the synthetic data shipped inside the package, read the text files a command is
given, and say beforehand which of its outputs cannot be written.

The demo data lives under the package rather than at the repository root so an
installed wheel carries it. That lets a reviewer run the demo without cloning:

    uvx legal-function-os
"""

from __future__ import annotations

import codecs
import json
import os
from collections import Counter
from collections.abc import Callable, Iterable
from importlib import resources
from pathlib import Path
from typing import Any

from legal_function_os.visible_text import quoted

DATA_PACKAGE = "legal_function_os.data"
# Python's JSON reader gives up on a text that breaks no rule of the syntax when a whole
# number has more than 4,300 digits or the values are nested too deeply. How deep is too deep
# depends on the version and the machine, so a fixed limit that each of them can read is used.
MAX_DIGITS = 4300
MAX_NESTING = 500
_FIRST_TOO_LONG = 10**MAX_DIGITS
_TOO_LONG = "has a whole number with too many digits to read"
_TOO_DEEP = "nested too deeply to read"
# How many of the problems the message of one error names; ``problems`` holds all of them.
_NAMED = 5
# How many characters of the place of an object they name, so that long names and many levels
# are not repeated in full in every problem.
_MAX_PLACE = 200


class JsonLimitError(ValueError):
    """JSON that is not read although its syntax is right. ``problems`` says why."""

    def __init__(self, *problems: str) -> None:
        more = f"; and {len(problems) - _NAMED} more" if len(problems) > _NAMED else ""
        super().__init__("; ".join(problems[:_NAMED]) + more)
        self.problems = list(problems)


class RepeatedKeyError(JsonLimitError):
    """An object of the JSON gives a key more than once. Python's reader would keep the last
    value and drop the others without a word, so a contract above 1m could pass as a small one."""


def decode_utf8(data: bytes) -> str:
    """UTF-8 text with an optional byte order mark. A UnicodeDecodeError counts its
    position from the first byte of ``data``, the mark included, as an editor shows it."""

    mark = len(codecs.BOM_UTF8) if data.startswith(codecs.BOM_UTF8) else 0
    try:
        return data[mark:].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnicodeDecodeError(exc.encoding, data, exc.start + mark, exc.end + mark, exc.reason) from None


def read_utf8(path: str | Path) -> str:
    """A text file a command was given (see ``decode_utf8``). Raises OSError when it
    cannot be read and UnicodeDecodeError when it is not UTF-8."""

    return decode_utf8(Path(path).read_bytes())


def not_utf8(exc: UnicodeDecodeError) -> str:
    """Why a file could not be read as text, said the same way by every command."""

    return f"it is not UTF-8 text (byte {exc.object[exc.start]:#04x} at position {exc.start}); save it as UTF-8"


def not_in_encoding(exc: UnicodeEncodeError) -> str:
    """Why a text could not be printed, said the same way by every command."""

    return (
        f"standard output cannot hold the character {exc.object[exc.start]!a} in its encoding; "
        "set PYTHONUTF8=1 to print UTF-8"
    )


def check_limits(value: Any) -> None:
    """Raise JsonLimitError for a decoded value beyond MAX_DIGITS or MAX_NESTING."""

    level = [value]
    for _ in range(MAX_NESTING + 1):
        if any(isinstance(item, int) and abs(item) >= _FIRST_TOO_LONG for item in level):
            raise JsonLimitError(_TOO_LONG)
        inside = [item for item in level if isinstance(item, (dict, list))]
        if not inside:
            return
        level = [
            inner
            for item in inside
            for inner in ([pair[1] for pair in item.items()] if isinstance(item, dict) else item)
        ]
    raise JsonLimitError(_TOO_DEEP)


class JsonObject(dict[str, Any]):
    """A JSON object that knows every pair of its text.

    Python's reader keeps the last value of a key that is given more than once and drops the
    others without a word. So does this object, but ``items`` gives every pair, and so does
    ``json.dumps``, which writes what ``items`` gives.
    """

    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        super().__init__(pairs)
        self._pairs = pairs

    def items(self) -> Any:
        return self._pairs


def parse_json(
    text: str,
    every_pair: bool = False,
    parse_float: Callable[[str], Any] | None = None,
    entry: str = "entry",
) -> Any:
    """The value of a JSON text. ``parse_float`` is the one of ``json.loads``.

    Raises json.JSONDecodeError when the syntax is wrong and JsonLimitError when it is right
    and the text is not read all the same. One reason is a key that an object gives more than
    once (RepeatedKeyError, where ``entry`` names an item of a list, see ``repeated_keys``).
    With ``every_pair`` that is no reason, and the objects are of the kind JsonObject.
    """

    repeated = False

    def one_value_each(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal repeated
        item = dict(pairs)
        repeated = repeated or len(item) < len(pairs)
        return item

    try:
        value = json.loads(
            text, object_pairs_hook=JsonObject if every_pair else one_value_each, parse_float=parse_float
        )
    except json.JSONDecodeError:
        raise
    except RecursionError:
        raise JsonLimitError(_TOO_DEEP) from None
    except ValueError:
        raise JsonLimitError(_TOO_LONG) from None
    check_limits(value)
    if repeated:
        raise RepeatedKeyError(*repeated_keys(text, entry))
    return value


def repeated_keys(text: str, entry: str = "entry") -> list[str]:
    """Each key that an object of a JSON text gives more than once, with the place of the
    object, as problems to print. The entries of a list are counted from 1 and named after it:
    ``agent 2`` is the second one of ``agents``. Those of a list without a name are called
    ``entry``. Only the last value of a repeated key is looked into. Raises what ``parse_json``
    with ``every_pair`` raises."""

    problems: list[str] = []

    def look(value: Any, where: str) -> None:
        if len(where) > _MAX_PLACE:
            where = where[:_MAX_PLACE] + "..."
        if isinstance(value, list):
            for number, inner in enumerate(value, start=1):
                look(inner, f"{where.removesuffix('s') or entry} {number}")
        elif isinstance(value, dict):
            place = f"{where}: " if where else ""
            counts = Counter(key for key, _inner in value.items())
            problems.extend(f"{place}the key {key!r} is given more than once" for key in value if counts[key] > 1)
            for key in value:
                look(value[key], f"{place}{quoted(key)}")

    try:
        look(parse_json(text, every_pair=True), "")
    except RecursionError:  # the caller is deep in the stack itself
        raise JsonLimitError(_TOO_DEEP) from None
    return problems


def unwritable(folders: Iterable[str | None], files: Iterable[str | None] = ()) -> str | None:
    """Why one of these outputs cannot be written, as far as that shows before writing.

    A folder that does not exist yet is created later, and so is the folder of a file.
    """

    new_folders = [(path, Path(path)) for path in folders if path]
    for path in filter(None, files):
        if os.path.isdir(path):
            return f"cannot write {path}: it is a folder"
        if not os.path.exists(path):
            new_folders.append((path, Path(path).parent))
        elif not os.access(path, os.W_OK):
            return f"cannot write {path}: no permission"
    for path, folder in new_folders:
        nearest = folder
        while not os.path.lexists(nearest):
            nearest = nearest.parent
        if not os.path.isdir(nearest):
            return f"cannot write to {path}: {nearest} is not a folder"
        if nearest != Path(path) and not os.access(nearest, os.W_OK | os.X_OK):
            return f"cannot write to {path}: no permission to write in {nearest}"
    return None


def bundled_path(name: str) -> Path:
    """Return the on-disk path of a bundled synthetic data file."""
    resource = resources.files(DATA_PACKAGE).joinpath(name)
    if not resource.is_file():
        raise FileNotFoundError(f"bundled data file is missing: {name}")
    return Path(str(resource))
