"""A loop's judgement gives way to the pages within itself: while a GET is answered (store.serving()), the judgement
of a session that the maintenance round or a log import makes in turn (store.in_turn) pauses at its next Python call,
loop or resumed generator, and goes on once no GET is being answered, a thread waits for store.LOCK (an upload, or the
page itself: the loop holds it), or judge_pause_max_ms (data/api.json) has passed.

Why: Python runs one thread at a time (the GIL). A judgement is Python from start to end, seconds long on a small server
and a minute for a large session, and a page answered meanwhile got the processor in turns of the GIL's switch interval,
and again only after one on each read from SQLite or a file: on a small server judging every session again after an
upgrade, the session list took 29 seconds instead of half a second. store.in_turn already lets the pages go first
between two judgements; this lets them go first within one.

How: sys.monitoring (Python 3.12 and newer; on 3.11 a judgement does not pause, as before). A GET that begins while a
judgement may pause turns on the events PY_START, PY_RESUME and JUMP for every thread; the judging thread, at its next
one, turns them off again and waits (store.Lock.give_way). The other threads' events pass meanwhile, for the moment
until the judging thread has one. Only the part of a judgement that reads and judges pauses (judging.rejudge), never
its writing: a paused judgement holds store.LOCK, which every writer in this process waits for, and no write of the
database. That part calls no method of store.Lock: a pause waits on the lock's condition (give_way), which one holds.
Its pauses together last judge_pause_max_ms at most: then whatever else a page might wait for that the judging thread
holds (a module it imports) is let go, however many pages come one after another.

    turn()          store.in_turn: this thread makes a loop's item, in turn (a context)
    region(lock)    judging.rejudge: the part of the item that may pause (a context); lock: store.LOCK
    arm()           store.Lock.serving: a GET begins
    paused()        judge_stops.stopping: whether the judgement gives way to a page now
"""
import contextlib
import sys
import threading
import time
from datetime import timedelta

from agentcake import datafiles

MONITORING = getattr(sys, "monitoring", None)  # Python 3.12 and newer
FREE_TOOL_IDS = (4, 3)  # protocol: the tool ids sys.monitoring leaves unnamed (0-2 and 5 are named)
TOOL_NAME = "agentcake"

_guard = threading.Lock()  # the state below changes under it
_tool = None  # the sys.monitoring tool id taken, False when none is free (or no sys.monitoring)
_turn = None  # the thread making a loop's item in turn
_region = None  # (thread, lock) while that item is in a part that may pause
_left_s = 0.0  # how long that part may still pause, in all
_armed = False  # whether the events are on
_paused = False  # whether the judging thread waits in give_way now: a GET that begins meanwhile arms nothing


def paused():
    """Whether the judging thread gives way to a page now (judge_stops.stopping: it is not what keeps the listeners
    from answering)."""
    return _paused


def pause_max_s():
    return timedelta(milliseconds=datafiles.load("data/api.json")["judge_pause_max_ms"]) / timedelta(seconds=1)


@contextlib.contextmanager
def turn():
    """This thread makes a loop's item in turn (one at a time: store.TURNS)."""
    global _turn
    _turn = threading.get_ident()
    try:
        yield
    finally:
        _turn = None


@contextlib.contextmanager
def region(lock):
    """The part of a loop's item that may pause; elsewhere (a page's own judging, an upload's) nothing changes."""
    global _region, _left_s
    here = threading.get_ident()
    if _turn != here or not _tool_id():
        yield
        return
    left_s = pause_max_s()  # read here, not in a pause: that runs as little as it can, wherever the judgement is
    try:
        with _guard:
            _region, _left_s = (here, lock), left_s
            if lock.served():  # a GET began before it: pause at once
                _arm()
        yield
    finally:
        with _guard:
            _region = None
            _disarm()


def arm():
    """A GET begins: the judgement in a part that may pause pauses at its next event, unless it is paused already
    (a page's catch-up within its GET, for one: the events would only cost the page's own thread)."""
    if _region is None or _paused or _left_s <= 0:
        return
    with _guard:
        if _region is not None and not _paused and _left_s > 0:
            _arm()


def _on_event(*_):
    """Every thread's PY_START, PY_RESUME and JUMP while armed: the judging thread's pauses."""
    here, current = threading.get_ident(), _region  # read once: another thread may end it meanwhile
    if current is None or current[0] != here:
        return None
    try:
        _pause(current)
    except Exception:  # a pause that fails (the recursion limit within reach, say) leaves the judgement as it was
        pass
    return None


def _pause(current):
    global _paused, _left_s
    lock = current[1]
    with _guard:
        if _region is not current:  # its part that may pause ended meanwhile
            return
        _disarm()
        _paused = True
    began = time.monotonic()
    try:
        lock.give_way(_left_s)
    finally:
        with _guard:
            _paused, _left_s = False, _left_s - (time.monotonic() - began)
            if _region is current and _left_s > 0 and lock.served() and not lock.waiting():
                _arm()  # a GET that began as the pause ended (its arm() found it still paused)


def _arm():
    _set(_events())


def _disarm():
    if _armed:
        _set(MONITORING.events.NO_EVENTS)


def _set(events):
    """Turn the events on or off; a tool id freed from under this module (sys.monitoring.free_tool_id) ends its pauses
    rather than failing the page or the judgement."""
    global _armed, _tool
    if _armed == bool(events):
        return
    try:
        MONITORING.set_events(_tool, events)
        _armed = bool(events)
    except ValueError:
        _armed, _tool = False, False


def _events():
    events = MONITORING.events
    return events.PY_START | events.PY_RESUME | events.JUMP


def _tool_id():
    """The tool id this module monitors with, taken the first time (None: none free, or no sys.monitoring)."""
    global _tool
    with _guard:
        if _tool is None:
            _tool = _take_tool()
        return _tool or None


def _take_tool():
    if MONITORING is None or not getattr(sys, "_is_gil_enabled", lambda: True)():
        return False  # no sys.monitoring (3.11), or no GIL to share (a free-threaded build)
    for tool in FREE_TOOL_IDS:
        try:
            MONITORING.use_tool_id(tool, TOOL_NAME)
        except ValueError:  # another tool's
            continue
        MONITORING.set_events(tool, MONITORING.events.NO_EVENTS)  # none left on by the tool that had it before
        for event in (MONITORING.events.PY_START, MONITORING.events.PY_RESUME, MONITORING.events.JUMP):
            MONITORING.register_callback(tool, event, _on_event)
        return tool
    return False
