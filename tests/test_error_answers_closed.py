"""An error answer is closed where AgentCake's code catches it, never left to the garbage collector. urllib raises an
answer with an error status (and, where no redirect is followed, a redirect) as an HTTPError, which holds the answer
open, and Python 3.14 and later warn (ResourceWarning) for each one the garbage collector closes. Each request here
goes to a local server that answers it with the status (never through a proxy: no_proxy is *), in a block that fails
the test with each HTTPError made in it that is still open as it ends (on every Python), and with any warning or
unraisable exception (a warning raised as an error where the garbage collector closes the answer) until the garbage
collector has run after it.

The places: daemon.running() (whether a cake answers on the port), the log importer's upload (logs.Sender.post),
ping.http_get() and ping.ping(); downloads.urlopen(), which closes one as it raises it, for the updates of the lists
and of the city database (detect/lists_build.py, geoip_build.py) and the release tools that read with it
(tools/build_zoneinfo.py, tools/releasing/base_image.py and image_sources.py); and the blocker checks' fetch(), the
live one's health poll and its test site, which passes AgentCake's answers on (tools/blockers/check.py, live.py).
daemon.ask() and register.send() closed their error answers before (local_answers.said() reads the words inside
`with`; register.py closes the error it catches): their tests are regression guards, which passed before the others
were fixed.

    python3 -I -m unittest discover -s tests -p test_error_answers_closed.py -v      (from the AgentCake folder)
"""
import contextlib
import gc
import http.client
import io
import os
import sys
import threading
import types
import unittest
import urllib.error
import warnings
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import cake_home  # noqa: E402
from agentcake import daemon, downloads, geoip_build, logs, ping, register  # noqa: E402
from agentcake.config import LOCAL_HOST, load_cfg  # noqa: E402
from agentcake.detect import lists_build  # noqa: E402
from agentcake.site_setup import COLLECT_PATH, SCRIPT_PATH  # noqa: E402
from tools import build_zoneinfo  # noqa: E402
from tools.blockers import check, live, targets  # noqa: E402
from tools.releasing import base_image, image_sources  # noqa: E402
from tools.releasing.settings import ReleaseError  # noqa: E402

WAIT_S = 30
POLLS = 3  # the live check's health polls before it gives up
ERROR_BODY = b'{"error": "refused"}'
FETCH = {"user_agent": "agentcake-test", "timeout_s": WAIT_S, "max_bytes": 1000, "chunk_bytes": 100, "retries": 1}


@contextlib.contextmanager
def nothing_left_open(test):
    """Fails test with each HTTPError made while the block runs that is still open as it ends, and with each warning
    and each unraisable exception while it runs and as the garbage collector runs after it. The garbage collector runs
    first too, so that what an earlier test left is not counted here."""
    gc.collect()
    made, init = [], urllib.error.HTTPError.__init__

    def noted(error, *args, **kwargs):
        init(error, *args, **kwargs)
        made.append(error)

    seen, hook = [], sys.unraisablehook
    sys.unraisablehook = lambda unraisable: seen.append(f"{unraisable.exc_type.__name__}: {unraisable.exc_value}")
    try:
        with mock.patch.object(urllib.error.HTTPError, "__init__", noted), \
                warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            yield
            seen += [f"left open: {error!r}" for error in made if not error.closed]
            made.clear()
            gc.collect()
        seen += [f"{warning.category.__name__}: {warning.message}" for warning in caught]
    finally:
        sys.unraisablehook = hook
    test.assertEqual(seen, [])


class Server(ThreadingHTTPServer):
    """A ThreadingHTTPServer whose server_close() waits for the thread of each request (its own are daemon threads)."""
    daemon_threads = False


