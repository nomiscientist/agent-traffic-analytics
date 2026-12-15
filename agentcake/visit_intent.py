"""A session's likely intent (intent.py), kept on its visits row and computed when it is missing or stale, never by the
judge: no verdict, name or percent depends on it.

The row keeps the intent's key (visits.intent: what the session list filters and counts by), its reasons and whether a
page type was guessed (intent_detail, JSON), and intent_basis: the rules' version (AgentCake's version, files and
data/intent.json) and the shop settings (shop_pages.parts) it was computed under, as one hash; NULL: stale. Whoever
writes, SQLite makes it stale on every write it rests on and gives the row a new revision, intent_rev (schema.sql: an
upload, events added to a tab session, a tab judged into another verdict, a tab joining, leaving or deleted, a new
merged verdict; not a verdict judged the same again, as every session is after an upgrade that changed the judge);
new settings or another version make every row stale at the next round. The session page computes a stale one before
it answers (fresh) and keeps it once its read is over (keep); each maintenance round computes the stale ones, the
newest sessions first, for data/intent.json refresh round_ms and batch at most (refresh), each once the requests
being answered have ended (visit_time.requests_first: until the round's deadline at most; one a page kept meanwhile is
not computed again), as a loop's judgements let them go first (store.in_turn), after it made those kept
under another version or other settings stale, a batch at a time (store.LOCK, which uploads wait for, is held for one
batch) and only while the settings are still the ones it began under; the session list shows what is kept, null while
it was never computed. An intent is kept only on the revision it was read at and under the settings in force, so one
found from what changed meanwhile is not. A session the lists leave out is noted with none. One a round cannot read
keeps what it had. One whose own data fails (a tab session whose verdict detail is no text) is not tried again by a
round until it changes, a page reads it, the settings change or AgentCake starts again; one this computer could not
read (no memory, too many open files, a busy database: failure_wait.this_computers) is tried again once failure_wait's
wait is over, a longer one while it keeps failing, and the log tells such a failure the first time only. A session
deleted before a round reads it takes no other's turn. A kept intent that cannot be read is found again, and the page
answers even when what it found cannot be kept.
A tab session that an upgrade from before 0.6.2 has not placed in a visit yet has no row: its page computes its intent
each time. A session's pages and actions are read as its page lists them (Pages visited and All actions over all its
tabs, each with its tab's number, one tab across its tab sessions, and its unrounded time, on the session's clock), the
way the session list's rows read them, and its length as the list gives it: a chunk file not there is left out and one
that fails its checks ends the read there (streams.readable_events), so neither stops a round.

    fresh(con, session_id, verdict, turns, parts) -> (intent, pending): the intent as the session page gives it,
        {"key", "label", "reasons": [{"text"}], "guessed"}, or the one kept (None: none) when it cannot be found;
        pending: what keep() writes, or None. parts: tabs.parts() of the session; con: inside the page's read
    keep(pending)       write what fresh() found once the page's read is over (a write waits for store.LOCK)
    refresh(deadline) -> how many it tried (computed, or failed to read): the stale ones until time.monotonic()
        passes deadline (one even then) or it tried a batch
    facts(con, parts, verdict) -> (pages, actions, length) as intent.decide() reads them; verdict: the session's,
        which its tabs' actions are told by, as the page and the list tell them (actions.told_by)
    STALE               the stale rows, newest first: (id, revision); its one parameter, how many at most
"""
import functools
import hashlib
import json
import time
import traceback
from collections import namedtuple

from agentcake import __version__, config, datafiles, failure_wait, intent, shop_pages, store, visit_time
from agentcake.api import actions, pages, rows, tabs, visits
from agentcake.units import MS_PER_S

STALE = "SELECT id, intent_rev FROM visits WHERE intent_basis IS NULL ORDER BY start_ms DESC, id DESC LIMIT ?"
OTHER_BASIS = "intent_basis < ? OR intent_basis > ?"  # another version or other settings; both parameters, the start
RESET = f"UPDATE visits SET intent_basis = NULL WHERE id IN (SELECT id FROM visits WHERE {OTHER_BASIS} LIMIT ?)"
# a session a round could not read, at its revision under the settings of start: not tried again while both stay the
# same, nor before again_at; again_at and wait (failure_wait.after()) are None for a failure of its data (_failure)
_Failed = namedtuple("_Failed", "revision start again_at wait")
_failed = {}  # visit id -> _Failed


