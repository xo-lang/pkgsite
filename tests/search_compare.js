// search_compare.js OLD_SCRIPT NEW_SCRIPT INDEX_JSON SHARD_DIR QUERIES_JSON
// (task #1219): runs each query through the old home page search script
// (one search/index.json) and the new one (the files under search/, each
// query in a fresh page so the bytes its first search fetches are
// counted), under a small fake DOM, and prints one JSON line:
// {"queries", "mismatches": [[query, old rows, new rows]...],
//  "fetched": [[query, bytes, [file...]]...]}.
const fs = require("fs");
const path = require("path");
const [oldSrc, newSrc] = process.argv.slice(2, 4).map((p) => fs.readFileSync(p, "utf8"));
const [indexPath, shardDir, queryPath] = process.argv.slice(4, 7);
const index = JSON.parse(fs.readFileSync(indexPath, "utf8"));
const queries = JSON.parse(fs.readFileSync(queryPath, "utf8"));
const cache = {};
function file(u) {
  const rel = u.replace(/^\/search\//, "");
  if (!(rel in cache)) {
    const p = path.join(shardDir, rel);
    cache[rel] = fs.existsSync(p) ? fs.readFileSync(p, "utf8") : null;
  }
  return cache[rel];
}
function page(src, fetcher) {
  function el(id) {
    const ls = {};
    return {
      id, hidden: true, value: "", className: "", style: {}, children: [],
      set textContent(v) { this._t = v; if (v === "") this.children = []; },
      get textContent() { return this._t || ""; },
      addEventListener(t, f) { (ls[t] = ls[t] || []).push(f); },
      fire(t, ev) { (ls[t] || []).forEach((f) => f(ev || {})); },
      appendChild(c) { this.children.push(c); return c; },
      querySelector() { return null; },
      focus() { this.fire("focus"); },
    };
  }
  const els = { search: el("search"), q: el("q"), results: el("results"), all: el("all") };
  const docLs = {};
  const document = {
    activeElement: null, getElementById: (id) => els[id] || null, createElement: (t) => el(t),
    createTextNode: (t) => ({ t }), addEventListener(t, f) { (docLs[t] = docLs[t] || []).push(f); },
  };
  new Function("document", "location", "window", "fetch", "URLSearchParams", src)(
    document, { search: "", href: "" }, { fetch: true }, fetcher, URLSearchParams);
  (docLs.DOMContentLoaded || []).forEach((f) => f());
  return els;
}
function rows(els) {
  return els.results.children.map((li) => li.children.map((c) => (c.href || "") + "|" + (c.textContent || "")).join(" ")).join("\n");
}
// a query's files arrive in rounds (a directory, then pages, then chunks):
// wait until a round asks for nothing more
let asked = 0;
async function settle() {
  for (let i = 0, quiet = 0; i < 100000 && quiet < 20; i++) {
    const n = asked;
    await new Promise((r) => setImmediate(r));
    quiet = asked === n ? quiet + 1 : 0;
  }
}
(async () => {
  const oldEls = page(oldSrc, () => Promise.resolve({ ok: true, json: () => Promise.resolve(index) }));
  oldEls.q.focus();
  await settle();
  const mismatches = [], fetched = [];
  for (const q of queries) {
    oldEls.q.value = q;
    oldEls.q.fire("input");
    const want = rows(oldEls);
    let bytes = 0;
    const names = [];
    const newEls = page(newSrc, (u) => {
      const x = file(u);
      asked++;
      names.push(u.replace(/^\/search\//, ""));
      bytes += x === null ? 0 : Buffer.byteLength(x);
      return Promise.resolve(x === null ? { ok: false, status: 404 } : { ok: true, json: () => Promise.resolve(JSON.parse(x)) });
    });
    newEls.q.value = q;
    newEls.q.fire("input");
    await settle();
    const got = rows(newEls);
    fetched.push([q, bytes, names]);
    if (got !== want) mismatches.push([q, want.split("\n").slice(0, 6), got.split("\n").slice(0, 6)]);
  }
  console.log(JSON.stringify({ queries: queries.length, mismatches, fetched }));
})();
