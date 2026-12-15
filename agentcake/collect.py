"""POST /collect: one upload from cake.js (the counterpart of PostHog 1.0's posthog/api/capture.py, which
also writes what it receives within the request).

An upload (docs/collect-format.md, version 1; cake 0.3.4's batches are still taken) is unzipped and read (upload.py),
and its site key must be this cake's. Its session is the one PostHog's time rules give its activity (session_split.py:
a new session after 30 minutes without activity or 24 hours, also for a script that does not cut its own). Where it
came from is read from its Origin and Referer headers (site_origin.py);
the request's network facts (netfacts.py) from its headers and, on server mode's public listener with trust_lb,
from what the load balancer says about the connection: the visitor's address is looked up in the bundled lists and
hashed, never kept (no other forwarding header is ever read). collect_store.py keeps it: the request's facts; the
batch's key, so a batch sent twice is stored once; the visit; the server-half token; each record in its stream with
its page view, within the limits (settings max_events_per_post, max_events_per_session; field caps in
data/sizes.json). A request that carries Web Bot Auth headers is checked here, where the whole request is at hand
(webbotauth_sessions.SessionVerifier: each signed request of a session until one verifies, the session being the one
session_split.py routes the batch to, so that one cut from a tab after 30 idle minutes is checked on its own; a
signature that does not verify with the request's Host is tried with the site's other names, which a front door that
replaces Host leaves out), before the upload takes store.LOCK, rarely under it (Signature: the checks cost milliseconds,
which other requests used to wait for), and the result is kept with the request's facts for the verdict (evidence.py).
Sessions older than the retention are pruned.
The upload's time is read once it holds store.LOCK: it names the hour's file its chunks are written to, which must not
be one a maintenance round has already noted as finished (chunk_erase.py).
Only after the transaction is committed does judging.on_data decide whether to judge the session now (schedule.py: each
batch now, but a session that keeps sending at most every judge_interval_ms on this computer and
public_judge_interval_ms on the public listener, and at once a batch whose Web Bot Auth result outranks every one its
session's requests kept as their own, read before it is kept: _outranks; the maintenance round and an opened page do the
rest).

Answers 204, also to a copy of a batch already kept (so cake.js stops sending it), with X-Cake-Token when a token was
read: ok | dup | reuse | replay | stale | bad | off (edge_token.take_token; reuse is a stored copy of a page, after a
304 or going back, showing an earlier page view's token). A refused upload gets its status (400 unreadable, 403
another site key, 413 too large or too many records) and is counted in the refusals table. On the public listener a
visit cannot mark itself a test.
"""
import json
import threading
from http import HTTPStatus
from urllib.parse import urlsplit

from agentcake import collect_store, config, evidence, judging, netfacts, session_split, site_origin, store, upload
from agentcake.datafiles import load, sizes
from agentcake.detect import httpsig, lists, webbotauth, webbotauth_sessions
from agentcake.responses import HTML, TEXT, Response
from agentcake.storage_config import now_ms as clock_ms

FETCH_METADATA_PREFIX = "sec-fetch"  # the browser's Sec-Fetch-* request headers (W3C Fetch Metadata)
TOKEN_STATUS_HEADER = "X-Cake-Token"
HEADERS = load("data/edge.json")["headers"]
COLLECT_METHOD = "POST"  # protocol: cake.js uploads with POST (docs/collect-format.md)
HOST = "Host"  # protocol: the request's authority (RFC 9110 7.2), what a Web Bot Auth signature's @authority covers
# The public listener sits behind a TLS-terminating load balancer (SERVER.md); the local one is plain HTTP.
SCHEMES = {True: "https", False: "http"}  # protocol: URI schemes
_verifier = []  # (the lists it was made from, their webbotauth_sessions.SessionVerifier): _session_verifier()
_VERIFIER_LOCK = threading.Lock()  # guards _verifier


def from_local(request):
    return collect(request, public=False)


def from_public(request):
    return collect(request, public=True)


