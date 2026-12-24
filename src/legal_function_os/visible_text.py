"""A text as a reader can tell it apart from one that looks the same.

The rules match the request types of a policy exactly, so ``dispute`` and ``dispute`` with
a space behind it are two types. Printed as they stand, the two look alike. ``quoted`` and
``escaped`` spell out what a reader cannot see: white space at either end, a run of white
space, a tab, a line break or any other white space than a plain space, a control character
and an invisible one. The escapes are the ones of JSON, so the quoted form is the text as it
can stand in a policy file. A text without any of these is returned as it is.

Letters that look alike, such as a Latin and a Cyrillic one, are not told apart.
"""

from __future__ import annotations

import json
import re
import unicodedata

# Default-ignorable code points outside general category Cf: a combining grapheme joiner,
# Hangul fillers, Khmer and Mongolian inherent vowels and selectors, variation selectors
# and the reserved ones. None is drawn, or each draws a blank. A fixed list, so what reads
# the same does not depend on the Unicode tables of the Python version.
IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\ufe00-\ufe0f\uffa0"
    "\ufff0-\ufff8\U000e0000-\U000e0fff]"
)
# Two that are drawn as a blank without being white space: an empty Braille pattern and a
# musical symbol without a note head.
_BLANKS = "\u2800\U0001d159"
# White space a reader misses or takes for something else: at either end, in a run, and
# everything but a plain space anywhere.
_WHITE_SPACE = re.compile(r"\A\s+|\s+\Z|\s{2,}|[^\S ]")


def _invisible(character: str) -> bool:
    return (
        unicodedata.category(character) in ("Cc", "Cf")
        or character in _BLANKS
        or IGNORABLE.match(character) is not None
    )


def _hidden(text: str) -> set[int]:
    """The positions of the characters of ``text`` that have to be spelled out."""

    positions = {index for match in _WHITE_SPACE.finditer(text) for index in range(*match.span())}
    return positions | {index for index, character in enumerate(text) if _invisible(character)}


def reads_as_itself(text: str) -> bool:
    return not _hidden(text)


def escaped(text: str) -> str:
    """``text`` as it can stand between quotation marks, with what is hidden spelled out."""

    hidden = _hidden(text)
    if not hidden:
        return text
    return "".join(
        "\\u0020"
        if index in hidden and character == " "
        else json.dumps(character, ensure_ascii=index in hidden)[1:-1]
        for index, character in enumerate(text)
    )


def quoted(text: str) -> str:
    """``text`` as it is, or in quotation marks where something in it is spelled out."""

    return text if reads_as_itself(text) else f'"{escaped(text)}"'
