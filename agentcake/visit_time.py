"""A session's active time and time kept on its visits row (visits.active_ms, total_ms), so that GET /api/web
reads a number instead of following again, on every request, when each tab of each session was shown.

The dashboard counts a session's active time over all its tabs (web_sessions.py, web_time.session_active): for tabs
whose times overlap, the union of the stretches each one's page was shown, which only every change of visibility kept of
each tab tells, in its env and raw chunks. Worked out on every request, that read every such record of the range each
time (on 0.6.6, one site's last 30 days: 341,892 such records of 279 tabs, 2.3 s of CPU per request). As PostHog's web
analytics reads each session's numbers from its sessions table, which keeps them as the events arrive, instead of the
events, a session's time is now worked out once each time what it rests on changes, and kept:

    on its revision (visits.time_rev, schema.sql): SQLite gives the visit's time a new one on every write it rests on
        (an upload, events added, a tab joining, leaving or deleted, a tab's first or last record time or hidden time
        rewritten, as web_props.fill rewrites them, a tab's class, site or self-check mark, which decide whether it
        counts, or its replay freed) and makes the kept time stale then (time_basis NULL); on no other write, the rest
        of a tab's verdict among them, which the likely intent rests on and the time does not: after an upgrade that
        changed the judge every session is judged again, and a verdict judged the same again leaves its time kept. A
        time is kept only on the revision it was read at, so one worked out from what changed meanwhile is not;
    from every record (work_out): a time read past a record that could not be read (a chunk file not there, a chunk in
        a codec this Python cannot read or one that fails its checks) is the page's answer, as it always was, and is not
        kept, as nothing would make it stale once the record can be read again: the night moves chunks, the same
        records, without a new revision, and a read that began before a move may find the old file deleted. Nor,
        on purpose, does a kept time go stale when a record of it can no longer be read afterwards for a reason
        outside AgentCake (a copy of cake.db without its replay files, a file deleted or damaged by hand): the page
        goes on showing the time read when every record was there. AgentCake itself drops a replay only with its
        tab's replay_freed_ms (space.py) or with the whole tab (delete.py), each of which gives the visit a new
        revision (intent_tab_changed, intent_tab_deleted);
    under its basis (time_basis): a fingerprint of every file of this package and the codecs this Python reads, which
        decide what web_time reads and how, read as the server starts (maintenance.start): any other code (a new
        release, another candidate of one, which keeps its version number, a checkout being edited) or a Python that
        reads other codecs works every time out again.

/api/web works out the time of each session that has none kept, as it always did, and keeps those of the sessions of
several tabs once its read is over (keep), a batch at most and only if that waits for nothing: its answer is ready, and
a session of one tab has its time on its row. Each maintenance round works out the stale ones and those kept under
another basis, the newest sessions first, for data/intent.json time_refresh round_ms and batch at most
(refresh), writing each once; before each session it lets the requests being answered end, as a loop's judgements do
(store.in_turn), so that a page waits for one session's time at most, never for a round (requests_first: until the
round's deadline at most, and a session a page kept meanwhile is not worked out again). So after an upgrade every
session's time is worked out again in the background, and until it is, the dashboard works it out on each request as
before: no number changes. A tab session an upgrade from before
0.6.2 has not placed in a visit yet has no row: its time is worked out each time (one tab: nothing is read but its row).
A session whose time a round cannot work out (a record that cannot be read: cake.log has one line a round for them
all) is made stale, so that the basis it was kept under holds no other back, and passed over by the next rounds
while it stays at that revision and among the ones a round lists, and until AgentCake starts again.

    basis() -> the basis a time is kept under now
    tabs(con, visit_id) -> its tabs' times as web_time.session_active takes them, in web_sessions.py's order
    work_out(con, tabs) -> (time, whole): web_time.session_active over tabs; whole: from every record, so it may be kept
    keep(found)         found: [(visit id, revision, time)] that /api/web worked out: a batch kept once its read is
                        over, if the store's lock is free, no other process writes and no loop has its turn
    refresh(deadline) -> how many it worked out: the stale ones until time.monotonic() passes deadline (one read even
                        then) or it read a batch
    round_s()           how long a round may work them out, in seconds
"""
import functools
import hashlib
import os
import sys
import time
import traceback

