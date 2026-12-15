"""Web Bot Auth over a session's requests: SessionVerifier, split from webbotauth.py (the checks of one request).

collect.py checks each signed upload with it, before the upload takes store.LOCK, for the session the batch goes to,
and settles the result with the session it is kept in under the lock (collect.Signature). Its names of webbotauth.py
are read through the module, so that a test that replaces one (webbotauth.verify_request) replaces it here too.
"""
import dataclasses
import threading
import time
from collections import OrderedDict

from agentcake.detect import webbotauth
from agentcake.detect.keydirectory import KeyDirectory


class SessionVerifier:
    """Checks each signed request of a session until one verifies, and keeps that result: nothing outranks it
    (webbotauth.OUTCOME_ORDER), so the session's later requests take it without a check.

    Nothing else is kept: a failed signature may be one request's whose signed parts a proxy changed, and a later
    signature that verifies outranks it in the verdict (evidence.py); a result decided before any Ed25519 arithmetic (no
    signature, or one only declared, such as an unknown signer's or one outside its time window) is cheap to decide
    again. Open-source Web Bot Auth verifiers (cloudflare/web-bot-auth, OpenBotAuth, WebDecoy's) check every request and
    cache keys, never a result; a failure kept for a session would outlast the 5 minutes a DNS resolver may keep one
    (RFC 9520 3.2). Up to settings.session_cache_size sessions are kept, the least recently used leaving first.
    Thread-safe. verify() is known(), else check() and keep(): collect.py checks before it takes store.LOCK, with the
    session it can look up then, and settles the result under the lock with the session the batch is kept in.

    authorities: other names the request's site goes by, tried in order as its @authority when the signature does not
    verify with the request's own. A front door that replaces Host (nginx's default proxy_set_header
    Host $proxy_host, CloudFront, Azure Front Door) changes the authority the verifier rebuilds, not the one the agent
    signed. A signature binds the name it was made for, so a forgery verifies with none of them and stays invalid as
    checked with the request's own name; each name tried costs an Ed25519 verification per failed signature.
    """

    def __init__(self, directory, settings=None, clock=time.time):
        self.settings = settings or webbotauth.default_settings()
        self.directory = directory if isinstance(directory, KeyDirectory) else KeyDirectory(directory, self.settings)
        self.clock = clock
        self._results = OrderedDict()
        self._lock = threading.Lock()

    def verify(self, session_id, request, authorities=()):
        """The session's kept result, else the request's own (check), kept when it verified (keep)."""
        known = self.known(session_id)
        return known if known is not None else self.keep(session_id, self.check(request, authorities))

    def known(self, session_id):
        """The result kept for the session (a verified one), else None."""
        with self._lock:
            if session_id in self._results:
                self._results.move_to_end(session_id)
                return self._results[session_id]
        return None

    def check(self, request, authorities=()):
        """The request's own result, whatever its session: its signatures checked with its own @authority, then with
        each of the other names when it is invalid. Nothing is kept; the caller may check outside its own locks."""
        now_s = self.clock()
        result = webbotauth.verify_request(request, self.directory, now_s, self.settings)
        if result.outcome == webbotauth.INVALID:
            result = self._other_names(request, authorities, now_s) or result
        return result

    def keep(self, session_id, result):
        """Keep a session's result when it verified (only that one: see the class); returns the result."""
        if result.outcome == webbotauth.VERIFIED:
            with self._lock:
                self._results[session_id] = result
                self._results.move_to_end(session_id)
                while len(self._results) > self.settings.session_cache_size:
                    self._results.popitem(last=False)
        return result

    def _other_names(self, request, authorities, now_s):
        """The Verification of the request as made for the first of the other names that verifies it, else None."""
        tried = {request.authority.strip().lower()}
        for authority in authorities:
            name = (authority or "").strip().lower()
            if not name or name in tried:
                continue
            tried.add(name)
            result = webbotauth.verify_request(dataclasses.replace(request, authority=name), self.directory, now_s,
                                               self.settings)
            if result.outcome == webbotauth.VERIFIED:
                return result
        return None
