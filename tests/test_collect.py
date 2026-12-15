"""POST /collect: agentcake/collect.py with collect_store.py, upload.py and site_origin.py.

    python3 -I -m unittest discover -s tests -p test_collect.py -v      (from the AgentCake folder)

Each test posts uploads to the collect view in its own CAKE_HOME. A batch goes into its streams (rrweb, raw input,
signals) with its page view; a batch sent twice is stored once (s, pv, seq); a cake 0.3.4 batch is still stored; an
upload from another site is kept and flagged, and the dashboard leaves it out; uploads and records over the limits
are refused and counted; a full disk budget stops only the replay; the token is taken and linked to its page view;
the session is judged from its chunks (the verdict, judging.py) and the replay reads them (/api/session). The recorded uploads (the lab's 26 sessions,
cake.js itself) are in test_collect_replay.py.
"""
import base64
import gzip
import http.client
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tests"))
import cake_home  # noqa: E402
from agentcake import collect, config, edge_secret, edge_token, evidence, server, store, streams  # noqa: E402
from agentcake.detect import lists, rrweb_events, verdict, webbotauth_sessions  # noqa: E402
from agentcake.responses import Request  # noqa: E402
from api_client import Client  # noqa: E402
import cake_server  # noqa: E402
from agentcake.units import MS_PER_DAY, MS_PER_S  # noqa: E402

KEY = "ck_collect_test"
SID = "5b0e6c2f0d8a4a61b7f4c0b1e2d3a4f5"
PV, PV2 = "c2a8f0e1d2c3b4a5968778695a4b3c2d", "0d9e8f7a6b5c4d3e2f1a0b9c8d7e6f5a"
T0 = 1794518371300
SITE = "https://shop.example.com"


def batch(seq=0, pv=PV, sid=SID, e=3, r=4, x=2, start=0, **fields):
    """A version 1 batch with e rrweb events, r raw records and x signal records."""
    t = T0 + start + seq * 2000
    body = {"v": 1, "k": KEY, "s": sid, "pv": pv, "seq": seq, "t": t + 0.5, "u": SITE + "/demo", "why": "timer",
            "ua": "Mozilla/5.0 (Macintosh) Chrome/149.0.0.0", "wd": False,
            "e": [{"type": 3, "data": {"source": 2, "type": 2, "id": 9, "x": i, "y": i}, "timestamp": t + i}
                  for i in range(e)],
            "r": [{"t": t + i + 0.3, "ty": "pointermove", "cx": i, "cy": 2 * i, "tr": 1} for i in range(r)],
            "x": [{"t": t + i + 0.1, "ty": "page" if i == 0 else "env", "n": 1} for i in range(x)]}
    body.update(fields)
    return body


class CollectCase(unittest.TestCase):
    settings = {}

    def setUp(self):
        cake_home.scratch(self.addCleanup)
        os.environ.pop("CAKE_PORT", None)
        # replays are stored whatever this computer's free disk (disk_min_free_mb, is test_space's)
        config.save_user(site_key=KEY, disk_min_free_mb=0, **self.settings)
        self.con = store.db()
        self.addCleanup(self.con.close)

    def post(self, body, public=False, gz=False, **header_values):
        headers = http.client.HTTPMessage()
        for name, value in header_values.items():
            headers[name.replace("_", "-")] = value
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        return (collect.from_public if public else collect.from_local)(
            Request("/collect", {}, headers, gzip.compress(raw) if gz else raw))

    def stream(self, stream, sid=SID):
        return [(json.loads(text), page) for _, _, text, page in
                streams.read_events(self.con, sid, [stream], with_page=True)]

    def one(self, sql, *args):
        return self.con.execute(sql, args).fetchone()

    def refusal(self, reason):
        return self.one("SELECT posts, records FROM refusals WHERE reason=?", reason)


