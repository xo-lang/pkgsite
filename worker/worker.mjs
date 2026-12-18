// The pkg.xolang.org search Worker (xo ADR 0832, step 1b): serves the
// core module of worker/main.xo's wasi:http component (core.wasm: the
// component's first section) with one instance for every request, so the
// packed index in its data segment is set up once per isolate, at its
// start. The wasi:http 0.2.0 imports are those of the step 0 Worker, fed
// from the request in `cur`.
import mod from "./core.wasm";

const H = { req: 1, out: 2, fields: 10, resp: 20, body: 30, stream: 40, reqFields: 50, trailers: 91 };
const td = new TextDecoder(), te = new TextEncoder();

let inst = null, mem = null, cur = null;
function start() {
  const u8 = () => new Uint8Array(mem.buffer);
  const dv = () => new DataView(mem.buffer);
  const str = (p, n) => td.decode(u8().slice(p, p + n));
  const put = (s) => {
    const b = typeof s === "string" ? te.encode(s) : s;
    const p = inst.exports.cabi_realloc(0, 0, 1, b.length);
    u8().set(b, p);
    return [p, b.length];
  };
  const http = {
    "[method]incoming-request.method": (r, ret) => { dv().setUint8(ret, cur.method === "POST" ? 2 : 0) },
    "[method]incoming-request.consume": (r, ret) => { dv().setUint8(ret, 0); dv().setUint32(ret + 4, 60, true) },
    "[method]incoming-body.stream": (b, ret) => { dv().setUint8(ret, 0); dv().setUint32(ret + 4, 70, true) },
    "[resource-drop]incoming-body": () => {},
    "[static]incoming-body.finish": () => 85,
    "[method]future-trailers.subscribe": () => 86,
    "[method]future-trailers.get": (f, ret) => { dv().setUint8(ret, 1); dv().setUint8(ret + 8, 0); dv().setUint8(ret + 16, 0); dv().setUint8(ret + 24, 1); dv().setUint32(ret + 28, H.trailers, true) },
    "[resource-drop]future-trailers": () => {},
    "[method]incoming-request.authority": (r, ret) => { dv().setUint8(ret, 0) },
    "[method]incoming-request.path-with-query": (r, ret) => { const [p, n] = put(cur.path); dv().setUint8(ret, 1); dv().setUint32(ret + 4, p, true); dv().setUint32(ret + 8, n, true) },
    "[resource-drop]incoming-request": () => {},
    "[method]incoming-request.headers": () => H.reqFields,
    "[method]fields.entries": (f, ret) => {
      const list = f === H.trailers ? [] : cur.headers;
      const n = list.length;
      const lp = n ? inst.exports.cabi_realloc(0, 0, 4, n * 16) : 0;
      list.forEach(([k, v], i) => {
        const [kp, kn] = put(k), [vp, vn] = put(v);
        const e = lp + i * 16;
        dv().setUint32(e, kp, true); dv().setUint32(e + 4, kn, true); dv().setUint32(e + 8, vp, true); dv().setUint32(e + 12, vn, true);
      });
      dv().setUint32(ret, lp, true); dv().setUint32(ret + 4, n, true);
    },
    "[resource-drop]fields": () => {},
    "[constructor]fields": () => { const h = H.fields + cur.res.made.length; cur.res.made.push([]); return h },
    "[method]fields.append": (f, np, nl, vp, vl, ret) => { cur.res.made[f - H.fields].push([str(np, nl), str(vp, vl)]); dv().setUint8(ret, 0) },
    "[constructor]outgoing-response": (f) => { cur.res.respFields = f; return H.resp },
    "[method]outgoing-response.set-status-code": (r, code) => { cur.res.status = code; return 0 },
    "[method]outgoing-response.body": (r, ret) => { dv().setUint8(ret, 0); dv().setUint32(ret + 4, H.body, true) },
    "[method]outgoing-body.write": (b, ret) => { dv().setUint8(ret, 0); dv().setUint32(ret + 4, H.stream, true) },
    "[static]outgoing-body.finish": (b, tag, tr, ret) => { dv().setUint8(ret, 0) },
    "[static]response-outparam.set": () => {},
  };
  const streams = {
    "[method]output-stream.blocking-write-and-flush": (s, p, n, ret) => {
      if (s === H.stream) cur.res.chunks.push(u8().slice(p, p + n)); else console.log(str(p, n));
      dv().setUint8(ret, 0);
    },
    "[resource-drop]output-stream": () => {},
    "[method]input-stream.blocking-read": (s, max, ret) => {
      if (cur.body.length === 0) { dv().setUint8(ret, 1); dv().setUint8(ret + 4, 1); return }
      const piece = cur.body.slice(0, Number(max)); cur.body = cur.body.slice(piece.length);
      const [p, n] = put(piece);
      dv().setUint8(ret, 0); dv().setUint32(ret + 4, p, true); dv().setUint32(ret + 8, n, true);
    },
    "[resource-drop]input-stream": () => {},
  };
  inst = new WebAssembly.Instance(mod, {
    "wasi:http/types@0.2.0": http,
    "wasi:io/streams@0.2.0": streams,
    "wasi:io/error@0.2.0": { "[resource-drop]error": () => {} },
    "wasi:io/poll@0.2.0": { "[method]pollable.block": () => {}, "[resource-drop]pollable": () => {} },
    "wasi:cli/stdout@0.2.0": { "get-stdout": () => 81 },
    "wasi:cli/stderr@0.2.0": { "get-stderr": () => 82 },
    "wasi:random/random@0.2.0": { "get-random-bytes": (n, ret) => {
      const k = Number(n), p = k ? inst.exports.cabi_realloc(0, 0, 1, k) : 0;
      crypto.getRandomValues(u8().subarray(p, p + k));
      dv().setUint32(ret, p, true); dv().setUint32(ret + 4, k, true);
    } },
    // JSPI probe: an async import (a stand-in for a D1 query) the wasm waits on
    "wasi:clocks/wall-clock@0.2.0": { now: (ret) => { const ms = Date.now(); dv().setBigUint64(ret, BigInt(Math.floor(ms / 1000)), true); dv().setUint32(ret + 8, (ms % 1000) * 1000000, true) } },
    "wasi:clocks/monotonic-clock@0.2.0": { now: () => BigInt(Math.round(performance.now() * 1e6)), "subscribe-duration": () => 90 },
  });
  mem = inst.exports.memory;
}

