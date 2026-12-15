"""A client that sends its request slowly, on each listener in this process (server.py's two and the dashboard's,
dashboard_server.py): its request line and headers are due within header_s, and its body keeps coming at
body_min_rate_bytes_per_s once body_idle_s have passed (data/listener.json), else the connection is dropped without an
answer or a line in the log; many such connections at once leave the listener answering others. A client that sent a
byte now and then (slowloris) used to hold a thread, and its connection, for as long as it liked.

    python3 -I -m unittest discover -s tests -p test_server_slow_clients.py -v      (from the AgentCake folder)
"""
import contextlib
import io
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cake_server import POLL_S, free_port, http  # noqa: E402
from dashboard_harness import HOST, URL  # noqa: E402
from agentcake import config, dashboard_server, routes, server  # noqa: E402  (cake_server puts the repository first)
from agentcake.config import LOCAL_HOST  # noqa: E402
from agentcake.datafiles import load  # noqa: E402

# The tests' own deadlines, short; wait_s longer than any of them and GRACE_S together, so that no connection in these
# tests is dropped by a single read's wait in place of the deadline under test
QUICK = {"header_s": 1, "body_idle_s": 1, "body_min_rate_bytes_per_s": 100, "wait_s": 30}
GRACE_S = 4  # how much longer than a deadline a test waits for the listener to drop the connection
# A socket's timeout may end up to a tick of the system clock early on Windows, and once a little more (two ticks of
# 1/64 s; test_server.py's EARLY_S says why): a connection dropped that much before its deadline is dropped on time
EARLY_S = 2 / 64
STEP_S = 0.1  # how long a slow client waits between two of its writes
HANDLERS = ((server.LocalHandler, "/api/health"), (server.PublicHandler, "/healthz"))
HALF_A_REQUEST = f"POST {routes.COLLECT} HTTP/1.1\r\nHost: {LOCAL_HOST}\r\nContent-Type: text/plain\r\n".encode()
# The dashboard listener reads a POST's body only once the request has passed its checks (dashboard_server.py): one
# for its own host, from its own page, with a JSON body, to a route that needs no login (logging out)
DASHBOARD_POST = (f"POST /api/logout HTTP/1.1\r\nHost: {HOST}\r\nContent-Type: application/json\r\n"
                  "Sec-Fetch-Site: same-origin\r\n").encode()
# Each listener's handler and the start of a POST whose body it reads, its headers but the last ones still to come
POSTS = ((server.LocalHandler, HALF_A_REQUEST), (server.PublicHandler, HALF_A_REQUEST),
         (dashboard_server.DashboardHandler, DASHBOARD_POST))


def closed_by(sock, until):
    """When (time.monotonic()) the listener closed the connection, by an end of file or a reset, or None when it was
    still open at until; and what the listener sent on it before."""
    received = b""
    while (left := until - time.monotonic()) > 0:
        sock.settimeout(left)
        try:
            chunk = sock.recv(4096)
        except (ConnectionResetError, ConnectionAbortedError):
            return time.monotonic(), received
        except TimeoutError:
            break
        if not chunk:
            return time.monotonic(), received
        received += chunk
    return None, received


def trickle(sock, data, stop):
    """Sends data a byte at a time, STEP_S apart, until it is sent, the connection fails, or stop is set."""
    for byte in data:
        if stop.wait(STEP_S):
            return
        try:
            sock.sendall(bytes([byte]))
        except OSError:  # the listener dropped the connection
            return


