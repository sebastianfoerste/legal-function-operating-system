"""The forms of a date, a clock time and a moment that ``iso_times.py`` reads.

The table is a short form of a comparison with ``fromisoformat`` of Python 3.10 to 3.15 over
more than a million texts. Every text of ``READ`` is taken by at least one of the versions,
and most are refused by another one. No version takes a text of ``REFUSED``.
"""

from __future__ import annotations

import unittest
from collections.abc import Callable
from datetime import date, datetime, time
from itertools import product
from typing import Any

from legal_function_os.iso_times import read_clock, read_date, read_moment

READERS: dict[str, Callable[[str], Any]] = {"moment": read_moment, "clock": read_clock, "date": read_date}
DAY = "2026-07-06"
SEVEN = f"{DAY}T07:00:00"
READ: dict[str, dict[str, tuple[str, ...]]] = {
    "moment": {
        f"{SEVEN}+00:00": (
            f"{SEVEN}Z", f"{SEVEN}+00:00", f"{SEVEN}-00:00", f"{SEVEN}+00", f"{DAY}T07Z", f"{DAY}T07:00Z",
            f"{DAY}T0700Z", "20260706T070000Z", "20260706T07:00Z",
            # The Monday of a week, with its day and without.
            "2026-W28-1T07:00Z", "2026W281T0700Z", "2026-W28T07:00Z", "2026W28T07Z",
            # One character of any kind stands between the date and the clock time.
            f"{DAY} 07:00Z", f"{DAY}t07:00Z", f"{DAY}\u00e907:00Z", f"{DAY}\ud80007:00Z", f"{DAY}007:00Z",
            f"{DAY}\n07:00Z", "2026-W28-1\u066007:00Z",
            "2026-W28-0700Z", "2026W2810700Z", "2026W28110700Z",
            # One character is skipped before the offset.
            f"{SEVEN} Z", f"{SEVEN}.Z", f"{SEVEN}:Z", f"{DAY}T07:Z", f"{DAY}T0700001Z", f"{SEVEN}Z\0",
        ),
        f"{SEVEN}+01:00": (
            f"{SEVEN}+01", f"{SEVEN}+0100", f"{SEVEN}+010000", f"{SEVEN}+00:60", f"{SEVEN}+00:59:60",
            f"{SEVEN} +01:00", f"{SEVEN}x+0100", f"{SEVEN}+01:00\0",
        ),
        f"{SEVEN}-23:59": (f"{SEVEN}-23:59", f"{SEVEN}-2359"),
        f"{SEVEN}+00:00:00.500000": (f"{SEVEN}+00:00:00.5",),
        f"{SEVEN}.500000+00:00": (
            f"{SEVEN}.5Z", f"{SEVEN},5Z", f"{SEVEN}.500Z", f"{SEVEN}:5Z", f"{DAY}T070000.5Z",
            f"{DAY}T07000050Z", f"{DAY}T07:00.5Z", f"{DAY}T07.5Z",
        ),
        f"{SEVEN}.123456+02:00": (
            f"{SEVEN}.123456+02:00", f"{SEVEN}.123456789+02:00", f"{SEVEN}.123456 \u00e9 +02:00",
            f"{SEVEN}.1234569\0x+02:00",
        ),
        # 24:00 is the midnight that ends the day.
        "2026-07-07T00:00:00+00:00": (
            f"{DAY}T24:00:00Z", f"{DAY}T24:00Z", f"{DAY}T24Z", f"{DAY}T24:00:00.000Z",
            f"{DAY}T24:00:00.0000009Z", f"{DAY}T24:00 Z", f"{DAY}T24:00:00:Z", "20260706T240000Z", "2026-W28-1T24:00Z",
        ),
        "2027-01-01T00:00:00+00:00": ("2026-12-31T24:00Z", "2027-01-00T24:00Z", "2027-00-00T24:00Z"),
        "2028-02-29T00:00:00+01:00": ("2028-02-28T24:00+01:00",),
        # Without an offset there is no time zone.
        f"{SEVEN}": (SEVEN, f"{DAY} 07", "20260706T0700", f"{SEVEN}\0"),
        f"{DAY}T00:00:00": (DAY, "20260706", "2026-W28", "2026W281", f"{DAY}Z"),
    },
    "clock": {
        "09:00:00": ("09:00", "09", "0900", "090000", "09:00:00", "T09:00", "T0900", "09:00\0"),
        "09:00:30.500000": ("09:00:30.5", "09:00:30,5", "09:00:30:5", "09003050", "09:00:30.500000\0 x"),
        "09:00:00.500000": ("09:00.5", "09,5", "0900.5"),
        "09:00:00+00:00": ("09:00Z", "0900Z", "T09Z", "09:00 Z", "09:00Z\0\n", "09:00-00:00"),
        "09:00:00+01:00": (
            "09:00+01:00", "09:00+01", "0900+0100", "09:00 +01:00", "09:00Z+01:00", "09Z+01:00:00",
            "09:00Z+01:00:00.000000", "09:00+01:00:00.000000\0-x",
        ),
        "00:00:00": ("00:00", "24:00", "24", "2400", "24:00:00", "24:00:00.0"),
    },
    "date": {
        "2026-01-01": ("2026-01-01", "20260101", "2026-W01-4", "2026W014", "2026010112", "20260101\r\n", "2026W014\u00e9"),
        "2025-12-29": ("2026-W01", "2026W01", "2026-W01-1"),
        "2021-01-01": ("2020-W53-5",),
    },
}
REFUSED: dict[str, tuple[str, ...]] = {
    "moment": (
        "", "T", "2026", "2026-07", "2026-7-6", "2026-187", f"{DAY}T", f"{DAY}TT07:00Z", f" {SEVEN}Z", f"{SEVEN}Z ",
        f"{SEVEN}z", f"{SEVEN}+", f"{SEVEN}+1:00", f"{SEVEN}+01:00Z", f"{SEVEN}+01:0000", f"{SEVEN}+24:00",
        f"{SEVEN}-23:60", f"{SEVEN}  Z", f"{SEVEN}\u00e9Z", f"{SEVEN}\u221201:00", f"{SEVEN}.5 Z", f"{SEVEN}.123456x",
        f"{SEVEN}.123456\ud800Z", f"{SEVEN}.5_0Z", f"{SEVEN}.5\0", f"{SEVEN}\0\0", f"{SEVEN}\0\n", f"{DAY}T7:00Z", f"{DAY}T07:0Z", f"{DAY}T07:0000Z",
        f"{DAY}T0700:00Z", f"{DAY}T07:60Z", f"{DAY}T07:00:60Z", f"{DAY}T25:00Z", f"{DAY}T24:01Z", f"{DAY}T24:00:01Z",
        f"{DAY}T24.0Z", f"{DAY}T24:00:00:0Z", f"{DAY}T24:00+01.5", f"{DAY}T\u0660\u0667:00Z", "\u0662026-07-06T07:00Z",
        "2026-07-00T07:00Z", "2026-02-29T07:00Z", "2026-06-31T24:00Z", "2026-13-01T07:00Z", "0000-01-01T07:00Z",
        "9999-12-31T24:00Z", "2026-0706T07:00Z", "202607-06T07:00Z", "2026-W281T07:00Z", "2026W28-1T07:00Z",
        "2026-W54-1T07:00Z", "2026-W28-0T07:00Z", "2026-W28-8T07:00Z", "2026-w28-1T07:00Z", "2026W2811Z",
    ),
    "clock": (
        "", "T", "TT09", "t09:00", "9", "9:00", "9am", "09:", "09:00:", "09:0000", "0900:00", "09:00:00.", "0900001",
        "09:60", "09:00:60", "25:00", "24:01", "24.0", "24:00:00:0", "24:00.0", "24:00:00.5", " 09:00",
        "09:00 ", "09:00\n", "09:00z", "09:00ZZ", "0900Z+01:00", "09:00Z+0100", "24:00Z+01:00", "09:00+24:00", "+09:00",
        "\u0660\u0669:00", "09:00:00.123456x", "09:00:00.123456\0+x", "09:00\ud800",
    ),
    "date": (
        "", "2026", "2026-01", "202601", "2026-1-1", "2026-001", "2026001", "2026-0101", "202601-01", "2026/01/01",
        "2026-01-01 ", " 2026-01-01", "20260101 ", "20260101123", "2026-01-01T00:00", "2026-01-00", "2026-02-29",
        "2026-W014", "2026W01-4", "2026-W01-0", "2026-W01-8", "2026-W00", "2026-W54", "0000-01-01", "0000W011",
        "2026-01-0\u0661", "2026-w01-4", "20260101\u20ac",
    ),
}


