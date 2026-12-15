"""The listeners that face the internet answer a bounded number of connections at once: agentcake/listener_cap.py.

    python3 -I -m unittest discover -s tests -p test_listener_cap.py -v      (from the AgentCake folder)

Each connection is answered in a thread of its own, so the public listener, and the dashboard's at a web address, took
as many threads as anyone opened connections, slow ones above all, each with the memory its request takes. Now each
answers at most max_connections at once (data/listener.json); the next connection is answered at once, without a
thread, 503 with Retry-After, and closed in stages (test_listener_cap_closing.py). cake.js keeps a batch refused so and
sends it again. Idle connections that fill the listener (slow clients) get others a 503 until they are dropped
(header_s) or closed, and their places free again; a burst has each request answered or refused with 503, never more
of them answered at once than the cap; a place whose thread could not be started is free again. The local listener on
127.0.0.1 has no cap. Listening has the setup and helpers of both modules' tests.
"""
import contextlib
import io
import os
import socket
import socketserver
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cake_home  # noqa: E402
from cake_server import POLL_S, free_port, http  # noqa: E402
from dashboard_harness import URL  # noqa: E402
from test_server_slow_clients import GRACE_S, closed_by  # noqa: E402
from agentcake import config, dashboard_server, listener_cap, server  # noqa: E402
from agentcake.config import LOCAL_HOST  # noqa: E402
from agentcake.datafiles import load  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHIPPED = dict(load("data/listener.json"))  # read before any test puts its own numbers in
CAP, RETRY_AFTER_S, CLOSING = 3, 7, 20
# The tests' own numbers: a small cap, a Retry-After of their own, and a short header_s for the idle connections;
# wait_s longer than any of them, so that no read's own wait drops a connection in place of header_s; linger_s as long,
# so that a refused connection is closed when its client closes it, unless a test says otherwise; and as many refused
# connections waiting to close as a burst's refusals (BURST - CAP)
SETTINGS = {"max_connections": CAP, "busy_retry_after_s": RETRY_AFTER_S, "header_s": 1, "wait_s": 30, "linger_s": 30,
            "busy_closing_most": CLOSING}
HEALTH = f"GET /healthz HTTP/1.1\r\nHost: {LOCAL_HOST}\r\nConnection: close\r\n\r\n".encode()
BURST = 20
READ_BYTES = 4096  # the most one read of the client takes
LATE_S = 0.2  # between two sends of a client: a reset to the first, over loopback, is back long before
SLOW_S = 30  # header_s and wait_s of a test whose idle connections only their client may end
HELD_S = 30  # the most a burst's held requests and its clients wait: past all of the test's own waits
RESETS = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
# A place's open files at most: its socket and, while its request reads or writes the database, the database's file
# and its -wal (SQLite shares the -shm between a process's connections); a refused connection holds its socket only
FILES_A_PLACE = 3
SYSTEMD_NOFILE = 1024  # the open files a systemd service may hold unless its unit says otherwise (LimitNOFILE)


def received(port, request=HEALTH, timeout_s=GRACE_S):
    """What the listener sends back on one connection until it closes it; b"" for none, a reset included."""
    with socket.create_connection((LOCAL_HOST, port), timeout=timeout_s) as sock:
        try:
            sock.sendall(request)
            return read_to_end(sock)
        except RESETS:
            return b""


def read_to_end(sock):
    """What the listener sends on sock until it closes its sending half."""
    answer = b""
    while chunk := sock.recv(READ_BYTES):
        answer += chunk
    return answer


def ask(port, request=HEALTH, timeout_s=GRACE_S):
    """(status, headers, body) of one raw request, read until the listener closes the connection."""
    return parsed(received(port, request, timeout_s))


def parsed(answer):
    head, _, body = answer.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    headers = dict(line.split(": ", 1) for line in lines[1:])
    return int(lines[0].split()[1]), headers, body


def reset_by_listener(sock):
    """Whether what the client sends now is answered with a reset, as a connection the listener closed answers it:
    three sends, LATE_S apart, so that a reset to one fails the next."""
    try:
        for _ in range(3):
            sock.sendall(HEALTH)
            threading.Event().wait(LATE_S)
    except RESETS:
        return True
    return False


