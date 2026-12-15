"""When a session is judged, and what is kept of its verdict (cake 0.3.3's lazy judging folded in).

The moments are schedule.py's, on the sessions row's end_ms (newest data) and judged_ms (latest verdict):
    state(con, session_id) -> schedule.State      collect reads it before it keeps a batch
    on_data(session_id, before, now_ms, public, outranks=False)
                                                  after collect committed a batch: judge now, or (on a server, inside
                                                  public_judge_interval_ms) wait for the interval, a tick or an open;
                                                  a batch whose Web Bot Auth result outranks the session's kept ones
                                                  is judged now
    tick(now_ms)                                  the maintenance round: the final verdict of sessions gone quiet,
                                                  then, with what is left of its limit, sessions an older judge judged
    on_open(session_id, now_ms=None)              a replay or a session's page is opened: judge it when its verdict
                                                  is stale, or an older judge's
    model_version()                               the version of the judge, which each verdict keeps (see below)
    judge_here()                                  the judge and the codecs this Python reads, kept by a failed judgement
    catch_up(limit=None, now_ms=None)             the dashboard and the sessions list: stale sessions, latest first
    on_log_lines(session_ids, now_ms)             POST /edge kept web server log lines for these sessions:
                                                  judge each now (a log line moves no end_ms, so no moment above
                                                  would come back for it)
    rejudge(con, session_id, now_ms=None)         judge now, in the caller's transaction
    judge_again(con, session_id)                  a judge failed on the session, and its replay was rewritten in a
                                                  form this Python reads (recompress.py): any judge may try it again,
                                                  and the tab's later sessions, whose judge reads its signals
    judge_again_styles(con, digests)              the same for the sessions that use these stylesheets, kept again
                                                  in such a form (styles.py)
    set_aside(con, session_id)                    its judgements keep stopping serve (judge_stops.py): this judge
                                                  failed on it, as its data stands
A judgement reads the session's evidence (evidence.py), runs verdict.judge() (a listed Bot and too few actions never
reach the behaviour model) and writes the sessions row (class, Agent row, name, confidence, reasons and layers as
JSON, the rest of the verdict, cake 0.3.4's columns space.py reads, and the first and last recorded action that a
session's length is made of: activity.py; and the version of the judge), its segments (who by the verdict, who
by the behaviour model) and its labels (every name a layer found); then the verdict of the visit the session is a tab
of is merged again from its tabs' (visit_verdict.py). A session whose replay was removed to free space
keeps the verdict made from it (0.3.4).

The version of the judge is a fingerprint of its code (detect/, judging.py, evidence.py, and the modules outside detect/
whose answers decide a verdict: web_device.py, the device a User-Agent names, which tells a real phone or tablet,
address_check.py, whether the address is the visitor's, visit_batches.py, the stored uploads and page requests read back
as the judge's input, log_formats.py, which headers an imported log's format records, and digits.py, a signed request's
port: MODEL_CODE) and of every data file shipped with it (data/) but the likely intent's rules (NOT_JUDGE), as
store.SCHEMA_VERSION is of the tables: nothing to raise by hand. A session an older judge judged (cake 0.3.4's among
them, which kept no version) is judged anew when it is opened, and by the maintenance round with what is left of its
limit, latest first: after an upgrade the sessions already kept get the new rules and percents too (11/13), a few at a
time. Whatever judges several sessions judges each in a transaction of its own. The round and a log import take
store.LOCK in turn with the uploads, pages and doctor's self-check waiting for it (store.in_turn): those wait for one
judgement at most, not for the whole round (on a small server after an upgrade, an upload used to wait for seconds, past
doctor's self-check's wait). A page's catch-up judges its sessions one after another within store.serving(), and a
round or a log import under way takes no turn in between; it does not wait for their judgement at all (store.loop_in_turn:
on a small server after an upgrade the dashboard waited seconds for each): it leaves its sessions to the next page, their
next upload or the round's final verdict, and the page shows the verdicts they have, as between two judgements of a
session the public listener leaves public_judge_interval_ms apart. An opened session's page does the same (on_open).

Everything runs on this computer: no AI service, no network. A judgement that fails is rolled back and written to the
log (cake.log) with its traceback, or in one line when this Python lacks the codec of its data (judge_waits.py),
and the upload, the maintenance round or the page that asked goes on. The session
keeps its previous verdict (none at all: the pages show it as a Human on thin evidence) and its judged_ms, so the data
its verdict did not see keeps its replay from being freed for space (space.py); its model_version says which judge
failed on which data (FAILED, its end_ms then), on a Python that reads which codecs (judge_here()), and the same judge
does not try the same data again on such a Python: the maintenance round, the dashboard's catch-up and an opened page
leave it alone, so it takes no turn from the sessions that can be judged. New data (judged as any new data is),
another judge, after an upgrade, or a Python that reads more codecs (doctor says to run one) tries it again, and so
does any judge once its data is in a form this Python reads (judge_again()): an AgentCake before 0.6.5 stored it with
zstd, which a Python without compression.zstd cannot read, and the night rewrites the session's chunks, the
stylesheets they use, and those of the tab's earlier session, whose signals its judge reads, and a visit that sends a
stylesheet again keeps it in such a form. judge_again() looks among the sessions whose judgement failed alone (the index
sessions_failed): the table keeps every session by default. A judgement that failed for want of this computer's
resources (no memory, too many open files, a busy database), not for its data, is let go by the maintenance round once
failure_wait's wait is over, also after a restart (judge_waits.py: its model_version ends in FOR_WANT). A judgement
that stops serve raises no error: one cut short so several times in a row is set aside as failed (judge_stops.py).
"""
import functools
import hashlib
import json
import os

