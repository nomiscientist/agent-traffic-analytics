"""Cloudflare Browser Run in the verdict: a tool anyone runs (an automated browser in the lists) whose browser a person
can act in too, through its Live View (verdict.json "mixed" "person_can_act"; agentcake/detect/attribute.py).

    python3 -I -m unittest discover -s tests -p test_verdict_browser_run.py -v      (from the repository root)

Whichever evidence names it (its page rule, its signature, its User-Agent, navigator.platform or a Signature-Agent
header alone), the session is classed the same way: Human + agent with a long enough human run, as for any named agent,
else an Agent, named Cloudflare Browser Run in the Automated browser row, even in a browser people also use by hand (an
AI app's own browser) that its User-Agent names. A hard automation trace and a forged signature still keep it an Agent
whatever the behaviour; any other tool anyone runs, declared when nothing else names the session, still only says that
the browser is automated; Muse keeps its hand-off rule beside it.
"""
import copy, os, sys, unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

from verdict_cases import (AGENT_RUN, ANTIGRAVITY, CHROME_LINUX, HEADLESS, HUMAN_RUN, behavior, declared,  # noqa: E402
                           evidence, forged, hit, run, too_little, verified)
from agentcake.detect import attribute, lists, verdict, verdict_identity  # noqa: E402

BROWSER_RUN = "cloudflare-browser-run"
SIGNER = "web-bot-auth.cloudflare-browser-rendering-085.workers.dev"
LINUX = "Linux x86_64"
# the User-Agent its list entry matches (prefix Kitesurf/). A page whose navigator reports it also hits its page rule,
# so declared alone it stands for a request's User-Agent (the server's) or a page whose environment wasn't recorded
KITESURF = "Kitesurf/1.0"
HUMANLIKE = "behavior.humanlike-cloud-agent"
TAKEOVER = (AGENT_RUN, run("human", 61, 120, 15, 0.08))  # the code acts, then a person takes over its Live View
NAMING = {  # each piece of evidence that names Cloudflare Browser Run, alone
    "navigator.platform": lambda: dict(uas=CHROME_LINUX, platform="Cloudflare Workers"),
    "User-Agent": lambda: dict(uas=KITESURF, platform=LINUX),
    "the server's User-Agent": lambda: dict(uas={"page": [CHROME_LINUX], "collector": [CHROME_LINUX],
                                                 "server": [KITESURF]}, platform=LINUX),
    "page rule": lambda: dict(uas=CHROME_LINUX, platform=LINUX, hits=[hit("env.product.cloudflare-browser-run")]),
    "signature": lambda: dict(uas=CHROME_LINUX, platform=LINUX, signatures={"collector": verified(SIGNER)}),
    "Signature-Agent": lambda: dict(uas=CHROME_LINUX, platform=LINUX,  # the header, with no key to check it with
                                    signatures={"collector": declared(SIGNER)}),
}
DECLARING = ("navigator.platform", "User-Agent", "the server's User-Agent", "Signature-Agent")
BESIDE_A_BROWSER = [naming for naming in NAMING if naming != "User-Agent"]  # its own User-Agent leaves no room for one
SURE = {"signature": "certain"}  # how sure an Agent is: likely for the others (verdict.json "confidence")
PERCENT = {"page rule": 99, "signature": 99}  # the agent's chance: 90 for a declaration, which rule 9 never recasts


def ids(result):
    return [r["id"] for r in result["reasons"]]


def in_a_browser(naming, user_agent):
    """The User-Agents of a session named this way whose page is open in the browser this User-Agent names."""
    uas = NAMING[naming]()["uas"]
    return dict(uas, page=[user_agent], collector=[user_agent]) if isinstance(uas, dict) else user_agent


def judged(naming, behavior_result, settings=None, **more):
    """The verdict of a session named by this evidence (more replaces what it gives), with this behaviour result."""
    return verdict.decide(evidence(behavior_result=behavior_result, **dict(NAMING[naming](), **more)), settings)