class WebBotAuth(CollectCase):
    """A signature's @authority is tried as the request's Host, then as the site's other names: its
    site_domain with and without www., and the public address of the subdomain route (public_url). Its @target-uri is
    rebuilt with the query the public listener read: cake.js sends its gzipped batches to collect?z=gzip."""
    settings = {"public_listen": "127.0.0.1:9", "path_prefix": "/cake", "site_domain": "shop.example"}
    BACKEND = "192.0.2.10:8080"  # what nginx's default proxy_set_header Host $proxy_host sends on

    def setUp(self):
        super().setUp()
        import test_webbotauth as signing  # the repository's test signer (RFC 8032), keyed for chatgpt.com here
        self.signing = signing
        verifier = webbotauth_sessions.SessionVerifier({"chatgpt.com": [signing.AGENT.jwk]},
                                                       clock=lambda: signing.NOW + 10)
        patcher = mock.patch.object(collect, "_session_verifier", return_value=verifier)
        patcher.start()
        self.addCleanup(patcher.stop)

    def outcome(self, signed_for, host=BACKEND, forged=False, sid=SID):
        pairs = self.signing.sign([("Host", host)], self.signing.AGENT, "sig1",
                                  ('"@authority"', '"signature-agent";key="sig1"'), "https://chatgpt.com",
                                  authority=signed_for)
        if forged:
            pairs = self.signing.flip_signature_bit(self.signing.request(pairs)).headers
        headers = http.client.HTTPMessage()
        for name, value in pairs:
            headers[name] = value
        answer = collect.from_public(Request("/collect", {}, headers, json.dumps(batch(sid=sid)).encode()))
        self.assertEqual(answer.status, 204)
        return json.loads(self.one("SELECT facts FROM requests WHERE session_id=?", sid)[0])["wba"]["outcome"]

    def test_a_host_replaced_on_the_way_still_verifies_with_the_sites_name(self):
        self.assertEqual(self.outcome("shop.example"), "verified")

    def test_the_sites_name_with_www_verifies_too(self):
        self.assertEqual(self.outcome("www.shop.example"), "verified")

    def test_the_public_address_of_the_subdomain_route_verifies(self):
        self.assertEqual(self.outcome("cake.shop.example"), "invalid", "before public_url is set")
        config.save_user(public_url="https://cake.shop.example")
        self.assertEqual(self.outcome("cake.shop.example", sid=SID[::-1]), "verified")

    def test_a_name_that_is_not_the_sites_or_a_forgery_stays_invalid(self):
        self.assertEqual(self.outcome("elsewhere.example"), "invalid")
        self.assertEqual(self.outcome("shop.example", forged=True, sid=SID[::-1]), "invalid")
        self.assertEqual(self.outcome("shop.example", host="shop.example", sid="f" * 32), "verified", "Host as sent")

    def test_a_gzipped_uploads_signature_over_its_target_uri_verifies_on_the_public_listener(self):
        """Signed the way Google-Agent signs: one signature, g, over @target-uri, @method and its own member of
        Signature-Agent. The signature base is written out here as RFC 9421 2.5 gives it (a Dictionary member's value
        is the member as serialised, quotes included: 2.1.2), not built with httpsig."""
        signing, host = self.signing, "cake.shop.example"
        covered = (f'("@target-uri" "@method" "signature-agent";key="g");created={signing.NOW}'
                   f';expires={signing.NOW + 300};keyid="{signing.keydirectory.thumbprint(signing.AGENT.jwk)}"'
                   ';alg="ed25519";tag="web-bot-auth"')
        base = "\n".join((f'"@target-uri": https://{host}/cake/collect?z=gzip', '"@method": POST',
                          '"signature-agent";key="g": "https://chatgpt.com"', f'"@signature-params": {covered}'))
        signature = base64.b64encode(signing.AGENT.sign(base.encode())).decode()
        headers = {"Host": host, "Content-Type": "text/plain", "Signature-Agent": 'g="https://chatgpt.com"',
                   "Signature-Input": "g=" + covered, "Signature": f"g=:{signature}:"}
        public = server.Listener(("127.0.0.1", 0), server.PublicHandler)  # server mode's public listener, in a thread
        self.addCleanup(public.server_close)
        threading.Thread(target=public.serve_forever, kwargs={"poll_interval": cake_server.POLL_S}, daemon=True).start()
        self.addCleanup(public.shutdown)
        url = f"http://127.0.0.1:{public.server_address[1]}/cake/collect?z=gzip"
        body = gzip.compress(json.dumps(batch()).encode())
        self.assertEqual(cake_server.http(url, body, headers, "POST")[0], 204)
        found = json.loads(self.one("SELECT facts FROM requests WHERE session_id=?", SID)[0])["wba"]
        self.assertEqual((found["outcome"], found["code"], found["signer"]), ("verified", "verified", "chatgpt.com"))

    def public_collect(self):
        """The address of collect on server mode's public listener, answering in a thread."""
        public = server.Listener(("127.0.0.1", 0), server.PublicHandler)
        self.addCleanup(public.server_close)
        threading.Thread(target=public.serve_forever, kwargs={"poll_interval": cake_server.POLL_S}, daemon=True).start()
        self.addCleanup(public.shutdown)
        return f"http://127.0.0.1:{public.server_address[1]}/cake/collect"

    def upload_signed(self, url, seq, label="sig1", broken=False):
        """Upload seq of the session SID to url, signed under label as ChatGPT agent signs; broken: with one bit of
        the signature changed, so that it fails the check as a signature whose signed part a proxy rewrote does."""
        signing = self.signing
        pairs = signing.sign([("Host", "shop.example")], signing.AGENT, label,
                             ('"@authority"', f'"signature-agent";key="{label}"'), "https://chatgpt.com")
        if broken:
            pairs = signing.flip_signature_bit(signing.request(pairs)).headers
        self.assertEqual(cake_server.http(url, json.dumps(batch(seq=seq)).encode(), dict(pairs), "POST")[0], 204)

    def stored(self):
        """(outcome, label) of the Web Bot Auth result kept with each request of SID, in the order they came."""
        rows = self.con.execute("SELECT facts FROM requests WHERE session_id=? ORDER BY rowid", (SID,)).fetchall()
        return [(found["outcome"], found["label"]) for found in (json.loads(facts)["wba"] for facts, in rows)]

    def test_a_valid_signature_after_a_broken_one_verifies_the_session(self):
        """Two uploads of one session to the public listener: the first one's signature is broken, the second arrives
        as its agent signed it. The second is checked and verifies, and collect's verdict of the session names its
        agent, verified by its signature."""
        config.save_user(public_judge_interval_ms=0)  # collect judges each upload
        url = self.public_collect()
        self.upload_signed(url, 0, broken=True)
        self.upload_signed(url, 1)
        self.assertEqual(self.stored(), [("invalid", "sig1"), ("verified", "sig1")])
        name, detail = self.one("SELECT agent_name, verdict_detail FROM sessions WHERE id=?", SID)
        detail = json.loads(detail)  # chatgpt: the name signers.json gives the signer chatgpt.com
        self.assertEqual((name, detail["verification"], detail["name_method"]), ("chatgpt", "verified", "signature"))

    def test_each_upload_of_a_session_whose_signature_keeps_failing_keeps_its_own_result(self):
        """Each upload of a session whose signature keeps failing is checked, and keeps its own result: each is signed
        under a label of its own here."""
        url = self.public_collect()
        for seq, label in enumerate(("a", "b")):
            self.upload_signed(url, seq, label, broken=True)
        self.assertEqual(self.stored(), [("invalid", "a"), ("invalid", "b")])


