"""What maintenance.py, /api/health and doctor's Memory line make of the guard against restart loops (restart_loop.py;
its decisions and records: test_restart_loop.py).

    python3 -I -m unittest discover -s tests -p test_restart_loop_upkeep.py -v      (from the AgentCake folder)

While the background work is held, an upkeep round does the light upkeep only (sealing, the space, checkpoints), and the
listeners are as ever; the first round after the hold does it all, the night work included, and the work is held no
more. maintenance.start records a stop that left a mark before it decides, and places the older tab sessions at once
only without a hold (later, the rounds place them, each within its time). On a server the young work is marked before
its first step runs (the watch's rounds then keep the mark: test_restart_loop.py). The log says a hold once;
/api/health gives the hold the upkeep decided, none before its first round, the same at every ask; doctor warns of it,
and of a lost restart, in at most 5 sentences and 54 words.
"""
import contextlib
import io
import os
import sys
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from test_restart_loop import (IN_A_ROW, LIMIT, LOOP, MB, MINUTE_MS, QUICK_S, Fresh, at, in_a_row,  # noqa: E402
                               restart)
from agentcake import doctor_memory, judge_stops, liveness, maintenance, restart_loop  # noqa: E402
from agentcake.doctor_lines import WARN  # noqa: E402
from agentcake.storage_config import SETTINGS  # noqa: E402
from agentcake.units import MS_PER_S, S_PER_MIN  # noqa: E402
from agentcake.wording import text  # noqa: E402

WAIT_S = 10  # how long a test waits for the upkeep thread
UPGRADE, NIGHT = "agentcake.visit_upgrade.step", "agentcake.recompress.run"
WATCH_S = 5  # the most a test runs the watch's loop: two rounds take milliseconds
HEAVY = (UPGRADE, "agentcake.target_details.step", "agentcake.judging.tick", "agentcake.visit_intent.refresh",
         "agentcake.visit_time.refresh", NIGHT)
LIGHT = ("agentcake.streams.seal", "agentcake.chunk_erase.note_round", "agentcake.space.reclaim_if_due",
         "agentcake.store.checkpoint_if_due")
ZONES = ({"timezone": "UTC"}, {"timezone": "Asia/Kathmandu"})


class Plugged:
    """Probes of a server: on AC power, idle."""

    def on_ac_power(self):
        return True

    def load_per_cpu(self):
        return 0.0


