"""A failure this computer had is remembered briefly (agentcake/failure_wait.py); one of the data, until it changes.

    python3 -I -m unittest discover -s tests -p test_remembered_failures.py -v      (from the AgentCake folder)

A result that later evidence could change is remembered only when nothing later can outrank it, as Envoy's jwt_authn
keeps only the tokens that verified; a failure only briefly, as a DNS resolver keeps a failed resolution (RFC 9520
section 3.2: at least 1 second, at most 5 minutes, longer while it keeps failing). The city database this computer
could not open (too many open files) and a dated copy of the lists it could not read are tried again after first_s,
then after factor times as long each time in a row, never more than most_s; a new database or a new copy at once. One
whose own data fails (places that do not fit, a copy that is no JSON) waits for that data to change, since it would
only fail again (a session's likely intent: test_visit_intent_failures.py; a judgement: test_judging_failures.py).
failure_wait.clock is moved by hand: nothing sleeps.
"""
import errno
import gzip
import importlib
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import geo_fixtures  # noqa: E402
from test_geoip import GeoCase  # noqa: E402
from agentcake import datafiles, failure_wait, geoip  # noqa: E402

WAIT = datafiles.load("data/files.json")["failure_wait"]
ADDRESS = "192.0.2.10"  # a documentation address (RFC 5737), placed in made-up places
LOGGED = mock.patch("traceback.print_exc")  # the failures below are on purpose
PATIENCE_S = 30  # how long a test waits for another thread before it fails instead of hanging


def too_many_open_files(*args, **kwargs):
    raise OSError(errno.EMFILE, "Too many open files")


def no_memory(*args, **kwargs):
    raise MemoryError()


def raised_by_sqlite(case, *statements, busy=False):
    """The error SQLite raises at the last statement on a database of its own, run after the others; busy: while another
    connection holds the database."""
    folder = tempfile.mkdtemp(prefix="cake-sqlite-")
    case.addCleanup(shutil.rmtree, folder)
    holder = sqlite3.connect(os.path.join(folder, "a.db"), isolation_level=None)
    other = sqlite3.connect(os.path.join(folder, "a.db"), timeout=0)
    try:
        holder.execute("CREATE TABLE t(a PRIMARY KEY, b)")
        if busy:
            holder.execute("BEGIN EXCLUSIVE")
        for statement in statements:
            other.execute(statement)
    except sqlite3.Error as error:
        return error
    finally:
        holder.close()
        other.close()
    raise AssertionError("SQLite raised nothing")


def junk_database(case):
    """The error SQLite raises reading a database file of junk bytes: a damaged file."""
    folder = tempfile.mkdtemp(prefix="cake-sqlite-")
    case.addCleanup(shutil.rmtree, folder)
    with open(os.path.join(folder, "a.db"), "wb") as f:
        f.write(b"no database, only junk " * 64)
    con = sqlite3.connect(os.path.join(folder, "a.db"))
    try:
        con.execute("SELECT * FROM sqlite_master")
    except sqlite3.Error as error:
        return error
    finally:
        con.close()
    raise AssertionError("SQLite read junk bytes")


def in_a_thread(case, function, *args):
    """[what function(*args) gave] in another thread, failing after PATIENCE_S instead of hanging."""
    found = []
    thread = threading.Thread(target=lambda: found.append(function(*args)), daemon=True)
    thread.start()
    thread.join(PATIENCE_S)
    case.assertFalse(thread.is_alive(), "it answered")
    return found


class HeldBack:
    """geoip._OPENING, holding back the thread of one name just before it takes the lock, until go is set."""

    def __init__(self, name):
        self.lock, self.name, self.arrived, self.go = threading.Lock(), name, threading.Event(), threading.Event()

    def acquire(self, blocking=True, timeout=-1):
        if threading.current_thread().name == self.name and not self.arrived.is_set():
            self.arrived.set()
            self.go.wait(PATIENCE_S)
        return self.lock.acquire(blocking, timeout)

    def release(self):
        self.lock.release()


