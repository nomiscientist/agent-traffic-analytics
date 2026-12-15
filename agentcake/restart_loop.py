"""The guard against restart loops: after serve stopped soon after starting its background work several times in a row,
that work waits for a while at the next start, and the listeners take visits meanwhile.

serve's watch restarts it when its memory nears its limit or it stops answering (liveness.py), and systemd and Docker
start it again however often it stops: systemd's start limit (5 starts within 10 s by default) is never reached with
RestartSec=3 (deploy/cake.service), and Docker's restart delay goes back to its start once a container has run for 10
s. When what brings serve there comes back after each start, as judging a session too large for the limit does (each
start judges it again: judge_waits.py), serve restarts without end, its listeners down for a while each time.

So each restart records work_s, how long the background work had run (liveness._record): maintenance.py's placing of
older sessions, judging, likely intents, active times and night work, the work whose memory grows with the data. A stop
the watch never sees leaves no such record: the kernel's OOM killer, when memory jumps to the limit between two of its
checks, systemd's watchdog, a crash. So while that work is younger than quick_s, a server (liveness.watched) keeps a
mark in the data folder (work_file: when the work last ran, how long it had, the memory limit), written as the work
begins, before its first step, and anew at each round of the watch (mark, liveness.note_work), for a round of the work
can take minutes; every stop serve makes itself takes it away for good (unmark: serve_stop.stop_serving, and
liveness._record), so that no round writes it again before the process ends, and a start that finds it records the
stop it stands for as a restart, why lost (liveness.note_lost).

At the first ask after a start, from the restarts kept, newest first: once restarts_in_a_row of them in a row came
within quick_s of that work's start (data/liveness.json loop), the work waits until first_hold_s after the last of
them, factor times as long for each further one in the series, never longer than most_hold_s, and at most that long from
now (a clock set back since); the backoff Kubernetes gives a container that keeps failing (CrashLoopBackOff: 10 s,
doubling to 5 min, forgotten after 10 min of running), counted the way Firefox counts the starts that crashed before
it offers safe mode. That is decided once per process, at the upkeep's first round, after the stop the last process
could not record was counted (hold; /api/health only reads it): its end comes by the process's own clock (monotonic),
whatever the wall clock does meanwhile, and is said by the clock of each ask, the same at every ask while that clock
keeps time; or sooner, for good, at an ask that finds the memory limit raised above the last restart's (systemd
applies a new MemoryMax to a running service). serve itself
stays up: its listeners take visits, and sealing, the disk's space and checkpoints go on (maintenance.py); only the
heavy work waits. /api/health and doctor say until when (liveness.status, doctor_memory.py), and the log says it once.

A restart while the work waited, or before it began, records no work_s, nor did any before 0.6.7: those count neither
way. One after quick_s of work ends the series, and so does a run whose work reaches quick_s (liveness.settle: the
restarts before it lose their work_s), as Kubernetes forgets the back-off; so does a restart under a lower memory limit
than serve has now (each records its limit since 0.6.7): the limit was raised, as doctor advises, so the next start
tries the work at once. Once the work began, it waits no more in that process. systemd's RestartSteps and
RestartMaxDelaySec (systemd 254 and later; Debian 12 has 252) would space the starts out instead, the listeners down all
the while.

    begin() -> bool                            the background work begins (maintenance.py): True at the first call,
                                               the one that counts
    work_s() -> int|None                       how long it has run, None before it began (liveness._record)
    hold(entries, now_ms, limit, decide=True) -> dict|None  {"until_ms", "restarts"} while the work waits, decided from
                                               the restarts kept (oldest first, as liveness.restarts gives them) at the
                                               first ask that may decide; None once it began, when it need not wait,
                                               and before it is decided where the ask may not (decide=False). limit: a
                                               callable that gives serve's memory limit now (process_memory's
                                               limit_bytes), asked only at a restart that recorded its own; one that
                                               raises is none
    mark(now_ms, limit_bytes)                  the mark of the young work, written; not once it was taken away for good
    marking() -> bool                          whether the mark may still be written: not after unmark for good
    unmark(for_good=True)                      the mark taken away; for good: the process stops, or its work has run
                                               quick_s (liveness.settle); else only the one the last process left
    left() -> dict|None                        the mark the last process left: {"at_ms", "work_s"[, "limit_bytes"]}
"""
import contextlib
import json
import os
import threading
from time import monotonic

from agentcake import files, paths
from agentcake.datafiles import load
from agentcake.units import MS_PER_S

