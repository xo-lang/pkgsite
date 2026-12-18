// search_rank.js INDEX_JSON QUERIES_JSON (xo ADR 0832, step 1): ranks each
// query with the home page's single-index script (tests/testdata/search_v1.js,
// its rank function, run on the trimmed query as its show does) and prints
// one JSON object: {query: [[path, module, version, symbol or null, key,
// summary]...]}, key being rank's tier*2 + (0 for an exact case match, else 1).
const fs = require("fs");
const path = require("path");
const [indexPath, queryPath] = process.argv.slice(2, 4);
let src = fs.readFileSync(path.join(__dirname, "testdata", "search_v1.js"), "utf8");
const hook = "function show(){";
if (src.split(hook).length !== 2) throw new Error("search_v1.js: no single " + hook);
src = src.replace(hook, "hooks.rank=rank;hooks.set=function(d){data=d;};" + hook);
const hooks = {};
new Function("hooks", "document", src)(hooks, { addEventListener() {} });
hooks.set(JSON.parse(fs.readFileSync(indexPath, "utf8")).packages || []);
const out = {};
for (const q of JSON.parse(fs.readFileSync(queryPath, "utf8"))) {
  const t = q.trim();
  out[q] = t ? hooks.rank(t).map((r) => [r[2].path, r[2].module, r[2].version, r[3], r[0], r[2].summary || ""]) : [];
}
console.log(JSON.stringify(out));
