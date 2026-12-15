"""While a server has no city database yet, a failed download is tried again soon: agentcake/updates.py.

    python3 -I -m unittest discover -s tests -p test_updates_retry.py -v      (from the AgentCake folder)

Until the first city database is downloaded, every visitor's country is Not set, so a failed first download does not
wait the 20 hours a failed monthly update waits: it is tried again after missing_retry's first_s, then factor times as
long after each failure in a row, never longer than most_s (sources.json "update" -> "auto"), each counted from when
the failed try ended, restarts included, and the check thread wakes for that try instead of waiting a day, never sooner
than least_s. A download that leaves no database to read is such a failure, and a check that fails before it records
anything waits a day. These quick failures warn once they span retry_after_s, as two failed daily ones did. Once a
database exists, the monthly rhythm stays: a failed update of it waits retry_after_s, and the database in use stays.
Fake downloads stand in for the network, as in test_updates.py.
"""
import contextlib
import datetime
import io
import os
import shutil
import sys
import unittest
import weakref
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import geo_fixtures  # noqa: E402
from test_updates import (AUTO, BUNDLED_BUILT, DAY, EVERY, RETRY, SERVER, ScratchHome,  # noqa: E402
                          unreachable_places)
from agentcake import geoip, updates  # noqa: E402
from agentcake.units import S_PER_HOUR, S_PER_MIN  # noqa: E402

BACKOFF = AUTO["missing_retry"]
FIRST = datetime.timedelta(seconds=BACKOFF["first_s"])
SECOND = datetime.timedelta(seconds=1)
TRY_S = 360  # how long a failed try takes in the tests that time it: a download and minutes of converting


def expected_waits(count):
    """The waits after count failures in a row: first_s, then factor times the last, never more than most_s."""
    waits, wait = [], BACKOFF["first_s"]
    for _ in range(count):
        waits.append(wait)
        wait = min(wait * BACKOFF["factor"], BACKOFF["most_s"])
    return waits


def read_by_066(state):
    """Whether 0.6.6 reads a record as its own (its updates._as_written, which keeps what it does not know)."""
    failures, marks, last = state.get("failures", 0), state.get("parts", {}), state.get("last")
    return (type(failures) is int and failures >= 0 and isinstance(marks, dict)
            and all(isinstance(mark, dict) and all(updates._time(mark[key]) for key in updates.MARKS if key in mark)
                    for mark in marks.values())
            and (last is None or isinstance(last, dict) and updates._time(last.get("at")) is not None
                 and last.get("how") in (updates.AUTO, updates.MANUAL) and isinstance(last.get("ok"), bool)
                 and isinstance(last.get("parts"), dict) and "error" in last
                 and (last["error"] is None or isinstance(last["error"], str))))


def remove_database(test):
    """The city database gone again. geoip keeps the database it opened, its files mapped (mmap), and Windows removes
    no file that is mapped (WinError 32): geoip lets it go first, as when its folder is gone, and nothing else holds
    it, so that its maps close."""
    kept = geoip._OPENED.pop(geoip.user_folder(), None)
    held = weakref.ref(kept.found) if kept is not None and isinstance(kept.found, geoip.Database) else None
    del kept
    test.assertTrue(held is None or held() is None, "the database is still held, its files mapped")
    shutil.rmtree(geoip.user_folder())


def timed(seconds):
    """A try that takes seconds by the clock updates counts it with."""
    return mock.patch.object(updates, "monotonic", side_effect=[0.0, float(seconds)])


def recorded_wait():
    return updates.read_state()["parts"][updates.PLACES]["retry_s"]


