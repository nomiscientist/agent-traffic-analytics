"""The dashboard's sessions (api/web.py): one dict per session with what its numbers are made of.

A session is a visit and its tabs (tabs.py). Its verdict is the visit's; its agents are named as the session list names
them (rows.names: the tabs whose own verdict is the session's, one name each); its page views are all its tabs'
(web_time.py); its visitor (and the identify hash it carried, the first of its tabs that carried one), its source and
entry page, its device and its place are its first tab's (the source and the entry page are the first tab's; the
device and the place are the browser's, which its tabs share). Its active time is Microsoft Clarity's over all its tabs:
the time the website was in front, the union of the stretches each tab's page was shown, never their sum; its time
runs from the first record of any tab to the last (web_time.session_active, which `agentcake session-counts` counts
by too). A session of one tab keeps the numbers it always had, from its own session_web row (web_time.active). The
time is read as kept with the session (visit_time.py); one with none kept is worked out here, as it always was, and of
a session of several tabs, kept once worked out from every record (one tab's is its row's: keeping it spares nothing).

    load(con, scope) -> ([{"id", "verdict", "intent", "agents", "visitor", "person", "page_views", "start_ms", "time",
                           <dimension>: key}], worked_out)   time: (active_ms, total_ms), or None without a time;
                          intent: the kept likely intent's key (visit_intent.py), None while it is not computed;
                          worked_out: [(visit id, revision, time)] of the times of sessions of several tabs worked
                          out here from every record, for visit_time.keep
"""
from collections import namedtuple

from agentcake import visit_time
from agentcake.api import rows, visits, web_dimensions
from agentcake.api.verdict_sql import tab_verdict_sql

TAB_COLUMNS = (f"v.id, ps.id, {tab_verdict_sql('ps')}, ps.verdict_detail, pw.person, "
               "(SELECT COALESCE(SUM(p.views), 0) FROM web_paths p WHERE p.session_id = ps.id), pw.first_t, "
               "pw.last_t, pw.hidden_ms, pw.hidden_since")
Tab = namedtuple("Tab", "visit id verdict detail person views first_t last_t hidden_ms hidden_since")
# What a session's visits row keeps of its time (visit_time.py): its revision, the basis, the active time and the time
KEPT_NAMES = ("kept_revision", "kept_basis", "kept_active_ms", "kept_total_ms")
KEPT = tuple(f"kept.{column} AS {name}" for column, name in
             zip(("time_rev", "time_basis", "active_ms", "total_ms"), KEPT_NAMES))


def load(con, scope):
    with visits.snapshot(con):
        return _load(con, scope)


def _load(con, scope):
    keys = [f"{expression} AS {dimension}" for dimension, expression in web_dimensions.EXPRESSIONS.items()]
    cursor = con.execute(f"SELECT v.id AS id, {visits.VERDICT} AS verdict, v.intent AS intent, w.visitor AS visitor, "
                         "w.person AS person, "
                         f"v.start_ms AS start_ms, {', '.join(keys)}, {', '.join(KEPT)} FROM {visits.SESSIONS} "
                         "LEFT JOIN session_web w ON w.session_id = s.id LEFT JOIN visits kept ON kept.id = v.id AND "
                         f"v.alone IS NULL WHERE {scope.sql()}", scope.args)
    names = [column[0] for column in cursor.description]
    sessions = [dict(zip(names, row)) for row in cursor]
    tabs_of = {}
    for row in con.execute(f"SELECT {TAB_COLUMNS} FROM {visits.SESSIONS} {visits.TABS} WHERE {scope.sql()} "
                           "ORDER BY v.id, ps.start_ms, ps.id", scope.args):
        tabs_of.setdefault(row[0], []).append(Tab._make(row))
    now, worked_out = visit_time.basis(), []
    for session in sessions:
        listed = tabs_of[session["id"]]
        session["page_views"] = sum(tab.views for tab in listed)
        session["person"] = session["person"] or next((tab.person for tab in listed if tab.person), None)
        session["agents"] = [called for called, _ in rows.names(listed, session["verdict"])]
        revision, basis, active_ms, total_ms = (session.pop(name) for name in KEPT_NAMES)
        if basis == now:
            session["time"] = None if active_ms is None else (active_ms, total_ms)
            continue
        times = [(tab.id, tab.first_t, tab.last_t, tab.hidden_ms, tab.hidden_since) for tab in listed]
        session["time"], whole = visit_time.work_out(con, times)  # else what can be read: a copy too
        if whole and revision is not None and len(listed) > 1:  # of its visits row, not a tab session in no visit yet
            worked_out.append((session["id"], revision, session["time"]))
    return sessions, worked_out
