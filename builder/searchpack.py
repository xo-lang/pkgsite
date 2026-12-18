"""The search index packed for the search Worker (xo ADR 0832, step 1b):
one file the Worker's Xo component embeds and scans as it is, with no
parse at start. It ranks as the home page's single-index script
(tests/testdata/search_v1.js), and holds what builder/searchdb.py's tables
hold, in the same rank order.

Layout, every integer a little endian u32:

    magic "XOSRCH01"
    npkg nsym npart nname
    the offsets of: pkgs strs syms owners lower upper names parts
    pkgs    npkg records of 14: path, module, version, summary, lpath,
            lsummary (each an offset into strs and a length), then llen
            and plen (lowercase last element's and path's lengths in
            UTF-16 units); a package's number is its place in path order
    strs    the packages' strings, UTF-8
    syms    nsym + 1 offsets into lower: symbol i is lower[syms[i] ..
            syms[i + 1] - 1] (a newline ends each); symbols in rank order
            (UTF-16 length, then path, then index order, then list order),
            a name its path repeats left out (rank shows only the first)
    owners  nsym package numbers
    lower   the lowercased names, each ending in a newline
    upper   a bit for each byte of lower: set where the name has the byte
            in upper case (names are ASCII; a name that is not fails the
            build)
    names   nname symbol numbers in the order of their lowercased names
            (then number): tier 2 for a query with a dot
    parts   npart offsets into lower, one for each distinct dotted part of
            each symbol (it runs to the next dot or newline), in the order
            of the part's bytes (then offset): tier 2 by last part, tier 3
            by prefix
"""

import struct

MAGIC = b"XOSRCH01"


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def pack(packages):
    paths = [e["path"] for e in packages]
    order = sorted(range(len(packages)), key=lambda i: (paths[i].encode("utf-16-be"), i))
    pord = {i: k for k, i in enumerate(order)}
    strs = bytearray()

    def put(s):
        b = s.encode("utf-8")
        o = len(strs)
        strs.extend(b)
        return o, len(b)

    pk = []
    syms = []
    seen = set()
    for i in order:
        e = packages[i]
        path = paths[i]
        summary = e.get("summary") or ""
        lp = path.lower()
        rec = []
        for s in (path, e["module"], e["version"], summary, lp, summary.lower()):
            rec.extend(put(s))
        rec += [_u16(lp.rsplit("/", 1)[-1]), _u16(lp)]
        pk.append(rec)
        for j, s in enumerate(e.get("symbols") or []):
            if (path, s) in seen:
                continue
            seen.add((path, s))
            if not s.isascii() or "\n" in s:
                raise ValueError("searchpack: symbol %r of %s is not one line of ASCII" % (s, path))
            syms.append((_u16(s), pord[i], j, s))
    syms.sort()
    lower = bytearray()
    upper = bytearray()
    offs, owners, parts = [], [], []
    for n, po, j, s in syms:
        o = len(lower)
        offs.append(o)
        owners.append(po)
        lower.extend(s.lower().encode())
        lower.append(10)
        p = o
        seenp = set()
        for x in s.lower().split("."):
            if x not in seenp:
                seenp.add(x)
                parts.append((x.encode(), p))
            p += len(x) + 1
    offs.append(len(lower))
    upper = bytearray((len(lower) + 7) // 8)
    k = 0
    for n, po, j, s in syms:
        for c in s.encode():
            if 65 <= c <= 90:
                upper[k >> 3] |= 1 << (k & 7)
            k += 1
        k += 1
    names = sorted(range(len(syms)), key=lambda i: (lower[offs[i]:offs[i + 1] - 1], i))
    parts.sort()
    secs = [
        b"".join(struct.pack("<14I", *r) for r in pk),
        bytes(strs),
        struct.pack("<%dI" % len(offs), *offs),
        struct.pack("<%dI" % len(owners), *owners),
        bytes(lower),
        bytes(upper),
        struct.pack("<%dI" % len(names), *names),
        struct.pack("<%dI" % len(parts), *(o for _, o in parts)),
    ]
    head = len(MAGIC) + 4 * 4 + 4 * len(secs)
    at, starts = head, []
    for s in secs:
        at = (at + 3) & ~3
        starts.append(at)
        at += len(s)
    out = bytearray(MAGIC + struct.pack("<4I", len(pk), len(syms), len(parts), len(names)) + struct.pack("<%dI" % len(secs), *starts))
    for st, s in zip(starts, secs):
        out.extend(b"\0" * (st - len(out)))
        out.extend(s)
    return bytes(out)


if __name__ == "__main__":
    import json
    import sys
    with open(sys.argv[1], encoding="utf-8") as f:
        data = pack(json.load(f)["packages"])
    with open(sys.argv[2], "wb") as f:
        f.write(data)
    print("searchpack: %d bytes" % len(data))
