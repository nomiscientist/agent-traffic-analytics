"""Background upkeep of the replay chunks: `serve` starts it in a daemon thread with start().

Every maintenance_tick_ms a round seals the windows that went quiet (streams.seal), so a finished visit is compressed
within seal_idle_ms of its last batch, and makes the checkpoint a reader stopped, or a process that died before it,
after a deletion or a new address salt (store.checkpoint_if_due), so the old pages leave cake.db. Every
maintenance_recompress_every_ms the round also checks whether it is a good time for the heavy night work, and then
recompresses old sessions and reclaims space (recompress.py): at night (recompress_night_hours, local time; the end hour
is excluded and the range may wrap past midnight), on AC power when recompress_require_ac_power (macOS: pmset; Linux:
/sys/class/power_supply; Windows: GetSystemPowerStatus; a machine without a battery, such as a server, counts as on AC
power), with the load per CPU under recompress_max_load_per_cpu (Windows has no load average: there it counts as idle),
and no batch received for recompress_quiet_ms (sessions.end_ms, open windows); Upkeep keeps what the night failed on,
for it to wait for the next night (recompress.run). Chunks dropped to free space or by a retention give their file space
back at the next round, by day as well (space.reclaim_if_due), and the bytes a mostly live file keeps become zeros
(chunk_erase.py): on a server that is never quiet at night the bytes would otherwise never come back. So do the bytes of
a write that was rolled back or that cake stopped in the middle of: the first round after a start notes the chunk files
written since a round last did, this hour's included, and the first round of each hour those but the one now being
written (chunk_erase.note_round).

As soon as it starts, before its first round, it places in visits all the tab sessions an AgentCake older than 0.6.2
recorded (visit_upgrade.py: after a backup), so that the dashboard's counts are right at once instead of after rounds
of a few seconds every maintenance_tick_ms; each round places, for visit_upgrade_round_ms at most, any that are left
(after a failed backup, or what an older AgentCake added since), takes the request targets out of the Web Bot Auth check
details an AgentCake before 0.6.7 kept, until none is left, starting no batch once target_details_round_ms of the round
have passed (target_details.py), gives the sessions that went quiet their final verdict (judging.tick: judge_quiet_s)
and, with what is left of its limit, judges anew the sessions an older judge judged (after an upgrade, a few each
round). Then it computes the likely intents that are missing or stale, the newest sessions first (visit_intent.refresh:
data/intent.json refresh round_ms at most), and the sessions' active times the same way (visit_time.refresh:
data/intent.json time_refresh round_ms at most), which the dashboard reads.

All of that, the placing of older sessions, the targets taken out of old check details, judging, intents, active
times and the night work, waits after serve restarted soon after starting it several times in a row (restart_loop.py):
its memory grows with the data, and what brought serve to its memory limit would bring it there again after each
start. Meanwhile the rounds seal, note, give back space and checkpoint, as ever; the first round that need not wait
begins the work, and it waits no more.

Upkeep.tick(now_ms) is one round; the tests call it with a clock and replaced probes, so nothing sleeps. A round that
fails goes to cake.log, and the next one tries again; an error that cannot be written there (the disk full: cake.log is
stderr under `agentcake start`) does not end the thread, so the rounds after it run once there is room again.
"""
import os
import subprocess
import sys
import threading
import time
import traceback
from datetime import timedelta

from agentcake import (chunk_erase, judge_stops, judging, liveness, process_memory, recompress, restart_loop, space,
                       store, streams, target_details, visit_intent, visit_time, visit_upgrade)
from agentcake.config import load_cfg
from agentcake.storage_config import SETTINGS, now_ms as clock_ms, when
from agentcake.units import MS_PER_S, S_PER_MIN
from agentcake.wording import text

POWER_SUPPLIES = "/sys/class/power_supply"
AC_OFFLINE = 0  # protocol: GetSystemPowerStatus's ACLineStatus on battery (1 is AC power, 255 unknown)


def is_night(now_ms, cfg=SETTINGS):
    start, end = cfg["recompress_night_hours"]
    hour = when(now_ms).astimezone().hour
    return start <= hour < end if start <= end else hour >= start or hour < end


def pmset_on_ac(text):
    """macOS `pmset -g batt` output: on AC power unless it says the battery is the source."""
    return "'Battery Power'" not in text


