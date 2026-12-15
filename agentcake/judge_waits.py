"""When a judgement that failed for want of this computer's resources is tried again (judging.py's module docstring).

Such a judgement failed for want of memory, of open files or of a turn with a busy database (failure_wait.
this_computers), not for its data: the maintenance round lets it go once failure_wait's wait is over, a longer one each
time it fails again, and only the first of such failures in a row is logged. Its model_version ends in FOR_WANT after
judging.FAILED_HERE, so that the first round of a process lets go each one kept before it started: a restart (after
raising the limit of open files, say) forgets the waits. One that failed since keeps its own wait. A failure of its
data waits for new data or another judge.

    remember(session_id, error) -> text  after a failed judgement, in its except clause, under store.LOCK: log it,
                                         unless it is one more failure of this computer's in a row, and remember its
                                         wait if it is one; returns what follows FAILED_HERE (FOR_WANT for such a one).
                                         A failure is logged with its traceback, but a recording in a codec this
                                         Python lacks (codecs.CodecUnavailable.lacking: zstd without
                                         compression.zstd, lzma without the lzma module), which AgentCake expects and
                                         can explain, in one line that names the session and the reason
    succeeded(session_id)                after a judgement that went well: nothing is left to let go
    let_go(judge_again, failed)          the round, before it judges: let any judge try again each session whose wait
                                         is over, and in a process's first round each one marked FOR_WANT that has no
                                         wait here (judge_again: judging's _judge_again; failed: judging.FAILED)
"""
import json
import sys
import traceback

from agentcake import codecs, failure_wait, store, wording

FOR_WANT = "~"
# session id -> [when the round lets its failed judgement go (None: let go), the wait before it]
WAITS = {}
STARTED = []  # [True] once this process's first round let go what failed for want of resources before it


def remember(session_id, error):
    before, mine = WAITS.pop(session_id, None), failure_wait.this_computers(error)
    if isinstance(error, codecs.CodecUnavailable) and error.lacking:  # expected, its message says why: no traceback
        print(wording.text("judge_cannot_read", session=session_id, reason=wording.one_line(error)), file=sys.stderr,
              flush=True)
    elif not (mine and before):
        traceback.print_exc()
    if mine:
        wait = failure_wait.after(before[1] if before else None)
        WAITS[session_id] = [failure_wait.clock() + wait, wait]
    return FOR_WANT if mine else ""


def succeeded(session_id):
    WAITS.pop(session_id, None)


def let_go(judge_again, failed):
    """Each session whose wait is over alone, as judging.judge_again() would let it go. One judged or failed again
    meanwhile is left to that judgement; one deleted, judged elsewhere or with a chunk this Python cannot read is
    forgotten. WAITS gains and loses entries under store.LOCK only, as judgements do; an entry is marked let go once the
    transaction that let it go committed (a judgement in between replaced or removed it: the mark changes nothing)."""
    now = failure_wait.clock()
    if STARTED and not any(at is None or now >= at for at, _ in list(WAITS.values())):
        return

    def work(con):
        if not STARTED:  # marked before this process started: no wait of its own here
            judge_again(con, f"substr(model_version, -1) = '{FOR_WANT}' AND id NOT IN "
                             "(SELECT value FROM json_each(?))", (json.dumps(list(WAITS)),))
        cleared = []
        for session_id, waiting in list(WAITS.items()):
            if waiting[0] is None:  # let go: forgotten once no judge is to try it any more
                if not con.execute("SELECT 1 FROM sessions WHERE id = ? AND model_version = ? || end_ms || ':'",
                                   (session_id, failed)).fetchone():
                    WAITS.pop(session_id, None)
            elif now >= waiting[0]:  # not a later wait a judgement that failed again meanwhile set
                if judge_again(con, "id = ?", (session_id,)):
                    cleared.append(waiting)
                else:
                    WAITS.pop(session_id, None)
        return cleared
    for waiting in store.locked(work):
        waiting[0] = None
    STARTED[:] = [True]
