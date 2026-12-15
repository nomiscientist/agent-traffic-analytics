"""Background upkeep of the replay chunks: agentcake/maintenance.py.

    python3 -I -m unittest discover -s tests -p test_maintenance.py -v      (from the cake folder)

Every round seals the windows that went quiet; the heavy night work (recompress, reclaim) runs only at night, on AC
power, with the computer idle and cake quiet. The clock and the power and load probes are passed in: nothing sleeps.
The upkeep thread itself runs in one test, its rounds 1 ms apart: a round whose error cannot be written to cake.log (the
disk full) does not end it.
Windows' power source is asked of a C function of the test's own (FakeKernel32); only on Windows is Windows' own called.
"""
import contextlib
import ctypes
import errno
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cake_home  # noqa: E402
from agentcake import files, judge_stops, maintenance, replay_chunks, store, streams  # noqa: E402
from agentcake.storage_config import EPOCH, ONE_MS, SETTINGS, ms_from_days  # noqa: E402
from windows_fixtures import in_use  # noqa: E402

DAY = ms_from_days(1)
WAIT_S = 10  # how long a test waits for the upkeep thread


def local_ms(hour):
    """Epoch ms of 2026-11-12 at `hour`:30 local time."""
    return (datetime(2026, 11, 12, hour, 30).astimezone() - EPOCH) // ONE_MS


class Probes:
    def __init__(self, ac=True, load=0.0):
        self.ac, self.load = ac, load

    def on_ac_power(self):
        return self.ac

    def load_per_cpu(self):
        return self.load


