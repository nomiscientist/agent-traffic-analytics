"""A session's likely intent kept on its visits row (agentcake/visit_intent.py), and where the API gives it.

    python3 -I -m unittest discover -s tests -p test_visit_intent.py -v      (from the AgentCake folder)

Tab sessions are recorded through collect as cake.js sends them and given the verdicts a judge leaves (judging is held
still, as in test_api_tabs.py). The session page gives the intent and keeps it on the session's row with what it rests
on; it is computed again only when that changes: a new upload, a tab judged again, new shop settings. A maintenance
round computes the ones that are missing or stale, newest first, letting the requests being answered end first
before each, as the round of active times does (test_visit_time_round.py); one it cannot read keeps what it had and
waits for a change. The session list shows what is kept (null: not computed yet), filters by it and counts each
intent; Top agents (/api/web's agents) can count one intent's sessions. No verdict changes, and the intent's rules
are no part of the judge: new ones (an upgrade that changes only a threshold) judge no session again, and every
session's intent is found again under them.
How a write makes it stale: test_visit_intent_changes.py.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import visit_rows  # noqa: E402
from test_api_tabs import (CLAUDE, FIRST, SECOND, SHOP, T0, THIRD, VISIT, TabsCase, click,  # noqa: E402
                           page_record, replay_events)
from test_judging import CHROME, KEY, S  # noqa: E402
from api_client import Client  # noqa: E402
from request_answered import WHILE_S, kept_meanwhile, past_a_request, told, while_answered  # noqa: E402
from agentcake import config, datafiles, intent, judging, paths, store, visit_intent, visit_time  # noqa: E402

ON_OPEN = judging.on_open  # the judge's own: TabsCase holds the verdicts still in each test
OTHER_VISIT = "e" * 32
BOT_VISIT, LATE_VISIT = "d" * 32, "9" * 32
LATE_TAB = "8" * 32
KEYS = ("shopping", "quick_visit", "collecting", "comparing", "login", "browsing")
VERDICT_COLUMNS = "id, verdict_class, verdict_detail, judged_ms, model_version, reasons, layers, confidence, agent_name"


def typed(t):
    """Text typed into a field (cake.js raw input: the input type and the length, never the text)."""
    return {"t": t, "ty": "input", "it": "insertText", "ic": 0, "len": 5, "tr": 1, "s": "#signin input"}


class IntentCase(TabsCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(visit_intent, "_failed", {}, create=True)  # what a round could not read: none yet
        patcher.start()
        self.addCleanup(patcher.stop)

    def view(self, sid, n, t, path, raw=(), received=None):
        """Page load n of tab session sid, opened at t on path, with its raw input, received at t or at received."""
        self.post({"v": 1, "k": KEY, "s": sid, "pv": sid[:16] + f"{n:016d}", "seq": 0, "t": t, "u": SHOP + path,
                   "why": "timer", "ua": CHROME, "wd": False, "e": replay_events(t, path), "r": list(raw),
                   "x": [page_record(t, path)]}, t if received is None else received)

    def shop_visit(self, sid=FIRST, visit=VISIT, start=T0):
        """An agent opens the shop and then the cart, clicking once on each: one tab, one session."""
        self.view(sid, 1, start, "/", [click(start + S)])
        self.view(sid, 2, start + 2 * S, "/cart", [click(start + 3 * S)])
        self.judged(sid, "agent", CLAUDE, runs=[(start, start + 3 * S, "agent")])
        visit_rows.joined(self.con, visit, [(sid, "w1")])

    def about_visit(self, sid=SECOND, visit=OTHER_VISIT, start=T0 + 3600 * S):
        """An agent opens the shop and its About page: Browsing."""
        self.view(sid, 1, start, "/", [click(start + S)])
        self.view(sid, 2, start + 2 * S, "/about", [click(start + 3 * S)])
        self.judged(sid, "agent", CLAUDE, runs=[(start, start + 3 * S, "agent")])
        visit_rows.joined(self.con, visit, [(sid, "w1")])

    def bot_shop_visit(self, sid=THIRD, visit=BOT_VISIT, start=T0 + 5400 * S):
        """A Script bot opens the shop and then the cart: Shopping too."""
        self.view(sid, 1, start, "/", [click(start + S)])
        self.view(sid, 2, start + 2 * S, "/cart", [click(start + 3 * S)])
        self.judged(sid, "bot", {"display_name": "HeadlessChrome", "category": "automated-browser"},
                    runs=[(start, start + 3 * S, "agent")])
        visit_rows.joined(self.con, visit, [(sid, "w1")])

    def kept(self, visit=VISIT):
        return self.con.execute("SELECT intent FROM visits WHERE id=?", (visit,)).fetchone()[0]

    def texts(self, body):
        return [reason["text"] for reason in body["intent"]["reasons"]]


class TheSessionPage(IntentCase):
    def test_it_gives_the_likely_intent_and_keeps_it_on_the_sessions_row(self):
        self.shop_visit()
        body = self.get(f"/api/session/{VISIT}", "session")
        self.assertEqual((body["intent"]["key"], body["intent"]["label"]), ("shopping", "Shopping"))
        self.assertEqual(self.texts(body)[0], "Opened the cart (/cart). Didn't reach checkout.")
        self.assertTrue(body["intent"]["guessed"], "no shop setting names the cart: it is guessed")
        self.assertEqual(self.kept(), "shopping")
        self.assertEqual(body["session"]["intent"], {"key": "shopping", "label": "Shopping"}, "one value on a page")

    def test_the_shop_settings_name_the_pages(self):
        # "Opened the cart. Didn't reach checkout." rests on the cart and checkout pages: both named, none is guessed
        config.save_user(shop_cart_paths="/cart", shop_checkout_paths="/checkout")
        self.shop_visit()
        self.assertFalse(self.get(f"/api/session/{VISIT}", "session")["intent"]["guessed"])

    def test_it_is_computed_once_while_nothing_it_rests_on_changes(self):
        self.shop_visit()
        with mock.patch.object(intent, "decide", wraps=intent.decide) as decided:
            first = self.get(f"/api/session/{VISIT}", "session")["intent"]
            second = self.get(f"/api/session/{VISIT}", "session")["intent"]
        self.assertEqual((decided.call_count, first), (1, second))

    def test_none_found_is_kept_and_computed_once_too(self):
        """No intent fits (intent.decide gives None): kept as none, the next open reads it as kept, not again over all
        the tabs, nor writes the same none again (review-065: every open computed it)."""
        self.shop_visit()
        with mock.patch.object(intent, "decide", return_value=None) as decided:
            first = self.get(f"/api/session/{VISIT}", "session")["intent"]
            second = self.get(f"/api/session/{VISIT}", "session")["intent"]
        self.assertEqual((decided.call_count, first, second), (1, None, None))

    def test_new_shop_settings_make_it_stale(self):
        self.shop_visit()
        self.assertEqual(self.get(f"/api/session/{VISIT}", "session")["intent"]["key"], "shopping")
        config.save_user(shop_cart_paths="/basket")  # the owner's cart is /basket: /cart is no cart page here
        self.assertEqual(self.get(f"/api/session/{VISIT}", "session")["intent"]["key"], "browsing")

    def test_a_tab_judged_again_makes_it_stale(self):
        self.shop_visit()
        self.get(f"/api/session/{VISIT}", "session")
        # judged again as Human + agent: the person clicked on the home page, the agent on the cart
        self.con.execute("DELETE FROM segments WHERE session_id=?", (FIRST,))
        self.con.execute("UPDATE sessions SET judged_ms=judged_ms + 1000 WHERE id=?", (FIRST,))
        self.judged(FIRST, "mixed", CLAUDE, runs=[(T0, T0 + 1.5 * S, "human"), (T0 + 1.5 * S, T0 + 3 * S, "agent")])
        self.con.execute("UPDATE sessions SET judged_ms=judged_ms + 1000 WHERE id=?", (FIRST,))
        self.con.commit()
        visit_rows.refreshed(self.con)
        body = self.get(f"/api/session/{VISIT}", "session")
        self.assertEqual(self.texts(body)[0], "The human opened the cart (/cart). Didn't reach checkout.")

    def test_a_new_upload_makes_it_stale(self):
        self.shop_visit()
        self.get(f"/api/session/{VISIT}", "session")
        self.view(FIRST, 3, T0 + 5 * S, "/checkout")
        body = self.get(f"/api/session/{VISIT}", "session")
        self.assertEqual(self.texts(body)[0], "Reached checkout (/checkout). Didn't open the order page.")

    def test_it_changes_no_verdict(self):
        self.shop_visit()
        before = self.con.execute(f"SELECT {VERDICT_COLUMNS} FROM sessions ORDER BY id").fetchall()
        visits_before = self.con.execute("SELECT id, verdict_class FROM visits ORDER BY id").fetchall()
        self.get(f"/api/session/{VISIT}", "session")
        visit_intent.refresh(time.monotonic() + 60)
        self.assertEqual(self.con.execute(f"SELECT {VERDICT_COLUMNS} FROM sessions ORDER BY id").fetchall(), before)
        self.assertEqual(self.con.execute("SELECT id, verdict_class FROM visits ORDER BY id").fetchall(), visits_before)

    def test_a_tab_session_in_no_visit_yet_gets_one_on_its_page_and_no_row(self):
        self.view(FIRST, 1, T0, "/", [click(T0 + S)])
        self.view(FIRST, 2, T0 + 2 * S, "/cart")
        self.judged(FIRST, "agent", CLAUDE, runs=[(T0, T0 + S, "agent")])
        # recorded before 0.6.2 and not placed yet: as test_api_tabs.py makes one
        self.con.execute("DELETE FROM visits WHERE id IN (SELECT visit_id FROM session_web WHERE session_id=?)", (FIRST,))
        self.con.execute("UPDATE session_web SET visit_id=NULL WHERE session_id=?", (FIRST,))
        self.con.commit()
        self.assertEqual(self.get(f"/api/session/{FIRST}", "session")["intent"]["key"], "shopping")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM visits").fetchone()[0], 0)

    def test_a_human_and_agent_session_of_two_tabs_says_who_took_each_step(self):
        self.view(FIRST, 1, T0, "/", [click(T0 + S)])
        self.view(SECOND, 1, T0 + 2 * S, "/cart", [click(T0 + 3 * S)])
        self.view(SECOND, 2, T0 + 4 * S, "/checkout", [click(T0 + 5 * S)])
        self.judged(FIRST, "human", runs=[(T0, T0 + S, "human")])
        self.judged(SECOND, "agent", CLAUDE, runs=[(T0 + 2 * S, T0 + 5 * S, "agent")])
        visit_rows.joined(self.con, VISIT, [(FIRST, "w1"), (SECOND, "w2")])
        body = self.get(f"/api/session/{VISIT}", "session")
        self.assertEqual(body["session"]["agent_turns"], "human_agent")
        self.assertEqual(self.texts(body)[:2], ["The human opened the cart (/cart).",
                                                "The agent reached checkout (/checkout). Didn't open the order page."])

    def test_typing_on_a_sign_in_page_is_login_each_action_read_on_its_own_page(self):
        self.view(FIRST, 1, T0, "/", [click(T0 + S)])
        self.view(FIRST, 2, T0 + 2 * S, "/login", [typed(T0 + 3 * S)])
        self.judged(FIRST, "agent", CLAUDE, runs=[(T0, T0 + 3 * S, "agent")])
        visit_rows.joined(self.con, VISIT, [(FIRST, "w1")])
        body = self.get(f"/api/session/{VISIT}", "session")
        self.assertEqual((body["intent"]["key"], body["intent"]["guessed"]), ("login", True))
        self.assertEqual(self.texts(body)[0], "Typed on a sign-in page (/login).")


class TheRound(IntentCase):
    def test_a_round_computes_the_missing_ones_newest_first_one_at_least_when_time_is_up(self):
        self.shop_visit()
        self.about_visit()
        self.assertEqual(visit_intent.refresh(time.monotonic() - 1), 1)
        self.assertEqual((self.kept(OTHER_VISIT), self.kept(VISIT)), ("browsing", None), "the newest first")
        self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 1)
        self.assertEqual(self.kept(VISIT), "shopping")
        self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 0, "nothing is stale any more")

    def test_a_round_lets_a_request_being_answered_end_before_it_computes_a_session(self):
        """As a loop's judgements do (store.in_turn): a page asked meanwhile waits for one session's intent at most."""
        self.shop_visit()
        self.about_visit()
        meanwhile, computed = while_answered(self, visit_intent, lambda: visit_intent.refresh(time.monotonic() + 60))
        self.assertEqual((meanwhile, computed), (0, 2))

    def test_a_round_waits_for_a_request_until_its_deadline_at_most(self):
        """A request that goes on past the round's deadline holds it up no longer: the round computes its first session
        then, as one past its deadline does, and leaves the other to the next round."""
        self.shop_visit()
        self.about_visit()
        refresh = (lambda: visit_intent.refresh(time.monotonic() + WHILE_S))
        self.assertEqual(past_a_request(self, visit_intent, refresh, reads=1), (1, 1))

    def test_a_round_run_within_a_request_waits_for_no_other_request(self):
        self.shop_visit()
        self.about_visit()
        refresh = (lambda: visit_intent.refresh(time.monotonic() + 60))
        self.assertEqual(past_a_request(self, visit_intent, refresh, reads=2, within_a_request=True), (2, 2))

    def test_a_request_the_round_waits_for_is_told_a_loop_in_turn_may_take_the_lock_first(self):
        """As for the round of active times (test_visit_time_round.py)."""
        self.shop_visit()
        self.about_visit()
        self.assertEqual(told(self, lambda: visit_intent.refresh(time.monotonic() + 60)), ([True], 2))

    def test_a_session_a_page_kept_while_the_round_waited_for_it_is_not_computed_again(self):
        """The round reads each session's kept intent again after its wait: the page it waited for may have kept it."""
        self.shop_visit()
        self.about_visit()  # the newest, which the round waits before
        revision = self.con.execute("SELECT intent_rev FROM visits WHERE id=?", (OTHER_VISIT,)).fetchone()[0]
        start = visit_intent._settings()[1]
        found = {"key": "shopping", "reasons": [], "guessed": False}  # an intent this session has not: the page's

        with mock.patch.object(visit_intent, "_decide", wraps=visit_intent._decide) as computed:
            keep = (lambda: visit_intent._keep(OTHER_VISIT, revision, start, found))
            self.assertEqual(kept_meanwhile(self, lambda: visit_intent.refresh(time.monotonic() + 60), keep), 1)
        self.assertEqual((computed.call_count, self.kept(OTHER_VISIT), self.kept()), (1, "shopping", "shopping"))

    def test_a_session_it_cannot_read_keeps_what_it_had_and_is_not_tried_again_until_it_changes(self):
        self.about_visit(visit=VISIT)
        visit_intent.refresh(time.monotonic() + 60)
        self.view(SECOND, 3, T0 + 3605 * S, "/cart")
        with mock.patch.object(visit_intent, "facts", side_effect=ValueError("a verdict detail that is no text")), \
                mock.patch("traceback.print_exc"):
            self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 1)
        self.assertEqual(self.kept(), "browsing", "what it had stays, and the list still counts it")
        self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 0, "not tried again")
        # judged again into another verdict (a verdict judged the same again changes nothing it rests on)
        self.con.execute("UPDATE sessions SET judged_ms=judged_ms + 1000, confidence='medium' WHERE id=?", (SECOND,))
        self.con.commit()
        self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 1, "tried again once it changed")
        self.assertEqual(self.kept(), "shopping")

    def test_new_settings_make_every_intent_stale(self):
        self.shop_visit()
        self.about_visit()
        visit_intent.refresh(time.monotonic() + 60)
        config.save_user(shop_cart_paths="/basket")
        self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 2)
        self.assertEqual(self.kept(VISIT), "browsing")

    def test_another_build_of_the_same_version_finds_every_intent_again(self):
        """A release's candidates share a version, and so does a checkout being edited, while any module an intent
        rests on may change between them: what a kept intent rests on holds the fingerprint of AgentCake's files."""
        self.shop_visit()
        self.about_visit()
        visit_intent.refresh(time.monotonic() + 60)
        self.addCleanup(started_again)
        with mock.patch.object(visit_time, "basis", return_value="0" * visit_time.BASIS_CHARS):  # its files changed
            started_again()
            self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 2, "found again under the other build")
            self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 0, "and kept under it")

    def test_the_upkeep_round_computes_them(self):
        from agentcake import maintenance
        from test_maintenance import Probes
        self.shop_visit()
        maintenance.Upkeep(probes=Probes(ac=False)).tick(T0 + 7200 * S)
        self.assertEqual(self.kept(), "shopping")


