"""The database: one SQLite file in WAL mode, $CAKE_HOME/cake.db, with the tables of schema.sql.

db() opens it. A new database, or one an older cake made, is set up once: write-ahead-log mode (readers do not wait for
the writer), the columns newer versions brought to the tables it has, the tables and indexes of schema.sql, then PRAGMA
user_version = SCHEMA_VERSION, a fingerprint of schema.sql and ADDED_COLUMNS; a database with that version is opened as
it is (every upload request opens the database). Changing schema.sql or ADDED_COLUMNS changes the version by itself.
Connections that find the database not set up take turns within this process (SETTING_UP), and each looks at the version
again when its turn comes: the first page of a new install sends several requests at once, and only one of them sets the
database up. A set-up that meets another process's (a command run while the server answers) waits for it and tries
again, for db_timeout_s at most. A set-up writes the database, so the process doing it owns the data folder meanwhile
(locks.owner): the server, which owns it from start to end, goes on at once; another process waits for the owner, a
write's db_timeout_s at most, and opens the database owning nothing once the owner has set it up meanwhile (another
process that opened the new database first); else it gets locks.Owned, nothing set up. A database already set up is
opened without owning the folder, so a command that only reads it (delete --dry-run) goes on while the server runs.
Replays live next to it in chunk files (streams.py). prune(con, days) deletes whole visits (the sessions the dashboard
counts: every tab session of one) older than the retention the user chose (by default nothing is deleted by age), chunks
included. parts(values) splits a list of values to bind into lists one statement can take. setting(), set_setting() and
delete_setting() read and write the database's own state (the settings table: what `agentcake migrate` did, whether
dropped chunks wait for a reclaim, whether a checkpoint is due, the address salt). LOCK lets one writer at a time into
the database and the chunk files within this process (collect, the judging before a page, the maintenance thread).
locked(work) runs work under it, on a connection of its own, and commits; in_turn(work) does the same once every thread
waiting for LOCK when it asks has had it, for a loop that takes LOCK once per item, the judging of many sessions: on a
busy computer a threading.Lock let go is most often taken again at once by the thread that let it go, so an upload or a
page waiting meanwhile used to wait for the whole loop (an upgrade judges every session anew), and now waits for one
item at most. A request that takes LOCK several times in a row (an upload, which stores its batch, then may judge its
session; a page judging its stale sessions first) does so within serving(): in_turn waits for it to end as for a thread
waiting, so that the loop takes no turn between its takes. Loops wait for their turn one at a time and take turns, an
item each (TURNS), so a request waiting while two run (the round and a log import) has the lock after one item, not one
of each, and neither loop holds the other up for a whole batch; within serving(), a request's in_turn is locked(): a
request never gives way, so a loop and a request never wait for each other. A request that finds within serving() no
loop with its turn that may go first (loop_in_turn()) waits for no loop's item (in_turn): a loop that has its turn later
waits for it; a page that finds one leaves what it would judge or keep rather than wait for the item (judging.catch_up). Something deleted for good (a deletion's
record, a replaced salt) leaves cake.db once a checkpoint copies the new pages in: mark_checkpoint_due(con, now_ms) in
the transaction that deletes it, then empty_log(con) after the commit checkpoints the write-ahead log into cake.db and
empties it. A reader that stops that checkpoint, or a process that dies before it, leaves it due, and the maintenance
round makes it (checkpoint_if_due).
"""
import contextlib
import itertools
import json
import pathlib
import sqlite3
import threading
import time
import zlib

from agentcake import judge_pause, locks, paths
from agentcake.config import load_cfg
from agentcake.storage_config import ms_from_days, now_ms as clock_ms


