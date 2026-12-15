"""The watch `agentcake serve` keeps on itself, so that a server that stops answering is started again instead of
hanging, and what /api/health and doctor say of its memory.

    start(listeners, c) -> threading.Event  tell systemd that serve is ready (READY=1, sd_notify.py), and where it is
                                             watched (watched(c)) watch it in a daemon thread until the Event is set
                                             (serve's end)
    watched(c) -> bool                       whether the watch runs: on a server, or wherever systemd watches serve
    note_lost(c)                             at a start: a stop the last process could not record, a restart (lost)
    note_work(at_ms)                         as the background work begins, and at each round of the watch: its mark
                                             (restart_loop.mark) while it is younger than quick_s, then settle(), once
    settle()                                 the background work has run quick_s: the restarts before it end their
                                             series (restart_loop.py)
    restart_status() -> int|None             exit_status once the watch ended serve to have it started again (serve()
                                             returns it), else None
    status() -> dict                         /api/health's "memory": used_bytes, limit_bytes (None off Linux),
                                             restarts, the last restarts the watch made (oldest first), reclaim,
                                             the last time it freed memory (memory_reclaim.last: None before one),
                                             and hold, until when the background work waits after restarts in a row,
                                             as the upkeep decided it (restart_loop.hold: None when it does not, and
                                             before its first round)
    Watch(listeners, probe, memory, clock, reclaim).round()  one check: "ok", "missed" (a listener did not answer) or
                                             ("restart", why, facts); the tests run it with their own probe, memory,
                                             clock and reclaim

The watch runs on a server (public_listen set), or wherever systemd watches serve (WatchdogSec:
sd_notify.watchdog_s()). Every check_s (data/liveness.json) it checks two things:
  - the memory serve holds of its own, in memory or in swap (process_memory.anon_bytes), against its limit
    (process_memory.limit_bytes: its cgroup's, else the machine's memory). At reclaim_share of it, serve first frees
    what it can (memory_reclaim.py), at most once every reclaim_every_s; at restart_share of it, serve frees what it
    can again, whenever it last did, and restarts when its memory is still that high. A reclaim runs in a thread of
    its own, waited for at most reclaim_wait_s, and frees little, so the restart is what keeps serve within its
    limit. The limit is shared: the process the monthly update starts and files in a tmpfs count against it too, and
    are not serve's own;
  - that each listener answers: OPTIONS / sent to its own address (a listener on all addresses is asked on this
    computer's loopback: 127.0.0.1 for 0.0.0.0, and for ::, which takes IPv4 too, since a computer whose IPv6 is
    turned off has no ::1 or drops what is sent to it; ::1 only where 127.0.0.1 refuses), which the listener answers
    by itself (404; the dashboard's 501) without the database. Any answer counts, as a liveness probe of Kubernetes
    counts any status; probe_timeout_s bounds each step of it (the connection, sending, each read). A round stops at
    the first listener that does not answer, and probe_failures such rounds in a row restart serve.
A round where all is well tells systemd that serve is alive (WATCHDOG=1), so that systemd also restarts a process
whose watch has stopped, and one that has not been well for WatchdogSec (deploy/cake.service), whichever restart comes
first.

A restart writes one line in the log, adds the restart to restarts_file in the data folder (the last restarts_kept),
with how long the background work had run and serve's memory limit, for the guard against restart loops
(restart_loop.py), stops serve as SIGTERM does (serve_stop.stop_serving) and has serve() return exit_status, so that the
service manager starts it again:
systemd's Restart=on-failure (deploy/cake.service), Docker Compose's restart: unless-stopped (docker-compose.yml). A
stop that has not ended after stop_wait_s ends the process there (os._exit), after at most line_wait_s for its own log
line. A stop the watch never sees, the kernel's OOM killer or systemd's watchdog ending serve, leaves the mark of the
young background work (restart_loop.mark, kept up to date by each round of the watch: note_work), and the next
start records it as a restart too, why lost (note_lost).

Why: at its memory limit a process is not stopped by the kernel, which takes back the pages of the files it reads (its
own code, the database's) and reads them again, over and over (cgroup v2 memory.max); serve can then wait so long for
the disk that it answers nothing while it still runs, and no service manager restarts a process that runs. The probe
catches a whole process that stops answering, as there. It is a liveness probe, so it reads no data (as Kubernetes
advises): requests that wait for the database while the listeners still answer are not caught. A hang that holds
Python's lock stops this thread too: under systemd, its watchdog catches that one, as it does a process that stops
altogether; Docker has no such watchdog, so nothing catches it there. A restart needs a service manager that
starts serve again, as deploy/cake.service and docker-compose.yml have; on this computer (local mode, `agentcake start`)
none does, so nothing is watched there outside systemd.
"""
import contextlib
import faulthandler
import http.client
import json
import os
import sys
import threading
import time
import traceback

