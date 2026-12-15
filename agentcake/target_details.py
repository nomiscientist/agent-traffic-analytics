"""The request target taken out of the Web Bot Auth check details an AgentCake before 0.6.7 kept: once, in the
maintenance round.

Up to 0.6.6, httpsig.py's error for a request target it could not read (an unclosed IPv6 bracket, which anyone can send
and nginx logs with a 400) or that had no path (neither a path nor an absolute address) quoted the whole target, its
query too: "the request target '<target>' cannot be read", or "... has no path", the target as Python's repr writes it.
webbotauth.py keeps that error as the check's "unrebuildable" detail, log_match.py kept the check in an imported log
line's requests row (facts "wba", or "wba_elsewhere"), and a verdict whose reasons name the check (a reading that counts
a line kept apart: verdict_readings.py) quotes it in a fact and a sentence of its own, in the session's reasons, layers
or verdict_detail, a label's evidence or a segment's reasons. Since 0.6.7 the error names no target. step() rewrites
each detail kept before to the words of now ("the request target cannot be read", "... has no path") in the requests
rows there were when it began (a later row is this version's), and each quote of it, its text as JSON writes it, in the
verdict of the row's session (a quote of an old detail of a later batch's row is left whole until that batch, with what
it holds: a detail whose target quotes another goes whole, whichever batch each row is in), whether or not that session
can be judged again (one whose replay was freed keeps its verdict). A detail only says why its check could not be made,
so the verdict then reads as a judgement of the rewritten rows would: nothing is judged again.

It looks at target_details_batch_rows rowids at a time (data/storage.json), each batch a transaction taken in turn
(store.in_turn: uploads and pages go first), and starts no batch once target_details_round_ms of a round have passed:
maintenance.py runs it before judging.tick. In a batch, each verdict row of a session whose rows it rewrote is read
once, each of its texts in one pass, and written only when a quote in it changed. Each batch writes with secure_delete
on (a replaced cell is zeroed, not only unlinked), and the last one, when any detail was rewritten, marks the checkpoint
due in its transaction and empties the write-ahead log into cake.db without waiting for a reader (store.empty_log, no
busy timeout; a reader still in the log, or the process dying first, leaves it to the next maintenance round's
store.checkpoint_if_due): neither file then keeps the old words it replaced. secure_delete does not reach a copy another
write left in unused page space before the cleanup came to its row: a page split, or an old detail or a quote of one
that another write replaced (a session judged again, a log line that took a better copy: log_match.py), by an AgentCake
before 0.6.7 or in the rounds the cleanup spans. Only rewriting the file reaches those (VACUUM, as delete.py does), in a
time that grows with the database, so the cleanup does not; nor does it touch a backup (backups/). It can stop anywhere
and go on in a later round or after a restart: the settings table keeps how far it got (key "target_details": until, the
last rowid there was when it began; after, the rowid up to which it has looked; began_ms; ended_ms; details, how many it
rewrote). A detail in the words of now is left as it is, so running it again changes nothing, and once it has ended a
round only reads that it has. Rows an AgentCake before 0.6.7 adds after that (run on the same database again) keep its
words.

    step(now_ms, deadline=None) -> state      one round's part: until it has ended, at least one batch, then more
                                              until deadline (a time.monotonic() value; None: to the end)
"""
import json
import re
import time
from collections import defaultdict

from agentcake import store
from agentcake.evidence import WEB_BOT_AUTH, WEB_BOT_AUTH_ELSEWHERE
from agentcake.storage_config import SETTINGS

KEY = "target_details"
CODE = "unrebuildable"  # webbotauth.py's code for a check whose signature base could not be rebuilt
OLD = re.compile(r"the request target (['\"]).*\1 (?P<end>cannot be read|has no path)", re.DOTALL)  # 0.6.6's
NEW = "the request target {}"  # httpsig.py's words since 0.6.7
PREFIX = "the request target "  # how an old detail starts, in JSON too: where a quote of one may start
QUOTES = ("'", '\\"')  # how an old detail's target opens after it, in JSON: as Python's repr quotes it
# (table, its key with the session's column first, the columns a verdict quotes in)
VERDICT = (("sessions", ("id",), ("reasons", "layers", "verdict_detail")),
           ("labels", ("session_id", "name", "layer"), ("evidence",)),
           ("segments", ("session_id", "t_start"), ("reasons",)))


def step(now_ms, deadline=None):
    """One round's part (see the module docstring); returns the state the settings table keeps."""
    state = store.locked(lambda con: store.setting(con, KEY)) or {}
    while state.get("ended_ms") is None:
        state = store.in_turn(lambda con: _batch(con, now_ms))
        if deadline is not None and time.monotonic() >= deadline:
            break
    return state


