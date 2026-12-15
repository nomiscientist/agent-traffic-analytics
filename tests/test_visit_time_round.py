"""agentcake/visit_time.py's round (refresh), which each maintenance round runs: it works out the stale times and those
kept under another basis (an older release's), the newest first, at most its batch, and one even past its deadline, one
it cannot work out too; it writes each visit once, and finds another basis by two searches of the index. One it cannot
work out waits until it changes, holds back no other basis, and is said in one line a round when a record of it cannot
be read, not with a traceback each, and none of the errors is kept past the round. Before each session it lets a request
being answered end first (request_answered.py): until its deadline at most, not within a request, without telling the
request a loop's turn waits for it, and it reads again whether a page kept that session's time meanwhile.

    python3 -I -m unittest discover -s tests -p test_visit_time_round.py -v
"""
import contextlib
import gc
import io
import re
import time
import unittest
import weakref
from unittest import mock

from request_answered import WHILE_S, kept_meanwhile, past_a_request, told, while_answered
from test_visit_time import KeptTimeCase, far
from test_web_time import OTHER_TAB, S, click
from web_uploads import T0
from agentcake import store, visit_time, web_time
from agentcake.api import visits, web_sessions

OLD_BASIS = "0" * visit_time.BASIS_CHARS  # an older release's


