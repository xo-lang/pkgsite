"""The home page's search script asks the search Worker (/api/search?q=, xo ADR
0832) only when search is used, never on a plain page load (task #1217:
an index fetched on every load held the header links in the owner's
Chrome), shows the Worker's rows as links, and drops an answer to an
older query than the box holds (task #2402). The script runs under node
against a small fake DOM with a fake fetch that answers from a table, in
an order the test picks."""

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
const answers = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
const steps = JSON.parse(process.argv[5]);
function el(id) {
  const ls = {};
  return {
    id, hidden: true, value: "", className: "", style: {}, children: [], href: "",
    set textContent(v) { this._t = v; if (v === "") this.children = []; },
    get textContent() { return this._t || ""; },
    get firstChild() { return this.children[0] || null; },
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
global.window = { fetch: true };
// timers run when the test says so (step "tick")
let timers = [];
global.setTimeout = (f) => { timers.push(f); return timers.length; };
global.clearTimeout = (n) => { timers[n - 1] = null; };
// each fetch waits until the test releases it (step "answer N")
const asked = [], pending = [];
global.fetch = (u) => {
  asked.push(u);
  return new Promise((resolve) => pending.push(() => {
    const q = decodeURIComponent(u.replace(/^\/api\/search\?q=/, ""));
    resolve(answers[q] === undefined ? { ok: false, status: 500 } : { ok: true, json: () => Promise.resolve({ rows: answers[q] }) });
  }));
};
eval(src);
const out = { snaps: [] };
function snap(label) {
  out.snaps.push({ label, asked: asked.slice(), hidden: els.results.hidden,
    rows: els.results.children.map((li) => li.className === "meta" ? "meta:" + li.textContent
      : li.children[0].textContent + " " + li.children[0].href + " " + li.children[1].textContent) });
}
(async () => {
  (docLs.DOMContentLoaded || []).forEach((f) => f());
  out.boxShown = !els.search.hidden;
  snap("load");
  for (const s of steps) {
    if (s[0] === "type") { els.q.focus(); els.q.value = s[1]; els.q.fire("input"); }
    else if (s[0] === "tick") { const t = timers; timers = []; t.forEach((f) => f && f()); }
    else if (s[0] === "answer") { pending[s[1]](); }
    for (let i = 0; i < 5; i++) await Promise.resolve();
    snap(s.join(" "));
  }
  console.log(JSON.stringify(out));
})();
"""

ROWS = {
    "dec": [["json", "json", "v0.58.0", "decode", 4, ""], ["std/json", "std/json", "v0.64.1", None, 11, "JSON: `decode` and encode."]],
    "de": [["old/de", "old", "v1.0.0", None, 6, ""]],
    "decode": [["json", "json", "v0.58.0", "decode", 0, ""]],
}


def script_body():
    s = build.SEARCH_SCRIPT
    return s[s.index("<script>") + len("<script>"):s.rindex("</script>")]


@unittest.skipUnless(shutil.which("node"), "needs node")
class SearchScriptTest(unittest.TestCase):
    def run_script(self, search, steps):
        with tempfile.TemporaryDirectory() as d:
            js, h, fj = os.path.join(d, "search.js"), os.path.join(d, "harness.js"), os.path.join(d, "answers.json")
            with open(fj, "w") as f:
                json.dump(ROWS, f)
            with open(js, "w") as f:
                f.write(script_body())
            with open(h, "w") as f:
                f.write(HARNESS)
            r = subprocess.run(["node", h, js, search, fj, json.dumps(steps)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr)
            return {x["label"]: x for x in json.loads(r.stdout)["snaps"]}

    def test_no_fetch_until_search_is_used(self):
        s = self.run_script("", [["tick"]])
        self.assertEqual(s["tick"]["asked"], [], "the page load asked the Worker")

    def test_typing_asks_the_worker_once_it_pauses(self):
        s = self.run_script("", [["type", "d"], ["type", "de"], ["type", "dec"], ["tick"], ["answer", 0]])
        self.assertEqual(s["type dec"]["asked"], [], "a keystroke asked before the pause")
        self.assertEqual(s["tick"]["asked"], ["/api/search?q=dec"])
        self.assertEqual(s["answer 0"]["rows"], [
            "json.decode /json@v0.58.0/index.html#decode json",
            "std/json /std/json@v0.64.1/index.html summary",
        ])

    def test_query_link_asks_at_once(self):
        s = self.run_script("?q=decode", [["answer", 0]])
        self.assertEqual(s["load"]["asked"], ["/api/search?q=decode"])
        self.assertEqual(s["answer 0"]["rows"], ["json.decode /json@v0.58.0/index.html#decode json"])

    def test_an_older_answer_is_dropped(self):
        # "de" is asked, then "dec"; "dec" answers first, then "de": the
        # box holds "dec", so its rows stay
        s = self.run_script("", [["type", "de"], ["tick"], ["type", "dec"], ["tick"], ["answer", 1], ["answer", 0]])
        self.assertEqual(s["answer 0"]["asked"], ["/api/search?q=de", "/api/search?q=dec"])
        self.assertEqual(s["answer 0"]["rows"], s["answer 1"]["rows"])
        self.assertEqual(s["answer 0"]["rows"][0], "json.decode /json@v0.58.0/index.html#decode json")

    def test_a_failed_answer_says_so(self):
        s = self.run_script("", [["type", "zz"], ["tick"], ["answer", 0]])
        self.assertEqual(s["answer 0"]["rows"], ["meta:Search did not answer; type again to retry."])


if __name__ == "__main__":
    unittest.main()
