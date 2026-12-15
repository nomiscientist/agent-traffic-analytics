"""Which lists are in use (lists.current()): the same object while the copy they were read from is as it was, whatever
else their folder gains or loses; a copy written again the same day is read, even beside a broken newer one; and a
folder read within a timestamp tick of its last change is read again once the tick is over. A change that a test's next
call reads lands a tick after the last read (FolderChanges.changed), however fast the machine; those of
BesideABrokenNewerCopy land in the tick of the read before them, as a fast machine can leave them on NTFS, and are read
once the tick is over.

    python3 -I -m unittest discover -s tests -p test_lists_in_use.py -v      (from the AgentCake folder)

collect.py keeps its Web Bot Auth verifier, with the sessions it verified, for one snapshot (lists.current()): another
object makes it start again. failure_wait.clock is moved by hand: nothing sleeps.
"""
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_lists_failures import ListsCase  # noqa: E402
from test_lists_snapshot import copy_bundled, shifted  # noqa: E402
from test_remembered_failures import WAIT, too_many_open_files  # noqa: E402
from agentcake.detect import lists, lists_build  # noqa: E402

TICK_S = 3600  # a timestamp tick far longer than a test takes: every time the test gives the folder falls within one
ASIDE = ".aside"  # a name no reader takes for a copy (lists.DATED_DIR), as lists_build._swap's retired folder


class TheSameObject(ListsCase):
    def test_a_folder_gaining_and_losing_an_update_under_way_keeps_the_lists_in_use(self):
        """`lists update` writes its new copy into a folder of its own first (.incoming-...) and takes it away again
        when it fails: the lists in use stay the same object all along, though each change is read."""
        first = lists.current()
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            staging = self.changed(tempfile.mkdtemp(prefix=".incoming-", dir=lists.user_root()))
            self.assertIs(lists.current(), first, "while an update is under way")
            self.changed(shutil.rmtree(staging))
            self.assertIs(lists.current(), first, "and once its folder is gone")
        self.assertEqual(loads.call_count, 2, "each change is read")

    def test_a_file_another_program_leaves_beside_the_copys_files_keeps_the_lists_in_use(self):
        """A file such as Finder's .DS_Store or an editor's backup in the folder of the copy in use makes no other copy:
        the lists in use stay the same object at the next read (here, while an update is under way)."""
        first = lists.current()
        with open(os.path.join(self.newer, ".DS_Store"), "wb"):
            pass
        self.changed(tempfile.mkdtemp(prefix=".incoming-", dir=lists.user_root()))
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertIs(lists.current(), first)
        self.assertEqual(loads.call_count, 1, "the next read")

    def test_an_update_whose_lists_cannot_be_read_keeps_the_lists_in_use(self):
        first = lists.current()
        files = self.files_less_one_range()
        files["names.json"]["names"][0]["patterns"] = [{"match": "regex", "text": "(", "source": "posthog"}]
        with self.assertRaises(lists_build.BuildError):
            lists_build.write_snapshot(files, lists.user_root())
        self.changed()  # its folder of the new copy (.incoming-...), made and taken away again
        with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            self.assertIs(lists.current(), first)
        self.assertEqual(loads.call_count, 1, "the next read")

    def test_the_copy_in_use_read_again_after_a_failure_says_that_nothing_was_skipped(self):
        first = lists.current()
        self.changed(tempfile.mkdtemp(prefix=".incoming-", dir=lists.user_root()))
        with mock.patch.object(lists.os, "listdir", side_effect=too_many_open_files), \
                mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertIs(lists.current(), first)
        self.assertTrue(first.unread)
        self.clock.move(WAIT["first_s"])
        self.assertIs(lists.current(), first)
        self.assertEqual((first.unread, first.skipped), (False, []))


class InTicks(ListsCase):
    """Lists read once more a timestamp tick (TICK_S) after the first read of each state of their folder, as
    lists.current() reads them."""

    def setUp(self):
        super().setUp()
        tick = mock.patch.object(lists, "TICK_S", TICK_S)
        tick.start()
        self.addCleanup(tick.stop)

    def same_time(self, stat):
        """The folder's time put back to the one stat has: a change within the same tick."""
        os.utime(lists.user_root(), ns=(stat.st_atime_ns, stat.st_mtime_ns))


