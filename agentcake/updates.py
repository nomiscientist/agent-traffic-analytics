"""The monthly update of the agent lists and IP ranges and, on a server, of the city database: when it runs, the
run itself, and the record of the last one, whichever way it ran.

`agentcake lists update` runs every part at once (run(MANUAL)). `agentcake serve` calls start(): a daemon thread that
checks first at a random moment soon after the start (sources.json "update" -> "auto": first_check_s), then once every
check_every_s, and has the parts that are due run while lists_auto_update is on (defaults.json, on by default; the
settings page switches it), in a process of its own: child_command() starts this installation's Python on child().
So serve never loads the code that downloads and converts, the update's memory goes back to the system when it ends
(converting the city database takes some 70 MB of Python objects, and freed memory stays with the process that used
it), it never holds serve's GIL, and when it is killed (a memory limit's OOM kill takes the largest process) serve goes
on (deploy/cake.service: OOMPolicy=continue). The child runs at the lowest CPU priority (sources.json child_nice): on
a server with one CPU, converting the city database takes the whole CPU for minutes, and serve's answers and the
container's health check come first. The child takes the update lock and writes the record itself; serve uses what it
wrote at the next lookup (detect/lists.py and geoip.py notice a new copy). A child that ends with another status, or
is killed, is a failed run of the parts that were due, recorded as any failure. It runs in a process group of its own,
so a Ctrl-C meant for serve in a terminal doesn't cut it short, but in serve's session: on Linux a new session is a new
scheduler autogroup, where its nice value would count only against its own threads, not against serve (sched(7)). It
writes where serve writes (cake.log, the journal, the container's log). On Windows, which has no nice value, it starts
at the lowest priority class instead, with no window of its own (processes.child_options).

A part is due once its last success is every_days old: the lists counted from the day they were built, so a new
release's own lists are fresh, and the city database from when it was downloaded or last found current. A server
without a city database gets one at once, within minutes of its first start. A part that fails leaves what is in use as
it was and waits retry_after_s before it is tried again, restarts included; the daily checks never hammer a source that
is down. A server's first city database is the exception: until it is there every visitor's country is Not set, so a
failed download (or one that leaves no database to read) is tried again after missing_retry's first_s, then factor
times as long after each failure in a row, never longer than most_s (sources.json), counted from the failure's end,
restarts included, and the check thread wakes for that try (sooner_s()); the record keeps the wait as the part's
retry_s. That is the shape of RFC 9520 section 3.2's backoff for a failed DNS resolution (small at first, longer while
it keeps failing, capped), with a longer start and cap, since each try downloads the whole database. Once a database
exists, a failed update of it waits retry_after_s again. The random first moment and each installation's own dates
spread the downloads of many installations over time. PostHog came to do the same for its city database (its server
downloads GeoLite2 and again once it is 45 days old, with no setting; posthog#33123), and Matomo's "automatic updates"
of its GeoIP database have a switch: here both, on by default.

Only the public addresses in data/lists/sources.json and data/geo.json are fetched, by detect/lists_build.py and
geoip_build.py with their own User-Agent; nothing about the site, its visits or this installation is sent. Both are
imported only when a part runs, in the child or in `agentcake lists update`, never in serve.

    run(how, c=None, now=None, parts=PARTS, fetchers=None) -> the record of the run, with "details" (each part's folder,
                                     answer or error, for the command line); None for a background run while another
                                     update holds the lock (`agentcake lists update` waits for it instead). A
                                     background run reads the setting again before each part: switched off on the
                                     settings page, no further part starts (one downloading ends), and a run that
                                     started none records nothing (None)
    due(c, now) -> the parts due now, in PARTS order; [] while the setting is off
    check(c=None, now=None, command=None) -> serve's daily check: the parts due now, run by command(parts) (default
                                     child_command) in a process of its own; the failure it recorded for a child that
                                     ended with another status than 0, else None (the child recorded its run, or
                                     nothing was due)
    child_command(parts) -> [python, -I, -X utf8, -c, code, part...] (processes.own_python): child() of this
                                     installation, which is the folder that holds the agentcake package put first on
                                     sys.path (a wheel's site-packages, the release folder or checkout, or the .pyz's
                                     unpacked copy under $CAKE_HOME/pyz/: paths.PACKAGE_DIR's folder), so it runs the
                                     same AgentCake as serve whichever way it was installed
    child(parts=None, now=None, fetchers=None) -> 0: run(AUTO, ...) of the parts named (default: sys.argv[1:]), at nice
                                     value child_nice where the system has one
    sooner_s(c=None, now=None) -> seconds until serve's next check while a server with the updates on has no city
                                     database yet (its next try, or least_s when it is due already); None otherwise
    status(c=None) -> {"auto", "last", "failures", "failing"}: what /api/settings, /api/health and doctor show
                                     (failing: warn_after_failures failed runs, over retry_after_s in quick tries)
    untried(part) -> whether no update has recorded the part here yet, neither done nor failed (a skipped part leaves
                                     no mark): on a new server, the city database before serve's first check
    start() -> a threading.Event that ends the checks (serve sets it when it stops)
    loop(stop, first_s, every_s, once, sooner=None), first_wait(rng)    the thread's body and its first wait (the
                                     tests drive them)
    exclusive(wait) -> context manager: whether this process holds the update lock (locks.exclusive on lock_file)

The record, <CAKE_HOME>/updates.json: "last" {at, how: auto | manual, ok, error, parts: {part: updated | current |
skipped | failed}}, "failures" (failed runs in a row) and "failed_since" (when the first began), each part's last
success and the end of its last failure ("parts", as ISO times; retry_s, the wait after it, while there is no city
database). fetchers: {part: fetch} in place of the downloads, which the tests pass to stay offline.
"""
import datetime
import json
import math
import os
import random
import subprocess
import sys
import threading
import traceback
from time import monotonic