from agentcake import codecs, paths, replay_chunks, store, web_time
from agentcake.api import visits
from agentcake.datafiles import load
from agentcake.units import MS_PER_S

BASIS_CHARS = 16  # protocol: the basis format, hex digits every visits row keeps (64 bits tell bases apart)
# The visits whose time a round works out, newest first: those made stale (time_basis NULL), then those kept under
# another basis (an older release's), one basis at a time: the first above the basis now, else the last below it, each
# found by one search of the index (visits_time), whichever SQLite's planner, as every round asks and in the steady
# state finds none. They are not made stale first, as visit_intent.py makes its intents stale: that would write every
# visit twice after an upgrade.
STALE = "SELECT id, time_rev FROM visits WHERE time_basis IS NULL ORDER BY start_ms DESC, id DESC LIMIT ?"
OTHER_BASIS = ("SELECT id, time_rev FROM visits WHERE time_basis = COALESCE((SELECT time_basis FROM visits WHERE "
               "time_basis > ?1 ORDER BY time_basis LIMIT 1), (SELECT time_basis FROM visits WHERE time_basis < ?1 "
               "ORDER BY time_basis DESC LIMIT 1)) ORDER BY start_ms DESC, id DESC LIMIT ?2")  # ?1: the basis now
KEEP = "UPDATE visits SET active_ms = ?, total_ms = ?, time_basis = ? WHERE id = ? AND time_rev IS ?"
# A visit a round could not work out, kept under another basis: made stale, as the round lists the stale ones first, so
# that a basis left with only such visits is not the one it lists every round, the next basis's never
GIVEN_UP = "UPDATE visits SET time_basis = NULL WHERE id = ? AND time_rev IS ? AND time_basis IS NOT NULL"
# A visit's tab sessions that count, as visits.TABS joins them to a session, in web_sessions.py's order
TABS = ("SELECT ps.id, pw.first_t, pw.last_t, pw.hidden_ms, pw.hidden_since FROM session_web pw JOIN sessions ps "
        f"ON ps.id = pw.session_id WHERE pw.visit_id = ? AND {visits.tab_counts('ps')} ORDER BY ps.start_ms, ps.id")
# What a read of the records that can be read passes over (streams.readable_events): a chunk file not there, a chunk in
# a codec this Python cannot read, a chunk that fails its checks
LEFT_OUT = (FileNotFoundError, codecs.CodecUnavailable, replay_chunks.ChunkError)
_failed = {}  # {visit id: revision} that a round could not work out: not tried again while its revision stays


# Where the rounds' budget is: a data file no verdict depends on (judging.NOT_JUDGE), though the dashboard reads the
# times; in any other data file, the release that changed it would make every verdict an older judge's, and every
# session would be judged again after the upgrade (and after going back), each one's kept time made stale as it is.
SETTINGS_FILE = "data/intent.json"


def settings():
    return load(SETTINGS_FILE)["time_refresh"]


@functools.lru_cache(maxsize=None)
def basis():
    """A fingerprint of every file of this package, as judging.fingerprint makes one of the judge's alone (each file's
    path and length, then its bytes), and of the codecs this Python reads: its first BASIS_CHARS hex digits. Not the
    version: a release's candidates share it, and so does a checkout being edited, while any module a time rests on
    may change. Worked out once a process, as it starts (maintenance.start: 0.6.7, 904 files, 4.9 MB, about 0.15 s of
    CPU). An entry that cannot be read as a file is not one of the package's, nor a module Python could load: one gone
    between the listing and its reading (an editor's temporary file in a checkout being edited), a named pipe (whose
    opening would wait for a writer, the server's start with it), one this user may not read."""
    digest = hashlib.sha256()
    for folder, folders, files in os.walk(paths.PACKAGE_DIR):
        folders[:] = sorted(name for name in folders if not name.startswith((".", "__")))
        for name in sorted(name for name in files if not name.startswith(".") and not name.endswith(".pyc")):
            path = os.path.join(folder, name)
            if not os.path.isfile(path):
                continue
            try:
                with open(path, "rb") as handle:
                    content = handle.read()
            except OSError:
                continue
            digest.update(f"{os.path.relpath(path, paths.PACKAGE_DIR).replace(os.sep, '/')}\n{len(content)}\n"
                          .encode("utf-8"))
            digest.update(content)
    digest.update(f"codecs\n{' '.join(codecs.readable())}\n".encode("utf-8"))
    return digest.hexdigest()[:BASIS_CHARS]


