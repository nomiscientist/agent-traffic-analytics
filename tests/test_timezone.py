"""agentcake/timezone.py: AgentCake's timezone, the setting `timezone` or this computer's, and what the pages call it.

    python3 -I -m unittest discover -s tests -p test_timezone.py -v      (from the AgentCake folder)

The setting names an IANA zone the timezone database knows (zoneinfo), or nothing: then AgentCake follows this
computer, whose clock and name come from the C library (time.localtime), as $TZ or /etc/localtime set it. What the pages
call a zone is its abbreviation (PST, PDT, JST, UTC) or, when it has none, its offset (UTC+05:45); the settings page
lists IANA's zone.tab zones and UTC, each with its offset, as PostHog's time zone setting does. The database is this
computer's; a computer without one (Windows) reads the copy AgentCake brings (data/zoneinfo), and the tests above run
again on that copy, and on a database that also holds the file localtime, as Debian's and Ubuntu's do; UTC needs no
database at all.
"""
import contextlib
import datetime
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
import zoneinfo
from unittest import mock
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from agentcake import timezone  # noqa: E402
from agentcake.datafiles import load  # noqa: E402
from zones import localtime_in, zone  # noqa: E402

NOVEMBER = int(datetime.datetime(2026, 11, 12, 12, tzinfo=datetime.timezone.utc).timestamp() * 1000)
JULY = int(datetime.datetime(2026, 7, 12, 12, tzinfo=datetime.timezone.utc).timestamp() * 1000)


@contextlib.contextmanager
def computer(tz, clock):
    """This computer with $TZ set to tz (None: unset) and its clock keeping the zone clock, as its C library keeps
    the zone it reads (time.localtime, made up: tests/zones.py), whatever zoneinfo reads. Made up, not set by
    time.tzset, which only Unix's Python has: the same on every system, Windows too."""
    with mock.patch.dict(os.environ), mock.patch.object(time, "localtime", localtime_in(clock)):
        os.environ.pop("TZ", None)
        if tz is not None:
            os.environ["TZ"] = tz
        yield


class DatabaseIn:
    """zoneinfo reading the timezone database in folders only ([]: none, as on Windows), with the zones it and
    timezone.py remember forgotten when the test begins and when it ends. The tzdata package, which zoneinfo reads
    besides its folders when it is installed (pandas brings it), cannot be imported meanwhile: its entries in
    sys.modules, and only those, are None, then as they were."""

    def __init__(self, folders):
        self.folders = folders

    def __enter__(self):
        self.before = zoneinfo.TZPATH
        self.tzdata = {name: module for name, module in sys.modules.items() if is_tzdata(name)}
        sys.modules.update({name: None for name in [TZDATA, *self.tzdata]})
        zoneinfo.reset_tzpath(self.folders)
        forget_zones()

    def __exit__(self, *_):
        zoneinfo.reset_tzpath(self.before)
        for name in [name for name in sys.modules if is_tzdata(name)]:
            del sys.modules[name]
        sys.modules.update(self.tzdata)
        forget_zones()


TZDATA = "tzdata"  # the PyPI package zoneinfo also reads


def is_tzdata(module_name):
    return module_name.split(".")[0] == TZDATA


def forget_zones():
    zoneinfo.ZoneInfo.clear_cache()
    timezone._listed.cache_clear()


class Names(unittest.TestCase):
    def test_a_timezone_is_a_name_the_timezone_database_knows(self):
        for name in ("America/Los_Angeles", "Asia/Shanghai", "Asia/Kolkata", "UTC"):
            self.assertTrue(timezone.known(name), name)
        for name in ("", "Mars/Olympus", "../../etc/passwd", "/etc/localtime", "localtime", "Asia/../Asia/Shanghai",
                     "Asia/Shanghai\x00", "asia/shanghai", "Asia/Shanghai ", "x" * 300, None):
            self.assertFalse(timezone.known(name), repr(name))

    def test_the_setting_names_the_zone_and_nothing_follows_this_computer(self):
        self.assertEqual(timezone.chosen({"timezone": "Asia/Shanghai"}), ZoneInfo("Asia/Shanghai"))
        self.assertIs(timezone.chosen({"timezone": "UTC"}), datetime.timezone.utc)
        self.assertIsNone(timezone.chosen({"timezone": ""}))
        self.assertIsNone(timezone.chosen({"timezone": "Mars/Olympus"}), "a name set by hand that names no zone")


