"""The home page's search index, sharded (task #1219).

One search/index.json of every package and symbol was 22 MB of JSON
(2.6 MB zstd) parsed before the first result, and Cloudflare did not cache
it. The index is now files under search/, each named by its content's
hash, so every name is immutable (cached for a year) and a build uploads
only the files that changed; the home page names the base file:

    base.HASH.js        the packages ([path, module, version, summary]),
                        each other file's hash (and a prefix shard's
                        size), the split keys
    p/KEY.HASH.js       prefix shards: [[package, symbol...], ...] for every
                        symbol with a dotted part starting with KEY (an
                        integer n skips n of the package's symbols)
    q/KEY.HASH.js       answers for queries of 1 or 2 characters and for
                        split keys: {case variant: [[package, symbol,
                        code], ...]}
    x/H/                symbols containing the query (tier 4) and
                        queries with a dot, one generation (H hashes it
                        all; _grams): symbols get IDs in rank's order,
      c/N.js            [[package, symbol index, symbol], ...] for CH IDs
      g/GRAM.N.js       page N of a gram's IDs: {variant: ID deltas}
      d/GG.js           {gram starting GG: [IDs, page 1's first ID, ...]}

The files are JSON; the .js name is for Cloudflare, which caches .js and
not .json by default. A symbol's dotted part p is in shard walk(p): its
first 3 characters (or all of p when shorter), one more while that key is
split (its shard was over LIMIT) and p is longer. The script in build.py
ranks exactly as the single index did; tests/test_search_shards.py
compares the two.
"""

import bisect
import hashlib
import json

LIMIT = 192 << 10  # a prefix shard's bytes before it splits
SHORT = 2          # queries this long or shorter read q/
TOP = 50           # results shown
SYMCHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_.")
EXT = 30000        # a gram in more symbols than this is extended
MAXG = 16          # the longest gram
PAGE = 4096        # IDs in a gram's page
CH = 64            # symbols in a text chunk


def _dumps(x):
    return json.dumps(x, separators=(",", ":"), ensure_ascii=False)


def fname(key):
    """A key's file name part: a dot is ~ (q/ keys may hold one)."""
    return key.replace(".", "~")


