"""POST /edge: agentcake/edge_api.py, the resource `logs import` sends a web server's log records to.

    python3 -I -m unittest discover -s tests -p test_edge_api.py -v      (from the AgentCake folder)

Only a web server holding the server half's secret (srv_secret) may send records: each request carries the HMAC of
its time and body (the signature itself: test_edge_signature.py). Without it, with another secret, with a time outside the page tokens' window, with a body changed
after signing, or when this AgentCake has no secret at all, the answer is 403 and nothing is read. A signed request
with an envelope that cannot be read is 400; a good one is matched and answered with its counts. Both listeners
answer /edge, the public one below path_prefix, the way SERVER.md says.
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from http.client import HTTPMessage
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from agentcake import config, edge_api, evidence, judging, log_report, logs, store  # noqa: E402
from agentcake.edge_secret import create_secret, srv_secret  # noqa: E402
from agentcake.edge_signature import HEADER, sign  # noqa: E402
from agentcake.responses import Request  # noqa: E402
from agentcake.units import MS_PER_S  # noqa: E402
from cake_server import CakeServer, http, run_cli, stored_files  # noqa: E402
from log_samples import SITE_HOST, USER_AGENTS  # noqa: E402
from test_log_match import PageView, Visitor, upload_once  # noqa: E402

NOW = 1794500000000
UA, FETCH_SITE, PURPOSE = "user-agent", "sec-fetch-site", "sec-purpose"  # header names, as send_headers has them


def envelope(records=(), run="edgetest", format_name="nginx-agentcake"):
    return json.dumps({"v": logs.ENVELOPE_VERSION, "run": run, "format": format_name,
                       "fields": {"missing": [], "empty": []}, "records": list(records)}).encode()


def record(t_ms=NOW, ip="192.0.2.44"):
    return {"t": t_ms, "ip": ip, "m": "GET", "u": "/", "s": 200, "h": "shop.example", "sc": "https",
            "hd": {"user-agent": "Mozilla/5.0"}}


def headers_of(pairs):
    message = HTTPMessage()
    for name, value in pairs.items():
        message[name] = value
    return message


class View(unittest.TestCase):
    """The view on a Request, in a scratch CAKE_HOME."""

    def setUp(self):
        home = tempfile.mkdtemp(prefix="agentcake-edge-view-")
        self.addCleanup(shutil.rmtree, home, True)
        patch = mock.patch.dict(os.environ, {"CAKE_HOME": home})
        patch.start()
        self.addCleanup(patch.stop)

    def post(self, body, header=None):
        pairs = {HEADER: header} if header is not None else {}
        return edge_api.receive(Request(edge_api.ROUTE, {}, headers_of(pairs), body))

    def test_without_a_secret_here_every_request_is_403(self):
        self.assertEqual(self.post(envelope(), sign(b"x" * 48, envelope(), int(time.time() * MS_PER_S)))
                         .status, 403)

    def test_without_the_signature_or_with_another_secret_it_is_403(self):
        create_secret()
        body = envelope([record()])
        self.assertEqual(self.post(body).status, 403)
        self.assertEqual(self.post(body, sign(b"x" * 48, body, int(time.time() * MS_PER_S))).status, 403)

    def test_a_signed_request_whose_body_is_no_envelope_is_400(self):
        create_secret()
        deep = 1_000_000  # levels: deeper than json reads in any thread (json raises RecursionError, not ValueError)
        for body in (b"not json", b"[]", json.dumps({"v": 99, "records": []}).encode(),
                     json.dumps({"v": logs.ENVELOPE_VERSION, "records": "x"}).encode(),
                     envelope([record()] * (edge_api.MAX_RECORDS + 1)), b"[" * deep + b"]" * deep):
            answer = self.post(body, sign(srv_secret(), body, int(time.time() * MS_PER_S)))
            self.assertEqual(answer.status, 400, body[:60])

    def test_a_signed_envelope_is_matched_counted_and_reported(self):
        create_secret()
        body = envelope([record(int(time.time() * MS_PER_S))])
        answer = self.post(body, sign(srv_secret(), body, int(time.time() * MS_PER_S)))
        self.assertEqual(answer.status, 200)
        self.assertEqual(json.loads(answer.body)["unmatched"], 1)
        con = store.db()
        self.addCleanup(con.close)
        self.assertEqual(log_report.last(con)["format"], "nginx-agentcake")

    def test_read_envelope_keeps_omitted_missing_distinct_from_empty_list(self):
        explicit = edge_api.read_envelope(envelope(format_name="nginx-custom"))
        self.assertEqual(explicit["fields"]["missing"], [])
        for extra in ({}, {"fields": {}}, {"fields": {"missing": "not-a-list"}}):
            raw = json.dumps({"v": logs.ENVELOPE_VERSION, "run": "r", "format": "nginx-custom", "records": [], **extra}).encode()
            self.assertIsNone(edge_api.read_envelope(raw)["fields"]["missing"], extra)


class LogLinesAreJudged(unittest.TestCase):
    """The sessions a request's log lines were kept for are judged as soon as it is answered: a log line moves no
    session's end_ms, so neither a later upload, a maintenance round nor an opened page would come back for it."""

    SESSION = "edgevisit"

    def setUp(self):
        home = tempfile.mkdtemp(prefix="agentcake-edge-judging-")
        self.addCleanup(shutil.rmtree, home, True)
        patch = mock.patch.dict(os.environ, {"CAKE_HOME": home})
        patch.start()
        self.addCleanup(patch.stop)
        create_secret()
        c, now = config.load_cfg(), int(time.time() * MS_PER_S)
        self.person = Visitor("198.51.100.77", USER_AGENTS[0], "en-US")
        opened = now - 10 * c["judge_quiet_s"] * MS_PER_S
        self.views = [PageView(self.SESSION, f"{self.SESSION}p{k}", path, at, [at + 900])  # first upload 0.9 s later
                      for k, (path, at) in enumerate((("/", opened), ("/cart", opened + 20_000)))]
        con = store.db()
        try:
            for view in self.views:
                upload_once(con, view, 0, view.uploads[0], self.person, c)
            self.final_ms = now - 2 * c["judge_quiet_s"] * MS_PER_S  # its verdict is final before the log comes
            judging.rejudge(con, self.SESSION, self.final_ms, c)
            con.commit()
        finally:
            con.close()

    def post_lines(self, *lines):
        body = envelope([{"t": t_ms, "ip": ip, "m": "GET", "u": path, "s": 200, "h": SITE_HOST, "sc": "https",
                          "hd": {"user-agent": self.person.ua}} for t_ms, ip, path in lines])
        header = sign(srv_secret(), body, int(time.time() * MS_PER_S))
        return json.loads(edge_api.receive(Request(edge_api.ROUTE, {}, headers_of({HEADER: header}), body)).body)

    def judged_log_lines(self):
        """Patches the judging's evidence to note how many log lines of the session each judgement saw."""
        seen, session_evidence = [], evidence.session_evidence

        def noting(con, session_id, *args):
            seen.append(con.execute("SELECT COUNT(*) FROM requests WHERE session_id=? AND seq IS NULL",
                                    (session_id,)).fetchone()[0])
            return session_evidence(con, session_id, *args)
        patch = mock.patch.object(evidence, "session_evidence", noting)
        patch.start()
        self.addCleanup(patch.stop)
        return seen

    def test_lines_of_one_session_in_two_requests_a_moment_apart_are_both_judged(self):
        seen = self.judged_log_lines()
        for view in self.views:  # well inside judge_interval_ms of each other
            self.assertEqual(self.post_lines((view.opened_ms, self.person.ip, view.path))["matched"], 1)
        self.assertEqual(seen, [1, 2])
        con = store.db()
        self.addCleanup(con.close)
        self.assertGreater(con.execute("SELECT judged_ms FROM sessions WHERE id=?", (self.SESSION,)).fetchone()[0],
                           self.final_ms)

    def test_lines_that_match_no_visit_judge_nothing(self):
        seen = self.judged_log_lines()
        view = self.views[0]
        self.assertEqual(self.post_lines((view.opened_ms, "192.0.2.200", view.path))["matched"], 0)
        self.assertEqual(seen, [])

    def post_envelope(self, payload):
        body = json.dumps(payload).encode()
        header = sign(srv_secret(), body, int(time.time() * MS_PER_S))
        return edge_api.receive(Request(edge_api.ROUTE, {}, headers_of({HEADER: header}), body))

    def test_read_envelope_keeps_the_headers_an_import_says_it_logs(self):
        """fields.logged, since 0.6.5: the request headers its format logs, as send_headers names them; None from an
        earlier import, which sent no list."""
        def read(**extra):
            return edge_api.read_envelope(json.dumps({"v": logs.ENVELOPE_VERSION, "run": "r", "format": "caddy-json",
                                                      "records": [], **extra}).encode())

        sent = {"missing": [], "empty": [], "logged": [UA.title(), PURPOSE, "cookie", 7, FETCH_SITE.title()]}
        self.assertEqual(read(fields=sent)["fields"]["logged"], [UA, FETCH_SITE, PURPOSE])
        for extra in ({}, {"fields": {}}, {"fields": {"missing": [], "empty": []}},
                      {"fields": {"logged": "sec-purpose"}}):
            self.assertIsNone(read(**extra)["fields"]["logged"], extra)

    def test_read_envelope_believes_a_logged_header_only_where_the_format_and_its_missing_list_agree(self):
        """An envelope's logged list is what makes an absent header read as not sent: a header its sender also
        reported missing, or one its named format does not log, is left out of it (and so stays unknown)."""
        def logged(format_name, **fields):
            return edge_api.read_envelope(json.dumps({"v": logs.ENVELOPE_VERSION, "run": "r", "format": format_name,
                                                      "records": [], "fields": fields}).encode())["fields"]["logged"]

        everything = [UA, FETCH_SITE, PURPOSE]
        self.assertEqual(logged("nginx-agentcake", missing=[PURPOSE], logged=everything), [UA, FETCH_SITE])
        self.assertEqual(logged("nginx-agentcake", missing=[], logged=everything), [UA, FETCH_SITE])
        self.assertEqual(logged("nginx-agentcake-2", missing=[], logged=everything), everything)
        self.assertEqual(logged("nginx-custom", missing=[FETCH_SITE], logged=everything), [UA, PURPOSE])
        self.assertEqual(logged("combined", missing=[], logged=everything), [UA])

    def session_verdict(self):
        con = store.db()
        try:
            row = con.execute("SELECT verdict_class, reasons FROM sessions WHERE id=?", (self.SESSION,)).fetchone()
            return row[0], {r["id"] for r in json.loads(row[1] or "[]")}
        finally:
            con.close()

    def test_headless_sec_ch_ua_from_log_rejudges_visit_as_agent(self):
        view = self.views[0]
        answer = self.post_envelope({
            "v": logs.ENVELOPE_VERSION, "run": "r1", "format": "nginx-agentcake",
            "fields": {"missing": [], "empty": []},
            "records": [{"t": view.opened_ms, "ip": self.person.ip, "m": "GET", "u": view.path, "s": 200,
                         "h": SITE_HOST, "sc": "https",
                         "hd": {"user-agent": self.person.ua, "sec-ch-ua": '"HeadlessChrome";v="149"'}}],
        })
        self.assertEqual((answer.status, json.loads(answer.body)["matched"]), (200, 1))
        verdict_class, reasons = self.session_verdict()
        self.assertEqual(verdict_class, "agent")
        self.assertIn("env.auto.headless-ua-server", reasons)

    def test_cross_site_landing_from_log_records_reason(self):
        view = self.views[0]
        answer = self.post_envelope({
            "v": logs.ENVELOPE_VERSION, "run": "r2", "format": "nginx-agentcake",
            "fields": {"missing": [], "empty": []},
            "records": [{"t": view.opened_ms, "ip": self.person.ip, "m": "GET", "u": view.path, "s": 200,
                         "h": SITE_HOST, "sc": "https",
                         "hd": {"user-agent": self.person.ua, "sec-fetch-site": "cross-site",
                                "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}}],
        })
        self.assertEqual((answer.status, json.loads(answer.body)["matched"]), (200, 1))
        _, reasons = self.session_verdict()
        self.assertIn("env.ext.cross-site-landing", reasons)

    def test_custom_format_omitting_fields_does_not_false_positive_cross_site_landing(self):
        view = self.views[0]
        answer = self.post_envelope({
            "v": logs.ENVELOPE_VERSION, "run": "r3", "format": "nginx-custom",
            "records": [{"t": view.opened_ms, "ip": self.person.ip, "m": "GET", "u": view.path, "s": 200,
                         "h": SITE_HOST, "sc": "https",
                         "hd": {"user-agent": self.person.ua, "sec-fetch-site": "cross-site",
                                "sec-fetch-mode": "navigate", "sec-fetch-dest": "document"}}],
        })
        self.assertEqual((answer.status, json.loads(answer.body)["matched"]), (200, 1))
        _, reasons = self.session_verdict()
        self.assertNotIn("env.ext.cross-site-landing", reasons)
        con = store.db()
        self.addCleanup(con.close)
        self.assertEqual(log_report.last(con)["missing"], [])
        found = evidence.session_evidence(con, self.SESSION)[0]
        self.assertEqual(found["user_agents"]["server"], [self.person.ua])
        self.assertIn("env.ext.cross-site-landing", found["env"].unknown)


class BothListeners(unittest.TestCase):
    """A real `agentcake serve`: /edge answers on 127.0.0.1 and below path_prefix on the public listener."""

    @classmethod
    def setUpClass(cls):
        cls.server = CakeServer(trust_lb=True)
        cls.addClassCleanup(cls.server.remove)
        run_cli(cls.server.env, "secret", "init")
        with open(os.path.join(cls.server.home, "srv_secret"), "rb") as f:
            cls.secret = f.read().strip()

    def post(self, base, body, secret):
        headers = {"Content-Type": "application/json"}
        if secret:
            headers[HEADER] = sign(secret, body, int(time.time() * MS_PER_S))
        return http(base + edge_api.ROUTE, body, headers, "POST")

    def test_unsigned_is_403_and_signed_is_200_on_both_listeners(self):
        body = envelope([record(int(time.time() * MS_PER_S))])
        for base in (self.server.local, self.server.public):
            self.assertEqual(self.post(base, body, None)[0], 403, base)
            self.assertEqual(self.post(base, body, b"y" * 48)[0], 403, base)
            status, _, answer = self.post(base, body, self.secret)
            self.assertEqual(status, 200, base)
            self.assertEqual(json.loads(answer)["records"], 1)

    def test_the_address_sent_is_not_in_the_servers_files(self):
        address = "198.51.100.231"
        body = envelope([record(int(time.time() * MS_PER_S), ip=address)])
        self.assertEqual(self.post(self.server.public, body, self.secret)[0], 200)
        for name, content in stored_files(self.server.home):
            self.assertNotIn(address, content.decode("latin-1"), name)


if __name__ == "__main__":
    unittest.main()
