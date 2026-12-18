"""publish-r2.sh with DRY_RUN=1: the upload order, content types, cache
headers and the file name guard, with no credentials and no network."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "publish-r2.sh")


def run(site, **env):
    e = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DRY_RUN": "1"}
    e.update(env)
    return subprocess.run(["sh", SCRIPT, site], env=e, capture_output=True, text=True)


def make(root, files):
    for f in files:
        p = os.path.join(root, f)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("x")


class PublishTest(unittest.TestCase):
    def test_order_and_headers(self):
        with tempfile.TemporaryDirectory() as d:
            make(d, ["catalog.json", "index.html",
                     "example.com/m@v1.0.0/index.html", "example.com/m@v1.0.0/sub/index.html",
                     "example.com/m/index.html", "example.com/m/versions.html",
                     "std/charset@0.46.0/index.html"])
            r = run(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            puts = [l.split("\t") for l in r.stdout.splitlines() if l.startswith("put ")]
            keys = [p[0][4:] for p in puts]
            self.assertEqual(keys[-2:], ["index.html", "catalog.json"])
            self.assertEqual(len(keys), 7)
            h = {p[0][4:]: (p[1], p[2]) for p in puts}
            self.assertEqual(h["example.com/m@v1.0.0/index.html"], ("text/html; charset=utf-8", "public, max-age=300"))
            self.assertEqual(h["std/charset@0.46.0/index.html"][1], "public, max-age=300")
            self.assertEqual(h["example.com/m/versions.html"][1], "public, max-age=300")
            self.assertEqual(h["catalog.json"], ("application/json", "public, max-age=300"))
            self.assertIn("7 file(s) to xo-pkgsite", r.stdout)

    def test_refuses_odd_names_and_non_sites(self):
        with tempfile.TemporaryDirectory() as d:
            make(d, ["catalog.json", "bad name.html"])
            r = run(d)
            self.assertEqual(r.returncode, 2)
            self.assertIn("unexpected file name", r.stderr)
        with tempfile.TemporaryDirectory() as d:
            r = run(d)
            self.assertEqual(r.returncode, 2)
            self.assertIn("catalog.json is missing", r.stderr)

    def test_pages_only(self):
        # task #2445: an older release's std pages, no catalog.json or
        # index.html, published only when the run says so
        with tempfile.TemporaryDirectory() as d:
            make(d, ["std/xml@v0.61.0/index.html", "std/term@v0.61.0/index.html"])
            r = run(d)
            self.assertEqual(r.returncode, 2)
            self.assertIn("catalog.json is missing", r.stderr)
            r = run(d, PUBLISH_PAGES_ONLY="1")
            self.assertEqual(r.returncode, 0, r.stderr)
            keys = [l.split("\t")[0][4:] for l in r.stdout.splitlines() if l.startswith("put ")]
            self.assertEqual(keys, ["std/term@v0.61.0/index.html", "std/xml@v0.61.0/index.html"])
            # a site that has a catalog is not pages only
            make(d, ["catalog.json"])
            r = run(d, PUBLISH_PAGES_ONLY="1")
            self.assertEqual(r.returncode, 2)

    def test_needs_credentials_and_an_r2_endpoint(self):
        with tempfile.TemporaryDirectory() as d:
            make(d, ["catalog.json"])
            r = run(d, DRY_RUN="0")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("R2_ACCESS_KEY_ID", r.stderr)
            r = run(d, DRY_RUN="0", R2_ACCESS_KEY_ID="k", R2_SECRET_ACCESS_KEY="s", R2_ENDPOINT="https://s3.example.com")
            self.assertEqual(r.returncode, 2)
            self.assertIn("r2.cloudflarestorage.com", r.stderr)


FAKE_AWS = """#!/bin/sh
# records each put-object as KEY<TAB>CONTENT-TYPE<TAB>CACHE; fails for $FAIL_KEY;
# list-objects-v2 prints $FAKE_LISTING (else an empty bucket's null)
if [ "$1" = s3 ] && [ "$2" = cp ]; then
  # s3 cp SRC s3://BUCKET/PREFIX --recursive ...: a row per file under SRC
  src=$3 dst=${4#s3://*/} ct="" cc=""
  shift 4
  while [ $# -gt 0 ]; do
    case $1 in --content-type) ct=$2; shift ;; --cache-control) cc=$2; shift ;; esac
    shift
  done
  echo "cp $dst" >> "$AWS_LOG.calls"
  (cd "$src" && find . -type f | sed 's|^\./||' | sort) | while IFS= read -r f; do
    [ -n "$FAIL_KEY" ] && [ "$dst/$f" = "$FAIL_KEY" ] && exit 1
    printf '%s\\t%s\\t%s\\n' "$dst/$f" "$ct" "$cc" >> "$AWS_LOG"
  done || exit 1
  exit 0