def _batch(con, now_ms):
    """Rewrite the details in the next target_details_batch_rows rowids and the quotes of them; returns the state."""
    con.execute("PRAGMA secure_delete=ON")  # on this batch's own connection (store.in_turn): no other write slows down
    state = store.setting(con, KEY) or {}
    if state.get("ended_ms") is not None:  # another thread's step ended it meanwhile
        return state
    if "until" not in state:
        until = con.execute("SELECT COALESCE(MAX(rowid), 0) FROM requests").fetchone()[0]
        state = {"until": until, "after": 0, "began_ms": now_ms, "ended_ms": None, "details": 0}
    upto = min(state["after"] + SETTINGS["target_details_batch_rows"], state["until"])
    quoted = defaultdict(set)  # session: (old, new) of each detail its rows had
    for rowid, session_id, text in con.execute("SELECT rowid, session_id, facts FROM requests WHERE rowid > ? AND "
                                               "rowid <= ? AND instr(facts, ?) > 0",
                                               (state["after"], upto, CODE)).fetchall():
        facts = _read(text)
        found = _rewrite(facts)
        if found:
            con.execute("UPDATE requests SET facts=? WHERE rowid=?", (json.dumps(facts), rowid))
            quoted[session_id].update(found)
            state["details"] += len(found)
    for session_id, pairs in quoted.items():
        _unquote(con, session_id, pairs)
    state["after"] = upto
    ended = upto >= state["until"]
    if ended:
        state["ended_ms"] = now_ms
        if state["details"]:
            store.mark_checkpoint_due(con, now_ms)  # in this transaction: a process that dies first leaves it due
    store.set_setting(con, KEY, state, now_ms)
    if ended and state["details"]:
        con.commit()
        con.execute("PRAGMA busy_timeout = 0")  # this batch's own connection: under LOCK, no reader is waited for
        store.empty_log(con)  # a reader still in the log, or the process dying first: the next round empties it
    return state


def _read(text):
    """A row's facts, or {} when they are no JSON object (nothing to rewrite there)."""
    try:
        facts = json.loads(text)
    except ValueError:
        return {}
    return facts if isinstance(facts, dict) else {}


def _old(check):
    """(old, new) when the check is an unrebuildable one whose detail quotes its target: that detail, and the words of
    now for it; else None."""
    if not isinstance(check, dict) or check.get("code") != CODE or not isinstance(check.get("facts"), dict):
        return None
    old = check["facts"].get("detail")
    found = OLD.fullmatch(old) if isinstance(old, str) else None
    return None if found is None else (old, NEW.format(found.group("end")))


def _rewrite(facts):
    """The (old, new) of each check of a row's facts whose detail quotes its target, that detail rewritten in it."""
    found = []
    for name in (WEB_BOT_AUTH, WEB_BOT_AUTH_ELSEWHERE):
        pair = _old(facts.get(name))
        if pair:
            facts[name]["facts"]["detail"] = pair[1]
            found.append(pair)
    return found


def _unquote(con, session_id, pairs):
    """Each old detail of this batch's rows (pairs) as the session's verdict quotes it, written in JSON (as judging.py
    writes it, or with its characters as they are), rewritten to the new one (_unquoted). Each verdict row of the
    session is read once, and written only when it changed."""
    forms = {json.dumps(old, ensure_ascii=escaped)[1:-1]: json.dumps(new, ensure_ascii=escaped)[1:-1]
             for old, new in pairs for escaped in (True, False)}
    for table, keys, columns in VERDICT:
        for row in con.execute(f"SELECT {', '.join(keys + columns)} FROM {table} WHERE {keys[0]} = ?",
                               (session_id,)).fetchall():
            changed = {}
            for column, text in zip(columns, row[len(keys):]):
                rewritten = _unquoted(text, forms) if isinstance(text, str) else text
                if rewritten != text:
                    changed[column] = rewritten
            if changed:
                sets = ", ".join(f"{column} = ?" for column in changed)
                where = " AND ".join(f"{key} = ?" for key in keys)
                con.execute(f"UPDATE {table} SET {sets} WHERE {where}", (*changed.values(), *row[:len(keys)]))


def _unquoted(text, forms):
    """The text with each quote of this batch's old details in it rewritten, in one pass, left to right from each
    place where one may start: the form that starts there (forms: old to new; at most one can, as no old detail is the
    start of another) is rewritten, with any quote it holds; the quote of another old detail (a later batch's) is left
    whole to the end of its JSON string, with any quote it holds, until its own batch rewrites it."""
    parts, done, at = [], 0, text.find(PREFIX)
    while at >= 0:
        form = next((form for form in forms if text.startswith(form, at)), None)
        if form is not None:
            parts += [text[done:at], forms[form]]
            done = at + len(form)
            at = text.find(PREFIX, done)
        elif text.startswith(QUOTES, at + len(PREFIX)):
            at = text.find(PREFIX, _string_end(text, at))
        else:
            at = text.find(PREFIX, at + 1)
    return "".join(parts) + text[done:] if parts else text


def _string_end(text, at):
    """Where the JSON string that holds text[at] ends: its closing quote (the next one after an even number of
    backslashes), or the text's end."""
    end = text.find('"', at)
    while end >= 0:
        start = end
        while start > at and text[start - 1] == "\\":
            start -= 1
        if (end - start) % 2 == 0:  # protocol: a backslash escapes one character in JSON (RFC 8259 7)
            return end
        end = text.find('"', end + 1)
    return len(text)
