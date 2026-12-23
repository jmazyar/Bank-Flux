"""The polite fetcher against a throwaway local server."""

import gzip
import threading
import unittest
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from bankflux.http import Blocked, Fetcher, FetchError, Gone, inflate

ROBOTS = b"User-agent: *\nDisallow: /private\n"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", headers=()):
        self.send_response(code)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path
        if path == "/robots.txt":
            self.reply(200, ROBOTS)
        elif path == "/page":
            self.reply(200, "Preis 9,99 €".encode("cp1252"), [("Content-Type", "text/html; charset=iso-8859-1")])
        elif path == "/gzip":
            self.reply(200, gzip.compress(b'{"ok": true}'), [("Content-Encoding", "gzip")])
        elif path == "/raw-deflate":
            packer = zlib.compressobj(wbits=-15)
            self.reply(200, packer.compress(b"raw") + packer.flush(), [("Content-Encoding", "deflate")])
        elif path == "/to-private":
            self.reply(302, headers=[("Location", "/private/x")])
        elif path == "/to-page":
            self.reply(301, headers=[("Location", "/page")])
        elif path == "/gone":
            self.reply(404)
        elif path == "/forbidden":
            self.reply(403)
        elif path == "/challenge":
            self.reply(503, b"<title>Just a moment...</title>")
        elif path == "/slow-down":
            self.reply(429, headers=[("Retry-After", "3600")])
        else:
            self.reply(500)


class FetcherTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.fetch = Fetcher(delay=0)

    def test_decodes_latin1_as_cp1252(self):
        self.assertEqual(self.fetch.text(self.base + "/page"), "Preis 9,99 €")

    def test_gzip_and_raw_deflate(self):
        self.assertEqual(self.fetch.json(self.base + "/gzip"), {"ok": True})
        self.assertEqual(self.fetch.get(self.base + "/raw-deflate"), b"raw")

    def test_robots_applies_to_urls_and_redirects(self):
        with self.assertRaises(Blocked):
            self.fetch.get(self.base + "/private/a")
        with self.assertRaises(Blocked):
            self.fetch.get(self.base + "/to-private")
        self.assertIn("9,99", self.fetch.text(self.base + "/to-page"))

    def test_status_codes(self):
        with self.assertRaises(Gone):
            self.fetch.get(self.base + "/gone")
        with self.assertRaises(Blocked):
            self.fetch.get(self.base + "/forbidden")
        with self.assertRaises(Blocked):
            self.fetch.get(self.base + "/challenge")
        with self.assertRaises(Blocked):  # a long Retry-After is not waited out
            self.fetch.get(self.base + "/slow-down")

    def test_unreadable_robots_means_stay_out(self):
        fetch = Fetcher(delay=0, timeout=2)
        self.assertFalse(fetch.allowed("http://127.0.0.1:9/anything"))

    def test_inflate_rejects_garbage(self):
        with self.assertRaises(FetchError):
            inflate(b"not compressed", "gzip", "x")


if __name__ == "__main__":
    unittest.main()
