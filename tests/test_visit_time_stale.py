"""agentcake/visit_time.py: what makes a kept time stale besides an upload of one of the visit's tabs and a tab leaving
(test_visit_time.py), each a trigger of schema.sql that gives the visit's time a new revision: each of a tab's first
record time, last record time and hidden time rewritten alone with no upload, as web_props.fill rewrites them
(intent_tab_timed); a tab moving in from another visit, which makes both visits stale (intent_tab_moved); a new tab's
first upload into the visit (intent_tab_joined, intent_upload); a tab's row deleted (intent_tab_deleted); a write of
what makes a tab count (its class, its site, its self-check mark) or of its replay freed (intent_tab_changed).
And what does not: a tab judged again, by the same judge or by another one (after an upgrade every session is),
into a verdict of the same class, whatever else of it changed (intent_tab_judged), and a new merged verdict of the
visit (intent_visit_merged): the likely intent rests on those, the time on none of them.

    python3 -I -m unittest discover -s tests -p test_visit_time_stale.py -v
"""
import unittest
from unittest import mock

from test_visit_time import KeptTimeCase, far
from test_web_time import OTHER_TAB, S, click
from web_uploads import MINUTE_MS, T0, TAB
from agentcake import judging, visit_time, web_time

NEW_TAB = "c" * 32  # a third window of the visitor's
FREED_MS = T0 + 10 * MINUTE_MS  # when a tab's replay is freed for space


class Stale(KeptTimeCase):
    def test_each_of_a_tabs_times_written_alone_without_an_upload_makes_it_stale(self):
        """As web_props.fill rewrites them from what was kept of the tab, each in a write of its own; the next answer
        keeps the time it counts again."""
        for write in ("first_t = first_t - 20000", "last_t = last_t + 5000", "hidden_ms = hidden_ms + 1000"):
            with self.subTest(write):
                self.get()
                self.assertEqual(self.kept()[2], visit_time.basis(), "kept")
                self.con.execute(f"UPDATE session_web SET {write} WHERE session_id=?", (OTHER_TAB,))
                self.con.commit()
                self.assertIsNone(self.kept()[2], "stale")
                self.get()
                self.assertEqual(self.kept(), (*self.worked_out(), visit_time.basis()))

    def test_a_tab_moving_in_from_another_visit_makes_both_stale(self):
        """The visit it leaves and the one it joins, whose time it now adds to (the upgrade or a late upload joining
        tab sessions into visits again)."""
        _, alone, _ = self.later_visits()
        self.get()
        visit_time.refresh(far())  # one tab's time: the round keeps it
        self.assertEqual((self.kept()[2], self.kept(alone)[2]), (visit_time.basis(), visit_time.basis()))
        self.con.execute("UPDATE session_web SET visit_id = ? WHERE session_id=?", (alone, OTHER_TAB))
        self.con.commit()
        self.assertEqual((self.kept()[2], self.kept(alone)[2]), (None, None))

    def test_a_new_tabs_first_upload_into_it_makes_it_stale(self):
        """The visitor opens another window once the time is kept: it joins the visit, and counts once judged."""
        self.get()
        self.assertEqual(self.kept()[2], visit_time.basis(), "kept")
        self.tab(NEW_TAB, T0 + 40 * S, [click(T0 + 60 * S)])
        self.assertEqual(self.visit_of(NEW_TAB), self.visit, "it joined the visit")
        self.assertIsNone(self.kept()[2], "stale")
        self.judged()
        self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 60 * S, "total_ms": 60 * S})
        self.assertEqual(self.kept(), (*self.worked_out(), visit_time.basis()))

    def test_a_tabs_row_deleted_makes_it_stale(self):
        self.get()
        self.assertEqual(self.kept()[2], visit_time.basis(), "kept")
        self.con.execute("DELETE FROM session_web WHERE session_id=?", (OTHER_TAB,))
        self.con.commit()
        self.assertIsNone(self.kept()[2])

    def test_a_write_of_what_makes_a_tab_count_or_of_its_replay_freed_makes_it_stale(self):
        """What visits.tab_counts reads of a tab (its class, as a class that counts or one that does not; its site;
        its self-check mark), and its replay freed for space, whose records the time no longer reads."""
        writes = {"class": "verdict_class = 'excluded'", "site": "origin = 'other'", "self-check": "is_test = 1",
                  "replay freed": f"replay_freed_ms = {FREED_MS}"}
        for what, write in writes.items():
            with self.subTest(what):
                self.get()
                self.assertEqual(self.kept()[2], visit_time.basis(), "kept")
                revision = self.revision()
                self.con.execute(f"UPDATE sessions SET {write} WHERE id=?", (OTHER_TAB,))
                self.con.commit()
                self.assertIsNone(self.kept()[2], "stale")
                self.assertNotEqual(self.revision(), revision, "a new revision")
                self.con.execute("UPDATE sessions SET verdict_class = 'human', origin = 'site', is_test = 0, "
                                 "replay_freed_ms = NULL WHERE id=?", (OTHER_TAB,))
                self.con.commit()


