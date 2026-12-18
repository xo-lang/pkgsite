# 0004: search in one Worker, no static index files

Status: accepted (task #2402; owner decision xw #962, 2026-12-18: put the
search Worker live on pkg.xolang.org). Supersedes
[0003](0003-sharded-search-index.md). Follows xo-lang/xo decision 0832.

## Context

0003 split the search index into content-hashed static files. In the
no-op scheduled run 50225575529 (2026-12-17) the site artifact held 46435
files, 46432 of them search shards (312 of its 395 MB): building them took
195 of the build step's 199 s of catalog-wide work, and the upload step
spent 312 s listing and comparing them, to publish 2 changed files.

xo ADR 0832 step 1b packed the same index into one file
(builder/searchpack.py, 60 MB for the 1887 packages on 2026-12-18, packed
in 26 s) that an Xo `wasi:http` component (worker/main.xo) embeds and
answers `/search?q=` from, with exactly the single-index script's rows
(tests/test_search_worker.py). Under node a query takes a median 0.67 ms
(220 queries, xo at 83d8df96fe).

## Decision

- The home page's script asks `/api/search?q=QUERY` once typing pauses (80 ms)
  or at once for a `?q=` link, and shows the rows the Worker answers. An
  answer to an older query than the box holds is dropped.
- The Worker `xo-search` runs on the route `pkg.xolang.org/api/search*`;
  worker/live.mjs maps `/api/search` to worker.mjs's `/search`. Cloudflare
  route patterns cannot name a query string, so an exact `/search` route
  never saw `/search?q=`, and a `/search*` route would also take the old
  `/search/...` files, which stay on R2. worker/wrangler.prod.toml. Live
  since 2026-12-18 8:35am (deployed by hand from the Mac).
- `builder.build --search-pack FILE` writes the pack outside the site;
  finish writes no `search/` files. build.yml's search-worker job, after
  each publish, builds the component with the run's xo, takes its core
  module (`builder.searchpack --core`) and runs `wrangler deploy`, with
  the repository secret `CLOUDFLARE_API_TOKEN` (Account: Workers Scripts
  Edit; Zone xolang.org: Workers Routes Edit) and the variable
  `CLOUDFLARE_ACCOUNT_ID`. Without them the job deploys nothing.

## Consequences

- A build writes 3 site files instead of 46435 for the catalog-wide part.
- Search needs the Worker: with it down, the home page says "Search did
  not answer" and the full package list stays on the page. The shard files
  already on R2 stay (publish never deletes) and are no longer read.
- Cloudflare takes a Worker of at most 64 MiB; the guard in build.yml
  stops a deploy over it and warns from 90%. The first live Worker was
  60970697 bytes (91%); pack format XOSRCH03 (task #2450: u24 and u16
  arrays, no case-sensitive trigram index, part offsets in blocks of 16)
  made it 46665501 (69.5%) with the same rows for every query and the
  same query time.
- A publish redeploys the Worker only when it would change (task #2458):
  the search-worker job hashes the xo release, search.bin and the Worker's
  files (builder/searchpack.py deploy_id), live.mjs answers the deployed
  hash in x-search-pack, and an equal hash skips the build and the deploy.
  A Worker deployed by hand from a checkout answers an empty hash, so the
  next build replaces it.
- The Worker's query speed follows the xo it is built with
  (`vars.XO_VERSION`): xo b5b67cb946 halved it under node (1.31 to
  0.61 ms median).

## Alternatives

- Keep the shards, upload only changed ones by HEAD: still builds 46432
  files a run.
- SQLite (D1) behind a Worker: a second store to keep in step with the
  catalog, and a query becomes a network round trip; the packed file is
  read in place in the Worker's memory.