from agentcake import config, files, geoip, locks, paths, processes
from agentcake.detect import lists

SETTING = "lists_auto_update"
LISTS, PLACES = PARTS = ("lists", "places")
AUTO, MANUAL = "auto", "manual"
UPDATED, CURRENT, SKIPPED, FAILED = "updated", "current", "skipped", "failed"
PLACE_RESULTS = (UPDATED, CURRENT, SKIPPED)  # the keys of geoip_build.update's answer, each its part's result
MARKS = ("ok_at", "failed_at")  # each part's last success and last failure in the record
RETRY = "retry_s"  # beside them, a missing city database's wait after its last failure (missing_retry)
UTC = datetime.timezone.utc


def settings():
    return lists.update_settings()["auto"]


def _path(name):
    return os.path.join(paths.home(), settings()[name])


def _now():
    return datetime.datetime.now(UTC)


def _time(text):
    """A recorded ISO time as an aware datetime (one written without a zone is UTC); None for none, and for anything
    else that is not an ISO time, such as a city database's about.json edited by hand (it is then downloaded again)."""
    if not isinstance(text, str):
        return None
    try:
        moment = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def read_state():
    """What updates.json holds; {} before the first update, and for a file that cannot be read or holds what no run
    writes (edited by hand, or by another version), which the next run writes again from the start."""
    try:
        state = json.loads(files.read_text(_path("state_file")))  # on Windows, read again while a run replaces it
    except (OSError, ValueError):
        return {}
    return state if _as_written(state) else {}