class Listening(unittest.TestCase):
    """The setup and helpers of the capped listener's tests (test_listener_cap_closing.py's too): no test of its
    own."""

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        patch = mock.patch.dict(load("data/listener.json"), SETTINGS)
        patch.start()
        self.addCleanup(patch.stop)
        self.log = io.StringIO()
        redirect = contextlib.redirect_stderr(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def listen(self, handler, listener_class, accepted=None):
        """The port of a listener of listener_class with this handler, answering in a thread until the test ends;
        accepted, a semaphore, is released each time a connection is given a thread and begins to be answered."""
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

    def idle(self, port, accepted, count):
        """count connections that send nothing, each taken by the listener before the next is made."""
        made = []
        for _ in range(count):
            sock = socket.create_connection((LOCAL_HOST, port), timeout=GRACE_S)
            self.addCleanup(sock.close)
            made.append(sock)
            self.assertTrue(accepted.acquire(timeout=GRACE_S), "the listener took no idle connection")
        return made

    def answered_soon(self, port):
        """The status of the first request the listener answers otherwise than 503 within GRACE_S, or 503: a place
        is free once the thread that held it has ended, a moment after its connection closed."""
        until = time.monotonic() + GRACE_S
        while True:
            status = ask(port)[0]
            if status != 503 or time.monotonic() > until:
                return status
            threading.Event().wait(POLL_S)

    def assert_busy(self, answer):
        status, headers, body = answer
        self.assertEqual(503, status)
        self.assertEqual(str(RETRY_AFTER_S), headers.get("Retry-After"))
        self.assertEqual("close", headers.get("Connection"))
        self.assertEqual(str(len(body)), headers.get("Content-Length"))
        self.assertEqual("no-store", headers.get("Cache-Control"))
        self.assertEqual(listener_cap.BUSY_BODY.encode(), body)

    def assert_said_once(self, port):
        """The log holds one line, from the listener that refused: the first refusal says so, and the next ones
        within busy_log_every_s say nothing."""
        until = time.monotonic() + GRACE_S  # the line is written by a thread of its own
        while not self.log.getvalue() and time.monotonic() < until:
            threading.Event().wait(POLL_S)
        said = self.log.getvalue().splitlines()
        self.assertEqual(1, len(said), said)
        self.assertIn(f"{LOCAL_HOST}:{port}", said[0])
        self.assertIn("503", said[0])

    def refused_open(self, port):
        """A connection the listener refused, the 503 and the end of its stream read, the client's end kept open."""
        sock = socket.create_connection((LOCAL_HOST, port), timeout=GRACE_S)
        self.addCleanup(sock.close)
        self.assert_busy(parsed(read_to_end(sock)))  # sent before the client sends a byte: no request is read first
        return sock


class Capped(Listening):
    def test_the_settings_say_what_they_are(self):
        for key in ("max_connections", "busy_closing_most", "busy_retry_after_s", "busy_log_every_s", "body_most_s",
                    "linger_turn_bytes", "linger_sweep_s"):
            self.assertIn(key, SHIPPED["$doc"], key)
        self.assertLess(SHIPPED["linger_sweep_s"], SHIPPED["linger_s"], "closed long before linger_s")
        self.assertGreater(SHIPPED["max_connections"], 0)
        self.assertGreater(SHIPPED["busy_closing_most"], SHIPPED["max_connections"], "a burst's refusals wait to close")
        minutes, seconds = divmod(SHIPPED["busy_log_every_s"], 60)
        self.assertEqual(0, seconds, "the log line says whole minutes")
        self.assertGreater(minutes, 1, "and says them in the plural")

    def test_the_capped_listeners_hold_fewer_open_files_than_systemd_allows_a_service(self):
        """busy_closing_most's $doc says the most open files the two capped listeners hold (the public one, and the
        dashboard's at a web address): each place's, and each refused connection's that waits to close."""
        most = 2 * (FILES_A_PLACE * SHIPPED["max_connections"] + SHIPPED["busy_closing_most"])
        self.assertIn(f" {most:,} ", SHIPPED["$doc"]["busy_closing_most"], "the $doc's open files")
        self.assertLess(most, SYSTEMD_NOFILE)

    def test_idle_connections_that_fill_the_listener_get_others_a_503_until_they_are_dropped(self):
        accepted = threading.Semaphore(0)
        port = self.listen(server.PublicHandler, server.PublicListener, accepted)
        idle = self.idle(port, accepted, CAP)
        began = time.monotonic()
        self.assert_busy(ask(port))
        self.assertLess(time.monotonic() - began, SETTINGS["header_s"], "refused only once the idle ones were dropped")
        until = time.monotonic() + SETTINGS["header_s"] + GRACE_S
        for sock in idle:
            self.assertIsNotNone(closed_by(sock, until)[0], "an idle connection kept open")
        self.assertEqual(200, self.answered_soon(port))
        self.assert_said_once(port)

    def test_idle_connections_closed_by_their_client_free_their_places(self):
        """With header_s and wait_s well past GRACE_S, only the clients' own close can free the places in time."""
        accepted = threading.Semaphore(0)
        with mock.patch.dict(load("data/listener.json"), {"header_s": SLOW_S, "wait_s": SLOW_S}):
            port = self.listen(server.PublicHandler, server.PublicListener, accepted)
            idle = self.idle(port, accepted, CAP)
            self.assertEqual(503, ask(port)[0])
            for sock in idle:
                sock.close()
            self.assertEqual(200, self.answered_soon(port))

    def test_a_burst_is_answered_or_refused_and_never_more_at_once_than_the_cap(self):
        lock, entered, release, inside = threading.Lock(), threading.Semaphore(0), threading.Event(), []
        peak = []

        class Held(server.PublicHandler):
            """Holds each request it answers until the test lets them go, counting how many it holds at once."""

            def answer_get(self):
                with lock:
                    inside.append(self)
                    peak.append(len(inside))
                entered.release()
                release.wait(HELD_S)  # past the test's own waits: none is answered among the refusals
                with lock:
                    inside.remove(self)
                super().answer_get()

        port = self.listen(Held, server.PublicListener)
        self.addCleanup(release.set)  # before the listener's cleanups, which wait for the held requests' threads
        answers = []

        def asks():
            try:
                answers.append(ask(port, timeout_s=HELD_S))
            except (OSError, IndexError) as error:  # a reset or a timeout, or no answer: said in this test's failure
                answers.append(error)

        clients = [threading.Thread(target=asks, daemon=True) for _ in range(BURST)]
        for client in clients:
            client.start()
        for _ in range(CAP):
            self.assertTrue(entered.acquire(timeout=GRACE_S), "fewer requests answered than the cap")
        until = time.monotonic() + GRACE_S
        while len(answers) < BURST - CAP and time.monotonic() < until:
            threading.Event().wait(POLL_S)
        self.assertEqual(BURST - CAP, len(answers), "the requests past the cap were not refused at once")
        for answer in list(answers):
            self.assertIsInstance(answer, tuple, "a refused client got no 503")
            self.assert_busy(answer)
        release.set()
        for client in clients:
            client.join(HELD_S)
        self.assertEqual([], [answer for answer in answers if not isinstance(answer, tuple)], "a client got no answer")
        self.assertEqual([200] * CAP + [503] * (BURST - CAP), sorted(status for status, _, _ in answers))
        self.assertEqual(CAP, max(peak))

    def test_a_burst_of_max_connections_fits_the_listen_backlog(self):
        """socketserver listens with a backlog of 5: past it, a burst's further connections were dropped unanswered,
        and their clients tried again a second or more later (macOS's GitHub machine took longer than GRACE_S to refuse
        a burst of BURST), where each should be answered or refused at once. nginx listens with a backlog of 511,
        gunicorn and uvicorn with 2048."""
        for listener_class in (server.PublicListener, dashboard_server.DashboardListener):
            self.assertGreaterEqual(listener_class.request_queue_size, SHIPPED["max_connections"])

    def test_a_place_whose_thread_cannot_be_started_is_free_again(self):
        with mock.patch.dict(load("data/listener.json"), {"max_connections": 1}):
            port = self.listen(server.PublicHandler, server.PublicListener)
            failed = RuntimeError("can't start new thread")
            with mock.patch.object(socketserver.ThreadingMixIn, "process_request", side_effect=failed):
                self.assertEqual(b"", received(port))  # closed without an answer: no thread was there to give one
            self.assertEqual(200, self.answered_soon(port))

    def test_refusals_in_a_row_are_said_once(self):
        accepted = threading.Semaphore(0)
        port = self.listen(server.PublicHandler, server.PublicListener, accepted)
        self.idle(port, accepted, CAP)
        for _ in range(3):
            self.assertEqual(503, ask(port)[0])
        self.assert_said_once(port)
        self.assertIn(f"every {SHIPPED['busy_log_every_s'] // 60} minutes", self.log.getvalue())

    def test_a_refusal_after_busy_log_every_s_is_said_again(self):
        accepted = threading.Semaphore(0)
        slow = {"busy_log_every_s": LATE_S, "header_s": SLOW_S, "wait_s": SLOW_S}  # the idle ones kept till the end
        with mock.patch.dict(load("data/listener.json"), slow):
            port = self.listen(server.PublicHandler, server.PublicListener, accepted)
            self.idle(port, accepted, CAP)
            self.assertEqual(503, ask(port)[0])
            self.assert_said_once(port)
            threading.Event().wait(2 * LATE_S)
            self.assertEqual(503, ask(port)[0])
            until = time.monotonic() + GRACE_S  # the line is written by a thread of its own
            while len(self.log.getvalue().splitlines()) < 2 and time.monotonic() < until:
                threading.Event().wait(POLL_S)
            self.assertEqual(2, len(self.log.getvalue().splitlines()), self.log.getvalue())

    def test_the_dashboard_listener_refuses_with_its_security_headers(self):
        accepted = threading.Semaphore(0)
        port = self.listen(dashboard_server.DashboardHandler, dashboard_server.DashboardListener, accepted)
        self.idle(port, accepted, CAP)
        status, headers, body = ask(port)
        self.assertEqual(503, status)
        for name, value in dashboard_server.settings()["headers"].items():
            self.assertEqual(value, headers.get(name), name)
        self.assertEqual(dashboard_server.settings()["cache_control"], headers.get("Cache-Control"))
        self.assertEqual(str(RETRY_AFTER_S), headers.get("Retry-After"))
        self.assertEqual("close", headers.get("Connection"))
        self.assertEqual(listener_cap.BUSY_BODY.encode(), body)

    def test_the_public_listener_refuses_with_the_headers_of_its_other_answers(self):
        """Its 503 has the headers PublicHandler puts on every answer of its own, from the same place."""
        accepted = threading.Semaphore(0)
        port = self.listen(server.PublicHandler, server.PublicListener, accepted)
        self.idle(port, accepted, CAP)
        _, headers, _ = ask(port)
        for name, value in server.PublicHandler.own_headers(listener_cap.BUSY, listener_cap.TEXT).items():
            self.assertEqual(value, headers.get(name), name)

    def test_server_md_says_the_numbers_the_data_has(self):
        with open(os.path.join(ROOT, "SERVER.md"), encoding="utf-8") as f:
            said = " ".join(f.read().split())
        self.assertIn(f"The public listener answers at most {SHIPPED['max_connections']} connections at once.", said)
        self.assertIn(f"`Retry-After: {SHIPPED['busy_retry_after_s']}`", said)
        self.assertIn("per-client rate limits, set them in the reverse proxy", said)
        for proxy_option in ("`request_buffers`", "`proxy_request_buffering`"):  # a slow upload holds the proxy only
            self.assertIn(proxy_option, said)
        minutes = f"{SHIPPED['header_s'] // 60} for its headers and {SHIPPED['body_most_s'] // 60} for its upload"
        self.assertIn(minutes, said)  # without such a proxy, the most a slow client holds a place
        self.assertNotIn("protocols h1 h2", said)  # HTTP/3 stays on: Caddy 2.11.6 ends a stalled upload over it too
        self.assertIn("Caddy 2.11.6 and newer close an upload that sends nothing for a minute", said)

    def test_the_local_listener_has_no_cap(self):
        accepted = threading.Semaphore(0)
        port = self.listen(server.LocalHandler, server.Listener, accepted)
        self.idle(port, accepted, CAP + 2)
        self.assertEqual(200, http(f"http://{LOCAL_HOST}:{port}/api/health", timeout=GRACE_S)[0])

    def test_serve_caps_the_public_and_dashboard_listeners_and_not_the_local_one(self):
        c = {"port": free_port(), "public_listen": f"{LOCAL_HOST}:{free_port()}"}
        local, public = server.make_listeners(c)
        self.addCleanup(local.server_close)
        self.addCleanup(public.server_close)
        self.assertNotIsInstance(local, listener_cap.Bounded)
        self.assertIsInstance(public, listener_cap.Bounded)
        config.save_user(dashboard_listen=f"{LOCAL_HOST}:{free_port()}", dashboard_url=URL)
        with contextlib.redirect_stdout(io.StringIO()):
            dashboard = dashboard_server.listener(config.load_cfg())
        self.addCleanup(dashboard.server_close)
        self.assertIsInstance(dashboard, listener_cap.Bounded)


if __name__ == "__main__":
    unittest.main()
