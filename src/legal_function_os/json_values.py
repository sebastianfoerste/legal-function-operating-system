"""Check one value of a JSON input: its type, its number and its characters.

The capacity simulation and the outcome control tower read their files with these functions,
so both refuse a wrong value in the same words, with the name of its field. The DPA review and
the RaaS deal desk use ``whole_characters`` only.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from legal_function_os.canonical import UNPAIRED_SURROGATE, canonical_problems

# A rate, an effort, a capacity or a threshold above this is a mistake. Far above it a sum has
# no value.
MAX_NUMBER = 1_000_000_000

_KINDS: dict[type, str] = {dict: "a JSON object", list: "a JSON array", str: "text"}


def expect(value: Any, kind: type, field: str) -> Any:
    """``value`` where it is of the ``kind`` (dict, list or str), or ValueError with its field."""

    if not isinstance(value, kind):
        raise ValueError(f"{field} must be {_KINDS[kind]}")
    return value


def number(
    value: Any, read: Callable[[Any], Any], field: str, low: float = 0, high: int = MAX_NUMBER
) -> Any:
    """``value`` as ``read`` (float or int) gives it, or ValueError with its field.

    With a ``low`` of ``-math.inf`` a negative number of any size is taken.
    """

    try:
        found = math.nan if isinstance(value, bool) else read(value)
    except (TypeError, ValueError, OverflowError):
        found = math.nan
    if not low <= found <= high:  # and NaN lies nowhere
        span = "of at most" if low == -math.inf else f"from {low} to"
        raise ValueError(f"{field} must be a number {span} {high:,}")
    return found


def whole_characters(value: Any, field: str = "") -> None:
    """ValueError where a text in ``value`` holds half of a character: no file can hold it."""

    for where, reason in canonical_problems(value, field):
        if reason == UNPAIRED_SURROGATE:
            raise ValueError(f"{where} {reason}")
