"""A visit's verdict, merged from the verdicts of its tab sessions: agentcake/visit_verdict.py.

    python3 -I -m unittest discover -s tests -p test_visit_verdict.py -v

Each tab session is judged on its own; a visit (the tabs of one browser, a session as the dashboard counts it) is
Agent once a tab has an agent, Human + agent when a human tab with enough evidence or a Human + agent tab is in it too,
Human when its tabs are human (a tab on thin evidence counts for nothing next to one with enough), Human on thin
evidence when every tab is, and Script bot only when every tab is one. A prefetch, a self-check and an upload from
another site count for nothing. The class is the one a tab session holds, so a visit of one tab reads exactly as that
tab did; the order of the tabs does not matter. Judging a tab merges its visit again.

A tab in Muse's own cloud browser with only human-looking actions is judged Agent (its runs the agent's), so tabs of
it are an Agent visit; beside a tab with a human's own evidence the visit is Human + agent, and its page marks the
hand-off from one tab to the other (api/session_tabs.py), which it could not while that tab's runs read human.

A human tab on thin evidence with a human's run long enough to count (its verdict's human_run) beside an agent tab
makes the visit Human + agent, as such a run makes a tab with agent evidence of its own; it is read from the stored
verdict, and a verdict kept before it was kept reads as none. A human-looking run in an agent tab is the agent's own.
Over every visit of up to three tabs, a human's run only ever takes an Agent visit to Human + agent.

The pages' SQL works a verdict out itself (api/verdict_sql.py) as verdict_of does, for any value a column holds.
"""
import itertools
import json
import os
import sqlite3
import sys
import unittest
import zoneinfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_api_tabs as two_tabs  # noqa: E402  (a session of two tabs, its verdicts as a judge left them)
import visit_rows  # noqa: E402
from test_judging import KEY, SID, T0, S, JudgingCase, clicks, visit_batch  # noqa: E402
from verdict_cases import AGENT_RUN, CHROME_LINUX, HUMAN_RUN, behavior, evidence, hit, run  # noqa: E402
import cake_home  # noqa: E402
from agentcake import config, judging, paths, store, visit_stats, visit_verdict  # noqa: E402
from agentcake.api import verdict_sql, visits  # noqa: E402
from agentcake.api.answers import numbers  # noqa: E402
from agentcake.detect import verdict  # noqa: E402
from agentcake.visit_verdict import merge, tab_class, tab_verdict  # noqa: E402

HUMAN, AGENT, MIXED, BOT = "human", "agent", "mixed", "bot"
NOT_SURE, TOO_LITTLE, UNSURE, EXCLUDED, NEVER = "not_sure", "too_little_data", "unsure", "excluded", None
EVERY_CLASS = (HUMAN, AGENT, MIXED, BOT, NOT_SURE, TOO_LITTLE, UNSURE, EXCLUDED, NEVER)
OLD_VERDICTS = ("human", "agent", "unsure")  # what cake 0.3.4's verdict column holds
VISIT = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"
RAN, NO_RUN = True, False  # a tab's human_run: a human's run long enough to count is in it, or none
LATER_HUMAN_RUN = run("human", 61, 120, 15, 0.08)  # after AGENT_RUN (0 to 60 s): 15 steps over 59 s


def read(verdict_class, old_verdict=None):
    """How the pages read a class: the verdict, an Agent's split, thin evidence (api/visits.py)."""
    return (visits.verdict_of(verdict_class, old_verdict), visits.turns_of(verdict_class, old_verdict),
            visits.evidence_of(verdict_class, old_verdict))


def merged(*classes):
    """merge() of tabs of these classes, none with a human's run in it."""
    return merge([(cls, NO_RUN) for cls in classes])


def merged_before(classes):
    """The merge before owner list B5 (cake 0.6.4's, of the classes alone), written out here on its own from the
    contract's tables: the baseline of the property test below, so a change to how classes merge cannot hide in both
    sides of the comparison."""
    read_as = [(cls, visits.verdict_of(cls, None) if cls else "human") for cls in classes]
    counted = [(cls, verdict_) for cls, verdict_ in read_as if verdict_ is not None]
    agents = [cls for cls, verdict_ in counted if verdict_ == "agent"]
    humans = [cls for cls, verdict_ in counted if verdict_ == "human"]
    sure = [cls for cls in humans if visits.evidence_of(cls, None) is None]
    if not counted:
        return EXCLUDED
    if agents:
        return MIXED if sure or any(visits.turns_of(cls, None) == "human_agent" for cls in agents) else AGENT
    if sure:
        return HUMAN
    return (humans[0] if len(set(humans)) == 1 else NOT_SURE) if humans else BOT