class BrowserRunAgreesWithItself(unittest.TestCase):
    """No evidence that names Cloudflare Browser Run overrules behaviour: its page rule, its signature, its User-Agent,
    navigator.platform and Signature-Agent give one class, for every behaviour."""

    def test_the_evidence_that_names_it_never_changes_the_class(self):
        readings = {"human": behavior("human", HUMAN_RUN), "takeover": behavior("agent", *TAKEOVER),
                    "agent": behavior("agent", AGENT_RUN), "unsure": behavior("unsure", run("human", 0, 3, 3, 0.3)),
                    "no behaviour": None, "too little": too_little()}
        for label, reading in readings.items():
            with self.subTest(label):
                found = {naming: (result["class"], result["name"], result["row"], len(result["handoffs"]),
                                  result["layers"]["behavior"]["state"])
                         for naming, result in ((naming, judged(naming, copy.deepcopy(reading))) for naming in NAMING)}
                self.assertEqual(len(set(found.values())), 1, found)

    def test_human_looking_actions_are_human_plus_agent_whatever_names_it(self):
        for naming in NAMING:
            with self.subTest(naming):
                result = judged(naming, behavior("human", HUMAN_RUN))
                self.assertEqual((result["class"], result["name"], result["row"], result["handoffs"]),
                                 ("mixed", BROWSER_RUN, "automated", []))
                self.assertEqual((result["confidence"], result["percent"]), ("possible", PERCENT.get(naming, 90)))
                self.assertEqual(result["layers"]["behavior"]["state"], "human")  # what behaviour saw
                self.assertNotIn("behavior.overruled", ids(result))
                self.assertNotIn(HUMANLIKE, ids(result))

    def test_a_person_taking_over_through_its_live_view_shows_the_hand_off_whatever_names_it(self):
        for naming in NAMING:
            with self.subTest(naming):
                result = judged(naming, behavior("agent", *TAKEOVER))
                self.assertEqual((result["class"], result["name"], result["confidence"]),
                                 ("mixed", BROWSER_RUN, "possible"))
                self.assertEqual([h["to"] for h in result["handoffs"]], ["human"])
                self.assertIn("behavior.handoff", ids(result))

    def test_a_short_human_run_that_still_counts_is_human_plus_agent_whatever_names_it(self):
        for naming in NAMING:
            with self.subTest(naming):
                result = judged(naming, behavior("unsure", run("human", 0, 3, 3, 0.3)))  # 3 actions over 3 s
                self.assertEqual((result["class"], result["name"], result["confidence"]),
                                 ("mixed", BROWSER_RUN, "possible"))

    def test_code_acting_alone_is_an_agent_as_sure_as_its_evidence(self):
        for naming in NAMING:
            with self.subTest(naming):
                result = judged(naming, behavior("agent", AGENT_RUN))
                self.assertEqual((result["class"], result["name"], result["row"], result["confidence"]),
                                 ("agent", BROWSER_RUN, "automated", SURE.get(naming, "likely")))

    def test_without_behaviour_to_read_it_is_an_agent_as_sure_as_its_evidence(self):
        for naming in NAMING:
            for label, reading in (("no behaviour", None), ("too little", too_little())):
                with self.subTest(naming, behaviour=label):
                    result = judged(naming, reading)
                    self.assertEqual((result["class"], result["name"], result["confidence"], result["percent"]),
                                     ("agent", BROWSER_RUN, SURE.get(naming, "likely"), PERCENT.get(naming, 90)))
                    self.assertNotIn("behavior.overruled", ids(result))

    def test_in_a_browser_people_also_use_by_hand_it_names_the_session_whatever_names_it(self):
        readings = (("human", behavior("human", HUMAN_RUN), [], "mixed"), ("agent", behavior("agent", AGENT_RUN), [],
                    "agent"), ("webdriver", behavior("human", HUMAN_RUN), [hit("env.auto.webdriver")], "agent"))
        for naming in BESIDE_A_BROWSER:
            for label, reading, traces, cls in readings:
                with self.subTest(naming, behaviour=label):
                    result = judged(naming, copy.deepcopy(reading), uas=in_a_browser(naming, ANTIGRAVITY),
                                    hits=traces + NAMING[naming]().get("hits", []))
                    self.assertEqual((result["class"], result["name"], result["row"]), (cls, BROWSER_RUN, "automated"))
                    self.assertIn("name.outranked", ids(result))  # the browser's own name, as beside its page rule
        alone = verdict.decide(evidence(uas=ANTIGRAVITY, platform=LINUX, behavior_result=behavior("agent", AGENT_RUN)))
        self.assertEqual((alone["class"], alone["name"], alone["row"]), ("agent", "antigravity-browser", "ai"))

    def test_a_human_run_too_short_to_count_leaves_it_an_agent_and_says_why(self):
        for naming in NAMING:
            with self.subTest(naming):
                result = judged(naming, behavior("human", run("human", 0, 2, 2, 0.08)))  # 2 actions: no side
                self.assertEqual((result["class"], result["name"]), ("agent", BROWSER_RUN))
                self.assertIn("behavior.short-run", ids(result))
                self.assertNotIn("behavior.overruled", ids(result))  # behaviour decided it, not a trace


