"""Read an ISO 8601 date, clock time or moment the same way under every Python version.

Python's own ``fromisoformat`` takes other forms in each version: 3.10 refuses ``+0100`` and a
fraction of one digit, and only 3.14 and later take ``24:00``. The functions here take every
form that at least one of the versions 3.10 to 3.15 takes, with the value it has there. The
versions differ in one value: 3.11, 3.12 and 3.14 drop an offset of less than a second, and
here it counts, as in 3.13 and 3.15. So a file is read under all of them or under none.
Some of the forms are no ISO 8601. ``tests/test_iso_times.py`` lists them with their values.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone

# 2026-07-06, 20260706, 2026-W28-1, 2026W281, and 2026-W28 or 2026W28 for its Monday. Behind
# 20260706 and 2026W281 two more bytes are skipped, such as an hour.
_DATE = re.compile(
    r"(\d{4})(-?)(?:(\d\d)\2(\d\d)|W(\d\d)(?:\2(\d))?)"
    r"(?:(?<=\d{8}|\d{4}W\d{3})(?:[\0-\x7f]{2}|[\x80-\u07ff]))?",
    re.ASCII,
)
# A date, one character of any kind and a clock time. The digit behind a week is its day, unless
# the clock time needs it: 2026-W28-0700 is the Monday at seven.
_MOMENT = re.compile(
    r"(\d{4}-\d\d-\d\d|\d{8}|\d{4}-W\d\d(?:-\d(?!\d))?|\d{4}W\d\d(?:\d(?!(?:\d\d)+(?!\d)))?)"
    r"(?:.(\d.*))?",
    re.ASCII | re.DOTALL,
)
_FIELDS = r"(\d\d(?::\d\d){0,2}|\d{4}|\d{6})"  # 07, 07:00, 07:00:30, 0700, 070030
_MARK = r"(?:[.,]|(?<=\d\d:\d\d:\d\d):|(?<=\d{6})(?=\d\d))"  # 30.5, 30,5, 07:00:30:5, 07003050
_CLOCK = re.compile(
    rf"""
    (?!.*[\ud800-\udfff])  # half of a character
    (?!(?=24)(?:[^+-]*[+-])?(?:\d\d(?::?\d\d)?[.,]|\d\d:\d\d:\d\d:)\d)  # 24:00 with 07.5 or 30:5
    {_FIELDS}
    (?:{_MARK}(\d+
        |\d{{6}}[^Z+-]*(?=[Z+-])  # what stands between six digits and the offset is skipped
        |\d{{6,}}\0[^Z+-]*)  # and so is what stands behind a NUL
      |[^Z+\-\x80-\U0010ffff](?=[Z+-])  # one ASCII character before the offset, such as a space
      |\0)?
    (?:Z(?:\0.*)?|([+-]){_FIELDS}(?:{_MARK}(\d+|\d{{6,}}\0.*)|\0)?)?
    """,
    re.ASCII | re.DOTALL | re.VERBOSE,
)
# 3.10 skips one character before the offset, and there that can be a Z: 09:00Z+01:00.
_TWO_ZONES = re.compile(r"(?!24)\d\d(:\d\d){0,2}Z[+-]\d\d:\d\d(:\d\d(\.\d{6})?)?", re.ASCII)


def _numbers(fields: str, fraction: str | None) -> tuple[int, int, int, int]:
    """Hours, minutes, seconds and microseconds. What is finer than those is cut."""

    digits = fields.replace(":", "").ljust(6, "0") + (fraction or "")[:6].ljust(6, "0")
    return int(digits[:2]), int(digits[2:4]), int(digits[4:6]), int(digits[6:])


def read_date(text: str, ended: bool = False) -> date:
    """The date of ``text``, or the one after it for a day that has ``ended``. Or ValueError."""

    found = _DATE.fullmatch(text)
    if not found:
        raise ValueError(f"not a date: {text!r}")
    year, _dash, month, day, week, weekday = found.groups()
    if week:
        read = date.fromisocalendar(int(year), int(week), int(weekday or 1))
    elif ended and not int(day):
        return date(int(year), int(month) or 1, 1)  # 3.14 counts on from a day 00
    else:
        read = date(int(year), int(month), int(day))
    return date.fromordinal(read.toordinal() + ended)


def read_clock(text: str) -> time:
    """The clock time of ``text``, with its offset if it has one. Or ValueError."""

    if _TWO_ZONES.fullmatch(text):
        text = text.replace("Z", "")
    found = _CLOCK.fullmatch(text.removeprefix("T"))
    if not found:
        raise ValueError(f"not a clock time: {text!r}")
    fields, fraction, sign, offset, offset_fraction = found.groups()
    clock = _numbers(fields, fraction)
    zone = timezone.utc if "Z" in text else None
    if sign:
        hours, minutes, seconds, micros = _numbers(offset, offset_fraction)
        ahead = timedelta(hours=hours, minutes=minutes, seconds=seconds, microseconds=micros)
        zone = timezone(ahead if sign == "+" else -ahead)
    return time(*(clock if clock != (24, 0, 0, 0) else (0, 0, 0, 0)), tzinfo=zone)


def read_moment(text: str) -> datetime:
    """The date and clock time of ``text``, midnight if it has only a date. Or ValueError."""

    found = _MOMENT.fullmatch(text.replace("Z", "+00:00"))
    if not found:
        raise ValueError(f"not a date and clock time: {text!r}")
    clock = found[2] or "00"
    return datetime.combine(read_date(found[1], ended=clock.startswith("24")), read_clock(clock))