def pointer_clicks(times_ms):
    """Clicks at these moments, each after a short pointer path to a spot of its own, as raw records."""
    out = []
    for i, t in enumerate(times_ms):
        out += [{"t": t - 300 + k * 50, "ty": "mousemove", "cx": 100 + 7 * k + 40 * i, "cy": 200 + 3 * k + 20 * i,
                 "tr": 1} for k in range(5)]
        out.append({"t": t, "ty": "click", "cx": 135 + 40 * i, "cy": 215 + 20 * i, "tr": 1})
    return out


def thin_tab_with_a_humans_run():
    """A tab session judged Human on thin evidence (the model unsure) whose timeline holds a long human run."""
    return verdict.decide(evidence(behavior_result=behavior("unsure", AGENT_RUN, LATER_HUMAN_RUN)))


def muse_tab(human_run=HUMAN_RUN):
    """A tab session in Muse's own cloud browser with only human-looking actions, judged (verdict.py)."""
    return verdict.decide(evidence(uas=CHROME_LINUX, platform="Linux x86_64", hits=[hit("env.product.muse")],
                                   behavior_result=behavior("human", human_run)))


def setUpModule():
    cake_home.scratch(unittest.addModuleCleanup)  # verdict.decide() reads the lists in use from the data folder


class Merge(unittest.TestCase):
    def test_a_visit_of_one_tab_reads_as_that_tab(self):
        for cls in EVERY_CLASS:
            self.assertEqual(merged(cls), cls)
            self.assertEqual(read(merged(cls)), read(cls), cls)
        for old in OLD_VERDICTS:
            self.assertEqual(read(merged(tab_class(None, old))), read(None, old), old)

    def test_human_tabs_are_human(self):
        self.assertEqual(merged(HUMAN, HUMAN), HUMAN)

    def test_a_tab_on_thin_evidence_counts_for_nothing_next_to_a_human_one(self):
        self.assertEqual(merged(TOO_LITTLE, HUMAN, NOT_SURE, NEVER, UNSURE), HUMAN)

    def test_tabs_all_on_thin_evidence_are_human_on_thin_evidence(self):
        self.assertEqual(merged(TOO_LITTLE, TOO_LITTLE), TOO_LITTLE)
        self.assertEqual(merged(TOO_LITTLE, NOT_SURE), NOT_SURE, "classes that differ: not sure")
        self.assertEqual(read(merged(TOO_LITTLE, NEVER)), ("human", None, "thin"))

    def test_tabs_never_judged_are_a_visit_never_judged(self):
        self.assertIsNone(merged(NEVER, NEVER))

    def test_an_agent_tab_makes_the_visit_agent(self):
        self.assertEqual(merged(AGENT, AGENT), AGENT)
        self.assertEqual(read(merged(AGENT, AGENT)), ("agent", "agent_only", None))

    def test_human_tabs_on_thin_evidence_leave_an_agent_visit_agent_only(self):
        self.assertEqual(merged(TOO_LITTLE, AGENT, NOT_SURE, NEVER), AGENT)

    def test_a_human_tab_with_enough_evidence_and_an_agent_tab_are_human_plus_agent(self):
        self.assertEqual(merged(HUMAN, AGENT), MIXED)
        self.assertEqual(read(merged(HUMAN, AGENT)), ("agent", "human_agent", None))

    def test_a_tab_where_a_human_and_an_agent_took_turns_makes_the_visit_human_plus_agent(self):
        self.assertEqual(merged(AGENT, MIXED, TOO_LITTLE), MIXED)

    def test_script_bot_tabs_decide_only_when_every_tab_is_one(self):
        self.assertEqual(merged(BOT, BOT), BOT)
        self.assertEqual(merged(BOT, HUMAN), HUMAN)
        self.assertEqual(merged(BOT, AGENT), AGENT)
        self.assertEqual(merged(BOT, TOO_LITTLE), TOO_LITTLE)
        self.assertIsNone(merged(BOT, NEVER), "a tab not judged yet reads as Human on thin evidence")

    def test_a_prefetch_counts_for_nothing_and_a_visit_of_nothing_else_is_no_session(self):
        self.assertEqual(merged(EXCLUDED, HUMAN), HUMAN)
        self.assertEqual(merged(EXCLUDED, EXCLUDED), EXCLUDED)
        self.assertEqual(merged(), EXCLUDED)
        self.assertIsNone(visits.verdict_of(merged(), None), "the pages list no such visit")

    def test_cake_0_3_4_verdicts_merge_as_the_classes_they_read_as(self):
        self.assertEqual(merged(tab_class(None, "agent"), tab_class(None, "human")), MIXED)
        self.assertEqual(merged(tab_class(None, "unsure"), tab_class(None, "unsure")), UNSURE)
        self.assertEqual(tab_class(HUMAN, "agent"), HUMAN, "a class of its own comes first")
        self.assertIsNone(tab_class(None, None))

    def test_the_order_of_the_tabs_does_not_matter(self):
        tabs = (TOO_LITTLE, AGENT, BOT, EXCLUDED, NOT_SURE)
        self.assertEqual({merged(*order) for order in itertools.permutations(tabs)}, {AGENT})
        tabs = (TOO_LITTLE, NOT_SURE, BOT, NEVER)
        self.assertEqual({merged(*order) for order in itertools.permutations(tabs)}, {NOT_SURE})