from agentcake import (activity, codecs, datafiles, evidence, judge_pause, judge_stops, judge_waits, paths, store,
                       visit_verdict)
from agentcake.config import load_cfg
from agentcake.detect import verdict, verdict_text
from agentcake.detect.schedule import Schedule, State
from agentcake.storage_config import now_ms as clock_ms
from agentcake.units import MS_PER_S, PERCENT

OLD_VERDICTS = {"not_sure": "unsure", "too_little_data": "unsure"}  # 0.3.4's verdict column knew human/agent/unsure
# what a verdict keeps beside its class; handoffs: the session page marks and tells them (api/session.py); human_run:
# the visit's merge reads it (visit_verdict.py)
DETAIL = ("judging", "display_name", "operator", "kind", "name_certainty", "name_method", "category", "form",
          "verification", "impersonating", "percent", "handoffs", "human_run")
# in the package folder; digits.py reads a signed request's port; evidence_lines.py and log_times.py are parts of
# evidence.py and log_formats.py of their own
MODEL_CODE = ("detect", "judging.py", "evidence.py", "evidence_lines.py", "web_device.py", "address_check.py",
              "visit_batches.py", "log_formats.py", "log_times.py", "digits.py")
MODEL_DATA = "data"  # the data files shipped with it: all of them (the judge reads most, and words some columns),
NOT_JUDGE = ("data/intent.json",)  # but the likely intent's rules (intent.py): no verdict depends on them
FAILED = "failed:"  # model_version after a judgement that failed: FAILED, the session's end_ms, ":", judge_here()
# the model_version of a session this judge failed on as its data stands, on a Python that reads the same codecs (the
# parameter: judge_here()): such a session is not tried again (see above)
FAILED_HERE = f"('{FAILED}' || end_ms || ':' || ?)"
FOR_WANT = judge_waits.FOR_WANT  # after FAILED_HERE: the failure was this computer's, not its data's
NOT_FAILED_HERE = f"rtrim(model_version, '{FOR_WANT}') IS NOT {FAILED_HERE}"
# the sessions whose judgement failed: the WHERE of the index sessions_failed (schema.sql) word for word, so that a
# query that repeats it reads those rows alone
FAILED_ROWS = "model_version >= 'failed:' AND model_version < 'failed;'"
OLDER = f"judged_ms > 0 AND model_version IS NOT ? AND replay_freed_ms IS NULL AND end_ms <= ? AND {NOT_FAILED_HERE}"
OLDER_JUDGE = f"SELECT id FROM sessions WHERE {OLDER} ORDER BY end_ms DESC LIMIT ?"
FINALS = ("SELECT id, end_ms, judged_ms FROM sessions WHERE (verdict_class IS NOT NULL OR judged_ms = 0) AND "
          f"judged_ms < end_ms + ? AND end_ms <= ? AND replay_freed_ms IS NULL AND {NOT_FAILED_HERE}")
