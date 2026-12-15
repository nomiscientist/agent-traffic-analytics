"""The local listener of a real `agentcake serve` (server.py): what other sites' pages can and cannot do.

    python3 -I -m unittest discover -s tests -p test_server.py -v      (from the AgentCake folder)

Another site may post visits to collect (a dev server on another port is another origin), so collect and its
preflight carry CORS headers; nothing else does, so no other page can read the local pages' data, and a preflight
for /api is refused. /api answers a request that names this computer, never one whose Host names another site (DNS
rebinding). / is the compiled pages' index.html. A query parameter sent empty stays empty: the Direct row of the
dashboard's referring domains is the empty key, which is not the same as no key (the sessions without a value).
And a port takes one listener: a second AgentCake on the same port fails to start instead of running beside the first,
on Windows too, where the socket option a restart needs elsewhere (SO_REUSEADDR) would let it; a restart takes the
port at once, though the last run's side of a connection it answered still waits out TIME_WAIT on it.
A body refused unread (413) leaves the connection open while the client still sends it, for up to linger_s, so that
the client reads the answer: closed at once, the connection was reset, and Windows lost the 413 (RFC 9112 9.6).
So do the answers http.server makes before a body is read, and a POST to no public route whose headers frame a body.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cake_server import SITE_KEY, CakeServer, http  # noqa: E402
from agentcake import config, server  # noqa: E402  (cake_server puts the repository first)
from agentcake.config import LOCAL_HOST  # noqa: E402

ALLOW_ORIGIN = "Access-Control-Allow-Origin"
VISIT = (b'{"v":1,"k":"' + SITE_KEY.encode() + b'","s":"localvisit","pv":"pv","seq":0,"t":1794500000000,'
         b'"u":"http://localhost:3000/","e":[],"r":[],"x":[]}')
DIRECT_VISIT = {"v": 1, "k": SITE_KEY, "s": "directvisit", "pv": "pv", "seq": 0, "t": 1794500000000,
                "u": "http://localhost:3000/", "e": [], "r": [],
                "x": [{"t": 1794500000000, "ty": "page", "rd": "", "utm": {}, "ck": []}]}  # no referrer: Direct


class LocalListener(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = CakeServer(trust_lb=False)

    @classmethod
    def tearDownClass(cls):
        cls.server.remove()

    def test_the_root_is_the_compiled_pages(self):
        status, headers, body = http(self.server.local + "/")
        self.assertEqual((status, headers["Content-Type"]), (200, "text/html; charset=utf-8"))
        self.assertIn(b"<!doctype html>", body)

    def test_only_collect_answers_other_origins(self):
        status, headers, _ = http(self.server.local + "/collect", VISIT,
                                  {"Content-Type": "text/plain", "Origin": "http://localhost:3000"}, "POST")
        self.assertEqual((status, headers.get(ALLOW_ORIGIN)), (204, "*"))
        status, headers, _ = http(self.server.local + "/collect", method="OPTIONS")
        self.assertEqual((status, headers.get(ALLOW_ORIGIN)), (204, "*"))
        for path in ("/api/sessions", "/api/health", "/"):
            self.assertNotIn(ALLOW_ORIGIN, http(self.server.local + path)[1], path)
        status, headers, _ = http(self.server.local + "/api/settings", method="OPTIONS")
        self.assertEqual((status, headers.get(ALLOW_ORIGIN)), (404, None))

    def test_an_empty_key_reaches_the_session_list_as_the_empty_value(self):
        status, _, _ = http(self.server.local + "/collect", json.dumps(DIRECT_VISIT).encode(),
                            {"Content-Type": "text/plain", "Origin": "http://localhost:3000"}, "POST")
        self.assertEqual(status, 204)
        listed = {}
        for query in ("dimension=referring_domain&key=", "dimension=referring_domain"):
            status, _, body = http(self.server.local + "/api/sessions?" + query)
            self.assertEqual(status, 200, query)
            listed[query] = [row["id"] for row in json.loads(body)["results"]]
        self.assertIn("directvisit", listed["dimension=referring_domain&key="])
        self.assertNotIn("directvisit", listed["dimension=referring_domain"])

    def test_api_refuses_a_host_that_names_another_site(self):
        self.assertEqual(http(self.server.local + "/api/sessions")[0], 200)
        self.assertEqual(http(self.server.local + "/api/sessions", headers={"Host": "rebind.example"})[0], 403)


WAIT_S = 10  # the longest a test waits for its own listener


class OnePortOneListener(unittest.TestCase):
    def test_a_second_listener_on_a_port_in_use_is_refused(self):
        first = server.Listener((LOCAL_HOST, 0), NoContent)
        self.addCleanup(first.server_close)
        with self.assertRaises(OSError):
            server.Listener((LOCAL_HOST, first.server_address[1]), NoContent).server_close()

    def test_a_restart_takes_the_port_its_last_run_answered_on(self):
        """The last run answered a request and closed the connection first (HTTP/1.0), so its side of the connection
        waits out TIME_WAIT on the port when the next run binds it."""
        first = server.Listener((LOCAL_HOST, 0), NoContent)
        self.addCleanup(first.server_close)
        # server_close() then waits for the thread that answers to close its side of the connection, as a run's process
        # does when it ends (the server's own answering threads are daemon threads, which close() does not wait for)
        first.block_on_close, first.daemon_threads, first.timeout = True, False, WAIT_S
        port = first.server_address[1]
        answering = threading.Thread(target=first.handle_request, daemon=True)
        answering.start()
        with socket.create_connection((LOCAL_HOST, port), timeout=WAIT_S) as client:
            client.sendall(b"GET / HTTP/1.0\r\n\r\n")
            answer = b"".join(iter(lambda: client.recv(4096), b""))  # to the end: the listener closes first
        answering.join(WAIT_S)
        first.server_close()
        self.assertTrue(answer.startswith(b"HTTP/1.0 204"), answer)
        server.Listener((LOCAL_HOST, port), NoContent).server_close()

    def test_it_binds_without_looking_up_a_name_for_its_address(self):
        """http.server names its server by socket.getfqdn(host), a reverse lookup of the address it binds: on GitHub's
        macOS machines that of 127.0.0.1 took 35 s, and agentcake serve answered nothing meanwhile. Its address names
        it (the name is CGI's SERVER_NAME, which AgentCake has no use for)."""
        with mock.patch.object(socket, "gethostbyaddr", side_effect=AssertionError("a reverse lookup")):
            listener = server.Listener((LOCAL_HOST, 0), NoContent)
        self.addCleanup(listener.server_close)
        self.assertEqual((listener.server_name, listener.server_port), listener.server_address[:2])
        self.assertEqual(listener.server_name, LOCAL_HOST)

    def test_on_windows_the_listener_sets_no_option_that_would_share_its_port(self):
        self.assertEqual(self.options_set("nt"), [])

    def test_elsewhere_it_may_take_a_port_whose_old_connections_are_closing(self):
        self.assertEqual(self.options_set("posix"), [(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)])

    def options_set(self, os_name):
        """The socket options a listener sets before it binds, on a computer whose os.name is os_name."""
        listener = server.Listener((LOCAL_HOST, 0), NoContent, bind_and_activate=False)
        self.addCleanup(listener.socket.close)  # the real socket, never bound
        listener.socket = OptionsSocket()
        with mock.patch.object(os, "name", os_name):
            listener.server_bind()
        self.assertEqual(listener.socket.bound, (LOCAL_HOST, 0))
        return listener.socket.options


LIMIT = 16  # the largest body BodyLeftUnread's local listener reads
SENT_AFTER = 1 << 20  # what its client still sends of a refused body once it has read the answer
LINGER_S = 0.2  # linger_s for the tests that wait for it to pass
# A socket's timeout may end a little before its time: on Windows a wait lasts whole ticks of the system clock, up to
# one tick less than asked (Microsoft's documentation of Sleep), and a tick is 1/64 s by default, at most. A silent
# client's linger, which a timeout ends, took 0.1986 s of 0.2 on Windows ARM64; once a sending client's, which a
# timeout ended when the client stalled, took 0.1840 s there, 15.97 ms early, a little more than a tick. The tests that
# time a linger accept two ticks early. (CPython's own socket tests accept a timeout up to a second early:
# Lib/test/test_timeout.py.)
EARLY_S = 2 / 64


class BodyLeftUnread(unittest.TestCase):
    """A local listener in this process, its body limit LIMIT, sent a POST that frames far more: it answers 413 before
    the body comes, then reads and drops what the client still sends, until the client closes (no reset) or linger_s
    have passed. Without it a client that went on sending was reset: on Windows test_server_smoke's too-big post lost
    the 413 it had been sent. The answers http.server makes itself (a request line it cannot read, a method no do_
    method answers) linger too; a POST to no public route only when its headers let a body follow. Each test records
    on the listener's side how long each linger() took and when the connection's finish() ended."""

    def setUp(self):
        home = tempfile.mkdtemp(prefix="cake-test-")
        self.addCleanup(shutil.rmtree, home, True)
        environment = mock.patch.dict(os.environ, {"CAKE_HOME": home})
        environment.start()
        self.addCleanup(environment.stop)
        config.save_user(local_max_body_bytes=LIMIT)
        self.lingered, self.finished = [], threading.Event()
        real_linger, real_finish = server.linger, server.LocalHandler.finish

        def linger(connection):
            started = time.monotonic()
            real_linger(connection)
            self.lingered.append(time.monotonic() - started)

        def finish(handler):
            real_finish(handler)
            self.finished.set()

        for patcher in (mock.patch.object(server, "linger", linger),
                        mock.patch.object(server.LocalHandler, "finish", finish)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.port = self.listen(server.LocalHandler)

    def listen(self, handler):
        listener = server.Listener((LOCAL_HOST, 0), handler)
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, WAIT_S)
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        return listener.server_address[1]

    def lingering(self, seconds):
        """linger_s set to seconds while the block runs."""
        settings = dict(server.load("data/listener.json"), linger_s=seconds)
        return mock.patch.object(server, "load", {"data/listener.json": settings}.__getitem__)

    def sent(self, head, port=None):
        """A connection that sent head (a request line and headers), and its answer, read: the connection, the status
        and the answer's body. An answer without a status line is read whole, up to the server's end of sending, with
        None for its status: before Python 3.14 http.server answers a request whose HTTP version it refuses (505) the
        way it answers HTTP/0.9, with its page alone (it records the version only after that check)."""
        connection = socket.create_connection((LOCAL_HOST, port or self.port), timeout=WAIT_S)
        self.addCleanup(connection.close)
        connection.sendall(head.encode("latin-1"))
        with connection.makefile("rb") as reader:  # closed here: a socket with a file open is not closed by close()
            first = reader.readline()
            if not first.startswith(b"HTTP/"):
                return connection, None, first + reader.read()
            status, body_length = int(first.split()[1]), 0
            while line := reader.readline().strip():
                name, _, value = line.decode("latin-1").partition(":")
                if name.lower() == "content-length":
                    body_length = int(value)
            return connection, status, reader.read(body_length)

    def refused(self, length):
        """A POST to collect that frames length bytes, sent without its body (sent())."""
        return self.sent(f"POST /collect HTTP/1.1\r\nHost: {LOCAL_HOST}:{self.port}\r\nContent-Type: text/plain\r\n"
                         f"Content-Length: {length}\r\n\r\n")

    def lingered_once(self):
        """How long the connection's one linger() took, once its finish() has ended."""
        self.assertTrue(self.finished.wait(WAIT_S), "the connection was not finished")
        self.assertEqual(len(self.lingered), 1, "one linger()")
        return self.lingered[0]

    def test_a_client_that_goes_on_sending_the_body_is_let_finish_and_then_closed_without_a_reset(self):
        with self.lingering(WAIT_S):  # longer than the test runs: only the client's close ends it
            connection, status, body = self.refused(LIMIT + SENT_AFTER)
            self.assertEqual((status, body), (413, b"too large"))
            connection.sendall(b"x" * SENT_AFTER)
            connection.shutdown(socket.SHUT_WR)
            self.assertLess(self.lingered_once(), WAIT_S, "ended by the client's close")
        self.assertEqual(connection.recv(1), b"", "and then closed")

    def test_a_client_that_never_stops_sending_is_closed_once_the_time_is_up(self):
        default_s = server.load("data/listener.json")["linger_s"]
        with self.lingering(LINGER_S):
            connection, status, _ = self.refused(LIMIT + 1000 * SENT_AFTER)
            self.assertEqual(status, 413)
            started = time.monotonic()
            with self.assertRaises((ConnectionResetError, BrokenPipeError, ConnectionAbortedError)):  # not a timeout
                while time.monotonic() - started < WAIT_S:
                    connection.sendall(b"x" * (SENT_AFTER // 16))
            took = self.lingered_once()
        self.assertGreaterEqual(took, LINGER_S - EARLY_S, "it read until the time was up")
        self.assertLess(took, default_s, "and stopped then, at the linger_s it was given")

    def test_a_client_that_sends_nothing_more_is_closed_once_the_time_is_up(self):
        default_s = server.load("data/listener.json")["linger_s"]
        with self.lingering(LINGER_S):
            _, status, _ = self.refused(LIMIT + SENT_AFTER)
            self.assertEqual(status, 413)
            took = self.lingered_once()
        self.assertGreaterEqual(took, LINGER_S - EARLY_S)
        self.assertLess(took, default_s)

    def test_the_answers_http_server_makes_itself_linger(self):
        for head, status in (("POST http://[ HTTP/1.1\r\nContent-Length: 5\r\n\r\n", 400),  # parse_request's own
                             ("POST /collect HTTP/9.9\r\nContent-Length: 5\r\n\r\n", 505),  # before the headers
                             ("PUT /collect HTTP/1.1\r\nContent-Length: 5\r\n\r\n", 501)):  # no do_PUT
            with self.subTest(status=status):
                self.finished.clear()
                self.lingered.clear()
                connection, answered, page = self.sent(head)
                if answered is None:  # the 505 page alone, before Python 3.14 (sent())
                    self.assertEqual((status, sys.version_info < (3, 14)), (505, True))
                    self.assertIn(b"Error code: 505", page)
                else:
                    self.assertEqual(answered, status)
                connection.close()  # the body never comes: the close ends the linger
                self.lingered_once()

    def test_a_post_to_no_public_route_lingers_only_when_its_headers_let_a_body_follow(self):
        port = self.listen(server.PublicHandler)
        # Content-Length = 1*DIGIT, its spaces and tabs around it not part of it (RFC 9110 8.6, 5.5): 00 frames no body
        # either, and a vertical tab makes a length that cannot be read, so a body may follow. Its digits are read as
        # body_length() reads them (digits.py): 4,301 zeros, more than int() reads, are 0 too, and zeros before a 5 do
        # not hide it; "²", which a header read as Latin-1 holds and str.isdigit() passes, is no ASCII digit.
        for length, lingers in (("0", 0), ("00", 0), ("5", 1), ("\x0b0", 1), ("0" * 4301, 0), ("0" * 4301 + "5", 1),
                                ("²", 1)):
            with self.subTest(content_length=length if len(length) < 10 else f"{len(length)} digits"):
                self.finished.clear()
                self.lingered.clear()
                connection, status, _ = self.sent(f"POST /nothing HTTP/1.1\r\nHost: {LOCAL_HOST}\r\n"
                                                  f"Content-Length: {length}\r\n\r\n", port)
                self.assertEqual(status, 404)
                connection.close()
                self.assertTrue(self.finished.wait(WAIT_S), "the connection was not finished")
                self.assertEqual(len(self.lingered), lingers)


class LingerByItsClock(unittest.TestCase):
    """linger() with its clock and its connection stood in, so that its deadline is checked exactly: the tests above
    time a real linger, which a socket's timer may end a little early and a busy machine late."""

    def linger(self, recv, step_s=0.0):
        """linger() run with linger_s 1/4 s, against a connection whose recv() answers recv(how many reads so far),
        its clock starting at 1000 s and moving step_s each time linger() reads it: the timeouts it gave the
        connection, and how many times it read."""
        clock, timeouts, reads = [1000.0], [], []

        def monotonic():
            clock[0] += step_s
            return clock[0] - step_s

        def read(size):
            reads.append(size)
            return recv(len(reads))

        connection = mock.Mock(spec=["shutdown", "settimeout", "recv"])
        connection.settimeout.side_effect, connection.recv.side_effect = timeouts.append, read
        settings = dict(server.load("data/listener.json"), linger_s=0.25)
        with mock.patch.object(server, "monotonic", monotonic), \
                mock.patch.object(server, "load", {"data/listener.json": settings}.__getitem__):
            server.linger(connection)
        connection.shutdown.assert_called_once_with(socket.SHUT_WR)
        return timeouts, len(reads)

    def test_a_client_that_sends_nothing_more_is_given_linger_s_at_once(self):
        def silent(_):
            raise TimeoutError
        self.assertEqual(self.linger(silent), ([0.25], 1))

    def test_a_client_that_never_stops_sending_is_read_until_linger_s_have_passed_by_the_clock(self):
        def sending(count):
            if count > 100:  # a linger with no deadline ends here, and fails below, instead of reading for ever
                raise ConnectionResetError
            return b"x"
        self.assertEqual(self.linger(sending, step_s=1 / 16), ([0.1875, 0.125, 0.0625], 3))  # what was left each time


class NoContent(BaseHTTPRequestHandler):
    """Answers 204 and closes the connection: an HTTP/1.0 answer, like the server's own."""

    def do_GET(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def log_message(self, *args):
        """Writes nothing: the tests' requests need no line on stderr."""


class OptionsSocket:
    """A socket that records the options set on it and binds nothing."""

    def __init__(self):
        self.options, self.bound = [], None

    def setsockopt(self, level, option, value):
        self.options.append((level, option, value))

    def bind(self, address):
        self.bound = address

    def getsockname(self):
        return self.bound


if __name__ == "__main__":
    unittest.main()
