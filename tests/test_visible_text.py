"""What a reader cannot see in a text is spelled out, and every other text stays as it is."""

from __future__ import annotations

import json
import unittest

from legal_function_os.visible_text import (
    escaped,
    in_markdown,
    markdown_paragraph,
    quoted,
    reads_as_itself,
    visible_length,
)

# Texts that look like "dispute" or "vendor contract", or like nothing, and how they print.
SPELLED_OUT = {
    "dispute ": '"dispute\\u0020"',
    " dispute": '"\\u0020dispute"',
    "vendor  contract": '"vendor\\u0020\\u0020contract"',
    "vendor\tcontract": '"vendor\\tcontract"',
    "vendor\ncontract": '"vendor\\ncontract"',
    "vendor\r\ncontract": '"vendor\\r\\ncontract"',
    "vendor \ncontract": '"vendor\\u0020\\ncontract"',
    "vendor\xa0contract": '"vendor\\u00a0contract"',
    "vendor\u202fcontract": '"vendor\\u202fcontract"',
    "vendor\u2028contract": '"vendor\\u2028contract"',
    "dispute\u200b": '"dispute\\u200b"',
    "dis\u00adpute": '"dis\\u00adpute"',
    "\ufeffdispute": '"\\ufeffdispute"',
    "\u202edispute": '"\\u202edispute"',
    "dispute\x00": '"dispute\\u0000"',
    "dispute\x7f": '"dispute\\u007f"',
    "dispute\x85": '"dispute\\u0085"',
    "dispute\u3164": '"dispute\\u3164"',
    "dispute\ufe0f": '"dispute\\ufe0f"',
    "dispute\u2800": '"dispute\\u2800"',
    "dispute\U000e0020": '"dispute\\udb40\\udc20"',
    " ": '"\\u0020"',
    'a "b" \\ c ': '"a \\"b\\" \\\\ c\\u0020"',
    "Prüfung\u200b – x": '"Prüfung\\u200b – x"',
}
AS_THEY_ARE = (
    "",
    "dispute",
    "vendor contract",
    "Kauf und Miete",
    "Corporate / GC",
    ">1m",
    "Prüfung – Straße",
    'the "blue" team',
    "back\\slash \\u0020",
    "a|b",
    "合同審査",
    "\U0001f600",
)


# Texts a Markdown renderer would change, and the source that it shows as the text. Rendered
# with cmark-gfm and markdown-it on 2026-12-24, each of them and random mixtures of their
# parts gave the text again; neither renderer is part of this repository.
ESCAPED_MARKUP = {
    "__init__": r"\_\_init\_\_",
    "_note": r"\_note",
    "note_": r"note\_",
    "a_ b": r"a\_ b",
    "*star*": r"\*star\*",
    "`code`": r"\`code\`",
    "a`b": r"a\`b",
    "<noch offen>": r"\<noch offen>",
    "</b>": r"\</b>",
    "<!-- draft": r"\<!-- draft",
    "<?x": r"\<?x",
    "Legal <1st-line@x.example>": r"Legal \<1st-line@x.example>",
    "<.a@b>": r"\<.a@b>",
    "<#a@x.example>": r"\<#a@x.example>",
    "&copy; &#35; &#x41;": r"\&copy; \&#35; \&#x41;",
    "[a](b)": r"\[a\](b)",
    "Legal [DE]": r"Legal \[DE\]",
    "~~gone~~": r"\~\~gone\~\~",
    "~gone~": r"~gone\~",
    "a\\|b": r"a\\|b",
    "a\\": "a\\\\",
    "\\*": r"\\\*",
    "https://x.example/_a_": r"https\://x.example/\_a\_",
    "see www.x.example/*": r"see www\.x.example/\*",
}
# Texts that a renderer shows as they are.
NO_MARKUP = (
    *("", "ai_governance", "a__b", "50k-250k", "<50k", "<1m>", ">1m", "a > b < c", "R & D", "A&B"),
    *("~50k", "C:\\Team", "\"dispute\\u0020\"", "# one", "- one", "1. one", "a|b"),
    *("https://x.example/legal_ops", "www.x.example", "Prüfung – Straße", "$5", "x!", "(a)"),
)
# The same at the start of a line, where some open a block.
AT_THE_START = {
    "# one": r"\# one",
    "###### one": r"\###### one",
    "#": r"\#",
    "- one": r"\- one",
    "+ one": r"\+ one",
    "* one": r"\* one",
    "-": r"\-",
    "---": r"\---",
    "- - -": r"\- - -",
    "1. one": r"1\. one",
    "12) one": r"12\) one",
    "> one": r"\> one",
    ">1m": r"\>1m",
    "```": r"\`\`\`",
    "~~~": r"\~\~\~",
    "___": r"\_\_\_",
    "<b>": r"\<b>",
}
AT_THE_START_AS_THEY_ARE = (
    *("One policy", "#one", "####### one", "-5 %", "--", "+1", "1.5 days", "2026", "1234567890. one", "<50k"),
)


