"""A judgement that fails (agentcake/judging.py): rolled back and written to the log, and not tried again by the same
judge on the same data.

    python3 -I -m unittest discover -s tests -p test_judging_failures.py -v      (from the AgentCake folder)

The session keeps the verdict it had (none at all: the pages show it as a Human on thin evidence) and the data its
verdict did not see, so its replay is never freed for space (space.py). The maintenance round, the dashboard's
catch-up and an opened page leave it alone until new data comes, another judge is installed or a Python that reads
more codecs runs it, so it takes no turn from the sessions that can be judged: not the round's limit, not the sessions
an older judge judged after an upgrade. One that failed for want of this computer's resources (too many open files, no
memory) is let go by the round once failure_wait's wait is over, longer each time it fails again, its first failure
alone logged; one whose data failed waits for new data however long (failure_wait.clock, moved by hand).
"""
import contextlib
import errno
import http.client
import io
import json
import os
import sqlite3
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import cake_home  # noqa: E402
from agentcake import (codecs, collect, config, datafiles, evidence, failure_wait, judge_waits, judging,  # noqa: E402
                       space, store, wording)
from zstd_frames import without_zstd  # noqa: E402
from agentcake.responses import Request  # noqa: E402

KEY = "ck_judging_failures"
T0 = 1_794_500_000_000
S = 1000
GOOD, BAD, OTHER = "a" * 32, "b" * 32, "c" * 32
CHROME = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/157.0.0.0 "
          "Safari/537.36")
WAIT = datafiles.load("data/files.json")["failure_wait"]


def batch(sid, seq, t):
    """Three clicks after short pointer paths, on one page view."""
    raw = []
    for i in range(3):
        at = t + i * S
        raw += [{"t": at - 300 + k * 50, "ty": "mousemove", "cx": 100 + 7 * k, "cy": 200 + 3 * k, "tr": 1}
                for k in range(5)]
        raw.append({"t": at, "ty": "click", "cx": 135, "cy": 215, "tr": 1})
    page = [{"t": t, "ty": "page", "n": 1, "nav": "navigate"}] if seq == 0 else []
    return {"v": 1, "k": KEY, "s": sid, "pv": sid[:8] + "0" * 24, "seq": seq, "t": t, "u": "https://shop.example/",
            "why": "timer", "ua": CHROME, "wd": False, "e": [], "r": raw, "x": page}


