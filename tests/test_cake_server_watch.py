"""The watch CakeServer keeps on serve (cake_server.WATCHED): the stacks of its threads go on being taken while
requests come and go, and serve goes on answering, also while a stalled file system holds up their writing; and a serve
that crashed is named by its exit code, with where its threads were.

    python3 -I -m unittest discover -s tests -p test_cake_server_watch.py -v      (from the AgentCake folder)

faulthandler's own watchdog (dump_traceback_later) read serve's threads without the GIL: a request's thread that ended
meanwhile crashed serve on Windows (12/13: test_server_mode.PublicListener and test_doctor_public.SubdomainRoute,
Python 3.11 and 3.14) and left the watchdog spinning on macOS. TheWatch takes the stacks every EVERY_S, so that many of
them meet a request's end. On GitHub's Windows machines the file system stalls now and then (cake_server's module
docstring); where the system has named pipes, a pipe that nobody reads stands in for it: once its buffer is full, every
write to it waits. HeldUp runs the watch in this process, on every system, with a file whose write waits until the test
lets it go on. ACrash runs no serve: its process is a stand-in that ended by itself, or as it was stopped.
"""
import io
import os
import re
import shutil
import signal
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cake_server  # noqa: E402
import serve_watch  # noqa: E402
from cake_server import POLL_S, START_TIMEOUT_S, TAKEN_AT, WRITE_WAIT_S, CakeServer, http, read  # noqa: E402

REQUESTS = 2000
EVERY_S = 0.005
WHILE_ASKED = 10  # the fewest times the stacks are taken while the requests come and go (hundreds, one every EVERY_S)
TAKEN_MEANWHILE = 3  # how many times HeldUp takes the stacks while a write waits
PIPE_READ = 1 << 16  # the most bytes one read of the pipe takes
ACCESS_VIOLATION = 0xC0000005  # Windows' exit code for a process that read memory it may not (an NTSTATUS)
BREAKPOINT = 0x80000003  # and for one that stopped at a breakpoint nothing handled


class NoServe(Exception):
    """Raised where serve would start."""


def taken(text):
    """When the watch took the stacks of serve's threads, by what it wrote (text)."""
    return [float(when) for when in TAKEN_AT.findall(text)]


def drained(reader):
    """What was written to the pipe (its reading end, opened not to wait) since it was last read, all of it; b"" for
    nothing."""
    chunks = []
    while True:
        try:
            chunk = os.read(reader, PIPE_READ)
        except BlockingIOError:  # nothing more yet, from a writer that has it open
            chunk = b""
        if not chunk:  # b"" also when no writer has it open
            return b"".join(chunks)
        chunks.append(chunk)


