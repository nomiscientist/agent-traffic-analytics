"""A dated copy of the lists this computer could not read is read again after a wait (failure_wait.py); one whose own
data fails waits for an update. The lists in use stay the same object across reads that fail, older lists never take
their place, and their flags (skipped, unread) say what the latest read found.

    python3 -I -m unittest discover -s tests -p test_lists_failures.py -v      (from the AgentCake folder)

failure_wait.clock is moved by hand: nothing sleeps. What the wait is and whose failure is which:
test_remembered_failures.py.
"""
import errno
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_lists_snapshot import FolderChanges, copy_bundled, shifted  # noqa: E402
from test_remembered_failures import PATIENCE_S, WAIT, Clock, no_memory, too_many_open_files, waits  # noqa: E402
from agentcake import failure_wait  # noqa: E402
from agentcake.detect import lists, lists_build  # noqa: E402


class ListsCase(FolderChanges, unittest.TestCase):
    """A CAKE_HOME of its own with a copy of the lists newer than the release's (self.newer), failure_wait's clock moved
    by hand, and no read a timestamp tick after a state's first read (lists.TICK_S infinite; test_lists_in_use.py tests
    those reads): a change that a test's next call reads goes through changed() (FolderChanges), unless the test keeps
    it within the tick of the read before it on purpose (test_lists_in_use.InTicks: a finite TICK_S and same_time)."""

    def setUp(self):
        environment = mock.patch.dict(os.environ, {"CAKE_HOME": tempfile.mkdtemp(prefix="cake-lists-")})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(shutil.rmtree, os.environ["CAKE_HOME"])
        lists.reload()
        self.addCleanup(lists.reload)
        self.clock = Clock(self)
        tick = mock.patch.object(lists, "TICK_S", float("inf"))
        tick.start()
        self.addCleanup(tick.stop)
        self.newer = copy_bundled(lists.user_root(), shifted(5))

    def unreadable(self, *folders, failure=too_many_open_files):
        """While it is on, this computer cannot open the files of these copies (the newer one when none is given):
        too many open files."""
        real, folders = open, folders or (self.newer,)

        def opening(path, *args, **kwargs):
            if os.path.dirname(os.fspath(path)) in folders:
                failure()
            return real(path, *args, **kwargs)

        return mock.patch.object(lists, "open", side_effect=opening, create=True)

    def files_less_one_range(self):
        """The files of the copy in use (self.newer), less its last address range."""
        files = {}
        for name in lists.SNAPSHOT_FILES:
            with open(os.path.join(self.newer, name), encoding="utf-8") as f:
                files[name] = json.load(f)
        files["ip_ranges.json"]["ranges"].pop()
        return files


