"""A session whose judgement keeps stopping serve is set aside, as a message queue moves a message whose handling keeps
failing to a dead-letter queue, so that serve goes on with the other sessions instead of judging it again and again.

A judgement holds what it reads of a session until its verdict is written (evidence.py). One that needs more memory
than serve may use stops serve: the memory watch restarts it at restart_share of its limit (liveness.py), or Linux ends
it at the limit (the OOM killer, which leaves no record); one that keeps serve's listeners from answering for a minute
has the watch restart it too. No error is raised, so nothing marks the session (judging.py's module docstring): the
next process would judge it again and stop again, with no end. So a session whose judgement was cut short waits, the
wait's first_s, before it is judged again (held(): judging.rejudge leaves it to the round), so that what else stopped
serve then (a page that an operator opens again as serve starts) is not there again by chance; after in_a_row of its
judgements in a row were cut short, the session is set aside: marked as one this judge failed on, as its data stands
(judging.set_aside: FAILED_HERE, a failure of its data), logged once (cake.log), and counted by waiting()
(/api/health: doctor warns of them). It keeps the verdict it had (none: the pages show a Human on limited evidence, as
any session that couldn't be classified). It is tried again:
    - on new data, once the wait's first_s has passed since it was set aside (factor times as long each time it is set
      aside again in the same series, most_s at most, as the restart-loop hold waits): new data before then waits for
      it (held()), and the round judges it then, so that a client that keeps sending data costs a restart per wait at
      most, not one per upload;
    - by another judge or a Python that reads other codecs (judging.judge_here()), which begins every series anew;
    - by a start whose memory limit is raised_share of the one it was set aside under or more, when its judgements were
      cut short at the memory limit, in a new series; a start whose limit is raised so from the last one begins every
      series anew. A smaller change (the machine memory that a virtual machine's balloon driver moves) is none.
Cut short once more after that, it is set aside again at once.

The data folder's judging.json (data/files.json "judge_stops") says which judgements are under way, written as each
begins and ends (under(): not synced, as the page cache keeps it when the process is ended); when serve stopped itself,
why and which judgements were under way then (stopping(): the memory watch's restart says why, liveness.restart;
another stop says none); the judge and the memory limit of the process that wrote it; the ends of earlier processes
not counted yet (pending: a settle() that failed); per session, how many of its judgements in a row were cut short,
whether at the memory limit and until when it waits; and the sessions set aside, with the limit then, whether at the
memory limit, how many times in the series, and until when they wait. As serve starts, before it answers or judges
(maintenance.start), settle() reads what the last process left and counts as cut short the judgement under way when:
    - the memory watch restarted serve, for memory, or for a listener that stopped answering while the judgement did not
      give way to a page (judge_pause: one that does is not what keeps the listeners from answering);
    - or serve's end went unrecorded under a memory limit (process_memory.limit_bytes, Linux): the OOM killer's, most
      likely, at the memory limit. Off Linux no system ends serve at a memory limit, so an end not recorded there (a
      closed terminal, a crash) cuts nothing short.
A stop of serve's own (agentcake stop, systemd's or Docker's stop, Ctrl+C) cuts nothing short, nor does the watch's
restart cut short a judgement begun after its decision, or one that ended before the process did. When more than one
judgement was under way, none is counted: which one took the memory is not known (judgements take store.LOCK one at a
time, so there is one at most). A judgement of the session that ends, its verdict written or with an error, ends its
series. The restart-loop hold (restart_loop.py) comes later, at the third quick restart in a row: it remains for loops
of other work.

Only serve keeps judging.json: settle() arms the guard, so a command or a test that judges in a process of its own
writes none. A settle() that fails arms it all the same, and leaves what the last process left to the next start
(pending, at most in_a_row ends), without the judgements that end meanwhile. Not seen: memory that other work took
meanwhile (a large answer of a page), for which the judgement under way is counted (the wait above makes that twice in
a row unlikely); a stop that could not be recorded (a full disk), which on Linux counts as an end not recorded; and a
file that a machine's crash left empty (XFS, which does not sync a replaced file's data first): the sessions it set
aside stay so in the database, but waiting() no longer counts them and a raised limit does not try them again.

    under(session_id)   judging.rejudge's reading, judging and writing of its verdict (a context)
    held(session_id)    judging.rejudge: cut short or set aside, and its wait has not passed
    stopping(why=None)  serve stops itself (serve_stop.stop_serving), or the memory watch restarts it (liveness.restart)
    settle()            as serve starts, before it answers or judges (maintenance.start)
    waiting(con)        how many sessions set aside still wait, and how many of them were cut short at the memory limit
                        (/api/health)
"""
import contextlib
import json
import os
import sys
import threading
import traceback

