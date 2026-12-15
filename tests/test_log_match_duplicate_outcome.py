"""A log line kept twice keeps the better of its Web Bot Auth results (agentcake/log_match.py).

    python3 -I -m unittest discover -s tests -p test_log_match_duplicate_outcome.py -v      (from the AgentCake folder)

A line's identity for duplicates (address hash, User-Agent, time, method, path, status) holds no query, by design
(nothing kept of a line holds its query), and no signature result: after a key rotation or expiry a re-import may check
a line otherwise, and a re-import must still find its lines duplicates. So two requests of one client in the same
millisecond to one path that differ only in their query are one line, and the copy kept was the first: when that was the
one whose signature failed, the verified result was lost. Now a duplicate whose result outranks the kept one (ranked:
verified above invalid above declared above none, a line without a check ranking as none: webbotauth.OUTCOME_ORDER)
takes its place, in one import or in the next (of equal ones the first stays), placed as that line would have been (its
page's own, or kept apart); the identity is unchanged, so a re-import still keeps nothing new, and the session is judged
again (edge_api.py). Signed with test_webbotauth's signer; addresses are documentation addresses (RFC 5737).
"""
import json
import os
import sys
import unittest
from dataclasses import replace
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
import cake_home  # noqa: E402
from agentcake import collect_store, config, edge_api, log_match, netfacts, store, upload  # noqa: E402
from agentcake.datafiles import sizes  # noqa: E402
from agentcake.detect import webbotauth  # noqa: E402
from agentcake.edge_secret import create_secret, srv_secret  # noqa: E402
from agentcake.edge_signature import HEADER, sign  # noqa: E402
from agentcake.log_formats import logged_headers  # noqa: E402
from agentcake.responses import Request  # noqa: E402
from log_samples import SIGNER_HOST, SITE_HOST  # noqa: E402
from test_log_match_query import COVERED, PATH, QUERY, T_MS, as_received, directory, truth  # noqa: E402
from test_webbotauth import AGENT, sign as signed_headers  # noqa: E402