def collect(request, public):
    c = config.load_cfg()
    try:
        batch = read(request.body, c)
    except upload.Refused as refusal:
        store.locked(lambda con: collect_store.count(con, refusal.reason, refusal.records, clock_ms()))
        return Response(refusal.status, refusal.reason, TEXT)
    visit = _visit(request, batch, c, public)
    signature = _web_bot_auth(request, batch, c, public)  # checked before the upload takes its turn and the lock
    with store.serving():  # it may take the lock twice: a round judging meanwhile takes no turn in between
        with store.LOCK:
            now = clock_ms()  # holding the lock: a round that noted the hour's files ran before it or runs after
            con = store.db()
            try:
                batch = session_split.route(con, batch)
                outranks = False
                if signature is not None:  # settled with the session the batch belongs to (route)
                    checked = visit.facts[evidence.WEB_BOT_AUTH] = signature.settle(batch.session)
                    outranks = _outranks(con, batch.session, checked["outcome"])
                before = judging.state(con, batch.session)
                kept = collect_store.record(con, batch, visit, now, c)
                store.prune(con, c.get("retention_days", 0))
                con.commit()
            finally:
                con.close()
        if not kept.copy:
            judging.on_data(batch.session, before, now, public, c, outranks)
    # The token's fate is told to cake.js only as a status: a stale or forged token is not an error for the visitor.
    return Response(HTTPStatus.NO_CONTENT, b"", HTML, {TOKEN_STATUS_HEADER: kept.token} if kept.token else {})


def read(body, c):
    """The Batch of an upload, or upload.Refused. A gzipped upload may unzip to as much as the local listener reads."""
    data = upload.parse(upload.decode_body(body, c["local_max_body_bytes"]))
    if not c.get("site_key") or data.get("k") != c["site_key"]:
        raise upload.Refused("site_key", HTTPStatus.FORBIDDEN)
    return upload.read_batch(data, sizes()["max_chars"], c["max_events_per_post"])


def _visit(request, batch, c, public):
    headers = request.headers
    cap = sizes()["max_chars"]["sec_fetch_value"]
    sec_fetch = json.dumps({k: v[:cap] for k, v in headers.items() if k.lower().startswith(FETCH_METADATA_PREFIX)})
    origin = site_origin.classify(headers, batch.url, c, public)
    net, address = netfacts.net_facts(headers, c) if public else (None, None)
    facts = netfacts.request_facts(headers, origin, net is not None, netfacts.look_up(address))
    return collect_store.Visit(origin=origin, sec_fetch=sec_fetch, net=net, address=address, public=public, facts=facts)


def _web_bot_auth(request, batch, c, public):
    """The Signature of a request carrying Signature-Input or Signature-Agent: checked now, unless the session it goes
    to (session_split.peek) has a kept result; None for a request without them, or when the bundled lists cannot be read
    (doctor says why). The target is the path and the query as the request line sent them (the public listener's
    path_prefix put back), byte for byte. A proxy on the way may still have changed them, so a signature over the path
    or query may not verify: verdict.json's signature_proxy_components then make it "could not verify", never
    impersonation by itself (the published ranges still check its name). The authority is the request's Host, then the
    site's other names (site_authorities). The session it is checked for is the one the batch goes to as the database
    stands before the lock (session_split.peek, on a connection of its own: the database's write-ahead log lets it read
    while another request writes)."""
    headers = request.headers
    if not (headers.get(HEADERS["signature_input"]) or headers.get(HEADERS["signature_agent"])):
        return None
    try:
        verifier = _session_verifier()
    except lists.ListsError:
        return None
    query = request.query_string
    target = ((c.get("path_prefix") or "") if public else "") + request.path + ("?" + query if query else "")
    signed = httpsig.Request(COLLECT_METHOD, SCHEMES[public], headers.get(HOST) or "", target, list(headers.items()))
    con = store.db()
    try:
        session = session_split.peek(con, batch)
    finally:
        con.close()
    return Signature(verifier, signed, site_authorities(c), session)