from agentcake import files, judge_pause, paths, process_memory, store
from agentcake.datafiles import load
from agentcake.storage_config import now_ms
from agentcake.units import BYTES_PER_MB, MS_PER_S, S_PER_MIN
from agentcake.wording import text

SETTINGS = load("data/files.json")["judge_stops"]
MEMORY, STALLED = "memory", "stalled"  # liveness.py's restarts that a judgement can cause (liveness.MEMORY, STALLED)
RESTARTS = (MEMORY, STALLED)
# STATE changes, and judging.json is written, under it. Re-entrant: a stop's signal handler (SIGTERM: stopping()) runs
# on serve's main thread, which may be within settle()'s hold of it.
_GUARD = threading.RLock()
STATE = {"armed": False}  # settle() arms it, with what judging.json keeps (_empty())
_WRITING = []  # a write of judging.json under way (_save)
# what judging.json keeps of a session: its series of cuts, and its being set aside (_read() leaves out another kind)
CUT = {"n": (int,), "memory": (bool,), "until_ms": (int,)}
ASIDE = {"limit": (int, type(None)), "memory": (bool,), "times": (int,), "until_ms": (int,)}


def _empty():
    return {"judge": None, "limit_bytes": None, "judging": [], "stopped": None, "pending": [], "cut": {},
            "set_aside": {}}


@contextlib.contextmanager
def under(session_id):
    with _GUARD:
        armed = STATE["armed"]
        if armed:
            STATE["judging"].append(session_id)
            _save()
    try:
        yield
    finally:  # not when the process ends meanwhile: its daemon threads stop where they are
        if armed:
            with _GUARD:
                for end in (STATE, *STATE["pending"]):  # it ended: no stop cut it short
                    for under_way in (end["judging"], (end["stopped"] or {}).get("judging", [])):
                        with contextlib.suppress(ValueError):
                            under_way.remove(session_id)
                STATE["cut"].pop(session_id, None)  # and so did its series
                STATE["set_aside"].pop(session_id, None)
                _save()


def held(session_id):
    with _GUARD:
        if not STATE["armed"]:
            return False
        kept = [entry for entry in (STATE["cut"].get(session_id), STATE["set_aside"].get(session_id)) if entry]
        return any(now_ms() < entry["until_ms"] for entry in kept)


def stopping(why=None):
    """serve stops itself. The first call of a process says why (the memory watch's restart, liveness.restart; none:
    another stop, serve_stop.stop_serving, which follows the watch's) and keeps which judgements were under way: none
    for a listener that stopped answering while the judgement gave way to a page (judge_pause)."""
    with _GUARD:
        if STATE["armed"] and STATE["stopped"] is None:
            yielding = why == STALLED and judge_pause.paused()
            STATE["stopped"] = {"why": why if why in RESTARTS else None,
                                "judging": [] if yielding else list(STATE["judging"])}
            _save()


