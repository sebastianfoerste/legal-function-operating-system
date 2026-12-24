"""A text as a reader can tell it apart from one that looks the same.

The rules match the request types of a policy exactly, so ``dispute`` and ``dispute`` with
a space behind it are two types. Printed as they stand, the two look alike. ``quoted`` and
``escaped`` spell out what a reader cannot see: white space at either end, a run of white
space, a tab, a line break or any other white space than a plain space, a control character
and an invisible one. The escapes are the ones of JSON, so the quoted form is the text as it
can stand in a policy file. A text without any of these is returned as it is.

``in_markdown`` escapes what a renderer would take for markup, so a text of the policy reads
as itself on a rendered page too.

``visible_length`` counts the characters a reader sees, for a text that has to say
something. The characters that are not seen are fixed lists, so neither the count nor the
spelling depends on the Unicode tables of the Python version.

Letters that look alike, such as a Latin and a Cyrillic one, are not told apart.
"""

from __future__ import annotations

import json
import re

# Default-ignorable code points outside general category Cf: a combining grapheme joiner,
# Hangul fillers, Khmer and Mongolian inherent vowels and selectors, variation selectors
# and the reserved ones. None is drawn, or each draws a blank.
IGNORABLE = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2065\u3164\ufe00-\ufe0f\uffa0"
    "\ufff0-\ufff8\U000e0000-\U000e0fff]"
)
# The format characters (general category Cf of Unicode 15.1), such as a zero-width space, a
# word joiner, a soft hyphen or a byte order mark.
_FORMAT = (
    "\u00ad\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u180e\u200b-\u200f"
    "\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff\ufff9-\ufffb\U000110bd\U000110cd"
    "\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0001"
    "\U000e0020-\U000e007f"
)
# What is spelled out beside white space: the characters above, the control characters, and
# two that are drawn as a blank without being white space, an empty Braille pattern and a
# musical symbol without a note head.
_INVISIBLE = re.compile(f"{IGNORABLE.pattern}|[{_FORMAT}\x00-\x1f\x7f-\x9f\u2800\U0001d159]")
# What ``visible_length`` leaves out. The pilot of the supervised agent counts its reasons by
# the same characters (_visible_length in supervised-agent/src/pilot/service.py), and a test
# there compares the two: beside the first two lists the control characters without tab, line
# feed and carriage return, which are white space, the empty Braille pattern, the object
# replacement character and the private-use code points.
_NOT_SEEN = re.compile(
    f"{IGNORABLE.pattern}|[{_FORMAT}\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2800\ufffc"
    "\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]"
)
# White space a reader misses or takes for something else: at either end, in a run, and
# everything but a plain space anywhere.
_WHITE_SPACE = re.compile(r"\A\s+|\s+\Z|\s{2,}|[^\S ]")


def _hidden(text: str) -> set[int]:
    """The positions of the characters of ``text`` that have to be spelled out."""

    return {
        index
        for pattern in (_WHITE_SPACE, _INVISIBLE)
        for match in pattern.finditer(text)
        for index in range(*match.span())
    }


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


# What Markdown can read as markup in running text. A character is left alone where it means
# itself, so "<50k", "ai_governance" and an escape such as \u0020 print as they are.
_MARKUP = re.compile(
    r"\\(?=[!-/:-@\[-`{-~]|\Z)"  # a backslash that would escape what follows
    r"|[`*\[\]]"
    r"|<(?=[A-Za-z/!?]|[^\s<>@]+@[^\s<>@]+>)"  # a tag, a comment, a link or a mail address
    r"|&(?=(?:[A-Za-z][A-Za-z0-9]*|#[0-9]+|#[xX][0-9A-Fa-f]+);)"
    r"|_+|~+"
)
# A bare address, which GitHub shows as a link with its backslashes. With one behind the
# "www" or the "https" it is text, and its other escapes work.
_ADDRESS = re.compile(r"(?<![A-Za-z])(www(?=\.\S*\\)|(?i:https?|ftp)(?=://\S*\\))")
# What opens a heading, a list, a quote or a rule at the start of a line. A fence is a run of
# backticks or tildes, which are escaped wherever they stand.
_BLOCK = re.compile(r"\A(?=(?:#{1,6}|[-+])(?: |\Z)|>|(?:- ?){3,}\Z)")
_NUMBERED = re.compile(r"\A([0-9]{1,9})(?=[.)](?: |\Z))")


def _escape_markup(match: re.Match[str]) -> str:
    found, text = match.group(), match.string
    before, after = text[: match.start()][-1:], text[match.end() :][:1]
    if found[0] == "_" and before.isalnum() and after.isalnum():
        return found  # inside a word it is no emphasis
    if found == "~" and not before.strip() and after.isalnum():
        return found  # it could only open a run that nothing closes
    return "".join("\\" + character for character in found)


def in_markdown(text: str) -> str:
    """``text`` as Markdown source that a renderer shows as ``text``, for the inside of a line."""

    return _ADDRESS.sub(r"\1\\", _MARKUP.sub(_escape_markup, text))


def markdown_paragraph(text: str) -> str:
    """``text`` as ``in_markdown`` writes it, for a line that starts with it."""

    return _NUMBERED.sub(r"\1\\", _BLOCK.sub(r"\\", in_markdown(text)))


def visible_length(text: str) -> int:
    """How many characters of ``text`` a reader sees; a run of white space counts as one."""

    return len(" ".join(_NOT_SEEN.sub("", text).split()))
