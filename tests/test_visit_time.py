"""agentcake/visit_time.py: a session's active time is worked out once each time what it rests on changes, kept on its
visits row, and read by GET /api/web.

    python3 -I -m unittest discover -s tests -p test_visit_time.py -v

/api/web keeps the time it works out for a session of several tabs that has none kept, the same number it counts (two
tabs shown at once count the time they overlap once), and afterwards reads it without reading a record again; a session
of one tab has its time on its row, and the round keeps it. Whoever writes, the kept time goes stale with every write
it rests on: an upload, a tab leaving, and the writes test_visit_time_stale.py makes; a time worked out while the
session changed is kept by neither the round nor a page, nor is one read past a record that could not be read (a chunk
file not there, a chunk that fails its checks), which the page says nothing of and the round says in one line. A page
keeps a batch at most of the sessions it worked out, and nothing when that would wait (the store's lock taken, another
process writing). A new revision makes the time stale in the same write of the visits row, and an intent computed
again (a new version computes every one) writes no revision. A session without a time keeps none; a tab session in no
visit has no row: its time is worked out each time. The round: test_visit_time_round.py; the basis a time is kept
under: test_visit_time_basis.py.
"""
import contextlib
import io
import os
import sqlite3
import threading
import time
import unittest
from unittest import mock

import visit_rows
from api_client import Client
from test_web_time import OTHER_TAB, S, click, visibility
from web_uploads import MINUTE_MS, T0, TAB, WebCase, upload
from agentcake import paths, replay_chunks, store, streams, visit_intent, visit_time, web_time
from agentcake.api import periods, visits, web_sessions

FAR_S = 3600.0  # a round's deadline that never comes in a test
WAIT_S = 2.0  # more than a keep that waits for nothing takes on a busy computer, less than db_timeout_s
HOUR_MS = 60 * MINUTE_MS


def far():
    return time.monotonic() + FAR_S