STALE = f"judged_ms < end_ms AND {NOT_FAILED_HERE}"  # what a page judges first (catch_up)


def load_numbers():
    return datafiles.load("data/api.json")


def model_files(root):
    """The files a verdict is made from, as paths under root ("/" between folders), sorted: the judge's code and every
    data file shipped with it but NOT_JUDGE. Python's caches and hidden files (a Finder's .DS_Store) are not part of the
    judge."""
    found = []
    for part in MODEL_CODE + (MODEL_DATA,):
        top = os.path.join(root, part)
        if os.path.isfile(top):
            found.append(part)
        for folder, folders, files in os.walk(top):
            folders[:] = [name for name in folders if not name.startswith((".", "__"))]
            found += [os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
                      for name in files if not name.startswith(".") and not name.endswith(".pyc")]
    return sorted(name for name in found if name not in NOT_JUDGE)


def fingerprint(root):
    """sha256 of model_files(root): each file's path and length, then its bytes."""
    digest = hashlib.sha256()
    for name in model_files(root):
        with open(os.path.join(root, name), "rb") as handle:
            content = handle.read()
        digest.update(f"{name}\n{len(content)}\n".encode("utf-8"))
        digest.update(content)
    return digest.hexdigest()


@functools.lru_cache(maxsize=None)
def model_version():
    """The version of the judge each verdict keeps (sessions.model_version): the fingerprint of this package's."""
    return fingerprint(paths.PACKAGE_DIR)


def judge_here():
    """What a judgement that failed keeps after FAILED and the session's end_ms (FAILED_HERE): the judge, and the
    codecs this Python reads (codecs.readable()), so that a Python that reads more of the session's data tries it
    again (see the module docstring)."""
    return f"{model_version()} {' '.join(codecs.readable())}"


def judge_again(con, session_id):
    """Let any judge try again a session whose judgement failed (see the module docstring), and the sessions that share
    a page view with it: a tab's later session reads the earlier one's signals (visit_batches.py). In the caller's
    transaction. Its model_version keeps FAILED and the session's end_ms, so its replay is still not freed for space
    before a judge has seen it (space.py), but names no judge, so FAILED_HERE matches it for none."""
    _judge_again(con, "id = ? OR EXISTS (SELECT 1 FROM batches b WHERE b.session_id = sessions.id AND b.pv IN "
                      "(SELECT pv FROM batches WHERE session_id = ?))", (session_id, session_id))


def set_aside(con, session_id):
    """Its judgements keep stopping serve (judge_stops.py): mark the session as one this judge failed on, as its data
    stands, as a failure of its data (the module docstring), in the caller's transaction."""
    con.execute(f"UPDATE sessions SET model_version={FAILED_HERE} WHERE id=?", (judge_here(), session_id))


def judge_again_styles(con, digests):
    """judge_again() for the sessions with a chunk that uses one of these stylesheets (a hash is never inside
    another in a chunk's list: all have the same length)."""
    for digest in digests:
        _judge_again(con, "EXISTS (SELECT 1 FROM chunks c WHERE c.session_id = sessions.id AND "
                          "instr(c.styles, ?) > 0)", (digest,))


