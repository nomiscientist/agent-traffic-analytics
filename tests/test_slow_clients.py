"""agentcake/slow_clients.py: Deadline with its clock and its connection stood in, so that each deadline is checked
exactly (test_server_slow_clients.py times real slow clients, which a busy machine answers late); Sender; and TooSlow,
which both raise for a client too slow, and only for one.

    python3 -I -m unittest discover -s tests -p test_slow_clients.py -v
"""
import io
import unittest
from unittest import mock

from agentcake import slow_clients

WAIT_S = 60  # the connection's own timeout in these tests, as data/listener.json's wait_s
START = 1000.0  # where the stood-in clock starts


class Connection:
    """A connection whose recv_into() fills a buffer with up to `chunk` bytes and moves the clock `step_s`, as a client
    that sends `chunk` bytes every `step_s` seconds would; it records each timeout set on it."""

    def __init__(self, clock, chunk, step_s):
        self.clock, self.chunk, self.step_s = clock, chunk, step_s
        self.timeouts, self.reads = [], 0

    def settimeout(self, seconds):
        self.timeouts.append(seconds)

    def recv_into(self, buffer):
        self.clock[0] += self.step_s
        self.reads += 1
        count = min(self.chunk, len(buffer))
        buffer[:count] = b"x" * count
        return count


class DeadlineByItsClock(unittest.TestCase):
    def reader(self, chunk=1, step_s=0.0, wait_s=WAIT_S):
        """A Deadline on a Connection, with the module's clock the Connection's while the test runs."""
        clock = [START]
        patcher = mock.patch.object(slow_clients, "monotonic", lambda: clock[0])
        patcher.start()
        self.addCleanup(patcher.stop)
        connection = Connection(clock, chunk, step_s)
        return slow_clients.Deadline(connection, wait_s), connection, clock

    def test_each_read_of_the_headers_waits_only_what_is_left_of_header_s(self):
        reader, connection, _ = self.reader(step_s=20)
        reader.begin(50)
        for _ in range(3):
            reader.read(1)
        self.assertEqual(connection.timeouts, [50, WAIT_S, 30, WAIT_S, 10, WAIT_S])  # and wait_s again after each

    def test_a_read_due_past_the_header_deadline_raises_without_reading(self):
        reader, connection, clock = self.reader()
        reader.begin(50)
        clock[0] = START + 50
        with self.assertRaises(slow_clients.TooSlow):
            reader.read(1)
        self.assertEqual(connection.reads, 0)

    def test_a_read_whose_wait_runs_out_raises_too_slow(self):
        """The socket's own timeout (wait_s, or what is left of the deadline) is the client's too."""
        reader, connection, _ = self.reader()
        connection.recv_into = mock.Mock(side_effect=TimeoutError("timed out"))
        reader.begin(50)
        with self.assertRaises(slow_clients.TooSlow):
            reader.read(1)
        self.assertEqual(connection.timeouts, [50, WAIT_S])  # and the timeout set back

    def test_headers_sent_a_byte_at_a_time_are_due_whole_within_header_s(self):
        """A byte every 5 s is well within wait_s, so only the deadline for the headers as a whole stops it: after
        ten bytes, 50 s."""
        reader, connection, _ = self.reader(step_s=5)
        reader.begin(50)
        with self.assertRaises(slow_clients.TooSlow):
            for _ in range(100):
                reader.read(1)
        self.assertEqual(connection.reads, 10)

    def test_no_wait_is_longer_than_wait_s(self):
        reader, connection, _ = self.reader(wait_s=10)
        reader.begin(50)
        reader.read(1)
        self.assertEqual(connection.timeouts, [10, 10])

    def test_before_begin_a_read_waits_wait_s(self):
        reader, connection, _ = self.reader()
        reader.read(1)
        self.assertEqual(connection.timeouts, [WAIT_S, WAIT_S])

    def test_a_body_deadline_moves_a_second_later_for_every_rate_bytes_read(self):
        """1,000 bytes at 500 a second buy 2 s: a read 61 s after the body began still has 1 s."""
        reader, connection, clock = self.reader(chunk=1000)
        reader.begin(60, 500)
        reader.read(1000)
        clock[0] = START + 61
        reader.read(1)
        self.assertEqual(connection.timeouts[-2:], [1, WAIT_S])

    def test_a_body_at_the_rate_is_read_whole(self):
        """500 bytes every second for 200 s, 100,000 bytes, is never late, though it takes over three times the 60 s.
        Read as server.py reads a body: through a BufferedReader, which reads until it has them all."""
        reader, connection, _ = self.reader(chunk=500, step_s=1)
        reader.begin(60, 500)
        self.assertEqual(len(io.BufferedReader(reader).read(100_000)), 100_000)
        self.assertEqual(connection.reads, 200)

    def test_a_body_below_the_rate_falls_behind_and_raises(self):
        """100 bytes a second, a fifth of the rate, gains 0.2 s a second: the deadline is reached at 75 s, when 7,500
        bytes have bought 15 s more than the 60."""
        reader, connection, _ = self.reader(chunk=100, step_s=1)
        reader.begin(60, 500)
        with self.assertRaises(slow_clients.TooSlow):
            io.BufferedReader(reader).read(100_000)
        self.assertEqual(connection.reads, 75)

    def test_a_body_deadline_moves_no_later_than_most(self):
        """On a listener that faces the internet a body is due within body_most_s whatever its pace: Caddy's read_body
        bounds a request's whole time so (Go's ReadTimeout), and Apache httpd's RequestReadTimeout extends a time with
        the rate up to a most of its own (header=20-40,MinRate=500). 500 bytes a second, at the rate, which reads
        100,000 bytes whole without it, is cut off at 120 s."""
        reader, connection, _ = self.reader(chunk=500, step_s=1)
        reader.begin(60, 500, 120)
        with self.assertRaises(slow_clients.TooSlow):
            io.BufferedReader(reader).read(100_000)
        self.assertEqual(connection.reads, 120)

    def test_begin_starts_a_new_deadline_and_forgets_the_bytes_read_before(self):
        """The headers' bytes buy the body no time."""
        reader, connection, clock = self.reader(chunk=1000)
        reader.begin(60)
        reader.read(1000)
        reader.begin(60, 500)
        clock[0] = START + 59
        reader.read(1)
        self.assertEqual(connection.timeouts[-2:], [1, WAIT_S])