class FirstDownload(ScratchHome):
    def fail_download(self, c, at):
        record = updates.run(updates.AUTO, c, at, [updates.PLACES], self.fetchers(places_fetch=unreachable_places))
        self.assertEqual(record["parts"], {updates.PLACES: updates.FAILED})

    def assert_due_after(self, c, failed, wait):
        """The city database is not due a second before failed + wait, and is due then."""
        moment = failed + datetime.timedelta(seconds=wait)
        self.assertNotIn(updates.PLACES, updates.due(c, moment - SECOND), wait)
        self.assertIn(updates.PLACES, updates.due(c, moment), wait)

    def rewrite_wait(self, value):
        state = updates.read_state()
        state["parts"][updates.PLACES]["retry_s"] = value
        updates._write_state(state)

    def test_the_settings_start_small_grow_and_are_capped(self):
        self.assertLess(0, BACKOFF["least_s"])
        self.assertLess(BACKOFF["least_s"], BACKOFF["first_s"])
        self.assertLess(BACKOFF["first_s"], BACKOFF["most_s"])
        self.assertGreater(BACKOFF["factor"], 1)
        self.assertLess(BACKOFF["most_s"], AUTO["retry_after_s"])

    @geo_fixtures.server_only
    def test_a_failed_first_download_is_due_again_after_the_first_wait(self):
        c, failed = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.fail_download(c, failed)
        self.assert_due_after(c, failed, BACKOFF["first_s"])

    @geo_fixtures.server_only
    def test_each_failure_in_a_row_waits_longer_up_to_the_most(self):
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        waits = expected_waits(12)
        self.assertEqual(BACKOFF["most_s"], waits[-1])  # the cap is reached within these
        for wait in waits:
            self.fail_download(c, at)
            self.assert_due_after(c, at, wait)
            at += datetime.timedelta(seconds=wait)

    @geo_fixtures.server_only
    def test_a_success_starts_the_waits_again(self):
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        for wait in expected_waits(3):
            self.fail_download(c, at)
            at += datetime.timedelta(seconds=wait)
        record = updates.run(updates.AUTO, c, at, [updates.PLACES], self.fetchers())
        self.assertEqual(record["parts"], {updates.PLACES: updates.UPDATED})
        remove_database(self)  # the next failure waits first_s
        self.assertIn(updates.PLACES, updates.due(c, at + SECOND))
        self.fail_download(c, at + SECOND)
        self.assert_due_after(c, at + SECOND, BACKOFF["first_s"])

    @geo_fixtures.server_only
    def test_once_a_database_exists_a_failed_update_waits_as_before(self):
        geo_fixtures.install(geoip.user_folder())  # downloaded at geo_fixtures.NOW
        c, failed = self.cfg(**SERVER), geo_fixtures.NOW + EVERY
        self.fail_download(c, failed)
        self.assertIsNotNone(geoip.database())  # the one in use stays
        self.assertNotIn(updates.PLACES, updates.due(c, failed + RETRY - SECOND))
        self.assertIn(updates.PLACES, updates.due(c, failed + RETRY))
        self.assertIsNone(updates.sooner_s(c, failed + FIRST))  # the daily checks see to it

    @geo_fixtures.server_only
    def test_a_child_that_ended_badly_waits_as_a_failed_download_from_when_it_ended(self):
        c, began = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        with timed(TRY_S):
            record = updates.check(c, began, lambda parts: [sys.executable, "-I", "-c", "raise SystemExit(3)"])
        self.assertEqual(record["parts"], {updates.PLACES: updates.FAILED})
        self.assert_due_after(c, began + datetime.timedelta(seconds=TRY_S), BACKOFF["first_s"])

    @geo_fixtures.server_only
    def test_the_wait_counts_from_when_the_failed_try_ended(self):
        """A try that took longer than its wait (a whole download, minutes of converting, then a failure) is not
        tried again at once."""
        c, began = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        with timed(TRY_S):
            self.fail_download(c, began)
        self.assert_due_after(c, began + datetime.timedelta(seconds=TRY_S), BACKOFF["first_s"])
        self.assertEqual(began.isoformat(), updates.status(c)["last"]["at"])  # the run is still said when it began

    @geo_fixtures.server_only
    def test_a_download_that_leaves_no_database_to_read_is_a_failure_and_waits(self):
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        with mock.patch.object(geoip, "database", return_value=None):  # swapped in, yet not readable here
            record = updates.run(updates.AUTO, c, at, [updates.PLACES], self.fetchers())
            self.assertEqual(record["parts"], {updates.PLACES: updates.FAILED})
            self.assertIn("can't be read", record["error"])
            self.assertEqual(BACKOFF["first_s"], recorded_wait())
            self.assert_due_after(c, at, BACKOFF["first_s"])

    @geo_fixtures.server_only
    def test_the_record_is_one_older_releases_read(self):
        c, failed = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.fail_download(c, failed)
        self.fail_download(c, failed + FIRST)
        state = updates.read_state()
        self.assertTrue(read_by_066(state), state)
        self.assertEqual({"failed_at", "retry_s"}, set(state["parts"][updates.PLACES]))
        self.assertEqual(BACKOFF["first_s"] * BACKOFF["factor"], recorded_wait())

    @geo_fixtures.server_only
    def test_a_failure_recorded_without_a_wait_waits_first_s_and_so_does_the_next(self):
        """By 0.6.6, or while a database was there: it counts as following nothing."""
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.fail_download(c, at)
        state = updates.read_state()
        del state["parts"][updates.PLACES]["retry_s"]
        updates._write_state(state)
        self.assert_due_after(c, at, BACKOFF["first_s"])
        for wait in (BACKOFF["first_s"], BACKOFF["first_s"] * BACKOFF["factor"]):
            at += FIRST
            self.fail_download(c, at)
            self.assertEqual(wait, recorded_wait())

    @geo_fixtures.server_only
    def test_a_wait_of_another_type_is_no_record_at_all(self):
        c, failed = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.fail_download(c, failed)
        for value in ("300", -1, True, None, float("inf"), float("nan")):
            self.rewrite_wait(value)
            self.assertEqual({}, updates.read_state(), value)
            self.fail_download(c, failed)

    @geo_fixtures.server_only
    def test_a_recorded_wait_past_most_s_waits_most_s(self):
        c, failed = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.fail_download(c, failed)
        for value in (1e14, BACKOFF["most_s"] + 1):  # 1e14 s is past what a timedelta holds
            self.rewrite_wait(value)
            self.assert_due_after(c, failed, BACKOFF["most_s"])
            self.assertEqual(BACKOFF["most_s"], updates.sooner_s(c, failed))

    @geo_fixtures.server_only
    def test_a_recorded_wait_of_0_is_due_at_once_and_the_next_grows_from_first_s(self):
        c, failed = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.fail_download(c, failed)
        self.rewrite_wait(0)
        self.assertIn(updates.PLACES, updates.due(c, failed))
        self.fail_download(c, failed + SECOND)
        self.assertEqual(BACKOFF["first_s"] * BACKOFF["factor"], recorded_wait())