fi
if [ "$2" = head-object ]; then
  # head-object --key KEY: its ETag from $FAKE_LISTING, a 404 when it has
  # none, a 403 for $FAKE_HEAD_FAIL
  key=""
  while [ $# -gt 0 ]; do case $1 in --key) key=$2; shift ;; esac; shift; done
  echo "head $key" >> "$AWS_LOG.calls"
  if [ -n "$FAKE_HEAD_FAIL" ] && [ "$key" = "$FAKE_HEAD_FAIL" ]; then
    echo "An error occurred (403) when calling the HeadObject operation: Forbidden" >&2; exit 254
  fi
  e=$([ -n "$FAKE_LISTING" ] && python3 -I -c 'import json,sys
for k, e in json.load(open(sys.argv[1])) or []:
    if k == sys.argv[2]: print(e)' "$FAKE_LISTING" "$key")
  if [ -z "$e" ]; then
    echo "An error occurred (404) when calling the HeadObject operation: Not Found" >&2; exit 254
  fi
  echo "$e"
  exit 0
fi
if [ "$2" = list-objects-v2 ]; then
  echo list >> "$AWS_LOG.calls"
  if [ -n "$FAKE_LISTING" ]; then cat "$FAKE_LISTING"; else echo null; fi
  exit 0
fi
key="" ct="" cc=""
while [ $# -gt 0 ]; do
  case $1 in --key) key=$2; shift ;; --content-type) ct=$2; shift ;; --cache-control) cc=$2; shift ;; esac
  shift