from agentcake import files, judge_stops, memory_reclaim, paths, process_memory, restart_loop, sd_notify
from agentcake.datafiles import load
from agentcake.serve_stop import stop_serving
from agentcake.storage_config import now_ms
from agentcake.units import BYTES_PER_MB
from agentcake.wording import text

OK, MISSED, RESTART = "ok", "missed", "restart"
MEMORY, STALLED, LOST = "memory", "stalled", "lost"  # why serve restarted (restarts_file, the log line, doctor)
FACTS = {MEMORY: {"used_bytes": int, "limit_bytes": int}, STALLED: {"address": str}, LOST: {}}  # kept of each
_restarted = []  # exit_status, once the watch has asked serve to end (restart_status())
_WRITING = threading.Lock()  # one change of restarts_file at a time: a restart's record and settle() (the upkeep's)


def settings():
    return load("data/liveness.json")


def start(listeners, c):
    stop, systemd = threading.Event(), settings()["systemd"]
    sd_notify.notify(systemd["ready"])
    if not watched(c):
        return stop
    pings = sd_notify.watchdog_s()
    if pings is not None:  # systemd's watchdog ends a stuck process with SIGABRT: each thread's stack goes to the log
        faulthandler.enable()
    watch = Watch(listeners)
    threading.Thread(target=_loop, args=(watch, listeners, stop, pings), name="cake-liveness", daemon=True).start()
    return stop


def watched(c):
    return bool(c.get("public_listen")) or sd_notify.watchdog_s() is not None


def note_lost(c):
    """At a start, before the background work: the mark the last process left (restart_loop.left), the stop it stands
    for recorded as a restart (lost: when the work last ran, how long it had, the memory limit then) and said in the
    log, where serve is watched; elsewhere nothing restarts serve, and the mark only goes."""
    left = restart_loop.left()
    if left is not None and watched(c):
        entry = {"at_ms": left["at_ms"], "why": LOST, "work_s": left["work_s"]}
        if type(left.get("limit_bytes")) is int:
            entry["limit_bytes"] = left["limit_bytes"]
        _say(text("liveness_lost", seconds=left["work_s"]))
        _said_failed(_keep(lambda kept: kept + [entry]))
    restart_loop.unmark(for_good=False)


def note_work(at_ms):
    """The background work's mark at at_ms (restart_loop.mark: how long it has run, the memory limit) while it is
    younger than quick_s, so that a stop the watch never sees is recorded within a round of when it came; once it has
    run quick_s, settle(), once. Nothing before the work began, or once its mark went for good."""
    work = restart_loop.work_s()
    if work is None or not restart_loop.marking():
        return
    if work < restart_loop.settings()["quick_s"]:
        restart_loop.mark(at_ms, _limit())
    else:
        settle()


def settle():
    """The background work has run quick_s: the restarts before it lose their work_s, so that they count in no series
    (restart_loop.py), as Kubernetes forgets a container's back-off after a run; they stay, for doctor and /api/health.
    The mark goes for good. A full disk leaves them as they were: the next run that reaches quick_s tries again."""
    if any("work_s" in entry for entry in restarts()):
        _keep(lambda kept: [{key: value for key, value in entry.items() if key != "work_s"} for entry in kept])
    restart_loop.unmark()


def restart_status():
    return _restarted[0] if _restarted else None


def _loop(watch, listeners, stop, pings):
    cfg = watch.cfg
    wait = min(cfg["check_s"], pings) if pings else cfg["check_s"]
    while not stop.wait(wait):
        try:
            note_work(now_ms())
        except Exception:  # a mark that fails (a full disk) keeps no round from its checks: the next one marks again
            traceback.print_exc()
        try:
            found = watch.round()
        except Exception:  # a round that fails must not end the watch: the next one tries again
            traceback.print_exc()
            continue
        if found == OK:
            sd_notify.notify(cfg["systemd"]["watchdog"])
        elif found != MISSED and not stop.is_set():
            _, why, facts = found
            restart(why, facts, listeners)
            return