class Upkeep(Fresh):
    def setUp(self):
        super().setUp()
        limit = mock.patch("agentcake.process_memory.limit_bytes", return_value=LIMIT)
        limit.start()
        self.addCleanup(limit.stop)
        self.log = io.StringIO()

    def upkeep(self, watched=False):
        with mock.patch.object(liveness, "watched", return_value=watched):
            return maintenance.Upkeep(probes=Plugged())

    def steps(self, upkeep, now_ms, effects=None, light_ms=0):
        """One round at now_ms, at night, its steps stood in for (effects: what a step's stand-in does, by its name),
        its light steps taking light_ms by the clock: the names of those run. The rounds of a test share their pacing
        (next_heavy_ms), as serve's do; self.upgraded is the upgrade's stand-in, self.log the log."""
        with contextlib.ExitStack() as stack:
            stood_in = {name: stack.enter_context(mock.patch(name, side_effect=(effects or {}).get(name)))
                        for name in HEAVY + LIGHT}
            stack.enter_context(mock.patch.object(maintenance, "is_night", return_value=True))
            stack.enter_context(mock.patch.object(maintenance, "clock_ms", side_effect=[0, light_ms]))
            stack.enter_context(contextlib.redirect_stderr(self.log))
            upkeep.tick(now_ms)
        self.upgraded = stood_in[UPGRADE]
        return {name for name, step in stood_in.items() if step.called}

    def test_a_held_round_does_the_light_upkeep_only(self):
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS))
        with at(0):
            self.assertEqual(set(LIGHT), self.steps(self.upkeep(), self.now))
        self.assertIsNone(restart_loop.work_s())

    def test_the_first_round_after_the_hold_does_it_all_and_the_work_is_held_no_more(self):
        """The held round leaves the night work due; the rounds after the hold place the older tab sessions within
        their time (a deadline); a clock set back holds the work no more."""
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS))
        upkeep, left_s = self.upkeep(), LOOP["first_hold_s"] - S_PER_MIN  # the hold runs from a minute ago
        with at(0):
            self.steps(upkeep, self.now)
        with at(left_s):
            self.assertEqual(set(HEAVY + LIGHT), self.steps(upkeep, self.now + left_s * MS_PER_S))
        self.assertIsNotNone(self.upgraded.call_args.kwargs["deadline"])
        self.assertIsNotNone(restart_loop.work_s())
        self.assertEqual(set(HEAVY + LIGHT) - {NIGHT}, self.steps(upkeep, self.now))

    def test_without_restarts_every_round_does_it_all(self):
        self.assertEqual(set(HEAVY + LIGHT), self.steps(self.upkeep(), self.now))

    def test_a_hold_is_said_once_in_the_log(self):
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS))
        upkeep = self.upkeep()
        with at(0):
            self.steps(upkeep, self.now)
        with at(S_PER_MIN):
            self.steps(upkeep, self.now + MINUTE_MS)
        said = self.log.getvalue().splitlines()
        self.assertEqual(1, len(said), said)
        self.assertIn(f"{IN_A_ROW} times", said[0])
        self.assertIn(f"for {LOOP['first_hold_s'] // S_PER_MIN - 1} min,", said[0])  # from the last, a minute ago

    def test_on_a_server_the_work_is_marked_before_its_first_step_runs(self):
        """So that a stop in the work's first round counts too, as the kernel's OOM killer makes when memory jumps to
        the limit within seconds; the watch's rounds then keep the mark (test_restart_loop.py, Marked)."""
        self.keep(in_a_row(IN_A_ROW - 1, self.now - MINUTE_MS))
        seen = []
        with at(0):
            self.steps(self.upkeep(watched=True), self.now, {UPGRADE: lambda *args, **kwargs: seen.append(
                restart_loop.left())})
        self.assertEqual([{"at_ms": self.now, "work_s": 0, "limit_bytes": LIMIT}], seen)

    def test_a_memory_limit_that_cannot_be_read_ends_no_round(self):
        """At the limit of open files process_memory.limit_bytes raises (liveness._limit guards it): the round goes on,
        the hold decided as with no limit known, the mark written without one."""
        self.keep(in_a_row(IN_A_ROW - 1, self.now - MINUTE_MS))
        with mock.patch("agentcake.process_memory.limit_bytes", side_effect=OSError(24, "Too many open files")), at(0):
            self.assertEqual(set(HEAVY + LIGHT), self.steps(self.upkeep(watched=True), self.now))
        self.assertEqual({"at_ms": self.now, "work_s": 0}, restart_loop.left())

    def test_where_nothing_restarts_serve_the_work_is_not_marked(self):
        self.steps(self.upkeep(watched=False), self.now)
        self.assertIsNone(restart_loop.left())

    def start(self):
        """maintenance.start, its rounds stood in for, until its first round: the calls of the placing of the older
        tab sessions it made first."""
        ticked = threading.Event()
        self.addCleanup(judge_stops.STATE.update, {"armed": False})  # its settle() arms it: not for the tests after
        with mock.patch(UPGRADE) as upgraded, mock.patch("agentcake.visit_time.basis"), \
                mock.patch.object(maintenance.Upkeep, "tick", lambda upkeep, now_ms: ticked.set()), \
                contextlib.redirect_stderr(io.StringIO()):
            stop = maintenance.start(dict(SETTINGS, maintenance_tick_ms=1))
            try:
                self.assertTrue(ticked.wait(WAIT_S))
            finally:
                stop.set()
                for thread in threading.enumerate():
                    if thread.name == "cake-upkeep":
                        thread.join(WAIT_S)
        return upgraded.call_args_list

    def test_without_a_hold_the_older_sessions_are_placed_at_once(self):
        self.assertEqual([mock.call(mock.ANY, deadline=None)], self.start())
        self.assertIsNotNone(restart_loop.work_s())

    def test_the_first_placing_of_older_sessions_waits_for_the_hold_too(self):
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS))
        self.assertEqual([], self.start())
        self.assertIsNone(restart_loop.work_s())

    def test_a_start_counts_a_stop_that_left_a_mark_before_it_decides(self):
        self.keep(in_a_row(IN_A_ROW - 1, self.now - 3 * MINUTE_MS))
        self.marked(self.now - MINUTE_MS, 30)
        with mock.patch.object(liveness, "watched", return_value=True):
            self.assertEqual([], self.start())
        self.assertEqual(liveness.LOST, liveness.restarts()[-1]["why"])

    def test_health_asked_before_the_first_round_decides_nothing(self):
        """The listeners take requests while maintenance.start runs: an /api/health then must not decide the hold
        without the stop note_lost is about to count."""
        self.keep(in_a_row(IN_A_ROW - 1, self.now - 3 * MINUTE_MS))
        self.marked(self.now - MINUTE_MS, 30)
        with mock.patch("agentcake.process_memory.anon_bytes", return_value=100 * MB):
            self.assertIsNone(liveness.status()["hold"])
        with mock.patch.object(liveness, "watched", return_value=True):
            self.assertEqual([], self.start())

    def test_the_hold_is_asked_at_the_time_the_light_steps_end(self):
        """Sealing and the checkpoint can take seconds: asked at the round's start, the end said would move that much
        earlier at each round of the upkeep, and back at each /api/health."""
        upkeep = self.upkeep()
        with mock.patch.object(upkeep, "held", return_value=True) as held:
            self.steps(upkeep, self.now, light_ms=3500)
        held.assert_called_once_with(self.now + 3500)