// Instantiate while the isolate starts (Workers' startup limit, 1 s),
// not in its first request: setting up the index's data segment costs
// tens of ms of CPU, which a request would otherwise be charged.
// Warm-up searches at startup as well: V8 compiles a wasm function on its
// first call, so they take the search paths' compilation (one character,
// a dotted name, a prefix, an exact case trigram) out of the first request.
let startMs = -1, firstReq = true;
{
  const t = performance.now();
  start();
  for (const q of ["D", "a.b", "des", "Nex", "googlecl"]) {
    cur = { path: "/search?q=" + encodeURIComponent(q), method: "GET", headers: [], body: new Uint8Array(), res: { made: [], chunks: [], status: 500 } };
    inst.exports["wasi:http/incoming-handler@0.2.0#handle"](H.req, H.out);
  }
  cur = null;
  startMs = performance.now() - t;
}

async function serve(path, method, headers, body) {
  if (!inst) start();
  const reqStart = firstReq ? startMs : -1; // reported on an isolate's first request
  firstReq = false;
  cur = { path, method, headers, body, res: { made: [], chunks: [], status: 500 } };
  const t0 = performance.now();
  inst.exports["wasi:http/incoming-handler@0.2.0#handle"](H.req, H.out);
  const res = cur.res;
  cur = null;
  const h = new Headers(res.made[res.respFields - H.fields] || []);
  const ms = performance.now() - t0;
  const extra = { worker_ms: +ms.toFixed(1), start_ms: +reqStart.toFixed(1), wasm_bytes: mem.buffer.byteLength };
  for (const [k, v] of Object.entries(extra)) h.set("x-" + k.replace("_", "-"), String(v));
  // the timings also go in a JSON object answer's body, which every proxy
  // keeps (production's x- headers did not reach the client). Workers
  // advance performance.now() only across I/O, so in production these read
  // 0: the tail log's CPU time is the measure there.
  if ((h.get("content-type") || "").includes("json") && res.chunks.length) {
    const text = td.decode(await new Blob(res.chunks).arrayBuffer());
    if (text.endsWith("}")) {
      res.chunks = [te.encode(text.slice(0, -1) + "," + JSON.stringify(extra).slice(1))];
    }
  }
  return new Response(new Blob(res.chunks), { status: res.status, headers: h });
}

export default {
  async fetch(request) {
    const u = new URL(request.url);
    const body = new Uint8Array(await request.arrayBuffer());
    return serve(u.pathname + u.search, request.method, [...request.headers], body);
  },
};
