"""The search index packed for the search Worker (xo ADR 0832, step 1b):
one file the Worker's Xo component embeds and reads in place, ranked as the
home page's single-index script (tests/testdata/search_v1.js).

Symbols are numbered in rank order (UTF-16 length, then path, then index
order, then list order; a name its path repeats is left out, as rank shows
only the first). A symbol is a list of parts (its dotted pieces), each a
number in a dictionary of the distinct parts as written, sorted by their
lowercase then as written. Postings say which symbols hold an entry, in
rank order. A query reads, for each of rank's symbol keys, only the
postings that can hold that key's rows, merged in rank order until the key
has its 50 (worker/main.xo).

Layout: magic "XOSRCH02", then 8 counts (npkg nsym nent ntri nhot 0 0 0),
then the offsets of 26 sections, every integer a little endian u32:

     0 pkgs     npkg records of 14: path, module, version, summary, lpath,
                lsummary (offset into strs, length), llen, plen (UTF-16
                lengths of the lowercase last element and path); packages
                in path order
     1 strs     their UTF-8
     2 ent      nent + 1 offsets into dlow
     3 dlow     the entries lowercased, back to back
     4 dup      a bit for each byte of dlow, set where the entry has it in
                upper case (names are ASCII: a name that is not fails)
     5 rev      the entries in the order of their reversed lowercase
     6 sym      nsym + 1 offsets into sparts
     7 sparts   each symbol's parts, entry numbers in order
     8 owners   each symbol's package
     9 posto, 10 post     entry -> the symbols holding it
    11 lasto, 12 last     entry -> the symbols whose last part it is
    13 notlo, 14 notl     entry -> the symbols holding it before the last part
    15 names    the symbols in the order of their lowercase name
    16 trik     ntri trigram keys (b0 << 16 | b1 << 8 | b2), sorted
    17 trio     ntri + 1 offsets into tri; 19 tric: each list's length
    18 tri      for each trigram, the entries whose lowercase holds it, as
                varint gaps (bytes)
    20 hotk     nhot keys of prefixes of 1 to 3 bytes (len << 24 | bytes),
                sorted; 21 hoto: nhot + 1 offsets into 22 hot
    22 hot      for a prefix that starts more than HOTN entries, the first
                HOTK symbols in rank order that have a part starting with it
    23 hott     1 where a hot list stops at HOTK
    24 bytes    256 bits: the bytes of lowercase names
    25 pairs    65536 bits: the byte pairs of lowercase names
"""

import heapq
import struct

MAGIC = b"XOSRCH02"
HOTN = 256
HOTK = 512


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def _u32s(xs):
    return struct.pack("<%dI" % len(xs), *xs)


def _lists(ls):
    off, flat = [0], []
    for l in ls:
        flat.extend(l)
        off.append(len(flat))
    return _u32s(off), _u32s(flat)


