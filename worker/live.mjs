// pkg.xolang.org/api/search: worker.mjs's /search under the /api/ prefix,
// so the route (pkg.xolang.org/api/search*) leaves the static index under
// /search/ on R2. Cloudflare route patterns match the query string and
// cannot name one, so an exact /search route never saw /search?q=.
// Every answer carries the deploy ID of the Worker's inputs (pack-id.mjs)
// in x-search-pack, which build.yml compares before it deploys (#2458).
import inner from "./worker.mjs";
import packId from "./pack-id.mjs";

export default {
  async fetch(request, env, ctx) {
    const u = new URL(request.url);
    if (u.pathname === "/api/search") {
      u.pathname = "/search";
    }
    const r = await inner.fetch(new Request(u.toString(), request), env, ctx);
    const out = new Response(r.body, r);
    out.headers.set("x-search-pack", packId);
    return out;
  },
};