class WhatStillOverrulesIt(unittest.TestCase):
    """Hard automation traces and impersonation keep a Browser Run session an Agent, whichever evidence names it."""

    def test_an_automation_trace_beside_it_still_overrules_a_human_run(self):
        for naming in NAMING:
            with self.subTest(naming):
                result = judged(naming, behavior("human", HUMAN_RUN),
                                hits=[hit("env.auto.webdriver")] + NAMING[naming]().get("hits", []))
                self.assertEqual((result["class"], result["name"], result["row"]), ("agent", BROWSER_RUN, "automated"))
                self.assertIn("behavior.overruled", ids(result))

    def test_a_forged_signature_beside_it_is_impersonation_that_behaviour_never_overturns(self):
        cases = {(naming, signer): {"collector": forged(signer)} for naming in ("navigator.platform", "User-Agent",
                                                                               "the server's User-Agent")
                 for signer in (SIGNER, "chatgpt.com")}
        cases[("signature", SIGNER)] = {"collector": forged(SIGNER)}  # its own signature, forged
        # the header on one half, a forged signature on the other: a session's one signature read is the forged one
        cases.update({("Signature-Agent", signer): {"collector": declared(SIGNER), "server": forged(signer)}
                      for signer in (SIGNER, "chatgpt.com")})
        for (naming, signer), signatures in cases.items():
            with self.subTest(naming, signer=signer):
                result = judged(naming, behavior("human", HUMAN_RUN), signatures=signatures)
                self.assertEqual((result["class"], result["row"]), ("agent", "automated"))
                self.assertIn("verify.signature-forged", ids(result))
                self.assertIn("behavior.overruled", ids(result))
                named = None if (naming, signer) == ("Signature-Agent", "chatgpt.com") else BROWSER_RUN
                self.assertEqual(result["name"], named)  # the forged one is read, so the header names nothing

    def test_an_impersonated_session_names_no_tool_for_the_class(self):
        settings, lists_ = verdict.load_settings(), lists.current()
        for naming in ("navigator.platform", "User-Agent"):
            with self.subTest(naming):
                honest = verdict_identity.identify(evidence(**NAMING[naming]()), lists_, settings)
                self.assertEqual(attribute.strong_name(honest, (), lists_, settings["mixed"])["id"], BROWSER_RUN)
                lying = verdict_identity.identify(evidence(**dict(NAMING[naming](),
                                                                  signatures={"collector": forged(SIGNER)})),
                                                  lists_, settings)
                self.assertEqual(([e["id"] for e in lying.generic], lying.status), ([BROWSER_RUN], "impersonation"))
                self.assertIsNone(attribute.strong_name(lying, (), lists_, settings["mixed"]))


