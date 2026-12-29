"""Private loopback peer drops live TCP connections. No Google credentials or external calls."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib, tempfile, threading, requests, unittest, os, socket
from unittest.mock import Mock
from transfer import download, sha
from artifacts import transfer
from resident import Resident

MiB = 1024**2


class Case(unittest.TestCase):
    def test_cache(self):
        r = Resident()
        src = "result=dict(key=get_model('k',lambda:job_id))"
        self.assertEqual(r.run(src, "A", {}, "first")["key"], "first")
        self.assertTrue(r.run(src, "A", {}, "second")["model_cache"]["hit"])
        self.assertEqual(r.run(src, "B", {}, "third")["key"], "third")

    def test_network(self):
        n = int(os.getenv("TEST_MIB", "64")) * MiB
        block = bytes(range(256)) * 4096
        expected = hashlib.sha256()
        for _ in range(n // MiB):
            expected.update(block)
        sent = {}
        received = hashlib.sha256()
        offset = 0
        cuts = []

        class Peer(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                start, end = map(int, self.headers["Range"][6:].split("-"))
                sent[start] = sent.get(start, 0) + 1
                self.send_response(206)
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                for i in range(start, end, MiB):
                    self.wfile.write(block)
                    if start == 8 * MiB and sent[start] == 1:
                        cuts.append("get")
                        self.connection.shutdown(socket.SHUT_RDWR)
                        return

            def do_PUT(self):
                nonlocal offset
                header = self.headers["Content-Range"]
                if not header.startswith("bytes */"):
                    if int(header[6:].split("-")[0]) != offset:
                        self.send_error(409)
                        return
                    count = int(self.headers["Content-Length"])
                    if offset == 16 * MiB and "put" not in cuts:
                        received.update(self.rfile.read(MiB))
                        offset += MiB
                        cuts.append("put")
                        self.connection.shutdown(socket.SHUT_RDWR)
                        return
                    received.update(self.rfile.read(count))
                    offset += count
                self.send_response(200 if offset == n else 308)
                if offset:
                    self.send_header("Range", f"bytes=0-{offset - 1}")
                self.end_headers()
                if offset == n:
                    self.wfile.write(b'{"id":"verified"}')

        with (
            ThreadingHTTPServer(("127.0.0.1", 0), Peer) as peer,
            tempfile.TemporaryDirectory() as d,
        ):
            threading.Thread(target=peer.serve_forever, daemon=True).start()
            self.addCleanup(peer.shutdown)
            addr = "http://127.0.0.1:" + str(peer.server_port)
            http = requests.Session()
            http.trust_env = False

            def part(path, start, end, **kw):
                with (
                    http.get(
                        addr,
                        headers={"Range": f"bytes={start}-{end}"},
                        stream=True,
                        timeout=10,
                    ) as r,
                    open(path, "wb") as f,
                ):
                    for b in r.iter_content(256 * 1024):
                        f.write(b)

            stub = Mock()
            stub.blob.return_value = Mock(
                size=n, generation=8, download_to_filename=part
            )
            asset = {
                "object": "gcompute/inputs/file",
                "size": n,
                "sha256": expected.hexdigest(),
            }
            p = download(stub, asset, d, streams=1, block=8 * MiB)
            self.assertEqual(sha(p), expected.hexdigest())
            self.assertEqual(sent[8 * MiB], 2)
            self.assertEqual(sent[0], 1)

            class Link:
                def put(self, url, **kw):
                    return http.put(addr, **kw)

            with p.open("rb") as f:
                self.assertEqual(
                    transfer(Link(), f, "https://www.googleapis.com/upload", n),
                    "verified",
                )
            self.assertEqual(received.hexdigest(), expected.hexdigest())
            self.assertEqual(offset, n)
            self.assertEqual(cuts, ["get", "put"])
            print("TCP recovery OK", n, received.hexdigest())
