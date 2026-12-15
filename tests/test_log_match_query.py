"""A logged page request's query is read for its Web Bot Auth check only, and kept nowhere (agentcake/log_match.py).

    python3 -I -m unittest discover -s tests -p test_log_match_query.py -v      (from the AgentCake folder)

Pull request #39 put the query back into what the public listener checks a signature over, and noted that log_match.py
keeps a logged request's path without its query, so that a signature over @target-uri read from an access log might
not verify either. Every format a log is read in logs the query with the path (nginx's and Apache's request line,
"$request" and "%r"; Caddy's request.uri), `logs import` sends the target as logged, and the check reads it whole: a
signature over @path and @query, or over @target-uri, verifies from each format that logs signatures, and fails once
the logged query is not the one signed. Nothing kept of the line holds the query or depends on it: its facts (what its
requests row keeps), its path and its identity for duplicates are the same for the same request with another query,
but for the signature's outcome. Addresses are documentation addresses (RFC 5737).
"""
import json
import os
import sys
import unittest
from dataclasses import replace

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from agentcake import log_formats, log_match, logs  # noqa: E402
from agentcake.detect import webbotauth  # noqa: E402
from agentcake.units import MS_PER_S  # noqa: E402
from log_samples import FORMAT_OF_SAMPLE, LINE_WRITERS, SIGNER_HOST, SITE_HOST, Truth  # noqa: E402
from test_webbotauth import AGENT, sign  # noqa: E402

T_MS = 1794500000000  # when the request was logged
PATH, QUERY = "/product/42", "color=red&size=m"
SIGNED_FORMATS = ("nginx-agentcake-2", "nginx-agentcake", "apache-agentcake-2", "apache-agentcake", "caddy-json")
COVERED = {"path and query": ['"@authority"', '"@path"', '"@query"', '"signature-agent"'],
           "target-uri": ['"@target-uri"', '"signature-agent"']}
SALT = b"a salt of this test's own"


def directory():
    """The keys published: the test agent's only."""
    return webbotauth.KeyDirectory({SIGNER_HOST: [AGENT.jwk]}, webbotauth.default_settings())


def truth(components, target=f"{PATH}?{QUERY}"):
    """A page request to SITE_HOST over https, signed over components by the test agent for PATH?QUERY."""
    headers = sign([("User-Agent", "Mozilla/5.0 (compatible; TestAgent/1.0)")], AGENT, "sig1", components,
                   url=f"https://{SIGNER_HOST}", created=T_MS // MS_PER_S - 1, target=f"{PATH}?{QUERY}",
                   authority=SITE_HOST)
    return Truth(T_MS, "192.0.2.44", "GET", target, "HTTP/1.1", 200, SITE_HOST, "https",
                 {name.lower(): value for name, value in headers})


def as_received(sample, request):
    """The request as AgentCake's /edge reads it: written to a log in the sample format, read back by `logs import`
    and sent."""
    record = log_formats.named(FORMAT_OF_SAMPLE.get(sample, sample)).parse(LINE_WRITERS[sample](request))
    return logs.to_json(record)


class TheQuery(unittest.TestCase):
    def test_a_signature_over_the_query_verifies_from_each_format_that_logs_signatures(self):
        for sample in SIGNED_FORMATS:
            for covered, components in COVERED.items():
                with self.subTest(sample=sample, covered=covered):
                    record = log_match._well_formed(as_received(sample, truth(components)))
                    self.assertEqual(log_match._Verifier(directory()).check(record)["outcome"], webbotauth.VERIFIED)

    def test_a_logged_query_that_is_not_the_one_signed_does_not_verify(self):
        for sample in SIGNED_FORMATS:
            for covered, components in COVERED.items():
                with self.subTest(sample=sample, covered=covered):
                    changed = replace(truth(components), target=f"{PATH}?color=blue&size=m")
                    record = log_match._well_formed(as_received(sample, changed))
                    self.assertNotEqual(log_match._Verifier(directory()).check(record)["outcome"],
                                        webbotauth.VERIFIED)

    def test_nothing_kept_of_the_line_holds_the_query(self):
        for sample in SIGNED_FORMATS:
            with self.subTest(sample=sample):
                line = self.line(sample, truth(COVERED["target-uri"]))
                self.assertEqual(line.facts[log_match.WEB_BOT_AUTH]["outcome"], webbotauth.VERIFIED)
                self.assertEqual((line.path, line.facts["path"]), (PATH, PATH))
                kept = json.dumps([line.facts, line.path, line.identity])
                for part in (QUERY, "color=red", "size=m", "?"):
                    self.assertNotIn(part, kept)

    def test_nothing_kept_of_the_line_depends_on_the_query_but_the_signatures_outcome(self):
        """Not even a digest: the same request with another query keeps the same, the signature's outcome aside."""
        for sample in SIGNED_FORMATS:
            with self.subTest(sample=sample):
                signed = truth(COVERED["target-uri"])
                first, other = self.line(sample, signed), self.line(sample, replace(signed, target=f"{PATH}?q=1"))
                checks = first.facts[log_match.WEB_BOT_AUTH], other.facts[log_match.WEB_BOT_AUTH]
                self.assertEqual([check["outcome"] for check in checks], [webbotauth.VERIFIED, webbotauth.INVALID])
                self.assertIn("covers", checks[0]["facts"], "what the check keeps is compared")
                self.assertEqual((first.path, first.identity, self.without_signature(first)),
                                 (other.path, other.identity, self.without_signature(other)))

    def test_nor_does_a_signature_over_a_target_that_cannot_be_read(self):
        """Anyone can send a target no signature base can hold (an unclosed IPv6 bracket, logged with a 400): its check
        is kept without the target."""
        for sample in SIGNED_FORMATS:
            with self.subTest(sample=sample):
                unreadable = replace(truth(COVERED["target-uri"]), target=f"http://[{SITE_HOST}{PATH}?{QUERY}",
                                     status=400)
                line = self.line(sample, unreadable)
                self.assertEqual(line.facts[log_match.WEB_BOT_AUTH]["code"], "unrebuildable")
                kept = json.dumps([line.facts, line.path, line.identity])
                for part in (QUERY, "color=red", "size=m", "?"):
                    self.assertNotIn(part, kept)

    def test_nor_does_a_signature_over_a_target_with_no_path(self):
        """A target that is neither a path nor an absolute address (a host and path with no scheme) is kept nowhere
        either, its query included."""
        for sample in SIGNED_FORMATS:
            with self.subTest(sample=sample):
                pathless = replace(truth(COVERED["target-uri"]), target=f"{SITE_HOST}{PATH}?{QUERY}", status=400)
                line = self.line(sample, pathless)
                self.assertEqual(line.facts[log_match.WEB_BOT_AUTH]["code"], "unrebuildable")
                self.assertIn("has no path", json.dumps(line.facts))
                kept = json.dumps([line.facts, line.path, line.identity])
                for part in (QUERY, "color=red", "size=m", "?"):
                    self.assertNotIn(part, kept)

    @staticmethod
    def line(sample, request):
        return log_match._line(0, as_received(sample, request), sample, None, SALT, log_match._Verifier(directory()))

    @staticmethod
    def without_signature(line):
        """The line's facts but its signature's outcome (outcome and code): what else its check keeps stays in."""
        check = line.facts[log_match.WEB_BOT_AUTH]
        return dict(line.facts, **{log_match.WEB_BOT_AUTH: {name: value for name, value in check.items()
                                                            if name not in ("outcome", "code")}})


if __name__ == "__main__":
    unittest.main()