def _as_written(state):
    """Whether a record holds what _record() writes, with the types its readers use: failures a count, each part's
    marks readable times, and the last run (if any) with its time, way, result, error and parts."""
    if not isinstance(state, dict):
        return False
    failures, marks, last = state.get("failures", 0), state.get("parts", {}), state.get("last")
    return (type(failures) is int and failures >= 0 and isinstance(marks, dict)
            and ("failed_since" not in state or _time(state["failed_since"]) is not None)
            and all(isinstance(mark, dict) and all(_time(mark[key]) for key in MARKS if key in mark)
                    and (RETRY not in mark or _a_wait(mark[RETRY])) for mark in marks.values())
            and (last is None or isinstance(last, dict) and _time(last.get("at")) is not None
                 and last.get("how") in (AUTO, MANUAL) and isinstance(last.get("ok"), bool)
                 and isinstance(last.get("parts"), dict) and "error" in last
                 and (last["error"] is None or isinstance(last["error"], str))))


def _a_wait(value):
    """Whether a recorded retry_s is a wait _note_wait() writes: a number of seconds, finite, not negative."""
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def _write_state(state):
    path = _path("state_file")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    staged = path + ".incoming"
    with files.naming(staged), open(staged, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=config.JSON_INDENT)
    files.replace(staged, path)  # on Windows, tried again while doctor or a status request reads the record


def exclusive(wait):
    """One update at a time, across processes: the background one and `agentcake lists update` would otherwise clear
    each other's half-written downloads. wait: block until the other one ends; else yield False at once. A lock file
    another user left (root running `agentcake lists update` on the data folder) still locks (locks.py): the update
    runs and records what it could not write, instead of failing before it starts and recording nothing."""
    path = _path("lock_file")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    return locks.exclusive(path, wait)


def _update_lists(c, now, fetch):
    """The lists' part: (UPDATED, the folder written) or (FAILED, the error); the lists in use stay when it fails."""
    from agentcake.detect import lists_build

    try:
        return UPDATED, lists_build.update(fetch=fetch, now=now)
    except (lists_build.BuildError, OSError) as error:  # OSError: a full or read-only disk while writing the snapshot
        return FAILED, error


def _update_places(c, now, fetch):
    """The city database's part: (its result, geoip_build.update's answer) or (FAILED, the error)."""
    from agentcake import geoip_build

    try:
        found = geoip_build.update(c, fetch=fetch, now=now)
    except (geoip_build.BuildError, OSError) as error:
        return FAILED, error
    result = next(result for result in PLACE_RESULTS if result in found)
    if result == UPDATED and geoip.database() is None:  # swapped in, yet not readable here: wait as for a failure
        problems = (geoip.status() or {}).get("errors") or [geoip.user_folder()]
        return FAILED, geoip_build.BuildError(f"downloaded, but it can't be read: {problems[0]}")
    return result, found


RUNNERS = {LISTS: _update_lists, PLACES: _update_places}


def run(how, c=None, now=None, parts=PARTS, fetchers=None):
    c, now, fetchers, began = (config.load_cfg() if c is None else c), now or _now(), fetchers or {}, monotonic()
    with exclusive(wait=how == MANUAL) as held:
        if not held:
            return None
        outcomes = {}
        for part in (part for part in PARTS if part in parts):
            if how == AUTO and not config.load_cfg().get(SETTING):
                break  # switched off since the check, or while a part downloaded: no further part starts
            outcomes[part] = RUNNERS[part](c, now, fetchers.get(part))
        if not outcomes:
            return None
        record = _record(how, outcomes, now, began)
    return dict(record, details={part: detail for part, (_, detail) in outcomes.items()})


def _record(how, outcomes, now, began):
    """Write the run into updates.json: the last run (at its start, now), the failed runs in a row and when the first
    began, each part's last success or the end of its last failure, its wait's start (now, moved on since began)."""
    ended = now + datetime.timedelta(seconds=monotonic() - began)
    state, at, failed_at = read_state(), now.isoformat(timespec="seconds"), ended.isoformat(timespec="seconds")
    marks = state.setdefault("parts", {})
    errors = [str(detail) for result, detail in outcomes.values() if result == FAILED]
    for part, (result, _) in outcomes.items():
        mark = marks.setdefault(part, {})
        if result == FAILED:
            _note_wait(part, mark)  # before failed_at changes: whether the last run of the part failed too
            mark["failed_at"] = failed_at
        elif result != SKIPPED:  # skipped: on this computer the city database is never downloaded, nor due
            mark["ok_at"] = at
            mark.pop("failed_at", None)
            mark.pop(RETRY, None)
    ok = not errors
    state["last"] = {"at": at, "how": how, "ok": ok, "error": errors[0][:settings()["error_chars"]] if errors else None,
                     "parts": {part: result for part, (result, _) in outcomes.items()}}
    state["failures"] = 0 if ok else state.get("failures", 0) + 1
    if state["failures"] == 1:  # the first failure of a row (after a success it is no longer read: status())
        state["failed_since"] = at
    _write_state(state)
    return state["last"]