class VerdictInSQL(unittest.TestCase):
    """verdict_sql over two columns gives what verdict_of gives for their values, as Python reads them: the class when
    it has one by Python's truth (a text of a NUL alone is one), else the cake 0.3.4 verdict, else unsure's."""
    CLASSES = EVERY_CLASS + tuple(numbers()["verdicts"]) + (
        "", "\x00", "Human", " human", "human\x00", "prefetch", 0, 1, 0.0, 2.5, b"", b"human")
    OLD = OLD_VERDICTS + tuple(numbers()["verdicts"]) + (
        None, "", "\x00", "mixed", "bot", "not_sure", "excluded", "Agent", 0, 0.0, 1, b"", b"human")

    def test_it_is_verdict_of_for_any_value_a_column_can_hold(self):
        con = sqlite3.connect(":memory:")
        self.addCleanup(con.close)
        # TEXT as sessions and visits declare (a number kept as its text), and untyped as a query's column (kept as is)
        con.execute("CREATE TABLE typed(c TEXT, o TEXT)")
        con.execute("CREATE TABLE untyped(c, o)")
        for table in ("typed", "untyped"):
            con.executemany(f"INSERT INTO {table} VALUES (?, ?)", itertools.product(self.CLASSES, self.OLD))
            found = con.execute(f"SELECT c, o, {verdict_sql.verdict_sql('c', 'o')} FROM {table}").fetchall()
            self.assertEqual(len(found), len(self.CLASSES) * len(self.OLD))
            for verdict_class, old_verdict, verdict in found:
                self.assertEqual(verdict, visits.verdict_of(verdict_class, old_verdict),
                                 (table, verdict_class, old_verdict))


class CloudBrowserTabs(unittest.TestCase):
    def test_tabs_of_muse_with_human_looking_actions_only_are_an_agent_visit(self):
        muse = muse_tab()["class"]
        self.assertEqual(muse, AGENT, "each tab on its own")
        self.assertEqual((merged(muse, muse), merged(muse, NOT_SURE)), (AGENT, AGENT))
        self.assertEqual(read(merged(muse, muse)), ("agent", "agent_only", None))

    def test_a_muse_tab_beside_a_human_tab_is_human_plus_agent(self):
        self.assertEqual(merged(muse_tab()["class"], HUMAN), MIXED)


