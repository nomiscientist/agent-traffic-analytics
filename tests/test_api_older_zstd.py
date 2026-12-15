"""The pages, on a Python without compression.zstd, of a session an AgentCake before 0.6.5 stored with zstd.

    python3 -I -m unittest discover -s tests -p test_api_older_zstd.py -v      (from the AgentCake folder)

A data folder an AgentCake on Python 3.14 wrote (zstd: tests/zstd_frames.py), opened on Python 3.11-3.13: every page
answers, with the session shown as one whose replay was deleted. The list has its row, the dashboard and the funnel
count it, and its page has its verdict and timeline, says that its replay needs a Python that reads it and lists no
replay chunks; a chunk asked for anyway is not found, and a freed replay lists none either. A session of several tabs
has each of them so, and the web page its active time, from each tab's stored active time when it cannot follow the
tabs' stretches, and with one tab's that cannot, the smaller of what that tab could have shown. The funnel's first
step counts a visit the Paths table counts at its path, though its history lacks it, and says how many it cannot
follow.
The judge does not judge it from the part it can read: a judge that cannot read back what an upload stored says so in
one line a session, with no traceback. A maintenance round finds its likely intent from its pages and
actions as its page lists them, with no traceback. The other sessions show as before, and on a Python that reads
zstd the session plays as before. On a Python built without lzma, a replay stored with lzma says it needs one with it.
"""
import contextlib
import io
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import visit_rows  # noqa: E402
from api_client import Client  # noqa: E402
from test_api_tabs import FIRST, SECOND, SHOP, T0, THIRD, VISIT, TabsCase, click, page_record  # noqa: E402
from test_api_tabs import replay_events  # noqa: E402
from test_judging import CHROME, KEY, S  # noqa: E402
from zstd_frames import without_zstd, writing_zstd  # noqa: E402
from agentcake import codecs, judge_waits, judging, streams, visit_intent, web_time, wording  # noqa: E402

OLDER, NEWER = FIRST, SECOND  # a session stored with zstd, and one stored as AgentCake stores them now