def sysfs_on_ac(root=POWER_SUPPLIES):
    """Linux: on AC power when a mains or USB supply is online, or when there is no battery at all."""
    if not os.path.isdir(root):
        return True
    kinds, online = [], []
    for name in os.listdir(root):
        kind = _read(os.path.join(root, name, "type"))
        kinds.append(kind)
        if kind in ("Mains", "USB"):
            online.append(_read(os.path.join(root, name, "online")) == "1")
    return "Battery" not in kinds or any(online)


def windows_on_ac(kernel32=None):
    """Windows: on AC power unless GetSystemPowerStatus says the battery is the source; unknown, as on a machine
    without a battery, or no answer counts as AC power (learn.microsoft.com, SYSTEM_POWER_STATUS). kernel32: the
    library to call, Windows' own when None."""
    import ctypes  # only on Windows: the tests call this with a kernel32 of their own

    class SystemPowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_uint32), ("BatteryFullLifeTime", ctypes.c_uint32)]

    status = SystemPowerStatus()
    if not (kernel32 or ctypes.WinDLL("kernel32")).GetSystemPowerStatus(ctypes.byref(status)):
        return True
    return status.ACLineStatus != AC_OFFLINE


class Probes:
    """The machine's power source and load; the tests replace them."""

    def __init__(self, cfg=SETTINGS):
        self.timeout_s = timedelta(milliseconds=cfg["power_probe_timeout_ms"]).total_seconds()

    def on_ac_power(self):
        if os.name == "nt":
            return windows_on_ac()
        if sys.platform == "darwin":
            try:
                out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, encoding="utf-8",
                                     timeout=self.timeout_s)
            except (OSError, subprocess.SubprocessError):
                return True  # no pmset to ask: assume a plugged-in machine, as on a server
            return pmset_on_ac(out.stdout)
        return sysfs_on_ac()

    def load_per_cpu(self):
        if not hasattr(os, "getloadavg"):
            return 0.0
        return os.getloadavg()[0] / (os.cpu_count() or 1)


