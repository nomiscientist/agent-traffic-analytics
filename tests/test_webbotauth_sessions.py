"""Web Bot Auth over a session's requests (agentcake.detect.webbotauth_sessions.SessionVerifier).

    python3 -I -m unittest discover -s tests -p test_webbotauth_sessions.py -v      (from the repository root)

A verified signature is final for its session: the session's later requests take it without a check. Nothing else is
kept. A signature that fails may be one request's whose signed parts a proxy changed, so each later signed request of
the session is checked, and returns its own result, until one verifies. A request without a signature, or with one
decided before any Ed25519 arithmetic (only a claim, an unknown signer, outside its time window), is not remembered
either. The least recently used session leaves the cache first. Signed with test_webbotauth's signer; a bit flipped in
a signature makes it fail the check as a signature whose signed part a proxy changed does.
"""
import dataclasses, os, sys, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_webbotauth import AGENT, NOW, SHIPPED, flip_signature_bit, request, sign  # noqa: E402
from agentcake.detect import webbotauth, webbotauth_sessions  # noqa: E402
from agentcake.detect.webbotauth import DECLARED, INVALID, NONE, VERIFIED  # noqa: E402

SIGNER = "https://agent.example"
KEYS = {"agent.example": [AGENT.jwk]}


def signed(label="sig1", url=SIGNER, created=NOW):
    """A request signed by AGENT under label for the signer at url, over @authority and its Signature-Agent."""
    return request(sign([], AGENT, label, ('"@authority"', '"signature-agent"'), url, created=created))


def counted():
    """ed25519.verify, counted: one call is one signature's arithmetic."""
    return mock.patch.object(webbotauth.ed25519, "verify", wraps=webbotauth.ed25519.verify)


class Sessions(unittest.TestCase):
    def setUp(self):
        self.good, self.forged = signed(), flip_signature_bit(signed())
        self.sessions = webbotauth_sessions.SessionVerifier(KEYS, SHIPPED, clock=lambda: NOW + 10)

    def test_a_valid_signature_after_a_failed_one_verifies(self):
        """The session's first signed request fails the check, as one whose signed part a proxy changed does; the next
        one, as its agent signed it, verifies."""
        first = self.sessions.verify("s", self.forged)
        second = self.sessions.verify("s", self.good)
        self.assertEqual((first.outcome, first.code), (INVALID, "bad-signature"))
        self.assertEqual((second.outcome, second.code), (VERIFIED, "verified"))

    def test_a_verified_session_is_not_checked_again(self):
        with counted() as verify:
            first = self.sessions.verify("s", self.good)
            later = [self.sessions.verify("s", req) for req in (self.forged, self.good, request([]))]
        self.assertEqual(verify.call_count, 1)
        self.assertEqual(first.outcome, VERIFIED)
        for result in later:
            self.assertIs(result, first)

    def test_a_signature_that_keeps_failing_is_checked_on_each_request(self):
        """Nothing is kept of a failed signature: each signed request of the session is checked and returns its own
        result (each is signed under a label of its own here)."""
        labels = ("a", "b", "c")
        with counted() as verify:
            results = [self.sessions.verify("s", flip_signature_bit(signed(label))) for label in labels]
        self.assertEqual(verify.call_count, len(labels))
        self.assertEqual([(result.outcome, result.label) for result in results], [(INVALID, label) for label in labels])

    def test_unsigned_claimed_and_declared_requests_are_not_remembered(self):
        """Neither in a new session nor after a failed signature: each returns its own result without any Ed25519
        arithmetic, and a valid signature after them verifies."""
        others = (request([]), request([("Signature-Agent", f'"{SIGNER}"')]), signed(url="https://other.example"),
                  signed(created=NOW - 3600))
        expected = [(NONE, "unsigned"), (DECLARED, "claim-only"), (DECLARED, "unknown-signer"), (DECLARED, "expired")]
        for session, before in (("new", ()), ("failed", (self.forged,))):
            with self.subTest(session):
                failed = [self.sessions.verify(session, req).outcome for req in before]
                self.assertEqual(failed, [INVALID] * len(before))
                with counted() as verify:
                    results = [self.sessions.verify(session, req) for req in others]
                self.assertEqual(verify.call_count, 0)
                self.assertEqual([(result.outcome, result.code) for result in results], expected)
                self.assertEqual(self.sessions.verify(session, self.good).outcome, VERIFIED)

    def test_the_least_recently_used_session_leaves_the_cache_first(self):
        """a, used again after b came, stays when c comes, and b leaves: 4 verifications. A cache that dropped the
        first session in instead would drop a, then b, and verify 5 times."""
        small = dataclasses.replace(SHIPPED, session_cache_size=2)
        sessions = webbotauth_sessions.SessionVerifier(KEYS, small, clock=lambda: NOW + 10)
        with counted() as verify:
            for session in ("a", "b", "a", "c", "a", "b"):
                sessions.verify(session, self.good)
        self.assertEqual(verify.call_count, 4, "b, not a, was dropped when c came, so only b is verified again")


if __name__ == "__main__":
    unittest.main()