class ThisComputer(unittest.TestCase):
    """The zone $TZ, /etc/localtime's link or /etc/timezone names, when this computer's clock keeps it: the clock is
    made up as a C library that reads the zone keeps it, or as one that cannot read it keeps UTC."""

    def named(self, name):
        """Windows' C runtime reads no IANA name: none there."""
        return None if os.name == "nt" else name

    def test_tz_names_the_zone_this_computers_clock_keeps(self):
        """Asia/Tokyo on a UTC clock: a C library without the zone, which only zoneinfo finds (AgentCake's copy, the
        tzdata package, a folder of PYTHONTZPATH). Phoenix on Denver's clock: the same in November, not in May. The last
        is a path the C library looks for in its own folder, not where AgentCake runs."""
        tokyo, los_angeles, utc = zone("Asia/Tokyo"), zone("America/Los_Angeles"), datetime.timezone.utc
        for tz, clock, name in (("Asia/Tokyo", tokyo, "Asia/Tokyo"), (":America/Los_Angeles", los_angeles,
                                                                       "America/Los_Angeles"),
                                ("UTC", utc, "UTC"), ("", utc, "UTC"), ("JST-9", tokyo, None),
                                ("Asia/Tokyo", utc, None), ("America/Phoenix", zone("America/Denver"), None),
                                (":agentcake/data/zoneinfo/Asia/Tokyo", utc, None)):
            with computer(tz, clock):
                self.assertEqual(timezone.machine_name(NOVEMBER), self.named(name), repr(tz))

    def files(self, localtime, named=None):
        """This computer's /etc/localtime (a link to that path, or a copy when None) and /etc/timezone (with named in
        it, or none), in a folder of their own."""
        folder = tempfile.mkdtemp(prefix="cake-tz-")
        self.addCleanup(shutil.rmtree, folder)
        link, file = os.path.join(folder, "localtime"), os.path.join(folder, "timezone")
        if localtime:
            os.symlink(localtime, link)
        else:
            open(link, "wb").close()
        if named is not None:
            with open(file, "w", encoding="utf-8") as f:
                f.write(named)
        return mock.patch.multiple(timezone, LOCALTIME=link, TIMEZONE_FILE=file)

    @unittest.skipIf(os.name == "nt", "Windows has no /etc/localtime: test_windows_names_this_computer_by_no_zone")
    def test_without_tz_the_zone_etc_localtime_holds(self):
        database = tempfile.mkdtemp(prefix="cake-tz-")  # a timezone database's folder, as /var/db/timezone/tz/2026f's
        self.addCleanup(shutil.rmtree, database)
        os.makedirs(os.path.join(database, "zoneinfo", "America"))
        zone_file = os.path.join(database, "zoneinfo", "America", "Los_Angeles")
        shutil.copy(os.path.join(timezone.BUNDLED, "America", "Los_Angeles"), zone_file)
        los_angeles, utc = zone("America/Los_Angeles"), datetime.timezone.utc
        for localtime, named, clock, name, why in (
                (zone_file, None, los_angeles, "America/Los_Angeles", "a link into a timezone database's folder"),
                (os.path.join(database, "zoneinfo", "Europe", "Berlin"), None, utc, None,
                 "a link to no file: the C library reads no zone, keeps UTC"),
                (None, "Europe/Berlin\n", zone("Europe/Berlin"), "Europe/Berlin",
                 "a copy of the zone: Debian's /etc/timezone names it"),
                (None, "Etc/UTC\n", los_angeles, None,
                 "the host's zone mounted over an image's (Docker): the image's /etc/timezone names another"),
                (None, None, utc, None, "no name anywhere: none, never a guess"),
                (None, "/Asia\x00/Tokyo\n", utc, None, "a path with a NUL in it, which names no file: none")):
            with computer(None, clock), self.files(localtime, named):
                self.assertEqual(timezone.machine_name(NOVEMBER), name, why)
        link = os.path.join(database, "localtime")
        os.symlink(zone_file, link)
        with computer(timezone.TZ_FILE_MARK + link, los_angeles):
            self.assertEqual(timezone.machine_name(NOVEMBER), "America/Los_Angeles", "$TZ=:/etc/localtime")
        # $TZ=:/etc/localtime, which spares the C library a look at the file each time, reads the file it reads with no
        # $TZ: a copy of the zone there (a container's), named by Debian's /etc/timezone, is named the same.
        with self.files(None, "Europe/Berlin\n"), computer(timezone.TZ_FILE_MARK + timezone.LOCALTIME,
                                                           zone("Europe/Berlin")):
            self.assertEqual(timezone.machine_name(NOVEMBER), "Europe/Berlin", "$TZ=:/etc/localtime, a copy")


    def test_a_path_names_the_zone_its_longest_end_names(self):
        """As tzlocal reads the zone /etc/localtime links to: its links followed, the longest end of the path that is a
        zone's name. A timezone database's folder that is a link (to the folder of its release) and a zone of its posix/
        copy still name the zone."""
        folder = tempfile.mkdtemp(prefix="cake-tz-")
        self.addCleanup(shutil.rmtree, folder)
        release = os.path.join(folder, "releases", "2026f")
        for copy in ("Asia", os.path.join("posix", "Asia")):
            os.makedirs(os.path.join(release, copy))
            shutil.copy(os.path.join(timezone.BUNDLED, "Asia", "Tokyo"), os.path.join(release, copy, "Tokyo"))
        try:
            os.symlink(release, os.path.join(folder, "zoneinfo"), target_is_directory=True)
        except OSError as error:  # Windows, for an account without the right to make links
            self.skipTest(f"no link can be made here: {error}")
        for path in ("Asia/Tokyo", "posix/Asia/Tokyo"):
            with computer(timezone.TZ_FILE_MARK + os.path.join(folder, "zoneinfo", path), zone("Asia/Tokyo")):
                self.assertEqual(timezone.machine_name(NOVEMBER), self.named("Asia/Tokyo"), path)

    def test_a_zone_whose_file_went_away_names_nothing(self):
        """A zone of the folder zoneinfo read once (timezone._listed) whose file has gone since (a system's update): no
        name, as for a clock that keeps another zone, not an error on the settings page."""
        missing = zoneinfo.ZoneInfoNotFoundError("No time zone found with key Asia/Tokyo")
        with computer("Asia/Tokyo", zone("Asia/Tokyo")), mock.patch.object(timezone, "_zone", side_effect=missing):
            self.assertIsNone(timezone.machine_name(NOVEMBER))


