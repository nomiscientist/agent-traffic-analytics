"""collect.py checks an upload's Web Bot Auth signature before the upload takes store.LOCK.

    python3 -I -m unittest discover -s tests -p test_collect_signature_lock.py -v      (from the AgentCake folder)

A check costs an Ed25519 verification for each signature and each of the site's names tried: up to about 92 ms of CPU
on the owner's Mac (four forged signatures, three other names), and every other upload, page and the maintenance round
waited for store.LOCK meanwhile. Now the signature is checked before the lock, for the session the batch goes to as
the database stands then, and the result is settled under the lock with the session route() gives the batch there.
#44's rule stays: only a verified result is kept for a session, and that session's later uploads take it without a
check. A session never gets another session's result: when the session under the lock is not the one looked up before
it, that session's own kept result is taken, else this request's own check (made under the lock only when the session
looked up before had verified, so nothing was checked). Signed with test_webbotauth's signer, as ChatGPT agent signs.
"""
import http.client
import json
import os
import sys
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from agentcake import collect, session_split, store  # noqa: E402
from agentcake.detect import webbotauth, webbotauth_sessions  # noqa: E402
from agentcake.responses import Request  # noqa: E402
from test_collect import PV, PV2, SID, CollectCase, batch  # noqa: E402

OTHER = "0f1e2d3c4b5a69788796a5b4c3d2e1f0"  # another tab, with a page view of its own (PV2)
SESSION_VERIFIER = collect._session_verifier  # the real one, which SignatureOutsideTheLock replaces