class Lock:
    """LOCK: a threading.Lock that gives a ticket to each thread asking for it, kept until it has it or gives up, and
    to each request within serving(), kept until it ends, so that in_turn() can let them go first. A thread has its
    ticket before it tries the lock, so that a loop letting go of it meanwhile sees it. in_turn() lets go first only
    those there when it asks (after_waiting): a server never without a request waiting would hold it up for good, and
    the maintenance round with it (sealing, giving space back, the checkpoint)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._changed = threading.Condition(threading.Lock())  # guards the tickets; told whenever one goes
        self._next = itertools.count()
        self._waiting, self._serving = set(), set()
        self._awaited = frozenset()  # the tickets after_waiting() waits for now (waits_for_this)
        self._mine = threading.local()  # .serving: this thread's tickets of serving(), which it never waits for

    def acquire(self, blocking=True, timeout=-1):
        ticket = self._take(self._waiting)
        try:
            return self._lock.acquire(blocking, timeout)
        finally:  # taken, refused, timed out or interrupted: no longer waiting
            self._give_back(self._waiting, ticket)

    def release(self):
        self._lock.release()

    def locked(self):
        return self._lock.locked()

    def waiting(self):
        """How many threads wait for it now."""
        with self._changed:
            return len(self._waiting)

    def after_waiting(self, timeout_s=None, published=True):
        """Return once each thread waiting for it now has had it or given up, and each request serving now (but this
        thread's own) has ended, or timeout_s has passed: whether they had. Those that come meanwhile have their turn
        before the next in_turn(). published: in_turn's, which takes the lock after (waits_for_this tells them)."""
        with self._changed:
            there = (self._waiting | self._serving) - self._own()
            self._awaited = frozenset(there) if published else self._awaited
            try:
                return self._changed.wait_for(lambda: not there & (self._waiting | self._serving), timeout_s)
            finally:
                self._awaited = frozenset() if published else self._awaited

    def waits_for_this(self):
        """Whether a thread in after_waiting() waits now for a request this thread serves (serving()): it goes on only
        once that request has ended."""
        with self._changed:
            return bool(self._awaited & self._own())

    @contextlib.contextmanager
    def serving(self):
        """Mark a request that takes the lock several times in a row: after_waiting() waits for it to end."""
        ticket = self._take(self._serving)
        try:
            self._own().add(ticket)
            judge_pause.arm()
            yield
        finally:
            self._own().discard(ticket)
            self._give_back(self._serving, ticket)

    def serves(self):
        """Whether this thread is within serving()."""
        return bool(self._own())

    def served(self):
        """Whether a request is within serving() now."""
        with self._changed:
            return bool(self._serving)

    def give_way(self, timeout_s):
        """A loop's judgement holding the lock pauses for the requests within serving() (judge_pause.py): return once
        none is, or a thread waits for the lock, or after timeout_s."""
        with self._changed:
            self._changed.wait_for(lambda: not self._serving or self._waiting, timeout_s)

    def _own(self):
        if not hasattr(self._mine, "serving"):
            self._mine.serving = set()
        return self._mine.serving

    def _take(self, tickets):
        with self._changed:
            ticket = next(self._next)
            tickets.add(ticket)
            self._changed.notify_all()  # a judgement giving way goes on for a thread that waits (give_way)
            return ticket

    def _give_back(self, tickets, ticket):
        with self._changed:
            tickets.discard(ticket)
            self._changed.notify_all()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()


LOCK = Lock()
TURNS = Lock()  # one loop at a time waits for its turn and takes LOCK, in the order they ask (in_turn)
SETTING_UP = threading.Lock()  # one set-up at a time in this process; not LOCK, which callers of db() may hold already
SCHEMA = pathlib.Path(paths.SCHEMA_FILE).read_text(encoding="utf-8")
# Columns newer than a table's first version: {table: ((name, type), ...)}, the same as in schema.sql
ADDED_COLUMNS = {"sessions": (("origin", "TEXT DEFAULT 'site'"),  # 0.3.2: site or other; 'demo' until 0.4.0
                              ("judged_ms", "INT DEFAULT 0"), ("net", "TEXT"),  # 0.3.3: lazy judging, network facts
                              ("replay_freed_ms", "INT"), ("events_dropped", "INT DEFAULT 0"),  # 0.3.4: space
                              ("events_refused", "INT DEFAULT 0"),  # records over the per-session limit
                              ("verdict_class", "TEXT"), ("agent_row", "TEXT"), ("agent_name", "TEXT"),
                              ("confidence", "TEXT"), ("reasons", "TEXT"), ("layers", "TEXT"),
                              ("verdict_detail", "TEXT"),  # the four layers' verdict
                              ("first_action_ms", "INT"), ("last_action_ms", "INT"),  # the action span
                              ("model_version", "TEXT")),  # the judge that made the verdict (judging.py)
                 "requests": (("pv", "TEXT"),),  # the page view of the batch a request brought
                 "srv": (("pv", "TEXT"), ("ua_match", "INT"), ("lang_match", "INT"),  # reuse, comparisons
                         ("reuses", "INT DEFAULT 0")),
                 "session_web": (("person", "TEXT"),  # the identify hash (window.cake.identify())
                                 ("vis_t", "REAL"),  # the latest change of visibility followed (web_time.py)
                                 ("vis_pv", "TEXT"),  # the page view that is the tab's after it
                                 ("visit_id", "TEXT"), ("window_id", "TEXT"),  # 0.6.2: its visit, its tab (w)
                                 ("browser_session", "TEXT")),  # 0.6.2: the browser session id (bs) it carried
                 "visits": (("intent", "TEXT"), ("intent_detail", "TEXT"), ("intent_basis", "TEXT"),  # 0.6.5
                            ("intent_rev", "INT DEFAULT 0"), ("active_ms", "REAL"), ("total_ms", "REAL"),
                            ("time_basis", "TEXT"), ("time_rev", "INT DEFAULT 0")),  # 0.6.7: kept time, active_ms on
                 # 0.6.5's own: the account's email address, for a cake.db a candidate of 0.6.5 set up before it
                 "dashboard_password": (("email", "TEXT"),)}
# The tables whose rows belong to a session: every table with a session_id column, as the database has them now.
SESSION_TABLES = ("SELECT m.name FROM sqlite_master m JOIN pragma_table_info(m.name) p "
                  "WHERE m.type = 'table' AND p.name = 'session_id' ORDER BY m.name")
RECLAIM_DUE = "reclaim_due_ms"  # settings key: chunks were dropped and their file space is not back yet
CHECKPOINT_DUE = "checkpoint_due_ms"  # settings key: a reader stopped the checkpoint that was to empty the log
# settings key of what `agentcake migrate` did (migrate.py), the one setting that names sessions: its "failed" entries
# are "<session id>" MIGRATION_SEPARATOR "<why>", which a deletion takes out (delete_rows.scrub_settings)
MIGRATION, MIGRATION_SEPARATOR = "migration", ": "
SQL_VARIABLES = 999  # protocol: SQLITE_MAX_VARIABLE_NUMBER's default before SQLite 3.32, the most ? of one statement
# The tab sessions retention deletes: those of every visit whose last tab session ended before :cut, and each tab
# session in no visit yet (recorded before the upgrade to visits placed it, visit_upgrade.py) that did, by itself.
PRUNED = ("SELECT w.session_id FROM visits v JOIN session_web w ON w.visit_id = v.id WHERE v.end_ms < :cut UNION "
          "SELECT s.id FROM sessions s WHERE s.end_ms < :cut AND NOT EXISTS (SELECT 1 FROM session_web w WHERE "
          "w.session_id = s.id AND w.visit_id IS NOT NULL)")


def schema_version(schema, added_columns):
    """The PRAGMA user_version of a database set up with this schema text and these added columns: a fingerprint
    of both, so that changing either (a table, index, trigger or column) gives another version and every database
    is set up once more. Halved to stay positive: user_version is a signed 32-bit integer."""
    return zlib.crc32((schema + repr(added_columns)).encode("utf-8")) >> 1


SCHEMA_VERSION = schema_version(SCHEMA, ADDED_COLUMNS)  # nothing to raise by hand when schema.sql changes


def db():
    paths.make_home()
    timeout_s = load_cfg()["db_timeout_s"]
    con = sqlite3.connect(paths.db_file(), timeout=timeout_s)
    try:
        if not _is_set_up(con):
            # a set-up writes: this process owns the data folder until it is done, unless the owner sets it up meanwhile
            with locks.owner(wait_s=timeout_s, until=lambda: _is_set_up(con)) as owned:
                if owned:
                    _set_up_once(con, timeout_s)
    except BaseException:  # the caller gets no connection to close, so this one is closed here before the error goes on
        con.close()
        raise
    return con


def _is_set_up(con):
    return con.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION


def _set_up_once(con, timeout_s):
    """Set the database up, unless another connection has by the time this one's turn comes. The change of journal
    mode a set-up begins with turns a read lock into a write lock, and SQLite does not wait for that (two connections
    could wait for each other forever): meeting another process's set-up as it writes, it answers "database is locked"
    at once, whatever the busy timeout. The set-up then waits for the writer, looks at the version again and tries
    again, until timeout_s (db_timeout_s) has passed, as when it read the tables before another writer changed them."""
    with SETTING_UP:
        give_up_at = time.monotonic() + timeout_s
        while not _is_set_up(con):
            seen = con.execute("PRAGMA schema_version").fetchone()[0]  # SQLite's: a schema change committed changes it
            try:
                _set_up(con)
                return
            except sqlite3.OperationalError as error:
                con.rollback()  # cut short within its transaction, it keeps nothing of it (outside one: nothing to do)
                stale = con.execute("PRAGMA schema_version").fetchone()[0] != seen  # a column it adds may be there
                if not (_is_locked(error) or stale) or time.monotonic() >= give_up_at:
                    raise
            _wait_for_writer(con)


def _is_locked(error):
    """Whether SQLite answered "database is locked": SQLITE_BUSY, or one of its extended codes."""
    code = getattr(error, "sqlite_errorcode", sqlite3.SQLITE_OK)  # an error Python's sqlite3 made itself has none
    return code & 0xFF == sqlite3.SQLITE_BUSY  # protocol: an extended result code's low byte is its primary code


def _wait_for_writer(con):
    """Wait until no other connection is writing, for the busy timeout at most. SQLite waits for a write lock asked
    for before anything is read, as BEGIN IMMEDIATE asks for it; it does not for one asked for after reading."""
    con.execute("BEGIN IMMEDIATE")
    con.rollback()


def _set_up(con):
    """A new database, or one an older cake (or a cake with another schema) set up: WAL mode, then in one transaction
    the newer columns of the tables it has (schema.sql makes a table with every column), schema.sql (an index may be
    on a newer column) and the version. Others see it as it was until it commits; cut short, it is left as it was."""
    con.execute("PRAGMA journal_mode=WAL")  # kept in the file: every later connection is in WAL mode too
    script = "BEGIN IMMEDIATE;\n"  # after the journal mode, which a transaction may not change
    for table, added in ADDED_COLUMNS.items():
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        script += "".join(f"ALTER TABLE {table} ADD COLUMN {c} {typ};\n" for c, typ in added if cols and c not in cols)
    con.executescript(f"{script}{SCHEMA}\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;")


def prune(con, days, now_ms=None):
    """Only when the user chose 30 or 90 days (the default, 0, keeps everything): delete the visits whose last tab
    session ended longer ago than that, whole (PRUNED: never part of a visit). Every row of every table with a
    session_id column goes with their tab sessions (chunks and open windows of every stream, small events, server half,
    segments, labels, network facts), read from the database so that a table a later step adds is not left behind,
    then the visits' rows. Returns how many tab sessions were deleted; their chunk files give the bytes back at the
    next maintenance round (space.reclaim_if_due)."""
    if not days or int(days) <= 0:
        return 0
    now_ms = clock_ms() if now_ms is None else now_ms
    cut = now_ms - ms_from_days(int(days))
    ids = [session_id for (session_id,) in con.execute(PRUNED, {"cut": cut})]
    tables = [table for (table,) in con.execute(SESSION_TABLES).fetchall()]
    for part in parts(ids):
        marks = ",".join("?" * len(part))
        for table in tables:
            con.execute(f"DELETE FROM {table} WHERE session_id IN ({marks})", part)
        con.execute(f"DELETE FROM sessions WHERE id IN ({marks})", part)
    con.execute("DELETE FROM visits WHERE end_ms < ? AND NOT EXISTS (SELECT 1 FROM session_web w WHERE "
                "w.visit_id = visits.id)", (cut,))
    if ids:
        mark_reclaim_due(con, now_ms)
    return len(ids)


def in_turn(work):
    """locked(work) once the threads waiting for LOCK when it asks have had it, and the requests serving then have
    ended; one loop at a time; within serving(), at once (the module docstring)."""
    if LOCK.serves():
        return locked(work)
    TURNS.after_waiting()  # a loop that asked meanwhile has its turn first: the loops take turns, an item each
    with TURNS:
        LOCK.after_waiting()
        with judge_pause.turn():
            return locked(work)


def loop_in_turn():
    """Whether a loop has its turn (in_turn, out of serving()) and may take LOCK before a request this thread serves
    has ended: it holds LOCK, or waits for requests there but not this one (the module docstring)."""
    return TURNS.locked() and not LOCK.waits_for_this()


@contextlib.contextmanager
def serving():
    """Within it a request takes LOCK several times in a row; in_turn() waits for it to end (the module docstring)."""
    with LOCK.serving():
        yield


def answered(method, view):
    """view(), for a GET within serving(): a page, or what one shows, may take LOCK more than once (the judging of its
    stale sessions, then what it fills in, the times it keeps), and a loop judging in turn takes no turn in between.
    Both listeners of the dashboard (server.py, dashboard_server.py) answer through it; a POST is answered as before."""
    if method != "GET":
        return view()
    with serving():
        return view()


def locked(work, wait=True):
    """work(con) under LOCK, on a connection of its own, committed after it: what work returned. Without wait (a write
    that only spares later work: visit_time.keep), only if that waits for nothing, LOCK free now and no other process
    writing (busy timeout 0); else None at once, nothing written."""
    if not LOCK.acquire(blocking=wait):
        return None
    try:
        with contextlib.closing(db()) as con:  # what was not committed is rolled back as it closes
            if not wait:
                con.execute("PRAGMA busy_timeout = 0")
            out = work(con)
            con.commit()
            return out
    except sqlite3.OperationalError as error:
        if wait or not _is_locked(error):
            raise
    finally:
        LOCK.release()


def parts(values):
    """values (a list) in consecutive lists of at most SQL_VARIABLES: what one statement can bind."""
    return [values[start:start + SQL_VARIABLES] for start in range(0, len(values), SQL_VARIABLES)]


def mark_checkpoint_due(con, now_ms):
    """This transaction deletes something for good: from its commit on, the checkpoint that takes the old pages out
    of cake.db is due (empty_log, or the maintenance round's checkpoint_if_due). In the same transaction, so a process
    that dies before the checkpoint leaves it due."""
    set_setting(con, CHECKPOINT_DUE, now_ms, now_ms)


def empty_log(con):
    """Copy the write-ahead log into cake.db and empty it (wal_checkpoint TRUNCATE), after deleting with secure_delete
    on and mark_checkpoint_due: until then cake.db keeps the old pages. Once the log is emptied no checkpoint is due; a
    reader still at an older snapshot stops it (after db_timeout_s), and it stays due for the next maintenance round.
    Returns whether the log was emptied. Commit first."""
    busy, _, _ = con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if not busy:
        delete_setting(con, CHECKPOINT_DUE)
        con.commit()
    return busy == 0


def checkpoint_if_due(con):
    """The checkpoint a reader stopped, or a process that died before it, if one is due: the maintenance round runs
    it. Commit first."""
    if setting(con, CHECKPOINT_DUE) is not None:
        empty_log(con)


def mark_reclaim_due(con, now_ms):
    """Chunks were dropped: the next maintenance round gives their file space back (space.reclaim_if_due)."""
    set_setting(con, RECLAIM_DUE, now_ms, now_ms)


def setting(con, key, default=None):
    row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def set_setting(con, key, value, now_ms):
    con.execute("INSERT INTO settings(key, value, updated_ms) VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value, updated_ms=excluded.updated_ms", (key, json.dumps(value), now_ms))


def delete_setting(con, key):
    con.execute("DELETE FROM settings WHERE key=?", (key,))