class Watch:
    def __init__(self, listeners, probe=None, memory=None, cfg=None, clock=time.monotonic, reclaim=None):
        self.listeners, self.cfg, self.clock = listeners, cfg or settings(), clock
        self.probe = probe or answers
        self.memory = memory or (lambda: (process_memory.anon_bytes(), process_memory.limit_bytes()))
        self.reclaim = reclaim or self._reclaim
        self.missed, self.since = 0, None  # rounds in a row in which a listener did not answer, and the first's start
        self.reclaimed = None  # when the last reclaim began, or None before the first
        self.reclaiming = None  # the last reclaim's thread, which may still run

    def round(self):
        began = self.clock()
        used, most = self.memory()
        if self._reclaim_due(used, most, began):
            self.reclaimed = began  # first: one that fails, or never starts, waits reclaim_every_s too
            self._reclaim_within(self.cfg["reclaim_wait_s"])
            after = self.memory()
            if all(after):  # else /proc could not be read again (at the limit of open files): the first reading stands
                used, most = after
        if used and most and used >= self.cfg["restart_share"] * most:
            return RESTART, MEMORY, {"used": _mb(used), "limit": _mb(most), "used_bytes": used, "limit_bytes": most}
        for listener in self.listeners:
            addresses = probe_addresses(listener, self.cfg)
            if not self.probe(addresses, self.cfg["probe_timeout_s"]):
                self.missed += 1
                self.since = began if self.since is None else self.since
                if self.missed < self.cfg["probe_failures"]:
                    return MISSED
                return RESTART, STALLED, {"address": _named(listener.server_address),
                                          "seconds": round(self.clock() - self.since)}
        self.missed, self.since = 0, None
        return OK

    def _reclaim_due(self, used, most, now):
        """At reclaim_share, once every reclaim_every_s; at restart_share, every round, whenever the last reclaim was:
        what serve holds then may have been freed since, and it restarts only when its memory is still that high."""
        if not (used and most) or used < self.cfg["reclaim_share"] * most:
            return False
        if used >= self.cfg["restart_share"] * most:
            return True
        return self.reclaimed is None or now - self.reclaimed >= self.cfg["reclaim_every_s"]

    def _reclaim_within(self, wait_s):
        """Run the reclaim in a thread of its own and wait for it at most wait_s, so that a reclaim that waits (its
        line in a log no one reads, which never returns, or a finalizer gc.collect runs that blocks) cannot keep the
        round from its checks; the collection itself holds Python's lock while it runs, as the round's own work does.
        None starts while the last one still runs, or when no thread can be had; one that fails is said in the log by
        its thread (threading.excepthook)."""
        if self.reclaiming is not None and self.reclaiming.is_alive():
            return
        try:
            self.reclaiming = threading.Thread(target=self.reclaim, name="cake-liveness-reclaim", daemon=True)
            self.reclaiming.start()
        except (RuntimeError, MemoryError):  # no thread to be had: no reclaim, the checks first
            self.reclaiming = None
            return
        self.reclaiming.join(wait_s)

    def _reclaim(self):
        done = memory_reclaim.reclaim(self.memory)
        if done:
            _say(text("liveness_reclaim", before=_mb(done["before_bytes"]), after=_mb(done["after_bytes"]),
                      limit=_mb(done["limit_bytes"]), ms=done["took_ms"]))


def probe_addresses(listener, cfg):
    """The (host, port) pairs to ask a listener on, in turn: its own address, or this computer's loopback addresses for
    one on all addresses (see the module docstring)."""
    host, port, *_ = listener.server_address  # IPv6's has flow info and scope id too
    return [(name, port) for name in cfg["probe"]["loopback"].get(host, [host])]


def answers(addresses, timeout_s):
    """Whether the listener answers OPTIONS / at the first of addresses that takes the connection, whatever its status.
    An address this computer cannot reach at all, or where nothing listens, gives way to the next; one that takes no
    connection within timeout_s does not: its listener's queue is full."""
    probe = settings()["probe"]
    for address in addresses:
        connection = http.client.HTTPConnection(*address, timeout=timeout_s)
        try:
            try:
                connection.connect()
            except TimeoutError:
                return False
            except OSError:  # unreachable, or refused
                continue
            connection.request(probe["method"], probe["path"], headers={"Connection": "close"})
            connection.getresponse().read(probe["read_bytes"])
            return True
        except (OSError, http.client.HTTPException):  # reset, timed out, or no HTTP answer
            return False
        finally:
            connection.close()
    return False