def tabs(con, visit_id):
    return con.execute(TABS, (visit_id,)).fetchall()


def work_out(con, tabs):
    """(time, whole) of a session over its tabs (web_time.session_active): whole when every record was read, as a
    time must be to be kept; else over the records that can be read (streams.readable_events), read again from the
    start, as the page answers."""
    try:
        return web_time.session_active(con, tabs), True
    except LEFT_OUT:
        return web_time.session_active(con, tabs, skip_missing=True), False


def keep(found):
    if found and not store.loop_in_turn():  # a loop that has its turn goes first (store.py): the round keeps them
        try:
            store.locked(lambda con: _write(con, found[:settings()["batch"]]), wait=False)
        except Exception:  # the page still answers; the next page or the round keeps them
            traceback.print_exc()


def refresh(deadline):
    batch, now = settings()["batch"], basis()
    con = visits.connect()
    try:
        listed = batch + len(_failed)
        stale = con.execute(STALE, (listed,)).fetchall()
        if len(stale) < listed:
            stale += con.execute(OTHER_BASIS, (now, listed - len(stale))).fetchall()
        _forget(stale)
        # of the sessions whose records could not be read: how many, and the first one's error in words, not the errors,
        # each of which holds the frames it was raised through (a chunk's bytes) and this one, in a cycle with its list
        found, given_up, left_out, first_left_out, done = [], [], 0, "", 0
        for visit_id, revision in stale:
            if done >= batch or (done and time.monotonic() >= deadline):
                break
            if _failed.get(visit_id) == revision:
                continue
            if not requests_first(deadline) and done:
                break
            try:
                read = _read(con, visit_id, now)
            except Exception as error:  # made stale (GIVEN_UP); the round goes on with the others
                if isinstance(error, LEFT_OUT):  # as of a copy without its replay files: said once a round, below
                    left_out += 1
                    first_left_out = first_left_out or f"{type(error).__name__}: {error}"
                else:
                    traceback.print_exc()
                _failed[visit_id] = revision
                given_up.append((visit_id, revision))
                done += 1
                continue
            if read:  # a session deleted, or kept by a page, meanwhile takes no turn
                done += 1
                found.append((visit_id, *read))
    finally:
        con.close()
    if left_out:
        print(f"visit_time: {left_out} session(s) keep no active time, as a record of theirs cannot be read "
              f"(the first: {first_left_out})", file=sys.stderr)
    if found or given_up:
        store.in_turn(lambda write: _write(write, found, given_up))
    return len(found)


def round_s():
    return settings()["round_ms"] / MS_PER_S


def _read(con, visit_id, now):
    """(revision, time) of a visit read at once (one snapshot), from every record; None for one not there any more, or
    kept under the basis now meanwhile (a page's, keep); a record that cannot be read raises (work_out)."""
    with visits.snapshot(con):
        row = con.execute("SELECT time_rev, time_basis FROM visits WHERE id = ?", (visit_id,)).fetchone()
        if row is None or row[1] == now:
            return None
        return row[0], web_time.session_active(con, tabs(con, visit_id))


def requests_first(deadline):
    """Let the threads waiting for store.LOCK and the requests being answered now go first, as a loop's judgements let
    them (store.in_turn), until deadline (time.monotonic()) at most: whether they all did. Within serving(), at once (a
    request gives way to none). A round (refresh, visit_intent's) takes the lock after only in turn, so its wait is not
    one store.loop_in_turn() tells the requests of."""
    return store.LOCK.serves() or store.LOCK.after_waiting(max(deadline - time.monotonic(), 0), published=False)


def _write(con, found, given_up=()):
    """Keep each time on its visit, if the visit is still at the revision the time was read at; make stale those of
    the visits a round could not work out (GIVEN_UP)."""
    now = basis()
    con.executemany(KEEP, [(*(spent or (None, None)), now, visit_id, revision) for visit_id, revision, spent in found])
    con.executemany(GIVEN_UP, given_up)


def _forget(stale):
    """Forget the failures that hold no session back any more: a new revision, or not listed (kept since, or behind
    the ones a round lists)."""
    listed = dict(stale)
    for visit_id, revision in list(_failed.items()):
        if listed.get(visit_id) != revision:
            _failed.pop(visit_id, None)