class Judged(KeptTimeCase):
    """A judgement writes its tab's sessions row and segments: the time rests on what makes the tab count, its class
    among it, and on nothing else a verdict holds, nor on when it was made."""

    def judge(self, later_ms):
        """Each tab judged by the judge later_ms after the last upload, as the maintenance round, a page or an upload
        judges it (a page judges no tab judged after its newest data)."""
        now_ms = self.one("SELECT MAX(end_ms) FROM sessions")[0] + later_ms
        for tab in (TAB, OTHER_TAB):
            self.assertIsNotNone(judging.rejudge(self.con, tab, now_ms))
        self.con.commit()

    def judged_later(self):
        """A judged_ms after the tab's newest data, as a judgement writes it."""
        return self.one("SELECT end_ms FROM sessions WHERE id=?", OTHER_TAB)[0] + MINUTE_MS

    def test_a_tab_judged_again_into_the_same_verdict_keeps_the_time(self):
        """As every session is judged again after an upgrade that changed the judge, or as a page judges a session
        whose verdict an older judge made: the time kept stays kept, and is not worked out again."""
        self.judge(MINUTE_MS)
        self.get()
        kept, revision = self.kept(), self.revision()
        self.assertEqual(kept[2], visit_time.basis(), "kept")
        self.judge(2 * MINUTE_MS)
        self.assertEqual((self.kept(), self.revision()), (kept, revision))
        with mock.patch.object(web_time, "session_active", side_effect=AssertionError("worked out again")):
            self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 50 * S, "total_ms": 50 * S})

    def test_a_tab_judged_into_other_reasons_of_the_same_class_keeps_the_time(self):
        """Another judge's reasons, confidence, percents, name and segments, as _write writes them."""
        self.get()
        kept, revision = self.kept(), self.revision()
        self.con.execute("UPDATE sessions SET judged_ms = ?, agent_name = 'a name', confidence = 'high', "
                         "reasons = '[\"another reason\"]', layers = '{}', verdict_detail = '{\"percent\": 80}', "
                         "human_pct = 80, agent_pct = 20, unsure_pct = 0, segs = '[]', first_action_ms = 1, "
                         "last_action_ms = 2, model_version = 'a later judge' WHERE id=?",
                         (self.judged_later(), OTHER_TAB))
        self.con.execute("DELETE FROM segments WHERE session_id=?", (OTHER_TAB,))
        self.con.commit()
        self.assertEqual((self.kept(), self.revision()), (kept, revision))

    def test_a_new_merged_verdict_of_the_visit_keeps_the_time(self):
        """visit_verdict.py merges the visit's verdict from its tabs' after each judgement: the likely intent rests
        on it, the time does not."""
        self.get()
        kept, revision = self.kept(), self.revision()
        self.con.execute("UPDATE visits SET verdict_class = 'agent' WHERE id=?", (self.visit,))
        self.con.commit()
        self.assertEqual((self.kept(), self.revision()), (kept, revision))

    def test_a_tab_judged_into_a_class_that_does_not_count_makes_it_stale(self):
        """Excluded (a page requested in advance and never shown, say): the tab leaves what the session counts, and
        the next answer counts the time without it: the first tab's 30 s alone."""
        self.get()
        self.con.execute("UPDATE sessions SET verdict_class = 'excluded', judged_ms = ? WHERE id=?",
                         (self.judged_later(), OTHER_TAB))
        self.con.commit()
        self.assertIsNone(self.kept()[2], "stale")
        self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 30 * S, "total_ms": 30 * S})
        visit_time.refresh(far())  # one tab counts now: the round keeps its time
        self.assertEqual(self.kept(), (30 * S, 30 * S, visit_time.basis()))


if __name__ == "__main__":
    unittest.main()
