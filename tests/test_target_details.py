"""The request target taken out of the Web Bot Auth check details an AgentCake before 0.6.7 kept
(agentcake/target_details.py, run by the maintenance round).

    python3 -I -m unittest discover -s tests -p test_target_details.py -v      (from the AgentCake folder)

Up to 0.6.6, httpsig.py's error for a request target it could not read (an unclosed IPv6 bracket) or that had no path
quoted the whole target, its query too, and log_match.py kept that error as an imported log line's "unrebuildable"
check detail; a verdict whose reasons name the check quotes it too. 0.6.7's words name no target. The database here
holds what 0.6.6 kept: three log lines whose details quote their targets (the forms Python's repr writes: in single
quotes, and in double quotes for a target with a single quote in it), and the verdict of a session whose replay was
freed (so it is not judged again) quoting them in its reasons, labels and segments. One maintenance round rewrites
every detail to 0.6.7's words, a bounded batch of rows at a time, and leaves the rest as it was; a second changes
nothing. Addresses are documentation addresses (RFC 5737).
"""
import json
import os
import sys
import time
import unittest
from dataclasses import replace
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
import cake_home  # noqa: E402
from agentcake import collect_store, config, judging, log_match, maintenance, netfacts, store, upload  # noqa: E402
from agentcake.datafiles import sizes  # noqa: E402
from agentcake.paths import db_file  # noqa: E402
from agentcake.storage_config import SETTINGS  # noqa: E402
from log_samples import SITE_HOST  # noqa: E402
from test_log_match_query import COVERED, PATH, QUERY, T_MS, as_received, directory, truth  # noqa: E402
from test_maintenance import Probes  # noqa: E402

KEY = "ck_targetdetails"
SAMPLE = "nginx-agentcake-2"
SID = "e" * 32
SIGNED = truth(COVERED["target-uri"])
SECRET = "color=red&size=m"  # the logged query: no row may hold it once the round is over
RAW = SECRET.split("&")[0].encode()  # its start, as SQLite keeps a text: nor may cake.db's bytes or its log's
assert QUERY == SECRET
TARGETS = {  # each line's target, and the end of 0.6.6's error for it
    f"http://[{SITE_HOST}{PATH}?{QUERY}": "cannot be read",  # an unclosed IPv6 bracket
    f"{SITE_HOST}{PATH}?{QUERY}": "has no path",  # neither a path nor an absolute address
    f"{SITE_HOST}/it's?{QUERY}": "has no path",  # repr writes it in double quotes
}


def old_detail(target, end):
    """0.6.6's httpsig error for the target: f"the request target {target!r} {end}"."""
    return f"the request target {target!r} {end}"


def holding(con, text):
    """{table.column: rows} of every column of every table whose text holds text, as such or as JSON escapes it."""
    found, forms = {}, {text, json.dumps(text)[1:-1]}
    for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"):
        for column in [row[1] for row in con.execute(f'PRAGMA table_info("{table}")')]:
            rows = sum(con.execute(f'SELECT count(*) FROM "{table}" WHERE instr(CAST("{column}" AS TEXT), ?) > 0',
                                   (form,)).fetchone()[0] for form in forms)
            if rows:
                found[f"{table}.{column}"] = rows
    return found