class KeptTimeCase(WebCase):
    """One visit of two tabs whose pages were shown at once for a while, judged a human's: what each test of the
    page and of the round (test_visit_time_round.py) starts from."""

    def setUp(self):
        super().setUp()
        # two windows of one visit: the first tab in front from 0 to 30 s, the second from 10 to 50 s: 50 s, not 70
        self.tab(TAB, T0, [click(T0 + 30 * S)])
        self.tab(OTHER_TAB, T0 + 10 * S, [click(T0 + 50 * S)])
        self.visit = self.visit_of(TAB)
        self.assertEqual(self.visit_of(OTHER_TAB), self.visit, "one session of two tabs")
        self.judged()

    def visit_of(self, tab):
        return self.one("SELECT visit_id FROM session_web WHERE session_id=?", tab)[0]

    def judged(self):
        """Every tab judged a human's, as the judge would have: it counts (visits.tab_counts), and the page judges it
        no more."""
        self.con.execute("UPDATE sessions SET verdict_class='human', judged_ms=end_ms + 1")
        visit_rows.refreshed(self.con)

    def tab(self, tab, t, raw, seq=0, page=True):
        body = upload(seq, t, tab=tab, page={} if page else None)
        body["r"] = raw
        self.post(body)

    def get(self):
        now = self.one("SELECT MAX(start_ms) FROM sessions")[0] + MINUTE_MS  # start_ms: the collector's clock
        with mock.patch.object(periods, "now_ms", return_value=now):
            answer = Client().get("/api/web")
        self.assertEqual(answer.status, 200)
        return answer.body

    def kept(self, visit=None):
        return self.one("SELECT active_ms, total_ms, time_basis FROM visits WHERE id=?", visit or self.visit)

    def revision(self, visit=None):
        """The revision the visit's time is kept on (time_rev)."""
        return self.one("SELECT time_rev FROM visits WHERE id=?", visit or self.visit)[0]

    def later_visits(self):
        """Two visits of one tab each besides the one of two tabs, oldest first, that one made the newest: the order
        they start in is not the order they were made and judged in."""
        later = []
        for n in (1, 2):
            tab = f"{n:032x}"
            self.post(upload(0, T0 + n * HOUR_MS, tab=tab, page={}, visitor=f"{n:032x}"))
            later.append(self.visit_of(tab))
        self.judged()
        by_age = (*later, self.visit)
        for n, visit in enumerate(by_age):
            self.con.execute("UPDATE visits SET start_ms=? WHERE id=?", (T0 + (n + 1) * HOUR_MS, visit))
        self.con.commit()
        return by_age

    def sealed(self):
        """Every record of the two tabs in chunk files: [(file, offset)] of their signal and raw input chunks."""
        for tab in (TAB, OTHER_TAB):
            streams.seal(self.con, force=True, session_id=tab)
        self.con.commit()
        return self.con.execute("SELECT file, byte_offset FROM chunks WHERE session_id IN (?, ?) AND stream IN (?, ?) "
                                "ORDER BY file, byte_offset",
                                (TAB, OTHER_TAB, web_time.SIGNALS, web_time.RAW)).fetchall()

    def two_tabs(self, n):
        """Another visitor's visit of two tabs shown at once for a while, n hours after the first one's."""
        t, tabs = T0 + n * HOUR_MS, [f"{n:031x}{k}" for k in "ab"]
        for k, tab in enumerate(tabs):
            body = upload(0, t + k * 10 * S, tab=tab, page={}, visitor=f"{n:032x}")
            body["r"] = [click(t + (k + 3) * 10 * S)]
            self.post(body)
        self.judged()
        self.assertEqual(self.visit_of(tabs[1]), self.visit_of(tabs[0]), "one session of two tabs")
        return self.visit_of(tabs[0])

    def hidden_a_while(self):
        """The second tab's page hidden from 35 to 45 s: the session's whole time is 40 s shown of 50 s."""
        self.tab(OTHER_TAB, T0 + 35 * S, [visibility(T0 + 35 * S, False), visibility(T0 + 45 * S, True)], seq=1,
                 page=False)
        self.judged()

    def answered_unkept(self, error):
        """With the records that say the second tab was hidden unreadable: the page answers from what can be read,
        that tab shown throughout (0.6.6's page), and says nothing; neither it nor the round keeps that time, which
        nothing would make stale once the records can be read; the round says it in one line (cake.log)."""
        page, round_ = io.StringIO(), io.StringIO()
        with mock.patch.dict(visit_time._failed, clear=True):
            self.assertEqual(self.worked_out(), (50 * S, 50 * S), "read up to the records not read")
            with contextlib.redirect_stderr(page):
                self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 50 * S, "total_ms": 50 * S})
            self.assertEqual(self.kept(), (None, None, None), "not kept by the page")
            with contextlib.redirect_stderr(round_):
                self.assertEqual(visit_time.refresh(far()), 0)
            self.assertEqual(self.kept(), (None, None, None), "nor by the round")
        self.assertEqual(page.getvalue(), "", "the page says nothing")
        self.assertEqual(round_.getvalue().count("\n"), 1, round_.getvalue())
        self.assertIn(f"(the first: {error}", round_.getvalue(), "the round's one line, in cake.log")

    def worked_out(self):
        """The session's time as /api/web works it out: web_time.session_active over its tabs."""
        con = visits.connect()
        try:
            return web_time.session_active(con, visit_time.tabs(con, self.visit), skip_missing=True)
        finally:
            con.close()