class AHumansRunInAThinTab(unittest.TestCase):
    """A human tab on thin evidence counts for nothing next to an agent tab, except for a human's run in it long enough
    to count: then the visit is Human + agent. A change that weakens a tab's own agent evidence, taking it from Human +
    agent to Human on thin evidence, so never makes its visit an Agent visit (owner list B5)."""

    def test_beside_an_agent_tab_it_makes_the_visit_human_plus_agent(self):
        self.assertEqual(merge([(NOT_SURE, RAN), (AGENT, NO_RUN)]), MIXED)
        self.assertEqual(read(merge([(AGENT, NO_RUN), (NOT_SURE, RAN), (TOO_LITTLE, NO_RUN)])),
                         ("agent", "human_agent", None))

    def test_a_tab_judged_so_has_one_beside_an_agent_tab(self):
        thin = thin_tab_with_a_humans_run()
        self.assertEqual((thin["class"], thin["human_run"]), (NOT_SURE, RAN))
        self.assertEqual(merge([(thin["class"], thin["human_run"]), (AGENT, NO_RUN)]), MIXED)

    def test_a_thin_tab_without_one_still_counts_for_nothing(self):
        self.assertEqual(merge([(NOT_SURE, NO_RUN), (AGENT, NO_RUN), (TOO_LITTLE, NO_RUN), (NEVER, NO_RUN)]), AGENT)

    def test_a_human_looking_run_in_an_agent_tab_is_the_agents_own(self):
        muse = muse_tab()
        self.assertEqual((muse["class"], muse["human_run"]), (AGENT, RAN), "its runs read human, as a tab's own")
        self.assertEqual(merge([(muse["class"], muse["human_run"]), (NOT_SURE, NO_RUN)]), AGENT)
        self.assertEqual(merge([(AGENT, RAN), (AGENT, NO_RUN)]), AGENT)

    def test_without_an_agent_tab_it_changes_nothing(self):
        self.assertEqual(merge([(NOT_SURE, RAN)]), NOT_SURE)
        self.assertEqual(merge([(NOT_SURE, RAN), (TOO_LITTLE, NO_RUN)]), NOT_SURE)
        self.assertEqual(merge([(NOT_SURE, RAN), (BOT, NO_RUN)]), NOT_SURE)
        self.assertEqual(merge([(NOT_SURE, RAN), (HUMAN, NO_RUN)]), HUMAN)

    def test_it_only_ever_takes_an_agent_visit_to_human_plus_agent(self):
        """Every visit of up to three tabs in every order, each of every class with a human's run and without (6,174
        visits): its class is the one the merge before B5 gave (merged_before), but Human + agent where that was Agent
        and a human tab has a human's run; a visit of one tab reads as that tab."""
        tabs = [(cls, ran) for cls in EVERY_CLASS for ran in (NO_RUN, RAN)]
        visits_, changed = 0, 0
        for size in (1, 2, 3):
            for visit in itertools.product(tabs, repeat=size):
                before = merged_before([cls for cls, _ in visit])
                human_ran = any(ran and (visits.verdict_of(cls, None) if cls else "human") == "human"
                                for cls, ran in visit)
                expected = MIXED if before == AGENT and human_ran else before
                self.assertEqual(merge(visit), expected, visit)
                visits_, changed = visits_ + 1, changed + (expected != before)
        self.assertEqual(visits_, 6174)
        self.assertGreater(changed, 0)
        for cls, ran in tabs:
            self.assertEqual(merge([(cls, ran)]), cls)

    def test_the_stored_verdict_says_it_and_one_kept_before_says_none(self):
        self.assertEqual(tab_verdict(NOT_SURE, "unsure", '{"percent": 50, "human_run": true}'), (NOT_SURE, RAN))
        self.assertEqual(tab_verdict(NOT_SURE, "unsure", '{"percent": 50}'), (NOT_SURE, NO_RUN))
        self.assertEqual(tab_verdict(None, "agent", None), (AGENT, NO_RUN), "cake 0.3.4's verdict, no detail")
        self.assertEqual(tab_verdict(None, None, None), (NEVER, NO_RUN))


