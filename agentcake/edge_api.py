"""POST /edge: a web server's page requests from its access log, signed with the server half's secret.

`agentcake logs import` (logs.py) reads a log where it lies and sends its page requests here in batches, each an
envelope {"v", "run", "format", "fields", "records"} (data/logs.json "edge"); fields names the recommended headers the
format lacks or leaves empty, and, since 0.6.5, the headers it logs (logged). Only a sender holding this AgentCake's
server-half secret ($CAKE_HOME/srv_secret, the one a site's middleware signs page tokens with) is heard: the header
Cake-Edge-Signature signs the request's time and body with it (edge_signature.py says how).
No signature, another secret, a body changed after signing, a time outside the page tokens' window (the settings
token_max_age_ms and token_max_future_ms), or no secret here: 403, before the body is read. A signed body that is no
envelope: 400. Otherwise log_match.record_lines() matches and keeps the records, log_report.update() adds them to
the import's report, and the answer is their counts as JSON; then the sessions they were kept for, and those whose kept
line took a better copy's result (log_match.py), are judged again (judging.on_log_lines), so that a final verdict takes
its log lines in.

Both listeners answer it (routes.py). The web server that writes the log is usually the load balancer in front of
AgentCake (SERVER.md), the one host the firewall lets reach the public port, and the load balancer's path rules never
forward /edge from the internet; on one machine, `logs import` sends to the local page's port. The records hold
visitors' addresses: log_match looks them up and hashes them, and nothing here keeps or prints them.
"""
import json
from http import HTTPStatus

from agentcake import config, judging, log_formats, log_match, log_report, store
from agentcake.datafiles import load
from agentcake.edge_secret import srv_secret
from agentcake.edge_signature import HEADER, verified
from agentcake.responses import JSON, TEXT, Response
from agentcake.storage_config import now_ms as clock_ms

SPEC = load("data/logs.json")
EDGE = SPEC["edge"]
ROUTE = EDGE["route"]
MAX_RECORDS = EDGE["max_records"]
REPORTED_FIELDS = ("missing", "empty")


def receive(request):
    c, now_ms = config.load_cfg(), clock_ms()
    if not verified(srv_secret(), request.headers.get(HEADER), request.body, now_ms, c):
        return Response(HTTPStatus.FORBIDDEN, "forbidden", TEXT)
    envelope = read_envelope(request.body)
    if envelope is None:
        return Response(HTTPStatus.BAD_REQUEST, "not an envelope of log records", TEXT)
    with store.LOCK:
        con = store.db()
        try:
            before = con.execute("SELECT COALESCE(MAX(rowid), 0) FROM requests").fetchone()[0]
            counts, changed = log_match.record_lines(con, envelope, now_ms, c)
            log_report.update(con, envelope, counts, now_ms)
            matched = [session for (session,) in con.execute(  # the rows record_lines() added: one per matched line
                "SELECT DISTINCT session_id FROM requests WHERE rowid > ?", (before,))]
            matched += sorted(changed.difference(matched))  # a kept line that took a better copy's result
            con.commit()
        finally:
            con.close()
    judging.on_log_lines(matched, now_ms, c)
    return Response(HTTPStatus.OK, json.dumps(counts), JSON)


def read_envelope(body):
    """The envelope in a body ({"run", "format", "fields", "records"}), or None. Its records are checked one by one
    in log_match; here only that they are a list of at most max_records."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):  # also a body that is not UTF-8, or one nested deeper than json reads
        return None
    if not isinstance(data, dict) or data.get("v") != EDGE["version"]:
        return None
    records, run, name, caps = data.get("records"), data.get("run"), data.get("format"), EDGE["max_chars"]
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        return None
    if not (log_match.short_text(run, caps["run"]) and log_match.short_text(name, caps["format"])):
        return None
    fields = data.get("fields") if isinstance(data.get("fields"), dict) else {}
    reported = {kind: _field_names(fields.get(kind), SPEC["recommended"]["fields"]) for kind in REPORTED_FIELDS}
    return {"run": run, "format": name, "records": records,
            "fields": dict(reported, logged=_logged(fields.get("logged"), name, reported["missing"]))}


def _logged(value, format_name, missing):
    """The headers the import says its format logs (fields.logged), without one it also reported missing or, for a
    named format, one that format does not log: a header reads as not sent only where they agree."""
    logged = _field_names(value, SPEC["send_headers"]["names"])
    if logged is None:
        return None
    own = set(log_formats.named(format_name).headers_sent()) if format_name in SPEC["formats"] else None
    return [header for header in logged if header not in (missing or ()) and (own is None or header in own)]


def _field_names(value, known):
    """The names in a list the import sent that are known (data/logs.json's recommended fields, or the headers it
    sends), in that order; None when no list was sent."""
    if not isinstance(value, list):
        return None
    named = {name.lower() for name in value if isinstance(name, str)}
    return [name for name in known if name in named]
