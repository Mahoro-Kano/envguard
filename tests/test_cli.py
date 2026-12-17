import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from envguard import __version__  # noqa: E402
from envguard.cli import main  # noqa: E402
from envguard.colors import supports_color  # noqa: E402

AWS = "AKIA" + "1234567890ABCDEF"


def run(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(args))
    return code, out.getvalue(), err.getvalue()


class CliTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.old = os.getcwd()
        os.chdir(self.dir)

    def tearDown(self):
        os.chdir(self.old)
        self._tmp.cleanup()

    def w(self, name, content):
        (self.dir / name).write_text(content, encoding="utf-8")
        return name

    def test_version(self):
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            main(["--version"])
        self.assertEqual(cm.exception.code, 0)
        self.assertIn(__version__, out.getvalue())

    def test_help_without_command(self):
        code, out, _ = run()
        self.assertEqual(code, 0)
        for cmd in ("check", "diff", "sync", "scan"):
            self.assertIn(cmd, out)

    def test_module_invocation(self):
        env = dict(os.environ, PYTHONPATH=str(SRC))
        proc = subprocess.run([sys.executable, "-m", "envguard", "--version"], capture_output=True, text=True, env=env)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("envguard", proc.stdout)

    def test_check_pass_and_fail(self):
        self.w(".env.example", "# @type=port\nPORT=8000\nSECRET=\n")
        self.w(".env", "PORT=8080\nSECRET=x\n")
        code, out, _ = run("check")
        self.assertEqual(code, 0)
        self.assertIn("OK", out)
        self.w(".env", "PORT=http\n")
        code, out, _ = run("check")
        self.assertEqual(code, 1)
        self.assertIn("FAILED", out)
        code, out, _ = run("check", "--json")
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(code, 1)

    def test_check_strict_and_custom_paths(self):
        self.w("a.env", "A=1\nB=2\n")
        self.w("a.example", "A=\n")
        self.assertEqual(run("check", "--env", "a.env", "--example", "a.example")[0], 0)
        self.assertEqual(run("check", "--env", "a.env", "--example", "a.example", "--strict")[0], 1)

    def test_missing_file_exit_2(self):
        code, _, err = run("check")
        self.assertEqual(code, 2)
        self.assertIn("not found", err)
        self.assertEqual(run("diff", "x", "y")[0], 2)
        self.assertEqual(run("scan", "does-not-exist")[0], 2)

    def test_diff_masks_values(self):
        self.w("s.env", "TOKEN=sk-aaaaaaaaaaaa1111\nONLY=1\n")
        self.w("p.env", "TOKEN=sk-bbbbbbbbbbbb2222\nNEW=2\n")
        code, out, _ = run("diff", "s.env", "p.env")
        self.assertEqual(code, 0)
        self.assertNotIn("aaaaaaaaaaaa", out)
        self.assertIn("masked", out)
        _, out, _ = run("diff", "s.env", "p.env", "--show-values")
        self.assertIn("sk-aaaaaaaaaaaa1111", out)
        self.assertEqual(run("diff", "s.env", "p.env", "--exit-code")[0], 1)
        self.assertEqual(run("diff", "s.env", "s.env", "--exit-code")[0], 0)
        _, out, _ = run("diff", "s.env", "p.env", "--json")
        self.assertTrue(json.loads(out)["masked"])

    def test_sync_dry_run_and_write(self):
        self.w(".env", "# db\nDATABASE_URL=postgres://u:pw@h/db\nAPI_KEY=abcdef\n")
        code, out, _ = run("sync", "--dry-run")
        self.assertEqual(code, 0)
        self.assertFalse((self.dir / ".env.example").exists())
        self.assertIn("+API_KEY=", out)
        code, out, _ = run("sync")
        self.assertEqual(code, 0)
        text = (self.dir / ".env.example").read_text()
        self.assertEqual(text, "# db\nDATABASE_URL=postgres://u:password@h/db\nAPI_KEY=\n")
        self.assertIn("up to date", run("sync")[1])
        run("sync", "-o", "other.example")
        self.assertTrue((self.dir / "other.example").exists())

    def test_scan(self):
        self.w("clean.txt", "hello\n")
        self.assertEqual(run("scan", ".")[0], 0)
        self.w("leak.txt", AWS + "\n")
        code, out, _ = run("scan", ".")
        self.assertEqual(code, 1)
        self.assertIn("aws-access-key-id", out)
        self.assertNotIn(AWS, out)
        code, out, _ = run("scan", ".", "--json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["summary"]["findings"], 1)

    def test_no_color_output(self):
        self.w(".env.example", "A=\n")
        self.w(".env", "")
        _, out, _ = run("--no-color", "check")
        self.assertNotIn("\033[", out)
        saved = {k: os.environ.get(k) for k in ("FORCE_COLOR", "NO_COLOR", "TERM")}
        os.environ["FORCE_COLOR"] = "1"
        os.environ["TERM"] = "xterm"
        os.environ.pop("NO_COLOR", None)
        try:
            self.assertTrue(supports_color(force_disable=False))
            _, out, _ = run("check")
            self.assertIn("\033[", out)
            _, out, _ = run("--no-color", "check")
            self.assertNotIn("\033[", out)
            os.environ["NO_COLOR"] = "1"
            self.assertFalse(supports_color())
            _, out, _ = run("check")
            self.assertNotIn("\033[", out)
        finally:
            os.environ.pop("NO_COLOR", None)
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_examples_fixture(self):
        ex = ROOT / "examples"
        code, out, _ = run("check", "--env", str(ex / ".env.sample"), "--example", str(ex / ".env.example"))
        self.assertEqual(code, 1)
        self.assertIn("DB_POOL_SIZE", out)


if __name__ == "__main__":
    unittest.main()