class BesideABrokenNewerCopy(InTicks):
    """A read that skips a broken newer copy keeps the lists in use only for lists Lists.load ranks below them (an
    earlier day; the same day from the release or from an earlier folder) while their copy is still there: it takes
    what a restart would take otherwise. Each change lands in the tick of the read before it (same_time), as a fast
    machine can leave it on NTFS, and is read once the tick is over."""

    def setUp(self):
        super().setUp()
        broken = copy_bundled(lists.user_root(), shifted(6))
        with open(os.path.join(broken, "names.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")

    def test_the_copy_in_use_written_again_beside_it_is_read(self):
        """The copy in use written again the same day (lists_build._swap: another folder under the same name) is no
        older lists that a read fell back on: the next call reads it, as a restart would."""
        read = os.stat(lists.user_root())
        first = lists.current()
        self.assertEqual(first.location, self.newer, "the copy in use stays beside the broken one")
        lists_build.write_snapshot(self.files_less_one_range(), lists.user_root())
        self.same_time(read)
        self.assertIs(lists.current(), first, "within the tick, the folder looks as it was")
        self.clock.move(TICK_S)
        self.assertEqual(len(lists.current().raw_ranges()), len(first.raw_ranges()) - 1, "the copy written again")

    def test_a_copy_of_the_releases_build_date_beside_it_is_read_in_place_of_the_releases_lists(self):
        shutil.rmtree(self.newer)
        read = os.stat(lists.user_root())
        first = lists.current()
        self.assertEqual(first.location, "bundled")
        same_day = copy_bundled(lists.user_root(), shifted(0))
        self.same_time(read)
        self.assertIs(lists.current(), first, "within the tick, the folder looks as it was")
        self.clock.move(TICK_S)
        self.assertEqual(lists.current().location, same_day, "Lists.load ranks a dated copy before the release's")

    def test_the_copy_in_use_renamed_to_an_earlier_day_is_read_where_it_went(self):
        """Its folder is gone, so what the read found is what a restart would use."""
        read = os.stat(lists.user_root())
        first = lists.current()
        self.assertEqual(first.location, self.newer)
        renamed = os.path.join(lists.user_root(), shifted(4))
        os.rename(self.newer, renamed)
        self.same_time(read)
        self.assertIs(lists.current(), first, "within the tick, the folder looks as it was")
        self.clock.move(TICK_S)
        self.assertEqual(lists.current().location, renamed)


class WithinATimestampTick(InTicks):
    """A file system that moves a folder's time in ticks (Linux without multigrain timestamps, NTFS) gives a change
    within the tick of a read the same time: the folder looks as it was."""

    def test_a_change_after_a_read_in_its_tick_is_read_once_the_tick_is_over(self):
        root = lists.user_root()
        first = lists.current()
        read = os.stat(root)
        lists_build.write_snapshot(self.files_less_one_range(), root)
        self.same_time(read)
        self.assertIs(lists.current(), first, "within the tick, the folder looks as it was")
        self.clock.move(TICK_S)
        second = lists.current()
        self.assertEqual(len(second.raw_ranges()), len(first.raw_ranges()) - 1, "read again once it is over")

    def test_a_read_while_the_copy_in_use_is_aside_is_set_right_once_the_tick_is_over(self):
        """lists_build._swap puts the copy in use aside, then the new one in its place: a read between the two finds the
        release's lists, and the swap's end can fall in the tick of that read."""
        root = lists.user_root()
        first = lists.current()
        self.changed(os.rename(self.newer, os.path.join(root, ASIDE)))  # the swap's first step, a tick on
        moment = os.stat(root)
        self.assertEqual(lists.current().location, "bundled", "between the swap's two steps")
        os.rename(os.path.join(root, ASIDE), self.newer)
        self.same_time(moment)
        self.assertEqual(lists.current().location, "bundled", "within the tick, the folder looks as it was")
        self.clock.move(TICK_S)
        self.assertEqual(lists.current().location, first.location, "read again once it is over")

    def test_a_state_is_read_again_once_a_tick_after_its_first_read_whatever_its_time(self):
        """Not by how its time compares with this computer's clock, which a share's server or a clock set back can put
        on either side: a folder whose time is ahead is read once more, not at every tick, and one whose time is far
        behind is read once more too."""
        root = lists.user_root()
        made = os.stat(root).st_mtime_ns
        for days in (1, -1):
            with self.subTest(days=days):
                lists.reload()
                moved = made + days * 24 * 3600 * 10 ** 9
                os.utime(root, ns=(moved, moved))
                with mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
                    first = lists.current()
                    for _ in range(5):
                        self.clock.move(TICK_S)
                        self.assertIs(lists.current(), first)
                self.assertEqual(loads.call_count, 2, "the first read, and one more a tick later")

    def test_a_read_a_tick_later_is_no_try_after_this_computers_failure(self):
        """A copy this computer could not read is tried again after failure_wait's waits, first_s and then twice as
        long, whether or not the read a tick after the folder's first read came between."""
        with mock.patch.object(lists, "TICK_S", 1), self.unreadable(), \
                mock.patch.object(lists.Lists, "load", wraps=lists.Lists.load) as loads:
            lists.current()
            read_at = [0]
            for second in range(1, 1 + 3 * WAIT["first_s"]):
                self.clock.move(1)
                before = loads.call_count
                lists.current()
                if loads.call_count > before:
                    read_at.append(second)
        first, again = WAIT["first_s"], WAIT["first_s"] * WAIT["factor"]
        self.assertEqual(read_at, [0, 1, first, first + again], "the first read, a tick later, then after each wait")


if __name__ == "__main__":
    unittest.main()