def _note_wait(part, mark):
    """After a failure, the wait before the part's next try, while it is the city database and there is none yet:
    first_s after a failure that follows a success, or nothing, else factor times the wait before it, never more than
    most_s (missing_retry). Any other failure waits retry_after_s and keeps no wait of its own. A failure recorded
    without one (by 0.6.6, or while a database was there) counts as following nothing."""
    if part != PLACES or geoip.database() is not None:
        mark.pop(RETRY, None)
        return
    backoff, last = settings()["missing_retry"], mark.get(RETRY) if "failed_at" in mark else None
    grown = None if last is None else max(last, backoff["first_s"]) * backoff["factor"]  # 0 edited in grows too
    mark[RETRY] = backoff["first_s"] if grown is None else min(grown, backoff["most_s"])


def _retry_s(mark, missing):
    """How long a part waits after its last failure: retry_after_s, or the recorded wait of a city database that is
    not there yet (first_s for a failure recorded without one), never more than most_s: one edited in, or kept from a
    release whose most_s was longer, past what a timedelta holds, would stop every check."""
    if not missing:
        return settings()["retry_after_s"]
    return min(mark.get(RETRY, settings()["missing_retry"]["first_s"]), settings()["missing_retry"]["most_s"])


def due(c, now):
    if not c.get(SETTING):
        return []
    marks, every = read_state().get("parts", {}), datetime.timedelta(days=settings()["every_days"])
    built = datetime.datetime.combine(datetime.date.fromisoformat(lists.current().built), datetime.time(), tzinfo=UTC)
    found = [LISTS] if _part_due(_lists_mark(marks.get(LISTS, {}), built), built, now, every) else []
    if geoip.looks_up_places(c):
        database = geoip.database()
        downloaded = _time(database.built_at) if database else None
        if _part_due(marks.get(PLACES, {}), downloaded, now, every, missing=database is None):
            found.append(PLACES)
    return found


def _lists_mark(mark, built):
    """The lists' mark as due() counts it: a success whose lists are newer than the ones in use made no lists this
    version reads (the version before built them differently, lists_recipe.py, or they can't be read), so it counts as
    a failure at its time: tried again after retry_after_s, not a month later. A failure recorded with it came after
    it (a success clears failed_at), whatever the clock said: that one counts."""
    ok = _time(mark.get("ok_at"))
    if not (ok and ok.date() > built.date()):
        return mark
    return {"failed_at": mark.get("failed_at") or mark["ok_at"]}


def _part_due(mark, in_use_at, now, every, missing=False):
    """in_use_at: when what is in use was made (the lists' day, the database's download), counted as a success."""
    failed = _time(mark.get("failed_at"))
    if failed and now - failed < datetime.timedelta(seconds=_retry_s(mark, missing)):
        return False
    if missing:
        return True
    successes = [moment for moment in (_time(mark.get("ok_at")), in_use_at) if moment]
    return not successes or now - max(successes) >= every


def check(c=None, now=None, command=None):
    c, now = (config.load_cfg() if c is None else c), now or _now()
    parts = due(c, now)
    if not parts:
        return None
    began = monotonic()
    try:
        ended = subprocess.run((command or child_command)(parts), **processes.child_options()).returncode
    except OSError as error:  # this Python could not be started again
        failure = str(error)
    else:
        if ended == 0:
            return None
        failure = str(subprocess.CalledProcessError(ended, __name__))  # Python's own words: exit status, or signal
    with exclusive(wait=True):
        return _record(AUTO, {part: (FAILED, failure) for part in parts}, now, began)