class CloudBrowserTabOnThePage(two_tabs.TabsCase):
    def test_the_hand_off_from_a_human_tab_to_a_muse_tab_is_marked_between_them(self):
        self.two_tabs()  # a human's tab, then a second tab from 5 s to 65 s
        tab = muse_tab(run("human", 5, 65, 15, 0.08))
        self.con.execute("DELETE FROM segments WHERE session_id=?", (two_tabs.SECOND,))
        self.judged(two_tabs.SECOND, tab["class"], {key: tab[key] for key in judging.DETAIL},
                    runs=[(segment["start"], segment["end"], segment["who"]) for segment in tab["segments"]])
        visit_rows.joined(self.con, two_tabs.VISIT, [(two_tabs.FIRST, "w1"), (two_tabs.SECOND, "w2")])
        detail = self.get(f"/api/session/{two_tabs.VISIT}", "session")
        self.assertEqual((detail["session"]["verdict"], detail["session"]["agent_turns"]), ("agent", "human_agent"))
        self.assertEqual(detail["timeline"]["handoffs"], [{"at_ms": 5 * S, "to": "agent"}])
        self.assertEqual(detail["title"], "A human, then Muse")

    def test_a_thin_tab_with_a_humans_run_then_an_agent_tab_is_a_human_then_the_agent(self):
        self.two_tabs()  # the first tab's timeline: a human's run, 0 to 4 s; the second tab from 5 s
        # the first tab's verdict as a judge would leave it on a made-up behaviour result (a human's run of 3 steps over
        # 4 s, the model unsure): the page's story is tested here; the judge's own write in ATabJudgedAgain below
        thin = verdict.decide(evidence(behavior_result=behavior("unsure", run("human", 0, 4, 3, 0.1))))
        self.assertEqual((thin["class"], thin["human_run"]), (NOT_SURE, RAN))
        self.con.execute("DELETE FROM segments WHERE session_id IN (?, ?)", (two_tabs.FIRST, two_tabs.SECOND))
        self.judged(two_tabs.FIRST, thin["class"], {key: thin[key] for key in judging.DETAIL},
                    runs=[(T0, T0 + 4 * S, "human")])
        self.con.execute("UPDATE segments SET n_actions=3 WHERE session_id=?", (two_tabs.FIRST,))  # its 3 steps
        self.judged(two_tabs.SECOND, AGENT, two_tabs.CLAUDE, runs=[(T0 + 5 * S, T0 + 65 * S, "agent")])
        visit_rows.joined(self.con, two_tabs.VISIT, [(two_tabs.FIRST, "w1"), (two_tabs.SECOND, "w2")])
        detail = self.get(f"/api/session/{two_tabs.VISIT}", "session")
        self.assertEqual((detail["session"]["verdict"], detail["session"]["agent_turns"]), ("agent", "human_agent"))
        self.assertEqual(detail["verdict_tab"], two_tabs.SECOND)
        self.assertEqual(detail["timeline"]["handoffs"], [{"at_ms": 5 * S, "to": "agent"}])
        self.assertEqual(detail["title"], "A human, then Claude in Chrome")


class ATabJudgedAgain(two_tabs.TabsCase):
    """The case of owner list B5 through the judge itself: a tab whose stored verdict is Human + agent is judged again
    and keeps thin evidence with a human's run (three clicks over 4.2 s, the model unsure); beside an agent tab its
    visit stays Human + agent in the visits table, in session-counts and on the session page."""

    def visit_class(self):
        return self.con.execute("SELECT verdict_class FROM visits WHERE id=?", (two_tabs.VISIT,)).fetchone()[0]

    def test_its_visit_stays_human_plus_agent_everywhere(self):
        self.tab(two_tabs.FIRST, T0, "/", pointer_clicks([T0 + 800, T0 + 2900, T0 + 5000]))
        self.tab(two_tabs.SECOND, T0 + 6 * S, "/shop", [two_tabs.click(T0 + 10 * S), two_tabs.click(T0 + 65 * S)])
        self.judged(two_tabs.FIRST, MIXED, runs=[(T0, T0 + 5 * S, "human")])  # as an older judge left it
        self.judged(two_tabs.SECOND, AGENT, two_tabs.CLAUDE, runs=[(T0 + 6 * S, T0 + 65 * S, "agent")])
        visit_rows.joined(self.con, two_tabs.VISIT, [(two_tabs.FIRST, "w1"), (two_tabs.SECOND, "w2")])
        self.con.execute("UPDATE session_web SET browser_session=? WHERE session_id IN (?, ?)",  # their uploads' one,
                         (two_tabs.VISIT, two_tabs.FIRST, two_tabs.SECOND))  # which session-counts joins tabs by
        self.assertEqual(self.visit_class(), MIXED)
        judging.rejudge(self.con, two_tabs.FIRST, T0 + 120 * S)
        self.con.commit()
        cls, detail = self.con.execute("SELECT verdict_class, verdict_detail FROM sessions WHERE id=?",
                                       (two_tabs.FIRST,)).fetchone()
        self.assertEqual((cls, json.loads(detail).get("human_run")), (NOT_SURE, RAN), "its own verdict, kept")
        self.assertEqual(self.visit_class(), MIXED, "merged again after its judgement")
        con = visit_stats.connect_readonly(paths.db_file())
        try:
            across = visit_stats.counts(con, T0 + 3600 * S, zoneinfo.ZoneInfo("UTC"))["all"]["across_tabs"]
        finally:
            con.close()
        self.assertEqual((across["sessions"]["agent_only"], across["sessions"]["human_agent"]), (0, 1))
        page = self.get(f"/api/session/{two_tabs.VISIT}", "session")
        self.assertEqual((page["session"]["verdict"], page["session"]["agent_turns"]), ("agent", "human_agent"))
        self.assertEqual(page["title"], "A human, then Claude in Chrome")
        self.assertEqual(page["timeline"]["handoffs"], [{"at_ms": 6 * S, "to": "agent"}])


