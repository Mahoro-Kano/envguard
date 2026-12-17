import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from envguard.scanner import scan_paths, scan_text, shannon_entropy  # noqa: E402

# Fake credentials assembled at runtime so this test file does not trip secret scanners.
AWS = "AKIA" + "1234567890ABCDEF"
GHP = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
OPENAI = "sk-" + "aB3dE5gH7jK9mN1pQ3sT5vX7" + "T3BlbkFJ" + "zY9xW7vU5tS3rQ1p"
ANTHROPIC = "sk-ant-" + "api03-Zx9Yw8Vu7Ts6Rq5Po4Nm3Lk2Ji1Hg0Fe"
STRIPE = "sk_" + "live_" + "4eC39HqLyjWDarjtT1zdp7dc"
SLACK = "xoxb-" + "123456789012-1234567890123-abcdefghijklmnopqrstuvwx"
PRIV = "-----BEGIN " + "RSA PRIVATE KEY-----"


def rules(findings):
    return sorted(f.rule for f in findings)


class ScanTextTests(unittest.TestCase):
    def test_aws(self):
        self.assertIn("aws-access-key-id", rules(scan_text("aws_key = " + AWS)))

    def test_aws_secret(self):
        line = "AWS_SECRET_ACCESS_KEY=" + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
        self.assertIn("aws-secret-access-key", rules(scan_text(line)))

    def test_github(self):
        self.assertIn("github-pat", rules(scan_text("token: " + GHP)))
        fine = "github_pat_" + "11ABCDEFG0aBcDeFgHiJkL_mnopqrstuvwxyz0123456789"
        self.assertIn("github-fine-grained-pat", rules(scan_text(fine)))

    def test_openai_anthropic(self):
        self.assertIn("anthropic-api-key", rules(scan_text(ANTHROPIC)))
        found = rules(scan_text("OPENAI_API_KEY=" + OPENAI))
        self.assertIn("openai-api-key", found)
        self.assertNotIn("anthropic-api-key", found)

    def test_stripe_slack(self):
        self.assertIn("stripe-secret-key", rules(scan_text(STRIPE)))
        self.assertIn("slack-token", rules(scan_text(SLACK)))

    def test_private_key(self):
        self.assertIn("private-key", rules(scan_text(PRIV)))

    def test_database_url(self):
        self.assertIn("database-url-password", rules(scan_text("DATABASE_URL=postgres://admin:S3cr3tPw@db:5432/app")))  # envguard:ignore
        self.assertIn("database-url-password", rules(scan_text("mongodb+srv://u:p4ssw0rdX@cluster/db")))  # envguard:ignore
        self.assertEqual(scan_text("DATABASE_URL=postgres://user:password@localhost:5432/app"), [])
        self.assertEqual(scan_text("DATABASE_URL=postgres://localhost:5432/app"), [])

    def test_high_entropy_assignment(self):
        line = 'api_token = "Zx8!kQ2@vL9#pR4$tY7&wN1"'  # envguard:ignore
        self.assertIn("high-entropy-assignment", rules(scan_text(line)))
        self.assertEqual(scan_text('api_token = "your-api-token-here"'), [])
        self.assertEqual(scan_text("password = changeme"), [])

    def test_entropy_can_be_disabled(self):
        line = 'api_token = "Zx8!kQ2@vL9#pR4$tY7&wN1"'  # envguard:ignore
        self.assertEqual(scan_text(line, detect_entropy=False), [])

    def test_inline_suppression(self):
        self.assertEqual(scan_text("KEY=" + AWS + "  # envguard:ignore"), [])
        self.assertEqual(scan_text("# envguard:ignore\nKEY=" + AWS), [])
        self.assertEqual(len(scan_text("KEY=" + AWS)), 1)

    def test_findings_are_redacted(self):
        f = scan_text(AWS)[0]
        self.assertNotIn(AWS, f.match)
        self.assertTrue(f.match.startswith("AKIA"))

    def test_clean_text(self):
        self.assertEqual(scan_text("hello world\nPORT=8000\nDEBUG=true\n"), [])

    def test_entropy_function(self):
        self.assertEqual(shannon_entropy(""), 0.0)
        self.assertLess(shannon_entropy("aaaaaaaa"), 0.01)
        self.assertGreater(shannon_entropy("aB3$xZ9!qW2@"), 3.0)


class ScanPathsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def w(self, rel, content, mode="w"):
        p = self.dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if mode == "wb":
            p.write_bytes(content)
        else:
            p.write_text(content, encoding="utf-8")
        return p

    def test_directory_scan_skips_ignored_dirs_and_binaries(self):
        self.w("app.py", "x = 1\n")
        self.w("leak.env", "AWS=" + AWS + "\n")
        self.w("node_modules/pkg/index.js", AWS)
        self.w(".git/config", AWS)
        self.w("__pycache__/x.py", AWS)
        self.w(".venv/lib/a.py", AWS)
        self.w("image.dat", b"\x00\x01" + AWS.encode(), "wb")
        r = scan_paths([str(self.dir)])
        self.assertEqual(len(r.findings), 1)
        self.assertTrue(r.findings[0].path.endswith("leak.env"))
        self.assertEqual(r.files_scanned, 2)

    def test_gitignore_respected(self):
        self.w(".gitignore", "ignored/\n*.secret\n")
        self.w("ignored/a.txt", AWS)
        self.w("b.secret", AWS)
        self.w("c.txt", AWS)
        r = scan_paths([str(self.dir)])
        self.assertEqual([Path(f.path).name for f in r.findings], ["c.txt"])
        r2 = scan_paths([str(self.dir)], use_gitignore=False)
        self.assertEqual(len(r2.findings), 3)

    def test_exclude_glob(self):
        self.w("a.txt", AWS)
        self.w("fixtures/b.txt", AWS)
        r = scan_paths([str(self.dir)], exclude=["fixtures", "*.txt"])
        self.assertEqual(r.findings, [])

    def test_explicit_file(self):
        p = self.w("a.txt", AWS)
        r = scan_paths([str(p)])
        self.assertEqual(len(r.findings), 1)

    def test_json(self):
        self.w("a.txt", AWS)
        data = json.loads(scan_paths([str(self.dir)]).to_json())
        self.assertFalse(data["ok"])
        self.assertEqual(data["summary"]["findings"], 1)


@unittest.skipUnless(shutil.which("git"), "git not installed")
class StagedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.git("init", "-q")

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.dir, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_staged_scans_index_content(self):
        (self.dir / "staged.txt").write_text("k=" + AWS + "\n")
        (self.dir / "unstaged.txt").write_text("k=" + GHP + "\n")
        self.git("add", "staged.txt")
        # working tree cleaned afterwards, but the staged content still leaks
        (self.dir / "staged.txt").write_text("clean\n")
        old = os.getcwd()
        os.chdir(self.dir)
        try:
            r = scan_paths([], staged=True)
        finally:
            os.chdir(old)
        self.assertEqual(len(r.findings), 1)
        self.assertEqual(r.findings[0].rule, "aws-access-key-id")
        self.assertTrue(r.findings[0].path.endswith("staged.txt"))


if __name__ == "__main__":
    unittest.main()