class OlderZstd(TabsCase):
    def setUp(self):
        super().setUp()
        with writing_zstd():
            self.recorded(OLDER, T0, "/")
        self.recorded(NEWER, T0 + 120 * S, "/shop")
        self.assertEqual(set(self.con.execute("SELECT session_id, codec FROM chunks")),
                         {(OLDER, "zstd"), (NEWER, codecs.writer_codec())})

    def recorded(self, sid, start, path):
        """A tab session of one page with two clicks, its streams sealed into chunks, and a Human verdict."""
        self.tab(sid, start, path, [click(start + 1 * S), click(start + 4 * S)])
        streams.seal(self.con, start + 60 * S, force=True, session_id=sid)
        self.con.commit()
        self.judged(sid, "human", runs=[(start, start + 4 * S, "human")])

    def test_every_page_answers_and_the_list_has_its_row(self):
        with without_zstd():
            listed = self.get("/api/sessions", "sessions", range="all")
            self.assertEqual({(row["id"], row["verdict"]) for row in listed["results"]},
                             {(OLDER, "human"), (NEWER, "human")})
            self.get("/api/overview", "overview", range="all")
            self.get("/api/web", "web", range="all")
            self.get("/api/funnel", "funnel", range="all", step=["/", "/shop"])

    def test_its_page_has_its_verdict_and_says_its_replay_cannot_be_read_here(self):
        with without_zstd():
            page = self.get(f"/api/session/{OLDER}", "session")
            self.assertEqual(page["session"]["verdict"], "human")
            self.assertEqual(len(page["timeline"]["segments"]), 1)
            self.assertEqual((page["replay"]["missing"], page["replay"]["chunks"]), ("unreadable", []))
            self.assertEqual(Client().get(f"/api/session/{OLDER}/replay", chunk="0").status, 404)
            newer = self.get(f"/api/session/{NEWER}", "session")
            self.assertIsNone(newer["replay"]["missing"])
            self.assertTrue(newer["replay"]["chunks"])
            self.assertEqual(Client().get(f"/api/session/{NEWER}/replay", chunk="0").status, 200)

    def test_the_judge_does_not_judge_it_from_the_part_it_can_read(self):
        with without_zstd(), self.assertRaises(codecs.CodecUnavailable):
            judging.rejudge(self.con, OLDER)

    def test_a_maintenance_round_finds_its_likely_intent_from_what_its_page_lists(self):
        """Each maintenance round finds the likely intents (visit_intent.refresh) from a session's pages and actions
        read as its page lists them: without the chunks this Python cannot read, as without a chunk whose file is not
        there. The round writes no traceback and keeps what it found."""
        visit_rows.joined(self.con, VISIT, [(OLDER, "w1")])
        with without_zstd(), mock.patch.object(visit_intent, "_failed", {}) as failed, \
                mock.patch("traceback.print_exc") as written:
            visit_intent.refresh(time.monotonic() + 60)
            self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 0, "nothing is stale any more")
        written.assert_not_called()
        self.assertEqual(failed, {})
        self.assertIsNotNone(self.con.execute("SELECT intent_basis FROM visits WHERE id=?", (VISIT,)).fetchone()[0])

    def test_a_python_that_reads_zstd_plays_it(self):
        if codecs.ZSTD is None:
            self.skipTest("this Python has no compression.zstd")
        page = self.get(f"/api/session/{OLDER}", "session")
        self.assertIsNone(page["replay"]["missing"])
        self.assertTrue(page["replay"]["chunks"])
        chunk = self.get(f"/api/session/{OLDER}/replay", "replay", chunk="0")
        self.assertTrue(chunk["events"])

    def test_a_freed_replay_lists_no_chunk_the_chunk_answer_would_not_give(self):
        """A replay freed for space keeps what a late batch of its tab brought: here a chunk an AgentCake before 0.6.5
        stored. Its page lists only the chunks the chunk answer gives."""
        self.con.execute("UPDATE sessions SET replay_freed_ms=? WHERE id=?", (T0 + 200 * S, OLDER))
        self.con.commit()
        with without_zstd():
            page = self.get(f"/api/session/{OLDER}", "session")
        self.assertEqual((page["replay"]["missing"], page["replay"]["chunks"]), ("freed", []))

    def test_the_funnel_counts_its_first_step_as_the_paths_table_does_and_says_how_many_it_cannot_follow(self):
        """A visit that went from /a to /b in the site's app within one batch, whose address was /b by then. The Paths
        table counts it at /a: its records were read while this Python could read them. Without them its history has
        the batch's address alone. Its first step counts all the same, as in the Paths table; whether it went on to the
        next cannot be told, so the answer says how many of the first step's visits this Python cannot follow."""
        start = T0 + 300 * S
        self.post({"v": 1, "k": KEY, "s": THIRD, "pv": THIRD[:16] + "0" * 16, "seq": 0, "t": start, "u": SHOP + "/b",
                   "why": "timer", "ua": CHROME, "wd": False, "e": replay_events(start, "/a"), "r": [],
                   "x": [page_record(start, "/a"), {"t": start + 2 * S, "ty": web_time.PATH, "p": "/b"}]}, start)
        self.get("/api/web", "web", range="all")  # the tab is described while its records can be read
        with writing_zstd():
            streams.seal(self.con, start + 60 * S, force=True, session_id=THIRD)
            self.con.commit()
        self.judged(THIRD, "human")
        with without_zstd():
            funnel = self.get("/api/funnel", "funnel", range="all", step=["/a", "/b"])
        self.assertEqual([(step["path"], step["human"]) for step in funnel["steps"]], [("/a", 1), ("/b", 0)])
        self.assertEqual(funnel["unreadable"], 1)
        if codecs.ZSTD is not None:
            funnel = self.get("/api/funnel", "funnel", range="all", step=["/a", "/b"])
            self.assertEqual([(step["path"], step["human"]) for step in funnel["steps"]], [("/a", 1), ("/b", 1)])
            self.assertEqual(funnel["unreadable"], 0)