class TheList(IntentCase):
    def test_a_row_shows_the_kept_intent_and_null_before_it_is_computed(self):
        self.shop_visit()
        self.assertIsNone(self.get("/api/sessions", "sessions")["results"][0]["intent"])
        visit_intent.refresh(time.monotonic() + 60)
        self.assertEqual(self.get("/api/sessions", "sessions")["results"][0]["intent"],
                         {"key": "shopping", "label": "Shopping"})

    def test_it_filters_by_intent_and_counts_each_under_the_other_filters(self):
        self.shop_visit()
        self.about_visit()
        visit_intent.refresh(time.monotonic() + 60)
        listed = self.get("/api/sessions", "sessions", intent="shopping")
        self.assertEqual([row["id"] for row in listed["results"]], [VISIT])
        self.assertEqual((listed["total"], listed["counts"]["all"]), (1, 1))
        self.assertEqual(listed["intent_counts"], {**dict.fromkeys(KEYS, 0), "shopping": 1, "browsing": 1})
        self.assertEqual(self.get("/api/sessions", "sessions", verdict="human")["intent_counts"],
                         dict.fromkeys(KEYS, 0))

    def test_an_unknown_intent_is_refused(self):
        self.assertEqual(Client().get("/api/sessions", intent="buying").status, 400)
        self.assertEqual(Client().get("/api/web", intent="buying").status, 400)

    def test_top_agents_count_one_intents_sessions(self):
        # Top agents draws /api/web's agents: with an intent, only that intent's Agent sessions count, never a Script
        # bot's with the same intent (named as agents are) or one whose intent isn't computed yet; the rest of the
        # answer is every session's in the range
        self.shop_visit()
        self.about_visit()
        self.bot_shop_visit()
        visit_intent.refresh(time.monotonic() + 60)
        self.assertEqual(self.kept(BOT_VISIT), "shopping")
        self.shop_visit(LATE_TAB, LATE_VISIT, T0 + 7200 * S)
        self.assertIsNone(self.kept(LATE_VISIT))
        everything = self.get("/api/web", "web", range="all")
        shopping = self.get("/api/web", "web", range="all", intent="shopping")
        self.assertEqual([(agent["label"], agent["sessions"]) for agent in everything["agents"]],
                         [("Claude in Chrome", 3)])
        self.assertEqual([(agent["label"], agent["sessions"], agent["page_views"]) for agent in shopping["agents"]],
                         [("Claude in Chrome", 1, 2)])
        self.assertEqual({**shopping, "agents": everything["agents"]}, everything)
        self.assertEqual(self.get("/api/web", "web", range="all", intent="login")["agents"], [])


