"""agentcake/warm.py: what the pages' first answers would otherwise wait for, made when `serve` starts, in a thread of
its own: the time zones zoneinfo knows (timezone.warm: listing them opens every file of the database) and the agent and
network lists in use (lists.current). Each is made once a process; without the warm-up the first GET /api/settings
after a start made both, as it names this computer's zone and shows the lists' age.

    python3 -I -m unittest discover -s tests -p test_warm.py -v      (from the AgentCake folder)

A request that needs either while it is being made waits for it rather than making it again (the zones' lock,
timezone._names; the lists' own, lists.current). A failure ends that part only, and what was not made is made by the
first answer that needs it, as before: a failure of the lists' own (lists._read's) is left unprinted to that answer,
which meets it again and says so; any other is printed, as cake.log keeps it. serve starts the warm-up before its
local listener answers.
"""
import io
import os
import sys
import threading
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from agentcake import server, timezone, warm  # noqa: E402
from agentcake.detect import lists  # noqa: E402

WAIT_S = 10  # how long a test waits for the warm-up's thread: far longer than it takes


class WarmUp(unittest.TestCase):
    def test_start_lists_the_zones_then_reads_the_lists_in_a_thread_of_its_own(self):
        listing, done, made = threading.Event(), threading.Event(), []

        def zones():
            made.append(("zones", threading.current_thread()))
            listing.wait(WAIT_S)

        def lists_in_use():
            made.append(("lists", threading.current_thread()))
            done.set()

        with mock.patch.object(timezone, "warm", side_effect=zones), \
                mock.patch.object(lists, "current", side_effect=lists_in_use):
            thread = warm.start()  # back at once: the zones are still being listed
            self.assertFalse(done.is_set())
            listing.set()
            thread.join(WAIT_S)
        self.assertEqual([name for name, _ in made], ["zones", "lists"])
        self.assertEqual({made[0][1], made[1][1]}, {thread})
        self.assertIsNot(thread, threading.current_thread())
        self.assertTrue(thread.daemon)  # it never holds serve's end up

    def test_an_unforeseen_failure_is_printed_and_the_lists_are_still_read(self):
        printed = io.StringIO()
        with mock.patch.object(timezone, "warm", side_effect=RuntimeError("no zone database")), \
                mock.patch.object(lists, "current") as current, redirect_stderr(printed):
            warm.start().join(WAIT_S)
        current.assert_called_once_with()
        self.assertIn("RuntimeError: no zone database", printed.getvalue())

    def test_the_lists_own_failure_is_left_unprinted_to_the_first_answer(self):
        for failure in (lists.ListsError("lists: not a list"), PermissionError("lists: permission denied"),
                        MemoryError()):
            with self.subTest(failure=failure), mock.patch.object(timezone, "warm") as zones, \
                    mock.patch.object(lists, "current", side_effect=failure) as current, \
                    redirect_stderr(io.StringIO()) as printed:
                warm.start().join(WAIT_S)
                zones.assert_called_once_with()
                current.assert_called_once_with()
                self.assertEqual(printed.getvalue(), "")

    def test_timezone_warm_lists_the_zones_once_for_the_process(self):
        timezone._listed.cache_clear()
        self.addCleanup(timezone._listed.cache_clear)
        timezone.warm()
        self.assertEqual(timezone._listed.cache_info().currsize, 1)
        with mock.patch("zoneinfo.available_timezones", side_effect=AssertionError("listed again")):
            self.assertTrue(timezone.known("Asia/Tokyo"))

    def test_a_call_during_the_warm_up_waits_for_its_listing(self):
        """known() while the warm-up lists the zones waits on the lock and takes its listing: the zones are listed
        once. The listing goes on until the other call waits on the lock, or lists itself (what this test catches)."""
        calls, entered, second, found = [], threading.Event(), threading.Event(), []
        lock = threading.Lock()

        class Watched:  # the lock, saying when a second call waits on it
            def __enter__(self):
                if entered.is_set():
                    second.set()
                return lock.__enter__()

            def __exit__(self, *failure):
                return lock.__exit__(*failure)

        def listing():
            calls.append(threading.current_thread())
            if len(calls) == 1:
                entered.set()
                second.wait(WAIT_S)
            else:
                second.set()
            return {"Asia/Tokyo"}

        timezone._listed.cache_clear()
        self.addCleanup(timezone._listed.cache_clear)
        with mock.patch.object(timezone, "_LISTING", Watched(), create=True), \
                mock.patch("zoneinfo.available_timezones", side_effect=listing), mock.patch.object(lists, "current"):
            thread = warm.start()
            self.assertTrue(entered.wait(WAIT_S))
            asking = threading.Thread(target=lambda: found.append(timezone.known("Asia/Tokyo")))
            asking.start()
            asking.join(WAIT_S)
            thread.join(WAIT_S)
        self.assertEqual((found, calls), ([True], [thread]))


class Serve(unittest.TestCase):
    def test_serve_starts_the_warm_up_before_its_local_listener_answers(self):
        class Started(Exception):
            pass
        local = mock.Mock()
        with mock.patch.object(server.process_memory, "settle"), \
                mock.patch.object(server, "ensure_cfg", return_value={"port": 1, "health_timeout_s": 1}), \
                mock.patch.object(server, "make_listeners", return_value=(local, None)), \
                mock.patch("agentcake.dashboard_server.listener", return_value=None), \
                mock.patch.object(server, "stop_on_signals"), mock.patch.object(server.stop_api, "when_asked"), \
                mock.patch.object(server, "text", return_value=""), mock.patch.object(server, "base_url"), \
                mock.patch.object(server.paths, "home"), redirect_stdout(io.StringIO()), \
                mock.patch.object(server.maintenance, "start"), mock.patch.object(server.updates, "start"), \
                mock.patch.object(server.warm, "start", side_effect=Started), redirect_stderr(io.StringIO()):
            with self.assertRaises(Started):
                server._serve()
        local.serve_forever.assert_not_called()


if __name__ == "__main__":
    unittest.main()