class KeptTime(KeptTimeCase):
    def test_the_first_answer_keeps_the_time_it_counted(self):
        self.assertEqual(self.kept(), (None, None, None))
        self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 50 * S, "total_ms": 50 * S})
        self.assertEqual(self.kept(), (50 * S, 50 * S, visit_time.basis()))

    def test_a_kept_time_is_read_without_reading_a_record_again(self):
        first = self.get()
        with mock.patch.object(web_time, "session_active", side_effect=AssertionError("worked out again")):
            self.assertEqual(self.get(), first)

    def test_an_upload_makes_it_stale_and_the_next_answer_counts_it_again(self):
        self.get()
        self.tab(OTHER_TAB, T0 + 70 * S, [click(T0 + 70 * S)], seq=1, page=False)
        self.assertIsNone(self.kept()[2], "stale")
        self.judged()
        self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 70 * S, "total_ms": 70 * S})
        self.assertEqual(self.kept(), (*self.worked_out(), visit_time.basis()))

    def test_a_tab_leaving_makes_it_stale(self):
        self.get()
        self.con.execute("UPDATE session_web SET visit_id = ? WHERE session_id=?", ("f" * 32, OTHER_TAB))
        self.con.commit()
        self.assertIsNone(self.kept()[2])

    def test_a_time_worked_out_while_the_session_changed_is_not_kept(self):
        revision = self.revision()
        self.tab(OTHER_TAB, T0 + 70 * S, [click(T0 + 70 * S)], seq=1, page=False)
        visit_time.keep([(self.visit, revision, (1.0, 2.0))])
        self.assertEqual(self.kept(), (None, None, None))

    def test_a_time_a_page_worked_out_while_the_session_changed_is_not_kept(self):
        """A page reads in one snapshot: a tab's times written meanwhile (another request) give the visit a new
        revision, and the time the page worked out, of the session before, is not kept."""
        work_out = web_time.session_active

        def meanwhile(*args, **kwargs):
            other = visits.connect()
            try:
                other.execute("UPDATE session_web SET hidden_ms = hidden_ms + 1000 WHERE session_id=?", (OTHER_TAB,))
                other.commit()
            finally:
                other.close()
            return work_out(*args, **kwargs)

        with mock.patch.object(web_time, "session_active", side_effect=meanwhile):
            self.assertEqual(self.get()["active_time"]["all"], {"active_ms": 50 * S, "total_ms": 50 * S})
        self.assertEqual(self.kept(), (None, None, None))

    def test_a_time_read_past_a_chunk_file_not_there_is_not_kept(self):
        """A chunk file not there while the records are read: a copy, a restore that put cake.db back before its
        files, or a file the night's compaction deleted once it had moved its chunks, under a read that began before
        (its snapshot still names the file). The page answers from what can be read, as it did (the second tab, whose
        page was hidden from 35 to 45 s, counts as shown throughout: the records that say so are in the files not
        there), and neither it nor the round keeps that time (answered_unkept); then the page keeps the whole one."""
        self.hidden_a_while()
        folder = replay_chunks.replay_dir()
        files = sorted({file for file, _ in self.sealed()})
        for file in files:
            os.replace(os.path.join(folder, file), os.path.join(folder, file + ".away"))
        self.answered_unkept("FileNotFoundError")
        for file in files:
            os.replace(os.path.join(folder, file + ".away"), os.path.join(folder, file))
        self.get()
        self.assertEqual(self.kept(), (40 * S, 50 * S, visit_time.basis()), "the whole: 0 to 35 s and 45 to 50 s")

    def test_a_time_read_up_to_a_chunk_that_fails_its_checks_is_not_kept(self):
        """A chunk that fails its checks ends the records a page reads there (streams.readable_events; one the night
        zeroed under a read that began before it replaced it), here the one that says the second tab's page was
        hidden at 35 s: the page answers from the records before it, and keeps nothing (answered_unkept); then the page
        keeps the whole time."""
        self.hidden_a_while()
        self.sealed()
        (file, offset), = self.con.execute("SELECT file, byte_offset FROM chunks WHERE session_id=? AND stream=? AND "
                                           "t_start <= ? AND t_end >= ?",
                                           (OTHER_TAB, web_time.RAW, T0 + 35 * S, T0 + 35 * S)).fetchall()
        path = os.path.join(replay_chunks.replay_dir(), file)
        with open(path, "r+b") as chunk:
            chunk.seek(offset)
            magic = chunk.read(len(replay_chunks.MAGIC))
            chunk.seek(offset)
            chunk.write(b"\0" * len(magic))
        self.answered_unkept("ChunkError")
        with open(path, "r+b") as chunk:
            chunk.seek(offset)
            chunk.write(magic)
        self.get()
        self.assertEqual(self.kept(), (40 * S, 50 * S, visit_time.basis()), "the whole: 0 to 35 s and 45 to 50 s")

    def test_a_page_keeps_sessions_of_several_tabs_a_batch_at_most(self):
        """A session of one tab has its time on its row: keeping it spares no read, and the round keeps it. Of the
        others a page keeps a batch at most, so that a page of every session (All time after an upgrade) holds the
        store's lock no longer than a round's write does; a later page or the round keeps the rest."""
        _, alone, _ = self.later_visits()
        several = [self.visit, self.two_tabs(3), self.two_tabs(4)]
        with mock.patch.object(visit_time, "settings", return_value={**visit_time.settings(), "batch": 1}):
            for pages in (1, 2, 3):
                self.get()
                self.assertEqual(sum(self.kept(visit)[2] == visit_time.basis() for visit in several), pages)
        self.assertEqual(self.kept(alone), (None, None, None), "one tab: left to the round")

    def test_a_page_keeps_nothing_when_that_would_wait(self):
        """Its answer is ready, and keeping only spares a later page reading the records again: with the store's lock
        taken (the round sealing, an upload storing its batch) or another process writing (a command such as
        `agentcake delete`), a page keeps nothing, at once, and says nothing; the round keeps the time."""
        found = [(self.visit, self.revision(), (1.0, 2.0))]
        taken, done = threading.Event(), threading.Event()

        def hold():
            with store.LOCK:
                taken.set()
                done.wait(FAR_S)

        holder = threading.Thread(target=hold)
        keeping = threading.Thread(target=visit_time.keep, args=(found,))
        holder.start()
        try:
            self.assertTrue(taken.wait(FAR_S))
            keeping.start()
            keeping.join(WAIT_S)
            self.assertFalse(keeping.is_alive(), "it waited for the lock")
        finally:
            done.set()
            holder.join(FAR_S)
            if keeping.ident is not None:
                keeping.join(FAR_S)
        self.assertEqual(self.kept(), (None, None, None))
        other, log = sqlite3.connect(paths.db_file()), io.StringIO()
        try:
            other.execute("BEGIN IMMEDIATE")
            started = time.monotonic()
            with contextlib.redirect_stderr(log):
                visit_time.keep(found)
            self.assertLess(time.monotonic() - started, WAIT_S, "it waited for the other process")
        finally:
            other.rollback()
            other.close()
        self.assertEqual((self.kept(), log.getvalue()), ((None, None, None), ""))
        visit_time.keep(found)
        self.assertEqual(self.kept()[0], 1.0, "kept once nothing is in the way")

    def test_a_session_without_a_time_keeps_none(self):
        self.con.execute("UPDATE session_web SET first_t = NULL, last_t = NULL")
        self.con.commit()
        self.assertIsNone(self.get()["active_time"]["all"])
        self.assertEqual(self.kept(), (None, None, visit_time.basis()))
        with mock.patch.object(web_time, "session_active", side_effect=AssertionError("worked out again")):
            self.assertIsNone(self.get()["active_time"]["all"])

    def test_a_new_revision_makes_it_stale_in_the_same_write_of_the_visits_row(self):
        """An upload gives its visit several revisions (its batch, its open window, its tab's times): each writes the
        revision counter and the visits row once, the one that finds a time kept as well as those after it."""
        self.get()

        def marked():
            before = self.con.total_changes
            self.con.execute("INSERT INTO intent_changed VALUES (?)", (self.visit,))
            return self.con.total_changes - before

        first, then = marked(), marked()
        self.con.commit()
        self.assertEqual((first, then), (2, 2))
        self.assertIsNone(self.kept()[2])

    def test_an_intent_computed_again_keeps_the_time(self):
        """A new version computes every session's likely intent again (visit_intent.py: its basis holds the version,
        and a round first makes the intents kept under another basis stale): neither write gives the visit a new
        revision, so the time kept stays kept."""
        self.get()
        visit_time.refresh(far())
        visit_intent.refresh(far())
        kept, revision = self.kept(), self.revision()
        self.assertIsNotNone(kept[2], "a time is kept")
        before = self.one("SELECT intent_basis FROM visits WHERE id=?", self.visit)[0]
        self.assertIsNotNone(before, "an intent is kept")
        visit_intent._version.cache_clear()
        self.addCleanup(visit_intent._version.cache_clear)
        with mock.patch.object(visit_intent, "__version__", visit_intent.__version__ + ".later"):
            self.assertGreater(visit_intent.refresh(far()), 0)
        basis = self.one("SELECT intent_basis FROM visits WHERE id=?", self.visit)[0]
        self.assertNotIn(basis, (None, before), "computed again under the new version")
        self.assertEqual((self.kept(), self.revision()), (kept, revision))

    def test_a_tab_session_in_no_visit_is_worked_out_each_time(self):
        self.con.execute("UPDATE session_web SET visit_id = NULL")
        self.con.execute("DELETE FROM visits")
        self.con.commit()
        con = visits.connect()
        try:
            with visits.snapshot(con):
                sessions, worked_out = web_sessions.load(con, visits.Scope())
        finally:
            con.close()
        self.assertEqual(worked_out, [], "nothing to keep it on")
        alone = next(session for session in sessions if session["id"] == TAB)
        self.assertEqual(alone["time"], (30 * S, 30 * S))


if __name__ == "__main__":
    unittest.main()