class OnlyTheToolsATableLists(unittest.TestCase):
    """verdict.json "mixed" "person_can_act" decides, not the kind: any other tool anyone runs, declared when nothing
    else names the session, still only says that the browser is automated."""

    def test_another_tool_anyone_runs_still_says_only_that_the_browser_is_automated(self):
        for user_agent in (HEADLESS, "Mozilla/5.0 (X11; Linux x86_64) Playwright/1.49", "Lightpanda/1.0", "curl/8.4.0"):
            with self.subTest(user_agent):
                result = verdict.decide(evidence(uas=user_agent, platform=LINUX,
                                                 behavior_result=behavior("human", HUMAN_RUN)))
                self.assertEqual((result["class"], result["row"]), ("agent", "automated"))
                self.assertIn("behavior.overruled", ids(result))

    def test_beside_another_tool_anyone_runs_it_still_names_the_session(self):
        human = judged("navigator.platform", behavior("human", HUMAN_RUN), uas=HEADLESS)
        self.assertEqual((human["class"], human["name"], human["row"]), ("mixed", BROWSER_RUN, "automated"))
        agent = judged("navigator.platform", behavior("agent", AGENT_RUN), uas=HEADLESS)
        self.assertEqual((agent["class"], agent["name"]), ("agent", BROWSER_RUN))

    def test_the_table_not_the_kind_decides(self):
        other = copy.deepcopy(verdict.load_settings())
        other["mixed"]["person_can_act"] = {"lightpanda": "a stand-in for this test"}
        run_alone = judged("navigator.platform", behavior("human", HUMAN_RUN), other)
        self.assertEqual((run_alone["class"], run_alone["row"]), ("agent", "automated"))
        self.assertIn("behavior.overruled", ids(run_alone))
        listed = judged("User-Agent", behavior("human", HUMAN_RUN), other, uas="Lightpanda/1.0")
        self.assertEqual((listed["class"], listed["name"]), ("mixed", "lightpanda"))

    def test_with_two_listed_tools_declared_it_is_still_human_plus_agent(self):
        both = copy.deepcopy(verdict.load_settings())
        both["mixed"]["person_can_act"]["lightpanda"] = "a stand-in for this test"
        result = judged("navigator.platform", behavior("human", HUMAN_RUN), both, uas="Lightpanda/1.0")
        self.assertEqual((result["class"], result["row"]), ("mixed", "automated"))
        self.assertNotIn("behavior.overruled", ids(result))

    def test_its_table_lists_only_tools_anyone_runs_none_with_its_own_cloud_browser(self):
        rule, lists_ = verdict.load_settings()["mixed"], lists.current()
        self.assertEqual(sorted(rule["person_can_act"]), [BROWSER_RUN])
        for list_id, why in rule["person_can_act"].items():
            with self.subTest(list_id):
                self.assertTrue(why.strip())
                self.assertTrue(verdict_identity._is_generic(lists_.name(list_id)))
                self.assertNotIn(list_id, rule["handoff_only"])  # a person acts there, not only by taking over


class MuseBesideIt(unittest.TestCase):
    """Muse drives its own cloud browser (verdict.json "mixed" "handoff_only"): its rule outranks a Browser Run
    declaration, and its human-looking actions stay Muse's; a trace that only names Muse names no class."""

    def test_muses_rule_keeps_its_hand_off_rule(self):
        for naming in ("navigator.platform", "the server's User-Agent"):
            with self.subTest(naming):
                result = judged(naming, behavior("human", HUMAN_RUN), hits=[hit("env.product.muse")])
                self.assertEqual((result["class"], result["name"], result["row"]), ("agent", "muse", "ai"))
                self.assertIn(HUMANLIKE, ids(result))

    def test_a_trace_that_only_names_muse_leaves_it_browser_runs(self):
        result = judged("navigator.platform", behavior("human", HUMAN_RUN), hits=[hit("env.ext.muse-overlay-host")])
        self.assertEqual((result["class"], result["name"]), ("mixed", BROWSER_RUN))
        self.assertNotIn(HUMANLIKE, ids(result))


if __name__ == "__main__":
    unittest.main()
