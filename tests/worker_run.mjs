// Runs the search Worker (worker/worker.mjs) on a core module under node,
// as workerd runs it, and prints its rows for each query:
//   node tests/worker_run.mjs WORKER_MJS CORE_WASM QUERIES_JSON
// prints {"query": [[path, module, version, symbol or null, key, summary]...]}.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

const [, , mjs, wasm, qfile] = process.argv;
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "worker-run-"));
try {
  globalThis.__searchWasm = new WebAssembly.Module(fs.readFileSync(wasm));
  let src = fs.readFileSync(mjs, "utf8").replace(/^import mod from .*$/m, "const mod = globalThis.__searchWasm;");
  src = src.replace("export default {", "export const __serve = serve;\nexport default {");
  const f = path.join(dir, "worker.mjs");
  fs.writeFileSync(f, src);
  const { __serve } = await import("file://" + f);
  const out = {};
  for (const q of JSON.parse(fs.readFileSync(qfile, "utf8"))) {
    const r = await __serve("/search?q=" + encodeURIComponent(q), "GET", [], new Uint8Array());
    out[q] = JSON.parse(await r.text()).rows;
  }
  process.stdout.write(JSON.stringify(out));
} finally {
  fs.rmSync(dir, { recursive: true, force: true });
}