def value_of(read: Callable[[str], Any], text: str) -> str | None:
    try:
        return str(read(text).isoformat())
    except ValueError:
        return None


class IsoTimes(unittest.TestCase):
    def test_a_form_of_one_version_is_read_under_every_one(self) -> None:
        for kind, values in READ.items():
            for value, texts in values.items():
                for text in texts:
                    with self.subTest(kind=kind, text=ascii(text)):
                        self.assertEqual(value_of(READERS[kind], text), value)

    def test_what_every_version_refuses_stays_refused(self) -> None:
        for kind, texts in REFUSED.items():
            for text in texts:
                with self.subTest(kind=kind, text=ascii(text)):
                    self.assertIsNone(value_of(READERS[kind], text))

    def test_what_this_version_reads_has_its_value(self) -> None:
        native: dict[str, Callable[[str], Any]] = {
            "moment": lambda text: datetime.fromisoformat(text.replace("Z", "+00:00")),
            "clock": time.fromisoformat,
            "date": date.fromisoformat,
        }
        days = [DAY, "20260706", "2026-W28-1", "2026W281", "2026-W28", "2026W28", "2028-02-29", "2026-02-29", "2026W28110"]
        clocks = [
            fields + rest
            for fields in ("07", "0730", "07:30", "073015", "07:30:15", "24", "24:00", "240000", "24:00:00")
            for rest in ("", ".", ".5", ",123", ":5", "50", "7", ".123456", ".1234567", " ", "x", "\0", ".000000 x")
        ]
        offsets = ["", "Z", "+01", "-0130", "+01:30", "+01:30:15", "+01:00:00.250000", "+00:75", "+24:00", "z", "Z+01:00"]
        clocks = [clock + offset for clock, offset in product(clocks, offsets)]
        moments = [day + between + clock for day, between, clock in product(days, ("T", " ", "-", ""), clocks)]
        texts = {"moment": moments, "clock": clocks + [f"T{clock}" for clock in clocks], "date": days}
        for kind, read in native.items():
            texts[kind] += [text for listed in READ[kind].values() for text in listed]
            taken = 0
            for text in texts[kind]:
                value = value_of(read, text)
                # The offset below a second is read with the value of 3.15, where others drop it.
                if value is not None and not text.endswith("+00:00:00.5"):
                    taken += 1
                    self.assertEqual(value_of(READERS[kind], text), value, ascii(text))
            self.assertGreater(taken, 0, kind)


if __name__ == "__main__":
    unittest.main()
