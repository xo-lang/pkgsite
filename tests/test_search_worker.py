"""The search Worker (worker/main.xo, xo ADR 0832; decisions/0004) answers
/search?q= with {"rows": [[path, module, version, symbol or null, key,
summary]...]} from the index builder/searchpack.py packs into it, and must
give exactly the rows of the single-index script (tests/testdata/search_v1.js,
run by tests/search_rank.js): built from a fixture with xo and run under
node (tests/worker_run.mjs) when an xo is at hand (PKGSITE_XO or on PATH),
and deployed when PKGSITE_SEARCH_URL names it (https://pkg.xolang.org/api
for the live one) (with PKGSITE_SEARCH_INDEX, a
package list as builder.build packs it, for a Worker packed from that)."""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import struct
import unittest
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from builder import searchpack  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
WORDS = ["account", "acc", "client", "create", "createbucket", "bucket", "get", "get_object", "list", "len", "map",
         "decode", "decoder", "encode", "json", "sha256", "base64", "next_page", "display", "describe", "des", "delete",
         "id", "x", "error", "parse", "split", "sort", "router", "mutex", "uuid", "time", "zzzq", "a", "b"]
TYPICAL = ["sha256", "base64", "CreateBucket", "create_bucket", "sqlite", "json", "client", "Client.get", "Bucket.Get",
           "decode", "http", "get_object", "time", "router", "error"]