def fresh(con, session_id, verdict, turns, parts):
    kinds, start = _settings()
    row = con.execute("SELECT intent, intent_detail, intent_basis, intent_rev FROM visits WHERE id = ?",
                      (session_id,)).fetchone()
    key, detail, basis, revision = row or (None, None, None, None)
    kept = _kept(key, detail)
    if basis == start and (kept or key is None):  # current: an intent, or none found (one not read is found again)
        return kept, None
    try:
        found = _decide(con, parts, verdict, turns, kinds)
    except Exception:  # the page still opens, with the intent the list shows
        traceback.print_exc()
        return kept, None
    _failed.pop(session_id, None)  # it reads well now: the rounds try it again
    return found, ((session_id, revision, start, found) if row else None)


def keep(pending):
    if pending and not store.loop_in_turn():  # else, as on a failure, the round keeps it (store.py)
        try:
            _keep(*pending)
        except Exception:  # the page still answers; the next page or round keeps it
            traceback.print_exc()


def refresh(deadline):
    kinds, start = _settings()
    batch = intent.load_rules()["refresh"]["batch"]
    con = visits.connect()
    try:
        _reset(con, start, batch)
        _forget(con, start)
        stale = con.execute(STALE, (batch + len(_failed),)).fetchall()
        done = 0
        for visit_id, revision in stale:
            if done >= batch or (done and time.monotonic() >= deadline):
                break
            if _held(visit_id, revision, start):
                continue
            if not visit_time.requests_first(deadline) and done:
                break
            before = _failed.pop(visit_id, None)
            try:
                read = _read(con, visit_id, kinds)
            except Exception as error:  # what it had stays; the round goes on with the others
                _failed[visit_id] = _failure(error, before, revision, start)
                done += 1
                continue
            if read:  # a session deleted, or kept by a page, meanwhile takes no turn
                done += 1
                read_at, found = read
                _keep(visit_id, read_at, start, found)
        return done
    finally:
        con.close()


def _held(visit_id, revision, start):
    """Whether a failure still holds the session back: it failed on this revision under these settings, and its own
    data failed or failure_wait's wait is not over."""
    failed = _failed.get(visit_id)
    return (failed is not None and (failed.revision, failed.start) == (revision, start)
            and (failed.again_at is None or failure_wait.clock() < failed.again_at))


def _failure(error, before, revision, start):
    """What the rounds remember of a session they could not read (_failed), in the except clause: before, what they
    remembered of it (None: nothing). A failure of this computer's waits failure_wait.after(), longer than the last one
    when it failed again on the same revision under the same settings, and only the first of them in a row is logged;
    a failure of its data is logged, whatever came before it."""
    again = before is not None and (before.revision, before.start) == (revision, start) and before.wait is not None
    mine = failure_wait.this_computers(error)
    if not (again and mine):
        traceback.print_exc()
    if not mine:
        return _Failed(revision, start, None, None)
    wait = failure_wait.after(before.wait if again else None)
    return _Failed(revision, start, failure_wait.clock() + wait, wait)


def round_s():
    """How long a maintenance round may compute intents, in seconds."""
    return intent.load_rules()["refresh"]["round_ms"] / MS_PER_S


def facts(con, parts, verdict):
    epoch, length = tabs.clock(parts)
    stored = rows.runs(con, [part.id for part in parts])
    listed, taken = [], []
    for part in parts:
        views, found = rows.tab_actions(con, part, stored, verdict)
        end = length if len(parts) == 1 else int(min(length, max(0, tabs.end_of(part) - epoch)))
        visit = pages.Visit(views, found, epoch)
        listed += [{**page, "tab": part.tab, "t": view.t - epoch} for page, view in zip(visit.listed(end), visit.pages)]
        taken += [{"at_ms": min(length, max(0, round(action.t - epoch))), "kind": action.kind, "who": action.who,
                   "path": visit.path_of(action), "tab": part.tab, "t": action.t - epoch} for action in found
                  if action.kind != actions.OPEN]
    return sorted(listed, key=lambda page: page["t"]), sorted(taken, key=lambda action: action["t"]), length