class Upkeep:
    def __init__(self, cfg=SETTINGS, probes=None):
        self.cfg, self.probes = cfg, probes or Probes(cfg)
        self.next_heavy_ms = None
        self.noted = False  # whether a round since cake started noted the files written (chunk_erase.note_round)
        self.failed = {}  # what the night's recompression failed on, and when (recompress.run)
        self.restarts = liveness.restarts()  # as serve started, a lost stop counted (note_lost): the hold's source
        self.watched = liveness.watched(load_cfg())  # whether the young work is marked (restart_loop.mark)
        self.said = False  # whether the log said the hold (held)

    def heavy_due(self, now_ms):
        return self.next_heavy_ms is None or now_ms >= self.next_heavy_ms

    def held(self, now_ms):
        """Whether the background work waits after restarts in a row (restart_loop.hold, decided at the first round),
        said once in the log; the first time it need not wait begins it (restart_loop.begin), and on a server marks it
        then, before its first step runs (liveness.note_work), the watch's rounds after."""
        hold = restart_loop.hold(self.restarts, now_ms, process_memory.limit_bytes)
        if hold is None:
            if restart_loop.begin() and self.watched:
                liveness.note_work(now_ms)
            return False
        if not self.said:
            self.said = True
            left_min = -(-(hold["until_ms"] - now_ms) // (S_PER_MIN * MS_PER_S))  # rounded up
            print(text("restart_loop_held", count=hold["restarts"], minutes=left_min), file=sys.stderr, flush=True)
        return True

    def tick(self, now_ms):
        """One round: seal quiet windows, note the chunk files written, give back the space of dropped chunks, the
        checkpoint a reader stopped; then, unless the work waits (held), the upgrade to visits, the targets taken out
        of old check details, judging, the likely intents and the active times; at most every
        maintenance_recompress_every_ms, the night work if it is time. A step that fails as a whole (a window that fails
        is left on its own: streams.py) goes to cake.log and holds back none of the rest; the next round tries again."""
        started_ms = clock_ms()
        with store.LOCK:
            con = store.db()
            try:
                quiet = self._quiet(con, now_ms)  # read before sealing: sealing removes the open windows it looks at
                self._seal(con, now_ms)
                chunk_erase.note_round(con, now_ms, not self.noted, self.cfg)
                self.noted = True
                space.reclaim_if_due(con, now_ms, self.cfg)
                store.checkpoint_if_due(con)  # one a reader stopped after something was deleted for good
            finally:
                con.close()
        if self.held(now_ms + clock_ms() - started_ms):  # the time it is now: the light steps can take seconds
            return
        budget = timedelta(milliseconds=load_cfg()["visit_upgrade_round_ms"]) / timedelta(seconds=1)
        try:
            visit_upgrade.step(now_ms, deadline=time.monotonic() + budget)
        except Exception:  # the upgrade tries again next round; judging and the night work must not wait for it
            _log_error()
        budget = timedelta(milliseconds=self.cfg["target_details_round_ms"]) / timedelta(seconds=1)
        try:
            target_details.step(now_ms, deadline=time.monotonic() + budget)
        except Exception:  # the next round goes on where it stopped; judging and the night work must not wait for it
            _log_error()
        try:
            judging.tick(now_ms)
        except Exception:  # the next round judges again; the intents and the night work must not wait for it
            _log_error()
        try:
            visit_intent.refresh(time.monotonic() + visit_intent.round_s())
        except Exception:  # the next round tries again; the active times and the night work must not wait for it
            _log_error()
        try:
            visit_time.refresh(time.monotonic() + visit_time.round_s())
        except Exception:  # the next round tries again; the night work must not wait for it
            _log_error()
        if not self.heavy_due(now_ms):
            return
        self.next_heavy_ms = now_ms + self.cfg["maintenance_recompress_every_ms"]
        if quiet and is_night(now_ms, self.cfg) and self._plugged_in_and_idle():
            recompress.run(now_ms, self.cfg, self.failed)
            with store.LOCK:
                con = store.db()
                try:
                    space.reclaim(con, now_ms, self.cfg)  # a file Windows keeps for now: the next round tries again
                finally:
                    con.close()

    def _seal(self, con, now_ms):
        """streams.seal(), committed. When it fails, what it had not committed is rolled back and the failure goes to
        cake.log (_log_error: passed over when that cannot be written); a window sealed before is sealed whole (each
        window's savepoint, the outermost here, commits it when it is released: streams.py)."""
        try:
            streams.seal(con, now_ms, cfg=self.cfg)
            con.commit()
        except Exception:  # the round goes on: notes, space, checkpoint, upgrade, judging, intents, night work
            con.rollback()
            _log_error()

    def _plugged_in_and_idle(self):
        if self.cfg["recompress_require_ac_power"] and not self.probes.on_ac_power():
            return False
        return self.probes.load_per_cpu() < self.cfg["recompress_max_load_per_cpu"]

    def _quiet(self, con, now_ms):
        latest = con.execute("SELECT MAX(t) FROM (SELECT MAX(end_ms) AS t FROM sessions "
                             "UNION ALL SELECT MAX(updated_ms) FROM open_chunks)").fetchone()[0]
        return latest is None or now_ms - latest >= self.cfg["recompress_quiet_ms"]


def start(cfg=SETTINGS):
    """Run Upkeep rounds every maintenance_tick_ms in a daemon thread (it ends with the process), after placing at
    once every tab session an older AgentCake recorded (visit_upgrade.step with no deadline: each batch is one
    transaction, so collect goes on in between), unless the work waits (Upkeep.held): the rounds place them later.
    Returns the Event that stops it. First a stop the last process could not record counts (liveness.note_lost), so
    that the hold is decided with it; then, before any judgement, the judgements the last process left cut short are
    counted (judge_stops.settle)."""
    liveness.note_lost(load_cfg())
    judge_stops.settle()
    upkeep, stop = Upkeep(cfg), threading.Event()
    visit_time.basis()  # of the files this process started from, before an upgrade in place may change them

    def loop():
        try:
            if not upkeep.held(clock_ms()):
                visit_upgrade.step(clock_ms(), deadline=None)
        except Exception:  # the rounds try again; the other upkeep must not wait for it
            _log_error()
        while not stop.wait(timedelta(milliseconds=cfg["maintenance_tick_ms"]) / timedelta(seconds=1)):
            try:
                upkeep.tick(clock_ms())
            except Exception:  # a failed round must not end the thread: it goes to cake.log and the next round tries
                _log_error()

    threading.Thread(target=loop, name="cake-upkeep", daemon=True).start()
    return stop


def _log_error():
    """The traceback of the error being handled, to cake.log; one that cannot be written (see the module docstring) is
    passed over."""
    try:
        traceback.print_exc()
    except OSError:
        pass


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""
