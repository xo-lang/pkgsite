"""changed.py SITE LISTING: reads file names (one per line) on stdin and
prints those whose bytes differ from the bucket's copy. LISTING is the
JSON of `aws s3api list-objects-v2 --query "Contents[].[Key,ETag]"` (a
list of [key, etag] pairs, or null for an empty bucket), or lines of
KEY<TAB>ETAG from a head-object each (publish-r2.sh; empty when the
bucket has none of them). An object put in
one part (put-object) has its MD5 in hex as its ETag, so a file whose MD5
matches is already there byte for byte. A multipart ETag (it has a "-")
never matches, so such a file is sent again."""

import hashlib
import json
import sys


def md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def etags(listing):
    """key -> ETag without its quotes."""
    out = {}
    for row in listing or []:
        if isinstance(row, list) and len(row) == 2 and isinstance(row[0], str) and isinstance(row[1], str):
            out[row[0]] = row[1].strip('"').lower()
    return out


def changed(site, names, have):
    for n in names:
        if have.get(n) != md5(site + "/" + n):
            yield n


def read_listing(text):
    """A list-objects-v2 JSON listing, or KEY<TAB>ETAG lines; anything else
    raises ValueError."""
    t = text.strip()
    if not t or "\t" in t.split("\n", 1)[0] and not t.startswith(("[", "null")):
        rows = []
        for line in t.split("\n") if t else []:
            parts = line.split("\t")
            if len(parts) != 2 or not parts[0]:
                raise ValueError("bad listing line: %r" % line[:200])
            rows.append(parts)
        return etags(rows)
    return etags(json.loads(t))


def main(argv):
    site, listing = argv[1], argv[2]
    with open(listing, encoding="utf-8") as f:
        have = read_listing(f.read())
    names = [l.rstrip("\n") for l in sys.stdin if l.strip()]
    for n in changed(site, names, have):
        print(n)


if __name__ == "__main__":
    main(sys.argv)