class TargetDetails(unittest.TestCase):
    def setUp(self):
        cake_home.scratch(self.addCleanup)
        os.environ.pop("CAKE_PORT", None)  # scratch puts the environment back at cleanup
        config.save_user(site_key=KEY, disk_min_free_mb=0, public_listen="127.0.0.1:9")
        self.c = config.load_cfg()
        self.con = store.db()
        self.addCleanup(self.con.close)
        for n in range(len(TARGETS) + 1):  # one page view per line, and one for a line that verifies
            self.page_view(f"{n:032x}", T_MS + 500 + 100 * n)
        lines = [replace(SIGNED, target=target, status=400, t_ms=T_MS + n) for n, target in enumerate(TARGETS)]
        envelope = {"v": 1, "run": "old", "format": SAMPLE, "fields": {"missing": [], "empty": []},
                    "records": [as_received(SAMPLE, line) for line in lines + [replace(SIGNED, t_ms=T_MS + 10)]]}
        self.assertEqual(log_match.record(self.con, envelope, T_MS + 60_000, self.c, directory())["matched"], 4)
        self.as_066_kept_them()
        judging.rejudge(self.con, SID, T_MS + 120_000, self.c)
        self.verdict_quotes_them()
        self.con.commit()
        self.untouched = self.con.execute("SELECT rowid, facts FROM requests WHERE instr(facts, ?) = 0 ORDER BY rowid",
                                          ("unrebuildable",)).fetchall()
        self.assertEqual(len(self.untouched), 5, "the four uploads and the line that verified")

    def page_view(self, pv, at_ms):
        lb = netfacts.lb_headers()
        pairs = {"Host": SITE_HOST, "User-Agent": SIGNED.headers["user-agent"], lb["ip"]: SIGNED.ip}
        facts = netfacts.request_facts(pairs, "site", True, netfacts.look_up(SIGNED.ip))
        batch = upload.read_batch({"v": 1, "k": KEY, "s": SID, "pv": pv, "seq": 0, "t": at_ms,
                                   "u": f"https://{SITE_HOST}{PATH}", "ua": SIGNED.headers["user-agent"],
                                   "x": [{"t": at_ms, "ty": "page"}]}, sizes()["max_chars"],
                                  self.c["max_events_per_post"])
        visit = collect_store.Visit(origin="site", sec_fetch="{}", net=None, address=SIGNED.ip, public=True,
                                    facts=facts)
        collect_store.record(self.con, batch, visit, at_ms, self.c)

    def as_066_kept_them(self):
        """Each line's detail as 0.6.6's httpsig wrote it: with its target."""
        rows = self.con.execute("SELECT rowid, facts FROM requests WHERE instr(facts, ?) > 0 ORDER BY rowid",
                                ("unrebuildable",)).fetchall()
        self.assertEqual(len(rows), len(TARGETS))
        for (rowid, facts), (target, end) in zip(rows, TARGETS.items()):
            facts = json.loads(facts)
            check = facts["wba_elsewhere"]  # a target no page has: kept apart (log_match.py)
            self.assertEqual(check["facts"]["detail"], f"the request target {end}", "0.6.7's words")
            check["facts"]["detail"] = old_detail(target, end)
            self.con.execute("UPDATE requests SET facts=? WHERE rowid=?", (json.dumps(facts), rowid))

    @staticmethod
    def quotes(details):
        """A reason of a counted reading for each detail, as verdict_readings.py writes it: a check's facts and its
        sentence."""
        return [{"id": "verify.signature", "facts": {"signature": {"code": "unrebuildable", "detail": detail}},
                 "detail": f"The content that agent.example signed can't be reconstructed from this request: "
                           f"{detail}."} for detail in details]

    def verdict_quotes_them(self):
        """The session's verdict quotes each old detail, as a reason of a counted reading would (verdict_readings.py:
        a check's facts and its sentence), in its reasons, layers and detail, a label's evidence and a segment's
        reasons; and its replay was freed, so it keeps that verdict (judging.py)."""
        quoted = self.quotes(old_detail(*item) for item in TARGETS.items())
        reasons, layers, detail = self.con.execute("SELECT reasons, layers, verdict_detail FROM sessions WHERE id=?",
                                                   (SID,)).fetchone()
        self.con.execute("UPDATE sessions SET reasons=?, layers=?, verdict_detail=?, replay_freed_ms=? WHERE id=?",
                         (json.dumps(json.loads(reasons) + quoted), json.dumps({"verify": quoted}),
                          json.dumps(dict(json.loads(detail), signature=quoted[0]["facts"]["signature"])),
                          T_MS + 130_000, SID))
        self.con.execute("INSERT OR REPLACE INTO labels(session_id, name, layer, method, certainty, evidence, "
                         "judged_ms) VALUES(?,?,?,?,?,?,?)", (SID, "agent.example", "verify", "signature", "weak",
                                                              json.dumps(quoted[1:]), T_MS + 120_000))
        self.con.execute("INSERT OR REPLACE INTO segments(session_id, t_start, t_end, actor, reasons) "
                         "VALUES(?,?,?,?,?)", (SID, T_MS, T_MS + 1, "agent", json.dumps(quoted[2:])))

    def round(self, now_ms=None):
        maintenance.Upkeep(probes=Probes(ac=False)).tick(now_ms or int(time.time() * 1000))

    def test_a_round_takes_every_target_out_and_leaves_the_rest(self):
        self.assertTrue(holding(self.con, SECRET), "the database holds the query before the round")
        self.round()
        self.assertEqual(holding(self.con, SECRET), {})
        for target in TARGETS:
            self.assertEqual(holding(self.con, target), {})
        details = [json.loads(facts)["wba_elsewhere"]["facts"]["detail"] for facts, in self.con.execute(
            "SELECT facts FROM requests WHERE instr(facts, ?) > 0 ORDER BY rowid", ("unrebuildable",))]
        self.assertEqual(details, [f"the request target {end}" for end in TARGETS.values()])
        self.assertEqual(self.con.execute("SELECT rowid, facts FROM requests WHERE instr(facts, ?) = 0 ORDER BY rowid",
                                          ("unrebuildable",)).fetchall(), self.untouched)
        reasons = json.loads(self.con.execute("SELECT reasons FROM sessions WHERE id=?", (SID,)).fetchone()[0])
        self.assertIn("The content that agent.example signed can't be reconstructed from this request: the request "
                      "target cannot be read.", [reason.get("detail") for reason in reasons])

    def tables(self):
        return [self.con.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
                for table in ("requests", "sessions", "labels", "segments")]

    @staticmethod
    def in_files():
        """{file: how many times its bytes hold the query's start}, of cake.db and its write-ahead log, for each that
        holds it at least once."""
        found = {}
        for path in (db_file(), db_file() + "-wal"):
            if os.path.exists(path):
                with open(path, "rb") as f:
                    count = f.read().count(RAW)
                if count:
                    found[os.path.basename(path)] = count
        return found

    def at_rest(self):
        """The database as one at rest holds what 0.6.6 kept: in cake.db, its write-ahead log empty."""
        self.assertEqual(self.con.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        self.assertEqual(list(self.in_files()), ["cake.db"], "cake.db holds the query before the round")

    def test_the_query_leaves_the_database_file_and_its_log(self):
        """The round that ends the cleanup leaves the old words in neither file: its batches write with secure_delete
        on (a replaced cell is zeroed, not only unlinked), and once the last one is done the write-ahead log is
        copied into cake.db and emptied."""
        self.at_rest()
        self.round()
        self.assertEqual(self.in_files(), {})

    def test_a_reader_still_in_the_log_leaves_the_checkpoint_to_the_next_round(self):
        """When the log cannot be emptied as the last batch ends (a reader still in it: here another connection's read
        transaction), the checkpoint stays due, set in that batch's transaction, and the next round, the reader gone,
        makes it (store.checkpoint_if_due)."""
        self.at_rest()
        reader = store.db()
        self.addCleanup(reader.close)
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM requests").fetchone()
        self.round()
        self.assertIsNotNone(store.setting(self.con, store.CHECKPOINT_DUE))
        self.assertTrue(self.in_files())
        reader.rollback()
        self.round()
        self.assertIsNone(store.setting(self.con, store.CHECKPOINT_DUE))
        self.assertEqual(self.in_files(), {})

    def test_the_last_batch_empties_the_log_without_waiting_for_a_reader(self):
        """The last batch empties the log under store.LOCK with no busy timeout: a reader still in the log leaves the
        checkpoint to the next round at once, instead of holding uploads and pages back for db_timeout_s."""
        self.at_rest()
        timeouts, empty_log = [], store.empty_log

        def emptied(con):
            timeouts.append(con.execute("PRAGMA busy_timeout").fetchone()[0])
            return empty_log(con)

        with mock.patch.object(store, "empty_log", emptied):
            self.round()
        self.assertEqual(timeouts, [0])
        self.assertEqual(self.in_files(), {})

    def test_a_second_round_changes_nothing(self):
        """Once it has ended, a round only reads that it has; and run again from the start over the same rows (its
        state gone), it finds each detail in the words of now, rewrites none and makes no checkpoint."""
        from agentcake import target_details
        self.round()
        before = self.tables()
        self.round()
        self.assertEqual(self.tables(), before)
        store.delete_setting(self.con, target_details.KEY)
        self.con.commit()
        with mock.patch.object(store, "empty_log", wraps=store.empty_log) as emptied:
            self.assertEqual(target_details.step(T_MS + 300_000)["details"], 0)
        self.assertEqual(self.tables(), before)
        emptied.assert_not_called()
        self.assertIsNone(store.setting(self.con, store.CHECKPOINT_DUE))

    def test_it_goes_a_bounded_batch_at_a_time_and_on_where_it_stopped(self):
        """A batch of target_details_batch_rows rowids (here 2), whose rows alone it rewrites; a round that has no time
        left after one batch stops there, and the next round goes on from it. What it kept is in the settings."""
        from agentcake import target_details
        rows = self.con.execute("SELECT MAX(rowid) FROM requests").fetchone()[0]
        old = [rowid for rowid, in self.con.execute("SELECT rowid FROM requests WHERE instr(facts, ?) > 0",
                                                    ("unrebuildable",))]
        with mock.patch.dict(SETTINGS, target_details_batch_rows=2):
            states = []
            while not states or states[-1].get("ended_ms") is None:
                states.append(target_details.step(T_MS + 200_000, deadline=time.monotonic()))
                self.assertLessEqual(len(states), rows)
        self.assertEqual([state["after"] for state in states], list(range(2, rows, 2)) + [rows])
        self.assertEqual([state["details"] for state in states],
                         [sum(rowid <= state["after"] for rowid in old) for state in states])
        self.assertEqual((states[-1]["until"], states[-1]["details"]), (rows, 3))
        self.assertEqual(store.setting(self.con, target_details.KEY), states[-1])
        self.assertEqual(holding(self.con, SECRET), {})
        self.assertEqual(target_details.step(T_MS + 300_000), states[-1], "ended: nothing more to do")

    def more_lines(self, details):
        """More log lines of the session, a copy of its first old one each but for its detail, and their quotes in its
        reasons."""
        rowid, facts = self.con.execute("SELECT rowid, facts FROM requests WHERE instr(facts, ?) > 0 ORDER BY rowid",
                                        ("unrebuildable",)).fetchone()
        for n, detail in enumerate(details):
            copy = json.loads(facts)
            copy["wba_elsewhere"]["facts"]["detail"] = detail
            self.con.execute("INSERT INTO requests(session_id, recv_ms, seq, pv, facts) "
                             "SELECT session_id, recv_ms + ?, seq, pv, ? FROM requests WHERE rowid=?",
                             (n + 1, json.dumps(copy), rowid))
        reasons = json.loads(self.con.execute("SELECT reasons FROM sessions WHERE id=?", (SID,)).fetchone()[0])
        self.con.execute("UPDATE sessions SET reasons=? WHERE id=?", (json.dumps(reasons + self.quotes(details)), SID))
        self.con.commit()

    def test_a_detail_whose_target_quotes_another_goes_whole(self):
        """A target anyone can send may hold another line's detail: its own quote is rewritten first, whole, so the
        shorter one rewritten in it leaves none of its query."""
        from agentcake import target_details
        inner = old_detail(*next(iter(TARGETS.items())))
        self.more_lines([old_detail(f"{SITE_HOST}/q?{QUERY}&{inner}", "has no path")])
        target_details.step(T_MS + 200_000)
        self.assertEqual(holding(self.con, SECRET), {})

    def test_a_detail_whose_target_quotes_another_goes_whole_in_a_later_batch(self):
        """The same, a row a batch: the line the outer detail is in comes in a batch after the inner one's, whose
        quote is rewritten first; the outer quote still goes whole."""
        from agentcake import target_details
        inner = old_detail(*next(iter(TARGETS.items())))
        self.more_lines([old_detail(f"{SITE_HOST}/q?{QUERY}&{inner}", "has no path")])
        with mock.patch.dict(SETTINGS, target_details_batch_rows=1):
            while target_details.step(T_MS + 200_000, deadline=time.monotonic()).get("ended_ms") is None:
                pass
        self.assertEqual(holding(self.con, SECRET), {})

    def test_a_batch_reads_requests_once_for_its_own_rowids(self):
        """A batch reads the requests table once, for its own rowids: its work grows with its rows, not with their
        sessions' other rows (all the old lines here are of one session; a row a batch)."""
        from agentcake import target_details
        statements, db = [], store.db

        def traced():
            con = db()
            con.set_trace_callback(statements.append)
            return con

        states = []
        with mock.patch.dict(SETTINGS, target_details_batch_rows=1), mock.patch.object(store, "db", traced):
            while not states or states[-1].get("ended_ms") is None:
                states.append(target_details.step(T_MS + 200_000, deadline=time.monotonic()))
        reads = [text for text in statements
                 if text.startswith("SELECT") and " FROM requests" in text and "MAX(rowid)" not in text]
        self.assertEqual(len(reads), len(states))
        self.assertEqual(holding(self.con, SECRET), {})

    def test_a_session_with_many_old_details_costs_a_read_a_table_and_a_write_a_changed_row(self):
        """However many old details a batch's rows quote, each verdict table is read once for their session and each
        of its rows written only when it changed: here 40 more lines of the session, each with a target of its own,
        all quoted in its reasons, and a label of another name that quotes none, which is left as it is."""
        from agentcake import target_details
        many = [old_detail(f"http://[{SITE_HOST}{PATH}?n={n}&{QUERY}", "cannot be read") for n in range(40)]
        self.more_lines(many)
        self.con.execute("INSERT INTO labels(session_id, name, layer, method, certainty, evidence, judged_ms) "
                         "VALUES(?,?,?,?,?,?,?)", (SID, "other.example", "verify", "signature", "weak", "[]", T_MS))
        self.con.commit()
        statements, db = [], store.db

        class Traced:
            """db()'s connection, each statement the step runs through it recorded once, with its values. SQLite's
            trace would report a write again for each trigger program it sets off (a verdict rewritten makes its
            visit's intent stale, schema.sql), as if the step wrote that row several times."""

            def __init__(self):
                self.con = db()

            def __getattr__(self, name):
                return getattr(self.con, name)

            def execute(self, sql, values=()):
                statements.append(f"{sql} {values!r}")
                return self.con.execute(sql, values)

        with mock.patch.object(store, "db", Traced):
            self.assertEqual(target_details.step(T_MS + 200_000)["details"], len(TARGETS) + len(many))
        self.assertEqual(holding(self.con, SECRET), {})
        verdict = ("sessions", "labels", "segments")
        reads = [text for text in statements
                 if text.startswith("SELECT") and any(f" FROM {table} WHERE " in text for table in verdict)]
        writes = [text for text in statements if text.startswith(tuple(f"UPDATE {table} " for table in verdict))]
        self.assertEqual(len(reads), len(verdict), "a read of each verdict table")
        self.assertEqual(len(writes), 3, "the session's row, its label and its segment that quote old details")
        self.assertEqual([text for text in writes if "other.example" in text], [])


if __name__ == "__main__":
    unittest.main()