class Rounds(unittest.TestCase):
    def setUp(self):
        cake_home.scratch(self.addCleanup)
        self.night = local_ms(SETTINGS["recompress_night_hours"][0])
        con = store.db()
        old = self.night - 20 * DAY
        streams.append(con, "old", "rrweb", [(old + i, json.dumps({"type": 3, "i": i})) for i in range(0, 30_000, 100)], old)
        streams.seal(con, old + 60_000, force=True)
        arrived = self.night - SETTINGS["seal_idle_ms"]  # the open session's last batch, as collect records it
        con.execute("INSERT INTO sessions(id, start_ms, end_ms) VALUES('open', ?, ?)", (arrived, arrived))
        streams.append(con, "open", "raw", [(self.night, {"ty": "click"})], arrived)
        con.commit()
        con.close()

    def count(self, sql):
        con = store.db()
        try:
            return con.execute(sql).fetchone()[0]
        finally:
            con.close()

    def test_a_round_seals_quiet_windows(self):
        upkeep = maintenance.Upkeep(probes=Probes(ac=False))
        upkeep.tick(self.night)
        self.assertEqual(self.count("SELECT COUNT(*) FROM open_chunks"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM chunks WHERE session_id='open'"), 1)

    def test_a_window_nested_deeper_than_python_recursion_is_sealed_with_the_others(self):
        """An upload holds any JSON: a replay event nested 1,500 levels deep with a stylesheet's key, in a session
        whose windows come first. A round seals its window and the others, and judges; the next round writes no chunk
        again, so the replay files do not grow."""
        levels = 1_500  # written as text: json.dumps on Python 3.11 writes no more levels than its recursion goes
        deep = ('{"type": 2, "data": {"node": ' + "[" * levels + "]" * levels + ', "_cssText": "' + "x" * 600
                + '"}, "timestamp": ' + str(self.night) + "}")
        con = store.db()
        streams.append(con, "0-deep", "rrweb", [(self.night, deep)], self.night - SETTINGS["seal_idle_ms"])
        con.commit()
        con.close()
        with mock.patch("agentcake.judging.tick") as judged:
            maintenance.Upkeep(probes=Probes(ac=False)).tick(self.night)
        judged.assert_called_once_with(self.night)
        self.assertEqual(self.count("SELECT COUNT(*) FROM open_chunks"), 0)
        self.assertEqual(self.count("SELECT COUNT(*) FROM chunks WHERE session_id IN ('0-deep', 'open')"), 2)
        held = self.replay_bytes()
        with mock.patch("agentcake.judging.tick"):
            maintenance.Upkeep(probes=Probes(ac=False)).tick(self.night + SETTINGS["seal_idle_ms"])
        self.assertEqual(self.replay_bytes(), held)

    def test_a_failing_sealing_holds_back_none_of_the_rest_of_the_round(self):
        """Sealing that fails as a whole (not one window: streams.seal itself) goes to cake.log, and the round still
        notes the chunk files written, gives space back, makes its checkpoint, upgrades, judges and does the night work;
        the next round seals."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        log = io.StringIO()
        with mock.patch("agentcake.streams.seal", side_effect=OSError("a failing sealing")), \
                mock.patch("agentcake.chunk_erase.note_round") as noted, \
                mock.patch("agentcake.space.reclaim_if_due") as reclaimed, \
                mock.patch("agentcake.store.checkpoint_if_due") as checkpointed, \
                mock.patch("agentcake.visit_upgrade.step") as upgraded, \
                mock.patch("agentcake.judging.tick") as judged, contextlib.redirect_stderr(log):
            maintenance.Upkeep(probes=Probes()).tick(quiet)
        for step in (noted, reclaimed, checkpointed, upgraded):
            self.assertEqual(step.call_count, 1, step)
        judged.assert_called_once_with(quiet)
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1, "the night work ran")
        self.assertIn("a failing sealing", log.getvalue())
        self.assertEqual(self.count("SELECT COUNT(*) FROM open_chunks"), 1)
        with mock.patch("agentcake.judging.tick"):
            maintenance.Upkeep(probes=Probes(ac=False)).tick(quiet)
        self.assertEqual(self.count("SELECT COUNT(*) FROM open_chunks"), 0)

    def test_a_failing_sealing_whose_error_cannot_be_written_holds_back_none_of_the_rest(self):
        """The disk is full: sealing fails, and so does writing its traceback to cake.log (stderr under `agentcake
        start`). The rest of the round runs all the same, as every other error of a round is passed over then."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        full = mock.Mock()
        full.write.side_effect = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("agentcake.streams.seal", side_effect=OSError("a failing sealing")), \
                mock.patch("agentcake.chunk_erase.note_round") as noted, \
                mock.patch("agentcake.space.reclaim_if_due") as reclaimed, \
                mock.patch("agentcake.store.checkpoint_if_due") as checkpointed, \
                mock.patch("agentcake.visit_upgrade.step") as upgraded, \
                mock.patch("agentcake.judging.tick") as judged, mock.patch("sys.stderr", full):
            maintenance.Upkeep(probes=Probes()).tick(quiet)
        for step in (noted, reclaimed, checkpointed, upgraded):
            self.assertEqual(step.call_count, 1, step)
        judged.assert_called_once_with(quiet)
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1, "the night work ran")

    def test_a_failing_intent_round_whose_error_cannot_be_written_holds_back_none_of_the_rest(self):
        """The disk is full: computing the likely intents fails, and so does writing its traceback to cake.log
        (stderr under `agentcake start`). The night work runs all the same, as after every other error of a round."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        full = mock.Mock()
        full.write.side_effect = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("agentcake.visit_intent.refresh", side_effect=OSError("a failing round of intents")), \
                mock.patch("sys.stderr", full):
            maintenance.Upkeep(probes=Probes()).tick(quiet)
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1, "the night work ran")

    def test_a_failing_round_of_active_times_holds_back_none_of_the_rest(self):
        """Working out the sessions' active times fails as a whole (the database locked or the disk full): the night
        work runs all the same, the failure goes to cake.log, and the next round tries again (visit_time.py)."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        log, upkeep = io.StringIO(), maintenance.Upkeep(probes=Probes())
        with mock.patch("agentcake.visit_time.refresh", side_effect=OSError("a failing round of times")) as timed, \
                contextlib.redirect_stderr(log):
            upkeep.tick(quiet)
            self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1,
                             "the night work ran")
            upkeep.tick(quiet + SETTINGS["maintenance_tick_ms"])
        self.assertEqual(timed.call_count, 2, "the next round tried again")
        self.assertIn("a failing round of times", log.getvalue())

    def replay_bytes(self):
        """The bytes of every replay file."""
        return sum(os.path.getsize(os.path.join(folder, name))
                   for folder, _, names in os.walk(replay_chunks.replay_dir()) for name in names)

    def test_the_night_work_runs_at_night_on_ac_power_when_idle(self):
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        for probes, now, ran in ((Probes(), quiet, True), (Probes(ac=False), quiet, False),
                                 (Probes(load=SETTINGS["recompress_max_load_per_cpu"]), quiet, False),
                                 (Probes(), local_ms(SETTINGS["recompress_night_hours"][1]), False),
                                 (Probes(), self.night, False)):  # a batch arrived 30 s ago
            with self.subTest(ac=probes.ac, load=probes.load, now=now):
                self.setUp()
                maintenance.Upkeep(probes=probes).tick(now)
                self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), int(ran))

    def test_a_round_gives_back_the_files_of_dropped_chunks_by_day_as_well(self):
        morning = local_ms(SETTINGS["recompress_night_hours"][1])  # the night has just ended; on battery and busy too
        old = self.night - 40 * DAY
        con = store.db()
        con.execute("INSERT INTO sessions(id, start_ms, end_ms) VALUES('gone', ?, ?)", (old, old))
        streams.append(con, "gone", "rrweb", [(old, json.dumps({"type": 3}))], old)
        streams.seal(con, old, force=True, session_id="gone")
        self.assertEqual(store.prune(con, 30, morning), 1)  # a chosen retention: dropped rows, the file still there
        con.commit()
        con.close()
        gone = os.path.join(replay_chunks.replay_dir(), replay_chunks.file_for(old))
        self.assertTrue(os.path.exists(gone))
        maintenance.Upkeep(probes=Probes(ac=False, load=1.0)).tick(morning)
        self.assertFalse(os.path.exists(gone))
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 0, "no night work")

    def test_a_file_windows_keeps_at_night_is_deleted_by_the_next_round(self):
        """The night's recompression leaves the old session's file dead while the replay page still reads it: Windows
        refuses to delete it then. A reclaim stays due, so the next round deletes it, by day as well."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        dead = os.path.join(replay_chunks.replay_dir(), replay_chunks.file_for(self.night - 20 * DAY))
        with mock.patch.object(files, "WINDOWS", True), mock.patch("os.remove", side_effect=in_use()):
            maintenance.Upkeep(probes=Probes()).tick(quiet)
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1, "the night work ran")
        self.assertTrue(os.path.exists(dead))
        maintenance.Upkeep(probes=Probes(ac=False, load=1.0)).tick(local_ms(SETTINGS["recompress_night_hours"][1]))
        self.assertFalse(os.path.exists(dead))

    def test_a_failing_upgrade_to_visits_holds_back_neither_judging_nor_the_night_work(self):
        """The upgrade runs in every round until it is done: when it fails, the round still judges and still does
        the night work, and the failure goes to cake.log."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        log = io.StringIO()
        with mock.patch("agentcake.visit_upgrade.step", side_effect=OSError("a failing upgrade")), \
                mock.patch("agentcake.judging.tick") as judged, contextlib.redirect_stderr(log):
            maintenance.Upkeep(probes=Probes()).tick(quiet)
        judged.assert_called_once_with(quiet)
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1, "the night work ran")
        self.assertIn("a failing upgrade", log.getvalue())

    def test_a_failing_judging_round_holds_back_neither_the_intents_nor_the_night_work(self):
        """Judging fails as a whole (the database locked or the disk full): the round still computes the likely
        intents and does the night work, and the failure goes to cake.log, as after a failing upgrade (review-065)."""
        quiet = self.night + SETTINGS["recompress_quiet_ms"]
        log = io.StringIO()
        with mock.patch("agentcake.judging.tick", side_effect=OSError("a failing judging round")), \
                mock.patch("agentcake.visit_intent.refresh") as refreshed, contextlib.redirect_stderr(log):
            maintenance.Upkeep(probes=Probes()).tick(quiet)
        refreshed.assert_called_once()
        self.assertEqual(self.count("SELECT MIN(archived) FROM chunks WHERE session_id='old'"), 1, "the night work ran")
        self.assertIn("a failing judging round", log.getvalue())

    def test_the_night_work_is_checked_at_its_own_pace(self):
        upkeep = maintenance.Upkeep(probes=Probes(ac=False))
        self.assertTrue(upkeep.heavy_due(self.night))
        upkeep.tick(self.night)
        self.assertFalse(upkeep.heavy_due(self.night + SETTINGS["maintenance_tick_ms"]))
        self.assertTrue(upkeep.heavy_due(self.night + SETTINGS["maintenance_recompress_every_ms"]))