BEGAN, DECIDED, UNMARKED = "began", "decided", "unmarked"
_process = {}  # this process: BEGAN, monotonic() when the work began; DECIDED, the hold decided at the first ask;
# UNMARKED, once the mark was taken away for good
_MARKING = threading.RLock()  # a mark written and one taken away for good, one at a time; reentrant: a signal's stop
# (serve_stop) can come on the main thread while it takes a mark away (liveness.note_lost)


def settings():
    return load("data/liveness.json")["loop"]


def begin():
    if BEGAN in _process:
        return False
    _process[BEGAN] = monotonic()
    return True


def work_s():
    return round(monotonic() - _process[BEGAN]) if BEGAN in _process else None


def hold(entries, now_ms, limit, decide=True):
    if BEGAN in _process:
        return None
    if DECIDED not in _process:
        if not decide:  # /api/health before the upkeep's first round: the stop note_lost counts may not be kept yet
            return None
        _process.setdefault(DECIDED, _decided(entries, now_ms, limit))
    decided = _process[DECIDED]
    left_ms = None if decided is None else (decided["ends"] - monotonic()) * MS_PER_S
    if left_ms is None or left_ms <= 0:
        return None
    if _raised_since(decided["last"], limit, []):  # the limit was raised while the work waited: it waits no more
        _process[DECIDED] = None
        return None
    if abs(now_ms + left_ms - decided["until_ms"]) >= MS_PER_S:  # the wall clock was set: the same end, by it now
        decided["until_ms"] = now_ms + round(left_ms)
    return {"until_ms": decided["until_ms"], "restarts": decided["restarts"]}


def _decided(entries, now_ms, limit):
    """The hold of a process that has just started: until_ms and restarts as hold() says them, ends, its end by the
    process's own clock, and last, the last restart of the series; None for none."""
    cfg, series, asked = settings(), [], []
    for entry in reversed(entries):
        work = entry.get("work_s")
        if type(work) is not int or work < 0:  # held, before the work began, or before 0.6.7: neither way
            continue
        if work >= cfg["quick_s"] or _raised_since(entry, limit, asked):
            break
        series.append(entry)
    if len(series) < cfg["restarts_in_a_row"]:
        return None
    hold_s = cfg["first_hold_s"]
    for _ in range(len(series) - cfg["restarts_in_a_row"]):
        hold_s = min(hold_s * cfg["factor"], cfg["most_hold_s"])
    hold_ms = round(hold_s * MS_PER_S)
    until = min(series[0]["at_ms"] + hold_ms, now_ms + hold_ms)  # a clock set back since holds no longer
    if until <= now_ms:
        return None
    return {"until_ms": until, "restarts": len(series), "ends": monotonic() + (until - now_ms) / MS_PER_S,
            "last": series[0]}


def _raised_since(entry, limit, asked):
    """Whether entry is a restart under a lower memory limit than serve has now; the limit is asked once (asked)."""
    recorded = entry.get("limit_bytes")
    if type(recorded) is not int:  # recorded without its limit, before 0.6.7: no limit to compare
        return False
    if not asked:
        try:
            asked.append(limit())
        except Exception:  # no file to be had (process_memory, at the limit of open files), as liveness._limit: none
            asked.append(None)
    return asked[0] is not None and asked[0] > recorded


def mark(now_ms, limit_bytes):
    """The work has run work_s() by now_ms, under limit_bytes (None: not known); a disk that takes no file leaves the
    mark as it was, and the guard counts such a stop no more than the watch would have."""
    entry = {"at_ms": now_ms, "work_s": work_s()}
    if type(limit_bytes) is int:
        entry["limit_bytes"] = limit_bytes
    path = _marked()
    staging = f"{path}.{os.getpid()}"
    with _MARKING:
        if UNMARKED in _process:  # the process stops: a round after its stop marks nothing
            return
        try:
            with files.naming(staging), open(staging, "w", encoding="utf-8") as f:
                json.dump(entry, f)
            files.replace(staging, path)
        except OSError:
            with contextlib.suppress(OSError):  # gone, or never made
                os.remove(staging)


def marking():
    return UNMARKED not in _process


def unmark(for_good=True):
    with _MARKING:
        if for_good:
            _process[UNMARKED] = True
        with contextlib.suppress(OSError):  # none there, or a disk that refuses: the next start records a restart
            os.remove(_marked())


def left():
    """The mark a process left, {"at_ms", "work_s"[, "limit_bytes"]}, or None: none, or one of another shape."""
    try:
        found = json.loads(files.read_text(_marked()))
    except (OSError, ValueError):
        return None
    if not isinstance(found, dict) or type(found.get("at_ms")) is not int:
        return None
    work = found.get("work_s")
    return found if type(work) is int and work >= 0 else None


def _marked():
    return os.path.join(paths.home(), settings()["work_file"])
