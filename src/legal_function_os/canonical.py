"""One text for one JSON value, so that a digest means the same thing everywhere.

``canonical_json`` writes a value as JSON with the keys of every object sorted, no spaces
and every character as it is, and ``canonical_digest`` is the SHA-256 of that text in
UTF-8, in lower-case hex. The policy digest, the decision digest and the share digest are
made this way (docs/adr/0016-digests-and-share-approvals.md), and
``contracts/digest-test-vector.v1.json`` holds expected values.

For the values accepted here the text is the one RFC 8785 (JSON Canonicalization Scheme)
prescribes, so another language can compute the same digest with a library for it. A value
that JSON implementations write or sort differently is refused: a number with a decimal
point or an exponent, a whole number beyond 2**53 - 1, a key with a character above U+FFFF
and text with an unpaired surrogate. Nothing is converted to text on the way.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

# The largest whole number every JSON implementation reads exactly.
MAX_INTEGER = 2**53 - 1

UNPAIRED_SURROGATE = "contains an unpaired surrogate, which is not a character"


def printable(text: str) -> str:
    """``text`` with an unpaired surrogate spelled out, so it can be written as UTF-8."""

    return text.encode("utf-8", "backslashreplace").decode("utf-8")


def has_unpaired_surrogate(text: str) -> bool:
    if text.isascii():
        return False
    return any("\ud800" <= character <= "\udfff" for character in text)


def _sorts_differently(key: str) -> bool:
    return not key.isascii() and any(character > "\uffff" for character in key)


def canonical_problems(value: Any, where: str = "") -> list[tuple[str, str]]:
    """Why ``value`` has no canonical form: a place and a reason each, or an empty list."""

    problems: list[tuple[str, str]] = []
    _check(value, where, problems)
    return problems


def _check(value: Any, where: str, problems: list[tuple[str, str]]) -> None:
    if value is None or isinstance(value, bool):
        return
    if isinstance(value, str):
        if has_unpaired_surrogate(value):
            problems.append((where, UNPAIRED_SURROGATE))
    elif isinstance(value, int):
        if abs(value) > MAX_INTEGER:
            problems.append(
                (where, f"is a whole number beyond {MAX_INTEGER}, which not every program reads exactly")
            )
    elif isinstance(value, float):
        problems.append(
            (where, "is a number with a decimal point or an exponent, which programs write differently")
        )
    elif isinstance(value, dict):
        for key, inner in value.items():
            if not isinstance(key, str):
                problems.append((where, f"has a key that is not text: {key!r}"))
                continue
            place = f"{where}.{key}" if where else key
            if has_unpaired_surrogate(key):
                place = printable(place)
                problems.append((place, UNPAIRED_SURROGATE))
            elif _sorts_differently(key):
                problems.append(
                    (place, "contains a character above U+FFFF, which programs sort differently")
                )
            _check(inner, place, problems)
    elif isinstance(value, (list, tuple)):
        for index, inner in enumerate(value):
            _check(inner, f"{where}[{index}]", problems)
    else:
        problems.append((where, f"is of type {type(value).__name__}, which JSON does not have"))


def canonical_json(value: Any) -> str:
    """The canonical text of ``value``, or ValueError naming each part that has none."""

    problems = canonical_problems(value)
    if problems:
        raise ValueError(
            "no canonical JSON form: "
            + "; ".join(f"{where}: {reason}" if where else reason for where, reason in problems)
        )
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_digest(value: Any) -> str:
    """SHA-256 of the canonical text of ``value``, as 64 lower-case hex digits."""

    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()
