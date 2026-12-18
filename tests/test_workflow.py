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

    def test_push_runs_in_the_build_group(self):
        # task #2462: a merge that changes the build runs it, on main only,
        # in the one concurrency group every build waits in, and its run
        # advances the feed position like a scheduled one
        with open(os.path.join(ROOT, ".github", "workflows", "build.yml")) as f:
            text = f.read()
        on = text[text.index("\non:\n"):text.index("\njobs:\n")]
        m = re.search(r"\n  push:\n((?:    .*\n|      .*\n)+)", on)
        self.assertTrue(m, "no push trigger")
        push = m.group(1)
        self.assertIn("branches: [main]", push)
        paths = re.findall(r'- "([^"]+)"', push)
        self.assertEqual(sorted(paths), sorted(["builder/**", "worker/**", "scripts/**", ".github/**"]))
        self.assertFalse(any(p.startswith("state") for p in paths), "the heartbeat's state/ commits would start runs")
        # one workflow-level group, no job-level group beside it
        self.assertRegex(text, r"\nconcurrency:\n  group: build\n  cancel-in-progress: false\n")
        self.assertEqual(len(re.findall(r"^\s+concurrency:", text, re.M)), 0, "a job-level concurrency group")
        hb = text[text.index("\n  heartbeat:\n"):]
        cond = re.search(r"\n    if: (.*)", hb).group(1)
        self.assertIn("github.event_name == 'push'", cond)


if __name__ == "__main__":
    unittest.main()