class Signature:
    """A signed request's Web Bot Auth check, made before the upload takes its turn (store.serving) and store.LOCK: an
    Ed25519 verification for each signature and each name tried, up to 16 for one request (settings.max_signatures, each
    tried with the Host and three other names), took milliseconds, and every other upload, page and the maintenance
    round waited for the lock meanwhile. It is checked for the session the batch goes to then: a session with a kept
    result (one that verified) is not checked again (webbotauth_sessions.SessionVerifier, #44). settle(session), under
    the lock, gives the result of the session route() keeps the batch in, as evidence.py reads it: that session's kept
    result, else the request's own, kept when it verified. Another request of the tab may have moved where its batches
    go meanwhile; only when the session looked up before had a kept result (nothing was checked) and the one under the
    lock has none is the request checked there, under the lock."""

    def __init__(self, verifier, signed, authorities, session):
        self.verifier, self.signed, self.authorities = verifier, signed, authorities
        self.result = None if verifier.known(session) is not None else verifier.check(signed, authorities)

    def settle(self, session):
        result = self.verifier.known(session)
        if result is None:
            own = self.result if self.result is not None else self.verifier.check(self.signed, self.authorities)
            result = self.verifier.keep(session, own)
        return {name: getattr(result, name) for name in evidence.VERIFICATION_FIELDS}


def _outranks(con, session_id, outcome):
    """Whether a Web Bot Auth outcome is better than every one the session's requests kept as their own
    (webbotauth.OUTCOME_ORDER; none when they kept none): then the session is judged at once (schedule.py), as its
    verdict may now read a better result. Results kept apart (wba_elsewhere) and a page's claim (its server half) are
    not counted: an own result can change the verdict past an equal one of those. Read newest first (the requests_s
    index: session_id, recv_ms), where a signed session's requests most often have one as good."""
    order = webbotauth.OUTCOME_ORDER
    as_good = order[order.index(outcome):]
    if len(as_good) == len(order):  # none: no signature result outranks no other
        return False
    marks, path = ", ".join("?" * len(as_good)), f"$.{evidence.WEB_BOT_AUTH}.outcome"
    found = con.execute(f"SELECT 1 FROM requests WHERE session_id=? AND json_extract(facts, ?) IN ({marks}) "
                        "ORDER BY recv_ms DESC LIMIT 1", (session_id, path, *as_good)).fetchone()
    return found is None


def _session_verifier():
    """The verifier of the key directories in the lists in use, made on first use and again once lists.current() gives
    another object, which it does only when it has read the lists from another copy (an update's new copy, or another in
    place of one that is gone): the copy in use stays the same object while its files are as they were, and after a read
    that failed; a new verifier keeps no session's result yet. Raises lists.ListsError when the lists cannot be read.
    Uploads may ask for it at the same time, before store.LOCK: the lists are read under _VERIFIER_LOCK, so the verifier
    in place is the one of the lists read last, and each upload gets the one in place."""
    # the lists read under it too: a verifier of lists read earlier never replaces that of lists read later
    with _VERIFIER_LOCK:
        snapshot = lists.current()
        if not _verifier or _verifier[0][0] is not snapshot:
            _verifier[:] = [(snapshot, webbotauth_sessions.SessionVerifier(snapshot.key_directories()))]
        return _verifier[0][1]


def site_authorities(c):
    """The names an agent may have signed a request to the site for: its site_domain with and without
    www., then the host of public_url (the subdomain route's address, cake.example.com), each once; none unset."""
    names = []
    domain = (c.get("site_domain") or "").strip().lower()
    if domain:
        www = site_origin.WWW  # the label a site's main name is also served under (www.example.com)
        names += [domain, domain[len(www):] if domain.startswith(www) else www + domain]
    public_host = urlsplit(c.get("public_url") or "").netloc.lower()  # an origin: config.py refuses anything else
    if public_host and public_host not in names:
        names.append(public_host)
    return names