def child_command(parts):
    root = os.path.dirname(paths.PACKAGE_DIR)
    code = f"import sys; sys.path.insert(0, {root!r}); from agentcake import updates; sys.exit(updates.child())"
    return processes.own_python("-c", code, *parts)


def child(parts=None, now=None, fetchers=None):
    _yield_cpu()
    run(AUTO, parts=sys.argv[1:] if parts is None else parts, now=now, fetchers=fetchers)
    return 0


def _yield_cpu():
    """This process, before it downloads or converts anything, at nice value child_nice. Never above the priority it
    started with: an unprivileged process may lower its own priority, not raise it. Windows has no nice value: there
    the process started at the lowest priority class (processes.child_options)."""
    if not hasattr(os, "setpriority"):
        return
    started = os.getpriority(os.PRIO_PROCESS, 0)
    os.setpriority(os.PRIO_PROCESS, 0, max(started, settings()["child_nice"]))


def status(c=None):
    c, state, cfg = (config.load_cfg() if c is None else c), read_state(), settings()
    failures, since = state.get("failures", 0), _time(state.get("failed_since"))
    failing = failures >= cfg["warn_after_failures"]
    if failing and since and RETRY in state.get("parts", {}).get(PLACES, {}):  # the first database's quick tries
        failing = _time(state["last"]["at"]) - since >= datetime.timedelta(seconds=cfg["retry_after_s"])
    return {"auto": bool(c.get(SETTING)), "last": state.get("last"), "failures": failures, "failing": failing}


def sooner_s(c=None, now=None):
    """Seconds until serve's next check while a server with the updates on has no city database yet: until its next
    try after a failure, never less than least_s, which it is when the try is due already (another update held the
    lock at its turn: `agentcake lists update`). None otherwise: the daily check comes first, as after the setting is
    switched on."""
    c, now = (config.load_cfg() if c is None else c), now or _now()
    if not (c.get(SETTING) and geoip.looks_up_places(c)) or geoip.database() is not None:
        return None
    mark = read_state().get("parts", {}).get(PLACES, {})
    failed = _time(mark.get("failed_at"))
    left = (failed + datetime.timedelta(seconds=_retry_s(mark, True)) - now).total_seconds() if failed else 0
    return max(left, settings()["missing_retry"]["least_s"])


def untried(part):
    return not read_state().get("parts", {}).get(part)


def first_wait(rng=random):
    return rng.uniform(*settings()["first_check_s"])


def loop(stop, first_s, every_s, once, sooner=None):
    """Wait first_s, then check every every_s until stop is set, or sooner when sooner() says so (sooner_s: a server's
    first city database to try again), but not after a check that failed before it recorded its failure; each check
    reads the settings again, so turning the setting off or on takes effect at the next one without a restart."""
    wait = first_s
    while not stop.wait(wait):
        wait = every_s  # after a check that failed before recording anything (a full data folder): not one a minute
        try:
            once()
            wait = _next_wait(every_s, sooner)
        except Exception:  # an unforeseen failure must not end the checks: it goes to cake.log, and the next one runs
            traceback.print_exc()


def _next_wait(every_s, sooner):
    """every_s, or what sooner() says when that is less; every_s when it fails (it goes to cake.log)."""
    try:
        soon = sooner() if sooner else None
    except Exception:  # an unforeseen failure must not end the checks: the daily one still comes
        traceback.print_exc()
        return every_s
    return every_s if soon is None else min(every_s, soon)


def start():
    stop = threading.Event()
    threading.Thread(target=loop, args=(stop, first_wait(), settings()["check_every_s"], check, sooner_s),
                     name="cake-updates", daemon=True).start()
    return stop
