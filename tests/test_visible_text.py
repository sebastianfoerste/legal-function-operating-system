"""What a reader cannot see in a text is spelled out, and every other text stays as it is."""

from __future__ import annotations

import json
import unittest

from legal_function_os.visible_text import escaped, quoted, reads_as_itself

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


if __name__ == "__main__":
    unittest.main()