KEY = "ck_duplicateoutcome"
SAMPLE = "nginx-agentcake-2"  # a format that logs the signature headers
SID = "d" * 32
SIGNED = truth(COVERED["target-uri"])  # verifies
BROKEN = replace(SIGNED, target=PATH + "?color=blue&size=m")  # the same line but its query: the signature fails
UNKNOWN_KEYS = webbotauth.KeyDirectory({}, webbotauth.default_settings())  # the signer not published: declared
NOT_MODIFIED = replace(SIGNED, status=304, headers={"user-agent": SIGNED.headers["user-agent"]})  # another line
UNSIGNED = replace(SIGNED, headers={"user-agent": SIGNED.headers["user-agent"]})  # the same line with no check: none
OTHER_SITE = "other.example"
ELSEWHERE = replace(SIGNED, host=OTHER_SITE, headers={name.lower(): value for name, value in signed_headers(
    [("User-Agent", SIGNED.headers["user-agent"])], AGENT, "sig1", COVERED["target-uri"], url=f"https://{SIGNER_HOST}",
    created=T_MS // 1000 - 1, target=f"{PATH}?{QUERY}", authority=OTHER_SITE)})  # verifies, for another site


def headers_of(pairs):
    import http.client
    headers = http.client.HTTPMessage()
    for name, value in pairs.items():
        headers[name] = value
    return headers


class DuplicateOutcome(unittest.TestCase):
    def setUp(self):
        cake_home.scratch(self.addCleanup)
        os.environ.pop("CAKE_PORT", None)  # scratch puts the environment back at cleanup
        config.save_user(site_key=KEY, disk_min_free_mb=0)
        self.c = config.load_cfg()
        self.con = store.db()
        self.addCleanup(self.con.close)
        self.page_view()

    def page_view(self):
        """The visit the lines are its page's own request of: the same address and User-Agent, its page PATH on
        SITE_HOST over https, its first upload 0.5 s after the request."""
        lb, at_ms = netfacts.lb_headers(), T_MS + 500
        pairs = {"Host": SITE_HOST, "User-Agent": SIGNED.headers["user-agent"], lb["ip"]: SIGNED.ip}
        facts = netfacts.request_facts(pairs, "site", True, netfacts.look_up(SIGNED.ip))
        batch = upload.read_batch({"v": 1, "k": KEY, "s": SID, "pv": SID[::-1], "seq": 0, "t": at_ms,
                                   "u": f"https://{SITE_HOST}{PATH}", "ua": SIGNED.headers["user-agent"],
                                   "x": [{"t": at_ms, "ty": "page"}]},
                                  sizes()["max_chars"], self.c["max_events_per_post"])
        visit = collect_store.Visit(origin="site", sec_fetch="{}", net=None, address=SIGNED.ip, public=True,
                                    facts=facts)
        collect_store.record(self.con, batch, visit, at_ms, self.c)
        self.con.commit()

    @staticmethod
    def envelope(*requests):
        return {"v": 1, "run": "duplicates", "format": SAMPLE, "fields": {"missing": [], "empty": []},
                "records": [as_received(SAMPLE, request) for request in requests]}

    def imported(self, *requests, keys=None):
        """(matched, duplicates) of an import of the requests' lines; self.changed: the sessions whose kept lines took
        a better copy's result, which POST /edge judges again."""
        counts, self.changed = log_match.record_lines(self.con, self.envelope(*requests), T_MS + 60_000, self.c,
                                                      keys or directory())
        self.con.commit()
        return counts["matched"], counts["duplicates"]

    def kept(self):
        """The Web Bot Auth result of each log line kept for the visit: (outcome, under which name), (None, None) for
        a line without one."""
        rows = self.con.execute("SELECT facts FROM requests WHERE session_id=? AND seq IS NULL ORDER BY rowid",
                                (SID,)).fetchall()
        found = []
        for facts, in rows:
            facts = json.loads(facts)
            name = next((name for name in (log_match.WEB_BOT_AUTH, log_match.WEB_BOT_AUTH_ELSEWHERE) if name in facts),
                        None)
            found.append((facts[name]["outcome"], name) if name else (None, None))
        return found

    def test_the_lines_identity_is_the_same_for_both(self):
        """What makes the two one line: the identity holds no query. The lines as record_lines builds them from an
        envelope that names no logged headers: those SAMPLE logs (log_formats.logged_headers)."""
        lines = [log_match._line(0, as_received(SAMPLE, request), SAMPLE, logged_headers(SAMPLE, []), b"salt",
                                 log_match._Verifier(directory())) for request in (SIGNED, BROKEN)]
        self.assertEqual(lines[0].identity, lines[1].identity)
        self.assertEqual([line.facts["wba"]["outcome"] for line in lines], ["verified", "invalid"])

    def test_in_one_import_the_verified_copy_is_kept_when_the_failed_one_comes_first(self):
        self.assertEqual(self.imported(BROKEN, SIGNED), (1, 1))
        self.assertEqual(self.kept(), [("verified", "wba")])

    def test_in_one_import_the_verified_copy_stays_when_it_comes_first(self):
        self.assertEqual(self.imported(SIGNED, BROKEN), (1, 1))
        self.assertEqual(self.kept(), [("verified", "wba")])

    def test_a_later_import_whose_copy_verifies_replaces_the_failed_result(self):
        self.assertEqual(self.imported(BROKEN), (1, 0))
        self.assertEqual(self.imported(SIGNED), (0, 1), "still a duplicate: no row is added")
        self.assertEqual((self.kept(), self.changed), ([("verified", "wba")], {SID}))
        self.assertEqual(self.imported(SIGNED), (0, 1), "the identity is unchanged: a re-import keeps nothing new")
        self.assertEqual((self.kept(), self.changed), ([("verified", "wba")], set()))

    def test_the_better_copy_is_matched_where_its_first_copy_was(self):
        """A line of another identity (the page's 304, unsigned) came between the two copies, at the same time, and
        only one page view can take a line: the better copy takes it where the first copy stood, before that line,
        as the first copy did before (the line between is left unmatched, as it was)."""
        counts = log_match.record(self.con, self.envelope(BROKEN, NOT_MODIFIED, SIGNED), T_MS + 60_000, self.c,
                                  directory())
        self.con.commit()
        self.assertEqual(self.kept(), [("verified", "wba")])
        self.assertEqual((counts["matched"], counts["duplicates"], counts["unmatched"]), (1, 1, 1))

    def test_a_later_import_whose_copy_fails_leaves_the_verified_result(self):
        self.assertEqual(self.imported(SIGNED), (1, 0))
        self.assertEqual(self.imported(BROKEN), (0, 1))
        self.assertEqual((self.kept(), self.changed), ([("verified", "wba")], set()))

    def test_a_declared_result_outranks_a_line_without_one_in_one_import(self):
        """An unsigned copy first (no check: none, the lowest), then one naming a signer whose keys are not published
        (declared): the declared result is kept, in one import."""
        self.assertEqual(self.imported(UNSIGNED, SIGNED, keys=UNKNOWN_KEYS), (1, 1))
        self.assertEqual(self.kept(), [("declared", "wba")])

    def test_a_declared_result_outranks_a_line_without_one_in_the_next_import(self):
        """The same two copies, the declared one in the next import: it takes the kept line's place."""
        self.assertEqual(self.imported(UNSIGNED), (1, 0))
        self.assertEqual(self.kept(), [(None, None)])
        self.assertEqual(self.imported(SIGNED, keys=UNKNOWN_KEYS), (0, 1))
        self.assertEqual((self.kept(), self.changed), ([("declared", "wba")], {SID}))

    def test_of_two_equal_results_the_first_stays_in_one_import(self):
        """Both copies verify, one for another site (kept apart): the first of equals is kept."""
        self.assertEqual(self.imported(ELSEWHERE, SIGNED), (1, 1))
        self.assertEqual(self.kept(), [("verified", "wba_elsewhere")])

    def test_of_two_equal_results_the_first_stays_in_the_next_import(self):
        self.assertEqual(self.imported(SIGNED), (1, 0))
        self.assertEqual(self.imported(ELSEWHERE), (0, 1))
        self.assertEqual((self.kept(), self.changed), ([("verified", "wba")], set()))

    def test_an_invalid_result_outranks_a_declared_one(self):
        """The signer was not published at the first import (declared); the next import checks the copy whose
        signature fails with its key (invalid), which outranks it."""
        self.assertEqual(self.imported(SIGNED, keys=UNKNOWN_KEYS), (1, 0))
        self.assertEqual(self.kept(), [("declared", "wba")])
        self.assertEqual(self.imported(BROKEN), (0, 1))
        self.assertEqual(self.kept(), [("invalid", "wba")])

    def test_a_result_that_does_not_outrank_the_kept_one_changes_nothing(self):
        """A re-import after the keys went away checks the line as declared: the verified result stays, and so does
        every other fact of the row."""
        self.imported(SIGNED)
        before = self.con.execute("SELECT rowid, recv_ms, pv, facts FROM requests WHERE seq IS NULL").fetchall()
        self.assertEqual(self.imported(SIGNED, keys=UNKNOWN_KEYS), (0, 1))
        self.assertEqual(self.con.execute("SELECT rowid, recv_ms, pv, facts FROM requests WHERE seq IS NULL")
                         .fetchall(), before)
        self.assertEqual(self.changed, set())

    def test_the_copy_that_takes_the_place_is_placed_as_its_own(self):
        """The better copy names another site (its Host, which its signature binds): it is not the page's own
        request, so its result is kept apart (wba_elsewhere), as it would have been had it come first."""
        self.assertEqual(self.imported(BROKEN), (1, 0))
        self.assertEqual(self.kept(), [("invalid", "wba")])
        self.assertEqual(self.imported(ELSEWHERE), (0, 1))
        self.assertEqual(self.kept(), [("verified", "wba_elsewhere")])

    def test_importing_the_same_lines_again_keeps_nothing_new(self):
        self.assertEqual(self.imported(BROKEN, SIGNED), (1, 1))
        self.assertEqual(self.imported(BROKEN, SIGNED), (0, 2))
        self.assertEqual((self.kept(), self.changed), ([("verified", "wba")], set()), "nor judges the session again")

    def test_the_session_whose_line_took_a_better_result_is_judged_again(self):
        """POST /edge judges the sessions whose kept lines changed, as those it kept new lines for."""
        create_secret()
        self.imported(BROKEN)
        body, now_ms = json.dumps(self.envelope(SIGNED)).encode(), T_MS + 60_000  # the import's time: its salt
        header = sign(srv_secret(), body, now_ms)
        keyed = log_match._Verifier  # POST /edge checks with the lists' keys: here with the test signer's
        with mock.patch.object(log_match, "_Verifier", lambda _: keyed(directory())), \
                mock.patch.object(edge_api, "clock_ms", return_value=now_ms), \
                mock.patch.object(edge_api.judging, "on_log_lines") as judged:
            answer = edge_api.receive(Request(edge_api.ROUTE, {}, headers_of({HEADER: header}), body))
        self.assertEqual(json.loads(answer.body)["duplicates"], 1)
        self.assertEqual(list(judged.call_args.args[0]), [SID])
        self.assertEqual(self.kept(), [("verified", "wba")])


if __name__ == "__main__":
    unittest.main()
