"""The guard against restart loops: agentcake/restart_loop.py, and the restarts and the mark liveness.py keeps for it.

    python3 -I -m unittest discover -s tests -p test_restart_loop.py -v      (from the AgentCake folder)

serve's watch restarts it near its memory limit (liveness.py), and systemd and Docker start it again however often it
stops: when what brings it there comes back after each start, as judging a session too large for the limit does, it
restarts without end. Each restart records how long the background work had run (work_s); a stop serve could not record
(the kernel's OOM killer, systemd's watchdog, a crash) leaves the mark it keeps while that work is young, and the next
start records it as a restart (lost). restarts_in_a_row of them in a row, each within quick_s of the work's start, hold
the work back at the next start: first_hold_s from the last of them, factor times as long for each further one, at most
most_hold_s, decided once by the process and ended by its own clock. A restart while the work was held, before it began,
or recorded before 0.6.7 has no work_s and counts neither way; one after quick_s of work ends the series, so does a run
whose work reaches quick_s, and so does a restart under a lower memory limit than serve has now. SERVER.md says the
numbers data/liveness.json has. Upkeep, /api/health and doctor: test_restart_loop_upkeep.py.
"""
import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
import cake_home  # noqa: E402
from agentcake import liveness, paths, process_memory, restart_loop, serve_stop  # noqa: E402
from agentcake.datafiles import load  # noqa: E402
from agentcake.units import MS_PER_S, S_PER_HOUR, S_PER_MIN  # noqa: E402

LOOP = load("data/liveness.json")["loop"]
IN_A_ROW, QUICK_S = LOOP["restarts_in_a_row"], LOOP["quick_s"]
MB = 1024 * 1024
LIMIT = 600 * MB
MINUTE_MS = S_PER_MIN * MS_PER_S
DAY_MS = 24 * S_PER_HOUR * MS_PER_S
ON_A_SERVER = {"public_listen": "127.0.0.1:8080"}  # where the watch runs (liveness.watched)
START = 1000.0  # the process's own clock (restart_loop.monotonic) when its work begins