class SenderAndTooSlow(unittest.TestCase):
    def test_too_slow_is_a_timeout_error(self):
        """So that http.server drops a client too slow with its request line or headers as it drops any timed-out read
        (BaseHTTPRequestHandler.handle_one_request catches TimeoutError)."""
        self.assertTrue(issubclass(slow_clients.TooSlow, TimeoutError))

    def test_an_answer_goes_out_whole_in_one_sendall(self):
        connection = mock.Mock(spec=["sendall", "fileno"])
        sender = slow_clients.Sender(connection)
        self.assertEqual((sender.write(b"answer"), sender.write(memoryview(b"more"))), (6, 4))
        self.assertEqual([c.args[0] for c in connection.sendall.call_args_list], [b"answer", memoryview(b"more")])

    def test_an_answer_the_client_does_not_take_within_wait_s_raises_too_slow(self):
        connection = mock.Mock(spec=["sendall", "fileno"])
        connection.sendall.side_effect = TimeoutError("timed out")
        with self.assertRaises(slow_clients.TooSlow):
            slow_clients.Sender(connection).write(b"answer")

    def test_a_client_gone_stays_a_connection_error(self):
        connection = mock.Mock(spec=["sendall", "fileno"])
        connection.sendall.side_effect = ConnectionResetError("reset")
        with self.assertRaises(ConnectionResetError):
            slow_clients.Sender(connection).write(b"answer")


if __name__ == "__main__":
    unittest.main()