class Answer(BaseHTTPRequestHandler):
    """The status set for the path (200 otherwise), with ERROR_BODY for an error and a Location for a redirect."""

    def answer(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.asked.append(self.path)
        status = self.server.statuses.get(self.path.split("?")[0], HTTPStatus.OK)
        body = b"" if 300 <= status < 400 else ERROR_BODY if status >= 400 else b'{"ok": true}'
        self.send_response(status)
        if 300 <= status < 400:
            self.send_header("Location", f"http://{LOCAL_HOST}:{self.server.server_address[1]}/elsewhere")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = answer

    def log_message(self, *args):
        pass


def serve(test, handler):
    """A local server with handler on a free port, shut down as test's cleanups run."""
    server = Server((LOCAL_HOST, 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    test.addCleanup(thread.join, WAIT_S)
    test.addCleanup(server.server_close)  # waits for the threads of its requests
    test.addCleanup(server.shutdown)
    return server


class ErrorAnswersAreClosed(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.dict(os.environ, {"no_proxy": "*"}))  # urllib reads it at each request
        self.server = serve(self, Answer)
        self.server.statuses, self.server.asked = {}, []
        self.port = self.server.server_address[1]
        self.base = f"http://{LOCAL_HOST}:{self.port}"
        self.c = dict(load_cfg(), port=self.port)

    def answers(self, path, status):
        self.server.statuses[path] = status
        return self.base + path

    def test_the_health_check_closes_an_error_answer_or_a_redirect(self):
        for status in (HTTPStatus.FOUND, HTTPStatus.NOT_FOUND, HTTPStatus.INTERNAL_SERVER_ERROR):
            self.answers("/api/health", status)
            with self.subTest(status=status), nothing_left_open(self):
                self.assertIsNone(daemon.running(self.c))

    def test_a_request_to_the_running_cake_closes_an_error_answer_or_a_redirect(self):
        """A regression guard: ask() closed them before (local_answers.said())."""
        for status in (HTTPStatus.FOUND, HTTPStatus.NOT_FOUND, HTTPStatus.CONFLICT):
            self.answers("/api/stop", status)
            with self.subTest(status=status), nothing_left_open(self):
                with self.assertRaises(daemon.ErrorAnswer):
                    daemon.ask(self.base, "/api/stop", {}, WAIT_S)

    def test_a_registration_closes_an_error_answer_or_a_redirect(self):
        """A regression guard: register.send() closed them before."""
        for status in (HTTPStatus.FOUND, HTTPStatus.INTERNAL_SERVER_ERROR):
            url = self.answers("/register", status)
            with self.subTest(status=status), nothing_left_open(self):
                with self.assertRaises(register.NotSent) as raised:
                    register.send("{}", url, WAIT_S)
                self.assertEqual(raised.exception.entry, "register_refused")
                del raised
        self.assertEqual(self.server.asked, ["/register"] * 2)

    def test_the_log_importer_closes_an_error_answer_to_its_upload(self):
        for status in (HTTPStatus.FORBIDDEN, HTTPStatus.INTERNAL_SERVER_ERROR):
            url = self.answers("/edge", status)
            with self.subTest(status=status), nothing_left_open(self):
                with self.assertRaises(logs.ImportStopped):
                    logs.Sender(url, b"test secret", self.c).post(b"{}")

    def test_pings_requests_close_an_error_answer(self):
        for status in (HTTPStatus.NOT_FOUND, HTTPStatus.INTERNAL_SERVER_ERROR):
            url = self.answers("/missing", status)
            with self.subTest(status=status), nothing_left_open(self):
                self.assertEqual(ping.http_get(url, WAIT_S), (None, f"HTTP Error {status.value}: {status.phrase}"))
        for script, upload, exit_code in ((HTTPStatus.OK, HTTPStatus.INTERNAL_SERVER_ERROR, 1),
                                           (HTTPStatus.NOT_FOUND, HTTPStatus.NO_CONTENT, 0)):
            self.answers(SCRIPT_PATH, script)
            self.answers(COLLECT_PATH, upload)
            with self.subTest(script=script, upload=upload), nothing_left_open(self), \
                    mock.patch.object(ping, "ensure_cfg", return_value=self.c), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ping.ping(), exit_code)

    def test_a_download_raises_an_error_answer_closed_with_its_status(self):
        url = self.answers("/list.txt", HTTPStatus.NOT_FOUND)
        with nothing_left_open(self):
            with self.assertRaises(urllib.error.HTTPError) as raised:
                downloads.urlopen(url, WAIT_S)
            self.assertEqual((raised.exception.code, raised.exception.reason), (404, "Not Found"))
            self.assertTrue(raised.exception.closed)
            del raised

    def test_the_updates_of_the_lists_and_the_city_database_close_the_error_answers_of_each_attempt(self):
        path = os.path.join(cake_home.scratch(self.addCleanup), "city.mmdb")
        url = self.answers("/source", HTTPStatus.SERVICE_UNAVAILABLE)
        with nothing_left_open(self):
            with self.assertRaises(lists_build.BuildError):
                lists_build.http_fetch(FETCH)(url)
            with self.assertRaises(geoip_build.BuildError):
                geoip_build.http_fetch(FETCH)(url, path)
            url = self.answers("/next-month", geoip_build.SOURCE["not_published_status"])
            self.assertIs(geoip_build.http_fetch(FETCH)(url, path), False)
        self.assertFalse(os.path.exists(path))

    def test_the_release_tools_that_read_with_downloads_raise_their_errors_with_the_answer_closed(self):
        url = self.answers("/file", HTTPStatus.NOT_FOUND)
        for name, read, error in (
                ("build_zoneinfo", lambda: build_zoneinfo.fetch_url(url), build_zoneinfo.RefreshError),
                ("base_image", lambda: base_image._get(url, {}, WAIT_S), ReleaseError),
                ("image_sources", lambda: image_sources._get(url, WAIT_S), ReleaseError)):
            with self.subTest(name), nothing_left_open(self):
                with self.assertRaises(error):
                    read()

    def test_the_blocker_check_raises_an_error_answer_closed(self):
        url = self.answers("/list.txt", HTTPStatus.NOT_FOUND)
        with nothing_left_open(self):
            with self.assertRaises(urllib.error.HTTPError) as raised:
                check.fetch(url)
            self.assertTrue(raised.exception.closed)
            del raised

    def test_the_live_blocker_checks_health_poll_closes_the_error_answers_until_it_gives_up(self):
        url = self.answers(live.HEALTH, HTTPStatus.SERVICE_UNAVAILABLE)
        with nothing_left_open(self):
            self.assertFalse(live.healthy(url, POLLS * live.POLL_S))

    def test_the_live_blocker_checks_test_site_passes_an_error_answer_on_and_closes_it(self):
        conf = targets.settings()
        method, path = targets.browser_routes(conf)[0]
        cake = types.SimpleNamespace(prefix="/cake", site_key="ck_test", local_port=self.port, public=self.base)
        self.answers(cake.prefix + path, HTTPStatus.NOT_FOUND)
        with nothing_left_open(self):
            site = Server((LOCAL_HOST, 0), live.site_handler(cake, conf))
            thread = threading.Thread(target=site.serve_forever, daemon=True)
            thread.start()
            try:
                connection = http.client.HTTPConnection(LOCAL_HOST, site.server_address[1], timeout=WAIT_S)
                try:
                    connection.request(method, cake.prefix + path, body=b"{}" if method == "POST" else None)
                    answer = connection.getresponse()
                    self.assertEqual((answer.status, answer.read()), (HTTPStatus.NOT_FOUND, ERROR_BODY))
                finally:
                    connection.close()
            finally:
                site.shutdown()
                site.server_close()  # waits for the thread of its request, which passed the answer on
                thread.join(WAIT_S)


if __name__ == "__main__":
    unittest.main()