def pack(packages):
    paths = [e["path"] for e in packages]
    if len(set(paths)) != len(paths):
        raise ValueError("searchpack: an index path repeats")
    order = sorted(range(len(packages)), key=lambda i: (paths[i].encode("utf-16-be"), i))
    pord = {i: k for k, i in enumerate(order)}
    strs = bytearray()

    def put(s):
        b = s.encode("utf-8")
        o = len(strs)
        strs.extend(b)
        return o, len(b)

    pk, syms = [], []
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
        seen = set()
        for j, s in enumerate(e.get("symbols") or []):
            if s in seen:
                continue
            seen.add(s)
            if not s.isascii() or "\n" in s:
                raise ValueError("searchpack: symbol %r of %s is not one line of ASCII" % (s, path))
            syms.append((_u16(s), pord[i], j, s))
    syms.sort()
    names = [s for *_, s in syms]
    owners = [po for _, po, _, _ in syms]
    ents = sorted(set(p for s in names for p in s.split(".")), key=lambda p: (p.lower().encode(), p.encode()))
    eid = {p: k for k, p in enumerate(ents)}
    dl = [p.lower() for p in ents]
    sparts = [[eid[p] for p in s.split(".")] for s in names]
    post = [[] for _ in ents]
    last = [[] for _ in ents]
    notl = [[] for _ in ents]
    for i, ps in enumerate(sparts):
        for k in sorted(set(ps)):
            post[k].append(i)
        last[ps[-1]].append(i)
        for k in sorted(set(ps[:-1])):
            notl[k].append(i)
    dlow = bytearray()
    eoff = []
    for p in dl:
        eoff.append(len(dlow))
        dlow.extend(p.encode())
    eoff.append(len(dlow))
    dup = bytearray((len(dlow) + 7) // 8)
    k = 0
    for p in ents:
        for c in p.encode():
            if 65 <= c <= 90:
                dup[k >> 3] |= 1 << (k & 7)
            k += 1
    rev = sorted(range(len(ents)), key=lambda k: (dl[k][::-1].encode(), k))
    byname = sorted(range(len(names)), key=lambda i: (names[i].lower().encode(), i))
    tri = {}
    for k, p in enumerate(dl):
        b = p.encode()
        for g in set(b[j:j + 3] for j in range(len(b) - 2)):
            tri.setdefault(g, []).append(k)
    trik = sorted(tri)
    tdata = bytearray()
    toff, tcnt = [], []
    for g in trik:
        toff.append(len(tdata))
        tcnt.append(len(tri[g]))
        prev = -1
        for x in tri[g]:
            d = x - prev
            prev = x
            while d >= 128:
                tdata.append(d & 127 | 128)
                d >>= 7
            tdata.append(d)
    toff.append(len(tdata))
    pref = {}
    for k, p in enumerate(dl):
        b = p.encode()
        for m in (1, 2, 3):
            if len(b) >= m:
                pref.setdefault(b[:m], []).append(k)
    hotk, hots, hott = [], [], []
    for p in sorted(pref, key=lambda b: (len(b) << 24) | int.from_bytes(b.ljust(3, b"\0"), "big")):
        ks = pref[p]
        if len(ks) <= HOTN:
            continue
        out, lastid = [], -1
        for i in heapq.merge(*[post[k] for k in ks]):
            if i != lastid:
                out.append(i)
                lastid = i
                if len(out) >= HOTK:
                    break
        hotk.append((len(p) << 24) | int.from_bytes(p.ljust(3, b"\0"), "big"))
        hots.append(out)
        hott.append(1 if len(out) >= HOTK else 0)
    bits = bytearray(32)
    pairs = bytearray(8192)
    for s in names:
        b = s.lower().encode()
        for c in b:
            bits[c >> 3] |= 1 << (c & 7)
        for j in range(len(b) - 1):
            x = b[j] << 8 | b[j + 1]
            pairs[x >> 3] |= 1 << (x & 7)
    so, sf = _lists(sparts)
    po, pf = _lists(post)
    lo, lf = _lists(last)
    no, nf = _lists(notl)
    ho, hf = _lists(hots)
    secs = [
        b"".join(_u32s(r) for r in pk), bytes(strs),
        _u32s(eoff), bytes(dlow), bytes(dup), _u32s(rev),
        so, sf, _u32s(owners),
        po, pf, lo, lf, no, nf,
        _u32s(byname),
        _u32s([int.from_bytes(g, "big") for g in trik]), _u32s(toff), bytes(tdata), _u32s(tcnt),
        _u32s(hotk), ho, hf, _u32s(hott),
        bytes(bits), bytes(pairs),
    ]
    head = len(MAGIC) + 8 * 4 + 4 * len(secs)
    at, starts = head, []
    for s in secs:
        at = (at + 3) & ~3
        starts.append(at)
        at += len(s)
    out = bytearray(MAGIC + _u32s([len(pk), len(names), len(ents), len(trik), len(hotk), 0, 0, 0]) + _u32s(starts))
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