@geo_fixtures.server_only
class Warn(ScratchHome):
    """The settings page and doctor warn after warn_after_failures failed runs in a row: two failed days, before the
    first city database's quick tries. Those warn once they span retry_after_s."""

    def failed_run(self, c, at):
        updates.run(updates.AUTO, c, at, [updates.PLACES], self.fetchers(places_fetch=unreachable_places))
        return updates.status(c)

    def test_quick_failures_of_a_first_download_warn_once_they_span_retry_after_s(self):
        c, first = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        at = first
        for wait in expected_waits(4):
            found = self.failed_run(c, at)
            at += datetime.timedelta(seconds=wait)
        self.assertEqual((4, False), (found["failures"], found["failing"]))
        found = self.failed_run(c, first + datetime.timedelta(seconds=AUTO["retry_after_s"]))
        self.assertEqual((5, True), (found["failures"], found["failing"]))

    def test_a_success_starts_a_new_span(self):
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.failed_run(c, at)
        updates.run(updates.AUTO, c, at + FIRST, [updates.PLACES], self.fetchers())
        remove_database(self)  # a new row of failures begins
        later = at + datetime.timedelta(seconds=AUTO["retry_after_s"])
        self.failed_run(c, later)
        found = self.failed_run(c, later + FIRST)
        self.assertEqual((2, False), (found["failures"], found["failing"]))

    def test_the_record_keeps_when_the_failures_began_in_a_way_older_releases_read(self):
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        self.failed_run(c, at)
        self.failed_run(c, at + FIRST)
        state = updates.read_state()
        self.assertEqual(at.isoformat(), state["failed_since"])
        self.assertTrue(read_by_066(state))
        state["failed_since"] = "yesterday"
        updates._write_state(state)
        self.assertEqual({}, updates.read_state())


