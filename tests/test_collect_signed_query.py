"""A Web Bot Auth signature over the address cake.js uploads to (collect.py _web_bot_auth): both listeners give collect
the query as the request line sent it, so a signature over @target-uri verifies with a parameter sent twice, an empty
value and escapes in any spelling, and fails when one byte of the query differs from what was signed (a reader that
decoded the query and wrote it again would let %7e stand for the %7E signed).

    python3 -I -m unittest discover -s tests -p test_collect_signed_query.py -v      (from the repository's folder)
"""
import base64
import gzip
import json
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cake_server  # noqa: E402
import test_webbotauth as signing  # noqa: E402  (the repository's test signer (RFC 8032), keyed for chatgpt.com here)
from test_collect import CollectCase, batch  # noqa: E402
from agentcake import collect, server  # noqa: E402
from agentcake.detect import webbotauth_sessions  # noqa: E402

HOST = "cake.shop.example"
# (the query signed, the same with one byte changed): a parameter sent twice with another between, an empty value and
# a key without one, and escapes in the spellings a browser may send (%7E for ~, lower-case hex, + and %20 for a space)
QUERIES = (("z=gzip&a=1&b=2&a=3", "z=gzip&a=1&b=2&a=4"),
           ("z=gzip&a=&b", "z=gzip&a=&c"),
           ("z=gzip&q=%7E%2f+%20%C3%A9", "z=gzip&q=%7e%2f+%20%C3%A9"))


class SignedQuery(CollectCase):
    settings = {"public_listen": "127.0.0.1:9", "path_prefix": "/cake", "site_domain": "shop.example"}

    def setUp(self):
        super().setUp()
        verifier = webbotauth_sessions.SessionVerifier({"chatgpt.com": [signing.AGENT.jwk]},
                                                       clock=lambda: signing.NOW + 10)
        patcher = mock.patch.object(collect, "_session_verifier", return_value=verifier)
        patcher.start()
        self.addCleanup(patcher.stop)

    def listener(self, handler):
        """The port of a server.py listener on 127.0.0.1, answering in a thread as `agentcake serve` does."""
        found = server.Listener(("127.0.0.1", 0), handler)
        self.addCleanup(found.server_close)
        threading.Thread(target=found.serve_forever, kwargs={"poll_interval": cake_server.POLL_S}, daemon=True).start()
        self.addCleanup(found.shutdown)
        return found.server_address[1]

    def outcome(self, port, target, signed, sent, sid):
        """The stored Web Bot Auth outcome of an upload to the listener's path?sent, signed over target?signed the way
        Google-Agent signs: one signature over @target-uri, @method and its own member of Signature-Agent, its base
        written out as RFC 9421 2.5 gives it (as test_collect's gzipped upload is signed)."""
        covered = (f'("@target-uri" "@method" "signature-agent";key="g");created={signing.NOW}'
                   f';expires={signing.NOW + 300};keyid="{signing.keydirectory.thumbprint(signing.AGENT.jwk)}"'
                   ';alg="ed25519";tag="web-bot-auth"')
        base = "\n".join((f'"@target-uri": {target}?{signed}', '"@method": POST',
                          '"signature-agent";key="g": "https://chatgpt.com"', f'"@signature-params": {covered}'))
        signature = base64.b64encode(signing.AGENT.sign(base.encode())).decode()
        headers = {"Host": HOST, "Content-Type": "text/plain", "Signature-Agent": 'g="https://chatgpt.com"',
                   "Signature-Input": "g=" + covered, "Signature": f"g=:{signature}:"}
        path = target.split(HOST, 1)[1]
        body = gzip.compress(json.dumps(batch(sid=sid)).encode())
        self.assertEqual(cake_server.http(f"http://127.0.0.1:{port}{path}?{sent}", body, headers, "POST")[0], 204)
        return json.loads(self.one("SELECT facts FROM requests WHERE session_id=?", sid)[0])["wba"]["outcome"]

    def check(self, port, target):
        for number, (signed, changed) in enumerate(QUERIES):
            with self.subTest(query=signed):
                self.assertEqual(self.outcome(port, target, signed, signed, f"{2 * number + 1:032x}"), "verified")
                self.assertEqual(self.outcome(port, target, signed, changed, f"{2 * number + 2:032x}"), "invalid")

    def test_the_public_listener_gives_collect_the_query_as_sent(self):
        self.check(self.listener(server.PublicHandler), f"https://{HOST}/cake/collect")  # path_prefix /cake

    def test_the_local_listener_gives_collect_the_query_as_sent(self):
        self.check(self.listener(server.LocalHandler), f"http://{HOST}/collect")


if __name__ == "__main__":
    unittest.main()