class TheJudge(unittest.TestCase):
    def test_the_likely_intents_rules_are_no_part_of_it(self):
        # intent.py reads them to say what a session came to do: no verdict, name or percent depends on them
        self.assertNotIn(intent.RULES_FILE, judging.model_files(os.path.dirname(judging.__file__)))
        root = tempfile.mkdtemp(prefix="cake-judge-")
        self.addCleanup(shutil.rmtree, root)
        os.makedirs(os.path.join(root, "data"))
        for name, text in (("judging.py", "judge"), ("data/verdict.json", "{}"), (intent.RULES_FILE, "{}")):
            with open(os.path.join(root, name), "w", encoding="utf-8") as handle:
                handle.write(text)
        first = judging.fingerprint(root)
        with open(os.path.join(root, intent.RULES_FILE), "w", encoding="utf-8") as handle:
            handle.write('{"thresholds": {"product_pages": 4}}')
        self.assertEqual(judging.fingerprint(root), first, "new intent rules judge no session again")


class NewIntentRules(IntentCase):
    def test_a_new_threshold_judges_no_session_again_and_the_intent_follows_it(self):
        # AgentCake starts again with only a threshold in data/intent.json changed. Its files are a copy here: the
        # judge's (its version is their fingerprint) and the intent's rules
        root = tempfile.mkdtemp(prefix="cake-package-")
        self.addCleanup(shutil.rmtree, root)
        for name in judging.model_files(paths.PACKAGE_DIR) + [intent.RULES_FILE]:
            os.makedirs(os.path.dirname(os.path.join(root, name)), exist_ok=True)
            shutil.copyfile(os.path.join(paths.PACKAGE_DIR, name), os.path.join(root, name))
        self.addCleanup(started_again)  # the package's own files again
        with mock.patch.object(paths, "PACKAGE_DIR", root), mock.patch.object(judging, "on_open", ON_OPEN):
            started_again()
            self.view(FIRST, 1, T0, "/product/a", [click(T0 + S)])
            self.view(FIRST, 2, T0 + 2 * S, "/product/b", [click(T0 + 3 * S)])
            self.judged(FIRST, "human", runs=[(T0, T0 + 3 * S, "human")])
            self.con.execute("UPDATE sessions SET model_version=? WHERE id=?", (judging.model_version(), FIRST))
            self.con.commit()  # judged by this judge
            visit_rows.joined(self.con, VISIT, [(FIRST, "w1")])
            self.assertEqual(self.get(f"/api/session/{VISIT}", "session")["intent"]["key"], "browsing")
            verdicts = self.con.execute(f"SELECT {VERDICT_COLUMNS} FROM sessions ORDER BY id").fetchall()
            rules = json.loads(datafiles.read(intent.RULES_FILE))
            rules["thresholds"]["product_pages"] = 2  # two product pages are a comparison now
            with open(os.path.join(root, intent.RULES_FILE), "w", encoding="utf-8") as handle:
                json.dump(rules, handle)
            started_again()
            self.assertEqual(visit_intent.refresh(time.monotonic() + 60), 1, "a round finds it again")
            self.assertEqual(self.kept(), "comparing")
            self.assertEqual(self.get(f"/api/session/{VISIT}", "session")["intent"]["key"], "comparing")
            self.assertEqual(self.con.execute(f"SELECT {VERDICT_COLUMNS} FROM sessions ORDER BY id").fetchall(),
                             verdicts, "the judge is the one it was: no session is judged again")


def started_again():
    """What AgentCake reads once after it starts: the judge's version, the data files, the fingerprint of its files,
    the intent rules' version."""
    for cached in (judging.model_version, datafiles.load, visit_time.basis, visit_intent._version):
        cached.cache_clear()


if __name__ == "__main__":
    unittest.main()