class Short(unittest.TestCase):
    def test_this_computers_zone_is_called_what_its_clock_calls_it(self):
        for tz, november, july in (("UTC", "UTC", "UTC"), ("Asia/Tokyo", "JST", "JST"),
                                   ("America/Los_Angeles", "PST", "PDT"), ("Asia/Kathmandu", "UTC+05:45", "UTC+05:45"),
                                   ("America/Sao_Paulo", "UTC-03:00", "UTC-03:00")):
            with computer(None, zone(tz)):
                self.assertEqual((timezone.short(None, NOVEMBER), timezone.short(None, JULY)), (november, july), tz)

    def test_a_zone_set_is_called_what_its_clock_calls_it(self):
        for name, november, july in (("UTC", "UTC", "UTC"), ("America/Los_Angeles", "PST", "PDT"),
                                     ("Asia/Kolkata", "IST", "IST"), ("Asia/Kathmandu", "UTC+05:45", "UTC+05:45")):
            zone = timezone.chosen({"timezone": name})
            self.assertEqual((timezone.short(zone, NOVEMBER), timezone.short(zone, JULY)), (november, july), name)

    def test_a_clock_that_calls_its_zone_by_a_long_name_is_called_by_its_offset(self):
        """Windows' C library calls this computer's zone by its long name, in Windows' language: the pages write
        its offset then, as for a zone without an abbreviation."""
        for name, offset_h, called in (("Pacific Standard Time", -8, "UTC-08:00"), ("中国标准时间", 8, "UTC+08:00"),
                                       ("JST", 9, "JST")):
            clock = types.SimpleNamespace(tm_zone=name, tm_gmtoff=offset_h * 3600)
            with mock.patch.object(timezone.time, "localtime", return_value=clock):
                self.assertEqual(timezone.short(None, NOVEMBER), called, name)


class Listed(unittest.TestCase):
    def test_utc_then_every_zone_of_zone_tab_with_its_offset(self):
        zones = timezone.listed(NOVEMBER)
        names = [zone["name"] for zone in zones]
        self.assertEqual(zones[0], {"name": "UTC", "label": "UTC (UTC+00:00)"})
        self.assertEqual(names[1:], sorted(names[1:]))
        self.assertEqual(len(names), len(set(names)))
        self.assertGreater(len(names), 300)
        self.assertTrue(all(timezone.known(name) for name in names))
        by_name = {zone["name"]: zone["label"] for zone in zones}
        self.assertEqual(by_name["America/Los_Angeles"], "America / Los Angeles (UTC-08:00)")
        self.assertEqual(by_name["Asia/Kolkata"], "Asia / Kolkata (UTC+05:30)")
        self.assertEqual({zone["name"]: zone["label"] for zone in timezone.listed(JULY)}["America/Los_Angeles"],
                         "America / Los Angeles (UTC-07:00)")