class Clock:
    """failure_wait.clock as a test moves it."""

    def __init__(self, case):
        self.now = 1000.0
        patcher = mock.patch.object(failure_wait, "clock", side_effect=lambda: self.now)
        patcher.start()
        case.addCleanup(patcher.stop)

    def move(self, seconds):
        self.now += seconds


def waits(count):
    """The first count waits in a row, from data/files.json: first_s, then factor times the one before, at most
    most_s."""
    found = [WAIT["first_s"]]
    while len(found) < count:
        found.append(min(found[-1] * WAIT["factor"], WAIT["most_s"]))
    return found


class TheWait(unittest.TestCase):
    def test_it_grows_from_its_first_wait_and_never_passes_five_minutes(self):
        found = [failure_wait.after()]
        while len(found) < 12:
            found.append(failure_wait.after(found[-1]))
        self.assertEqual(found, waits(12))
        self.assertEqual(found[:3], [WAIT["first_s"], WAIT["first_s"] * WAIT["factor"],
                                     WAIT["first_s"] * WAIT["factor"] ** 2])
        self.assertEqual(found[-2:], [WAIT["most_s"], WAIT["most_s"]])
        self.assertEqual(max(found), WAIT["most_s"])
        self.assertGreaterEqual(WAIT["first_s"], 1, "RFC 9520: at least 1 second")
        self.assertLessEqual(WAIT["most_s"], 5 * 60, "RFC 9520: at most 5 minutes")
        self.assertGreater(WAIT["factor"], 1, "longer while it keeps failing")

    def test_it_is_decided_without_opening_a_file(self):
        """A wait is decided while this computer cannot open files: its settings were read when the module was
        imported, as in a new process, whichever test ran before."""
        datafiles.load.cache_clear()
        self.addCleanup(datafiles.load.cache_clear)
        importlib.reload(failure_wait)  # nothing read or kept since the import
        with mock.patch.object(datafiles, "read", side_effect=too_many_open_files):
            self.assertEqual([failure_wait.after(), failure_wait.after(WAIT["first_s"])], waits(2))

    def test_whose_failure_it_is(self):
        io_error, short_read = sqlite3.OperationalError("disk I/O error"), sqlite3.OperationalError("disk I/O error")
        io_error.sqlite_errorname = "SQLITE_IOERR_FSYNC"  # an extended code, as SQLite would name it
        short_read.sqlite_errorname = "SQLITE_IOERR_SHORT_READ"  # fewer bytes than asked for: a file cut short
        computers = (OSError(errno.EMFILE, "Too many open files"), OSError(errno.ENOMEM, "Cannot allocate memory"),
                     PermissionError(errno.EACCES, "Permission denied"), MemoryError(),
                     raised_by_sqlite(self, "SELECT * FROM t", busy=True), io_error)
        datas = (FileNotFoundError(errno.ENOENT, "No such file"), IsADirectoryError(errno.EISDIR, "Is a directory"),
                 NotADirectoryError(errno.ENOTDIR, "Not a directory"), OSError(errno.ELOOP, "Too many levels"),
                 OSError(errno.ENAMETOOLONG, "File name too long"), gzip.BadGzipFile("Not a gzipped file"),
                 ValueError("no JSON"), KeyError("month"),
                 raised_by_sqlite(self, "INSERT INTO t VALUES ('{no json', 1)", "SELECT json_extract(a, '$.x') FROM t"),
                 raised_by_sqlite(self, "INSERT INTO t VALUES (1, 1)", "INSERT INTO t VALUES (1, 2)"),
                 sqlite3.ProgrammingError("Cannot operate on a closed database."), short_read, junk_database(self))
        self.assertEqual(computers[4].sqlite_errorname, "SQLITE_BUSY")
        self.assertEqual(datas[-1].sqlite_errorname, "SQLITE_NOTADB", "a damaged database file")
        for error in computers:
            self.assertTrue(failure_wait.this_computers(error), repr(error))
        for error in datas:
            self.assertFalse(failure_wait.this_computers(error), f"{error!r}: the data's, until it changes")


