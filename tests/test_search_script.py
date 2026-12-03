"""The home page's search script fetches search/index.json only when search
is used (task #1217): the index is over 20 MB, and fetched on every page
load it held the header links in the owner's Chrome. The script runs under
node against a small fake DOM that counts fetch calls."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from builder import build  # noqa: E402

HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[2], "utf8");
const search = process.argv[3];
function el(id) {
  const ls = {};
  return {
    id, hidden: true, value: "", textContent: "", className: "", style: {}, children: [],
    addEventListener(t, f) { (ls[t] = ls[t] || []).push(f); },
    fire(t, ev) { (ls[t] || []).forEach((f) => f(ev || {})); },
    appendChild(c) { this.children.push(c); return c; },
    querySelector() { return null; },
    focus() { document.activeElement = this; this.fire("focus"); },
  };
}
const els = { search: el("search"), q: el("q"), results: el("results"), all: el("all") };
const docLs = {};
global.document = {
  activeElement: null,
  getElementById: (id) => els[id] || null,
  createElement: (t) => el(t),
  createTextNode: (t) => ({ t }),
  addEventListener(t, f) { (docLs[t] = docLs[t] || []).push(f); },
};
global.location = { search, href: "" };
let fetches = 0;
const index = { schema: 1, packages: [{ path: "json", module: "json", version: "v0.58.0", summary: "", symbols: ["decode"] }] };
global.window = { fetch: true };
global.fetch = () => { fetches++; return Promise.resolve({ ok: true, json: () => Promise.resolve(index) }); };
eval(src);
const out = {};
(docLs.DOMContentLoaded || []).forEach((f) => f());
out.afterLoad = fetches;
out.boxShown = !els.search.hidden;
els.q.focus();
out.afterFocus = fetches;
els.q.focus();
els.q.value = "dec";
els.q.fire("input");
out.afterTyping = fetches;
setTimeout(() => {
  out.results = els.results.children.length;
  console.log(JSON.stringify(out));
}, 10);
"""


def script_body():
    s = build.SEARCH_SCRIPT
    return s[s.index("<script>") + len("<script>"):s.rindex("</script>")]


@unittest.skipUnless(shutil.which("node"), "needs node")
class SearchScriptTest(unittest.TestCase):
    def run_script(self, search):
        with tempfile.TemporaryDirectory() as d:
            js, h = os.path.join(d, "search.js"), os.path.join(d, "harness.js")
            with open(js, "w") as f:
                f.write(script_body())
            with open(h, "w") as f:
                f.write(HARNESS)
            r = subprocess.run(["node", h, js, search], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return json.loads(r.stdout)

    def test_no_fetch_until_search_is_used(self):
        out = self.run_script("")
        self.assertEqual(out["afterLoad"], 0, "the page load fetched the search index")
        self.assertTrue(out["boxShown"], "the search box stays hidden until the index loads")
        self.assertEqual(out["afterFocus"], 1)
        self.assertEqual(out["afterTyping"], 1, "the index is fetched once")
        self.assertGreater(out["results"], 0)

    def test_query_link_fetches_at_once(self):
        out = self.run_script("?q=decode")
        self.assertEqual(out["afterLoad"], 1)


if __name__ == "__main__":
    unittest.main()
