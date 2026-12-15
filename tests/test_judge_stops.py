"""A judgement that keeps stopping serve is set aside (agentcake/judge_stops.py).

    python3 -I -m unittest discover -s tests -p test_judge_stops.py -v      (from the AgentCake folder)

Each judgement runs in a process of its own (judge_stops_child.py) that starts as serve does for the guard and ends as
the test asks: the memory watch's restart or a stalled listener's while it reads or writes its verdict, a kill (as the
OOM killer's), a stop of serve's own, an error, or its verdict. A judgement cut short 2 times in a row leaves its
session marked as one this judge failed on, as its data stands, logged once, and the next process judges the other
sessions; cut short once, it waits before it is tried again, and a judgement that ends in between ends the series. A
stop of serve's own cuts nothing short, nor does the watch's restart cut short a judgement begun after its decision or
one that gives way to a page, nor is either of two judgements under way at once counted, nor, off Linux, an end serve
did not record. New data within the wait is judged once it has passed; cut short once more, the session is set aside
again at once, for twice the wait, at most most_s. Another judge begins a new series, and a start with a memory limit
raised_share higher or more tries it again in a new series. /api/health counts the sessions set aside that still wait,
and those of them at the memory limit, and doctor warns of each. Only serve keeps the file, and settles before it
answers; a settle that fails leaves the last end to the next start, and a log it cannot write changes nothing; a stop's
signal handler that interrupts the guard's own thread does not wait for it, nor tears its write.
"""
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from api_client import Client, contract_problems  # noqa: E402
from judge_stops_child import DEADLINE_S, JUDGING, LIMIT_MB  # noqa: E402
from test_judging import JudgingCase, clicks, visit_batch  # noqa: E402
from agentcake import config, dashboard_server, doctor, judge_stops, judging, liveness, maintenance, paths  # noqa: E402
from agentcake import serve_stop, server, updates, warm  # noqa: E402
from agentcake.api import stop as stop_api  # noqa: E402
from agentcake.doctor_lines import WARN  # noqa: E402
from agentcake.units import BYTES_PER_MB, MS_PER_S  # noqa: E402
from agentcake.wording import text  # noqa: E402

CHILD = os.path.join(TESTS, "judge_stops_child.py")
X, Y = "0a1b2c3d4e5f60718293a4b5c6d7e8f9", "f9e8d7c6b5a4938271605f4e3d2c1b0a"
PAGE_VIEWS = {X: "1d2c3b4a5f6e7d8c9b0a1f2e3d4c5b6a", Y: "6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d"}
T0, S = 1_794_500_000_000, 1000
LIMIT = LIMIT_MB * BYTES_PER_MB
IN_A_ROW = judge_stops.SETTINGS["in_a_row"]
WAIT_MS = judge_stops.SETTINGS["wait"]["first_s"] * MS_PER_S
WAIT_MIN = judge_stops.SETTINGS["wait"]["first_s"] // 60
FACTOR = judge_stops.SETTINGS["wait"]["factor"]
RAISED = judge_stops.SETTINGS["raised_share"]
NONE_WAIT = {"set_aside": 0, "at_memory_limit": 0}