class VerifierKeys(CollectCase):
    """Signatures are verified with the key directories of the lists in use (keys.json): an update that replaces the
    lists, the monthly one in this process or `agentcake lists update` in another, reaches the verifier without a
    restart."""

    def test_the_verifier_is_made_once_and_again_after_an_update_of_the_lists(self):
        from test_lists_snapshot import copy_bundled, shifted
        lists.reload()
        self.addCleanup(lists.reload)
        first = collect._session_verifier()
        self.assertIs(collect._session_verifier(), first)
        copy_bundled(lists.user_root(), shifted(5))
        self.assertIsNot(collect._session_verifier(), first)


class Streams(CollectCase):
    def test_a_batch_goes_into_its_streams_with_its_page_view(self):
        sent = batch(dr={"e": 1})
        self.assertEqual(self.post(sent).status, 204)
        self.assertEqual(self.stream("rrweb"), [(e, PV) for e in sent["e"]])
        self.assertEqual(self.stream("raw"), [(r, PV) for r in sent["r"]])
        self.assertEqual(self.stream("env"), [(x, PV) for x in sent["x"]])
        row = self.one("SELECT t, url, why, dropped, n_rrweb, n_raw, n_env, token_id FROM batches WHERE session_id=? "
                       "AND pv=? AND seq=0", SID, PV)
        self.assertEqual(row, (sent["t"], SITE + "/demo", "timer", '{"e":1}', 3, 4, 2, None))
        self.assertEqual(self.one("SELECT url, ua, origin FROM sessions WHERE id=?", SID),
                         (SITE + "/demo", sent["ua"], "site"))

    def test_a_batch_sent_twice_is_stored_once(self):
        for _ in range(2):
            self.assertEqual(self.post(batch()).status, 204, "a copy is accepted, so cake.js stops sending it")
        self.post(batch(seq=1))
        self.assertEqual(len(self.stream("rrweb")), 6)
        self.assertEqual(self.one("SELECT COUNT(*) FROM batches")[0], 2)

    def test_the_same_number_from_another_tab_is_another_batch(self):
        """A tab opened from another one copies its sessionStorage: same visit id, its own page view and numbers."""
        self.post(batch(seq=0, pv=PV))
        self.post(batch(seq=0, pv=PV2, start=500))
        pages_seen = [page for _, page in self.stream("rrweb")]
        self.assertEqual(sorted(pages_seen), sorted([PV] * 3 + [PV2] * 3))

    def test_a_cake_034_batch_is_stored_without_a_dedup_key(self):
        old = {"k": KEY, "s": "sess034", "u": SITE + "/", "ua": "Mozilla/5.0",
               "e": [{"type": 3, "timestamp": T0, "data": {"source": 2, "type": 2, "x": 1, "y": 1}}]}
        self.assertEqual(self.post(old).status, 204)
        self.post(old)
        self.assertEqual(self.stream("rrweb", "sess034"), [(old["e"][0], None)] * 2, "0.3.4 had no key: both kept")
        self.assertEqual(self.one("SELECT COUNT(*) FROM batches")[0], 0)

    def test_a_gzip_upload_is_unzipped(self):
        self.assertEqual(self.post(batch(e=50), gz=True).status, 204)
        self.assertEqual(len(self.stream("rrweb")), 50)

    def test_a_session_pruned_by_retention_takes_its_batches_along(self):
        with mock.patch.object(collect, "clock_ms", return_value=T0 - 31 * MS_PER_DAY):  # it ended 31 days ago
            self.post(batch(sid="oldvisit"))
        with mock.patch.object(collect, "clock_ms", return_value=T0):
            self.post(batch(sid="newvisit"))
        store.prune(self.con, 30, T0)
        self.assertEqual([r[0] for r in self.con.execute("SELECT DISTINCT session_id FROM batches")], ["newvisit"])

    def test_records_without_a_time_are_left_out_and_counted(self):
        sent = batch(e=0, r=0, x=0)
        sent["e"] = [{"type": 3}, {"type": 3, "timestamp": T0}]
        self.post(sent)
        self.assertEqual(len(self.stream("rrweb")), 1)
        self.assertEqual(self.refusal("bad_record"), (1, 1))


