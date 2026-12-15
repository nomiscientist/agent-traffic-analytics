"""The lists in use: the release's own or an update under CAKE_HOME, read on this computer without any network.

    python3 -I -m unittest discover -s tests -p test_lists_snapshot.py -v      (from the cake folder)

The age of the lists is reported against its age limit (a clock behind the build day reads as the build day), a newer
complete update is used and an older, broken or incomplete one is not, and an update another process wrote is used
without a restart. Split from test_lists.py; copy_bundled and shifted make the updates other tests need too, and
FolderChanges.changed() has the next call read each, however fast the machine.
"""
import datetime, json, os, shutil, sys, tempfile, unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

from agentcake.detect import lists, lists_recipe  # noqa: E402

BUNDLED = os.path.join(HERE, "agentcake", "data", "lists")
TICK_NS = int(lists.TICK_S * 10**9)  # data/files.json timestamp_tick_s, as lists.py reads it before a test patches it


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.snapshot = lists.Lists.load(BUNDLED)
        self.built = datetime.date.fromisoformat(self.snapshot.built)

    def test_age_against_the_limit(self):
        fresh = self.snapshot.status(max_age_days=30, today=self.built + datetime.timedelta(days=30))
        stale = self.snapshot.status(max_age_days=30, today=self.built + datetime.timedelta(days=31))
        self.assertEqual((fresh["age_days"], fresh["stale"]), (30, False))
        self.assertEqual((stale["age_days"], stale["stale"]), (31, True))
        self.assertEqual(stale["location"], "bundled")

    def test_a_clock_behind_the_build_date_reads_as_the_build_day(self):
        # A computer whose clock is behind the day the lists were built (a wrong clock, a fixed demo clock) must not
        # read "Built on <date> (-3 days ago)." in Settings or "-3 day(s) old" in doctor.
        behind = self.snapshot.status(max_age_days=30, today=self.built - datetime.timedelta(days=3))
        self.assertEqual((behind["age_days"], behind["stale"]), (0, False))

    def test_status_lists_every_source_with_its_snapshot(self):
        sources = self.snapshot.status(max_age_days=30, today=self.built)["sources"]
        for name in ("botscent", "posthog", "ai-robots-txt"):
            self.assertRegex(sources[name]["commit"], "^[0-9a-f]{40}$")


def copy_bundled(root, built, recipe=None):
    """The release's lists as an update dated `built` under root (its folder, written in place), made by this version's
    list build, or by the one `recipe` names ("": by a version from before builds wrote theirs; lists_recipe)."""
    target = os.path.join(root, built)
    os.makedirs(target)
    for name in lists.SNAPSHOT_FILES:
        with open(os.path.join(BUNDLED, name), encoding="utf-8") as f:
            data = json.load(f)
        data["built"], data["recipe"] = built, lists_recipe.current() if recipe is None else recipe
        data = {key: value for key, value in data.items() if key != "recipe" or value}  # "": no fingerprint at all
        with open(os.path.join(target, name), "w", encoding="utf-8") as f:
            json.dump(data, f)
    return target


def shifted(days):
    """The release's lists' date moved by days."""
    return str(datetime.date.fromisoformat(lists.Lists.load(BUNDLED).built) + datetime.timedelta(days=days))


class SnapshotChoiceTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="cake-lists-")
        self.addCleanup(shutil.rmtree, self.root)

    def copy_bundled(self, built):
        return copy_bundled(self.root, built)

    def shifted(self, days):
        return shifted(days)

    def test_a_newer_update_is_used(self):
        newer = self.copy_bundled(self.shifted(5))
        chosen = lists.Lists.load(BUNDLED, user_root=self.root)
        self.assertEqual((chosen.built, chosen.location), (self.shifted(5), newer))

    def test_an_older_update_loses_to_a_newer_release(self):
        self.copy_bundled(self.shifted(-5))
        self.assertEqual(lists.Lists.load(BUNDLED, user_root=self.root).location, "bundled")

    def test_a_broken_update_is_ignored(self):
        broken = self.copy_bundled(self.shifted(5))
        with open(os.path.join(broken, "names.json"), "w", encoding="utf-8") as f:
            f.write("{ not json")
        self.assertEqual(lists.Lists.load(BUNDLED, user_root=self.root).location, "bundled")

    def test_an_incomplete_update_is_ignored(self):
        partial = self.copy_bundled(self.shifted(5))
        os.remove(os.path.join(partial, "signers.json"))
        self.assertEqual(lists.Lists.load(BUNDLED, user_root=self.root).location, "bundled")


class FolderChanges:
    """Changes to the lists folder (lists.user_root()) that the next lists.current() reads, however fast this machine
    made them: NTFS moves a folder's time in timer ticks, and current() reads a change in the tick of a read a tick
    later (test_lists_in_use.WithinATimestampTick)."""

    def changed(self, made=None):
        """What a change to the folder gave (made), with the folder's time put a timestamp tick (TICK_NS, a whole number
        of every file system's steps) after both its time now and the last time changed() gave it, as a change a tick
        after the last read leaves it: later than every time a change or changed() gave the folder, so the next call
        reads the change (a time a test gives the folder itself with os.utime is not counted)."""
        found = os.stat(lists.user_root())
        self.folder_ns = max(found.st_mtime_ns, getattr(self, "folder_ns", 0)) + TICK_NS
        os.utime(lists.user_root(), ns=(found.st_atime_ns, self.folder_ns))
        return made


class CurrentTest(FolderChanges, unittest.TestCase):
    """current(): the lists in use for this CAKE_HOME, kept for the process until an update changes its dated copies,
    whichever process wrote it (`agentcake lists update` beside a running serve, or another serve)."""

    def setUp(self):
        environment = mock.patch.dict(os.environ, {"CAKE_HOME": tempfile.mkdtemp(prefix="cake-lists-")})
        environment.start()
        self.addCleanup(environment.stop)
        self.addCleanup(shutil.rmtree, os.environ["CAKE_HOME"])
        lists.reload()
        self.addCleanup(lists.reload)

    def test_the_lists_are_read_once_while_no_update_comes(self):
        self.assertIs(lists.current(), lists.current())

    def test_an_update_another_process_wrote_is_used_without_a_restart(self):
        self.assertEqual(lists.current().location, "bundled")
        newer = self.changed(copy_bundled(lists.user_root(), shifted(5)))
        self.assertEqual(lists.current().location, newer)
        newest = self.changed(copy_bundled(lists.user_root(), shifted(6)))
        self.assertEqual(lists.current().location, newest)


if __name__ == "__main__":
    unittest.main()
