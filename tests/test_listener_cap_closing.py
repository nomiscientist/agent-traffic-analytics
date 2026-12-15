"""A connection the capped listener refuses is closed in stages: agentcake/listener_cap.py (test_listener_cap.py tests
the cap itself, and has the setup these tests share).

    python3 -I -m unittest discover -s tests -p test_listener_cap_closing.py -v      (from the AgentCake folder)

What the refused client sends is read until it closes, so that a request is not answered with a reset (RFC 9112 9.6):
all that has arrived on each turn of the listener's loop, an upload sent at once in one turn, and no more than
linger_turn_bytes, so that a client that keeps sending holds up the loop no longer, and all of them at most every
linger_sweep_s, so that a flood's refusals don't each read all those that wait. At most busy_closing_most refused
connections wait to close, as many as a burst refuses: one closed before its client's request arrived would answer it
with a reset, and the client could lose its 503.
"""
import os
import socket
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cake_server import POLL_S  # noqa: E402
from test_listener_cap import (CAP, HEALTH, LATE_S, READ_BYTES, RESETS, SLOW_S, Listening, parsed,  # noqa: E402
                               read_to_end, reset_by_listener)
from test_server_slow_clients import GRACE_S  # noqa: E402
from agentcake import config, listener_cap, server  # noqa: E402
from agentcake.config import LOCAL_HOST  # noqa: E402
from agentcake.datafiles import load  # noqa: E402


class Arrived:
    """A refused connection's socket as the listener's loop reads it, without waiting: `arrived` bytes its client has
    sent, then nothing more yet (BlockingIOError), or the end of its stream once `closed`."""

    def __init__(self, arrived, closed=False):
        self.left, self.closed = arrived, closed

    def recv(self, size):
        if not self.left:
            if self.closed:
                return b""
            raise BlockingIOError
        count = min(size, self.left)
        self.left -= count
        return bytes(count)


class Closing(Listening):
    def test_a_refused_connection_reads_what_its_client_sends_until_it_closes(self):
        """RFC 9112 9.6: closed at once, a refused connection answers what its client sends next with a reset, and on
        Windows a reset drops an answer the client has not read yet (these tests' 503s went missing there). The
        listener closes its sending half, then reads and drops what the client sends until it closes."""
        accepted = threading.Semaphore(0)
        port = self.listen(server.PublicHandler, server.PublicListener, accepted)
        self.idle(port, accepted, CAP)
        self.assertFalse(reset_by_listener(self.refused_open(port)), "a refused connection was reset")

    def test_a_refused_connection_whose_client_keeps_it_open_is_closed_after_linger_s(self):
        accepted = threading.Semaphore(0)
        with mock.patch.dict(load("data/listener.json"), {"linger_s": LATE_S}):
            port = self.listen(server.PublicHandler, server.PublicListener, accepted)
            self.idle(port, accepted, CAP)
            sock = self.refused_open(port)
            threading.Event().wait(LATE_S + 3 * POLL_S)  # linger_s, then a turn of the listener's loop
            self.assertTrue(reset_by_listener(sock), "a refused connection kept open past linger_s")

    def test_a_refused_upload_that_has_arrived_is_read_on_one_turn(self):
        """Read linger_read_bytes on each turn of the loop, a refused upload of public_max_body_bytes that arrived at
        once (a proxy passes one on so, once read whole) was still unread after linger_s, and closed so, reset: the
        turns come every poll_interval, half a second by default. Now all that has arrived is read on one turn, and a
        client that has closed its end is closed on that turn too."""
        settings, upload = load("data/listener.json"), config.DEFAULTS["public_max_body_bytes"] + READ_BYTES
        self.assertGreaterEqual(settings["linger_turn_bytes"], upload, "a refused upload is read on one turn")
        for closed in (False, True):
            with self.subTest(closed=closed):
                connection = Arrived(upload, closed)
                self.assertEqual(closed, listener_cap.ended(connection))
                self.assertEqual(0, connection.left)

    def test_a_client_that_keeps_sending_holds_up_the_loop_for_linger_turn_bytes_at_most(self):
        settings = load("data/listener.json")
        connection = Arrived(10 * settings["linger_turn_bytes"])
        self.assertFalse(listener_cap.ended(connection))
        self.assertEqual(9 * settings["linger_turn_bytes"], connection.left)

    def test_a_refusal_does_not_read_every_refused_connection_that_waits_to_close(self):
        """service_actions follows each connection the listener takes: had it read every refused connection that
        waits to close each time, each refusal of a flood would cost as many reads as wait. It reads them all at most
        every linger_sweep_s (here longer than the test), and one only when it is closed (past busy_closing_most, or
        its linger_s passed: neither here)."""
        accepted, refusals = threading.Semaphore(0), CAP
        with mock.patch.dict(load("data/listener.json"), {"linger_sweep_s": SLOW_S}):
            port = self.listen(server.PublicHandler, server.PublicListener, accepted)
            self.idle(port, accepted, CAP)
            with mock.patch.object(listener_cap, "ended", wraps=listener_cap.ended) as reads:
                for _ in range(refusals):
                    self.refused_open(port)
                threading.Event().wait(3 * POLL_S)  # a few turns of the listener's loop
            self.assertEqual(0, reads.call_count, "a turn read the refused connections that wait to close")

    def test_at_most_busy_closing_most_refused_connections_wait_to_close(self):
        """Past busy_closing_most, the refused connection that has waited longest is closed, so that the open ones
        held by the listener stay bounded. A bound of its own, not max_connections, and a few, each read for a while."""
        accepted, most = threading.Semaphore(0), CAP + 2
        with mock.patch.dict(load("data/listener.json"), {"busy_closing_most": most}):
            port = self.listen(server.PublicHandler, server.PublicListener, accepted)
            self.idle(port, accepted, CAP)
            refused = [self.refused_open(port) for _ in range(most + 2)]
            self.assertEqual([True, True] + [False] * most, [reset_by_listener(sock) for sock in refused])

    def test_a_refused_client_whose_request_comes_late_in_a_burst_still_reads_its_503(self):
        """A burst's refused client may send its request after the next refusals (its thread not run yet). Once
        max_connections refused connections waited to close, the oldest was closed before that request arrived: a
        reset answered it, which can drop the 503 unread (Windows drops what it has not read yet; a later read fails
        here, and the burst test lost a 503 so on Windows' GitHub machine)."""
        accepted = threading.Semaphore(0)
        port = self.listen(server.PublicHandler, server.PublicListener, accepted)
        self.idle(port, accepted, CAP)
        late = socket.create_connection((LOCAL_HOST, port), timeout=GRACE_S)
        self.addCleanup(late.close)
        for _ in range(CAP):
            self.refused_open(port)  # refused after it: more than max_connections refused connections in all
        late.sendall(HEALTH)
        threading.Event().wait(LATE_S)  # a reset to the request, had its connection been closed, is back by now
        # Linux gives the 503 and the end of the stream that came before a reset, and keeps the reset as the error
        self.assertEqual(0, late.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR), "the late request got a reset")
        try:
            answer = read_to_end(late)
        except RESETS:
            answer = b""
        self.assertTrue(answer, "the late request was answered with a reset, its 503 lost")
        self.assert_busy(parsed(answer))


if __name__ == "__main__":
    unittest.main()