@geo_fixtures.server_only
class TheCityDatabase(GeoCase):
    def setUp(self):
        super().setUp()
        geo_fixtures.install(geoip.user_folder(), geo_fixtures.single(ADDRESS, "US"))
        self.clock = Clock(self)

    def failing(self, times, failure=too_many_open_files):
        """Opening the database fails (too many open files) the first `times` times; the tries it had."""
        real, tries = geoip._Places, []

        def places(path, count):
            tries.append(path)
            if len(tries) <= times:
                failure()
            return real(path, count)

        patcher = mock.patch.object(geoip, "_Places", side_effect=places)
        patcher.start()
        self.addCleanup(patcher.stop)
        return tries

    def test_one_this_computer_could_not_open_is_opened_again_after_a_wait(self):
        tries = self.failing(1)
        self.assertIsNone(geoip.place(ADDRESS), "no place for now")
        self.assertIn("Too many open files", geoip.status()["errors"][0])
        self.clock.move(WAIT["first_s"] - 1)
        self.assertIsNone(geoip.place(ADDRESS), "not before the wait is over")
        self.assertEqual(len(tries), 1)
        self.clock.move(1)
        self.assertEqual(geoip.place(ADDRESS)["country"], "US", "opened again once it is over")
        self.assertEqual(geoip.status()["month"], geo_fixtures.MONTH)
        self.clock.move(WAIT["most_s"] * 10)
        geoip.place(ADDRESS)
        self.assertEqual(len(tries), 2, "one that opened is kept: nothing to try again")

    def test_the_wait_grows_while_it_keeps_failing_and_never_passes_most_s(self):
        tries = self.failing(100)
        geoip.place(ADDRESS)
        for wait in waits(9):
            count = len(tries)
            self.clock.move(wait - 1)
            geoip.place(ADDRESS)
            self.assertEqual(len(tries), count, f"not before {wait} s")
            self.clock.move(1)
            geoip.place(ADDRESS)
            self.assertEqual(len(tries), count + 1, f"again after {wait} s")

    def test_no_memory_is_this_computers_too(self):
        tries = self.failing(1, no_memory)
        self.assertIsNone(geoip.place(ADDRESS), "no place for now, and the upload is taken")
        self.clock.move(WAIT["first_s"])
        self.assertEqual(geoip.place(ADDRESS)["country"], "US")
        self.assertEqual(len(tries), 2)

    def test_while_another_lookup_opens_it_again_the_others_do_not(self):
        """At the end of a wait one lookup opens the database again; the others meanwhile answer at once as before."""
        tries = self.failing(1)
        geoip.place(ADDRESS)
        self.clock.move(WAIT["first_s"])
        with geoip._OPENING:  # another lookup is opening it
            self.assertEqual(in_a_thread(self, geoip.place, ADDRESS), [None], "answered at once, as before")
            self.assertEqual(len(tries), 1, "not opened twice at once")
        self.assertEqual(geoip.place(ADDRESS)["country"], "US")

    def test_a_lookup_that_found_the_wait_over_before_another_opened_it_does_not_open_it_again(self):
        """A lookup finds the wait over; before it takes the lock, another lookup opens the database and lets the lock
        go. The first one then takes it at once, and uses what the other opened, so that a try failing a moment after
        another one opened it cannot put the error back for a longer wait."""
        tries = self.failing(1)
        geoip.place(ADDRESS)
        self.clock.move(WAIT["first_s"])
        held = HeldBack("late lookup")
        with mock.patch.object(geoip, "_OPENING", held):
            late = []
            lookup = threading.Thread(target=lambda: late.append(geoip.place(ADDRESS)), name="late lookup", daemon=True)
            lookup.start()
            try:
                self.assertTrue(held.arrived.wait(PATIENCE_S), "it found the wait over")
                self.assertEqual(geoip.place(ADDRESS)["country"], "US", "the other lookup opened it")
            finally:
                held.go.set()
                lookup.join(PATIENCE_S)
        self.assertFalse(lookup.is_alive(), "it took the lock without waiting")
        self.assertEqual(late[0]["country"], "US")
        self.assertEqual(len(tries), 2, "not opened again")

    def test_a_lookup_that_waited_for_another_to_open_a_new_database_uses_what_it_opened(self):
        geoip.place(ADDRESS)
        self.swap("NZ")
        started, finish, opened = threading.Event(), threading.Event(), []
        real = geoip._Places

        def slow(path, count):
            opened.append(path)
            started.set()
            finish.wait(PATIENCE_S)
            return real(path, count)

        with mock.patch.object(geoip, "_Places", side_effect=slow):
            first = threading.Thread(target=geoip.place, args=(ADDRESS,), daemon=True)
            first.start()
            second, waiting = [], threading.Thread(target=lambda: second.append(geoip.place(ADDRESS)), daemon=True)
            try:
                self.assertTrue(started.wait(PATIENCE_S))
                waiting.start()
                waiting.join(0.2)
                self.assertTrue(waiting.is_alive(), "it waits for the database being opened")
            finally:  # a failed check above leaves no lookup holding the lock into the next test
                finish.set()
                first.join(PATIENCE_S)
                if waiting.ident is not None:
                    waiting.join(PATIENCE_S)
        self.assertEqual(second[0]["country"], "NZ")
        self.assertEqual(len(opened), 1, "opened once")

    def swap(self, country):
        staging = os.path.join(self.home, "staging")
        geo_fixtures.install(staging, geo_fixtures.single(ADDRESS, country))
        retired = tempfile.mkdtemp(prefix="retired-", dir=self.home)
        os.replace(geoip.user_folder(), os.path.join(retired, "geo"))
        os.replace(staging, geoip.user_folder())

    def test_a_new_database_is_opened_at_once_even_during_a_wait(self):
        self.failing(1)
        geoip.place(ADDRESS)
        self.swap("NZ")
        self.assertEqual(geoip.place(ADDRESS)["country"], "NZ")

    def test_one_whose_places_do_not_fit_waits_for_another_database(self):
        """The same files fail the same way however often they are opened: a database cut short is opened again only
        once another one is swapped in (its about.json changes)."""
        places = os.path.join(geoip.user_folder(), geoip.FILES["places"])
        with open(places, "r+b") as f:
            f.truncate(os.path.getsize(places) - 1)
        with mock.patch.object(geoip, "_Places", wraps=geoip._Places) as opened:
            self.assertIsNone(geoip.place(ADDRESS))
            self.clock.move(WAIT["most_s"] * 12)
            self.assertIsNone(geoip.place(ADDRESS))
        self.assertEqual(opened.call_count, 1)
        self.assertIn("offsets", geoip.status()["errors"][0])
        self.swap("NZ")
        self.assertEqual(geoip.place(ADDRESS)["country"], "NZ", "another database is opened at once")

    def test_one_missing_a_file_waits_for_another_database(self):
        os.remove(os.path.join(geoip.user_folder(), geoip.FILES["places"]))
        with mock.patch.object(geoip, "_Places", wraps=geoip._Places) as opened:
            self.assertIsNone(geoip.place(ADDRESS))
            self.clock.move(WAIT["most_s"] * 12)
            self.assertIsNone(geoip.place(ADDRESS))
        self.assertEqual(opened.call_count, 1, "a file the database lacks stays missing until another is swapped in")


if __name__ == "__main__":
    unittest.main()