class JudgementCase(unittest.TestCase):
    """A CAKE_HOME of its own, whose judge fails on the sessions in self.failing with self.error."""

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        os.environ.pop("CAKE_PORT", None)
        config.save_user(site_key=KEY, disk_min_free_mb=0, stale_judge_batch_sessions=1)
        self.con = store.db()
        self.addCleanup(self.con.close)
        self.tried = []
        real = evidence.session_evidence

        self.failing, self.error = {BAD}, ValueError("a record this judge cannot read")

        def read(con, session_id, c=None, now_s=None):
            self.tried.append(session_id)
            if session_id in self.failing:
                raise self.error
            return real(con, session_id, c, now_s)
        patcher = mock.patch.object(judging.evidence, "session_evidence", side_effect=read)
        patcher.start()
        self.addCleanup(patcher.stop)
        logged = mock.patch.object(judge_waits.traceback, "print_exc")
        self.logged = logged.start()
        self.addCleanup(logged.stop)
        self.now = 1000.0  # failure_wait.clock's seconds
        clock = mock.patch.object(failure_wait, "clock", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.addCleanup(judge_waits.WAITS.clear)
        started = mock.patch.object(judge_waits, "STARTED", [True])  # this process's first round let go what it could
        started.start()
        self.addCleanup(started.stop)

    def post(self, sid, seq, t, replay=False):
        body = batch(sid, seq, t)
        if replay:  # an rrweb event: a replay space.py may free
            body["e"] = [{"type": 3, "timestamp": t + 1, "data": {"source": 1, "positions": []}}]
        with mock.patch.object(collect, "clock_ms", return_value=t):
            answer = collect.from_local(Request("/collect", {}, http.client.HTTPMessage(), json.dumps(body).encode()))
        self.assertEqual(answer.status, 204)

    def row(self, sid, *columns):
        return self.con.execute(f"SELECT {', '.join(columns)} FROM sessions WHERE id=?", (sid,)).fetchone()


class FailedJudgement(JudgementCase):
    def test_the_round_leaves_a_session_that_cannot_be_judged_alone_until_new_data_comes(self):
        quiet_ms = config.load_cfg()["judge_quiet_s"] * S
        self.post(BAD, 0, T0)
        self.assertEqual((self.tried, self.logged.call_count), ([BAD], 1), "judged on its data, failed, logged")
        self.assertEqual(self.row(BAD, "verdict_class", "judged_ms"), (None, 0), "no verdict; its data not seen")
        for n in range(3):
            judging.tick(T0 + quiet_ms + n * S)
            judging.catch_up(now_ms=T0 + quiet_ms + n * S)
            judging.on_open(BAD, T0 + quiet_ms + n * S)
        self.assertEqual((self.tried, self.logged.call_count), ([BAD], 1), "the same judge on the same data: not again")
        later = T0 + 300 * S
        self.post(BAD, 1, later)
        self.assertEqual((self.tried, self.logged.call_count), ([BAD, BAD], 2), "new data: tried again")

    def test_a_session_whose_recording_this_python_cannot_read_is_logged_in_one_line(self):
        """A failure AgentCake expects and can explain (codecs.CodecUnavailable: a recording compressed with zstd, on
        a Python before 3.14): one line that names the session and the reason, and no traceback. Any other failure
        keeps its traceback (above)."""
        with without_zstd(), self.assertRaises(codecs.CodecUnavailable) as raised:
            next(codecs.iter_decompress("zstd", b"", 1))  # what reading a chunk stored with zstd raises
        self.error = raised.exception
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.post(BAD, 0, T0)
        self.assertEqual((self.tried, self.logged.call_count), ([BAD], 0), "judged on its data, failed, no traceback")
        self.assertEqual(log.getvalue(), wording.text("judge_cannot_read", session=BAD, reason=str(self.error)) + "\n")
        self.assertIn(f"session {BAD} ", log.getvalue())
        self.assertIn("compression.zstd (3.14 or newer)", log.getvalue())
        self.assertEqual(self.row(BAD, "verdict_class", "judged_ms"), (None, 0), "no verdict; its data not seen")
        # what the line says of trying again holds: a failure of its data, not of this computer's resources (FOR_WANT)
        version, end_ms = self.row(BAD, "model_version", "end_ms")
        self.assertEqual(version, f"{judging.FAILED}{end_ms}:{judging.judge_here()}")
        self.assertNotIn(BAD, judge_waits.WAITS)

    def test_a_codec_agentcake_does_not_know_keeps_its_traceback(self):
        """Data that names a codec AgentCake does not know (a newer AgentCake's, a damaged row) is not this Python's
        lack: no Python reads it, so it is logged as any unexpected failure, with its traceback."""
        with self.assertRaises(codecs.CodecUnavailable) as raised:
            next(codecs.iter_decompress("a-codec-of-the-future", b"", 1))
        self.error = raised.exception
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.post(BAD, 0, T0)
        self.assertEqual((self.tried, self.logged.call_count), ([BAD], 1), "judged on its data, failed, its traceback")
        self.assertEqual(log.getvalue(), "")

    def test_it_takes_no_turn_from_the_sessions_an_older_judge_judged(self):
        quiet_ms = config.load_cfg()["judge_quiet_s"] * S
        self.post(GOOD, 0, T0)
        self.post(BAD, 0, T0 + S)  # the newest: the round, latest first, comes to it first
        judging.tick(T0 + S + quiet_ms)
        self.con.execute("UPDATE sessions SET model_version='an older judge'")  # an upgrade
        self.con.commit()
        for n in range(1, 4):  # one judgement a round (stale_judge_batch_sessions 1)
            judging.tick(T0 + S + quiet_ms + n * S)
        self.assertEqual(self.row(GOOD, "model_version"), (judging.model_version(),), "GOOD was reached")
        self.assertEqual(self.tried.count(BAD), 2, "BAD: once on its data, once by the new judge")

    def test_a_python_that_reads_more_codecs_tries_it_again(self):
        """The judge failed on a Python that could not read some of its records (lzma on one built without it; zstd an
        AgentCake before 0.6.5 wrote, before Python 3.14), whose doctor says to run another: there the same judge tries
        it again, once."""
        quiet_ms = config.load_cfg()["judge_quiet_s"] * S
        with mock.patch("agentcake.codecs.readable", return_value=("zlib",)):
            self.post(BAD, 0, T0)
        self.assertEqual(self.tried, [BAD])
        self.failing = set()  # this Python reads them
        for n in range(2):
            judging.tick(T0 + quiet_ms + n * S)
        self.assertEqual(self.tried, [BAD, BAD])
        self.assertIsNotNone(self.row(BAD, "verdict_class")[0])


    def test_a_judgement_that_failed_on_imported_log_lines_keeps_the_replay(self):
        """Log lines bring a session no new end (end_ms), so its judged_ms still reaches it when judging them fails:
        the verdict is older than its data all the same, and space.py frees no replay a later judge would need."""
        quiet_ms = config.load_cfg()["judge_quiet_s"] * S
        self.post(GOOD, 0, T0, replay=True)
        judging.tick(T0 + quiet_ms)
        later = T0 + config.load_cfg()["auto_free_quiet_ms"] + quiet_ms  # quiet long enough to be freed
        self.assertIn(GOOD, space._freeable(self.con, config.load_cfg(), later, 10), "a final verdict: freeable")
        self.failing.add(GOOD)
        judging.on_log_lines([GOOD], T0 + 2 * quiet_ms)
        self.assertEqual(self.logged.call_count, 1)
        self.assertNotIn(GOOD, space._freeable(self.con, config.load_cfg(), later, 10))

    def test_a_freed_session_that_got_another_upload_takes_no_turn_in_the_round(self):
        """Its verdict stands (rejudge), so the round of final verdicts leaves it out, as it says: else, the newest,
        it took the round's one turn (stale_judge_batch_sessions 1) every time and an older session waited."""
        quiet_ms = config.load_cfg()["judge_quiet_s"] * S
        self.post(GOOD, 0, T0)
        self.post(OTHER, 0, T0 + S)
        judging.tick(T0 + S + quiet_ms)
        judging.tick(T0 + S + quiet_ms + 1)
        self.con.execute("UPDATE sessions SET replay_freed_ms=? WHERE id=?", (T0 + S + quiet_ms, OTHER))
        self.con.commit()
        self.post(GOOD, 1, T0 + 100 * S)
        self.post(OTHER, 1, T0 + 101 * S)
        self.tried.clear()
        for n in range(3):
            judging.tick(T0 + 101 * S + quiet_ms + n * S)
        self.assertEqual(self.tried, [GOOD], "GOOD's final verdict, once; OTHER's freed replay is not read")


class ForWantOfThisComputersResources(JudgementCase):
    """The data is not at fault: the round lets it go once its wait is over."""

    def setUp(self):
        super().setUp()
        self.quiet_ms = config.load_cfg()["judge_quiet_s"] * S

    def round(self):
        judging.tick(T0 + self.quiet_ms)

    def test_it_is_tried_again_once_the_wait_is_over(self):
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.post(BAD, 0, T0)
        self.assertEqual((self.tried, self.logged.call_count), ([BAD], 1))
        self.failing = set()  # this computer has its resources back
        self.now += WAIT["first_s"] - 1
        self.round()
        self.assertEqual(self.tried, [BAD], "not before the wait is over")
        self.now += 1
        self.round()
        self.assertEqual(self.tried, [BAD, BAD], "tried again once it is over")
        self.assertEqual(self.row(BAD, "model_version"), (judging.model_version(),))
        self.assertIsNotNone(self.row(BAD, "verdict_class")[0])
        self.assertEqual(judge_waits.WAITS, {}, "nothing left to let go")

    def test_while_it_keeps_failing_each_wait_is_longer_and_the_log_tells_it_once(self):
        self.error = MemoryError()
        self.post(BAD, 0, T0)
        wait = None
        for _ in range(9):
            wait = failure_wait.after(wait)
            count = len(self.tried)
            self.now += wait - 1
            self.round()
            self.assertEqual(len(self.tried), count, f"not before {wait} s")
            self.now += 1
            self.round()
            self.assertEqual(len(self.tried), count + 1, f"again after {wait} s")
        self.assertEqual(wait, WAIT["most_s"])
        self.assertEqual(self.logged.call_count, 1, "a failure that repeats is logged once")

    def test_one_judged_while_the_round_waits_for_the_lock_is_left_alone(self):
        """An upload of the session may judge it between the round's look at the waits and its turn with the lock."""
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.post(BAD, 0, T0)
        self.now += WAIT["first_s"]
        locked = store.locked

        def judged_first(work):
            judge_waits.WAITS.pop(BAD, None)  # what a judgement that went well does, under the lock
            return locked(work)

        with mock.patch.object(judging.store, "locked", side_effect=judged_first):
            judging._let_go()
        self.assertEqual(judge_waits.WAITS, {})
        self.assertEqual(self.row(BAD, "model_version")[0][:len(judging.FAILED)], judging.FAILED, "not let go again")

    def test_one_deleted_before_its_wait_is_over_is_forgotten(self):
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.post(BAD, 0, T0)
        self.con.execute("DELETE FROM sessions WHERE id=?", (BAD,))
        self.con.commit()
        self.now += WAIT["first_s"]
        self.round()
        self.assertEqual(judge_waits.WAITS, {})

    def test_one_whose_data_fails_waits_for_new_data_however_long(self):
        self.post(BAD, 0, T0)
        self.now += WAIT["most_s"] * 12
        for n in range(3):
            judging.tick(T0 + self.quiet_ms + n * S)
        self.assertEqual(self.tried, [BAD], "the same data fails the same way")
        self.assertEqual(judge_waits.WAITS, {})

    def test_a_let_go_that_was_rolled_back_is_tried_again(self):
        """The round lets go of two sessions in one transaction; the second fails (a busy database), so the first is
        let go only when a later round's transaction commits."""
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.failing = {BAD, OTHER}
        self.post(BAD, 0, T0)
        self.post(OTHER, 0, T0)
        self.now += WAIT["first_s"]
        real, calls = judging._judge_again, []

        def busy_at_the_second(con, which, args):
            calls.append(args)
            if len(calls) == 2:
                raise sqlite3.OperationalError("database is locked")
            return real(con, which, args)

        with mock.patch.object(judging, "_judge_again", side_effect=busy_at_the_second), \
                self.assertRaises(sqlite3.OperationalError):
            judging._let_go()
        self.assertTrue(all(self.marked(sid) for sid in (BAD, OTHER)), "rolled back: both as they failed")
        judging._let_go()
        self.assertEqual([self.marked(sid) for sid in (BAD, OTHER)], [False, False], "both let go now")

    def marked(self, sid):
        """Whether the session's model_version still says this judge failed on its data here."""
        version, end_ms = self.row(sid, "model_version", "end_ms")
        return version.rstrip(judging.FOR_WANT) == f"{judging.FAILED}{end_ms}:{judging.judge_here()}"

    def test_a_failure_while_the_round_waits_for_the_lock_keeps_its_own_wait(self):
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.post(BAD, 0, T0)
        self.now += WAIT["first_s"]
        locked = store.locked

        own = [self.now + WAIT["first_s"] * WAIT["factor"], WAIT["first_s"] * WAIT["factor"]]

        def failed_again_first(work):  # what _remember does when an upload's judgement fails again meanwhile
            judge_waits.WAITS[BAD] = list(own)
            return locked(work)

        with mock.patch.object(judging.store, "locked", side_effect=failed_again_first):
            judging._let_go()
        self.assertTrue(self.marked(BAD), "not let go before its new wait is over")
        self.assertEqual(judge_waits.WAITS[BAD], own, "the later failure's own wait, unchanged")

    def test_one_deleted_after_it_was_let_go_is_forgotten(self):
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.post(BAD, 0, T0)
        self.now += WAIT["first_s"]
        judging._let_go()
        self.assertIsNone(judge_waits.WAITS[BAD][0], "let go, not judged yet")
        self.con.execute("DELETE FROM sessions WHERE id=?", (BAD,))
        self.con.commit()
        judging._let_go()
        self.assertEqual(judge_waits.WAITS, {})


class AfterARestart(JudgementCase):
    """A restart forgets the waits (judge_waits.WAITS): the first round lets go each session that failed for want of
    this computer's resources before the process started, and leaves those whose data failed as they are."""

    def test_the_first_round_lets_go_of_failures_of_this_computers(self):
        self.failing = {BAD, OTHER}
        self.post(OTHER, 0, T0)  # its data fails
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.post(BAD, 0, T0)
        judge_waits.WAITS.clear()
        self.failing = set()
        with mock.patch.object(judge_waits, "STARTED", []):  # a process that has not had its first round yet
            judging.tick(T0 + config.load_cfg()["judge_quiet_s"] * S)
            started = list(judge_waits.STARTED)
        self.assertEqual(self.row(BAD, "model_version"), (judging.model_version(),), "judged")
        self.assertEqual(started, [True], "once")
        self.assertEqual(self.row(OTHER, "model_version")[0][-len(judging.judge_here()):], judging.judge_here(),
                         "a failure of its data stays")

    def test_one_that_failed_in_this_process_before_its_first_round_keeps_its_own_wait(self):
        self.error = OSError(errno.EMFILE, "Too many open files")
        self.failing = {BAD, OTHER}
        self.post(OTHER, 0, T0)
        judge_waits.WAITS.clear()  # OTHER failed before the restart; BAD fails after it, before the first round
        self.post(BAD, 0, T0)
        self.failing, own = set(), list(judge_waits.WAITS[BAD])
        self.now += WAIT["first_s"] - 1  # the first round comes later than BAD's failure
        with mock.patch.object(judge_waits, "STARTED", []):
            judging._let_go()
            self.assertEqual([self.marked(OTHER), self.marked(BAD)], [False, True], "only the one kept before")
            self.assertEqual(judge_waits.WAITS[BAD], own, "its wait from its failure, not from the round")
            self.now += 1
            judging._let_go()
        self.assertFalse(self.marked(BAD), "let go once its own wait is over")

    marked = ForWantOfThisComputersResources.marked


if __name__ == "__main__":
    unittest.main()