def restart(why, facts, listeners):
    cfg = settings()
    _restarted.append(cfg["exit_status"])
    try:  # first, so that the process ends even when what follows fails
        threading.Thread(target=_end_after, args=(cfg["stop_wait_s"], cfg["exit_status"]), name="cake-liveness-end",
                         daemon=True).start()
    except Exception:  # no thread to be had (one way a server stops answering), or no memory for one: end now, the
        with contextlib.suppress(Exception):  # restart recorded first (a file does not wait for a reader, as a log may)
            judge_stops.stopping(why)
            _record(why, facts, cfg)
        os._exit(cfg["exit_status"])
    try:
        judge_stops.stopping(why)  # which judgement it cuts short, and why (before a log line that may block)
        print(text("liveness_restart_" + why, **facts), file=sys.stderr, flush=True)
        _record(why, facts, cfg)
    finally:
        stop_serving(listeners)


def _end_after(wait_s, status):
    threading.Event().wait(wait_s)
    try:  # the line in a thread of its own: a write to a log no one reads (a full pipe) never returns
        line = threading.Thread(target=_say, args=(text("liveness_stop_late", seconds=wait_s),), daemon=True)
        line.start()
        line.join(settings()["line_wait_s"])
    finally:
        os._exit(status)  # the stop did not end: end the process, so that it is started again, said or not


def _say(line):
    print(line, file=sys.stderr, flush=True)


def status():
    kept, limit = restarts(), process_memory.limit_bytes()
    return {"used_bytes": process_memory.anon_bytes(), "limit_bytes": limit, "restarts": kept,
            "reclaim": memory_reclaim.last(), "hold": restart_loop.hold(kept, now_ms(), lambda: limit, decide=False)}


def restarts():
    """The restarts kept in restarts_file, oldest first, as _record() wrote them; [] for none, or for a file that
    cannot be read."""
    try:
        kept = json.loads(files.read_text(_restarts_file()))
    except (OSError, ValueError):
        return []
    return [entry for entry in kept if _as_recorded(entry)] if isinstance(kept, list) else []


def _as_recorded(entry):
    facts = FACTS.get(entry.get("why")) if isinstance(entry, dict) else None
    return facts is not None and type(entry.get("at_ms")) is int and all(
        type(entry.get(key)) is kind for key, kind in facts.items())


def _record(why, facts, cfg):
    """The restart, last in restarts_file, with work_s when the background work had begun, and serve's memory limit
    (restart_loop.py); the mark of the young work then goes for good: this stop is counted here. 0.6.6 reads a memory
    or a stalled entry as its own (_as_recorded checks the keys it knows) and keeps it whole; a lost one it drops."""
    entry = {"at_ms": now_ms(), "why": why, **{key: facts[key] for key in FACTS[why]}}
    work_s, limit = restart_loop.work_s(), facts["limit_bytes"] if "limit_bytes" in facts else _limit()
    if work_s is not None:
        entry["work_s"] = work_s
    if type(limit) is int:
        entry["limit_bytes"] = limit
    try:
        _said_failed(_keep(lambda kept: kept + [entry], cfg))
    finally:
        restart_loop.unmark()


def _limit():
    try:
        return process_memory.limit_bytes()
    except Exception:  # no memory, or no file to be had (one way a server stops answering): the restart is recorded
        return None


def _said_failed(error):
    if error is not None:  # a full disk: serve goes on without the record
        print(text("liveness_record_failed", error=error), file=sys.stderr, flush=True)


def _keep(change, cfg=None):
    """restarts_file as change(the restarts kept, oldest first) gives them, the last restarts_kept, one change at a
    time; the OSError that left it as it was (a full disk), else None."""
    cfg = cfg or settings()
    with _WRITING:
        kept = change(restarts())[-cfg["restarts_kept"]:]
        path = _restarts_file()
        staging = f"{path}.{os.getpid()}"
        try:
            with files.naming(staging), open(staging, "w", encoding="utf-8") as f:
                json.dump(kept, f)
            files.replace(staging, path)
        except OSError as error:
            with contextlib.suppress(OSError):  # gone, or never made
                os.remove(staging)
            return error
    return None


def _restarts_file():
    return os.path.join(paths.home(), settings()["restarts_file"])


def _mb(n):
    return round(n / BYTES_PER_MB)


def _named(address):
    host, port, *_ = address  # IPv6's has flow info and scope id too
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