done
[ -n "$FAIL_KEY" ] && [ "$key" = "$FAIL_KEY" ] && exit 1
printf '%s\\t%s\\t%s\\n' "$key" "$ct" "$cc" >> "$AWS_LOG"
"""


class ParallelPublishTest(unittest.TestCase):
    """The real upload path (no DRY_RUN) with a fake aws: pages go
    PUBLISH_JOBS at a time, every one before the last two files, and a
    failed page stops the publish before catalog.json."""

    FILES = ["catalog.json", "index.html", "_doc/example.com/m/@v/v1.0.0.json"] + [
        "example.com/m@v1.%d.0/index.html" % i for i in range(40)]

    def publish(self, d, fail="", **env):
        bin_ = os.path.join(d, "bin")
        os.makedirs(bin_)
        with open(os.path.join(bin_, "aws"), "w") as f:
            f.write(FAKE_AWS)
        os.chmod(os.path.join(bin_, "aws"), 0o755)
        site = os.path.join(d, "site")
        make(site, self.FILES)
        log = os.path.join(d, "log")
        r = run(site, DRY_RUN="0", PATH=bin_ + ":" + os.environ.get("PATH", "/usr/bin:/bin"), AWS_LOG=log, FAIL_KEY=fail,
                R2_ACCESS_KEY_ID="k", R2_SECRET_ACCESS_KEY="s", R2_ENDPOINT="https://acct.r2.cloudflarestorage.com",
                PUBLISH_JOBS="8", **env)
        rows = []
        if os.path.exists(log):
            with open(log) as f:
                rows = [l.rstrip("\n").split("\t") for l in f]
        return r, rows

    def test_all_pages_then_the_last_two(self):
        with tempfile.TemporaryDirectory() as d:
            r, rows = self.publish(d)
            self.assertEqual(r.returncode, 0, r.stderr)
            keys = [k for k, _, _ in rows]
            self.assertEqual(sorted(keys), sorted(self.FILES))
            self.assertEqual(keys[-2:], ["index.html", "catalog.json"])
            h = {k: (t, c) for k, t, c in rows}
            self.assertEqual(h["example.com/m@v1.7.0/index.html"], ("text/html; charset=utf-8", "public, max-age=300"))
            self.assertEqual(h["_doc/example.com/m/@v/v1.0.0.json"][0], "application/json")
            self.assertIn("%d file(s) to xo-pkgsite" % len(self.FILES), r.stdout)

    def test_a_failed_page_stops_before_the_catalog(self):
        with tempfile.TemporaryDirectory() as d:
            r, rows = self.publish(d, fail="example.com/m@v1.3.0/index.html")
            self.assertNotEqual(r.returncode, 0)
            keys = [k for k, _, _ in rows]
            self.assertNotIn("catalog.json", keys)
            self.assertNotIn("index.html", keys)


class ChangedOnlyTest(unittest.TestCase):
    """Pages whose MD5 equals the bucket's ETag are not sent again; the
    last three files always are."""

    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.d = self.t.name
        self.p = ParallelPublishTest()

    def tearDown(self):
        self.t.cleanup()

    def listing(self, rows):
        path = os.path.join(self.d, "listing.json")
        with open(path, "w") as f:
            json.dump(rows, f)
        return path

    def test_unchanged_pages_skipped(self):
        x = hashlib.md5(b"x").hexdigest()
        rows = [["example.com/m@v1.%d.0/index.html" % i, '"%s"' % x] for i in range(30)]
        rows.append(["example.com/m@v1.30.0/index.html", '"%s"' % hashlib.md5(b"old").hexdigest()])
        rows.append(["example.com/m@v1.31.0/index.html", '"%s-2"' % x])  # multipart: sent again
        rows.append(["catalog.json", '"%s"' % x])
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=self.listing(rows))
        self.assertEqual(r.returncode, 0, r.stderr)
        keys = [k for k, _, _ in rows_]
        sent = sorted(k for k in keys if k.startswith("example.com/"))
        self.assertEqual(sent, sorted("example.com/m@v1.%d.0/index.html" % i for i in range(30, 40)))
        self.assertIn("_doc/example.com/m/@v/v1.0.0.json", keys)
        self.assertEqual(keys[-2:], ["index.html", "catalog.json"])
        self.assertIn("30 page(s) unchanged", r.stdout)

    def calls(self):
        p = os.path.join(self.d, "log.calls")
        if not os.path.exists(p):
            return []
        with open(p) as f:
            return [l for l in f.read().split("\n") if l]

    def test_few_pages_are_asked_by_head_not_listed(self):
        # task #2402: a build's few pages, not a listing of the whole bucket
        x = hashlib.md5(b"x").hexdigest()
        rows = [["example.com/m@v1.%d.0/index.html" % i, '"%s"' % x] for i in range(40)]
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=self.listing(rows))
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertNotIn("list", calls)
        pages = [f for f in ParallelPublishTest.FILES if f not in ("index.html", "catalog.json")]
        self.assertEqual(sorted(c[5:] for c in calls if c.startswith("head ")), sorted(pages))
        # the one page the bucket lacks (a 404) is sent
        self.assertEqual([k for k, _, _ in rows_], ["_doc/example.com/m/@v/v1.0.0.json", "index.html", "catalog.json"])
        self.assertIn("40 page(s) unchanged", r.stdout)

    def test_many_pages_are_listed(self):
        x = hashlib.md5(b"x").hexdigest()
        rows = [["example.com/m@v1.%d.0/index.html" % i, '"%s"' % x] for i in range(40)]
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=self.listing(rows), PUBLISH_HEAD_MAX="40")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertIn("list", calls)
        self.assertFalse(any(c.startswith("head ") for c in calls))
        self.assertEqual([k for k, _, _ in rows_], ["_doc/example.com/m/@v/v1.0.0.json", "index.html", "catalog.json"])

    def test_a_failed_head_stops_before_any_upload(self):
        # a 403 is not "the bucket lacks it": nothing is sent
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=self.listing([]), FAKE_HEAD_FAIL="example.com/m@v1.5.0/index.html")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("(403)", r.stderr)
        self.assertEqual(rows_, [])

    def test_publish_all_skips_the_listing(self):
        x = hashlib.md5(b"x").hexdigest()
        rows = [["example.com/m@v1.%d.0/index.html" % i, '"%s"' % x] for i in range(40)]
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=self.listing(rows), PUBLISH_ALL="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(rows_), len(ParallelPublishTest.FILES))
        self.assertEqual(self.calls(), [])

    def test_nothing_changed(self):
        x = hashlib.md5(b"x").hexdigest()
        rows = [[k, '"%s"' % x] for k in ParallelPublishTest.FILES]
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=self.listing(rows))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([k for k, _, _ in rows_], ["index.html", "catalog.json"])

    def test_a_bad_listing_stops_before_any_upload(self):
        path = os.path.join(self.d, "listing.json")
        with open(path, "w") as f:
            f.write("not json")
        r, rows_ = self.p.publish(self.d, FAKE_LISTING=path, PUBLISH_HEAD_MAX="0")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(rows_, [])

    def test_dry_run_with_a_listing(self):
        site = os.path.join(self.d, "site")
        make(site, ["catalog.json", "a.example/m@v1.0.0/index.html", "a.example/m@v1.1.0/index.html"])
        x = hashlib.md5(b"x").hexdigest()
        r = run(site, PUBLISH_LISTING=self.listing([["a.example/m@v1.0.0/index.html", '"%s"' % x]]))
        self.assertEqual(r.returncode, 0, r.stderr)
        keys = [l.split("\t")[0][4:] for l in r.stdout.splitlines() if l.startswith("put ")]
        self.assertEqual(keys, ["a.example/m@v1.1.0/index.html", "catalog.json"])


if __name__ == "__main__":
    unittest.main()
