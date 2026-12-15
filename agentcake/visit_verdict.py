"""A visit's verdict, merged from the verdicts of its tab sessions: the rule the runs of one session are merged by,
applied to the tabs of a visit.

A visit is a session as the dashboard counts one and PostHog defines one: the tab sessions of one browser, joined
while no 30 minutes pass without activity in any of them (visit_join.py). Each tab session is judged on its own, as
before (judging.py), so the behaviour model never sees the actions of two tabs together. A visit's verdict is merged
from the verdicts of its tabs that count:
    a tab with an agent         Agent: class agent (Agent only), or mixed (Human + agent) when a human tab has enough
                                evidence or a human's run long enough to count, or an agent tab is Human + agent
                                itself
    human tabs only             Human: class human when one of them has enough evidence; a tab on thin evidence (not
                                sure, too little data, cake 0.3.4's unsure, not judged yet) counts for nothing next
                                to it, and next to an agent tab unless a human's run is in it
    thin human tabs only        Human on thin evidence: their class when they all have the same one, else not_sure
    script bot tabs             Script bot only when every tab is one; next to any other tab they decide nothing
A tab that is no visit of the site counts for nothing: a prefetch the browser never showed (class excluded), a
self-check (sessions.is_test) and an upload from another site (sessions.origin other). A visit without any other tab
is no session: its class is excluded.

A human's run in a tab is one its verdict found long enough to count as one side of a Human + agent session
(verdict.py's human_run; a verdict kept before it was kept has none). In a tab with agent evidence of its own such a
run makes the tab Human + agent; in a human tab beside an agent tab it makes the visit Human + agent, also when the
human tab is on thin evidence, so a change that weakens a tab's own agent evidence (Human + agent to Human on thin
evidence) never makes its visit an Agent visit. A human-looking run in an agent tab is the agent's, as the tab's class
says (hard automation, a product driving its own cloud browser): it counts for nothing here.

The class is one that sessions.verdict_class holds, so a visit reads as a tab session does (api/verdict_sql.py, and
api/visits.py's cake_turns and cake_evidence, of the class with no cake 0.3.4 verdict), and a visit of one tab gets that
tab's class: it reads exactly as the tab session did before visits.

    tab_class(verdict_class, old_verdict) -> class or None   a tab session's class: cake 0.3.4's verdict when it has
                                                             none of its own, None when it was never judged
    tab_verdict(verdict_class, old_verdict, detail) -> (class or None, human_run)   a tab session as merge() reads it:
                                                             tab_class, and whether its stored verdict (detail: the
                                                             JSON of sessions.verdict_detail) found a human's run
    merge(tabs) -> class or None                             a visit's class, from (class, human_run) of each of its
                                                             tabs that count (tab_verdict of each)
    counts(is_test, origin) -> bool                          whether a tab session takes part (not a self-check,
                                                             not another site's)
    remerge(con, visit_id) -> class or None                  merge a visit's tabs again and write its verdict_class
    remerge_tab(con, session_id)                             remerge() the visit a tab session belongs to, if any
"""
import json

from agentcake.datafiles import load
from agentcake.detect.verdict import AGENT, BOT, EXCLUDED, HUMAN, MIXED, NOT_SURE
from agentcake.site_origin import OTHER, SITE

CONTRACT = load("data/api.json")  # the classes as the pages read them: the verdict, an Agent's split, thin evidence
VERDICTS, TURNS, EVIDENCE = CONTRACT["verdicts"], CONTRACT["agent_turns"], CONTRACT["evidence"]
NEVER_JUDGED = "unsure"  # how api/visits.py reads a tab session without any verdict: Human on thin evidence
COUNTS = f"s.is_test = 0 AND COALESCE(s.origin, '{SITE}') != '{OTHER}'"  # a tab of a visit of the site
TAB_CLASSES = ("SELECT s.verdict_class, s.verdict, s.verdict_detail FROM session_web w JOIN sessions s ON "
               f"s.id = w.session_id WHERE w.visit_id = ? AND {COUNTS}")
HUMAN_RUN = "human_run"  # the stored verdict's key (judging.DETAIL)


def tab_class(verdict_class, old_verdict):
    """The class a tab session is read by: its own, else the verdict cake 0.3.4 gave it, else None (not judged)."""
    return verdict_class or (old_verdict if old_verdict in VERDICTS else None)


def tab_verdict(verdict_class, old_verdict, detail):
    """(class, human_run) of a tab session as merge() reads it: tab_class(), and whether its stored verdict (the JSON
    text of sessions.verdict_detail, None when it kept none) found a human's run long enough to count."""
    return tab_class(verdict_class, old_verdict), (bool(json.loads(detail).get(HUMAN_RUN)) if detail else False)


def merge(tabs):
    """The class of a visit whose counting tabs are these (class, human_run) pairs (tab_verdict of each; see the module
    docstring)."""
    counted = [(cls, ran) for cls, ran in tabs if _verdict(cls) is not None]
    if not counted:
        return EXCLUDED
    agents = [cls for cls, _ in counted if _verdict(cls) == VERDICTS[AGENT]]
    humans = [(cls, ran) for cls, ran in counted if _verdict(cls) == VERDICTS[HUMAN]]
    sure = [cls for cls, _ in humans if not _thin(cls)]
    if agents:
        human_acted = bool(sure) or any(ran for _, ran in humans)  # an agent tab's own human-looking runs: its agent's
        took_turns = human_acted or any(TURNS.get(cls) == TURNS[MIXED] for cls in agents)
        return MIXED if took_turns else AGENT
    if sure:
        return HUMAN
    if humans:
        classes = {cls for cls, _ in humans}
        return classes.pop() if len(classes) == 1 else NOT_SURE
    return BOT


def counts(is_test, origin):
    """Whether a tab session takes part in its visit's verdict: COUNTS, for a row already read."""
    return not is_test and (origin or SITE) != OTHER


def remerge(con, visit_id):
    """Merge the verdicts of a visit's counting tabs and write the class as its verdict_class; returns the class."""
    found = merge(tab_verdict(*row) for row in con.execute(TAB_CLASSES, (visit_id,)))
    con.execute("UPDATE visits SET verdict_class=? WHERE id=?", (found, visit_id))
    return found


def remerge_tab(con, session_id):
    """remerge() the visit of a tab session whose verdict changed; nothing for a tab session not in a visit yet."""
    row = con.execute("SELECT visit_id FROM session_web WHERE session_id=?", (session_id,)).fetchone()
    if row and row[0]:
        remerge(con, row[0])


def _verdict(cls):
    """The verdict a class reads as (human, agent or bot); None for a class that is no visit (a prefetch)."""
    return VERDICTS.get(cls or NEVER_JUDGED)


def _thin(cls):
    return EVIDENCE.get(cls or NEVER_JUDGED) is not None
