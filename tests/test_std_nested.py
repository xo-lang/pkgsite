"""Nested std modules (std/term/vt): xo 0.64.1's `xo doc --json std`
lists only std/NAME.xo files, so pkg.xolang.org's 0.64.1 std index had no
std/term/vt (task #2382, 2026-12-17). The tool adds the release's
std/DIR/NAME.xo files and reads their source."""

import json
import os
import stat
import tempfile
import unittest

from builder import xotool


class StdNestedTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        rel = os.path.join(self.tmp.name, "rel")
        std = os.path.join(rel, "lib", "xo", "std")
        files = {
            "xml.xo": "// std/xml: XML.\n",
            "term.xo": "// std/term: Terminal colors.\n",
            "term/vt.xo": "// std/term/vt: A terminal emulator.\n",
            "term/vt_test.xo": "// a test\n",
            "native/xml.xo": "// native\n",
            "testdata/x.xo": "// testdata\n",
            "llrt/rt.xo": "// a runtime file, no std/llrt.xo\n",
            "orphan/x.xo": "// a directory with no std/orphan.xo\n",
        }
        for rel_path, text in files.items():
            p = os.path.join(std, rel_path)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                f.write(text)
        os.makedirs(os.path.join(rel, "bin"))
        xo = os.path.join(rel, "bin", "xo")
        listed = json.dumps([{"module": "std/term", "summary": "Terminal colors."}, {"module": "std/xml", "summary": "XML."}])
        with open(xo, "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\necho '%s'\n" % listed)
        os.chmod(xo, os.stat(xo).st_mode | stat.S_IXUSR)
        self.tool = xotool.Tool(xo, os.path.join(self.tmp.name, "work"), "", "")

    def tearDown(self):
        self.tmp.cleanup()

    def test_list_adds_nested(self):
        got = [m["module"] for m in self.tool.std_list()]
        self.assertEqual(got, ["std/term", "std/term/vt", "std/xml"])

    def test_source_of_nested(self):
        self.assertEqual(self.tool.std_source("std/term/vt"), "// std/term/vt: A terminal emulator.\n")
        self.assertEqual(self.tool.std_source("std/xml"), "// std/xml: XML.\n")
        for bad in ("std/native/xml", "std/testdata/x", "std/llrt/rt", "std/orphan/x", "std/../etc", "std/term/../xml", "std/a/b/c"):
            self.assertEqual(self.tool.std_source(bad), "", bad)

    def test_triple_slash_header(self):
        # 0.64.1's std/term/vt.xo opens with /// lines: its synopsis was
        # "/ std/term/vt: a terminal emulator."
        from builder import render
        src = "/// std/term/vt: a terminal emulator. Feed it the bytes\n/// a program writes.\n///\n/// More.\nuse std/term\n"
        self.assertEqual(render.first_sentence(render.std_paragraph(src, "std/term/vt")), "A terminal emulator.")


if __name__ == "__main__":
    unittest.main()
