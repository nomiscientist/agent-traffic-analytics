"""The API's answers gzipped for the dashboard's own requests: agentcake/compression.py, on the local listener of a real
`agentcake serve` and on the dashboard listener.

    python3 -I -m unittest discover -s tests -p test_compression.py -v      (from the AgentCake folder)

A JSON answer to /api goes gzipped (Content-Encoding: gzip) at zlib's default level, as Django's GZipMiddleware
compresses, to a request the page's own origin sent (Sec-Fetch-Site: same-origin) whose Accept-Encoding allows gzip
(script_response.accepts_gzip), when gzip makes it shorter even with the most padding; its gzip header then carries a
file name of a random length under 100 bytes, as Django's compress_string pads it against BREACH. Any other request
gets it as it is: another site's, the website's own pages', a browser's that sends no Sec-Fetch-Site, a command's.
Either way it carries Vary: Accept-Encoding, Sec-Fetch-Site, added to a Vary the answer has. Any other answer goes as
it is, without that Vary: one that is not JSON, one already coded, one to a path outside /api (collect, the
middleware's /edge), and every answer of the public listener, whose path_prefix may itself begin with /api. The
compiled pages' files come from the gzipped copies a release's build writes (tests/test_assets.py); on the dashboard
listener they keep its security headers and their cache time, and the API's answers no-store.
"""
import gzip
import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlsplit

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from agentcake import compression, datafiles, dashboard_server, server  # noqa: E402  (needs the path above)
from agentcake.responses import HTML, JS, JSON, Response  # noqa: E402
from cake_server import START_TIMEOUT_S, CakeServer  # noqa: E402
from dashboard_harness import ADDRESS, HOST, Running  # noqa: E402

ACCEPTS = {"Accept-Encoding": "gzip, deflate, br, zstd"}  # what Chrome sends
OWN = {**ACCEPTS, "Sec-Fetch-Site": "same-origin"}  # and with the page's own fetch
VARY = "Accept-Encoding, Sec-Fetch-Site"
BIG = json.dumps({"rows": [{"path": f"/page/{n}", "visits": n} for n in range(200)]})
SMALL = json.dumps({"ok": True, "rows": ["a"] * 12})  # gzip shortens it, but by less than the padding may add


def answer(body, ctype=JSON, headers=None):
    return Response(200, body, ctype, dict(headers or {}))


def unpadded(body):
    """(the file name's bytes, the gzip member without it): the name compressed() pads the header with."""
    end = body.index(b"\0", 10)
    return body[10:end], body[:3] + bytes([body[3] & ~gzip.FNAME]) + body[4:10] + body[end + 1:]


