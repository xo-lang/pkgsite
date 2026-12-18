"""The search Worker is redeployed only when it would change (task #2458):
builder/searchpack.py deploy_id names the Worker by its inputs (the xo
release, search.bin and the Worker's files), worker/live.mjs answers that
ID in x-search-pack, and deploy_plan deploys only when the live Worker
answers another ID, none, or nothing. No network: a local HTTP server
plays the live Worker, and node runs live.mjs over a fake worker.mjs."""

import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

from builder import searchpack

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def worker_dir(d):
    w = os.path.join(d, "worker")
    os.makedirs(w)
    for name in searchpack.WORKER_FILES:
        src = os.path.join(ROOT, "worker", name)
        if name == "search.bin" or not os.path.exists(src):
            with open(os.path.join(w, name), "wb") as f:
                f.write(b"pack " + name.encode())
        else:
            shutil.copy(src, os.path.join(w, name))
    return w


class Live:
    """A local server answering every GET with x-search-pack: header
    (none when header is None)."""

    def __init__(self, header):
        hdr = header

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                if hdr is not None:
                    self.send_header("x-search-pack", hdr)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"rows": []}')

            def log_message(self, *a):
                pass

        self.srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d/api/search?q=xml" % self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


class DeployIdTest(unittest.TestCase):
    def test_id_names_the_inputs(self):
        with tempfile.TemporaryDirectory() as d:
            w = worker_dir(d)
            a = searchpack.deploy_id("v0.64.1", w)
            self.assertRegex(a, r"^[0-9a-f]{32}$")
            self.assertEqual(searchpack.deploy_id("v0.64.1", w), a, "not stable")
            self.assertNotEqual(searchpack.deploy_id("v0.65.0", w), a, "the xo release is not in it")
            for name in ("search.bin", "live.mjs", "main.xo"):
                p = os.path.join(w, name)
                with open(p, "rb") as f:
                    keep = f.read()
                with open(p, "ab") as f:
                    f.write(b" ")
                self.assertNotEqual(searchpack.deploy_id("v0.64.1", w), a, name + " is not in it")
                with open(p, "wb") as f:
                    f.write(keep)
            # pack-id.mjs itself is not an input
            with open(os.path.join(w, "pack-id.mjs"), "w") as f:
                f.write("x")
            self.assertEqual(searchpack.deploy_id("v0.64.1", w), a)


class DeployPlanTest(unittest.TestCase):
    def plan(self, header, down=False):
        with tempfile.TemporaryDirectory() as d:
            w = worker_dir(d)
            want = searchpack.deploy_id("v0.64.1", w)
            live = Live(want if header == "same" else header)
            url = live.url
            if down:
                live.close()
            try:
                got, have, go = searchpack.deploy_plan("v0.64.1", w, url)
            finally:
                if not down:
                    live.close()
            with open(os.path.join(w, "pack-id.mjs")) as f:
                text = f.read()
        self.assertEqual(got, want)
        self.assertIn('export default "%s";' % want, text)
        return have, go

    def test_unchanged_is_not_deployed(self):
        have, go = self.plan("same")
        self.assertFalse(go)

    def test_changed_is_deployed(self):
        have, go = self.plan("0" * 32)
        self.assertEqual(have, "0" * 32)
        self.assertTrue(go)

    def test_an_older_worker_without_the_header_is_replaced(self):
        have, go = self.plan(None)
        self.assertEqual(have, "")
        self.assertTrue(go)

    def test_no_answer_deploys(self):
        have, go = self.plan("same", down=True)
        self.assertEqual(have, "")
        self.assertTrue(go)

    def test_cli_prints_outputs(self):
        with tempfile.TemporaryDirectory() as d:
            w = worker_dir(d)
            live = Live(searchpack.deploy_id("v0.64.1", w))
            try:
                r = subprocess.run(["python3", "-E", "-s", "-m", "builder.searchpack", "--deploy-plan", "v0.64.1", w, live.url],
                                   cwd=ROOT, capture_output=True, text=True, timeout=60)
            finally:
                live.close()
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[1], "deploy=0")
        self.assertRegex(lines[0], r"^id=[0-9a-f]{32}$")


@unittest.skipUnless(shutil.which("node"), "needs node")
class LiveMjsTest(unittest.TestCase):
    def test_header_and_path(self):
        # live.mjs maps /api/search to worker.mjs's /search and answers the
        # deploy ID in x-search-pack
        with tempfile.TemporaryDirectory() as d:
            shutil.copy(os.path.join(ROOT, "worker", "live.mjs"), d)
            with open(os.path.join(d, "worker.mjs"), "w") as f:
                f.write('export default { async fetch(req) { return new Response(JSON.stringify({path: new URL(req.url).pathname}), '
                        '{headers: {"content-type": "application/json"}}); } };\n')
            with open(os.path.join(d, "pack-id.mjs"), "w") as f:
                f.write('export default "0123456789abcdef0123456789abcdef";\n')
            with open(os.path.join(d, "run.mjs"), "w") as f:
                f.write('import live from "./live.mjs";\n'
                        'const r = await live.fetch(new Request("https://pkg.xolang.org/api/search?q=xml"), {}, {});\n'
                        'console.log(JSON.stringify({id: r.headers.get("x-search-pack"), type: r.headers.get("content-type"), body: await r.json()}));\n')
            r = subprocess.run(["node", os.path.join(d, "run.mjs")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["id"], "0123456789abcdef0123456789abcdef")
        self.assertEqual(out["body"]["path"], "/search")
        self.assertEqual(out["type"], "application/json")


if __name__ == "__main__":
    unittest.main()