class TheWatch(unittest.TestCase):
    def asked(self, server):
        """REQUESTS requests to serve, each answered 200; when they began and when they ended (time.time(), the
        watch's clock)."""
        began = time.time()
        for _ in range(REQUESTS):
            self.assertEqual(http(server.public + "/healthz")[0], 200)
        return began, time.time()

    def taken_until_one_after(self, server, ended, written):
        """When the stacks were taken, by what written() returns, as soon as it holds stacks taken after ended; or after
        WRITE_WAIT_S, as a stalled file system holds up their writing a while; or once serve has ended, which writes
        no more (read once more then)."""
        deadline = time.monotonic() + WRITE_WAIT_S
        while True:
            over = server.process.poll() is not None or time.monotonic() >= deadline
            times = taken(written())
            if over or any(when > ended for when in times):
                return times
            time.sleep(POLL_S)

    def assert_taken_while_asked_and_after(self, server, times, began, ended):
        self.assertIsNone(server.process.poll(), "serve still runs")
        self.assertTrue(any(when > ended for when in times), "its threads' stacks are still taken: none taken after "
                        f"the requests was written in {WRITE_WAIT_S} s")
        self.assertGreaterEqual(sum(began <= when <= ended for when in times), WHILE_ASKED,
                                "its threads' stacks were taken while requests came and went")

    def test_serve_and_the_stacks_of_its_threads_go_on_while_requests_come_and_go(self):
        with mock.patch.object(cake_server, "THREADS_EVERY_S", EVERY_S):
            server = CakeServer(trust_lb=False)
        self.addCleanup(server.remove)
        began, ended = self.asked(server)
        times = self.taken_until_one_after(server, ended, lambda: read(server.threads_file()))
        self.assert_taken_while_asked_and_after(server, times, began, ended)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "a named pipe stands in for a stalled file system")
    def test_the_stacks_taken_while_their_writing_is_held_up_are_written_once_it_goes_on(self):
        """The file is a pipe, which nobody reads while the requests come and go; then it is read."""
        folder = tempfile.mkdtemp(prefix="cake-watch-")
        self.addCleanup(shutil.rmtree, folder, True)
        pipe = os.path.join(folder, "threads.txt")
        os.mkfifo(pipe)
        reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)  # a reader there: opening the pipe to write does not wait
        self.addCleanup(os.close, reader)
        self.enterContext(mock.patch.object(CakeServer, "threads_file", lambda server: pipe))
        # threads() would read the pipe until no writer has it open: while serve runs, never
        self.enterContext(mock.patch.object(CakeServer, "threads", lambda server: "in a pipe this test reads"))
        with mock.patch.object(cake_server, "THREADS_EVERY_S", EVERY_S):
            server = CakeServer(trust_lb=False)
        self.addCleanup(server.remove)
        began, ended = self.asked(server)
        written = bytearray()

        def read_on():
            written.extend(drained(reader))
            return written.decode("utf-8", "replace")
        times = self.taken_until_one_after(server, ended, read_on)
        self.assert_taken_while_asked_and_after(server, times, began, ended)

    def test_its_file_is_there_before_serve_runs(self):
        """So that it can be read as soon as serve answers: the watch opens it in serve's process, where a stalled file
        system may hold that up for longer than serve takes to answer."""
        folder = tempfile.mkdtemp(prefix="cake-watch-")
        self.addCleanup(shutil.rmtree, folder, True)
        path, there = os.path.join(folder, "threads.txt"), []

        def run(*args, **kwargs):
            there.append(os.path.isfile(path))
            raise NoServe

        with mock.patch.object(CakeServer, "threads_file", lambda server: path), \
                mock.patch.object(cake_server.subprocess, "Popen", run), self.assertRaises(NoServe):
            CakeServer(trust_lb=False)
        self.assertEqual(there, [True])


class HeldUp(unittest.TestCase):
    """serve_watch.Watch in this process, its threads not started: the test takes the stacks and writes them."""

    def test_the_stacks_are_taken_while_a_write_waits_and_the_next_write_has_every_time_and_the_last(self):
        go_on, written = threading.Event(), []
        self.addCleanup(go_on.set)  # the waiting write ends with the test, whatever happens

        class Stalled:
            """A file whose write waits until go_on is set, as on a stalled file system."""

            def write(self, text):
                written.append(text)
                go_on.wait()

            def flush(self):
                pass

        watch = serve_watch.Watch(None, None)
        self.enterContext(mock.patch.object(serve_watch, "stacks", side_effect=[f"stacks {n}\n" for n in range(
            1 + TAKEN_MEANWHILE)]))  # each time's stacks told apart: the first, then those taken while the write waits
        watch.take_once()
        writer = threading.Thread(target=watch.write_once, args=(Stalled(),), daemon=True)
        writer.start()
        deadline = time.monotonic() + START_TIMEOUT_S
        while not written and time.monotonic() < deadline:
            time.sleep(POLL_S)
        self.assertEqual(len(written), 1, "the first write waits")
        self.assertTrue(written[0].endswith("stacks 0\n"), written[0])
        taking = threading.Thread(target=lambda: [watch.take_once() for _ in range(TAKEN_MEANWHILE)], daemon=True)
        taking.start()
        taking.join(START_TIMEOUT_S)
        self.assertFalse(taking.is_alive(), "the stacks were taken while the write waited")
        go_on.set()
        writer.join(START_TIMEOUT_S)
        self.assertEqual(len(watch.taken), TAKEN_MEANWHILE, "the times taken while the write waited")  # else it waits
        watch.write_once(Stalled())
        self.assertEqual(len(TAKEN_AT.findall(written[1])), TAKEN_MEANWHILE, "a line for every time they were taken")
        self.assertEqual(TAKEN_AT.split(written[1])[-1], f"stacks {TAKEN_MEANWHILE}\n", "then the last stacks")

    def test_its_lines_are_those_cake_server_reads(self):
        self.assertEqual(TAKEN_AT.findall(serve_watch.MARK.format(1765.25) + "Thread"), ["1765.250"])