def _read(con, visit_id, kinds):
    """(its revision, its intent, or None for a session the lists leave out) as one moment had them; None: no row, or
    one kept meanwhile (a page's, keep)."""
    with visits.snapshot(con):
        row = con.execute("SELECT intent_rev, intent_basis FROM visits WHERE id = ?", (visit_id,)).fetchone()
        if row is None or row[1] is not None:
            return None
        shown = con.execute(f"SELECT {visits.VERDICT}, {visits.TURN} FROM {visits.SESSIONS} WHERE v.id = ? AND "
                            f"v.alone IS NULL AND {visits.SHOWN}", (visit_id,)).fetchone()
        parts = tabs.parts(con, [visit_id]).get(visit_id) if shown else None
        return row[0], (_decide(con, parts, *shown, kinds) if parts else None)


def _decide(con, parts, verdict, turns, kinds):
    listed, taken, length = facts(con, parts, verdict)
    return intent.decide(listed, taken, verdict, turns, kinds, length_ms=length)


def _kept(key, detail):
    """The intent a visits row keeps (intent, intent_detail), as the session page gives it; None: none, or one that
    cannot be read (it is found again)."""
    if not key:
        return None
    try:
        detail = json.loads(detail)
        return {**intent.named(key), "reasons": detail["reasons"], "guessed": detail["guessed"]}
    except (TypeError, ValueError, KeyError):
        return None


def _keep(visit_id, revision, start, found):
    """Keep an intent (None: none) on its visits row, if the row is still at the revision it was read at and the
    settings are still the ones it was found under."""
    key, detail = (found["key"], json.dumps({"reasons": found["reasons"], "guessed": found["guessed"]},
                                            separators=(",", ":"))) if found else (None, None)

    def write(con):
        if _settings()[1] == start:
            con.execute("UPDATE visits SET intent=?, intent_detail=?, intent_basis=? WHERE id=? AND intent_rev IS ?",
                        (key, detail, start, visit_id, revision))

    store.locked(write)


def _reset(con, start, batch):
    """Make the intents kept under another version or other settings stale, a batch at a time, while the settings are
    still those of start (newer ones: the next round makes them stale)."""
    def write(con):
        if _settings()[1] != start:
            return 0
        return con.execute(RESET, (start, start, batch)).rowcount

    if con.execute(f"SELECT 1 FROM visits WHERE {OTHER_BASIS} LIMIT 1", (start, start)).fetchone():
        while store.in_turn(write) == batch:  # the requests waiting for the lock first, a batch at a time (store.py)
            pass


def _forget(con, start):
    """Forget the failures that hold no session back any more: other settings, a new revision, or no stale row (a
    session page may forget one meanwhile)."""
    failed = dict(_failed)
    if not failed:
        return
    held = dict(con.execute("SELECT id, intent_rev FROM visits WHERE intent_basis IS NULL AND id IN (SELECT value FROM "
                            "json_each(?))", (json.dumps(list(failed)),)).fetchall())
    for visit_id, kept in failed.items():
        if kept.start != start or visit_id not in held or held[visit_id] != kept.revision:
            _failed.pop(visit_id, None)


def _settings():
    """(the shop settings' page kinds, _start() of them): what an intent is found and kept under now."""
    kinds = shop_pages.parts(config.load_cfg())
    return kinds, _start(kinds)


def _start(kinds):
    """The rules' version and the shop settings, as one hash: what a kept intent's basis is."""
    return hashlib.sha256(json.dumps([_version(), {step: list(found) for step, found in kinds.items()}],
                                     sort_keys=True).encode("utf-8")).hexdigest()


@functools.lru_cache(maxsize=None)
def _version():
    """The rules' version: AgentCake's version, the fingerprint of its files (visit_time.basis(): a release's
    candidates share a version, and so does a checkout being edited, while any module an intent rests on may change)
    and data/intent.json."""
    rules = __version__ + visit_time.basis() + datafiles.read(intent.RULES_FILE)
    return hashlib.sha256(rules.encode("utf-8")).hexdigest()
