import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from envguard.parser import parse_annotations, parse_text  # noqa: E402


class ParserTests(unittest.TestCase):
    def test_basic_assignment(self):
        f = parse_text("FOO=bar\n")
        self.assertEqual(f.values, {"FOO": "bar"})
        self.assertEqual(f.entries[0].line, 1)

    def test_blank_and_comment_lines(self):
        f = parse_text("\n# comment\n   \nA=1\n")
        self.assertEqual(f.values, {"A": "1"})
        self.assertEqual(f.entries[0].line, 4)
        self.assertEqual(f.issues, [])

    def test_export_prefix(self):
        f = parse_text("export FOO=bar\n")
        e = f.entries[0]
        self.assertEqual((e.key, e.value, e.exported), ("FOO", "bar", True))

    def test_spaces_around_equals(self):
        f = parse_text("FOO = bar\n")
        self.assertEqual(f.values, {"FOO": "bar"})

    def test_double_quotes_and_escapes(self):
        bs, q = chr(92), chr(34)
        text = "FOO=" + q + "a b" + bs + "nc" + bs + "t" + bs + q + "q" + bs + q + q + chr(10)
        f = parse_text(text)
        self.assertEqual(f.values["FOO"], "a b" + chr(10) + "c" + chr(9) + q + "q" + q)
        self.assertEqual(f.entries[0].quote, q)

    def test_single_quotes_literal(self):
        bs, sq, nl = chr(92), chr(39), chr(10)
        text = "FOO=" + sq + "a" + bs + "nb" + sq + nl + "BAR=" + sq + "it" + bs + sq + "s" + sq + nl
        f = parse_text(text)
        self.assertEqual(f.values["FOO"], "a" + bs + "nb")
        self.assertEqual(f.values["BAR"], "it" + sq + "s")

    def test_inline_comment_unquoted(self):
        f = parse_text("FOO=bar # a comment\n")
        self.assertEqual(f.values["FOO"], "bar")
        self.assertEqual(f.entries[0].inline_comment, "a comment")

    def test_hash_without_space_is_value(self):
        f = parse_text("URL=http://x/y#frag\nCOLOR=#ff0000\n")
        self.assertEqual(f.values["URL"], "http://x/y#frag")
        self.assertEqual(f.values["COLOR"], "#ff0000")

    def test_inline_comment_after_quoted(self):
        f = parse_text('FOO="bar # not comment" # real\n')
        self.assertEqual(f.values["FOO"], "bar # not comment")
        self.assertEqual(f.entries[0].inline_comment, "real")

    def test_empty_value(self):
        f = parse_text("FOO=\nBAR= # nothing\n")
        self.assertEqual(f.values, {"FOO": "", "BAR": ""})

    def test_multiline_quoted_value(self):
        f = parse_text('KEY="line1\nline2"\nNEXT=1\n')
        self.assertEqual(f.values["KEY"], "line1\nline2")
        self.assertEqual(f.entries[0].end_line, 2)
        self.assertEqual(f.entries[1].line, 3)

    def test_duplicates_reported(self):
        f = parse_text("A=1\nB=2\nA=3\n")
        self.assertEqual(f.duplicates, {"A": [1, 3]})
        self.assertEqual(f.values["A"], "3")

    def test_invalid_lines(self):
        f = parse_text("just text\n=novalue\n1BAD=x\nOK=1\n")
        self.assertEqual([i.line for i in f.issues], [1, 2, 3])
        self.assertEqual(f.values, {"OK": "1"})

    def test_unterminated_quote(self):
        f = parse_text('FOO="abc\n')
        self.assertTrue(any("unterminated" in i.message for i in f.issues))

    def test_annotations_above_key(self):
        f = parse_text("# Database port\n# @type=int @required\nPORT=5432\n")
        ann = f.entries[0].annotation
        self.assertEqual(ann.type, "int")
        self.assertTrue(ann.required)

    def test_annotations_inline(self):
        f = parse_text("API_URL=https://x # @type=url\nOPT=1 # @optional\n")
        self.assertEqual(f.entries[0].annotation.type, "url")
        self.assertIs(f.entries[1].annotation.required, False)

    def test_annotation_does_not_cross_blank_line(self):
        f = parse_text("# @type=int\n\nPORT=x\n")
        self.assertIsNone(f.entries[0].annotation.type)

    def test_choices_annotation(self):
        ann = parse_annotations("@choices=a|b|c @optional")
        self.assertEqual(ann.choices, ["a", "b", "c"])
        self.assertIs(ann.required, False)

    def test_crlf_and_bom(self):
        f = parse_text("\ufeffA=1\r\nB=2\r\n")
        self.assertEqual(f.values, {"A": "1", "B": "2"})
        self.assertEqual(f.newline, "\r\n")

    def test_escaped_space_and_hash_unquoted(self):
        f = parse_text("A=hello\\ world\nB=x\\#y\n")
        self.assertEqual(f.values["A"], "hello world")
        self.assertEqual(f.values["B"], "x#y")


if __name__ == "__main__":
    unittest.main()