class SlowClients(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="cake-test-")
        self.addCleanup(shutil.rmtree, home, True)
        for patch in (mock.patch.dict(os.environ, {"CAKE_HOME": home}),
                      mock.patch.dict(load("data/listener.json"), QUICK)):
            patch.start()
            self.addCleanup(patch.stop)
        self.log = io.StringIO()
        redirect = contextlib.redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def listen(self, handler, accepted=None, listener_class=server.Listener):
        """The port of a listener of listener_class with this handler, answering in a thread until the test ends;
        accepted, a semaphore, is released each time the listener has taken a connection and begun to answer it."""
        if accepted is not None:
            class Counted(handler):
                def setup(self):
                    super().setup()
                    accepted.release()
            handler = Counted
        listener = listener_class((LOCAL_HOST, 0), handler)
        self.addCleanup(listener.server_close)
        threading.Thread(target=listener.serve_forever, kwargs={"poll_interval": POLL_S}, daemon=True).start()
        self.addCleanup(listener.shutdown)
        return listener.server_address[1]

    def listen_for(self, handler, listener_class=server.Listener):
        """The port of a listener with this handler, as listen(); the dashboard's answers only for dashboard_url, set
        here first (with dashboard_listen, as the person sets the two)."""
        if handler is dashboard_server.DashboardHandler:
            config.save_user(dashboard_listen=f"{LOCAL_HOST}:{free_port()}", dashboard_url=URL)
        return self.listen(handler, listener_class=listener_class)

    def connect(self, port):
        sock = socket.create_connection((LOCAL_HOST, port), timeout=GRACE_S)
        self.addCleanup(sock.close)
        return sock

    def trickling(self, sock, data):
        """A thread sending data slowly on sock (trickle), stopped when the test ends."""
        stop = threading.Event()
        sender = threading.Thread(target=trickle, args=(sock, data, stop), daemon=True)
        sender.start()
        self.addCleanup(sender.join, GRACE_S)
        self.addCleanup(stop.set)

    def assert_dropped_on_time(self, sock, began, deadline_s, what):
        """sock closed by the listener without an answer, deadline_s after began or a little later. began is taken
        before the connection is made, so never after the listener's own deadline began, and after the listener is up,
        so that starting it (and saving the dashboard's settings) is not counted against the deadline."""
        closed, said = closed_by(sock, began + deadline_s + GRACE_S)
        self.assertIsNotNone(closed, f"{what}: still open {deadline_s + GRACE_S} s later")
        self.assertEqual(said, b"", f"{what}: answered")
        self.assertGreaterEqual(closed - began, deadline_s - EARLY_S, f"{what}: dropped before its deadline")

    def test_a_request_line_and_headers_never_finished_are_dropped_after_header_s(self):
        for handler, post in POSTS:
            with self.subTest(handler=handler.__name__):
                port = self.listen_for(handler)
                began = time.monotonic()
                sock = self.connect(port)
                sock.sendall(post)
                self.assert_dropped_on_time(sock, began, QUICK["header_s"], "half a request")
        self.assertEqual(self.log.getvalue(), "")

    def test_a_request_line_or_headers_sent_a_byte_at_a_time_are_due_whole_within_header_s(self):
        """Each byte comes well within wait_s, so only a deadline for the request line and headers as a whole stops
        such a client: one that sends a long request line a byte at a time, and one that sends its request line at once
        and then its headers a byte at a time."""
        for handler, post in POSTS:
            trickled = {"request line": (b"", b"GET /" + b"a" * 1000), "headers": (post, b"X-Slow: " + b"a" * 1000)}
            for part, (at_once, slowly) in trickled.items():
                with self.subTest(handler=handler.__name__, part=part):
                    port = self.listen_for(handler)
                    began = time.monotonic()
                    sock = self.connect(port)
                    sock.sendall(at_once)
                    self.trickling(sock, slowly)
                    self.assert_dropped_on_time(sock, began, QUICK["header_s"], f"the {part} a byte at a time")
        self.assertEqual(self.log.getvalue(), "")

    def test_a_body_slower_than_the_minimum_rate_is_dropped(self):
        """A byte every STEP_S, 10 a second, is below body_min_rate_bytes_per_s: past body_idle_s, it falls behind
        the time the bytes it sent are allowed at that rate."""
        for handler, post in POSTS:
            with self.subTest(handler=handler.__name__):
                port = self.listen_for(handler)
                began = time.monotonic()
                sock = self.connect(port)
                sock.sendall(post + b"Content-Length: 10000\r\n\r\n")
                self.trickling(sock, b"{" + b" " * 9998 + b"}")
                self.assert_dropped_on_time(sock, began, QUICK["body_idle_s"], "a slow body")
        self.assertEqual(self.log.getvalue(), "")

    def test_a_body_at_the_minimum_rate_is_read_whole_and_answered(self):
        """A slow but steady client is no slow client: 30 bytes every STEP_S, 300 a second, is above the minimum rate,
        so its body, which takes three times body_idle_s to arrive, is read whole and the request answered. A deadline
        of body_idle_s alone, without the time each byte read earns, would drop it, as would the headers' deadline
        (header_s) going on through the body: the dashboard's body was read under it, before its read went through
        read_body."""
        chunk, steps = 30, round(3 * QUICK["body_idle_s"] / STEP_S)
        body = b"{" + b" " * (chunk * steps - 2) + b"}"
        for handler, post in POSTS:
            with self.subTest(handler=handler.__name__):
                port = self.listen_for(handler)
                began = time.monotonic()
                sock = self.connect(port)
                sock.sendall(post + f"Content-Length: {len(body)}\r\n\r\n".encode())
                try:
                    for start in range(0, len(body), chunk):
                        time.sleep(STEP_S)
                        sock.sendall(body[start:start + chunk])
                except OSError as error:  # the listener dropped the connection: a broken pipe or a reset
                    self.fail(f"{handler.__name__}: dropped {time.monotonic() - began:.1f} s into a steady body "
                              f"({error!r})")
                sock.settimeout(GRACE_S)
                answer = sock.recv(64)
                self.assertTrue(answer.startswith(b"HTTP/1.0 "), handler.__name__)
                if handler is dashboard_server.DashboardHandler:  # logged out: its checks passed and its body read
                    self.assertTrue(answer.startswith(b"HTTP/1.0 200 "), answer)

    def test_a_steady_body_is_due_within_body_most_s_on_the_listeners_that_face_the_internet(self):
        """The steady client above, 300 bytes a second, whose body takes three times body_idle_s: the public listener
        and the dashboard's at a web address drop it at body_most_s, which no pace extends; a listener that does not
        face the internet reads it whole (the test above). On those two a connection holds one of max_connections
        places (listener_cap.py), and at body_min_rate_bytes_per_s a body of public_max_body_bytes held one for over
        half an hour."""
        most_s, chunk, steps = 2 * QUICK["body_idle_s"], 30, round(3 * QUICK["body_idle_s"] / STEP_S)
        body = b"{" + b" " * (chunk * steps - 2) + b"}"
        bounded = ((server.PublicHandler, server.PublicListener, HALF_A_REQUEST),
                   (dashboard_server.DashboardHandler, dashboard_server.DashboardListener, DASHBOARD_POST))
        with mock.patch.dict(load("data/listener.json"), {"body_most_s": most_s}):
            for handler, listener_class, post in bounded:
                with self.subTest(handler=handler.__name__):
                    port = self.listen_for(handler, listener_class)
                    began = time.monotonic()
                    sock = self.connect(port)
                    sock.sendall(post + f"Content-Length: {len(body)}\r\n\r\n".encode())
                    self.sending(sock, body, chunk)
                    self.assert_dropped_on_time(sock, began, most_s, "a steady body past body_most_s")
        self.assertEqual(self.log.getvalue(), "")

    def sending(self, sock, body, chunk):
        """A thread sending body chunk bytes every STEP_S on sock, stopped when the test ends or the listener drops
        the connection."""
        stop = threading.Event()

        def send():
            for start in range(0, len(body), chunk):
                if stop.wait(STEP_S):
                    return
                try:
                    sock.sendall(body[start:start + chunk])
                except OSError:  # the listener dropped the connection
                    return

        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        self.addCleanup(sender.join, GRACE_S)
        self.addCleanup(stop.set)

    def test_many_slow_connections_leave_the_listener_answering_others_then_are_dropped(self):
        """Each slow connection is taken by the listener before the next is made, so that the test never waits on
        the listen backlog (socketserver's 5), which forty connections made at once can fill on a loaded machine."""
        held_s = 3  # long enough to answer another request meanwhile on a slow machine
        with mock.patch.dict(load("data/listener.json"), {"header_s": held_s}):
            for handler, health in HANDLERS:
                with self.subTest(handler=handler.__name__):
                    accepted = threading.Semaphore(0)
                    port = self.listen(handler, accepted)
                    slow = []
                    for _ in range(40):
                        slow.append(self.connect(port))
                        self.assertTrue(accepted.acquire(timeout=GRACE_S), "the listener took no slow connection")
                        slow[-1].sendall(HALF_A_REQUEST)
                    began = time.monotonic()
                    self.assertEqual(http(f"http://{LOCAL_HOST}:{port}{health}")[0], 200)
                    self.assertLess(time.monotonic() - began, held_s, "answered only once the slow ones were dropped")
                    until = time.monotonic() + held_s + GRACE_S
                    for sock in slow:
                        self.assertIsNotNone(closed_by(sock, until)[0], "a slow connection kept open")
        self.assertEqual(self.log.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