class Thread(unittest.TestCase):
    def setUp(self):
        cake_home.scratch(self.addCleanup)  # its first round writes the judging's state (judging.json) there
        # maintenance.start's settle() arms the judgements' guard for the whole process: a test after it that stops
        # serve's listeners or judges would write judging.json into whatever data folder it has then
        self.addCleanup(judge_stops.STATE.update, {"armed": False})

    def test_the_basis_of_the_active_times_is_read_as_it_starts(self):
        """From the files the process started from, before any round: an upgrade in place meanwhile (pip, a checkout
        pulled) would put the new files' basis on the times the old code works out, which the new code would then
        trust (visit_time.py)."""
        with mock.patch("agentcake.visit_upgrade.step"), mock.patch.object(maintenance.Upkeep, "tick"), \
                mock.patch("agentcake.visit_time.basis") as basis:
            stop = maintenance.start(dict(SETTINGS, maintenance_tick_ms=3_600_000))
            try:
                basis.assert_called_once_with()
            finally:
                stop.set()
                for thread in threading.enumerate():
                    if thread.name == "cake-upkeep":
                        thread.join(WAIT_S)

    def test_a_round_whose_error_cannot_be_written_to_the_log_does_not_end_the_thread(self):
        """The disk is full: a round fails, and so does writing its error to cake.log, which is stderr under `agentcake
        start`. The thread must go on, for the rounds that come once there is room again (sealing, judging, freeing
        space): a thread that ended would stay ended until cake is started again."""
        rounds, three = [], threading.Event()

        def failing(upkeep, now_ms):
            rounds.append(now_ms)
            if len(rounds) == 3:
                three.set()
            raise OSError(errno.ENOSPC, "No space left on device")

        full = mock.Mock()
        full.write.side_effect = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch("agentcake.visit_upgrade.step"), mock.patch.object(maintenance.Upkeep, "tick", failing), \
                mock.patch("sys.stderr", full), mock.patch.object(threading, "excepthook"):
            stop = maintenance.start(dict(SETTINGS, maintenance_tick_ms=1))
            try:
                three.wait(WAIT_S)
            finally:
                stop.set()
                for thread in threading.enumerate():
                    if thread.name == "cake-upkeep":
                        thread.join(WAIT_S)
        self.assertGreaterEqual(len(rounds), 3)