def _h(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _name(family, key, text):
    """family/KEY.HASH.js: a file's name
    carries its content's hash, so a build uploads only the files whose
    content changed and every name is immutable."""
    return "%s/%s.%s.js" % (family, fname(key), _h(text))


def walk(part, split):
    k = part[:3]
    while k in split and len(part) > len(k):
        k = part[:len(k) + 1]
    return k


def _shards(syms, split):
    """{key: {package index: [symbol index, ...]}} for the split set."""
    out = {}
    for i, ss in enumerate(syms):
        for j, s in enumerate(ss):
            for p in set(s.lower().split(".")):
                if p:
                    out.setdefault(walk(p, split), {}).setdefault(i, []).append(j)
    return out


def _shard_text(rows, syms):
    """[[package, symbol...], ...]; an integer n before a symbol skips n of
    the package's symbols, so the reader knows each symbol's index (rank
    breaks ties in index order, and a query may merge several shards)."""
    out = []
    for i, js in sorted(rows.items()):
        row = [i]
        at = 0
        for j in sorted(set(js)):
            if j > at:
                row.append(j - at)
            row.append(syms[i][j])
            at = j + 1
        out.append(row)
    return _dumps(out)


def _tier(l, parts, t):
    if l == t or parts[-1] == t:
        return 2
    for p in parts:
        if p.startswith(t):
            return 3
    return 4


def _answers(packages, syms, keys):
    """{key: {variant: [[package, symbol, code], ...]}}: for each key t and
    each case variant v of t found in a symbol, the TOP symbol results in
    rank order ("" for a variant found in none). Symbols stream in
    (length, path, package, index) order, so each list is the first TOP
    that fit."""
    lens = sorted(set(len(k) for k in keys))
    over = {}   # t -> [tier 2, 3, 4 lists]
    exact = {}  # (t, v) -> [tier 2, 3, 4 lists]
    for i, j in _order(packages, syms):
        s = syms[i][j]
        l = s.lower()
        parts = l.split(".")
        seen = {}
        for n in lens:
            for a in range(len(l) - n + 1):
                t = l[a:a + n]
                if t in keys:
                    seen.setdefault(t, set()).add(s[a:a + n])
        for t, vs in seen.items():
            tier = _tier(l, parts, t)
            o = over.get(t)
            if o is None:
                o = over[t] = [[], [], []]
            lst = o[tier - 2]
            if len(lst) < TOP:
                lst.append((i, j))
            if tier == 2:
                vs = {s} if l == t else {s.split(".")[-1]}
            for v in vs:
                e = exact.get((t, v))
                if e is None:
                    e = exact[(t, v)] = [[], [], []]
                lst = e[tier - 2]
                if len(lst) < TOP:
                    lst.append((i, j))
    out = {}
    for t in keys:
        o = over.get(t)
        if o is None:
            continue
        ans = {"": [[i, syms[i][j], tier * 2 + 1] for tier, lst in zip((2, 3, 4), o) for i, j in lst][:TOP]}
        for (t2, v), e in exact.items():
            if t2 != t:
                continue
            rows = []
            for tier in (2, 3, 4):
                ex = e[tier - 2]
                exs = set(ex)
                rows += [(tier * 2, ij) for ij in ex]
                rows += [(tier * 2 + 1, ij) for ij in o[tier - 2] if ij not in exs]
            rows.sort(key=lambda r: (r[0], _u16(syms[r[1][0]][r[1][1]]), packages[r[1][0]]["path"], r[1][0], r[1][1]))
            ans[v] = [[i, syms[i][j], code] for code, (i, j) in rows[:TOP]]
        out[t] = ans
    return out


def _u16(s):
    """s's length in the script (UTF-16 code units), which rank sorts by."""
    return len(s.encode("utf-16-le")) // 2


def _order(packages, syms):
    """Every symbol as (package, index), in rank's order within a tier:
    length, path, package, index."""
    return [(i, j) for _, _, i, j in sorted(
        (_u16(s), packages[i]["path"], i, j) for i, ss in enumerate(syms) for j, s in enumerate(ss))]


def _postings(texts):
    """{gram: {variant: [ID, ...]}} and {gram: count of IDs} over texts (a
    symbol per ID). A gram is lowercase, of SYMCHARS: every 3 character
    one, and one character longer while the shorter one is in over EXT
    symbols, up to MAXG. A variant is the gram's text as the symbol spells
    it, after "^" where it starts a dotted part ("?" when lowercasing
    changed the symbol's length)."""
    post, cnt, over = {}, {}, None
    for n in range(3, MAXG + 1):
        got = {}
        for k, s in enumerate(texts):
            l = s.lower()
            same = len(l) == len(s)
            seen = set()
            for a in range(len(l) - n + 1):
                g = l[a:a + n]
                if over is not None and g[:-1] not in over:
                    continue
                if not SYMCHARS.issuperset(g):
                    continue
                if not same:
                    v = "?"
                elif a == 0 or l[a - 1] == ".":
                    v = "^" + s[a:a + n]
                else:
                    v = s[a:a + n]
                if (g, v) in seen:
                    continue
                seen.add((g, v))
                got.setdefault(g, {}).setdefault(v, []).append(k)
        over = set()
        for g, m in got.items():
            post[g] = m
            c = cnt[g] = len(set().union(*m.values()))
            if c > EXT:
                over.add(g)
        if not over:
            break
    return post, cnt


def _delta(xs):
    out, prev = [], 0
    for k, x in enumerate(xs):
        out.append(x - prev if k else x)
        prev = x
    return out


def _grams(packages, syms):
    """The x/H/ files (H: a hash of them all) for a symbol containing the
    query: IDs in rank order, each gram's ID lists by variant in pages of
    PAGE IDs, a directory per gram's first 2 characters, the symbols' text
    in chunks of CH IDs. Returns (H, the base's "x", {name: text})."""
    order = _order(packages, syms)
    texts = [syms[i][j] for i, j in order]
    post, cnt = _postings(texts)
    out, dirs = {}, {}
    for g in sorted(post):
        m = post[g]
        union = sorted(set().union(*m.values()))
        starts = union[::PAGE]
        dirs.setdefault(g[:2], {})[g] = [len(union)] + starts[1:]
        for p, lo in enumerate(starts):
            hi = starts[p + 1] if p + 1 < len(starts) else len(texts)
            page = {}
            for v in sorted(m):
                xs = m[v]
                xs = xs[bisect.bisect_left(xs, lo):bisect.bisect_left(xs, hi)]
                if xs:
                    page[v] = _delta(xs)
            out["g/%s.%d.js" % (fname(g), p)] = _dumps(page)
    for pp, d in dirs.items():
        out["d/%s.js" % fname(pp)] = _dumps(d)
    for c in range(0, len(order), CH):
        out["c/%d.js" % (c // CH)] = _dumps([[i, j, syms[i][j]] for i, j in order[c:c + CH]])
    lens = [_u16(s) for s in texts]
    first = []
    for k, n in enumerate(lens):
        while len(first) <= n:
            first.append(k)
    first.append(len(texts))
    h = hashlib.sha256()
    for n in sorted(out):
        h.update(n.encode() + b"\0" + out[n].encode() + b"\0")
    xh = h.hexdigest()[:12]
    meta = {"h": xh, "ext": EXT, "max": MAXG, "ch": CH, "n": len(texts), "len": first, "d": "".join(sorted(dirs))}
    return xh, meta, {"x/%s/%s" % (xh, n): x for n, x in out.items()}


def build(packages):
    """packages: the index entries (path, module, version, summary,
    symbols) in rank's data order. Returns (base file name, {name: text})
    for search/."""
    syms = []
    for e in packages:
        seen = set()
        ss = []
        for s in e.get("symbols") or []:
            if s not in seen:
                seen.add(s)
                ss.append(s)
        syms.append(ss)
    split = set()
    while True:
        shards = _shards(syms, split)
        texts = {k: _shard_text(rows, syms) for k, rows in shards.items()}
        more = {k for k, x in texts.items() if len(x.encode()) > LIMIT and len(k) >= 3 and k not in split
                and any(len(p) > len(k) for i, js in shards[k].items() for j in js
                        for p in syms[i][j].lower().split(".") if p.startswith(k))}
        if not more:
            break
        split |= more
    short = set()
    for ss in syms:
        for s in ss:
            l = s.lower()
            for n in range(1, SHORT + 1):
                for a in range(len(l) - n + 1):
                    short.add(l[a:a + n])
    keys = short | split
    answers = _answers(packages, syms, keys)
    files = {}
    p = {}
    for k, x in sorted(texts.items()):
        n = _name("p", k, x)
        files[n] = x
        p[k] = [len(x.encode()), _h(x)]
    q = {}
    for k, a in sorted(answers.items()):
        x = _dumps(a)
        files[_name("q", k, x)] = x
        q[k] = _h(x)
    xh, xmeta, xfiles = _grams(packages, syms)
    files.update(xfiles)
    x = _dumps({
        "schema": 2,
        "packages": [[e["path"], e["module"], e["version"], e.get("summary") or ""] for e in packages],
        "p": p,
        "split": sorted(split),
        "q": q,
        "x": xmeta,
    })
    name = "base.%s.js" % hashlib.sha256(x.encode()).hexdigest()[:16]
    files[name] = x
    return name, files
