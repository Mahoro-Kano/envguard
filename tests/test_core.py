import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from envguard.checker import check, validate_type  # noqa: E402
from envguard.differ import diff, mask_value  # noqa: E402
from envguard.syncer import placeholder_for, sync  # noqa: E402
from envguard.parser import parse_text  # noqa: E402


class TmpMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, content):
        p = self.dir / name
        p.write_text(content, encoding="utf-8")
        return str(p)


class TypeValidationTests(unittest.TestCase):
    def test_types(self):
        cases = [
            ("42", "int", True), ("-3", "int", True), ("4.2", "int", False),
            ("3.14", "float", True), ("x", "float", False),
            ("yes", "bool", True), ("OFF", "bool", True), ("maybe", "bool", False),
            ("8080", "port", True), ("0", "port", False), ("70000", "port", False),
            ("https://example.com", "url", True), ("notaurl", "url", False),
            ("a@b.co", "email", True), ("nope", "email", False),
            ('{"a": 1}', "json", True), ("{bad", "json", False),
            ("anything", "str", True),
        ]
        for value, type_name, ok in cases:
            with self.subTest(value=value, type=type_name):
                self.assertEqual(validate_type(value, type_name) is None, ok)


class CheckerTests(TmpMixin, unittest.TestCase):
    def codes(self, result, level=None):
        return sorted(f.code for f in result.findings if level is None or f.level == level)

    def test_ok(self):
        env = self.write(".env", "A=1\nB=x\n")
        ex = self.write(".env.example", "A=\nB=\n")
        r = check(env, ex)
        self.assertTrue(r.ok)
        self.assertEqual(r.findings, [])

    def test_missing_required(self):
        env = self.write(".env", "A=1\n")
        ex = self.write(".env.example", "A=\nB=\n# @optional\nC=\n")
        r = check(env, ex)
        self.assertEqual(self.codes(r, "error"), ["missing-key"])
        self.assertEqual(r.errors[0].key, "B")

    def test_empty_required(self):
        env = self.write(".env", "A=\nB=\n")
        ex = self.write(".env.example", "A=\n# @optional\nB=\n")
        r = check(env, ex)
        self.assertEqual([(f.code, f.key) for f in r.errors], [("empty-value", "A")])
        self.assertTrue(check(env, ex, allow_empty=True).ok)

    def test_extra_key_warning_and_strict(self):
        env = self.write(".env", "A=1\nEXTRA=2\n")
        ex = self.write(".env.example", "A=\n")
        r = check(env, ex)
        self.assertTrue(r.ok)
        self.assertEqual(self.codes(r, "warning"), ["extra-key"])
        self.assertFalse(check(env, ex, strict=True).ok)

    def test_duplicate(self):
        env = self.write(".env", "A=1\nA=2\n")
        ex = self.write(".env.example", "A=\n")
        r = check(env, ex)
        self.assertIn("duplicate-key", self.codes(r, "error"))

    def test_type_mismatch_and_choices(self):
        env = self.write(".env", "PORT=abc\nMODE=weird\nSITE=notaurl\n")
        ex = self.write(
            ".env.example",
            "# @type=port\nPORT=8000\n# @choices=dev|prod\nMODE=dev\nSITE= # @type=url\n",
        )
        r = check(env, ex)
        self.assertEqual(self.codes(r, "error"), ["invalid-choice", "type-mismatch", "type-mismatch"])

    def test_unknown_type_warning(self):
        env = self.write(".env", "A=1\n")
        ex = self.write(".env.example", "# @type=weird\nA=\n")
        r = check(env, ex)
        self.assertTrue(r.ok)
        self.assertIn("unknown-type", self.codes(r, "warning"))

    def test_parse_issue_in_env_is_error(self):
        env = self.write(".env", "A=1\ngarbage\n")
        ex = self.write(".env.example", "A=\n")
        self.assertFalse(check(env, ex).ok)

    def test_json_output(self):
        env = self.write(".env", "A=1\n")
        ex = self.write(".env.example", "A=\nB=\n")
        data = json.loads(check(env, ex).to_json())
        self.assertFalse(data["ok"])
        self.assertEqual(data["summary"]["errors"], 1)