class ACrash(unittest.TestCase):
    def ended(self, code, windows, stopped=False):
        """A CakeServer whose serve ended with this exit code, on Windows or elsewhere: by itself, or (stopped) only
        as stop() stopped it."""
        server = CakeServer.__new__(CakeServer)
        server.home = server.pages = None
        server.watch = tempfile.mkdtemp(prefix="cake-watch-")
        self.addCleanup(shutil.rmtree, server.watch, True)
        server.process = mock.Mock(returncode=None if stopped else code, stdout=io.StringIO())
        server.process.poll.side_effect = lambda: server.process.returncode

        def communicate(timeout):
            server.process.returncode = code
            return "", None
        server.process.communicate.side_effect = communicate
        patched = mock.patch.object(cake_server, "WINDOWS", windows)
        patched.start()
        self.addCleanup(patched.stop)
        return server

    def test_a_crash_is_an_error_when_its_server_is_removed_named_by_its_exit_code(self):
        for code, windows, named in ((ACCESS_VIOLATION, True, "0xc0000005"), (BREAKPOINT, True, "0x80000003"),
                                     (-signal.SIGSEGV, False, f"signal {signal.SIGSEGV:d}")):
            for stopped in (False, True):
                with self.subTest(code=code, stopped=stopped), self.assertRaisesRegex(RuntimeError, f"crash.*{named}"):
                    self.ended(code, windows, stopped).remove()

    def test_a_serve_that_was_stopped_or_ended_by_itself_is_no_crash(self):
        """terminate() and kill() (stop(), remove()) end it with 1 on Windows and SIGTERM or SIGKILL elsewhere; Ctrl+C
        with 0xC000013A on Windows and SIGINT elsewhere; sys.exit(-1) with 0xFFFFFFFF on Windows. -9 and -1, SIGKILL
        and SIGHUP, are numbers: Windows' signal module names neither."""
        for code, windows in ((0, True), (1, True), (0xC000013A, True), (0xFFFFFFFF, True), (0, False), (75, False),
                              (-signal.SIGTERM, False), (-9, False), (-signal.SIGINT, False), (-1, False)):
            for stopped in (False, True):
                with self.subTest(code=code, windows=windows, stopped=stopped):
                    self.ended(code, windows, stopped).remove()

    def write_threads(self, server, *times):
        """The watch's file of server, holding stacks taken at these times (time.time()), the last ones a thread's."""
        with open(server.threads_file(), "w", encoding="utf-8") as f:
            f.write("".join(serve_watch.MARK.format(when) for when in times))
            f.write("Thread 0x1 'MainThread' (most recent call first):\n")

    def test_its_threads_say_how_it_ended_and_when_they_were_taken(self):
        """At least how long before this they were taken: closing, opening and reading the file take a while, and on a
        stalled file system long."""
        server, now = self.ended(ACCESS_VIOLATION, True), time.time()
        server.started = now - 5
        self.write_threads(server, now - 3)
        said = re.match(r"serve had ended \(exit code 3221225477, 0xc0000005\); 2 s after serve started, taken "
                        r"(\d+\.\d) s before this,\nThread 0x1 ", server.threads())
        self.assertIsNotNone(said, server.threads())
        self.assertGreaterEqual(float(said[1]), 3)

    def test_how_long_serve_had_run_is_counted_from_its_start(self):
        """Not from the first stacks: the watch's file may be opened long after serve started, on a stalled file
        system."""
        server, now = self.ended(ACCESS_VIOLATION, True), time.time()
        server.started = now - 60
        self.write_threads(server, now - 35, now - 1)
        self.assertRegex(server.threads(), r"; 59 s after serve started, taken \d+\.\d s before this,\n")

    def test_stacks_read_as_soon_as_they_were_taken_were_taken_0_s_before(self):
        """Never less: the times written are rounded to the millisecond, and a clock that moves in steps (Windows' 15.6
        ms with Python 3.11 and 3.12) can read the file at the very time it shows for the stacks, or before it."""
        server, now = self.ended(ACCESS_VIOLATION, True), time.time()
        server.started = now - 5
        self.write_threads(server, now + 0.04)
        self.assertRegex(server.threads(), r"; 5 s after serve started, taken 0\.0 s before this,\n")


if __name__ == "__main__":
    unittest.main()