class Wake(ScratchHome):
    """The check thread waits for the next try of a missing city database instead of a whole day."""

    @geo_fixtures.server_only
    def test_after_a_failed_first_download_the_next_check_comes_when_it_is_due(self):
        c, failed = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        updates.run(updates.AUTO, c, failed, [updates.PLACES], self.fetchers(places_fetch=unreachable_places))
        later = datetime.timedelta(seconds=100)
        self.assertEqual(BACKOFF["first_s"] - 100, updates.sooner_s(c, failed + later))
        self.assertEqual(BACKOFF["least_s"], updates.sooner_s(c, failed + FIRST + later))  # its time has passed

    @geo_fixtures.server_only
    def test_a_missing_database_kept_from_its_turn_by_another_update_is_checked_soon(self):
        c, at = self.cfg(**SERVER), BUNDLED_BUILT + DAY
        with updates.exclusive(wait=True):  # `agentcake lists update` holds the lock: the check's run records nothing
            self.assertIsNone(updates.run(updates.AUTO, c, at, [updates.PLACES], self.fetchers()))
        self.assertEqual(BACKOFF["least_s"], updates.sooner_s(c, at))

    def test_nothing_sooner_with_a_database_off_a_server_or_with_the_updates_off(self):
        at = BUNDLED_BUILT + DAY
        self.assertIsNone(updates.sooner_s(self.cfg(), at))  # this computer: no city database
        self.assertIsNone(updates.sooner_s(self.cfg(**SERVER, lists_auto_update=False), at))
        geo_fixtures.install(geoip.user_folder())
        self.assertIsNone(updates.sooner_s(self.cfg(**SERVER, lists_auto_update=True), at))


class Docs(unittest.TestCase):
    def test_server_md_says_the_waits_the_data_has(self):
        with open(os.path.join(os.path.dirname(HERE), "SERVER.md"), encoding="utf-8") as f:
            said = " ".join(f.read().split())
        self.assertEqual(2, BACKOFF["factor"], "SERVER.md says twice as long")
        first, most = BACKOFF["first_s"] // S_PER_MIN, BACKOFF["most_s"] // S_PER_HOUR
        self.assertIn(f"after {first} minutes, then twice as long after each failure, up to {most} hours", said)
        self.assertIn("Each wait counts from the end of the failed try", said)
        self.assertIn(f"only once these tries have failed for {AUTO['retry_after_s'] // S_PER_HOUR} hours", said)


class Loop(unittest.TestCase):
    class Stop:
        """threading.Event as the loop uses it: each wait is noted, and the loop is told to stop after `rounds`."""

        def __init__(self, rounds):
            self.rounds, self.waits = rounds, []

        def wait(self, timeout):
            self.waits.append(timeout)
            return len(self.waits) > self.rounds

    def test_the_loop_waits_for_the_sooner_try_when_there_is_one(self):
        stop, soon = self.Stop(rounds=3), iter([300.0, None, 7200.0])
        updates.loop(stop, 123.0, AUTO["check_every_s"], lambda: None, lambda: next(soon))
        self.assertEqual(stop.waits, [123.0, 300.0, AUTO["check_every_s"], 7200.0])

    def test_never_longer_than_a_day(self):
        stop = self.Stop(rounds=1)
        updates.loop(stop, 1.0, AUTO["check_every_s"], lambda: None, lambda: 2.0 * AUTO["check_every_s"])
        self.assertEqual(stop.waits, [1.0, AUTO["check_every_s"]])

    def raising(self):
        raise OSError(28, "No space left on device")

    def test_a_check_that_failed_before_it_recorded_anything_waits_a_day(self):
        """A full data folder, say: no failure to wait for, so not a try every minute."""
        stop = self.Stop(rounds=2)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            updates.loop(stop, 1.0, AUTO["check_every_s"], self.raising, lambda: 300.0)
        self.assertEqual(stop.waits, [1.0, AUTO["check_every_s"], AUTO["check_every_s"]])
        self.assertIn("No space left on device", said.getvalue())

    def test_a_sooner_that_fails_leaves_the_day(self):
        stop = self.Stop(rounds=1)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            updates.loop(stop, 1.0, AUTO["check_every_s"], lambda: None, self.raising)
        self.assertEqual(stop.waits, [1.0, AUTO["check_every_s"]])
        self.assertIn("Traceback", said.getvalue())

    def test_serve_s_thread_checks_and_asks_sooner_s(self):
        with mock.patch.object(updates.threading, "Thread") as thread:
            stop = updates.start()
        _, kwargs = thread.call_args
        self.assertIs(updates.loop, kwargs["target"])
        self.assertEqual((stop, AUTO["check_every_s"], updates.check, updates.sooner_s),
                         tuple(kwargs["args"][i] for i in (0, 2, 3, 4)))
        thread.return_value.start.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