class DifferTests(TmpMixin, unittest.TestCase):
    def test_mask(self):
        self.assertEqual(mask_value(""), "")
        self.assertEqual(mask_value("short"), "***")
        self.assertEqual(mask_value("12345678"), "***")
        self.assertEqual(mask_value("sk-abcdefgh9f2a"), "sk-a****9f2a")

    def test_diff_statuses(self):
        a = self.write("a.env", "SAME=1\nCHANGED=old\nONLY_A=x\n")
        b = self.write("b.env", "SAME=1\nCHANGED=new\nONLY_B=y\n")
        r = diff(a, b)
        statuses = {i.key: i.status for i in r.items}
        self.assertEqual(statuses, {"SAME": "unchanged", "CHANGED": "changed", "ONLY_A": "removed", "ONLY_B": "added"})
        self.assertTrue(r.has_differences)

    def test_json_masked_by_default(self):
        a = self.write("a.env", "TOKEN=sk-aaaaaaaaaaaa1111\n")
        b = self.write("b.env", "TOKEN=sk-bbbbbbbbbbbb2222\n")
        out = diff(a, b).to_json()
        self.assertNotIn("aaaaaaaaaaaa", out)
        self.assertIn("sk-a****1111", out)
        self.assertIn("sk-bbbbbbbbbbbb2222", diff(a, b, show_values=True).to_json())

    def test_identical(self):
        a = self.write("a.env", "A=1\n")
        self.assertFalse(diff(a, a).has_differences)


class SyncerTests(TmpMixin, unittest.TestCase):
    def ph(self, line):
        return placeholder_for(parse_text(line).entries[0])

    def test_placeholders(self):
        self.assertEqual(self.ph("PORT=3000\n"), "3000")
        self.assertEqual(self.ph("DEBUG=True\n"), "true")
        self.assertEqual(self.ph("API_SECRET=abc123\n"), "")
        self.assertEqual(self.ph("STRIPE_SECRET_KEY=sk_live_123\n"), "")
        self.assertEqual(self.ph("DATABASE_URL=postgres://u:pw@db:5432/app\n"), "postgres://u:password@db:5432/app")
        self.assertEqual(self.ph("API_URL=https://api.stripe.com/v1\n"), "https://example.com")
        self.assertEqual(self.ph("APP_URL=http://localhost:8000\n"), "http://localhost:8000")
        self.assertEqual(self.ph("ADMIN_EMAIL=bob@company.org\n"), "user@example.com")
        self.assertEqual(self.ph("TOKEN=your-token-here\n"), "your-token-here")
        self.assertEqual(self.ph("SESSION_SECRET=Zm9vYmFyYmF6cXV4MTIzNDU2\n"), "")

    def test_generate_preserves_comments(self):
        env = self.write(".env", "# App\nAPP_ENV=production\n\n# Secrets\nAPI_KEY=abcd1234efgh5678\nPORT=9000\n")
        out = str(self.dir / ".env.example")
        r = sync(env, out)
        self.assertTrue(r.written)
        self.assertEqual(Path(out).read_text(), "# App\nAPP_ENV=production\n\n# Secrets\nAPI_KEY=\nPORT=9000\n")

    def test_dry_run_writes_nothing(self):
        env = self.write(".env", "A=1\n")
        out = str(self.dir / ".env.example")
        r = sync(env, out, dry_run=True)
        self.assertFalse(Path(out).exists())
        self.assertTrue(r.changed)
        self.assertIn("+A=1", r.unified_diff())

    def test_update_existing_preserves_structure(self):
        env = self.write(".env", "A=1\nNEW=hunter2secret\n")
        out = self.write(".env.example", "# header\n# @type=int\nA=\n\n# tail comment\n")
        r = sync(env, out)
        text = Path(out).read_text()
        self.assertIn("# header\n# @type=int\nA=\n", text)
        self.assertIn("# tail comment", text)
        self.assertIn("NEW=\n", text)
        self.assertEqual(r.added, ["NEW"])
        self.assertEqual(r.kept, ["A"])

    def test_existing_real_secret_replaced(self):
        env = self.write(".env", "API_KEY=whatever\n")
        out = self.write(".env.example", "API_KEY=realSecretValue123\n")
        sync(env, out)
        self.assertEqual(Path(out).read_text(), "API_KEY=\n")

    def test_prune(self):
        env = self.write(".env", "A=1\n")
        out = self.write(".env.example", "A=\nOLD=\n")
        r = sync(env, out, dry_run=True)
        self.assertEqual(r.stale, ["OLD"])
        r = sync(env, out, prune=True)
        self.assertEqual(Path(out).read_text(), "A=\n")

    def test_duplicates_in_source_dropped(self):
        env = self.write(".env", "A=1\nA=2\n")
        out = str(self.dir / ".env.example")
        sync(env, out)
        self.assertEqual(Path(out).read_text(), "A=1\n")

    def test_quoted_placeholder(self):
        env = self.write(".env", 'GREETING="hello world"\n')
        out = str(self.dir / ".env.example")
        sync(env, out)
        self.assertEqual(parse_text(Path(out).read_text()).values["GREETING"], "hello world")


if __name__ == "__main__":
    unittest.main()