class Refused(CollectCase):
    settings = {"max_events_per_post": 10, "max_events_per_session": 5}

    def test_wrong_site_key_unreadable_and_keyless_uploads_are_refused_and_counted(self):
        self.assertEqual(self.post(batch(k="ck_other")).status, 403)
        self.assertEqual(self.post(b"not json").status, 400)
        self.assertEqual(self.post(batch(s=None)).status, 400)
        self.assertEqual(self.post(dict(batch(), seq=None)).status, 400)
        self.assertEqual(self.post(gzip.compress(b" " * 20_000_000)).status, 413)
        for reason in ("site_key", "bad_body", "no_session", "bad_batch", "too_large"):
            self.assertEqual(self.refusal(reason)[0], 1, reason)
        self.assertEqual(self.one("SELECT COUNT(*) FROM sessions")[0], 0)

    def test_an_upload_over_the_per_post_limit_is_refused_and_counted(self):
        self.assertEqual(self.post(batch(e=6, r=6, x=0)).status, 413)
        self.assertEqual(self.refusal("post_limit"), (1, 12))
        self.assertEqual(self.one("SELECT COUNT(*) FROM sessions")[0], 0, "nothing of it is stored")

    def test_records_over_the_per_session_limit_are_refused_and_counted(self):
        for seq in range(3):
            self.assertEqual(self.post(batch(seq=seq, e=3, r=1, x=0)).status, 204)
        self.assertEqual(len(self.stream("rrweb")), 5, "the first five, in the order they came")
        self.assertEqual(len(self.stream("raw")), 3, "each stream has its own limit")
        self.assertEqual(self.one("SELECT events_refused FROM sessions WHERE id=?", SID), (4,))
        self.assertEqual(self.refusal("session_limit"), (2, 4))


class OtherSites(CollectCase):
    settings = {"site_domain": "shop.example.com"}

    def test_an_upload_from_another_site_is_kept_flagged_and_left_out_of_the_dashboard(self):
        self.post(batch(sid="fromsite"), Origin=SITE)
        self.post(batch(sid="elsewhere", u="https://copy.example.net/"), Origin="https://copy.example.net")
        self.post(batch(sid="elsewhere", seq=1), Origin=SITE)  # a later upload does not clear the flag
        origins = dict(self.con.execute("SELECT id, origin FROM sessions"))
        self.assertEqual(origins, {"fromsite": "site", "elsewhere": "other"})
        self.assertEqual(len(self.stream("rrweb", "elsewhere")), 6, "still recorded")
        client = Client()
        listing = client.get("/api/sessions").body
        dashboard = client.get("/api/overview").body
        self.assertEqual([row["id"] for row in listing["results"]], ["fromsite"])
        self.assertEqual((listing["counts"]["all"], dashboard["counts"]["all"]), (1, 1), "the dashboard counts only the site's")
        self.assertEqual(client.get("/api/session/elsewhere").status, 404)


