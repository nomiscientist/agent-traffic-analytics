"""`agentcake logs import` and `agentcake logs formats`: agentcake/logs.py against a real `agentcake serve`.

    python3 -I -m unittest discover -s tests -p test_logs.py -v      (from the AgentCake folder)

The server runs in server mode with trust_lb, the test plays the load balancer and the visitors' browsers: a few
visits upload through the public listener, and the web server's log holds their page requests among other lines and
other visitors. `logs import` reads the log where it is (it is never copied), sends the page requests to /edge signed
with the secret of its CAKE_HOME, and prints counts. Afterwards no file of CAKE_HOME and no output line holds any
address of the log. A missing file, a log of no known format, a cake that does not answer or holds another secret are
errors that say so; --since leaves older lines out; a log without the recommended headers is told which it lacks,
and so is doctor. Each envelope says which headers its format logs (fields.logged), and a log whose format was changed
within the file, as a site does when it takes up the recommended format, is read in both.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import unittest
from dataclasses import replace

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from agentcake import log_formats, logs, netfacts, wording  # noqa: E402
from agentcake.datafiles import load  # noqa: E402
from agentcake.units import MS_PER_S  # noqa: E402
from cake_server import SITE_KEY, CakeServer, free_port, http, run_cli, stored_files  # noqa: E402
from log_samples import LINE_WRITERS, SITE_HOST, USER_AGENTS, Truth  # noqa: E402
import temp_folders  # noqa: E402

LB = netfacts.lb_headers()
VISITORS = (("192.0.2.61", USER_AGENTS[0]), ("198.51.100.62", USER_AGENTS[2]), ("203.0.113.63", USER_AGENTS[4]))
STRANGERS = (("192.0.2.71", USER_AGENTS[1]), ("203.0.113.72", USER_AGENTS[5]))
PAGE_TO_UPLOAD_MS = 1500
PRERENDER = "prefetch;prerender"  # the first visitor's page was prerendered: its page request says so
HEADLESS = {"sec-ch-ua": '"HeadlessChrome";v="149"'}  # on the first two visitors' page requests only (the server half)
HEADLESS_RULE = "env.auto.headless-ua-server"


def now_ms():
    return int(time.time() * MS_PER_S)


def page(t_ms, ip, ua, path="/", status=200):
    headers = {"user-agent": ua, "accept-language": "en-US,en;q=0.9", "sec-fetch-site": "none",
               "sec-fetch-mode": "navigate", "sec-fetch-dest": "document", "sec-fetch-user": "?1"}
    return Truth(t_ms, ip, "GET", path, "HTTP/2.0", status, SITE_HOST, "https", headers)


def visit(server, number, ip, ua):
    """One visitor's first upload through the public listener, as its browser and the load balancer send it; the
    page request that opened the page reached the web server a moment before."""
    opened = now_ms() - PAGE_TO_UPLOAD_MS
    shown = {"t": now_ms(), "ty": "page", "n": 1, "nav": "navigate", "vis": "visible"}  # the page record cake.js sends
    body = json.dumps({"v": 1, "k": SITE_KEY, "s": f"logvisit{number}", "pv": f"pv{number}", "seq": 0, "t": now_ms(),
                       "u": f"https://{SITE_HOST}/", "ua": ua, "r": [], "x": [shown]}).encode()
    headers = {"Content-Type": "text/plain", "User-Agent": ua, LB["ip"]: ip, LB["ja4"]: "", LB["proto"]: "HTTP/2"}
    status = http(server.public + "/collect", body, headers, "POST")[0]
    if status != 204:
        raise AssertionError(f"the visit was not accepted: {status}")
    return opened


def write_log(folder, name, truths, writer="nginx-agentcake-2"):
    path = os.path.join(folder, name)
    with open(path, "w", encoding="utf-8") as f:
        for truth in sorted(truths, key=lambda t: t.t_ms):
            f.write(LINE_WRITERS[writer](truth) + "\n")
    return path


class ImportCommand(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.logs_dir = tempfile.mkdtemp(prefix="agentcake-logs-")  # the web server's, outside CAKE_HOME
        cls.addClassCleanup(temp_folders.delete, cls.logs_dir)
        cls.server = CakeServer(trust_lb=True)
        cls.addClassCleanup(cls.server.remove)  # cleanups run last added first: the server stops before its logs go
        truths = []
        for number, (ip, ua) in enumerate(VISITORS):
            opened = visit(cls.server, number, ip, ua)
            truths += [page(opened, ip, ua), page(opened + 90, ip, ua, "/static/app.css")]
        truths[0] = replace(truths[0], headers=dict(truths[0].headers, **{"sec-purpose": PRERENDER}, **HEADLESS))
        truths[2] = replace(truths[2], headers=dict(truths[2].headers, **HEADLESS))
        for ip, ua in STRANGERS:
            truths.append(page(now_ms() - PAGE_TO_UPLOAD_MS, ip, ua))
        truths.append(page(now_ms() - 3 * 3600 * MS_PER_S, *STRANGERS[0], "/yesterday"))
        cls.addresses = {truth.ip for truth in truths}
        cls.log = write_log(cls.logs_dir, "agentcake.log", truths)
        cls.done = run_cli(cls.server.env, "logs", "import", cls.log)

    def log_rows(self):
        con = self.server.database()
        try:
            rows = con.execute("SELECT session_id, facts FROM requests WHERE seq IS NULL").fetchall()
        finally:
            con.close()
        return [(sid, json.loads(facts)) for sid, facts in rows if json.loads(facts).get("source") == "log"]

    def test_the_page_requests_of_the_visits_are_matched_and_stored(self):
        self.assertEqual(self.done.returncode, 0, self.done.stdout + self.done.stderr)
        self.assertEqual(sorted(sid for sid, _ in self.log_rows()), [f"logvisit{n}" for n in range(len(VISITORS))])

    def test_each_row_keeps_which_headers_the_log_format_logs(self):
        """The import says it (fields.logged), so a header the format logs and the request did not send is known to
        be missing: Sec-Purpose, which a page request made in advance carries."""
        logged = log_formats.named("nginx-agentcake-2").headers_sent()
        self.assertIn("sec-purpose", logged)
        self.assertEqual([facts["logged"] for _, facts in self.log_rows()], [logged] * len(VISITORS))

    def test_a_page_request_made_in_advance_reaches_the_verdict_as_its_line_says(self):
        """From the log line to the verdict: the line's Sec-Purpose goes with its page request, its row keeps it as
        it was sent, and the visit is judged without the page's server half (verdict rule 0): HeadlessChrome in the
        lines' Sec-CH-UA counts for the second visitor's page, not for the prerendered one."""
        rows = dict(self.log_rows())
        self.assertEqual(dict(rows["logvisit0"]["headers"]).get("sec-purpose"), PRERENDER)
        self.assertNotIn("sec-purpose", dict(rows["logvisit1"]["headers"]))
        con = self.server.database()
        try:
            reasons = dict(con.execute("SELECT id, reasons FROM sessions WHERE id IN ('logvisit0', 'logvisit1')"))
        finally:
            con.close()
        prefetch = [r for r in json.loads(reasons["logvisit0"]) if r["id"] == "exclude.prefetch"]
        self.assertEqual([(r["value"], r["facts"]) for r in prefetch],
                         [(PRERENDER, {"page": 1, "purpose": "prerender"})])
        self.assertNotIn("exclude.prefetch", [r["id"] for r in json.loads(reasons["logvisit1"])])
        ids = {sid: [r["id"] for r in json.loads(text)] for sid, text in reasons.items()}
        self.assertEqual((HEADLESS_RULE in ids["logvisit0"], HEADLESS_RULE in ids["logvisit1"]), (False, True))

    def test_the_counts_are_printed(self):
        lines, sent = len(VISITORS) * 2 + len(STRANGERS) + 1, len(VISITORS) + len(STRANGERS) + 1
        self.assertIn(f"{lines} lines", self.done.stdout)
        self.assertIn(f"{sent} page requests sent", self.done.stdout)
        self.assertIn(f"{len(VISITORS)} matched a visit", self.done.stdout)
        self.assertIn(f"{len(STRANGERS) + 1} matched no visit and were dropped", self.done.stdout)

    def test_no_address_of_the_log_is_in_cake_home_or_the_output(self):
        output = self.done.stdout + self.done.stderr
        for name, content in stored_files(self.server.home):
            for address in self.addresses:
                self.assertNotIn(address, content.decode("latin-1"), name)
        for address in self.addresses:
            self.assertNotIn(address, output)

    def test_the_log_file_is_read_where_it_is_and_never_copied(self):
        with open(self.log, "rb") as f:
            first_line = f.readline().strip()
        for name, content in stored_files(self.server.home):
            self.assertNotIn(first_line, content, name)

    def test_importing_again_finds_every_line_imported_already(self):
        again = run_cli(self.server.env, "logs", "import", self.log)
        self.assertIn(f"{len(VISITORS)} were already imported", again.stdout)
        self.assertEqual(len(self.log_rows()), len(VISITORS))

    def test_since_leaves_older_lines_out(self):
        done = run_cli(self.server.env, "logs", "import", self.log, "--since", "1h")
        self.assertIn("1 older than --since", done.stdout)

    def test_to_sends_to_another_cake_with_the_same_secret_and_fails_with_another(self):
        home = tempfile.mkdtemp(prefix="agentcake-logs-web-server-")
        self.addCleanup(shutil.rmtree, home, True)
        env = dict(self.server.env, CAKE_HOME=home)
        done = run_cli(env, "logs", "import", self.log, "--to", self.server.public)
        self.assertEqual(done.returncode, 1)
        self.assertIn("srv_secret", done.stdout + done.stderr)
        with open(os.path.join(home, "srv_secret"), "w", encoding="utf-8") as f:
            f.write("w" * 64)
        done = run_cli(env, "logs", "import", self.log, "--to", self.server.public)
        self.assertEqual(done.returncode, 1)
        self.assertIn("403", done.stdout + done.stderr)
        shutil.copy(os.path.join(self.server.home, "srv_secret"), os.path.join(home, "srv_secret"))
        done = run_cli(env, "logs", "import", self.log, "--to", self.server.public)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("already imported", done.stdout)


class Errors(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="agentcake-logs-errors-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = dict(os.environ, CAKE_HOME=self.home, CAKE_PORT=str(free_port()))  # nothing listens there

    def test_usage(self):
        for words in (["logs"], ["logs", "import"], ["logs", "import", "x.log", "--since", "soon"],
                      ["logs", "import", "x.log", "--format", "nope"],
                      ["logs", "import", "x.log", "--since", "9" * 5000 + "d"],  # int() refuses it: was a traceback
                      ["logs", "import", "x.log", "--since", "99999999d"]):  # back before 1970
            self.assertEqual(run_cli(self.env, *words).returncode, 2, " ".join(words)[:80])

    def test_a_missing_file_is_an_error(self):
        done = run_cli(self.env, "logs", "import", os.path.join(self.home, "missing.log"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("missing.log", done.stdout + done.stderr)

    def test_a_log_of_no_known_format_is_an_error(self):
        path = os.path.join(self.home, "odd.log")
        with open(path, "w", encoding="utf-8") as f:
            f.write("this is not an access log\n")
        done = run_cli(self.env, "logs", "import", path)
        self.assertEqual(done.returncode, 1)
        self.assertIn("--nginx-format", done.stdout + done.stderr)

    def test_nothing_answering_is_an_error_that_says_so(self):
        path = write_log(self.home, "a.log", [page(now_ms(), *VISITORS[0])])
        done = run_cli(self.env, "logs", "import", path)
        self.assertEqual(done.returncode, 1)
        self.assertIn("nothing answers", done.stdout + done.stderr)

    def test_formats_prints_the_recommended_config(self):
        done = run_cli(self.env, "logs", "formats")
        self.assertEqual(done.returncode, 0)
        for spec in load("data/logs.json")["formats"].values():
            for line in spec.get("config", ()):
                self.assertIn(line.strip(), done.stdout)


class FakeSender:
    """Takes the envelopes `logs import` sends in place of an AgentCake, and answers that none matched."""

    def __init__(self, max_body=1_000_000):
        self.max_body, self.envelopes, self.sizes = max_body, [], []

    def post(self, body):
        envelope = json.loads(body)
        self.envelopes.append(envelope)
        self.sizes.append(len(body))
        return {"matched": 0, "duplicates": 0, "unmatched": len(envelope["records"])}


class Envelopes(unittest.TestCase):
    """What `logs import` sends for a log, without an AgentCake to send it to."""

    def read_log(self, lines, log_format, max_body=1_000_000):
        sender = FakeSender(max_body)
        run = logs.Run(log_format, sender, None)
        for line in lines:
            run.add(line)
        run.finish()
        return run, sender.envelopes

    def test_each_envelope_says_which_headers_its_format_logs(self):
        truths = [page(now_ms(), *VISITORS[0])]
        for writer, name in (("nginx-agentcake-2", "nginx-agentcake-2"), ("nginx-agentcake", "nginx-agentcake"),
                             ("caddy-json", "caddy-json"), ("nginx-combined", "combined")):
            log_format = log_formats.named(name)
            _, envelopes = self.read_log([LINE_WRITERS[writer](truth) for truth in truths], log_format)
            with self.subTest(format=name):
                self.assertEqual([envelope["fields"]["logged"] for envelope in envelopes],
                                 [log_format.headers_sent()])
                self.assertEqual(("sec-purpose" in log_format.headers_sent()),
                                 name in ("nginx-agentcake-2", "caddy-json"))

    def test_a_log_whose_format_was_changed_within_it_is_read_whole_one_format_per_envelope(self):
        """The site took up the recommended format: the lines before the change are in the one before it. Both are
        read, and each envelope holds one format's lines with that format's fields; the summary names the format the
        log is in now."""
        opened = now_ms()
        before = [page(opened + k * MS_PER_S, *VISITORS[k]) for k in range(2)]
        after = [page(opened + (10 + k) * MS_PER_S, *VISITORS[k]) for k in range(3)]
        lines = ([LINE_WRITERS["nginx-agentcake"](truth) for truth in before] + ["\x16\x03\x01 not a line"]
                 + [LINE_WRITERS["nginx-agentcake-2"](truth) for truth in after])
        run, envelopes = self.read_log(lines, log_formats.named("nginx-agentcake"))
        self.assertEqual((run.counts["sent"], run.counts["unreadable"]), (5, 1))
        self.assertEqual([(envelope["format"], len(envelope["records"])) for envelope in envelopes],
                         [("nginx-agentcake", 2), ("nginx-agentcake-2", 3)])
        self.assertEqual([envelope["fields"]["missing"] for envelope in envelopes], [["sec-purpose"], []])
        self.assertEqual([envelope["fields"]["logged"] for envelope in envelopes],
                         [log_formats.named(name).headers_sent() for name in ("nginx-agentcake", "nginx-agentcake-2")])
        self.assertIn("(nginx-agentcake-2)", run.summary(os.path.join(tempfile.gettempdir(), "agentcake.log")))

    def test_a_line_of_the_format_before_that_is_sent_nowhere_leaves_the_run_in_its_format(self):
        """After the change an old worker can still write a line in the format before: one that is no page request
        (here a stylesheet) is counted and left out, and the run and its report stay in the format of the lines sent."""
        truth = page(now_ms(), *VISITORS[0])
        stylesheet = replace(truth, target="/a.css", headers=dict(truth.headers, **{"sec-fetch-dest": "style"}))
        run, envelopes = self.read_log([LINE_WRITERS["nginx-agentcake-2"](truth),
                                        LINE_WRITERS["nginx-agentcake"](stylesheet)],
                                       log_formats.named("nginx-agentcake-2"))
        self.assertEqual((run.counts["sent"], run.counts["skipped"]), (1, 1))
        self.assertEqual([(envelope["format"], len(envelope["records"])) for envelope in envelopes],
                         [("nginx-agentcake-2", 1)])
        self.assertEqual(run.fields()["missing"], [])

    def test_a_run_that_sends_no_line_reports_the_format_its_last_line_is_in(self):
        """A run whose lines are all older than --since, in a log that changed format: its report names the format the
        log is in now, so doctor does not name Sec-Purpose as missing again."""
        opened = now_ms()
        lines = ([LINE_WRITERS["nginx-agentcake"](page(opened + k, *VISITORS[k])) for k in range(2)]
                 + [LINE_WRITERS["nginx-agentcake-2"](page(opened + 2, *VISITORS[2]))])
        sender = FakeSender()
        run = logs.Run(log_formats.named("nginx-agentcake"), sender, opened + 60 * MS_PER_S)
        for line in lines:
            run.add(line)
        run.finish()
        self.assertEqual((run.counts["sent"], run.counts["older"]), (0, 3))
        self.assertEqual([(envelope["format"], envelope["fields"]["missing"]) for envelope in sender.envelopes],
                         [("nginx-agentcake-2", [])])

    def test_no_envelope_is_larger_than_the_server_takes_when_its_report_grows(self):
        """The report in an envelope names the always-sent fields no page request had once enough requests came, so
        it can grow within a batch: the room left for records allows for its longest. Pages with a User-Agent only."""
        opened, (ip, ua) = now_ms(), VISITORS[0]
        lines = [LINE_WRITERS["nginx-agentcake-2"](Truth(opened + k, ip, "GET", f"/p{k}", "HTTP/2.0", 200, SITE_HOST,
                                                         "https", {"user-agent": ua, "sec-fetch-dest": "document"}))
                 for k in range(60)]
        for max_body in range(1500, 6000, 37):
            sender = FakeSender(max_body)
            run = logs.Run(log_formats.named("nginx-agentcake-2"), sender, None)
            for line in lines:
                run.add(line)
            run.finish()
            with self.subTest(max_body=max_body):
                self.assertEqual(run.counts["sent"], 60)
                self.assertLessEqual(max(sender.sizes), max_body)

    def test_a_format_of_a_sites_own_reads_only_its_own_lines(self):
        """A format given as the site's own format string replaces no other: a line in another one is unreadable."""
        own = log_formats.from_nginx(load("data/logs.json")["formats"]["nginx-agentcake"]["template"])
        truth = page(now_ms(), *VISITORS[0])
        run, envelopes = self.read_log([LINE_WRITERS["nginx-agentcake"](truth),
                                        LINE_WRITERS["nginx-agentcake-2"](truth)], own)
        self.assertEqual((run.counts["sent"], run.counts["unreadable"]), (1, 1))
        self.assertEqual([envelope["format"] for envelope in envelopes], ["nginx-custom"])