def fixture(n=240, seed=1219):
    r = random.Random(seed)
    pkgs = []
    for i in range(n):
        name = r.choice(WORDS) + str(i)
        syms = []
        for _ in range(r.randint(0, 30)):
            w = [r.choice(WORDS) for _ in range(r.randint(1, 3))]
            s = "".join(x.capitalize() if r.random() < .5 else x for x in w)
            if r.random() < .4:
                s = r.choice(["Client", "Bucket", "List", "Str", "Map"]) + "." + s
            syms.append(s)
        if r.random() < .1:
            syms += syms[:2]  # duplicates, as a real index has
        pkgs.append({"path": "example.com/m%d/%s" % (i // 7, name), "module": "example.com/m%d" % (i // 7),
                     "version": "v1.0.%d" % i, "summary": "Package %s does %s." % (name, r.choice(WORDS)) if r.random() < .5 else "",
                     "symbols": syms})
    return pkgs


def queries(pkgs, seed=7):
    r = random.Random(seed)
    qs = set(["b", "B", "x", "_", ".", "a.", "id", "ID", "Id", "des", "Des", "DES", "get", "Get", "acc", "acco", "account",
              "Account", "client.", ".get", "x.y.z", "a.b.c", "List.len", "Map.get", "é", "zzzq", "example.com/m1", "does",
              "ecode", "ccount", "ucket", "reateb"] + TYPICAL)
    syms = [s for e in pkgs for s in e["symbols"]]
    for _ in range(150):
        s = r.choice(syms)
        parts = s.split(".")
        p = r.choice(parts)
        x = r.random()
        if x < .4:
            q = p[:r.randint(1, min(10, len(p)))]
        elif x < .6 and len(p) > 4:
            a = r.randint(1, len(p) - 3)
            q = p[a:a + r.randint(3, 6)]
        elif x < .75:
            q = s
        elif x < .85 and len(parts) > 1:
            q = parts[-2][-3:] + "." + parts[-1][:4]
        else:
            q = p
        qs.add(q.lower() if r.random() < .3 else q)
    return sorted(qs)


EDGE = ["Client", "client", "CLIENT", "get", "GET", "Get", "x", "X", "a.b", "Bucket.Get", ".", "..", "a..", '"', "'", "%", "_", "%_",
        "*", "[a]", "\\", "e\u0301", "\u00e9", "\u0130", "\u03a3", "\u0391\u03a3", "\u0391\u03a3 x", "x\u0130", "  get  ", "m1/", "/", "example", "does", "Package", "zzzq.brand",
        # spanning a dot: a part's end, whole middle parts, the next part's start
        "x.get", "nt.cre", "t.get_", "e.g", "s.Get", "Pages.next", ".next_page", "get.", "Client.Get", "List.Len", "y.z",
        "ient.list_e", "a.b.c.d", "Client.list_experiment_templates.x",
        # sparse exact keys and case: rows written as typed are few or none
        "DES", "Nex", "NexT", "googlecl", "GoogleCl", "acco", "eOPT", "De", "NE", "D", "dES"]


def reference(pkgs, qs, d):
    """rank's rows of the single-index script for each query."""
    with open(os.path.join(d, "ref-index.json"), "w", encoding="utf-8") as f:
        json.dump({"schema": 1, "packages": pkgs}, f)
    with open(os.path.join(d, "ref-queries.json"), "w", encoding="utf-8") as f:
        json.dump(qs, f)
    r = subprocess.run(["node", "--max-old-space-size=8192", os.path.join(HERE, "search_rank.js"),
                        os.path.join(d, "ref-index.json"), os.path.join(d, "ref-queries.json")],
                       capture_output=True, text=True, timeout=3000)
    if r.returncode != 0:
        raise AssertionError(r.stderr[-2000:])
    return {q: [tuple(x) for x in rows] for q, rows in json.loads(r.stdout).items()}


def differ(want, got_for):
    """The queries whose rows differ: (query, want, got), first rows only."""
    out = []
    for q, rows in want.items():
        got = got_for(q)
        if got != rows:
            i = next((k for k, (a, b) in enumerate(zip(rows, got)) if a != b), min(len(rows), len(got)))
            out.append((q, len(rows), len(got), i, rows[i:i + 2], got[i:i + 2]))
    return out


def worker_rows(base, q):
    # the zone answers Python-urllib's default User-Agent with 403
    req = urllib.request.Request(base.rstrip("/") + "/search?q=" + urllib.parse.quote(q, safe=""),
                                 headers={"User-Agent": "pkgsite-tests"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return [tuple(x) for x in json.load(r)["rows"]]


def xo_path():
    return os.environ.get("PKGSITE_XO") or shutil.which("xo")


def worker_answers(pkgs, qs, d, **limits):
    """the rows the Worker built with pkgs packed into it answers for qs,
    run under node"""
    d = tempfile.mkdtemp(dir=d)
    wd = os.path.join(d, "worker")
    shutil.copytree(os.path.join(os.path.dirname(HERE), "worker"), wd,
                    ignore=shutil.ignore_patterns("search.bin", "core.wasm", ".wrangler"))
    with open(os.path.join(wd, "search.bin"), "wb") as f:
        f.write(searchpack.pack(pkgs, **limits))
    comp = os.path.join(d, "search.wasm")
    r = subprocess.run([xo_path(), "build", "--targets=wasip2/wasm", "-o", comp, "."], cwd=wd,
                       capture_output=True, text=True, timeout=1200)
    if r.returncode != 0:
        raise AssertionError("xo build: " + (r.stdout + r.stderr)[-2000:])
    core = os.path.join(d, "core.wasm")
    with open(comp, "rb") as f, open(core, "wb") as g:
        g.write(searchpack.core_module(f.read()))
    qf = os.path.join(d, "worker-queries.json")
    with open(qf, "w", encoding="utf-8") as f:
        json.dump(qs, f)
    r = subprocess.run(["node", os.path.join(HERE, "worker_run.mjs"), os.path.join(wd, "worker.mjs"), core, qf],
                       capture_output=True, text=True, timeout=3000)
    if r.returncode != 0:
        raise AssertionError(r.stderr[-2000:])
    return {q: [tuple(x) for x in rows] for q, rows in json.loads(r.stdout).items()}


def tie_fixture():
    pkgs = fixture()
    # ties the fixture may miss: equal names in one package, an equal
    # path's name in two, a symbol that is a whole dotted name
    pkgs[5]["symbols"] = ["Get", "get", "Get", "Map.get", "List.get", "a.get.b", "Get.Get"] + pkgs[5]["symbols"]
    pkgs[6]["path"] = pkgs[6]["module"] + "/get"
    pkgs[7]["path"] = pkgs[7]["module"] + "/GET"
    pkgs[8]["summary"] = "Package get gets `get`."
    return pkgs


class SearchPackTest(unittest.TestCase):
    def test_pack_layout(self):
        pkgs = tie_fixture()
        b = searchpack.pack(pkgs)
        self.assertEqual(b[:8], searchpack.MAGIC)
        npkg, nsym = struct.unpack_from("<2I", b, 8)
        self.assertEqual(npkg, len(pkgs))
        secs = struct.unpack_from("<30I", b, 40)
        self.assertEqual(list(secs), sorted(secs))
        self.assertTrue(all(o % 4 == 0 and o <= len(b) for o in secs))

        def a3(base, i):
            return int.from_bytes(b[base + 3 * i:base + 3 * i + 3], "little")

        def a2(base, i):
            return int.from_bytes(b[base + 2 * i:base + 2 * i + 2], "little")
        # symbols are numbered in rank order (length, then path); a name its
        # package repeats is left out
        ent, dlow, sym, sparts, owners, scnt = secs[2], secs[3], secs[6], secs[7], secs[8], secs[29]
        paths = sorted((p["path"] for p in pkgs), key=lambda x: x.encode("utf-16-be"))
        got = []
        for i in range(nsym):
            parts = []
            at = a3(sym, i // searchpack.SYMBLK) + sum(b[scnt + j] for j in range(i - i % searchpack.SYMBLK, i))
            for j in range(at, at + b[scnt + i]):
                k = a3(sparts, j)
                parts.append(b[dlow + a3(ent, k):dlow + a3(ent, k + 1)].decode())
            got.append((len(".".join(parts)), paths[a2(owners, i)].encode("utf-16-be")))
        self.assertEqual(got, sorted(got))
        self.assertEqual(nsym, sum(len(set(p.get("symbols") or [])) for p in pkgs))

    def test_core_module(self):
        # a size over 127 takes two LEB128 bytes
        core = b"\0asm\x01\0\0\0" + bytes(range(200))
        comp = b"\0asm\x0d\0\x01\0" + b"\x01" + bytes([len(core) & 127 | 128, len(core) >> 7]) + core + b"\x07\x01\0"
        self.assertEqual(searchpack.core_module(comp), core)
        with self.assertRaises(ValueError):
            searchpack.core_module(comp[:30])
        with self.assertRaises(ValueError):
            searchpack.core_module(b"PK\3\4" + comp[4:])

    def test_pack_refuses_a_name_that_is_not_ascii(self):
        pkgs = fixture()
        pkgs[0]["symbols"] = ["caf\u00e9"]
        with self.assertRaises(ValueError):
            searchpack.pack(pkgs)

    @unittest.skipUnless(shutil.which("node") and xo_path(), "needs node and xo (PKGSITE_XO or on PATH)")
    def test_worker_ranks_as_the_single_index(self):
        pkgs = tie_fixture()
        qs = sorted(set(queries(pkgs) + EDGE))
        with tempfile.TemporaryDirectory() as d:
            want = reference(pkgs, qs, d)
            self.assertGreater(sum(1 for rows in want.values() if len(rows) == 50), 5,
                               "few queries reach the 50 row limit")
            self.assertEqual(set(r[4] for rows in want.values() for r in rows), set(range(12)) - {10},
                             "a tier or case was not taken")
            # tiny limits, so the fixture takes the paths the live index
            # takes: a short walk, cut and whole hot lists, merges past them
            got = worker_answers(pkgs, qs, d, walk=8, hotn=2, hotmin=4, hotmax=8, trin=2, trimax=4)
            # and the limits the live index is packed with
            got2 = worker_answers(pkgs, qs, d)
        self.assertEqual(differ(want, lambda q: got[q]), [])
        self.assertEqual(differ(want, lambda q: got2[q]), [])


@unittest.skipUnless(shutil.which("node") and os.environ.get("PKGSITE_SEARCH_URL"), "needs node and PKGSITE_SEARCH_URL")
class SearchWorkerTest(unittest.TestCase):
    def test_worker_ranks_as_the_single_index(self):
        # the Worker holds the index of PKGSITE_SEARCH_INDEX packed into
        # it, or else the fixture's
        if os.environ.get("PKGSITE_SEARCH_INDEX"):
            with open(os.environ["PKGSITE_SEARCH_INDEX"], encoding="utf-8") as f:
                pkgs = json.load(f)["packages"]
        else:
            pkgs = fixture()
        qs = sorted(set(queries(pkgs, 1219) + TYPICAL + EDGE))
        with tempfile.TemporaryDirectory() as d:
            want = reference(pkgs, qs, d)
        base = os.environ["PKGSITE_SEARCH_URL"]
        self.assertEqual(differ(want, lambda q: worker_rows(base, q))[:3], [])


if __name__ == "__main__":
    unittest.main()
