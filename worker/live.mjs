// pkg.xolang.org/api/search: worker.mjs's /search under the /api/ prefix,
// so the route (pkg.xolang.org/api/search*) leaves the static index under
// /search/ on R2. Cloudflare route patterns match the query string and
// cannot name one, so an exact /search route never saw /search?q=.
import inner from "./worker.mjs";

export default {
  async fetch(request, env, ctx) {
    const u = new URL(request.url);
    if (u.pathname === "/api/search") {
      u.pathname = "/search";
    }
    return inner.fetch(new Request(u.toString(), request), env, ctx);
  },
};