class MissingHeaders(unittest.TestCase):
    """A combined log has none of the recommended headers: the import says which, and so does doctor's check."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="agentcake-logs-combined-")
        cls.addClassCleanup(temp_folders.delete, cls.folder)
        cls.server = CakeServer(trust_lb=True)
        cls.addClassCleanup(cls.server.remove)  # cleanups run last added first: the server stops before its log goes
        path = write_log(cls.folder, "access.log", [page(now_ms(), *VISITORS[0])], writer="nginx-combined")
        cls.done = run_cli(cls.server.env, "logs", "import", path)

    def test_the_import_names_what_the_format_lacks(self):
        self.assertEqual(self.done.returncode, 0, self.done.stdout + self.done.stderr)
        for field in ("host", "accept-language", "sec-fetch-site", "signature"):
            self.assertIn(field, self.done.stdout)

    def test_the_server_keeps_it_for_doctor(self):
        con = sqlite3.connect(os.path.join(self.server.home, "cake.db"))
        self.addCleanup(con.close)
        report = json.loads(con.execute("SELECT value FROM settings WHERE key='log_import'").fetchone()[0])
        self.assertEqual(report["format"], "combined")
        self.assertIn("sec-fetch-dest", report["missing"])

    def test_doctor_names_them_in_a_warning(self):
        doctor = run_cli(self.server.env, "doctor").stdout
        line = next(line for line in doctor.splitlines() if f"] {wording.text('doctor_logs')}: " in line)
        self.assertTrue(line.startswith(f"[{wording.text('doctor_warn')}] "), line)
        self.assertIn("combined", line)
        for field in ("host", "sec-fetch-site", "signature"):
            self.assertIn(field, line)


if __name__ == "__main__":
    unittest.main()
