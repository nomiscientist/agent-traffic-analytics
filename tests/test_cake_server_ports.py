"""tests/cake_server.py starts `agentcake serve` on ports free_port() found and then let go: another socket may take
one before serve binds it (a client's ephemeral port, another server), and the two ports it finds one after the other
may be the same. serve then ends with the bind's error (GitHub's ubuntu 3.11 on 12/7: Errno 98 on the public listener
of test_edge_api.BothListeners). The helper starts it again on other ports, a few times at most. A request waits
ASK_S at most while serve comes up: the socket that took the port may take it and answer nothing. A serve that does
not answer in time is named with where its threads were (GitHub's Windows machines, 12/7).

    python3 -I -m unittest discover -s tests -p test_cake_server_ports.py -v   (from the AgentCake folder)
"""
import errno
import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cake_home  # noqa: E402
import cake_server  # noqa: E402


def setUpModule():
    cake_home.scratch(unittest.addModuleCleanup)


class PortTakenFirst(unittest.TestCase):
    def held_port(self):
        """A port of 127.0.0.1 that another socket listens on until the test ends."""
        holder = socket.socket()
        self.addCleanup(holder.close)
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        return holder.getsockname()[1]

    def ports_from(self, first):
        """free_port() giving first's ports in order, then those the real one finds; a request to a port another
        socket holds waits less than ASK_S, so that the tries take less time."""
        first, real = list(first), cake_server.free_port
        self.enterContext(mock.patch.object(cake_server, "ASK_S", 0.5))
        return mock.patch.object(cake_server, "free_port", side_effect=lambda: first.pop(0) if first else real())

    def assert_up(self, server):
        self.assertEqual(cake_server.http(server.public + "/healthz")[0], 200)
        self.assertEqual(cake_server.http(server.local + "/api/health")[0], 200)

    def test_a_port_another_socket_took_first_is_left_for_other_ports(self):
        taken = self.held_port()
        with self.ports_from([cake_server.free_port(), taken]):  # the public listener's, as on GitHub
            server = cake_server.CakeServer(trust_lb=True)
        self.addCleanup(server.remove)
        self.assertNotEqual(server.public_port, taken)
        self.assert_up(server)

    def test_the_same_port_found_twice_is_left_for_other_ports(self):
        """The port that the public listener is to bind is held by the local listener of the same serve."""
        port = cake_server.free_port()
        with self.ports_from([port, port]):
            server = cake_server.CakeServer(trust_lb=True)
        self.addCleanup(server.remove)
        self.assertNotEqual(server.local_port, server.public_port)
        self.assert_up(server)

    def test_a_port_taken_every_time_ends_the_start_after_a_few_with_the_binds_error(self):
        taken = self.held_port()
        ports = []
        for _ in range(cake_server.START_ATTEMPTS):
            ports += [cake_server.free_port(), taken]
        with self.ports_from(ports) as found, self.assertRaises(cake_server.PortTaken) as stopped:
            cake_server.CakeServer(trust_lb=True)
        self.assertEqual(found.call_count, 2 * cake_server.START_ATTEMPTS)
        self.assertIn(f"[Errno {errno.EADDRINUSE}]" if os.name != "nt" else "[WinError ", str(stopped.exception))


class WhereItsThreadsWere(unittest.TestCase):
    """CakeServer.threads(): the stacks of serve's threads, which its watch takes every THREADS_EVERY_S, with how
    long after serve started and how long before this they were taken."""

    def test_they_are_written_while_serve_runs(self):
        """Waiting WRITE_WAIT_S at most: a stalled file system holds up their writing a while."""
        server = cake_server.CakeServer(trust_lb=True)
        self.addCleanup(server.remove)
        deadline = time.monotonic() + cake_server.WRITE_WAIT_S
        while "serve_forever" not in server.threads() and time.monotonic() < deadline and server.process.poll() is None:
            time.sleep(cake_server.POLL_S)
        self.assertRegex(server.threads(), r"^\d+ s after serve started, taken \d+\.\d s before this,\n")
        self.assertIn("serve_forever", server.threads())

    def test_a_serve_that_never_answers_names_where_its_threads_were(self):
        """Once its watch has written them, WRITE_WAIT_S at most: a stalled file system holds up their writing a
        while, and the error names those written when it is made."""
        folder = tempfile.mkdtemp(prefix="agentcake-stuck-")
        self.addCleanup(shutil.rmtree, folder, True)
        stuck = os.path.join(folder, "stuck.py")
        with open(stuck, "w", encoding="utf-8") as f:  # in place of __main__.py: it never listens, and it lives past
            # the test's waits, a stalled file system's too (WRITE_WAIT_S), then ends by itself if nothing stopped it
            f.write(f"import time\ntime.sleep({cake_server.WRITE_WAIT_S + 60})\n")
        threads = cake_server.CakeServer.threads

        def written(server):
            deadline = time.monotonic() + cake_server.WRITE_WAIT_S
            while "stuck.py" not in threads(server) and time.monotonic() < deadline and server.process.poll() is None:
                time.sleep(cake_server.POLL_S)
            return threads(server)

        with mock.patch.object(cake_server, "MAIN", stuck), mock.patch.object(cake_server, "START_WAIT_S", 3), \
                mock.patch.object(cake_server.CakeServer, "threads", written), \
                self.assertRaises(RuntimeError) as stopped:
            cake_server.CakeServer(trust_lb=True)
        self.assertIn("did not answer within 3 s (the last try: ", str(stopped.exception))
        self.assertRegex(str(stopped.exception),
                         r"Where its threads were: \d+ s after serve started, taken \d+\.\d s before this,\n(?s:.*)"
                         r"stuck\.py")


class WhatEndedIt(unittest.TestCase):
    """serve_exited(): the error for a serve that ended by itself, by the last line of what it printed."""

    def test_a_bind_to_an_address_in_use_is_a_port_taken(self):
        for last in (f"OSError: [Errno {errno.EADDRINUSE}] Address already in use",
                     "OSError: [WinError 10048] Only one usage of each socket address (protocol/network address/port) "
                     "is normally permitted",
                     "PermissionError: [WinError 10013] An attempt was made to access a socket in a way forbidden by "
                     "its access permissions"):
            with self.subTest(last=last):
                error = cake_server.serve_exited(f"Traceback (most recent call last):\n  ...\n{last}\n")
                self.assertIsInstance(error, cake_server.PortTaken)
                self.assertIn(last, str(error))

    def test_any_other_end_is_not_tried_again(self):
        for output in ("sqlite3.OperationalError: database is locked\n",
                       f"[Errno {errno.EADDRINUSE}] said earlier\nValueError: path_prefix must start with /\n", ""):
            with self.subTest(output=output):
                error = cake_server.serve_exited(output)
                self.assertNotIsInstance(error, cake_server.PortTaken)
                self.assertIsInstance(error, RuntimeError)


if __name__ == "__main__":
    unittest.main()
