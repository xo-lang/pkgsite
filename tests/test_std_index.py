"""The standard library's index (task #2382): build_std keeps each module's
status, the home page and /std/ list std in pkg.go.dev/std's format (a
table nested by module path, the first sentence of each module's doc, a
status mark linking to xolang.dev's coverage row), and a feed run keeps
std. No xo, no network."""

import json
import os
import tempfile
import unittest

from builder import build, render


class FakeStd:
    """std_list, std_doc and std_source of a small std."""

    def __init__(self, xo="0.64.0"):
        self.xo = xo
        self.mods = {
            "std/xml": "// Reads and writes XML. It follows Go's encoding/xml.\n",
            "std/term": "// Draws on a terminal.\n",
            "std/term/vt": "// A virtual terminal. More text.\n",
        }

    def version(self):
        return self.xo

    def std_list(self):
        return [{"module": m, "summary": ""} for m in sorted(self.mods)] + [{"module": "prelude", "summary": ""}]

    def std_doc(self, name):
        return [{"module": name, "doc": "", "functions": [{"name": "parse", "signature": "fn parse() -> Int", "doc": "parses"}]}]

    def std_source(self, name):
        return self.mods[name]


def read(site, rel):
    with open(os.path.join(site, *rel.split("/")), encoding="utf-8") as f:
        return f.read()


class StdIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.site = os.path.join(self.tmp.name, "site")
        render.BUILD.update({"xo": "0.64.0", "date": "2026-12-16"})

    def tearDown(self):
        self.tmp.cleanup()

    def test_synopsis_breaks_after_slashes(self):
        # a Go path wider than a phone's synopsis column breaks after a
        # slash, not mid-word (golang.org/x/crypto/bcr|ypt at 390 px)
        std = {"version": "v0.60.0", "modules": [
            {"path": "std/bcrypt", "summary": "Password hashes, as golang.org/x/crypto/bcrypt.", "status": "Proven"},
            {"path": "std/base64", "summary": "Uses `a/b` code.", "status": ""}]}
        html = render.std_table(std)
        self.assertIn("as golang.org/<wbr>x/<wbr>crypto/<wbr>bcrypt.", html)
        self.assertIn("<code>a/<wbr>b</code>", html)
        self.assertNotIn("bcrypt/<wbr>", html)  # the row's link keeps its href

    def test_pages_only_writes_versioned_pages_alone(self):
        # task #2445: an older release's std pages beside the latest: no
        # std/NAME/ redirect, and the catalog's std stays the latest's
        cat = {"schema": 1, "modules": {}, "std": {"version": "v0.64.1", "modules": [{"path": "std/xml", "summary": "XML.", "status": "Proven"}]}}
        want = json.dumps(cat, sort_keys=True)
        build.build_std(FakeStd("0.61.0"), self.site, cat, pages_only=True)
        self.assertEqual(json.dumps(cat, sort_keys=True), want, "pages_only changed the catalog")
        files = sorted(os.path.relpath(os.path.join(r, f), self.site) for r, _, fs in os.walk(self.site) for f in fs)
        self.assertEqual(files, ["std/term/vt@v0.61.0/index.html", "std/term@v0.61.0/index.html", "std/xml@v0.61.0/index.html"])
        self.assertIn("Xo 0.61.0", read(self.site, "std/xml@v0.61.0/index.html"))

    def test_main_std_pages_only(self):
        # the build with --std-pages-only writes those pages and nothing the
        # latest release's run owns: no catalog.json, home page, std index
        # or search pack; the feed position is kept
        cat = {"schema": 1, "modules": {}, "std": {"version": "v0.64.1", "modules": []}}
        cp, state = os.path.join(self.tmp.name, "catalog.json"), os.path.join(self.tmp.name, "state")
        with open(cp, "w") as f:
            json.dump(cat, f)
        os.makedirs(state)
        with open(os.path.join(state, "position.json"), "w") as f:
            json.dump({"since": "2026-12-18T00:00:00Z"}, f)
        saved = build.xotool.Tool
        build.xotool.Tool = lambda *a, **k: FakeStd("0.61.0")
        try:
            rc = build.main(["--xo", "xo", "--work", self.tmp.name, "--site", self.site, "--state", state, "--catalog", cp,
                             "--feed", "none", "--no-verify", "--advance", "--std-pages-only",
                             "--search-pack", os.path.join(self.tmp.name, "search.bin")])
        finally:
            build.xotool.Tool = saved
        self.assertEqual(rc, 0)
        files = sorted(os.path.relpath(os.path.join(r, f), self.site) for r, _, fs in os.walk(self.site) for f in fs)
        self.assertEqual(files, ["std/term/vt@v0.61.0/index.html", "std/term@v0.61.0/index.html", "std/xml@v0.61.0/index.html"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "search.bin")))
        with open(os.path.join(state, "position.json")) as f:
            self.assertEqual(json.load(f)["since"], "2026-12-18T00:00:00Z")
        with self.assertRaises(SystemExit):
            build.main(["--xo", "xo", "--work", self.tmp.name, "--site", self.site, "--std", "--std-pages-only", "--no-verify"])

    def test_long_synopsis_from_main(self):
        # a release cut before the one-line summaries (0.63.2, 0.64.1): a
        # first sentence over the limit takes main's summary line when one
        # is given; a short one and a module main does not name keep the
        # release's own; the module's page keeps the release's text
        fake = FakeStd()
        long = "Draws " + "and draws " * 12 + "on a terminal."
        fake.mods["std/term"] = "// %s More.\n" % long
        fake.mods["std/term/vt"] = "// %s\n" % long
        catalog = {}
        syn = build.parse_std_synopses(json.dumps({"term": "Terminal drawing.", "xml": "XML from main."}))
        build.build_std(fake, self.site, catalog, synopses=syn)
        got = {m["path"]: m["summary"] for m in catalog["std"]["modules"]}
        self.assertEqual(got["std/term"], "Terminal drawing.")
        self.assertEqual(got["std/xml"], "Reads and writes XML.")
        self.assertEqual(got["std/term/vt"], long)
        self.assertIn(long, read(self.site, "std/term@v0.64.0/index.html"))
        with self.assertRaises(ValueError):
            build.parse_std_synopses(json.dumps({"xml": "x" * 91 + "."}))
        with self.assertRaises(ValueError):
            build.parse_std_synopses("not json")
        self.assertEqual(build.parse_std_synopses(""), {})

    def test_parse_status(self):
        self.assertEqual(build.parse_std_status("xml=Proven term/vt=Solid"), {"xml": "Proven", "term/vt": "Solid"})
        self.assertEqual(build.parse_std_status(""), {})
        with self.assertRaises(ValueError):
            build.parse_std_status("xml")

    def test_status_kept_across_releases(self):
        cat = {"schema": 1, "modules": {}}
        build.build_std(FakeStd(), self.site, cat, {"xml": "Proven", "term": "Solid"})
        got = {m["path"]: m.get("status", "") for m in cat["std"]["modules"]}
        self.assertEqual(got, {"std/term": "Solid", "std/term/vt": "", "std/xml": "Proven"})
        # a later release with no status list keeps the earlier marks
        build.build_std(FakeStd("0.65.0"), self.site, cat)
        got = {m["path"]: m.get("status", "") for m in cat["std"]["modules"]}
        self.assertEqual(got["std/xml"], "Proven")
        self.assertEqual(cat["std"]["version"], "v0.65.0")

    def test_home_and_std_page(self):
        cat = {"schema": 1, "modules": {"github.com/a/m": {"versions": ["v1.0.0"], "builds": {"v1.0.0": {"docs": True, "packages": [""]}}}}}
        build.build_std(FakeStd(), self.site, cat, {"xml": "Proven"})
        build.finish(self.site, cat, set())
        home = read(self.site, "index.html")
        std = read(self.site, "std/index.html")
        for page in (home, std):
            # a table, nested by path: std/term/vt is indented under std/term
            self.assertIn("<table class=\"std\">", page)
            self.assertIn("<tr class=\"nested\"><td><a href=\"/std/term/vt@v0.64.0/index.html\">vt</a>", page)
            # the first sentence of the module's doc
            self.assertIn("Reads and writes XML.</td>", page)
            self.assertNotIn("It follows Go", page)
            # the status links to xolang.dev's coverage row
            self.assertIn("<a href=\"https://xolang.dev/docs/std-coverage/#mod-xml\">Proven</a>", page)
        self.assertLess(home.index("id=\"std\""), home.index("id=\"modules\""), "std comes before the published modules")
        self.assertIn("<a href=\"/std/index.html\">", home)
        self.assertIn("github.com/a/m", home)
        self.assertNotIn("github.com/a/m", std)

    def test_feed_run_keeps_std(self):
        cat = {"schema": 1, "modules": {}}
        build.build_std(FakeStd(), self.site, cat, {"xml": "Proven"})
        again = json.loads(json.dumps(cat))
        build.finish(self.site, again, set(), before=build.catalog_shape(cat))
        self.assertIn("std/xml", read(self.site, "std/index.html"))
        self.assertIn("std/xml", json.dumps(json.loads(read(self.site, "catalog.json"))["std"]))


if __name__ == "__main__":
    unittest.main()