class TheBundledDatabase:
    """The tests of the class mixed in after it on a computer without a timezone database of its own (Windows), which
    reads the one AgentCake brings."""

    def setUp(self):
        super().setUp()
        self.enterContext(DatabaseIn([]))


class NamesInTheBundledDatabase(TheBundledDatabase, Names):
    pass


class ThisComputerWithTheBundledDatabase(TheBundledDatabase, ThisComputer):
    pass


class ShortInTheBundledDatabase(TheBundledDatabase, Short):
    pass


class ListedFromTheBundledDatabase(TheBundledDatabase, Listed):
    pass


class DebiansDatabase:
    """The tests of the class mixed in after it on a computer whose timezone database also holds the file localtime, as
    Debian's and Ubuntu's do (/usr/share/zoneinfo/localtime, a link to /etc/localtime, there a copy of Etc/UTC as on a
    machine kept in UTC): zoneinfo lists it among the zones, but it names none. Found by the tests on Ubuntu 26.04:
    a copied /etc/localtime ends in that name, and /etc/timezone was never read."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.debian = tempfile.mkdtemp(prefix="cake-tz-")
        cls.addClassCleanup(shutil.rmtree, cls.debian)
        shutil.copy(os.path.join(timezone.BUNDLED, "Etc", "UTC"), os.path.join(cls.debian, "localtime"))

    def setUp(self):
        super().setUp()
        self.enterContext(DatabaseIn([self.debian, timezone.BUNDLED]))


class NamesInDebiansDatabase(DebiansDatabase, Names):
    pass


class ThisComputerWithDebiansDatabase(DebiansDatabase, ThisComputer):
    pass


class WhichDatabase(unittest.TestCase):
    def test_a_computer_without_one_reads_the_one_agentcake_brings(self):
        with DatabaseIn([]):
            self.assertTrue(timezone.known("Asia/Shanghai"))
            self.assertEqual(zoneinfo.TZPATH, (timezone.BUNDLED,))
            self.assertEqual(timezone.short(timezone.chosen({"timezone": "America/Los_Angeles"}), JULY), "PDT")

    def test_a_computer_with_one_reads_its_own_even_when_it_knows_fewer_zones(self):
        folder = tempfile.mkdtemp(prefix="cake-tz-")
        self.addCleanup(shutil.rmtree, folder)
        os.makedirs(os.path.join(folder, "Asia"))
        shutil.copy(os.path.join(timezone.BUNDLED, "Asia", "Tokyo"), os.path.join(folder, "Asia", "Tokyo"))
        with DatabaseIn([folder]):
            self.assertTrue(timezone.known("Asia/Tokyo"))
            self.assertFalse(timezone.known("Asia/Shanghai"), "only this computer's database is read")
            self.assertEqual(zoneinfo.TZPATH, (folder,))

    def test_windows_names_this_computer_by_no_zone(self):
        """Windows' C runtime takes its zone from Windows' settings, or a rule in $TZ, never an IANA name. The clock's
        zone is made first: zoneinfo reads the tzdata package by pathlib's paths, which os.name decides."""
        tokyo = zone("Asia/Tokyo")
        with mock.patch.object(os, "name", "nt"), computer("Asia/Tokyo", tokyo):
            self.assertIsNone(timezone.machine_name(NOVEMBER))

    def test_utc_needs_no_database(self):
        folder = tempfile.mkdtemp(prefix="cake-tz-")
        self.addCleanup(shutil.rmtree, folder)
        with DatabaseIn([]), mock.patch.object(timezone, "BUNDLED", os.path.join(folder, "missing")):
            self.assertFalse(timezone.known("Asia/Shanghai"))
            self.assertTrue(timezone.known("UTC"))
            self.assertIs(timezone.chosen({"timezone": "UTC"}), datetime.timezone.utc)
            self.assertEqual(timezone.short(timezone.chosen({"timezone": "UTC"}), NOVEMBER), "UTC")
            self.assertEqual(timezone.listed(NOVEMBER), [{"name": "UTC", "label": "UTC (UTC+00:00)"}])


class BundledFiles(unittest.TestCase):
    def test_every_file_is_a_compiled_zone_and_every_zone_the_settings_page_lists_has_one(self):
        names = []
        for folder, _, files in os.walk(timezone.BUNDLED):
            for name in files:
                path = os.path.join(folder, name)
                with open(path, "rb") as f:
                    self.assertEqual(f.read(len(b"TZif")), b"TZif", path)
                names.append(os.path.relpath(path, timezone.BUNDLED).replace(os.sep, "/"))
        self.assertIn("UTC", names)
        self.assertEqual(sorted(set(load("data/timezones.json")["zones"]) - set(names)), [])


if __name__ == "__main__":
    unittest.main()
