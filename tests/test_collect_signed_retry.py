"""An upload whose Web Bot Auth result outranks every one its session kept is judged at once (collect.py, judging.py,
detect/schedule.py).

    python3 -I -m unittest discover -s tests -p test_collect_signed_retry.py -v      (from the AgentCake folder)

On the public listener a session is judged at most every public_judge_interval_ms (on this computer judge_interval_ms).
An agent whose first upload's signature a proxy broke (invalid) is judged at once, as an impersonation; its next upload
verifies, a second later, inside the interval, and the session kept that verdict until it went quiet (judge_quiet_s and
the next maintenance round: about 90 seconds in the artifact test of 0.6.7's wheel). Now an upload whose result outranks
every one its session's requests kept as their own (webbotauth.OUTCOME_ORDER, worst first: none, declared, invalid,
verified; results kept apart and a page's claim are not counted: collect._outranks) is judged at once, whatever the
interval. One that does not (the same result again, a worse one, none) waits as before. The upload clock is fixed
(collect.clock_ms), a second between uploads; signed with test_webbotauth's signer.
"""
import http.client
import json
import os
import sys
import time
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from agentcake import collect  # noqa: E402
from agentcake.detect import webbotauth_sessions  # noqa: E402
from agentcake.responses import Request  # noqa: E402
from test_collect import SID, CollectCase, batch  # noqa: E402

STEP_MS = 1000  # between two uploads: well inside public_judge_interval_ms


class SignedRetry(CollectCase):
    settings = {"public_listen": "127.0.0.1:9", "path_prefix": "/cake", "site_domain": "shop.example"}

    def setUp(self):
        super().setUp()
        import test_webbotauth as signing  # the repository's test signer (RFC 8032), keyed for chatgpt.com here
        self.signing = signing
        verifier = webbotauth_sessions.SessionVerifier({"chatgpt.com": [signing.AGENT.jwk]},
                                                       clock=lambda: signing.NOW + 10)
        patcher = mock.patch.object(collect, "_session_verifier", return_value=verifier)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.start_ms = int(time.time() * 1000)
        self.assertGreater(self.cfg("public_judge_interval_ms"), 3 * STEP_MS)

    @staticmethod
    def cfg(name):
        from agentcake import config
        return config.load_cfg()[name]

    def upload(self, seq, signature="valid"):
        """Upload seq of SID to the public listener at start_ms + seq seconds: signed as ChatGPT agent signs, its
        signature "valid", "broken" (one bit changed), "claim" (a Signature-Agent without a signature: declared) or
        None (no signature)."""
        signing, pairs = self.signing, [("Host", "shop.example")]
        if signature == "claim":
            pairs.append(("Signature-Agent", '"https://chatgpt.com"'))
        elif signature:
            pairs = signing.sign(pairs, signing.AGENT, "sig1", ('"@authority"', '"signature-agent";key="sig1"'),
                                 "https://chatgpt.com")
            if signature == "broken":
                pairs = signing.flip_signature_bit(signing.request(pairs)).headers
        headers = http.client.HTTPMessage()
        for name, value in pairs:
            headers[name] = value
        with mock.patch.object(collect, "clock_ms", return_value=self.start_ms + seq * STEP_MS):
            answer = collect.from_public(Request("/collect", {}, headers, json.dumps(batch(seq=seq)).encode()))
        self.assertEqual(answer.status, 204)

    def judged(self):
        """(seconds after start_ms the session was last judged, the verification its verdict names: an invalid
        signature of a name an agent signs as is an impersonation)."""
        judged_ms, detail = self.one("SELECT judged_ms, verdict_detail FROM sessions WHERE id=?", SID)
        return (judged_ms - self.start_ms) // STEP_MS, json.loads(detail)["verification"]

    def test_a_verified_upload_after_a_broken_one_is_judged_at_once(self):
        self.upload(0, "broken")
        self.assertEqual(self.judged(), (0, "impersonation"), "a session's first upload is judged at once")
        self.upload(1, "valid")
        self.assertEqual(self.judged(), (1, "verified"))
        name, detail = self.one("SELECT agent_name, verdict_detail FROM sessions WHERE id=?", SID)
        self.assertEqual((name, json.loads(detail)["name_method"]), ("chatgpt", "signature"))

    def test_an_upload_whose_result_does_not_outrank_the_kept_ones_waits(self):
        """The same result again (a forged one takes the kept result, #44) or none: inside the interval, as
        before."""
        self.upload(0, "valid")
        self.upload(1, "valid")  # the kept result (#44)
        self.upload(2, "broken")  # a later forged one takes the kept result too
        self.upload(3, None)
        self.assertEqual(self.judged(), (0, "verified"))

    def test_a_worse_result_than_the_kept_ones_waits(self):
        """A claim without a signature (declared) after a broken signature (invalid): inside the interval, as
        before."""
        self.upload(0, "broken")
        self.upload(1, "claim")
        self.assertEqual(self.judged(), (0, "impersonation"))

    def test_a_failed_signature_after_another_waits(self):
        self.upload(0, "broken")
        self.upload(1, "broken")
        self.assertEqual(self.judged(), (0, "impersonation"))

    def test_a_first_signature_after_unsigned_uploads_is_judged_at_once(self):
        """No result kept yet ranks lowest (none): a session's first signed upload outranks it."""
        self.upload(0, None)
        self.assertEqual(self.judged(), (0, None))
        self.upload(1, "broken")
        self.assertEqual(self.judged(), (1, "impersonation"))


if __name__ == "__main__":
    unittest.main()