class Conditions(unittest.TestCase):
    def test_night_hours_may_wrap_around_midnight(self):
        self.assertTrue(maintenance.is_night(local_ms(2), dict(SETTINGS, recompress_night_hours=[1, 6])))
        self.assertFalse(maintenance.is_night(local_ms(6), dict(SETTINGS, recompress_night_hours=[1, 6])))
        late = dict(SETTINGS, recompress_night_hours=[22, 5])
        self.assertTrue(maintenance.is_night(local_ms(23), late))
        self.assertTrue(maintenance.is_night(local_ms(4), late))
        self.assertFalse(maintenance.is_night(local_ms(12), late))

    def test_macos_power_source(self):
        self.assertFalse(maintenance.pmset_on_ac("Now drawing from 'Battery Power'\n -InternalBattery-0 (id=1)\t80%;"))
        self.assertTrue(maintenance.pmset_on_ac("Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t100%;"))

    def test_linux_power_supplies(self):
        root = tempfile.mkdtemp(prefix="cake-power-")
        self.addCleanup(shutil.rmtree, root, True)

        def write(name, field, value):
            os.makedirs(os.path.join(root, name), exist_ok=True)
            with open(os.path.join(root, name, field), "w", encoding="utf-8") as f:
                f.write(value + "\n")

        self.assertTrue(maintenance.sysfs_on_ac(root), "no battery at all: a server or a desktop")
        write("BAT0", "type", "Battery")
        write("AC", "type", "Mains")
        write("AC", "online", "0")
        self.assertFalse(maintenance.sysfs_on_ac(root))
        write("AC", "online", "1")
        self.assertTrue(maintenance.sysfs_on_ac(root))

    def test_windows_power_source(self):
        for line_status, answers, on_ac in ((0, True, False), (1, True, True), (255, True, True), (0, False, True)):
            kernel32 = FakeKernel32(line_status, answers)
            self.assertEqual(maintenance.windows_on_ac(kernel32), on_ac, (line_status, answers))
            self.assertEqual(kernel32.calls, 1)

    @unittest.skipUnless(os.name == "nt", "calls Windows' own GetSystemPowerStatus")
    def test_windows_own_answer_is_read_where_windows_writes_it(self):
        """Windows answers, with values its documentation lists (ACLineStatus 0, 1 or 255; BatteryLifePercent 0 to 100
        or 255), whatever the machine runs on, and the answer is its ACLineStatus."""
        kernel32 = WindowsKernel32()
        on_ac = maintenance.windows_on_ac(kernel32)
        self.assertNotEqual(kernel32.returned, 0, "GetSystemPowerStatus failed")
        line_status, _, percent = kernel32.written
        self.assertIn(line_status, (0, 1, 255))
        self.assertTrue(percent <= 100 or percent == 255, percent)
        self.assertEqual(on_ac, line_status != 0)

    def test_windows_asks_windows(self):
        with mock.patch.object(maintenance, "windows_on_ac", return_value=False) as asked, \
                mock.patch.object(maintenance.subprocess, "run") as pmset, \
                mock.patch.object(maintenance.os, "name", "nt"):
            on_ac = maintenance.Probes().on_ac_power()
        self.assertFalse(on_ac)
        asked.assert_called_once_with()
        pmset.assert_not_called()


class FakeKernel32:
    """Windows' GetSystemPowerStatus as ctypes calls it: a C function that writes ACLineStatus, the first byte of the
    SYSTEM_POWER_STATUS it is given, and returns nonzero when it answers (learn.microsoft.com, GetSystemPowerStatus):
    0 on battery, 1 on AC power, 255 unknown."""

    def __init__(self, line_status, answers):
        self.calls = 0

        def get_system_power_status(address):
            self.calls += 1
            if answers:
                ctypes.c_ubyte.from_address(address).value = line_status
            return int(answers)

        self.GetSystemPowerStatus = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(get_system_power_status)


class WindowsKernel32:
    """Windows' own GetSystemPowerStatus, keeping what it returned and the first three bytes it wrote: ACLineStatus,
    BatteryFlag and BatteryLifePercent."""

    def __init__(self):
        kernel32 = ctypes.WinDLL("kernel32")

        def get_system_power_status(address):
            self.returned = kernel32.GetSystemPowerStatus(ctypes.c_void_p(address))
            self.written = ctypes.string_at(address, 3)
            return self.returned

        self.GetSystemPowerStatus = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p)(get_system_power_status)


if __name__ == "__main__":
    unittest.main()