def _judge_again(con, which, args):
    """Only the sessions whose judgement failed are looked at (FAILED_ROWS, by their index), each by its own rows
    (batches and chunks are keyed by session): the night calls this for every session it converts and every stylesheet
    it rewrites, and a visit's upload for every stylesheet it keeps again, holding store.LOCK. One let go already is
    not written again, and one with a chunk in a codec this Python cannot read is left as it failed: it would only fail
    again (a visit that sends a stylesheet again, on a Python without compression.zstd)."""
    readable = codecs.readable()
    return con.execute(f"UPDATE sessions SET model_version=? || end_ms || ':' WHERE {FAILED_ROWS} "
                       f"AND model_version IS NOT ? || end_ms || ':' AND ({which}) AND NOT EXISTS (SELECT 1 FROM "
                       f"chunks u WHERE u.session_id = sessions.id AND u.codec NOT IN "
                       f"({', '.join('?' * len(readable))}))", (FAILED, FAILED, *args, *readable)).rowcount


def _let_go():
    judge_waits.let_go(_judge_again, FAILED)


def _plan(c, public, now_ms):
    """The schedule from the settings, its clock fixed at now_ms."""
    return Schedule.from_settings(c, public, clock=lambda: now_ms / MS_PER_S)


def state(con, session_id):
    row = con.execute("SELECT end_ms, judged_ms FROM sessions WHERE id=?", (session_id,)).fetchone()
    return State(row[0] or 0, row[1] or 0) if row else State(0, 0)


def on_data(session_id, before, now_ms, public, c=None, outranks=False):
    """New data of the session was committed at now_ms; before: state() read before it was kept; outranks: its Web
    Bot Auth result is better than every one the session kept before (collect.py), judged now whatever the interval.
    Returns the schedule's Decision."""
    c = c or load_cfg()
    decision, _ = _plan(c, public, now_ms).on_data(before, outranks)
    if decision.judge:
        store.locked(lambda con: _judge_logged(con, session_id, now_ms, c))
    return decision


def tick(now_ms, c=None, limit=None):
    """One maintenance round, at most limit (stale_judge_batch_sessions) judgements, latest first: once more the
    sessions quiet for judge_quiet_s whose verdict is not final; then, with what is left, the quiet sessions an older
    judge judged (cake 0.3.4's among them); each in turn (_each_in_turn). A session whose replay was freed keeps its
    verdict (rejudge) and is left out. Returns how many were judged."""
    c = c or load_cfg()
    _let_go()
    plan = _plan(c, bool(c.get("public_listen")), now_ms)
    limit = limit or c["stale_judge_batch_sessions"]

    def finals(con, only=""):
        rows = con.execute(FINALS + (" AND id = ?" if only else " ORDER BY end_ms DESC LIMIT ?"),
                           (plan.quiet_ms, now_ms - plan.quiet_ms, judge_here(), only or limit)).fetchall()
        return [session_id for session_id, end_ms, judged_ms in rows
                if plan.on_tick(State(end_ms or 0, judged_ms or 0))[0].judge]
    due = store.locked(finals)
    judged = _each_in_turn(due, now_ms, c, lambda con, session_id: finals(con, session_id))
    if len(due) >= limit:
        return judged
    older = (model_version(), now_ms - plan.quiet_ms, judge_here())

    def still_older(con, session_id):
        return con.execute(f"SELECT 1 FROM sessions WHERE id = ? AND {OLDER}", (session_id,) + older).fetchone()
    found = store.locked(lambda con: con.execute(OLDER_JUDGE, older + (limit - len(due),)).fetchall())
    return judged + _each_in_turn([session_id for (session_id,) in found], now_ms, c, still_older)