class Compressed(unittest.TestCase):
    def test_a_big_json_answer_to_the_api_goes_gzipped_to_the_pages_own_fetch(self):
        out = compression.compressed(answer(BIG), OWN, True)
        self.assertEqual(gzip.decompress(out.body), BIG.encode())
        self.assertEqual((out.status, out.ctype), (200, JSON))
        self.assertEqual(out.headers, {"Content-Encoding": "gzip", "Vary": VARY})
        self.assertTrue(out.body[3] & gzip.FNAME)
        name, member = unpadded(out.body)
        self.assertEqual((member, name.strip(b"a")), (gzip.compress(BIG.encode(), 6, mtime=0), b""))

    def test_the_padding_is_a_random_length_under_100_bytes(self):
        with mock.patch.object(compression.secrets, "randbelow", side_effect=[0, 99]) as drawn:
            shortest, longest = (compression.compressed(answer(BIG), OWN, True).body for _ in range(2))
        self.assertEqual([call.args for call in drawn.call_args_list], [(100,), (100,)])
        self.assertEqual((len(unpadded(shortest)[0]), len(unpadded(longest)[0])), (0, 99))
        self.assertEqual(gzip.decompress(shortest), gzip.decompress(longest))

    def test_any_other_request_gets_it_as_it_is_with_vary(self):
        for headers in ({}, {"Accept-Encoding": "identity", "Sec-Fetch-Site": "same-origin"},
                        {"Accept-Encoding": "gzip;q=0", "Sec-Fetch-Site": "same-origin"}, ACCEPTS,
                        {**ACCEPTS, "Sec-Fetch-Site": "same-site"}, {**ACCEPTS, "Sec-Fetch-Site": "cross-site"},
                        {**ACCEPTS, "Sec-Fetch-Site": "none"}):
            with self.subTest(headers=headers):
                out = compression.compressed(answer(BIG), headers, True)
                self.assertEqual((out.body, out.headers), (BIG.encode(), {"Vary": VARY}))

    def test_a_vary_the_answer_has_is_kept(self):
        for had, vary in (("Origin", "Origin, " + VARY), ("accept-encoding", "accept-encoding, Sec-Fetch-Site"),
                          ("Sec-Fetch-Site, Accept-Encoding", "Sec-Fetch-Site, Accept-Encoding")):
            with self.subTest(vary=had):
                out = compression.compressed(answer(BIG, headers={"Vary": had}), OWN, True)
                self.assertEqual(out.headers["Vary"], vary)

    def test_an_answer_the_padding_could_make_longer_goes_as_it_is_with_vary(self):
        self.assertLess(len(gzip.compress(SMALL.encode(), 6, mtime=0)), len(SMALL))
        self.assertGreaterEqual(len(gzip.compress(SMALL.encode(), 6, mtime=0)) + 100, len(SMALL))
        out = compression.compressed(answer(SMALL), OWN, True)
        self.assertEqual((out.body, out.headers), (SMALL.encode(), {"Vary": VARY}))

    def test_what_is_not_a_json_answer_to_the_api_goes_as_it_is(self):
        coded = answer(gzip.compress(BIG.encode()), JSON, {"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        for out, api in ((answer(BIG), False), (answer(BIG * 2, HTML), True), (answer(BIG, "text/plain"), True),
                         (answer(BIG, JS), True), (coded, True)):
            with self.subTest(ctype=out.ctype, api=api, coded="Content-Encoding" in out.headers):
                self.assertIs(compression.compressed(out, OWN, api), out)

    def test_a_str_body_is_compressed_as_utf_8(self):
        text = json.dumps({"rows": ["café — 日本"] * 100}, ensure_ascii=False)
        out = compression.compressed(answer(text), OWN, True)
        self.assertEqual(gzip.decompress(out.body).decode("utf-8"), text)

    def test_a_json_type_with_parameters_is_json(self):
        out = compression.compressed(answer(BIG, JSON + "; charset=utf-8"), OWN, True)
        self.assertEqual(out.headers["Content-Encoding"], "gzip")


class ByListener(unittest.TestCase):
    """The listener that answers decides with the path: the public listener serves no API, though its paths begin
    with path_prefix, which may itself be /api (config allows it)."""

    def sent(self, handler_class, path):
        handler = object.__new__(handler_class)
        handler.path, handler.headers = path, OWN
        with mock.patch.object(handler_class, "out") as out:
            handler.send(answer(BIG))
        status, body, ctype, headers, cors = out.call_args.args
        return body, headers

    def test_the_local_and_dashboard_listeners_gzip_their_api(self):
        for handler_class in (server.LocalHandler, dashboard_server.DashboardHandler):
            with self.subTest(listener=handler_class.__name__):
                body, headers = self.sent(handler_class, "/api/settings")
                self.assertEqual((headers["Content-Encoding"], gzip.decompress(body)), ("gzip", BIG.encode()))

    def test_the_public_listener_under_an_api_prefix_gzips_nothing(self):
        for path in ("/api/collect", "/api/edge", "/api/healthz"):
            with self.subTest(path=path):
                self.assertEqual(self.sent(server.PublicHandler, path), (BIG, {}))


def send(url, headers=None):
    parts = urlsplit(url)
    connection = http.client.HTTPConnection(parts.hostname, parts.port, timeout=START_TIMEOUT_S)
    try:
        connection.putrequest("GET", parts.path + ("?" + parts.query if parts.query else ""), skip_accept_encoding=True)
        for name, value in (headers or {}).items():
            connection.putheader(name, value)
        connection.endheaders()
        response = connection.getresponse()
        return response.status, {name.lower(): value for name, value in response.getheaders()}, response.read()
    finally:
        connection.close()


class LocalListener(unittest.TestCase):
    """The API as the local pages read it from a real `agentcake serve`."""

    @classmethod
    def setUpClass(cls):
        cls.server = CakeServer(trust_lb=False)

    @classmethod
    def tearDownClass(cls):
        cls.server.remove()

    def test_the_apis_answers_go_gzipped_to_the_pages_own_fetch(self):
        for path in ("/api/settings", "/api/overview?range=7d", "/api/health"):
            with self.subTest(path=path):
                status, headers, body = send(self.server.local + path, OWN)
                self.assertEqual((status, headers["content-encoding"], headers["vary"]), (200, "gzip", VARY))
                self.assertEqual(int(headers["content-length"]), len(body))
                for plain in (send(self.server.local + path), send(self.server.local + path, ACCEPTS)):
                    self.assertEqual(headers["content-type"], plain[1]["content-type"])
                    self.assertEqual(set(json.loads(gzip.decompress(body))), set(json.loads(plain[2])))
                    self.assertNotIn("content-encoding", plain[1])
                    self.assertEqual(plain[1]["vary"], VARY)


class DashboardListener(unittest.TestCase):
    """The dashboard at a web address: what Caddy passes on to the browser."""

    def setUp(self):
        pages = tempfile.mkdtemp(prefix="agentcake-pages-")
        self.addCleanup(shutil.rmtree, pages, True)
        os.makedirs(os.path.join(pages, "assets"))
        self.script = ("function app() { return 'the dashboard'; }\n" * 200).encode()
        self.index = b"<!doctype html><title>pages</title>" + b"<!-- the dashboard's page -->" * 40
        self.icon = b"\x00\x00\x01\x00" + b"\x00" * 1000
        for name, body in (("index.html", self.index), ("assets/app-1a2b.js", self.script), ("favicon.ico", self.icon)):
            for path, data in ((name, body), (name + ".gz", gzip.compress(body, mtime=0))):
                with open(os.path.join(pages, path), "wb") as f:
                    f.write(data)
        self.running = Running(self, pages=pages)
        self.login = self.running.cookie(self.running.log_in())

    def request(self, method, path, headers):
        request = f"{method} {path} HTTP/1.1\r\nHost: {HOST}\r\nX-Cake-Client-IP: {ADDRESS}\r\n"
        request += "".join(f"{name}: {value}\r\n" for name, value in headers.items())
        return (request + "Connection: close\r\n\r\n").encode()

    def get(self, path, headers):
        return self.running.raw(self.request("GET", path, headers))

    def head(self, path, headers):
        """(status, headers) of a HEAD: read as one, since a Content-Length there announces no body."""
        with socket.create_connection(("127.0.0.1", self.running.port), timeout=START_TIMEOUT_S) as connection:
            connection.sendall(self.request("HEAD", path, headers))
            response = http.client.HTTPResponse(connection, method="HEAD")
            response.begin()
            return response.status, response.headers

    def assert_once_and_framed(self, answer):
        for name in ("Vary", "Content-Encoding", "Content-Length"):
            self.assertLessEqual(len(answer.headers.get_all(name) or []), 1, name)
        self.assertEqual(int(answer.headers["Content-Length"]), len(answer.body))

    def test_an_api_answer_goes_gzipped_to_the_pages_own_fetch_with_the_security_headers_and_no_store(self):
        answer = self.get("/api/settings", {**OWN, **self.login})
        self.assertEqual(answer.status, 200, answer.body)
        self.assertEqual((answer.headers["Content-Encoding"], answer.headers["Vary"]), ("gzip", VARY))
        self.assertIn("database", json.loads(gzip.decompress(answer.body)))
        self.assert_once_and_framed(answer)
        self.assertEqual(answer.headers["Cache-Control"], datafiles.load("data/login.json")["cache_control"])
        for name, value in datafiles.load("data/login.json")["headers"].items():
            self.assertEqual(answer.headers[name], value, name)

    def test_with_the_login_a_request_the_page_did_not_send_gets_no_gzip(self):
        """A browser that sends no Sec-Fetch-Site gets the answer as it is; one that says the website's own pages or
        another site sent it is refused before its login, and the refusal is not gzipped either."""
        for site, status in ((None, 200), ("same-site", 403), ("cross-site", 403)):
            with self.subTest(site=site):
                headers = {**ACCEPTS, **self.login, **({"Sec-Fetch-Site": site} if site else {})}
                answer = self.get("/api/settings", headers)
                self.assertEqual(answer.status, status)
                self.assertNotIn("Content-Encoding", answer.headers)
                self.assertEqual(answer.headers["Vary"], VARY)
                self.assertIn("database" if status == 200 else "error", json.loads(answer.body))
                self.assert_once_and_framed(answer)

    def test_a_page_file_goes_as_its_copy_with_its_cache_time_and_the_security_headers(self):
        answer = self.get("/assets/app-1a2b.js", ACCEPTS)
        self.assertEqual((answer.status, gzip.decompress(answer.body)), (200, self.script))
        self.assertEqual((answer.headers["Content-Encoding"], answer.headers["Vary"]), ("gzip", "Accept-Encoding"))
        self.assert_once_and_framed(answer)
        self.assertIn("immutable", answer.headers["Cache-Control"])
        for name, value in datafiles.load("data/login.json")["headers"].items():
            self.assertEqual(answer.headers[name], value, name)

    def test_the_index_and_the_favicon_go_as_their_copies(self):
        """The dashboard's links into it are hash routes (#/sessions): / and /index.html are its one page."""
        for path, body in (("/", self.index), ("/index.html", self.index), ("/favicon.ico", self.icon)):
            with self.subTest(path=path):
                answer = self.get(path, ACCEPTS)
                self.assertEqual((answer.status, answer.headers["Content-Encoding"]), (200, "gzip"))
                self.assertEqual(gzip.decompress(answer.body), body)
                self.assert_once_and_framed(answer)

    def test_head_is_answered_as_before_without_a_coding(self):
        for path in ("/api/settings", "/assets/app-1a2b.js"):
            with self.subTest(path=path):
                status, headers = self.head(path, {**OWN, **self.login})
                self.assertEqual(status, 501)
                self.assertNotIn("Content-Encoding", headers)


if __name__ == "__main__":
    unittest.main()