class TheLists(ListsCase):
    def test_a_copy_this_computer_could_not_read_is_read_again_after_a_wait(self):
        with self.unreadable():
            self.assertEqual(lists.current().location, "bundled", "the release's own lists for now")
        self.clock.move(WAIT["first_s"] - 1)
        self.assertEqual(lists.current().location, "bundled", "not before the wait is over")
        self.clock.move(1)
        self.assertEqual(lists.current().location, self.newer, "read again once it is over")
        snapshot = lists.current()
        self.clock.move(WAIT["most_s"] * 10)
        self.assertIs(lists.current(), snapshot, "a copy read well is kept until an update")

    def test_while_it_still_cannot_be_read_the_lists_in_use_stay_the_same_object(self):
        """What is kept for the lists in use (the Web Bot Auth verifier of collect.py) is kept across a try that
        fails again; each try waits longer."""
        with self.unreadable(), mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            first = lists.current()
            for wait in waits(4):
                count = loads.call_count
                self.clock.move(wait - 1)
                self.assertIs(lists.current(), first)
                self.assertEqual(loads.call_count, count, f"not before {wait} s")
                self.clock.move(1)
                self.assertIs(lists.current(), first)
                self.assertEqual(loads.call_count, count + 1, f"again after {wait} s")
        self.assertEqual(loads.call_count, 5, "read once, then once after each wait")

    def test_a_try_that_cannot_list_the_folder_keeps_the_lists_in_use_and_waits_longer(self):
        with self.unreadable():
            first = lists.current()
        self.clock.move(WAIT["first_s"])
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files), \
                mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertIs(lists.current(), first, "the lists in use answer, and nothing is raised")
            self.assertIs(lists.current(), first)
            self.assertEqual(loads.call_count, 1, "not tried again by each call")
            second = failure_wait.after(WAIT["first_s"])
            self.clock.move(second - 1)
            lists.current()
            self.assertEqual(loads.call_count, 1, f"not before {second} s")
            self.clock.move(1)
            lists.current()
            self.assertEqual(loads.call_count, 2, f"again after {second} s")
        self.clock.move(WAIT["most_s"])
        self.assertEqual(lists.current().location, self.newer)

    def test_no_memory_while_reading_a_copy_is_this_computers_too(self):
        with self.unreadable(failure=no_memory):
            self.assertEqual(lists.current().location, "bundled")
        self.clock.move(WAIT["first_s"])
        self.assertEqual(lists.current().location, self.newer)

    def test_once_a_copy_reads_well_the_tries_stop_even_when_it_is_not_the_one_used(self):
        """A copy older than the release's lists is not used. Once it reads well the reading stops: the flag of the
        try that failed is not kept."""
        shutil.rmtree(self.newer)
        older = copy_bundled(lists.user_root(), shifted(-5))
        with self.unreadable(older):
            first = lists.current()
        self.assertEqual(first.location, "bundled")
        self.clock.move(WAIT["first_s"])
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertIs(lists.current(), first)
            self.clock.move(WAIT["most_s"] * 12)
            self.assertIs(lists.current(), first)
        self.assertEqual(loads.call_count, 1, "read again once, then not any more")
        self.assertEqual(first.skipped, [], "nothing failed at the last read")

    def test_a_try_that_fails_again_does_not_put_older_lists_in_place_of_newer_ones(self):
        """A later try that failed does not outrank the copy read well: the newest copy is unreadable, then the one in
        use is too; the one in use stays, and the newest is read once both read well."""
        newest = copy_bundled(lists.user_root(), shifted(6))
        with self.unreadable(newest):
            first = lists.current()
        self.assertEqual(first.location, self.newer)
        self.clock.move(WAIT["first_s"])
        with self.unreadable(newest, self.newer):
            self.assertIs(lists.current(), first, "not the release's older lists")
        self.clock.move(failure_wait.after(WAIT["first_s"]))
        self.assertEqual(lists.current().location, newest)

    def test_an_update_is_read_at_once_even_during_a_wait(self):
        with self.unreadable():
            lists.current()
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        self.assertEqual(lists.current().location, newest)

    def test_a_copy_that_is_no_json_waits_for_an_update(self):
        with open(os.path.join(self.newer, "names.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertEqual(lists.current().location, "bundled")
            self.clock.move(WAIT["most_s"] * 12)
            self.assertEqual(lists.current().location, "bundled")
        self.assertEqual(loads.call_count, 1, "the same files fail the same way: read again once an update comes")
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        self.assertEqual(lists.current().location, newest, "an update is read at once")

    def test_a_copy_missing_a_file_waits_for_an_update(self):
        os.remove(os.path.join(self.newer, "signers.json"))
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertEqual(lists.current().location, "bundled")
            self.clock.move(WAIT["most_s"] * 12)
            self.assertEqual(lists.current().location, "bundled")
        self.assertEqual(loads.call_count, 1, "a file the copy lacks stays missing until an update comes")
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        self.assertEqual(lists.current().location, newest, "an update is read at once")

    def test_the_first_read_after_an_update_this_computer_cannot_read_keeps_the_lists_in_use(self):
        """The monthly update renames a newer copy in while this computer cannot open its files (a virus scanner holds
        them): the copy in use stays, the same object, saying a newer one could not be read, until it reads well."""
        first = lists.current()
        self.assertEqual(first.location, self.newer)
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        with self.unreadable(newest):
            self.assertIs(lists.current(), first, "the same object: collect.py keeps its verifier")
        self.assertTrue(first.unread, "a newer copy could not be read")
        self.assertEqual(len(first.skipped), 1)
        self.clock.move(WAIT["first_s"])
        self.assertEqual(lists.current().location, newest)

    def test_nor_do_the_releases_older_lists_when_the_one_in_use_cannot_be_read_either(self):
        first = lists.current()
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        with self.unreadable(newest, self.newer):
            self.assertIs(lists.current(), first, "not the release's older lists")
        self.clock.move(WAIT["first_s"])
        self.assertEqual(lists.current().location, newest)

    def test_a_folder_it_cannot_list_at_an_update_says_so_and_is_tried_again(self):
        first = lists.current()
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as log:
            self.assertIs(lists.current(), first)
        self.assertTrue(first.unread, "the flags follow the latest read")
        self.assertIn("Too many open files", first.skipped[0])
        self.assertEqual(log.getvalue().count("\n"), 1, "the first failure of a run is logged")
        self.clock.move(WAIT["first_s"])
        self.assertEqual(lists.current().location, newest)

    def test_a_folder_that_fails_for_a_reason_of_its_own_is_logged_once_and_waits_for_an_update(self):
        first = lists.current()
        self.changed(copy_bundled(lists.user_root(), shifted(6)))
        not_a_folder = NotADirectoryError(errno.ENOTDIR, "Not a directory")
        with mock.patch.object(lists.os, "listdir", side_effect=not_a_folder), \
                mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as log:
            self.assertIs(lists.current(), first, "the lists in use answer, and nothing is raised")
            self.clock.move(WAIT["most_s"] * 12)
            self.assertIs(lists.current(), first)
        self.assertEqual(loads.call_count, 1, "not tried again: it would only fail again")
        self.assertEqual(log.getvalue().count("Not a directory"), 1, "logged, once")
        self.assertFalse(first.unread)
        self.assertIn("Not a directory", first.skipped[0])
        newest = self.changed(copy_bundled(lists.user_root(), shifted(7)))
        self.assertEqual(lists.current().location, newest, "an update is read at once")

    def test_one_call_tries_again_while_the_others_go_on_with_the_lists_in_use(self):
        with self.unreadable():
            first = lists.current()
        self.clock.move(WAIT["first_s"])
        reading, finish, real = threading.Event(), threading.Event(), lists.Lists.load

        def slow_load(*args, **kwargs):
            reading.set()
            finish.wait(PATIENCE_S)
            return real(*args, **kwargs)

        found = []
        with mock.patch.object(lists.Lists, "load", side_effect=slow_load) as loads:
            trying = threading.Thread(target=lambda: found.append(lists.current()))
            trying.start()
            try:
                self.assertTrue(reading.wait(PATIENCE_S), "one call tries the copy again")
                self.assertIs(lists.current(), first, "another call answers at once with the lists in use")
                self.assertEqual(loads.call_count, 1, "and does not try too")
            finally:
                finish.set()
                trying.join(PATIENCE_S)
        self.assertFalse(trying.is_alive())
        self.assertEqual(found[0].location, self.newer, "the try that went on read it")
        self.assertIs(lists.current(), found[0])


    def test_the_same_days_copy_written_again_is_read_at_the_next_call(self):
        """A second update the same day (the monthly one, then `agentcake lists update`) swaps a new folder in under
        the same name (lists_build.write_snapshot): the next call reads it, and the earlier lists do not stay in use."""
        first = lists.current()
        self.assertEqual(first.location, self.newer)
        self.assertEqual(self.changed(lists_build.write_snapshot(self.files_less_one_range(), lists.user_root())),
                         self.newer, "the same folder")
        self.assertEqual(len(lists.current().raw_ranges()), len(first.raw_ranges()) - 1, "the new copy's lists")

    def test_so_is_it_when_the_first_try_after_it_could_not_list_the_folder(self):
        """The try after the second update fails for want of this computer's resources and keeps the lists in use; the
        next try reads the new copy in the same folder, not the earlier one kept meanwhile."""
        first = lists.current()
        written = self.changed(lists_build.write_snapshot(self.files_less_one_range(), lists.user_root()))
        self.assertEqual(written, self.newer)
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files), \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertIs(lists.current(), first)
        self.clock.move(WAIT["first_s"])
        self.assertEqual(len(lists.current().raw_ranges()), len(first.raw_ranges()) - 1, "the new copy's lists")

    def test_a_read_that_falls_back_on_lists_newer_than_those_in_use_takes_them(self):
        """Only lists no newer than those in use stay in their place: a broken newest copy is skipped for a newer one
        than the release's lists in use."""
        with self.unreadable():
            self.assertEqual(lists.current().location, "bundled")
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        with open(os.path.join(newest, "names.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        found = lists.current()
        self.assertEqual(found.location, self.newer)
        self.assertEqual(len(found.skipped), 1, "the broken copy")

    def test_a_folder_failure_at_the_try_of_a_copy_it_could_not_read_is_logged(self):
        """The wait was the unreadable copy's: the folder's own failure at its try is a new one, and says so."""
        with self.unreadable():
            first = lists.current()
        self.clock.move(WAIT["first_s"])
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as log:
            self.assertIs(lists.current(), first)
        self.assertEqual(log.getvalue().count("Too many open files"), 1)

    def test_this_computers_folder_failure_is_logged_once_a_run(self):
        """Not again at each try while it lasts; a new run (a restart: lists.reload()) logs it again, though the folder
        is as it was, and uses the release's lists until it can list the folder."""
        first = lists.current()
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files):
            for run in (1, 2):
                if run == 2:
                    lists.reload()
                with mock.patch("sys.stderr", new_callable=io.StringIO) as log:
                    found = lists.current()
                    for wait in waits(3):
                        self.clock.move(wait)
                        self.assertIs(lists.current(), found)
                self.assertEqual(log.getvalue().count("Too many open files"), 1, f"once in run {run}")
                self.assertTrue(found.unread)
                self.assertEqual(found.location, self.newer if run == 1 else "bundled")
        self.assertEqual(first.location, self.newer)
        self.clock.move(WAIT["most_s"])
        self.assertEqual(lists.current().location, newest, "read once it can list the folder")

    def test_the_releases_lists_a_first_read_fell_back_on_keep_nothing_of_it_once_read_again(self):
        """The lists a run's first read uses while it cannot list the folder are its own copy of the release's lists:
        what that read found doesn't stay on the release's lists read later (the folder gone)."""
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files), \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            fallback = lists.current()
        self.assertEqual((fallback.location, fallback.unread), ("bundled", True))
        self.clock.move(WAIT["first_s"])
        self.assertEqual(lists.current().location, self.newer)
        shutil.rmtree(lists.user_root())
        found = lists.current()
        self.assertEqual((found.location, found.unread, found.skipped), ("bundled", False, []))

    def test_the_releases_own_lists_this_computer_cannot_read_keep_the_lists_in_use_and_wait(self):
        """Each read reads the release's lists first (Lists.load): this computer's failure there keeps the lists in use,
        is logged once and is tried again after the wait."""
        first = lists.current()
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        failure = lists.Unreadable(f"{lists.BUNDLED_DIR}: [Errno {errno.EMFILE}] Too many open files")
        with mock.patch.object(lists, "_bundled", side_effect=failure), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as log:
            self.assertIs(lists.current(), first, "the lists in use answer")
            self.assertTrue(first.unread)
            self.clock.move(WAIT["first_s"] - 1)
            self.assertIs(lists.current(), first, "not tried again before the wait is over")
        self.assertEqual(log.getvalue().count("Too many open files"), 1)
        self.clock.move(1)
        self.assertEqual(lists.current().location, newest, "tried again once it is over")

    def test_the_releases_own_lists_that_fail_for_a_reason_of_their_own_wait_for_an_update(self):
        first = lists.current()
        self.changed(copy_bundled(lists.user_root(), shifted(6)))
        failure = lists.ListsError(f"{lists.BUNDLED_DIR}: Expecting value")
        with mock.patch.object(lists, "_bundled", side_effect=failure), \
                mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads, \
                mock.patch("sys.stderr", new_callable=io.StringIO) as log:
            self.assertIs(lists.current(), first)
            self.clock.move(WAIT["most_s"] * 12)
            self.assertIs(lists.current(), first)
        self.assertFalse(first.unread)
        self.assertEqual(loads.call_count, 1, "not tried again: it would only fail again")
        self.assertEqual(log.getvalue().count("Expecting value"), 1, "logged, once")
        newest = self.changed(copy_bundled(lists.user_root(), shifted(7)))
        self.assertEqual(lists.current().location, newest, "an update is read at once")

    def test_a_folder_where_a_copys_file_should_be_waits_as_failure_wait_says(self):
        """Opening a folder as a file is the data's failure (IsADirectoryError), which waits for an update; on Windows
        it is a PermissionError, this computer's, tried again after each wait (failure_wait.this_computers)."""
        first = lists.current()
        names = os.path.join(self.changed(copy_bundled(lists.user_root(), shifted(6))), "names.json")
        os.remove(names)
        os.mkdir(names)
        with self.assertRaises(OSError) as opened:
            open(names, encoding="utf-8").close()
        mine = failure_wait.this_computers(opened.exception)
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertIs(lists.current(), first, "the copy in use stays")
            self.assertEqual(first.unread, mine)
            self.assertIn("names.json", first.skipped[0])
            for wait in waits(3):
                self.clock.move(wait)
                self.assertIs(lists.current(), first)
        self.assertEqual(loads.call_count, 4 if mine else 1, "tried again after each wait, or not until an update")

if __name__ == "__main__":
    unittest.main()