class OlderZstdTabs(TabsCase):
    """A session of two tabs shown at once (test_api_tabs.TabsCase.two_tabs), stored with zstd."""

    def setUp(self):
        super().setUp()
        with without_zstd(), self.assertRaises(codecs.CodecUnavailable) as raised:
            next(codecs.iter_decompress("zstd", b"", 1))  # what reading a chunk stored with zstd raises
        said = {wording.text("judge_cannot_read", session=tab, reason=str(raised.exception)) for tab in (FIRST, SECOND)}
        log = io.StringIO()
        try:
            with writing_zstd(), contextlib.redirect_stderr(log), \
                    mock.patch.object(judge_waits, "remember", wraps=judge_waits.remember) as failed:
                self.two_tabs()
                streams.seal(self.con, T0 + 600 * S, force=True)
                self.con.commit()
        finally:  # all else that came meanwhile (another thread's, what explains a failure) goes on to the run's log
            lines = log.getvalue().splitlines()
            sys.stderr.writelines(line + "\n" for line in lines if line not in said)
        # each upload's judge reads back what was stored: a Python without compression.zstd cannot, and says so in one
        # line a session, with no traceback; a judgement that fails for any other reason fails the test
        lacking = codecs.ZSTD is None
        self.assertEqual({(call.args[0], type(call.args[1]), getattr(call.args[1], "lacking", None))
                          for call in failed.call_args_list},
                         {(tab, codecs.CodecUnavailable, "zstd") for tab in (FIRST, SECOND)} if lacking else set())
        self.assertEqual(said & set(lines), said if lacking else set(), log.getvalue())
        self.assertNotIn("Traceback (most recent call last):", lines, log.getvalue())
        self.assertEqual(self.con.execute("SELECT DISTINCT codec FROM chunks").fetchall(), [("zstd",)])

    def test_its_page_has_each_tab_and_the_web_page_its_active_time(self):
        with without_zstd():
            detail = self.get(f"/api/session/{VISIT}", "session")
            self.assertEqual([(tab["id"], tab["replay"]["missing"], tab["replay"]["chunks"]) for tab in detail["tabs"]],
                             [(FIRST, "unreadable", []), (SECOND, "unreadable", [])])
            # what showed whether a tab was shown cannot be read: both count as shown, which here changes nothing
            time = self.get("/api/web", "web")["active_time"]["all"]
        self.assertEqual(time, {"active_ms": 65 * S, "total_ms": 65 * S})

    def test_the_web_page_takes_each_tabs_stored_active_time_when_their_stretches_cannot_be_read(self):
        """Without the records that say when each tab was shown, the tabs' stretches cannot be followed: each tab's
        stored active time counts instead, as for tabs that never overlap. Both stored as hidden all along: no active
        time, where following nothing would count both as shown all along."""
        self.con.execute("UPDATE session_web SET hidden_ms = last_t - first_t, hidden_since = NULL")
        self.con.commit()
        with without_zstd():
            time = self.get("/api/web", "web")["active_time"]["all"]
        self.assertEqual(time, {"active_ms": 0, "total_ms": 65 * S})


class OneTabInZstd(TabsCase):
    """A session of three tabs shown all along, the second stored with zstd."""

    def test_the_web_page_counts_the_smaller_of_what_that_tab_could_have_shown(self):
        """The first tab 0-20 s, the second 10-20 s, the third 50-100 s: 70 s shown. The second's stretches cannot be
        followed: its stored active time beside the others' union counts its 10 s twice (80 s); its whole time as shown
        counts it once. The smaller holds."""
        self.tab(FIRST, T0, "/", [click(T0 + 1 * S), click(T0 + 20 * S)])
        self.tab(THIRD, T0 + 50 * S, "/cart", [click(T0 + 51 * S), click(T0 + 100 * S)])
        streams.seal(self.con, T0 + 600 * S, force=True)
        with writing_zstd():
            self.tab(SECOND, T0 + 10 * S, "/shop", [click(T0 + 11 * S), click(T0 + 20 * S)])
            streams.seal(self.con, T0 + 600 * S, force=True, session_id=SECOND)
        self.con.commit()
        for sid, start, end in ((FIRST, T0, T0 + 20 * S), (SECOND, T0 + 10 * S, T0 + 20 * S),
                                (THIRD, T0 + 50 * S, T0 + 100 * S)):
            self.judged(sid, "human", runs=[(start, end, "human")])
        visit_rows.joined(self.con, VISIT, [(FIRST, "w1"), (SECOND, "w2"), (THIRD, "w3")])
        with without_zstd():
            time = self.get("/api/web", "web")["active_time"]["all"]
        self.assertEqual(time, {"active_ms": 70 * S, "total_ms": 100 * S})
        if codecs.ZSTD is not None:
            self.assertEqual(self.get("/api/web", "web")["active_time"]["all"], time, "as when it can be followed")


class WithoutLzma(TabsCase):
    """A data folder a Python with lzma wrote, opened with one built without it (a pyenv build without liblzma)."""

    def test_its_page_says_its_replay_needs_a_python_with_lzma(self):
        if codecs.LZMA is None:
            self.skipTest("this Python has no lzma module to store the replay with")
        self.tab(FIRST, T0, "/", [click(T0 + 1 * S)])
        streams.seal(self.con, T0 + 60 * S, force=True, session_id=FIRST)
        self.con.commit()
        self.judged(FIRST, "human")
        with mock.patch.object(codecs, "LZMA", None):
            page = self.get(f"/api/session/{FIRST}", "session")
            self.assertEqual(Client().get(f"/api/session/{FIRST}/replay", chunk="0").status, 404)
        self.assertEqual((page["replay"]["missing"], page["replay"]["chunks"]), ("no_lzma", []))


if __name__ == "__main__":
    unittest.main()