def settle():
    """Count what the processes before left cut short, set aside each session cut short in_a_row times in a row or
    more, try again those set aside at a lower memory limit than this process has, then arm the guard. A file that
    cannot be read is taken for none. A failure here is logged, and serve starts all the same: the guard armed, what
    the last process left kept for the next start."""
    from agentcake import judging  # here: judging imports this module (rejudge)
    try:
        left, limit, here = _read(), process_memory.limit_bytes(), judging.judge_here()
    except Exception:  # without them the guard stays off, and the file as it was
        _log_failure()
        return
    same = left["judge"] in (None, here)  # None: no file, or one it cannot read
    ends = [*left["pending"], _end(left)] if same else []
    try:
        cut, aside, lines = _settled(left if same else _empty(), ends, limit, here)
        pending = []
    except Exception:  # the next start counts them
        _log_failure()
        (cut, aside), lines = ((left["cut"], left["set_aside"]) if same else ({}, {})), []
        pending = ends[-SETTINGS["in_a_row"]:]
    with _GUARD:
        STATE.update(_empty(), armed=True, judge=here, limit_bytes=limit, pending=pending, cut=cut, set_aside=aside)
        _save()
    _clear_staging()
    for line in lines:  # once it is kept: a log that cannot be written changes nothing
        with contextlib.suppress(OSError, ValueError):
            print(line, file=sys.stderr, flush=True)


def _settled(left, ends, limit, here):
    """The cuts and the sessions set aside after the ends, in the database too, and the lines that say so."""
    from agentcake import judging  # here: judging imports this module (rejudge)
    counts, aside, cut = dict(left["cut"]), dict(left["set_aside"]), []
    for end in ends:
        if _raised(limit, end["limit_bytes"]):  # what was cut short at a lower limit says nothing of this one
            counts, cut = {}, []
            continue
        stopped = end["stopped"]
        if stopped is not None:
            under_way, memory = (stopped["judging"] if stopped["why"] in RESTARTS else []), stopped["why"] == MEMORY
        else:  # an end it did not record: at the memory limit, most likely, where one was in force (Linux)
            under_way, memory = (end["judging"] if end["limit_bytes"] is not None else []), True
        if len(under_way) == 1:  # more than one: which took the memory is not known
            cut.append((under_way[0], memory))
    let_go = [session_id for session_id, kept in aside.items() if kept["memory"] and _raised(limit, kept["limit"])]
    for session_id in let_go:  # a new series, at the raised limit
        counts.pop(session_id, None)
    now, wait = now_ms(), SETTINGS["wait"]
    for session_id, memory in cut:
        was = counts.get(session_id, {"n": 0, "memory": False})
        counts[session_id] = {"n": was["n"] + 1, "memory": was["memory"] or memory,
                              "until_ms": now + wait["first_s"] * MS_PER_S}
    due = [session_id for session_id in dict.fromkeys(session_id for session_id, _ in cut)
           if counts[session_id]["n"] >= SETTINGS["in_a_row"]]
    if not (counts or aside):
        return {}, {}, []

    def work(con):
        kept = {session_id for (session_id,) in con.execute(
            "SELECT id FROM sessions WHERE id IN (SELECT value FROM json_each(?))", (json.dumps([*counts, *aside]),))}
        for session_id in let_go:
            judging.judge_again(con, session_id)
        for session_id in due:
            if session_id in kept:
                judging.set_aside(con, session_id)
        return kept
    kept = store.locked(work)
    for session_id in let_go:
        aside.pop(session_id)
    lines = []
    for session_id in due:
        if session_id in kept:
            times = aside[session_id]["times"] + 1 if session_id in aside else 1
            wait_s = min(wait["first_s"] * wait["factor"] ** (times - 1), wait["most_s"])
            aside[session_id] = {"limit": ends[-1]["limit_bytes"], "memory": counts[session_id]["memory"],
                                 "times": times, "until_ms": now + wait_s * MS_PER_S}
            lines.append(_line(session_id, counts[session_id]["n"], aside[session_id], now))
    return ({session_id: n for session_id, n in counts.items() if session_id in kept},
            {session_id: n for session_id, n in aside.items() if session_id in kept}, lines)


def _raised(limit, before):
    return limit is not None and before is not None and limit >= before * SETTINGS["raised_share"]


def _line(session_id, count, aside, now):
    said = {"session": session_id, "count": count, "minutes": round((aside["until_ms"] - now) / MS_PER_S / S_PER_MIN)}
    if aside["memory"] and aside["limit"]:
        return text("judge_stops_set_aside_memory", limit=round(aside["limit"] / BYTES_PER_MB), **said)
    return text("judge_stops_set_aside", **said)


def _log_failure():
    with contextlib.suppress(OSError, ValueError):  # a log that cannot be written: serve starts all the same
        traceback.print_exc()