class SignatureOutsideTheLock(CollectCase):
    settings = {"public_listen": "127.0.0.1:9", "path_prefix": "/cake", "site_domain": "shop.example",
                "public_url": "https://cake.shop.example"}

    def setUp(self):
        super().setUp()
        import test_webbotauth as signing  # the repository's test signer (RFC 8032), keyed for chatgpt.com here
        self.signing = signing
        verifier = webbotauth_sessions.SessionVerifier({"chatgpt.com": [signing.AGENT.jwk]},
                                                       clock=lambda: signing.NOW + 10)
        for patcher in (mock.patch.object(collect, "_session_verifier", return_value=verifier),
                        mock.patch.object(webbotauth, "verify_request", side_effect=self.watched)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.checks = []  # for each signature check: whether store.LOCK was held

    def watched(self, *args, **kwargs):
        self.checks.append(store.LOCK.locked())
        return self.verify_request(*args, **kwargs)

    verify_request = staticmethod(webbotauth.verify_request)

    def upload(self, sid=SID, seq=0, broken=False, labels=("sig1",), host="shop.example", start=0):
        """Post seq of the tab sid to the public listener's collect, signed under each label as ChatGPT agent signs
        (broken: one bit of each signature changed, as a proxy that rewrote a signed part leaves it; start: ms added
        to the batch's times)."""
        signing, pairs = self.signing, [("Host", host)]
        for label in labels:
            pairs = signing.sign(pairs, signing.AGENT, label, ('"@authority"', f'"signature-agent";key="{label}"'),
                                 "https://chatgpt.com")
        if broken:
            pairs = signing.flip_signature_bit(signing.request(pairs)).headers
        headers = http.client.HTTPMessage()
        for name, value in pairs:
            headers[name] = value
        body = batch(seq=seq, sid=sid, pv=PV2 if sid == OTHER else PV, start=start)
        answer = collect.from_public(Request("/collect", {}, headers, json.dumps(body).encode()))
        self.assertEqual(answer.status, 204)

    def outcomes(self, sid=SID):
        rows = self.con.execute("SELECT facts FROM requests WHERE session_id=? ORDER BY rowid", (sid,)).fetchall()
        return [json.loads(facts)["wba"]["outcome"] for facts, in rows]

    def test_a_forged_signature_is_checked_outside_the_lock(self):
        """The costly case: four forged signatures, each tried with the request's Host (a back end's address, as
        nginx's default proxy_set_header Host $proxy_host sends it) and the site's three names."""
        self.upload(broken=True, labels=("a", "b", "c", "d"), host="192.0.2.10:8080")
        self.assertEqual(self.outcomes(), ["invalid"])
        self.assertEqual(self.checks, [False] * 4, "the request's Host, then the site's three names")

    def test_a_valid_signature_is_checked_outside_the_lock(self):
        self.upload()
        self.assertEqual(self.outcomes(), ["verified"])
        self.assertEqual(self.checks, [False])

    def test_a_verified_sessions_later_uploads_take_its_result_without_a_check(self):
        """#44: the first upload verifies; the next ones, a forged one too, take its result, and no Ed25519
        verification is made for them."""
        with mock.patch.object(webbotauth.ed25519, "verify", wraps=webbotauth.ed25519.verify) as arithmetic:
            self.upload(seq=0)
            self.assertEqual(arithmetic.call_count, 1)
            self.upload(seq=1)
            self.upload(seq=2, broken=True)
            self.assertEqual(arithmetic.call_count, 1)
        self.assertEqual(self.outcomes(), ["verified"] * 3)

    def test_each_failed_upload_is_checked_until_one_verifies(self):
        """Nothing but a verified result is kept: each signed upload is checked, outside the lock, until one
        verifies."""
        self.upload(seq=0, broken=True)
        self.upload(seq=1, broken=True)
        self.upload(seq=2)
        self.upload(seq=3)
        self.assertEqual(self.outcomes(), ["invalid", "invalid", "verified", "verified"])
        self.assertEqual(self.checks, [False] * 7, "each failed one with its Host and the site's two other names, "
                                                   "then the one that verifies; the fourth takes the kept result")

    def test_a_session_never_takes_the_result_another_one_verified(self):
        """Another request of the tab moved where its batches go between the look-up before the lock and route():
        the session looked up before had verified, so nothing was checked, and the batch goes to a session that has
        not. The request is checked then, and gets its own result (not kept: it did not verify)."""
        self.upload(sid=OTHER)  # OTHER verifies
        with mock.patch.object(session_split, "peek", return_value=OTHER):
            self.upload(broken=True)  # SID: looked up as OTHER before the lock
        self.assertEqual(self.outcomes(OTHER), ["verified"])
        self.assertEqual(self.outcomes(), ["invalid"])
        self.assertEqual(self.checks, [False] + [True] * 3, "the forged one only once its session was known, under the "
                                                         "lock: with its Host and the site's two other names")

    def test_a_tab_cut_after_its_idle_time_is_looked_up_as_its_new_session(self):
        """A tab that verified and then sent nothing for longer than session_split's idle time goes on in a new
        session: the look-up before the lock gives that session, as route() cuts it there (session_split.peek), so a
        forged upload in it is checked before the lock and gets its own result, not the first session's."""
        self.upload(seq=0)
        self.upload(seq=1, broken=True, start=session_split.RULES["idle_ms"] + 60_000)
        order = [sid for sid, in self.con.execute("SELECT session_id FROM requests ORDER BY rowid")]
        self.assertEqual(order[0], SID)
        self.assertNotEqual(order[1], SID)
        self.assertEqual((self.outcomes(), self.outcomes(order[1])), (["verified"], ["invalid"]))
        self.assertEqual(self.checks, [False] * 4, "the first upload, then the forged one with its Host and the site's "
                                                   "two other names, all before the lock")

    def test_a_session_that_verified_meanwhile_gives_its_kept_result(self):
        """The other way round: the session looked up before the lock had not verified (the request was checked),
        and the one route() gives under the lock has: its kept result is taken, not this request's."""
        self.upload()  # SID verifies
        with mock.patch.object(session_split, "peek", return_value=OTHER):
            self.upload(seq=1, broken=True)
        self.assertEqual(self.outcomes(), ["verified", "verified"])
        self.assertEqual(self.checks, [False] * 4, "the forged one before the lock: its Host and two other names")


class NoKeys:
    """lists.current()'s stand-in: lists without a key directory."""

    def key_directories(self):
        return {}


class TheVerifiersLists(unittest.TestCase):
    def test_the_lists_are_read_under_the_verifiers_own_lock(self):
        """Uploads ask for the verifier before store.LOCK, so several at a time. The lists are read under the
        verifier's own lock, so the verifier in place is the one of the lists read last: an upload that read older
        lists before an update can't put their verifier in place of the new lists' one after it."""
        held, read = [], [NoKeys(), NoKeys()]

        def current():
            held.append(collect._VERIFIER_LOCK.locked())
            return read[len(held) - 1]

        with (mock.patch.object(collect, "_verifier", []),
              mock.patch.object(collect.lists, "current", side_effect=current)):
            first, second = SESSION_VERIFIER(), SESSION_VERIFIER()
            self.assertIs(collect._verifier[0][0], read[1])
        self.assertIsNot(first, second)
        self.assertEqual(held, [True, True])


if __name__ == "__main__":
    unittest.main()