class WatchRounds(unittest.TestCase):
    """liveness._loop: each round of the watch notes the young work (liveness.note_work), and a note that fails keeps
    no round from its memory and hang checks, nor from its ping to systemd's watchdog."""

    def watch(self, note_work):
        """The watch's loop, its rounds each OK, until the second round or WATCH_S: (the rounds run, the pings)."""
        stop, rounds = threading.Event(), []
        ends = threading.Timer(WATCH_S, stop.set)
        ends.start()
        self.addCleanup(ends.cancel)

        class Rounds:
            cfg = dict(liveness.settings(), check_s=0.001)

            def round(self):
                rounds.append(liveness.now_ms())
                if len(rounds) == 2:
                    stop.set()
                return liveness.OK

        with mock.patch.object(liveness, "note_work", note_work), mock.patch("agentcake.sd_notify.notify") as ping, \
                contextlib.redirect_stderr(io.StringIO()):
            liveness._loop(Rounds(), [], stop, None)
        return len(rounds), ping.call_count

    def test_each_round_of_the_watch_notes_the_work(self):
        noted = mock.Mock()
        self.assertEqual((2, 2), self.watch(noted))
        self.assertEqual(2, noted.call_count)

    def test_a_note_that_fails_keeps_no_round_from_its_checks_and_its_ping(self):
        """note_work writes the mark's file, and may rewrite the restarts' file: a full disk there must not stop the
        watch's memory and hang checks, nor its pings, or systemd's watchdog would end serve."""
        self.assertEqual((2, 2), self.watch(mock.Mock(side_effect=OSError("No space left on device"))))