def restart(at_ms, why=liveness.MEMORY, work_s=60, limit=LIMIT):
    """One restart as liveness writes it: a memory one, a stalled one or a lost one, under limit (None: one recorded
    without it, before 0.6.7); work_s None for one with none (held, before the work began, or before 0.6.7)."""
    facts = {"used_bytes": limit * 4 // 5} if why == liveness.MEMORY else {}
    facts.update({"address": "[::]:8080"} if why == liveness.STALLED else {})
    entry = {"at_ms": at_ms, "why": why, **facts, **({"limit_bytes": limit} if limit is not None else {})}
    if work_s is not None:
        entry["work_s"] = work_s
    return entry


def in_a_row(count, last_ms, **kwargs):
    """count quick restarts a minute apart, oldest first, the last at last_ms."""
    return [restart(last_ms - (count - 1 - i) * MINUTE_MS, **kwargs) for i in range(count)]


def held_for_s(count):
    """How long count quick restarts in a row hold the work, by the settings."""
    hold_s = LOOP["first_hold_s"]
    for _ in range(count - IN_A_ROW):
        hold_s = min(hold_s * LOOP["factor"], LOOP["most_hold_s"])
    return hold_s


def at(seconds):
    """The process's own clock at seconds after START, for restart_loop."""
    return mock.patch.object(restart_loop, "monotonic", return_value=START + seconds)


class Fresh(unittest.TestCase):
    """A process whose background work has not begun and whose hold is not decided, with a scratch data folder."""

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        state = mock.patch.dict(restart_loop._process, clear=True)
        state.start()
        self.addCleanup(state.stop)
        self.now = liveness.now_ms()

    def hold(self, entries, limit=LIMIT, now=None):
        """The hold a process that has just started decides from entries: its first ask."""
        restart_loop._process.clear()
        return restart_loop.hold(entries, self.now if now is None else now, lambda: limit)

    def keep(self, entries):
        with open(os.path.join(paths.home(), liveness.settings()["restarts_file"]), "w", encoding="utf-8") as f:
            json.dump(entries, f)

    def working(self, at_ms, work_s, limit=LIMIT):
        """A process whose work has run work_s by at_ms and marked it so (restart_loop.mark)."""
        restart_loop._process.clear()  # it starts
        with at(0):
            restart_loop.begin()
        with at(work_s):
            restart_loop.mark(at_ms, limit)

    def marked(self, at_ms, work_s, limit=LIMIT):
        """The mark a process leaves when it ends while its work has run work_s."""
        self.working(at_ms, work_s, limit)
        restart_loop._process.clear()  # it ends; the next one starts


class Hold(Fresh):
    def test_fewer_quick_restarts_in_a_row_than_needed_hold_nothing(self):
        self.assertIsNone(self.hold(in_a_row(IN_A_ROW - 1, self.now - MINUTE_MS)))
        self.assertIsNone(self.hold([]))

    def test_quick_restarts_in_a_row_hold_the_work_from_the_last(self):
        last = self.now - MINUTE_MS
        self.assertEqual({"until_ms": last + LOOP["first_hold_s"] * MS_PER_S, "restarts": IN_A_ROW},
                         self.hold(in_a_row(IN_A_ROW, last)))

    def test_each_further_one_holds_factor_times_as_long_up_to_most_hold_s(self):
        last, kept = self.now - MS_PER_S, liveness.settings()["restarts_kept"]
        for count in range(IN_A_ROW, kept + 1):
            self.assertEqual({"until_ms": last + held_for_s(count) * MS_PER_S, "restarts": count},
                             self.hold(in_a_row(count, last)))
        self.assertEqual(LOOP["most_hold_s"], held_for_s(kept))  # the longest hold comes within the restarts kept

    def test_a_hold_that_is_over_holds_nothing(self):
        self.assertIsNone(self.hold(in_a_row(IN_A_ROW, self.now - LOOP["first_hold_s"] * MS_PER_S)))

    def test_a_hold_is_decided_once_and_ends_after_its_time_whatever_the_clock_says(self):
        """Restarts recorded under a clock a day ahead: decided again at each ask, the end would move on with the clock
        and the work stay held. Decided at the first ask, it ends first_hold_s later by the process's own clock, though
        the wall clock is a day ahead or behind at an ask."""
        entries, hold_s = in_a_row(IN_A_ROW, self.now + DAY_MS), LOOP["first_hold_s"]
        with at(0):
            first = restart_loop.hold(entries, self.now, lambda: LIMIT)
        self.assertEqual({"until_ms": self.now + hold_s * MS_PER_S, "restarts": IN_A_ROW}, first)
        with at(hold_s - 1):
            self.assertEqual(first, restart_loop.hold(entries, self.now + (hold_s - 1) * MS_PER_S, lambda: LIMIT))
        for set_by in (DAY_MS, -DAY_MS):
            with at(1):
                self.assertEqual(IN_A_ROW, restart_loop.hold(entries, self.now + set_by, lambda: LIMIT)["restarts"])
        with at(hold_s):
            self.assertIsNone(restart_loop.hold(entries, self.now - DAY_MS, lambda: LIMIT))

    def test_a_hold_ends_by_the_process_clock_when_its_last_restart_was_a_while_ago(self):
        """The hold runs from the last restart, a minute ago: its end by the process's clock is the minute sooner."""
        left_s = LOOP["first_hold_s"] - S_PER_MIN
        entries = in_a_row(IN_A_ROW, self.now - MINUTE_MS)
        with at(0):
            self.assertEqual(IN_A_ROW, restart_loop.hold(entries, self.now, lambda: LIMIT)["restarts"])
        with at(left_s - 1):
            self.assertIsNotNone(restart_loop.hold(entries, self.now - DAY_MS, lambda: LIMIT))
        with at(left_s):
            self.assertIsNone(restart_loop.hold(entries, self.now + DAY_MS, lambda: LIMIT))

    def test_the_end_said_follows_a_wall_clock_set_while_the_work_is_held(self):
        """A server whose clock comes back wrong (a Raspberry Pi's fake-hwclock) and is set right by NTP during the
        hold: the end is said by the clock of each ask, as it comes by the process's own; the same at every ask while
        that clock keeps time."""
        left_s, set_by = LOOP["first_hold_s"] - S_PER_MIN, 30 * MINUTE_MS
        entries = in_a_row(IN_A_ROW, self.now - MINUTE_MS)
        with at(0):
            restart_loop.hold(entries, self.now, lambda: LIMIT)
        for seconds in (2 * S_PER_MIN, 3 * S_PER_MIN):
            with at(seconds):
                asked = self.now + set_by + seconds * MS_PER_S
                self.assertEqual({"until_ms": self.now + set_by + left_s * MS_PER_S, "restarts": IN_A_ROW},
                                 restart_loop.hold(entries, asked, lambda: LIMIT))

    def test_a_memory_limit_that_cannot_be_read_is_none_known(self):
        """At the limit of open files process_memory.limit_bytes raises (liveness._limit guards it too): the hold is
        decided, and asked again, as with no limit known."""
        def unreadable():
            raise OSError(24, "Too many open files")

        entries = in_a_row(IN_A_ROW, self.now - MINUTE_MS)
        with at(0):
            self.assertEqual(IN_A_ROW, restart_loop.hold(entries, self.now, unreadable)["restarts"])
        with at(1):
            self.assertEqual(IN_A_ROW, restart_loop.hold(entries, self.now, unreadable)["restarts"])

    def test_a_restart_after_quick_s_of_work_ends_the_series(self):
        last = self.now - MINUTE_MS
        slow = restart(last - 5 * MINUTE_MS, work_s=QUICK_S)
        earlier = in_a_row(IN_A_ROW, last - 10 * MINUTE_MS)
        self.assertIsNone(self.hold(earlier + [slow] + in_a_row(IN_A_ROW - 1, last)))
        self.assertEqual(IN_A_ROW, self.hold(earlier + [slow] + in_a_row(IN_A_ROW, last))["restarts"])

    def test_restarts_without_work_s_count_neither_way(self):
        """Restarts while the work was held, before it began, or recorded before 0.6.7: neither in the series nor its
        end. The hold runs from the last quick one."""
        quick = [restart(self.now - minutes * MINUTE_MS) for minutes in (6, 4, 2)]
        mixed = [quick[0], restart(self.now - 5 * MINUTE_MS, work_s=None), quick[1],
                 restart(self.now - 3 * MINUTE_MS, liveness.STALLED, work_s=None), quick[2],
                 restart(self.now - MINUTE_MS, work_s=None)]
        self.assertEqual({"until_ms": quick[-1]["at_ms"] + LOOP["first_hold_s"] * MS_PER_S, "restarts": IN_A_ROW},
                         self.hold(mixed))

    def test_work_s_of_another_shape_counts_neither_way(self):
        """One in the middle: counted, the series would be one longer; taken for its end, too short to hold."""
        for odd in ("60", -1, True, 1.5, None, [60]):
            entries = in_a_row(IN_A_ROW + 1, self.now - MINUTE_MS)
            entries[1]["work_s"] = odd
            self.assertEqual(IN_A_ROW, self.hold(entries)["restarts"], odd)

    def test_a_restart_under_a_lower_memory_limit_than_now_ends_the_series(self):
        """The limit was raised, as doctor says to: the next start tries the work at once; quick restarts under the new
        limit make a series of their own. A restart of any kind counts so once it recorded its limit."""
        for why in (liveness.MEMORY, liveness.STALLED, liveness.LOST):
            entries = in_a_row(IN_A_ROW, self.now - 5 * MINUTE_MS, why=why)
            self.assertIsNone(self.hold(entries, limit=LIMIT + MB), why)
            for same_lower_or_unknown in (LIMIT, LIMIT - MB, None):
                self.assertEqual(IN_A_ROW, self.hold(entries, limit=same_lower_or_unknown)["restarts"], why)
            again = in_a_row(IN_A_ROW, self.now - MINUTE_MS, why=why, limit=LIMIT + MB)
            self.assertEqual(IN_A_ROW, self.hold(entries + again, limit=LIMIT + MB)["restarts"], why)

    def test_a_limit_raised_while_the_work_is_held_ends_the_hold_for_good(self):
        """systemd applies a new MemoryMax to a running service (daemon-reload, set-property): each ask checks it."""
        entries = in_a_row(IN_A_ROW, self.now - MINUTE_MS)
        with at(0):
            self.assertEqual(IN_A_ROW, restart_loop.hold(entries, self.now, lambda: LIMIT)["restarts"])
        with at(1):
            self.assertIsNone(restart_loop.hold(entries, self.now, lambda: LIMIT + MB))
        with at(2):
            self.assertIsNone(restart_loop.hold(entries, self.now, lambda: LIMIT))  # lowered again: still over

    def test_a_memory_limit_taken_away_ends_the_series_too(self):
        """Without a cgroup limit, serve's limit is the machine's memory (process_memory.limit_bytes): more than any
        limit a restart recorded. None, no limit known, is off Linux, where the memory watch does not run."""
        entries = in_a_row(IN_A_ROW, self.now - MINUTE_MS)
        with mock.patch.object(process_memory, "_linux", return_value=True), \
                mock.patch.object(process_memory, "_cgroup_limit", return_value=None), \
                mock.patch.object(process_memory, "_machine_bytes", return_value=16 * LIMIT):
            self.assertIsNone(restart_loop.hold(entries, self.now, process_memory.limit_bytes))

    def test_restarts_recorded_without_their_limit_count_without_asking_it(self):
        def unasked():
            raise AssertionError("the memory limit was asked")

        entries = in_a_row(IN_A_ROW, self.now - MINUTE_MS, why=liveness.STALLED, limit=None)
        self.assertEqual(IN_A_ROW, restart_loop.hold(entries, self.now, unasked)["restarts"])

    def test_once_the_work_has_begun_nothing_is_held(self):
        restart_loop.begin()
        self.assertIsNone(restart_loop.hold(in_a_row(IN_A_ROW, self.now - MINUTE_MS), self.now, lambda: LIMIT))


class Recorded(Fresh):
    def test_a_restart_records_how_long_the_work_had_run_and_its_limit(self):
        with at(0):
            restart_loop.begin()
        with at(61.4), mock.patch.object(process_memory, "limit_bytes", return_value=LIMIT):
            liveness._record(liveness.STALLED, {"address": "127.0.0.1:8080", "seconds": 60}, liveness.settings())
        (entry,) = liveness.restarts()
        self.assertEqual((61, LIMIT), (entry["work_s"], entry["limit_bytes"]))

    def test_a_restart_before_the_work_began_records_none(self):
        liveness._record(liveness.MEMORY, {"used_bytes": 480 * MB, "limit_bytes": LIMIT}, liveness.settings())
        (entry,) = liveness.restarts()
        self.assertNotIn("work_s", entry)

    def test_a_hand_edited_entry_without_its_time_is_left_out(self):
        """Left out of the restarts the upkeep decides from (maintenance.Upkeep: liveness.restarts), and so of the hold
        /api/health then gives."""
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS) + [{"work_s": 60, "why": liveness.MEMORY}])
        self.assertEqual(IN_A_ROW, len(liveness.restarts()))
        restart_loop.hold(liveness.restarts(), self.now, lambda: LIMIT)
        with mock.patch.object(process_memory, "limit_bytes", return_value=LIMIT):
            self.assertEqual(IN_A_ROW, liveness.status()["hold"]["restarts"])