def on_open(session_id, now_ms=None, c=None):
    """A page that shows the session was opened: judge it when its verdict is stale or an older judge's (cake
    0.3.4's among them), but not while a loop has its turn: the page shows the verdict it has, as a page's catch-up
    leaves its sessions (the module docstring). Returns whether it was judged (None for no such session, False for one
    not to judge or left; left, it is not looked up)."""
    c, now_ms = c or load_cfg(), now_ms or clock_ms()

    def work(con):
        row = con.execute("SELECT end_ms, judged_ms, model_version FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row:
            return None
        end_ms, judged_ms, version = row
        if (version or "").rstrip(FOR_WANT) == f"{FAILED}{end_ms}:{judge_here()}":  # this judge failed on it, here
            return False
        older_judge = bool(judged_ms) and version != model_version()
        plan = _plan(c, bool(c.get("public_listen")), now_ms)
        if older_judge or plan.on_open(State(end_ms or 0, judged_ms or 0))[0].judge:
            return _judge_logged(con, session_id, now_ms, c) is not None
        return False
    with store.serving():  # first, as catch_up
        return False if store.loop_in_turn() else store.locked(work)


def catch_up(limit=None, now_ms=None, c=None):
    """Before the dashboard or the sessions list is drawn: judge the sessions with data newer than their verdict,
    latest first, at most limit (stale_judge_batch_sessions), each in a transaction of its own, one after another within
    store.serving() (the module docstring). They are looked up without store.LOCK (a read), so that a page waits for it
    only to judge, and none while a loop has its turn (the module docstring). Returns how many were judged."""
    c, now_ms = c or load_cfg(), now_ms or clock_ms()

    def still_stale(con, session_id):
        return con.execute(f"SELECT 1 FROM sessions WHERE id = ? AND {STALE}", (session_id, judge_here())).fetchone()
    with store.serving():  # first: a loop that has its turn after the look below waits for the page
        if store.loop_in_turn():
            return 0
        con = store.db()
        try:
            stale = con.execute(f"SELECT id FROM sessions WHERE {STALE} ORDER BY end_ms DESC LIMIT ?",
                                (judge_here(), limit or c["stale_judge_batch_sessions"])).fetchall()
        finally:
            con.close()
        return _each([session_id for (session_id,) in stale], now_ms, c, store.locked, still_stale)


def on_log_lines(session_ids, now_ms, c=None):
    """A web server's log lines were kept for these sessions (POST /edge): judge each one now, in turn
    (_each_in_turn). A log line tells of a page request in the past and moves no session's end_ms: the schedule's
    interval and its quiet and stale rules, which all wait for newer data, would leave a final verdict without it.
    Returns how many were judged."""
    return _each_in_turn(session_ids, now_ms, c or load_cfg())


def _each_in_turn(session_ids, now_ms, c, due=None):
    """Judge each session in a transaction of its own, once the threads waiting for store.LOCK have had it
    (store.in_turn: the module docstring); how many were judged (_each)."""
    return _each(session_ids, now_ms, c, store.in_turn, due)


def _each(session_ids, now_ms, c, take, due=None):
    """Judge each session in a transaction of its own, taking store.LOCK with take (store.locked or store.in_turn);
    how many were judged. due(con, session_id), under the lock, says whether it is still to judge: they were looked up
    before, and another page, the round or an upload may have judged one since (two pages drawn at once both look
    up the same stale sessions); one no longer to judge is left alone."""
    def judged(con, session_id):
        if due is not None and not due(con, session_id):
            return None
        return _judge_logged(con, session_id, now_ms, c)

    return sum(take(lambda con, session_id=session_id: judged(con, session_id)) is not None
               for session_id in session_ids)


def _judge_logged(con, session_id, now_ms, c):
    """rejudge(), rolled back and logged when it fails (see the module docstring); returns its verdict or None."""
    con.execute("SAVEPOINT judging")
    try:
        result = rejudge(con, session_id, now_ms, c)
    except Exception as error:  # a session that cannot be judged must not stop collect, a page or the round (above)
        con.execute("ROLLBACK TO judging")
        con.execute(f"UPDATE sessions SET model_version={FAILED_HERE} || ? WHERE id=?",
                    (judge_here(), judge_waits.remember(session_id, error), session_id))
        result = None
    else:
        judge_waits.succeeded(session_id)
    con.execute("RELEASE judging")
    return result


def rejudge(con, session_id, now_ms=None, c=None):
    """Judge the session now and write the verdict, in the caller's transaction; returns the verdict (None when
    the session is unknown or its replay was freed, whose verdict stands, or when a judgement of it stopped serve and
    its wait has not passed: judge_stops.held, it is left as it is, for the round to judge once it has)."""
    now_ms = now_ms or clock_ms()
    row = con.execute("SELECT replay_freed_ms FROM sessions WHERE id=?", (session_id,)).fetchone()
    if row is None:
        return None
    if row[0]:  # its replay was removed to free space: the verdict made from it stands (0.3.4)
        con.execute("UPDATE sessions SET judged_ms=MAX(judged_ms, end_ms) WHERE id=?", (session_id,))
        return None
    if judge_stops.held(session_id):  # a judgement of it stopped serve, and its wait has not passed: the round's then
        return None
    # judge_stops: what serve's next start reads of a judgement that stopped it, until its verdict is written;
    # judge_pause: a loop's judgement gives way to pages as it reads and judges, not as it writes
    with judge_stops.under(session_id):
        with judge_pause.region(store.LOCK):
            case, raw, rrweb = evidence.session_evidence(con, session_id, c, now_ms / MS_PER_S)
            result = verdict.judge(case, raw=raw, rrweb=rrweb)
            actions = activity.span(raw, rrweb, activity.page_starts(con, session_id))
        _write(con, session_id, result, now_ms, actions)
    return result


def _source(result):
    """cake 0.3.4's source column: what the pages call a named or an Agent session's agent (verdict_text.agent_label:
    the name, or what the evidence shows of one no name fits), else the verdict, as the interface words them."""
    words = verdict_text.judging()
    if result["display_name"] or result["row"]:
        return verdict_text.agent_label(result)
    verdict = load_numbers()["verdicts"].get(result["class"])  # none for a prefetch, which is no visit
    return words["verdicts"][verdict]["label"] if verdict else words["layers"]["exclusion"]


def _write(con, session_id, result, now_ms, actions):
    shares = {who: round(share * PERCENT) for who, share in result["shares"].items()}
    old_segments = [{"t0": s["start"], "t1": s["end"], "who": s["who"], "n": s["n"], "p": s["p"]}
                    for s in result["segments"]]
    con.execute("UPDATE sessions SET verdict_class=?, agent_row=?, agent_name=?, confidence=?, reasons=?, layers=?, "
                "verdict_detail=?, verdict=?, human_pct=?, agent_pct=?, unsure_pct=?, source=?, group_id=?, segs=?, "
                "judged_ms=?, first_action_ms=?, last_action_ms=?, model_version=? WHERE id=?",
                (result["class"], result["row"], result["name"], result["confidence"], json.dumps(result["reasons"]),
                 json.dumps(result["layers"]), json.dumps({key: result[key] for key in DETAIL}),
                 OLD_VERDICTS.get(result["class"], result["class"]), shares["human"], shares["agent"],
                 shares["unsure"], _source(result), result["judging"], json.dumps(old_segments), now_ms, *actions,
                 model_version(), session_id))
    con.execute("DELETE FROM segments WHERE session_id=?", (session_id,))
    con.executemany("INSERT OR REPLACE INTO segments(session_id, t_start, t_end, actor, share, n_actions, model) "
                    "VALUES(?,?,?,?,?,?,?)", [(session_id, s["start"], s["end"], s["who"], s["p"], s["n"],
                                               s["model_who"]) for s in result["segments"]])
    con.execute("DELETE FROM labels WHERE session_id=?", (session_id,))
    con.executemany("INSERT OR IGNORE INTO labels(session_id, name, layer, method, certainty, evidence, judged_ms) "
                    "VALUES(?,?,?,?,?,?,?)", [(session_id, row["name"], row["layer"], row["method"], row["certainty"],
                                               json.dumps(row["evidence"]), now_ms) for row in result["candidates"]])
    visit_verdict.remerge_tab(con, session_id)