class Remerge(unittest.TestCase):
    """remerge() reads the tabs of a visit from the database: the ones that count, and writes the class."""

    def setUp(self):
        cake_home.scratch(self.addCleanup, prefix="cake-visit-verdict-test-")
        self.con = store.db()
        self.addCleanup(self.con.close)
        self.con.execute("INSERT INTO visits(id, joined_by, created_ms) VALUES(?,?,?)", (VISIT, "collector", T0))
        self.tabs = 0

    def tab(self, verdict_class, old_verdict=None, is_test=0, origin="site", detail=None):
        self.tabs += 1
        session_id = f"{self.tabs:032x}"
        self.con.execute("INSERT INTO sessions(id, start_ms, end_ms, verdict_class, verdict, is_test, origin, "
                         "verdict_detail) VALUES(?,?,?,?,?,?,?,?)",
                         (session_id, T0, T0, verdict_class, old_verdict, is_test, origin, detail))
        self.con.execute("INSERT INTO session_web(session_id, tab_id, visit_id) VALUES(?,?,?)",
                         (session_id, session_id, VISIT))
        return session_id

    def written(self):
        return self.con.execute("SELECT verdict_class FROM visits WHERE id=?", (VISIT,)).fetchone()[0]

    def test_the_merged_class_is_written(self):
        self.tab(HUMAN)
        self.tab(AGENT)
        self.assertEqual(visit_verdict.remerge(self.con, VISIT), MIXED)
        self.assertEqual(self.written(), MIXED)

    def test_a_cake_0_3_4_verdict_is_read_where_a_tab_has_no_class(self):
        self.tab(None, "agent")
        self.assertEqual(visit_verdict.remerge(self.con, VISIT), AGENT)

    def test_a_humans_run_in_a_thin_tab_is_read_from_its_stored_verdict(self):
        self.tab(NOT_SURE, "unsure", detail='{"percent": 50, "human_run": true}')
        self.tab(AGENT)
        self.assertEqual(visit_verdict.remerge(self.con, VISIT), MIXED)

    def test_a_thin_tabs_verdict_kept_before_human_run_was_kept_reads_as_none(self):
        self.tab(NOT_SURE, "unsure", detail='{"percent": 50}')
        self.tab(AGENT)
        self.assertEqual(visit_verdict.remerge(self.con, VISIT), AGENT)

    def test_a_self_check_and_an_upload_from_another_site_count_for_nothing(self):
        self.tab(HUMAN, is_test=1)
        self.tab(HUMAN, origin="other")
        self.tab(AGENT)
        self.assertEqual(visit_verdict.remerge(self.con, VISIT), AGENT)

    def test_a_visit_of_self_checks_only_is_no_session(self):
        self.tab(HUMAN, is_test=1)
        self.assertEqual(visit_verdict.remerge(self.con, VISIT), EXCLUDED)

    def test_a_tab_in_no_visit_changes_no_visit(self):
        session_id = self.tab(AGENT)
        self.con.execute("UPDATE session_web SET visit_id=NULL WHERE session_id=?", (session_id,))
        visit_verdict.remerge_tab(self.con, session_id)
        self.assertIsNone(self.written())


class JudgingATabMergesItsVisit(JudgingCase):
    def test_a_tabs_new_verdict_is_merged_into_its_visit(self):
        config.save_user(site_key=KEY, disk_min_free_mb=0, judge_interval_ms=0)
        self.post(visit_batch(0, T0, clicks(4, T0)), T0)
        self.con.execute("INSERT OR IGNORE INTO visits(id, joined_by, created_ms) VALUES(?,?,?)",
                         (VISIT, "collector", T0))
        self.con.execute("UPDATE session_web SET visit_id=? WHERE session_id=?", (VISIT, SID))
        self.con.commit()
        judging.rejudge(self.con, SID, T0)
        tab = self.con.execute("SELECT verdict_class FROM sessions WHERE id=?", (SID,)).fetchone()[0]
        self.assertIsNotNone(tab)
        self.assertEqual(self.con.execute("SELECT verdict_class FROM visits WHERE id=?", (VISIT,)).fetchone()[0], tab)


if __name__ == "__main__":
    unittest.main()