class JudgeStops(JudgingCase):
    def setUp(self):
        super().setUp()
        for n, sid in enumerate((X, Y)):
            at = T0 + n * S
            self.post(dict(visit_batch(0, at, clicks(12, at + S), sid=sid), pv=PAGE_VIEWS[sid]), at + 14 * S)
        self.now = T0 + 20 * S + config.load_cfg()["judge_quiet_s"] * S  # both quiet: the round's final verdict is due
        self.addCleanup(judge_stops.STATE.update, {"armed": False})  # an in-process settle() arms it: not for others

    def child(self, how, session_id=X, limit=LIMIT):
        """One process of serve's that judges session_id and ends as how says (judge_stops_child.py), at self.now: its
        stdout and stderr."""
        command = [sys.executable, "-I", "-X", "utf8", CHILD, how, session_id, str(self.now),
                   "none" if limit is None else str(limit)]
        if how == "kill":
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8") as proc:
                try:
                    said = proc.stdout.readline().strip()
                finally:
                    proc.kill()
                    out, err = proc.communicate(timeout=DEADLINE_S)
            self.assertEqual(said, JUDGING, err)
            return said + out, err
        done = subprocess.run(command, capture_output=True, encoding="utf-8", timeout=DEADLINE_S + 30)
        ends = liveness.settings()["exit_status"] if how in ("memory", "stalled", "write", "late", "done") else 0
        self.assertEqual(done.returncode, ends, done.stderr)
        return done.stdout, done.stderr

    def version(self, sid=X):
        return self.con.execute("SELECT model_version FROM sessions WHERE id=?", (sid,)).fetchall()[0][0]

    def set_aside(self, sid=X):
        """The model_version of a session this judge failed on, as its data stands (judging.FAILED_HERE)."""
        end_ms = self.con.execute("SELECT end_ms FROM sessions WHERE id=?", (sid,)).fetchall()[0][0]
        return f"{judging.FAILED}{end_ms}:{judging.judge_here()}"

    def new_data(self, sid=X):
        self.con.execute("UPDATE sessions SET end_ms = end_ms + ? WHERE id = ?", (S, sid))
        self.con.commit()

    def cuts(self, *hows):
        """Judgements of X cut short in a row, as hows say (child), each once the wait of the start that counted the
        last one has passed: a session cut short once waits that long before it is judged again."""
        for n, how in enumerate(hows):
            if n:
                self.child("round")  # the start that counts the last one: X waits, the others are judged
                self.now += WAIT_MS
            self.child(how)

    def file(self):
        return os.path.join(paths.home(), judge_stops.SETTINGS["file"])

    def left(self):
        with open(self.file(), encoding="utf-8") as f:
            return json.load(f)

    def leave(self, kept):
        """judging.json as a last process left it."""
        with open(self.file(), "w", encoding="utf-8") as f:
            json.dump(kept, f)

    def waiting(self):
        with mock.patch.object(judge_stops, "now_ms", return_value=self.now):
            return Client().get("/api/health").body["judging"]

    def set_aside_line(self, count=IN_A_ROW, minutes=WAIT_MIN, memory=True):
        if memory:
            return text("judge_stops_set_aside_memory", session=X, count=count, limit=LIMIT_MB, minutes=minutes)
        return text("judge_stops_set_aside", session=X, count=count, minutes=minutes)

    def test_cut_short_twice_in_a_row_it_is_set_aside_logged_once_and_the_round_judges_the_others(self):
        self.cuts("memory", "memory")
        self.assertEqual((self.version(), self.version(Y)), (judging.model_version(),) * 2, "the verdict it had stays")
        judged, said = self.child("round")
        self.assertEqual(self.version(), self.set_aside(), "a failure of its data, as it stands, not this computer's")
        self.assertEqual(said.count(self.set_aside_line()), 1, said)
        judged, said = self.child("round")
        self.assertEqual((judged.strip(), self.version()), ("0", self.set_aside()), "left alone")
        self.assertNotIn(X, said, "logged once")
        self.assertIs(judging.on_open(X, self.now), False, "a page leaves it too")
        body = Client().get("/api/health").body
        self.assertEqual((contract_problems(body, "health"), body["judging"]),
                         ([], {"set_aside": 1, "at_memory_limit": 1}))

    def test_cut_short_once_it_waits_then_is_tried_again_and_a_judgement_that_ends_ends_the_series(self):
        self.child("memory")
        self.assertEqual(self.child("round")[0].strip(), "1", "Y: X, cut short once, waits before it is judged again")
        self.assertEqual(self.left()["cut"], {X: {"n": 1, "memory": True, "until_ms": self.now + WAIT_MS}})
        self.now += WAIT_MS
        self.assertEqual(self.child("round")[0].strip(), "1", "X, once its wait has passed")
        self.assertEqual((self.version(), self.left()["cut"]), (judging.model_version(), {}), "its verdict ends it")
        self.cuts("memory", "fail")
        self.assertEqual(self.left()["cut"], {}, "an error ends it too (the session is marked failed)")
        self.cuts("memory", "judge", "memory")
        self.child("round")
        self.assertNotEqual(self.version(), self.set_aside(), "cut short once since its last verdict")

    def test_the_series_ends_only_once_the_verdict_is_written(self):
        self.cuts("write", "write")
        self.child("round")
        self.assertEqual(self.version(), self.set_aside(), "cut short as it wrote: before its verdict was kept")

    def test_a_kill_with_a_memory_limit_in_force_counts_as_the_memory_limit_and_a_stalled_listener_as_a_stop(self):
        self.cuts("kill", "stalled")
        said = self.child("round")[1]
        self.assertEqual(self.version(), self.set_aside())
        self.assertIn(self.set_aside_line(), said, "the kill: most likely the OOM killer, at the memory limit")
        self.leave(dict(self.left(), cut={}, set_aside={}))  # a series anew
        self.new_data()
        self.cuts("stalled", "stalled")
        said = self.child("round")[1]
        self.assertIn(self.set_aside_line(memory=False), said, "a listener that stopped answering: no memory limit")
        self.assertEqual(self.waiting(), {"set_aside": 1, "at_memory_limit": 0})
        for why, paused, kept in ((liveness.STALLED, True, []), (liveness.STALLED, False, [Y]),
                                  (liveness.MEMORY, True, [Y])):
            judge_stops.STATE.update(judge_stops._empty(), armed=True, judging=[Y])
            with mock.patch.object(judge_stops.judge_pause, "paused", return_value=paused):
                judge_stops.stopping(why)
            self.assertEqual(judge_stops.STATE["stopped"], {"why": why, "judging": kept},
                             "a judgement that gives way to a page did not keep the listeners from answering")

    def test_no_cut_for_a_stop_of_its_own_a_judgement_begun_or_ended_around_the_restart_two_at_once_or_off_linux(self):
        self.assertEqual(judge_stops.RESTARTS, (liveness.MEMORY, liveness.STALLED), "the watch's own names")
        for how, limit in (("stop", LIMIT), ("late", LIMIT), ("done", LIMIT), ("kill", None)):
            for _ in range(IN_A_ROW):
                self.child(how, limit=limit)
            self.assertEqual(self.left()["cut"], {}, how)
        self.assertEqual(self.child("round")[0].strip(), "1", "Y; X has its verdict (done): none was cut short")
        self.assertEqual((self.version(), self.version(Y)), (judging.model_version(),) * 2)
        both = {"judge": judging.judge_here(), "judging": [X, Y], "limit_bytes": LIMIT, "cut": {}, "set_aside": {}}
        for stopped in (None, {"why": liveness.MEMORY, "judging": [X, Y]}):
            self.leave(dict(both, stopped=stopped))
            self.child("round")
            self.assertEqual(self.left()["cut"], {}, "which of the two took the memory is not known")

    def test_new_data_within_the_wait_waits_for_it_and_is_judged_once_it_has_passed_or_cut_short_again(self):
        self.cuts("memory", "memory")
        self.child("round")
        self.assertEqual(self.left()["set_aside"][X]["until_ms"], self.now + WAIT_MS)
        aside = self.version()
        self.new_data()
        self.assertEqual(self.waiting(), {"set_aside": 1, "at_memory_limit": 1}, "it still waits")
        self.assertEqual(self.child("round")[0].strip(), "0", "within the wait: not judged")
        self.new_data()
        self.child("judge")
        self.assertEqual(self.version(), aside, "nor by a judgement of its own (an upload's, a page's): left as it was")
        self.now += WAIT_MS
        self.child("memory")
        said = self.child("round")[1]
        self.assertEqual(self.version(), self.set_aside(), "cut short once more: set aside again at once")
        self.assertEqual(self.left()["set_aside"][X]["until_ms"], self.now + FACTOR * WAIT_MS, "for twice the wait")
        self.assertIn(self.set_aside_line(IN_A_ROW + 1, FACTOR * WAIT_MIN), said)
        self.new_data()
        self.assertEqual(self.child("round")[0].strip(), "0")
        self.now += FACTOR * WAIT_MS
        self.assertEqual(self.child("round")[0].strip(), "1", "the data that came within the wait, once it has passed")
        self.assertEqual((self.version(), self.left()["cut"], self.left()["set_aside"]),
                         (judging.model_version(), {}, {}), "its verdict ends the series")

    def test_the_wait_grows_up_to_its_most(self):
        most_ms = judge_stops.SETTINGS["wait"]["most_s"] * MS_PER_S
        self.leave({"judge": judging.judge_here(), "limit_bytes": LIMIT, "judging": [], "pending": [],
                    "stopped": {"why": liveness.MEMORY, "judging": [X]},
                    "cut": {X: {"n": IN_A_ROW - 1, "memory": True, "until_ms": 0}},
                    "set_aside": {X: {"limit": LIMIT, "memory": True, "times": 9, "until_ms": 0}}})
        said = self.child("round")[1]
        self.assertEqual(self.left()["set_aside"][X], {"limit": LIMIT, "memory": True, "times": 10,
                                                       "until_ms": self.now + most_ms})
        self.assertIn(self.set_aside_line(IN_A_ROW, most_ms // MS_PER_S // 60), said)

    def test_another_judge_begins_a_new_series_and_a_raised_memory_limit_tries_it_again(self):
        self.cuts("memory", "memory")
        self.child("round")
        with mock.patch.object(judging, "judge_here", return_value="another judge"):
            self.assertEqual(self.waiting(), NONE_WAIT, "not as its data and judge stand")
            judge_stops.settle()  # as serve starts with another judge
            self.assertIs(judge_stops.held(X), False)
            self.assertEqual((self.left()["cut"], self.left()["set_aside"]), ({}, {}))
        judge_stops.STATE.update(armed=False)
        self.cuts("memory", "memory")
        self.child("round")
        self.child("round", limit=LIMIT + BYTES_PER_MB)
        self.assertEqual(self.version(), self.set_aside(), "a limit a little higher (a VM's memory that moves): none")
        self.assertEqual(self.child("round", limit=round(LIMIT * RAISED) + 1)[0].strip(), "1", "a raised one does")
        self.assertEqual((self.version(), self.waiting(), self.left()["cut"]), (judging.model_version(), NONE_WAIT, {}))

    def test_a_session_tried_again_at_a_raised_limit_begins_a_new_series(self):
        self.cuts("memory", "memory")
        self.child("round")
        self.child("round", limit=round(LIMIT * (1 + RAISED) / 2))  # raised from neither limit
        self.now += WAIT_MS
        raised = round(LIMIT * RAISED) + 1  # from the limit it was set aside under, not from the last one
        self.child("memory", limit=raised)
        self.child("round", limit=raised)
        self.assertNotEqual(self.version(), self.set_aside(), "cut short once at the raised limit: not yet")
        self.assertEqual(self.left()["cut"][X]["n"], 1)

    def test_doctor_warns_of_the_sessions_set_aside_with_what_to_do(self):
        name, times = text("doctor_classify"), IN_A_ROW
        self.assertEqual(doctor.judging_checks({"judging": {"set_aside": 3, "at_memory_limit": 2}}),
                         [(name, WARN, text("doctor_classify_memory", count=2, times=times)),
                          (name, WARN, text("doctor_classify_stopped", count=1, times=times))])
        self.assertEqual(doctor.judging_checks({"judging": {"set_aside": 2, "at_memory_limit": 0}}),
                         [(name, WARN, text("doctor_classify_stopped", count=2, times=times))])
        self.assertIn("/SERVER.md#memory", text("doctor_classify_memory", count=2, times=times))
        self.assertEqual(doctor.judging_checks({"judging": NONE_WAIT}), [])
        self.assertEqual(doctor.judging_checks({}), [], "an AgentCake before 0.6.7")

    def test_only_serve_keeps_the_file_and_serve_settles_first_and_records_its_stops(self):
        judging.on_log_lines([X], self.now)
        self.assertFalse(os.path.exists(self.file()), "a process that does not start as serve writes none")
        order = mock.Mock()
        with mock.patch.object(judge_stops, "settle", order.settle), \
                mock.patch.object(maintenance.threading, "Thread", order.Thread):
            maintenance.start()
        self.assertEqual([call[0] for call in order.mock_calls][:2], ["settle", "Thread"], "before the round begins")
        with mock.patch.object(judge_stops, "stopping") as stopping:
            serve_stop.stop_serving([])
        stopping.assert_called_once_with()

    def test_serve_settles_before_its_listeners_answer(self):
        order = mock.Mock()
        local = mock.Mock(serve_forever=order.serve_forever)
        with mock.patch.object(server, "make_listeners", return_value=(local, None)), \
                mock.patch.object(dashboard_server, "listener", return_value=None), \
                mock.patch.object(server.process_memory, "settle"), mock.patch.object(server, "stop_on_signals"), \
                mock.patch.object(stop_api, "when_asked"), mock.patch.object(maintenance, "start", order.start), \
                mock.patch.object(updates, "start"), mock.patch.object(warm, "start"), \
                mock.patch.object(liveness, "start"), contextlib.redirect_stdout(io.StringIO()):
            server._serve()
        self.assertEqual([call[0] for call in order.mock_calls if call[0] in ("start", "serve_forever")],
                         ["start", "serve_forever"], "the guard is armed before a request is answered")

    def test_a_file_it_cannot_read_is_taken_for_none_and_an_entry_of_another_kind_left_out(self):
        with open(self.file(), "w", encoding="utf-8") as f:
            f.write('{"judging": ["%s"], "cut": [' % X)
        self.assertEqual(self.child("round")[0].strip(), "2")
        self.assertEqual(self.left()["cut"], {})
        self.leave({"judge": judging.judge_here(), "judging": [X, 7], "stopped": {"why": liveness.MEMORY,
                    "judging": [X]}, "limit_bytes": LIMIT, "cut": {X: {"n": "1", "memory": True}},
                    "set_aside": {Y: {"limit": None, "memory": 1, "times": 1, "until_ms": 0}}})
        self.child("round")
        self.assertEqual((self.left()["cut"], self.left()["set_aside"]),
                         ({X: {"n": 1, "memory": True, "until_ms": self.now + WAIT_MS}}, {}))
        with open(self.file(), "w", encoding="utf-8") as f:  # nested deeper than json reads (RecursionError)
            f.write("[" * 1_000_000 + "]" * 1_000_000)
        with contextlib.redirect_stderr(io.StringIO()) as said:
            judge_stops.settle()
        self.assertEqual((judge_stops.STATE["armed"], said.getvalue()), (True, ""), "taken for none, as any other")
        self.assertEqual(self.waiting(), NONE_WAIT)

    def test_a_settle_that_fails_leaves_the_last_end_to_the_next_start_and_a_log_it_cannot_write_changes_nothing(self):
        left = {"judge": judging.judge_here(), "judging": [X], "stopped": None, "limit_bytes": LIMIT, "cut": {},
                "set_aside": {}}
        for judged in (False, True):
            self.leave(left)
            busy = sqlite3.OperationalError("database is locked")
            with mock.patch.object(judge_stops.store, "locked", side_effect=busy), \
                    mock.patch.object(judge_stops.process_memory, "limit_bytes", return_value=LIMIT), \
                    contextlib.redirect_stderr(io.StringIO()):
                judge_stops.settle()
            self.assertEqual((judge_stops.STATE["armed"], self.left()["pending"]),
                             (True, [{"limit_bytes": LIMIT, "judging": [X], "stopped": None}]),
                             "it keeps the last end for the next start, and records its own judgements meanwhile")
            if judged:
                judging.on_log_lines([X], self.now)
            judge_stops.STATE.update(armed=False)
            stale = f"{self.file()}.{os.getpid() + 1}"
            with open(stale, "w", encoding="utf-8"):
                pass
            self.child("judge", Y)
            cut = {} if judged else {X: {"n": 1, "memory": True, "until_ms": self.now + WAIT_MS}}
            self.assertEqual((os.path.exists(stale), self.left()["cut"], self.left()["pending"]), (False, cut, []),
                             "a staging file a killed process left goes; the next start counted the last end's cut, "
                             "unless a verdict of its session ended the series meanwhile")
        self.leave({"judge": judging.judge_here(), "limit_bytes": LIMIT, "judging": [], "pending": [],
                    "stopped": {"why": liveness.MEMORY, "judging": [X]},
                    "cut": {X: {"n": IN_A_ROW - 1, "memory": True, "until_ms": 0}}, "set_aside": {}})
        closed = io.StringIO()
        closed.close()
        with mock.patch.object(judge_stops.process_memory, "limit_bytes", return_value=LIMIT), \
                contextlib.redirect_stderr(closed):
            judge_stops.settle()
        self.assertEqual((judge_stops.STATE["armed"], list(self.left()["set_aside"])), (True, [X]),
                         "kept before it is logged: a log it cannot write changes nothing")

    def test_a_stops_signal_handler_on_the_thread_that_holds_the_guard_does_not_wait_for_itself(self):
        """SIGTERM's handler (stop_serving: stopping()) runs on serve's main thread, which may be within settle()'s hold
        of the guard: the guard lets its own thread in again, and a write of the file under way stays whole."""
        judge_stops.STATE.update(judge_stops._empty(), armed=True)
        with judge_stops._GUARD:
            again = judge_stops._GUARD.acquire(timeout=1)
            if again:
                judge_stops._GUARD.release()
                judge_stops.stopping()
        self.assertTrue(again, "it would wait for the lock its own thread holds")
        self.assertEqual(self.left()["stopped"], {"why": None, "judging": []})
        judge_stops.STATE.update(judge_stops._empty(), armed=True, judge=judging.judge_here())
        dump = json.dump

        def within(value, f, **kwargs):  # the handler, between two steps of the thread's own write
            judge_stops.stopping()
            dump(value, f, **kwargs)
        with mock.patch.object(json, "dump", within):
            judge_stops._save()
        self.assertEqual(judge_stops._read()["judge"], judging.judge_here(), "a whole file, not one written in itself")
        self.assertEqual(judge_stops.STATE["stopped"], {"why": None, "judging": []}, "kept for the next write")


if __name__ == "__main__":
    unittest.main()