class Round(KeptTimeCase):
    def test_a_round_works_out_the_stale_times_newest_first_at_most_its_batch(self):
        by_age = self.later_visits()
        with mock.patch.object(visit_time, "settings", return_value={**visit_time.settings(), "batch": 2}):
            self.assertEqual(visit_time.refresh(far()), 2)
            self.assertEqual([self.kept(visit)[2] is not None for visit in by_age], [False, True, True])
            self.assertEqual(visit_time.refresh(far()), 1)
            self.assertEqual(visit_time.refresh(far()), 0, "nothing stale")
        self.assertEqual(self.kept(), (50 * S, 50 * S, visit_time.basis()))

    def test_a_round_lets_a_request_being_answered_end_before_it_works_out_a_session(self):
        """As a loop's judgements do (store.in_turn): a page asked meanwhile waits for one session's time at most."""
        self.later_visits()
        meanwhile, worked_out = while_answered(self, visit_time, lambda: visit_time.refresh(far()))
        self.assertEqual((meanwhile, worked_out), (0, 3))

    def test_a_round_waits_for_a_request_until_its_deadline_at_most(self):
        """A request that goes on past the round's deadline holds it up no longer: the round works out its first
        session then, as one past its deadline does, and leaves the others to the next round. It keeps the time in turn
        (store.in_turn), once the request has ended."""
        self.later_visits()
        refresh = (lambda: visit_time.refresh(time.monotonic() + WHILE_S))
        self.assertEqual(past_a_request(self, visit_time, refresh, reads=1), (1, 1))

    def test_a_round_run_within_a_request_waits_for_no_other_request(self):
        """As a request's in_turn does not (store.py): two requests that each waited for the other would wait for
        good."""
        self.later_visits()
        refresh = (lambda: visit_time.refresh(far()))
        self.assertEqual(past_a_request(self, visit_time, refresh, reads=3, within_a_request=True), (3, 3))

    def test_a_request_the_round_waits_for_is_told_a_loop_in_turn_may_take_the_lock_first(self):
        """The round takes the lock only in turn (store.in_turn), after its wait: a request it waits for while a
        loop's item holds the lock is told that loop may go first (store.loop_in_turn), as it is with no round."""
        self.later_visits()
        self.assertEqual(told(self, lambda: visit_time.refresh(far())), ([True], 3))

    def test_a_visit_a_page_kept_while_the_round_waited_for_it_is_not_worked_out_again(self):
        """The round reads each visit's basis again after its wait: the page it waited for may have kept that time."""
        newest = self.later_visits()[-1]

        def keep(con):  # as a page keeps it (keep), under the basis now: 1 ms, a time no visit here has
            con.execute("UPDATE visits SET active_ms = 1, total_ms = 1, time_basis = ? WHERE id = ?",
                        (visit_time.basis(), newest))

        with mock.patch.object(web_time, "session_active", wraps=web_time.session_active) as worked_out:
            self.assertEqual(kept_meanwhile(self, lambda: visit_time.refresh(far()), lambda: store.locked(keep)), 2)
        self.assertEqual((worked_out.call_count, self.kept(newest)), (2, (1, 1, visit_time.basis())))

    def test_a_round_past_its_deadline_reads_one_session_even_one_it_cannot_work_out(self):
        by_age = self.later_visits()
        self.assertEqual(visit_time.refresh(time.monotonic() - 1), 1)
        self.assertEqual([self.kept(visit)[2] is not None for visit in by_age], [False, False, True], "the newest")
        log = io.StringIO()
        with mock.patch.object(web_time, "session_active", side_effect=OSError("a record it cannot read")) as failing, \
                mock.patch.dict(visit_time._failed, clear=True), contextlib.redirect_stderr(log):
            self.assertEqual(visit_time.refresh(time.monotonic() - 1), 0)
        self.assertEqual(failing.call_count, 1, "a failure counts toward the deadline")

    def test_after_a_basis_change_a_round_writes_each_visit_once(self):
        """Times kept under another basis (an older release's) are worked out again the newest first, each written
        once: none is made stale first, which after an upgrade would write every visit twice, a batch per turn for as
        long as that takes."""
        by_age = self.later_visits()
        with mock.patch.object(visit_time, "basis", return_value=OLD_BASIS):
            self.assertEqual(visit_time.refresh(far()), 3)
        with mock.patch.object(visit_time, "settings", return_value={**visit_time.settings(), "batch": 2}):
            self.assertEqual(visit_time.refresh(far()), 2)
            self.assertEqual([self.kept(visit)[2] for visit in by_age],
                             [OLD_BASIS, visit_time.basis(), visit_time.basis()])
            self.assertEqual(visit_time.refresh(far()), 1)
        self.assertEqual(self.kept(by_age[0])[2], visit_time.basis())

    def test_times_kept_under_another_basis_are_worked_out_again(self):
        self.get()
        with mock.patch.object(visit_time, "basis", return_value="another version and codecs"):
            con = visits.connect()
            try:
                with visits.snapshot(con):
                    _, worked_out = web_sessions.load(con, visits.Scope())
            finally:
                con.close()
            self.assertEqual(worked_out[0][0], self.visit, "not read under another basis")
            self.assertEqual(visit_time.refresh(far()), 1)
            self.assertEqual(self.kept(), (50 * S, 50 * S, "another version and codecs"))

    def test_a_session_a_round_cannot_work_out_waits_until_it_changes(self):
        log = io.StringIO()
        with mock.patch.object(web_time, "session_active", side_effect=OSError("a record it cannot read")) as failing, \
                mock.patch.dict(visit_time._failed, clear=True), contextlib.redirect_stderr(log):
            self.assertEqual(visit_time.refresh(far()), 0)
            self.assertEqual(visit_time.refresh(far()), 0)
            self.assertEqual(failing.call_count, 1, "not tried again while it stays the same")
            self.tab(OTHER_TAB, T0 + 70 * S, [click(T0 + 70 * S)], seq=1, page=False)
            visit_time.refresh(far())
            self.assertEqual(failing.call_count, 2, "tried again once it changed")
        self.assertIn("a record it cannot read", log.getvalue())

    def test_sessions_a_round_cannot_work_out_hold_back_no_other_basis(self):
        """The round works out one other basis at a time. One whose sessions are all ones it cannot work out (a
        release's that could not read them either) must not be the only one it ever lists, whichever it lists first:
        those are made stale, and the next round goes on with the other basis's."""
        oldest, *others = self.later_visits()
        for visit, kept in ((oldest, OLD_BASIS), *((visit, "f" * visit_time.BASIS_CHARS) for visit in others)):
            self.con.execute("UPDATE visits SET time_basis = ? WHERE id = ?", (kept, visit))
        self.con.commit()
        real, unreadable = web_time.session_active, self.con.execute(
            "SELECT session_id FROM session_web WHERE visit_id = ?", (oldest,)).fetchone()[0]

        def reading(con, tabs, *args, **kwargs):
            if any(tab[0] == unreadable for tab in tabs):
                raise OSError("a record it cannot read")
            return real(con, tabs, *args, **kwargs)

        with mock.patch.object(web_time, "session_active", side_effect=reading), \
                mock.patch.dict(visit_time._failed, clear=True), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(sum(visit_time.refresh(far()) for _ in range(2)), 2, "in two rounds, each basis's")
        self.assertEqual([self.kept(visit)[2] for visit in (oldest, *others)],
                         [None, visit_time.basis(), visit_time.basis()])

    def test_a_round_says_in_one_line_how_many_sessions_keep_no_time_as_a_record_cannot_be_read(self):
        """A copy of the database without its replay files fails no page, and fills no cake.log either: a record that
        cannot be read is said once a round for every session, not with a traceback each; any other failure is."""
        self.later_visits()
        log = io.StringIO()
        with mock.patch.object(web_time, "session_active", side_effect=FileNotFoundError(2, "not there", "c.bin")), \
                mock.patch.dict(visit_time._failed, clear=True), contextlib.redirect_stderr(log):
            self.assertEqual(visit_time.refresh(far()), 0)
        self.assertEqual(log.getvalue().count("\n"), 1, log.getvalue())
        self.assertIn("visit_time: 3 session(s) keep no active time", log.getvalue())
        self.assertIn("c.bin", log.getvalue(), "the first one's error")

    def test_a_round_keeps_none_of_the_errors_of_the_records_it_could_not_read(self):
        """It keeps how many and the first one's words: an error holds the frames it was raised through (the bytes of
        a chunk that failed its checks with them) and the round's own, which held the error, a cycle that only a full
        collection of the oldest objects ends, rarely, while each round could add a batch of them."""
        made = []

        class Unreadable(FileNotFoundError):
            def __init__(self, *args):
                super().__init__(*args)
                made.append(weakref.ref(self))

        def unreadable(con, visit_id, now):
            raise Unreadable(2, "not there", "c.bin")

        self.later_visits()
        log = io.StringIO()
        gc.disable()  # no collection may end a cycle before the errors are looked for
        self.addCleanup(gc.enable)
        with mock.patch.object(visit_time, "_read", unreadable), mock.patch.dict(visit_time._failed, clear=True), \
                contextlib.redirect_stderr(log):
            self.assertEqual(visit_time.refresh(far()), 0)
        kept = [error for error in (ref() for ref in made) if error is not None]
        gc.enable()
        self.assertEqual((len(made), kept), (3, []), "each error gone as its turn of the round ends")
        self.assertIn("visit_time: 3 session(s) keep no active time", log.getvalue())
        self.assertIn("(the first: Unreadable: [Errno 2] not there: 'c.bin')", log.getvalue())

    def test_a_round_finds_another_basis_by_two_searches_of_the_index(self):
        """Every round asks whether a visit is kept under another basis, and in the steady state none is: two searches
        of visits_time answer that, whichever SQLite's planner, never a scan of every visit."""
        plan = [row[-1] for row in self.con.execute(f"EXPLAIN QUERY PLAN {visit_time.OTHER_BASIS}", (OLD_BASIS, 1))]
        self.assertEqual([line for line in plan if re.search(r"\bSCAN\b|TEMP B-TREE", line)], [], plan)
        self.assertEqual(sum("COVERING INDEX visits_time" in line for line in plan), 2, plan)


if __name__ == "__main__":
    unittest.main()