class Marked(Fresh):
    """While the work is younger than quick_s, a server keeps a mark in the data folder; the stops serve makes itself
    take it away, and a start that finds it records the stop it stands for."""

    def lost(self, c=ON_A_SERVER):
        log = io.StringIO()
        with contextlib.redirect_stderr(log), mock.patch("agentcake.sd_notify.watchdog_s", return_value=None):
            liveness.note_lost(c)
        return log.getvalue()

    def test_a_start_after_a_stop_that_left_a_mark_records_it_as_a_restart(self):
        self.marked(self.now, 90)
        said = self.lost()
        self.assertEqual([{"at_ms": self.now, "why": liveness.LOST, "work_s": 90, "limit_bytes": LIMIT}],
                         liveness.restarts())
        self.assertIsNone(restart_loop.left())
        self.assertEqual(1, len(said.splitlines()), said)

    def test_stops_that_left_marks_in_a_row_hold_the_work(self):
        """The loop the watch never sees: memory that jumps to the limit between two of its checks, and the kernel
        ends serve."""
        for minutes_ago in range(IN_A_ROW, 0, -1):
            self.marked(self.now - minutes_ago * MINUTE_MS, 30)
            self.lost()
        self.assertEqual(IN_A_ROW, self.hold(liveness.restarts())["restarts"])

    def test_where_nothing_restarts_serve_a_mark_records_nothing(self):
        self.marked(self.now, 90)
        self.assertEqual("", self.lost({}))
        self.assertEqual([], liveness.restarts())
        self.assertIsNone(restart_loop.left())

    def test_the_stops_serve_makes_itself_take_the_mark_away_for_good(self):
        """SIGTERM, Ctrl+C, POST /api/stop: no restart to count; a restart the watch recorded: not counted again. A
        round of the work after the stop, before the process ends, marks nothing."""
        recorded = (lambda: liveness._record(liveness.MEMORY, {"used_bytes": 480 * MB, "limit_bytes": LIMIT},
                                             liveness.settings()))
        for stop in (lambda: serve_stop.stop_serving([]), recorded):
            self.working(self.now, 90)
            stop()
            self.assertIsNone(restart_loop.left())
            with at(100):
                restart_loop.mark(self.now + 10 * MS_PER_S, LIMIT)
            self.assertIsNone(restart_loop.left())

    def test_a_mark_of_another_shape_is_none(self):
        path = os.path.join(paths.home(), LOOP["work_file"])
        for odd in ("[]", "{}", '{"at_ms": "1", "work_s": 1}', '{"at_ms": 1, "work_s": -1}', "not json"):
            with open(path, "w", encoding="utf-8") as f:
                f.write(odd)
            self.assertIsNone(restart_loop.left(), odd)

    def test_the_watch_keeps_the_mark_and_settles_the_work_once_it_has_run_quick_s(self):
        """A round of the work can take minutes (the first placing of older sessions has no deadline): marked only as a
        round began, a stop in its middle would be recorded at that time, with the work_s then, a quick one though the
        work had run longer, and its hold would run from too early. Each round of the watch (check_s) marks it anew."""
        self.keep(in_a_row(IN_A_ROW - 1, self.now - MINUTE_MS))
        self.working(self.now, 0)
        with mock.patch.object(process_memory, "limit_bytes", return_value=LIMIT):
            with at(125):
                liveness.note_work(self.now + 125 * MS_PER_S)
            self.assertEqual({"at_ms": self.now + 125 * MS_PER_S, "work_s": 125, "limit_bytes": LIMIT},
                             restart_loop.left())
            with at(QUICK_S):
                liveness.note_work(self.now + QUICK_S * MS_PER_S)
            self.assertIsNone(restart_loop.left())
            self.assertEqual([], [entry for entry in liveness.restarts() if "work_s" in entry])
            with at(QUICK_S + 10), mock.patch.object(liveness, "settle") as again:
                liveness.note_work(self.now + (QUICK_S + 10) * MS_PER_S)
        again.assert_not_called()  # settled once: the restarts' file is not rewritten at each round after
        self.assertIsNone(restart_loop.left(), "settled: marked no more")

    def test_before_the_work_begins_the_watch_marks_nothing(self):
        liveness.note_work(self.now)
        self.assertIsNone(restart_loop.left())

    def test_work_that_has_run_quick_s_ends_the_series_before_it(self):
        """A healthy run ends the series, as Kubernetes forgets a container's back-off after 10 minutes of running:
        quick restarts weeks apart are not in a row. Their work_s goes; their record stays."""
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS))
        self.marked(self.now, QUICK_S - 1)
        liveness.settle()
        self.assertIsNone(restart_loop.left())
        self.assertEqual(IN_A_ROW, len(liveness.restarts()))
        self.assertIsNone(self.hold(liveness.restarts() + in_a_row(IN_A_ROW - 1, self.now + MINUTE_MS)))


class Docs(unittest.TestCase):
    def test_server_md_says_the_numbers_the_data_has(self):
        with open(os.path.join(os.path.dirname(HERE), "SERVER.md"), encoding="utf-8") as f:
            said = " ".join(f.read().split())
        self.assertEqual(2, LOOP["factor"], "SERVER.md says twice as long")
        minutes = QUICK_S // S_PER_MIN
        for phrase in (f"stops {IN_A_ROW} times in a row within {minutes} minutes of starting its background work",
                       f"The hold lasts {LOOP['first_hold_s'] // S_PER_MIN} minutes at first",
                       f"it lasts twice as long, up to {LOOP['most_hold_s'] // S_PER_HOUR} hours",
                       f"Once that work runs for {minutes} minutes, the count starts again",
                       "Raising the memory limit ends the hold, and the count starts again",
                       f"| `{LOOP['work_file']}` |"):
            self.assertIn(phrase, said)


if __name__ == "__main__":
    unittest.main()