def waiting(con):
    """{"set_aside": the sessions set aside that still wait, this judge having failed on them as their data stands
    (judging.FAILED_HERE), or their new data waiting until their wait has passed (held()), "at_memory_limit": those of
    them whose judgements were cut short at the memory limit}."""
    from agentcake import judging  # here: judging imports this module (rejudge)
    left, here = _read(), judging.judge_here()
    aside = left["set_aside"] if left["judge"] == here else {}
    rows = con.execute(
        f"SELECT id, rtrim(model_version, '{judging.FOR_WANT}') IS {judging.FAILED_HERE} FROM sessions "
        "WHERE id IN (SELECT value FROM json_each(?))", (here, json.dumps(list(aside)))).fetchall() if aside else []
    now = now_ms()
    found = [session_id for session_id, failed in rows if failed or now < aside[session_id]["until_ms"]]
    return {"set_aside": len(found), "at_memory_limit": sum(aside[session_id]["memory"] for session_id in found)}


def _read():
    """What judging.json keeps, as _empty() has it: an entry of another kind is left out, and a file that cannot be
    read is none."""
    kept = _empty()
    try:
        found = json.loads(files.read_text(_file()))
    except (OSError, ValueError, RecursionError):  # RecursionError: nested deeper than json reads
        return kept
    if not isinstance(found, dict):
        return kept
    kept["judge"] = found.get("judge") if type(found.get("judge")) is str else None
    kept.update(_end(found))
    pending = found.get("pending")
    kept["pending"] = [_end(end) for end in pending if isinstance(end, dict)] if isinstance(pending, list) else []
    kept["cut"], kept["set_aside"] = _entries(found.get("cut"), CUT), _entries(found.get("set_aside"), ASIDE)
    return kept


def _end(found):
    """What judging.json keeps of a process's end: its memory limit, the judgements under way, and its stop."""
    limit, stopped = found.get("limit_bytes"), found.get("stopped")
    if isinstance(stopped, dict) and stopped.get("why") in (None, *RESTARTS):
        stopped = {"why": stopped.get("why"), "judging": _ids(stopped.get("judging"))}
    else:
        stopped = None
    return {"limit_bytes": limit if type(limit) is int else None, "judging": _ids(found.get("judging")),
            "stopped": stopped}


def _ids(found):
    return [session_id for session_id in found if type(session_id) is str] if isinstance(found, list) else []


def _entries(found, fields):
    if not isinstance(found, dict):
        return {}
    return {session_id: {name: entry[name] for name in fields} for session_id, entry in found.items()
            if isinstance(entry, dict) and all(name in entry and type(entry[name]) in kinds
                                               for name, kinds in fields.items())}


def _save():
    """judging.json as STATE stands, under _GUARD. A write that fails (a full disk) is passed over: the guard then does
    not see that judgement cut short (the module docstring). A stop's signal handler that runs within a write, on the
    thread that writes (settle's, as serve starts: no judgement is under way then), leaves the write whole and its own
    change to the next write."""
    if _WRITING:  # under _GUARD: this thread's own write, which a signal handler interrupts
        return
    _WRITING.append(True)
    path = _file()
    staging = f"{path}.{os.getpid()}"
    try:
        with open(staging, "w", encoding="utf-8") as f:
            json.dump({key: STATE[key] for key in _empty()}, f)
        files.replace(staging, path)
    except OSError:
        with contextlib.suppress(OSError):  # gone, or never made
            os.remove(staging)
    finally:
        _WRITING.clear()


def _clear_staging():
    """The staging files a process ended within _save() left (only serve writes them, one at a time: locks.owner)."""
    folder, name = os.path.split(_file())
    mine = os.path.basename(f"{_file()}.{os.getpid()}")
    with contextlib.suppress(OSError):
        for entry in os.listdir(folder):
            tail = entry[len(name) + 1:]
            if entry.startswith(f"{name}.") and tail.isascii() and tail.isdigit() and entry != mine:
                with contextlib.suppress(OSError):
                    os.remove(os.path.join(folder, entry))


def _file():
    return os.path.join(paths.home(), SETTINGS["file"])
