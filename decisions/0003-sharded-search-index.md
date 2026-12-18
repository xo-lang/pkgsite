# 0003: sharded search index under content-hashed names

Status: Superseded by [0004](0004-search-worker.md) (task #2402). Was
accepted (task #1219; owner decision 2026-12-03, xw #621: the lead pushes
it without a further owner OK).

## Context

The home page's search fetched one `search/index.json`: every package and
every symbol, 22 MB of JSON (2.58 MB over the wire with compression),
parsed on the main thread on the first search. It was served with
`max-age=300`, so Cloudflare revalidated it on every request. Most of its
bytes are generated cloud SDK symbols that a typical query never ranks.

## Decision

`builder/search.py` writes the index as several files under `search/`,
each named by a hash of its content:

- `base.HASH.js`: the packages (path, module, version, summary) and the
  name and size of every other file. `index.html` names it.
- `p/KEY.HASH.js`: prefix shards, the symbols with a dotted part
  starting with KEY (3 characters, longer for a shard over 192 KB).
- `q/KEY.HASH.js`: the ranked answer for a query of 2 characters or fewer
  and for each split key.
- `x/H/`: an inverted index for a symbol containing the query (tier 4)
  and for queries with a dot. Every symbol gets an ID in rank's order
  (length, path, package, index). `c/N.js` holds the text of 64 IDs.
  Each lowercase 3 character gram has an ID list, split by how the
  symbol spells it (and whether it starts a dotted part), in pages of
  4096 IDs (`g/GRAM.N.js`); a gram in more than 30000 symbols is also
  stored one character longer, up to 16. `d/GG.js` gives each gram's
  count and page starts. H hashes all of x/, so the whole tree is one
  generation.

The script loads the base, then only the files the query needs, and ranks
exactly as the single index did. For tier 4 it takes the rarest grams
that cover the query (at most 3), intersects their lists a page at a
time, and reads chunks in ID order: first the IDs spelled as the query
is, until it has the rows rank shows, then the rest; since IDs are in
rank's order it stops as soon as it has them. Without a dot the query
never starts a part, so part-start spellings are skipped (they are
tier 3, from p/). With a dot every symbol row comes from x/: those equal
to the query (its length, a known ID range) and then tier 4. The
 shard rows carry each symbol's index in
its package, so ties keep the old order (tests/test_search_shards.py runs
the old and new scripts on the same queries). The `.js` files are
published with `public, max-age=31536000, immutable` and the JSON content
type; a changed file gets a new name, so a stale copy is never served,
and a rebuild re-uploads only the p/ and q/ files whose content changed
(decision 0002). publish-r2.sh sends the search files in one `aws s3 cp
--recursive` of a staging tree (64 requests in flight), not a process per
file.

## Consequences

- A typical first search fetches the base and a few small files, under
  1 MB in all (the measured table is in the task's report), not 22 MB; `index.html` and `catalog.json` are the
  only files always sent last.
- Any change to the symbol set renumbers IDs, so every publish that
  changes it writes a new x/H/ tree: about 130 MB in some 30 to 40
  thousand files (R2 class A operations: about $0.18 a publish at
  $4.50 a million). The build holds the gram lists in memory (about
  1.1 GB at the 2026-12 index).
- Old hashed files stay in the bucket (publishing never deletes); so does
  the old `search/index.json`, and every old x/H/ tree. A cleanup of
  unreferenced `search/` keys is a separate step, and the bucket listing
  that publish-r2.sh reads grows with each tree until it runs.
- Whether Cloudflare caches `.js` from R2 by default on this zone is
  checked live after the first publish (`cf-cache-status: HIT` on a second
  load); if not, a Cache Rule for `/search/*` is the fallback.

## Alternatives

- A names-only index with details fetched on a hit: still several MB of
  names, since the SDK symbols dominate.
- Per-prefix shards without hashed names: needs revalidation or a version
  query string, and a stale shard could disagree with the base.
- Trigram lists of prefix shards (the first version of this decision) and
  an `all` file: a query with a common trigram such as `get` or
  `bucket` fell back to the 22 MB file or several MB of shards.
- Plain trigram ID lists without longer grams: half the storage, but
  `client.get` read 10 MB of lists; longer grams for common ones cap it.
- A search server (a Worker over D1 or KV): a running service for a static
  site; kept for later if the index outgrows static shards.
