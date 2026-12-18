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

Layout: magic "XOSRCH03", then 8 counts (npkg nsym nent ntri nhot 0 walk 0),
then the offsets of 30 sections, each 4-aligned. Integers are little
endian: u32 unless marked u24 (3 bytes, the section padded by one byte, so
the Worker reads each as a u32 masked to 24 bits) or u16 (padded by two).
Symbol and entry numbers, and offsets into their lists, fit in 24 bits
(pack raises when one does not); package numbers in 16 (task #2450: the
Worker was 91% of Cloudflare's 64 MiB with u32s).

     0 pkgs     npkg records of 14: path, module, version, summary, lpath,
                lsummary (offset into strs, length), llen, plen (UTF-16
                lengths of the lowercase last element and path); packages
                in path order
     1 strs     their UTF-8
     2 ent      nent + 1 offsets into dlow (u24)
     3 dlow     the entries lowercased, back to back
     4 dup      a bit for each byte of dlow, set where the entry has it in
                upper case (names are ASCII: a name that is not fails)
     5 rev      the entries in the order of their reversed lowercase (u24)
     6 sym      for every SYMBLK symbols, the offset into sparts of the
                first one's parts (u24); 29 scnt holds each one's count
     7 sparts   each symbol's parts, entry numbers in order (u24)
     8 owners   each symbol's package (u16)
     9 posto, 10 post     entry -> the symbols holding it (u24)
    11 lasto, 12 last     entry -> the symbols whose last part it is (u24)
    13 notlo, 14 notl     entry -> the symbols holding it before the last part (u24)
    15 names    the symbols in the order of their lowercase name (u24)
    16 trik     ntri trigram keys (b0 << 16 | b1 << 8 | b2), sorted
    17 trio     ntri + 1 offsets into tri; 19 tric: each list's length
    18 tri      for each trigram, the entries whose lowercase holds it, as
                varint gaps (bytes)
    20 hotk     nhot keys (first entry, end entry), sorted: the ranges of
                entries a prefix selects that hold more than HOTN;
                21 hoto: nhot + 1 offsets into 22 hot
    22 hot      for each, its first symbols in rank order holding one of
                its entries: min(HOTMAX, max(HOTK, entries / 4)) of them (u24)
    23 hott     1 where a hot list stops at HOTK
    24 bytes    256 bits: the bytes of lowercase names
    25 pairs    65536 bits: the byte pairs of lowercase names
    26 thoto    ntri + 1 offsets into 27 thot
    27 thot     for a trigram more than TRIN entries hold, the first TRIK
                symbols in rank order whose parts hold it (else none) (u24)
    28 thott    1 where a trigram's list stops at TRIK
    29 scnt     each symbol's number of parts (u8)

Until task #2450, sections 29 to 32 held the trigrams as written with an
upper case byte (3.9 MB); a query with upper case now reads its lowercase
trigram's list and checks the case of each entry.
"""

import heapq
import json
import os
import struct
import sys

MAGIC = b"XOSRCH03"
WALK = 2048    # symbols every query tests in rank order before any index
HOTN = 256     # a prefix range of more entries than this gets a hot list
HOTK = 512
HOTMAX = 8192  # a range of n entries keeps min(HOTMAX, max(HOTK, n / 4))
TRIN = 4096    # a trigram held by more entries than this gets a hot list
TRIK = 1024    # of its first TRIK symbols
SYMBLK = 16    # symbols per base offset of their parts (worker/main.xo SYMBLK)


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def _u32s(xs):
    return struct.pack("<%dI" % len(xs), *xs)


def _offs(ls):
    off = [0]
    for l in ls:
        off.append(off[-1] + len(l))
    return off


def _u24s(xs):
    """little endian u24s, then a byte of padding: the Worker reads one
    as a u32 masked to 24 bits (worker/main.xo a3)"""
    out = bytearray()
    for x in xs:
        if not 0 <= x < 1 << 24:
            raise ValueError("searchpack: %d does not fit in 24 bits" % x)
        out += x.to_bytes(3, "little")
    return bytes(out) + b"\0"


def _u16s(xs):
    """little endian u16s, then two bytes of padding (worker/main.xo a2)"""
    if any(not 0 <= x < 1 << 16 for x in xs):
        raise ValueError("searchpack: a value does not fit in 16 bits")
    return struct.pack("<%dH" % len(xs), *xs) + b"\0\0"


def _lists(ls):
    off, flat = [0], []
    for l in ls:
        flat.extend(l)
        off.append(len(flat))
    return _u24s(off), _u24s(flat)


def pack(packages, walk=WALK, hotn=HOTN, hotmin=HOTK, hotmax=HOTMAX, trin=TRIN, trimax=TRIK):
    """the packed index; the limits are parameters so a small index's tests
    take every path a large one does"""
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
    # hot lists: for each range of entries that a prefix (any length)
    # selects, when it holds more than HOTN, its first HOTK symbols
    ranges = set()
    for k in range(len(dl)):
        b = dl[k]
        for m in range(1, len(b) + 1):
            if k > 0 and dl[k - 1][:m] == b[:m]:
                continue  # counted from the range's first entry
            p = b[:m]
            e = k
            lo, hi = k, len(dl)
            while lo < hi:
                mid = (lo + hi) // 2
                if dl[mid][:m] <= p:
                    lo = mid + 1
                else:
                    hi = mid
            e = lo
            if e - k <= hotn:
                break  # longer prefixes select fewer
            ranges.add((k, e))
    hotk, hots, hott = [], [], []
    for a, b in sorted(ranges):
        lim = min(hotmax, max(hotmin, (b - a) // 4))
        out, lastid = [], -1
        for i in heapq.merge(*[post[k] for k in range(a, b)]):
            if i != lastid:
                out.append(i)
                lastid = i
                if len(out) >= lim:
                    break
        hotk += [a, b]
        hots.append(out)
        hott.append(1 if len(out) >= lim else 0)
    # trigram hot lists: for a trigram more than TRIN entries hold, the
    # first TRIK symbols in rank order whose parts hold it
    thot, thott = [], []
    for g in trik:
        ks = tri[g]
        if len(ks) <= trin:
            thot.append([])
            thott.append(0)
            continue
        out, lastid = [], -1
        for i in heapq.merge(*[post[k] for k in ks]):
            if i != lastid:
                out.append(i)
                lastid = i
                if len(out) >= trimax:
                    break
        thot.append(out)
        thott.append(1 if len(out) >= trimax else 0)
    bits = bytearray(32)
    pairs = bytearray(8192)
    for s in names:
        b = s.lower().encode()
        for c in b:
            bits[c >> 3] |= 1 << (c & 7)
        for j in range(len(b) - 1):
            x = b[j] << 8 | b[j + 1]
            pairs[x >> 3] |= 1 << (x & 7)
    _, sf = _lists(sparts)
    # a symbol's parts: a u24 base every SYMBLK symbols, a u8 count each
    sbase, scnt, at = [], bytearray(), 0
    for i, ps in enumerate(sparts):
        if i % SYMBLK == 0:
            sbase.append(at)
        if len(ps) > 255:
            raise ValueError("searchpack: a symbol of more than 255 parts")
        scnt.append(len(ps))
        at += len(ps)
    so = _u24s(sbase)
    po, pf = _lists(post)
    lo, lf = _lists(last)
    no, nf = _lists(notl)
    ho, hf = _lists(hots)
    to, tf = _lists(thot)
    # hoto and thoto stay u32 (the Worker reads them with arr)
    ho = _u32s(_offs(hots))
    to = _u32s(_offs(thot))
    secs = [
        b"".join(_u32s(r) for r in pk), bytes(strs),
        _u24s(eoff), bytes(dlow), bytes(dup), _u24s(rev),
        so, sf, _u16s(owners),
        po, pf, lo, lf, no, nf,
        _u24s(byname),
        _u32s([int.from_bytes(g, "big") for g in trik]), _u32s(toff), bytes(tdata), _u32s(tcnt),
        _u32s(hotk), ho, hf, _u32s(hott),
        bytes(bits), bytes(pairs),
        to, tf, _u32s(thott),
        bytes(scnt),
    ]
    head = len(MAGIC) + 8 * 4 + 4 * len(secs)
    at, starts = head, []
    for s in secs:
        at = (at + 3) & ~3
        starts.append(at)
        at += len(s)
    out = bytearray(MAGIC + _u32s([len(pk), len(names), len(ents), len(trik), len(hotk) // 2, 0, walk, 0]) + _u32s(starts))
    for st, s in zip(starts, secs):
        out.extend(b"\0" * (st - len(out)))
        out.extend(s)
    return bytes(out)


def core_module(component):
    """The core module of a wasi:http component xo builds (worker/main.xo):
    its first section, after the 8 byte header and the section id, a LEB128
    size, then the module. worker/worker.mjs runs it."""
    if component[:4] != b"\0asm" or len(component) < 10:
        raise ValueError("not a WebAssembly component")
    i, n, sh = 9, 0, 0
    while True:
        c = component[i]
        i += 1
        n |= (c & 127) << sh
        sh += 7
        if c < 128:
            break
    if component[i:i + 4] != b"\0asm" or i + n > len(component):
        raise ValueError("the component's first section is not a core module")
    return component[i:i + n]


# the files of worker/ a deploy sends or builds from; with the xo release
# and search.bin they name the deployed Worker (deploy_id)
WORKER_FILES = ("main.xo", "xo.mod", "worker.mjs", "live.mjs", "wrangler.prod.toml", "search.bin")
LIVE_URL = "https://pkg.xolang.org/api/search?q=xml"


def deploy_id(xo_version, worker_dir):
    """A hash of everything the deployed Worker is made from: the xo
    release that builds it, search.bin and the Worker's files."""
    import hashlib
    h = hashlib.sha256(b"xo " + xo_version.encode() + b"\n")
    for name in WORKER_FILES:
        with open(os.path.join(worker_dir, name), "rb") as f:
            b = f.read()
        h.update(b"%s %d\n" % (name.encode(), len(b)))
        h.update(b)
    return h.hexdigest()[:32]


def live_id(url=LIVE_URL, timeout=30):
    """The deploy ID the live Worker answers in x-search-pack, or "" when
    it gives none or does not answer."""
    import urllib.request
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "pkgsite-build"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.headers.get("x-search-pack", "") or ""
    except Exception as e:
        print("searchpack: %s: %s" % (url, e), file=sys.stderr)
        return ""


def deploy_plan(xo_version, worker_dir, url=LIVE_URL):
    """Writes worker_dir/pack-id.mjs and says whether to deploy: not when
    the live Worker already answers this ID (an unchanged pack and
    Worker), else yes (a change, an older Worker without the header, or
    no answer)."""
    want = deploy_id(xo_version, worker_dir)
    with open(os.path.join(worker_dir, "pack-id.mjs"), "w", encoding="utf-8") as f:
        f.write("// written by builder/searchpack.py deploy_plan\nexport default %s;\n" % json.dumps(want))
    have = live_id(url)
    return want, have, want != have


if __name__ == "__main__":
    # python3 -m builder.searchpack INDEX.json OUT.bin: pack a package list
    # python3 -m builder.searchpack --core COMPONENT.wasm OUT.wasm: its core module
    if sys.argv[1] == "--deploy-plan":
        # --deploy-plan XO_VERSION WORKER_DIR [URL]: GITHUB_OUTPUT lines
        want, have, go = deploy_plan(sys.argv[2], sys.argv[3], *sys.argv[4:5])
        print("searchpack: deploy id %s, live %s" % (want, have or "none"), file=sys.stderr)
        print("id=%s" % want)
        print("deploy=%d" % (1 if go else 0))
        sys.exit(0)
    if sys.argv[1] == "--core":
        with open(sys.argv[2], "rb") as f:
            core = core_module(f.read())
        with open(sys.argv[3], "wb") as f:
            f.write(core)
        print("searchpack: core module %d bytes" % len(core))
        sys.exit(0)
    with open(sys.argv[1], encoding="utf-8") as f:
        data = pack(json.load(f)["packages"])
    with open(sys.argv[2], "wb") as f:
        f.write(data)
    print("searchpack: %d bytes" % len(data))