class Budget(CollectCase):
    settings = {"budget_mb": 0.0001, "auto_free": False}

    def test_a_full_budget_stops_the_replay_only(self):
        self.assertEqual(self.post(batch()).status, 204)
        self.assertEqual(self.stream("rrweb"), [])
        self.assertEqual(self.one("SELECT events_dropped FROM sessions WHERE id=?", SID), (3,))
        self.assertEqual(len(self.stream("raw")), 4, "raw input and signals are still kept: judging needs them")
        self.assertEqual(len(self.stream("env")), 2)


class Token(CollectCase):
    def test_the_token_is_taken_once_and_linked_to_its_page_view(self):
        edge_secret.create_secret()
        secret = edge_secret.srv_secret()
        served = int(time.time() * MS_PER_S)  # the token's age is checked against this computer's clock
        token = edge_token.sign_payload(secret, {"v": 1, "id": "tok-7", "t": served, "p": "/demo"})
        self.assertEqual(self.post(batch(st=token)).headers.get("X-Cake-Token"), "ok")
        self.assertEqual(self.post(batch(seq=1, st=token)).headers.get("X-Cake-Token"), "dup")
        self.assertIsNone(self.post(batch(st=token)).headers.get("X-Cake-Token"), "a batch sent again is not read again")
        self.assertEqual(self.one("SELECT session_id, path FROM srv WHERE id='tok-7'"), (SID, "/demo"))
        self.assertEqual([r[0] for r in self.con.execute("SELECT token_id FROM batches ORDER BY seq")], ["tok-7"] * 2)


class SaltOrder(CollectCase):
    """A fresh install's first two uploads, the one stamped later stored first: an upload used to take its time before
    it waited for store.LOCK (6 ms apart in a real run through Caddy); it reads it holding the lock now, and a clock set
    back between two uploads does the same. They share one salt: their address hashes match."""
    settings = {"public_listen": "127.0.0.1:9", "path_prefix": "/cake", "trust_lb": True}

    def test_two_first_uploads_that_reach_the_lock_in_reverse_order_share_one_salt(self):
        stamps = iter([T0 + 6, T0])  # the later time is stored first
        with mock.patch.object(collect, "clock_ms", lambda: next(stamps)):
            for seq in (0, 1):
                self.assertEqual(self.post(batch(seq=seq), public=True, X_Cake_Client_IP="203.0.113.7").status, 204)
        rows = [json.loads(facts) for facts, in self.con.execute("SELECT facts FROM requests ORDER BY rowid")]
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["ip_hash"] for row in rows}, {rows[0]["ip_hash"]})
        self.assertEqual({row["net_hash"] for row in rows}, {rows[0]["net_hash"]})


class Clock:
    """collect's clock, a second further on each upload."""

    def __init__(self, start_ms):
        self.ms = start_ms

    def __call__(self):
        self.ms += MS_PER_S
        return self.ms


class Judged(CollectCase):
    def test_the_session_is_judged_from_its_chunks_and_the_replay_reads_them(self):
        sent = [batch(seq=n, e=5, r=0, x=0) for n in range(4)]
        with mock.patch.object(collect, "clock_ms", Clock(T0)):
            for body in sent:
                self.post(body)
        events = [e for body in sent for e in body["e"]]
        client = Client()
        chunks = client.get(f"/api/session/{SID}").body["replay"]["chunks"]
        replay = [event for n in range(len(chunks))
                  for event in client.get(f"/api/session/{SID}/replay", chunk=str(n)).body["events"]]
        self.assertEqual(replay, events)
        # collect judged the first upload, the later ones fell inside judge_interval_ms, and opening the replay
        # judged the session again on everything it sent, read from its chunks (of each event, what is read of it)
        case, raw, rrweb = evidence.session_evidence(self.con, SID)
        self.assertEqual((raw, rrweb), ([], [rrweb_events.input_or_meta(event) for event in events]))
        self.assertEqual(rrweb_events.events_from_rrweb(rrweb), rrweb_events.events_from_rrweb(events))
        expected = verdict.judge(case, raw=raw, rrweb=rrweb)
        row = self.one("SELECT verdict_class, agent_row, agent_name, human_pct, agent_pct, judged_ms >= end_ms "
                       "FROM sessions WHERE id=?", SID)
        self.assertEqual(row, (expected["class"], expected["row"], expected["name"],
                               round(expected["shares"]["human"] * 100), round(expected["shares"]["agent"] * 100), 1))


if __name__ == "__main__":
    unittest.main()