class VisibleTextTests(unittest.TestCase):
    def test_what_a_reader_cannot_see_is_spelled_out(self) -> None:
        for text, printed in SPELLED_OUT.items():
            with self.subTest(printed):
                self.assertFalse(reads_as_itself(text))
                self.assertEqual(quoted(text), printed)
                self.assertEqual(f'"{escaped(text)}"', printed)
                # The quoted form is the text as a policy file can hold it.
                self.assertEqual(json.loads(printed), text)
        self.assertEqual(len(set(SPELLED_OUT.values())), len(SPELLED_OUT))

    def test_a_text_that_reads_as_itself_is_not_changed(self) -> None:
        for text in AS_THEY_ARE:
            with self.subTest(text):
                self.assertTrue(reads_as_itself(text))
                self.assertEqual((quoted(text), escaped(text)), (text, text))

    def test_what_a_renderer_takes_for_markup_gets_a_backslash(self) -> None:
        for text, source in ESCAPED_MARKUP.items():
            with self.subTest(text):
                self.assertEqual(in_markdown(text), source)
        for text in NO_MARKUP:
            with self.subTest(text):
                self.assertEqual(in_markdown(text), text)

    def test_the_start_of_a_line_opens_no_block(self) -> None:
        for text, source in AT_THE_START.items():
            with self.subTest(text):
                self.assertEqual(markdown_paragraph(text), source)
        for text in AT_THE_START_AS_THEY_ARE:
            with self.subTest(text):
                self.assertEqual(markdown_paragraph(text), text)

    def test_the_length_is_what_a_reader_sees(self) -> None:
        for text, length in {
            "": 0,
            "K": 1,
            "Straße 5": 8,
            "合同審査": 4,
            " \t\n\u00a0\u3000": 0,
            "  a \n\t b  ": 3,
            "a\u200bb": 2,
            "a \u200b b": 3,
            "a\x0bb": 2,
            "\u2800" * 20: 0,
            "\ufffc\ue000\uf8ff\U000f0000\U0010fffd": 0,
            # Beside the lists: a noncharacter, a combining mark, the first Braille dot.
            "\U0010ffff\u0301\u2801": 3,
        }.items():
            with self.subTest(text):
                self.assertEqual(visible_length(text), length)

    def test_the_unicode_tables_of_the_python_version_do_not_count(self) -> None:
        # Format characters that joined Unicode after the tables of Python 3.10.
        for added in ("\u0890", "\u0891", "\U00013439", "\U0001343f"):
            with self.subTest(f"U+{ord(added):04X}"):
                self.assertEqual(visible_length(added), 0)
                self.assertFalse(reads_as_itself(added))
        # A code point that no version of the tables has assigned is seen.
        self.assertEqual((visible_length("\u0378"), reads_as_itself("\u0378")), (1, True))


if __name__ == "__main__":
    unittest.main()