class Health(Fresh):
    def status(self, now=None):
        with mock.patch("agentcake.process_memory.limit_bytes", return_value=LIMIT), \
                mock.patch("agentcake.process_memory.anon_bytes", return_value=100 * MB), \
                mock.patch.object(liveness, "now_ms", return_value=self.now if now is None else now):
            return liveness.status()

    def decide(self):
        """The upkeep's first round: it decides the hold (maintenance.Upkeep.held)."""
        restart_loop.hold(liveness.restarts(), self.now, lambda: LIMIT)

    def test_health_gives_the_hold_the_same_at_every_ask(self):
        last = self.now - MINUTE_MS
        self.keep(in_a_row(IN_A_ROW, last))
        hold = {"until_ms": last + LOOP["first_hold_s"] * MS_PER_S, "restarts": IN_A_ROW}
        with at(0):
            self.decide()
            self.assertEqual(hold, self.status()["hold"])
        with at(S_PER_MIN):
            self.assertEqual(hold, self.status(self.now + MINUTE_MS)["hold"])

    def test_no_hold_is_none(self):
        self.keep(in_a_row(IN_A_ROW - 1, self.now - MINUTE_MS))
        self.assertIsNone(self.status()["hold"])
        restart_loop._process.clear()
        self.keep(in_a_row(IN_A_ROW, self.now - MINUTE_MS))
        restart_loop.begin()
        self.assertIsNone(self.status()["hold"])


class DoctorLine(Fresh):
    def lines(self, hold, c, used=100 * MB, restarts=()):
        memory = {"used_bytes": used, "limit_bytes": LIMIT, "restarts": list(restarts), "hold": hold}
        return doctor_memory.lines({"memory": memory}, c)

    def assert_fits(self, info):
        self.assertLessEqual(len([s for s in info.replace(". ", ".\n").splitlines() if s.strip()]), 5, info)
        self.assertLessEqual(len(info.split()), 54, info)

    def test_a_hold_is_a_warning_that_says_until_when_in_words_that_fit(self):
        kept = liveness.settings()["restarts_kept"]
        restarts = in_a_row(kept, self.now - MINUTE_MS)
        until = self.now + LOOP["most_hold_s"] * MS_PER_S
        for c in ZONES:
            (_, verdict, info), = self.lines({"until_ms": until, "restarts": kept}, c, LIMIT - MB, restarts)
            self.assertEqual(WARN, verdict, info)
            self.assertIn(doctor_memory._clock(until, c), info)
            self.assertIn(f"{kept} times", info)
            self.assert_fits(info)

    def test_the_warning_comes_from_the_hold(self):
        """Little memory used and no restart listed, which pass without a hold; the count is the hold's."""
        until = self.now + LOOP["first_hold_s"] * MS_PER_S
        (_, verdict, info), = self.lines({"until_ms": until, "restarts": IN_A_ROW + 1}, ZONES[0])
        self.assertEqual(WARN, verdict, info)
        self.assertIn(doctor_memory._clock(until, ZONES[0]), info)
        self.assertIn(f"{IN_A_ROW + 1} times", info)
        (_, verdict, info), = self.lines(None, ZONES[0])
        self.assertIs(True, verdict, info)

    def test_without_a_hold_the_line_is_as_it_was(self):
        last = restart(self.now - MINUTE_MS)
        (_, verdict, info), = self.lines(None, ZONES[0], restarts=[last])
        self.assertEqual(WARN, verdict)
        self.assertTrue(info.startswith(f"AgentCake restarted itself in the last 7 days, most recently at "
                                        f"{doctor_memory._clock(last['at_ms'], ZONES[0])}, because it used 480 MB of "
                                        "the 600 MB it may use. Restarts: 1. AgentCake uses 100 MB of the 600 MB it "
                                        "may use. If this keeps happening, raise the memory limit."), info)

    def test_a_lost_restart_says_so_in_words_that_fit(self):
        for c in ZONES:
            (_, verdict, info), = self.lines(None, c, restarts=[restart(self.now - MINUTE_MS, liveness.LOST)])
            self.assertEqual(WARN, verdict, info)
            self.assertIn(text("doctor_memory_why_lost"), info)
            self.assert_fits(info)


if __name__ == "__main__":
    unittest.main()
