"""Workflow checks (task #1241): a unit test step must not turn the tests'
deliberate ::warning:: lines into run annotations."""
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WRAP = os.path.join(ROOT, "scripts", "no-annotations.sh")


class TestWorkflow(unittest.TestCase):
    def test_unittest_steps_wrapped(self):
        # run 47143059962's only annotation was "rebuild
        # github.com/xo-lang/aws/service/s3@v0.0.9 failed", printed by
        # test_stages.py's fake version, and was reported as a real failure
        with open(os.path.join(ROOT, ".github", "workflows", "build.yml")) as f:
            runs = [l.strip() for l in f if re.match(r"\s*run:.*-m unittest", l)]
        self.assertTrue(runs, "build.yml runs no unit tests")
        for r in runs:
            self.assertIn("scripts/no-annotations.sh python3", r, "a unit test step that prints ::warning:: annotates the run")

    def test_wrapper_stops_commands_keeps_status(self):
        out = subprocess.run(["bash", WRAP, "sh", "-c", "echo ::warning::x; exit 3"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 3)
        lines = out.stdout.splitlines()
        self.assertEqual(len(lines), 3, out.stdout)
        m = re.fullmatch(r"::stop-commands::([0-9a-f]{32})", lines[0])
        self.assertTrue(m, lines[0])
        self.assertEqual(lines[1], "::warning::x")
        self.assertEqual(lines[2], "::%s::" % m.group(1), "commands resume with the same token")


if __name__ == "__main__":
    unittest.main()
