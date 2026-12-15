"""The listeners: the local page on 127.0.0.1, server mode's public listener (0.3.3), and the dashboard at a web address.

serve() runs the local listener on 127.0.0.1:<port>, when public_listen is set the public one in a thread, when
dashboard_listen and dashboard_url are set the dashboard listener in another (dashboard_server.py), the upkeep of
the replay chunks in another (maintenance.py), and in another the daily check for the monthly update of the lists and
the city database (updates.py, while lists_auto_update is on), which runs the update in a process of its own. Each
request is answered by the view routes.py names for it, gzipped for the page's own request when it is a JSON answer
of the API (compression.py). The local listener lets any origin post to collect (a site on
this computer, such as a dev server on another port, sends its visits there) and to nothing else: no other answer
carries CORS headers, so no other site's page can read the local pages' data (/api also checks Host and Origin,
api/answers.py). The public listener answers only below path_prefix. All three read a POST's body only when one
Content-Length of digits frames it, within local_max_body_bytes on the local listener and public_max_body_bytes on the
other two (body_length): anything else is refused unread, 400, 411 for Transfer-Encoding (http.server reads no
chunked body) or 413, and the connection closed, since what is left of the body on it could be taken for the next
request; a POST to no route on the public listener too (404). Such a connection is closed as RFC 9112 9.6 asks
(linger), so that the client reads the answer: closed at once, with the body unread, it would be reset; not when its
headers frame no body (a Content-Length of 0, 00 too). So is
one that http.server answers itself (a request line or headers it cannot read, a method no do_ method answers), before
any body and whatever its headers say: they may not have been read. On the subdomain route the website's
pages (https://www.example.com) send to another origin (https://cake.example.com), so its collect, and only collect,
answers CORS the way PostHog 1.0.0's capture did (posthog/api/capture.py cors_response, MIT; the approach, not its
code): the request's own Origin may read the answer, which is empty, and a preflight gets 204. That is any origin:
whether a visit counts as the website's is site_domain's to say (site_origin.py), and an answer a page could not read
would only make cake.js send the same batch again on every tick. Without credentials: cake.js sends no cookie.
SIGINT and SIGTERM end serve() cleanly, and so does POST /api/stop, which `agentcake stop` sends on Windows, where no
signal asks a process to end (api/stop.py). A port takes one listener: a second AgentCake on the same port fails to
start (Listener.server_bind). One process at a time owns a data folder: serve() takes the folder's owner.lock
(locks.owner) before it writes anything or binds a port, and holds it until it returns; one that cannot have it within
owner_wait_s says which process has which folder and returns 1, with no port bound and nothing written (a second cake of
one folder, on another port, used to run beside the first, both writing cake.db and the replay chunks). A request whose
answer fails, GET, POST or OPTIONS (its view raises, or what it answers cannot be written: a body UTF-8 cannot hold, a header
Latin-1 cannot), is answered 500 and its connection closed, with one line in the log instead of the traceback, the error
cut to log_error characters (data/sizes.json, wording.error_line); one that fails once its headers went out is closed,
with one line too: anyone can send a request, and whatever it makes a view raise, it writes no more than that line
(guarded). A Content-Length is read as digits.py reads a number anyone can send: one of more digits than the limit has
is too large without int(), which refuses a number of thousands of digits.
A client has header_s to send a request's line and headers, and its body must keep coming at body_min_rate_bytes_per_s
once body_idle_s have passed; no read waits longer than wait_s, and the client must take each answer within wait_s
(data/listener.json, from nginx's, Caddy's and Apache httpd's defaults). One that misses a deadline is dropped without
an answer or a line in the log, as http.server drops a connection whose read timed out: a client that sent a byte now
and then (slowloris) used to hold a thread, and its connection, for as long as it liked (slow_clients.py). The public
listener answers at most max_connections connections at once, and any more 503 with Retry-After (listener_cap.py).
"""
import contextlib
import functools
import re
import socket
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from time import monotonic
from urllib.parse import parse_qs, urlsplit

from agentcake import __version__, addresses, digits, liveness, locks, maintenance, paths, process_memory, routes
from agentcake import store, updates, warm
from agentcake.api import stop as stop_api
from agentcake.compression import compressed
from agentcake.config import LOCAL_HOST, base_url, ensure_cfg, load_cfg
from agentcake.datafiles import load
from agentcake.edge_secret import srv_secret
from agentcake.listener import Listener
from agentcake.listener_cap import BUSY, Bounded
from agentcake.netfacts import ranges
from agentcake.slow_clients import Deadlines, TooSlow
from agentcake.responses import HTML, JS, TEXT, Request, not_found
from agentcake.serve_stop import stop_on_signals, stop_serving
from agentcake.wording import error_line, one_line, product, text

# What a browser writes in Origin (RFC 6454, section 7): "null" for an opaque origin (a sandboxed page, a file), else
# scheme://host[:port], the host a name, an IPv4 address or an IPv6 one in brackets. Only such a value is sent back:
# a header's value goes into the answer as it is.
SCHEME, HOST, PORT = r"[A-Za-z][A-Za-z0-9+.-]*", r"(?:[A-Za-z0-9._~-]+|\[[0-9A-Fa-f:.]+\])", r"(?::[0-9]+)?"
ORIGIN = re.compile(f"null|{SCHEME}://{HOST}{PORT}")  # protocol: RFC 6454's serialized origin
PREFLIGHT = {"Access-Control-Allow-Methods": "POST", "Access-Control-Allow-Headers": "Content-Type"}  # what cake.js sends
CONTENT_LENGTH, TRANSFER_ENCODING = "Content-Length", "Transfer-Encoding"  # protocol: a body's framing (RFC 9112 6)
OWS = " \t"  # protocol: the spaces and tabs around a field's value, not part of it (RFC 9110 5.5, 5.6.3)
REFUSED_BODY = {HTTPStatus.BAD_REQUEST: "bad length", HTTPStatus.LENGTH_REQUIRED: "length required",
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE: "too large"}  # answer bodies, as "not found" is
FAILED_BODY = "server error"  # the answer's body when a view fails (guarded)
# The answers a browser may keep: the page script, and a 304 for it, which carries the Cache-Control its 200 would
# (RFC 9110 15.4.5). Any other answer of the public listener is no-store.
SCRIPT_KEPT = (HTTPStatus.OK, HTTPStatus.NOT_MODIFIED)


def answer(table, method, request):
    """The view's answer; a GET's within store.serving() (store.answered)."""
    view = routes.resolve(table, method, request.path)
    return store.answered(method, lambda: view(request)) if view else not_found()


def linger(connection):
    """Before a connection whose request body was left unread is closed (RFC 9112 9.6): its sending half is closed,
    then what the client still sends is read and dropped until it closes or data/listener.json's linger_s have passed.
    Closed at once with data unread, the connection would be reset, and a client still sending the body could lose
    the answer before reading it: Windows drops what it has not read yet, so a 413 came as a lost connection, and
    cake.js keeps a batch it could not send to send it again. Apache httpd closes the same way (ap_lingering_close,
    server/connection.c, Apache-2.0; the approach, not its code), for 2 s at most when it guards against floods."""
    settings = load("data/listener.json")
    deadline = monotonic() + settings["linger_s"]
    with contextlib.suppress(OSError):  # a client already gone, or the time up (TimeoutError)
        connection.shutdown(socket.SHUT_WR)
        while (left := deadline - monotonic()) > 0:
            connection.settimeout(left)
            if not connection.recv(settings["linger_read_bytes"]):
                break


class LocalHandler(Deadlines, BaseHTTPRequestHandler):
    body_left_unread = False  # set by leave_body_unread(): finish() then lingers
    headers_out = False  # set once an answer's headers went out (flush_headers): its status can no longer change
    cors = False  # whether a 500 answering this request carries CORS headers, as collect's answers do (guarded)

    def log_message(self, *a):
        pass

    def version_string(self):
        """The Server header, on every listener and http.server's own answers too: the product's name, not http.server's
        and Python's versions, which the public listener would tell the internet (test_server_header.py)."""
        return product()["name"]

    def leave_body_unread(self):
        """For an answer that leaves the request's body unread: the connection is closed after it, since what is left
        of the body could be taken for the next request, and closed by linger() when the headers let a body follow."""
        self.close_connection = True
        self.body_left_unread = self.body_may_follow()

    def content_lengths(self):
        """The request's Content-Length values, each without the spaces and tabs around it (any other character, a
        vertical tab for one, stays, and makes a length that cannot be read)."""
        return [value.strip(OWS) for value in self.headers.get_all(CONTENT_LENGTH) or []]

    def body_may_follow(self):
        """Whether this request's headers let a body follow them (RFC 9112 6.3): a Transfer-Encoding, or a
        Content-Length other than 0 (00 is 0 too), one that cannot be read included. Each is read as body_length()
        reads it (digits.value), with 0 the most: any other number, or anything but ASCII digits, may frame a body."""
        lengths = self.content_lengths()
        return self.headers.get(TRANSFER_ENCODING) is not None or any(digits.value(n, 0) is None for n in lengths)

    def send_error(self, code, message=None, explain=None):
        """http.server's own answers to a request it could not read or has no do_ method for: whatever body the request
        has is left unread, and its headers may not have been read (or be the last request's), so it lingers."""
        self.close_connection = self.body_left_unread = True
        super().send_error(code, message, explain)

    def flush_headers(self):
        self.headers_out = True
        super().flush_headers()

    def guarded(self, handle):
        """handle(), which answers the request. A ConnectionError is the client gone (it reset its connection while the
        request was read or answered; a client that closes it mid-body makes the read short instead), and TooSlow one
        too slow (its body past its deadline, or an answer it does not take within wait_s): either is let go without a
        word, as http.server lets a timed-out one go. A ConnectionError a view let out of its own connection would be
        taken so too, as werkzeug's server takes any (no view does: register.send turns them into its 502); a view's
        own TimeoutError is not TooSlow, and fails as any other error. Any other error writes one line in the log naming
        the request and the error (wording.one_line, and error_line) instead of the traceback, and the connection
        closes, lingering when a body may be left unread (leave_body_unread): answered 500 first unless the headers of
        an answer went out (what the failed answer began is dropped)."""
        self.headers_out = self.cors = False
        try:
            handle()
        except (ConnectionError, TooSlow):  # the client's doing, gone or too slow: nothing to answer or log
            self.close_connection = True
        except Exception as error:  # any other: the request is answered while it can be, and the server goes on
            self.leave_body_unread()
            print(text("request_cut" if self.headers_out else "request_failed", method=self.command,
                       path=one_line(urlsplit(self.path).path), error=error_line(error)), file=sys.stderr, flush=True)
            if not self.headers_out:
                self._headers_buffer = []  # http.server's: a status line and headers begun for the failed answer
                with contextlib.suppress(OSError):  # a client already gone
                    self.out(HTTPStatus.INTERNAL_SERVER_ERROR, FAILED_BODY, TEXT, cors=self.cors)

    def finish(self):
        super().finish()
        if self.body_left_unread:
            linger(self.connection)

    def parse_request(self):
        """The request line as http.server reads it, with a target urllib can read: one it cannot (an unclosed IPv6
        bracket, "GET http://[ HTTP/1.1", which anyone can send) is answered 400 the way http.server answers any
        request line it cannot read, before a view sees it. Both listeners read their request lines here."""
        if not super().parse_request():
            return False
        if addresses.split(self.path) is None:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return False
        return True

    def out(self, code, body, ctype=HTML, extra=None, cors=False):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.content_headers(code, ctype, b)
        for k, v in {**self.own_headers(code, ctype), **(extra or {}), **(self.cors_headers() if cors else {})}.items():
            self.send_header(k, v)
        self.end_headers(); self.wfile.write(b)

    def own_headers(self, code, ctype):
        """The headers this listener puts on every answer it writes (the local listener's: none)."""
        return {}

    def cors_headers(self):
        """The CORS header of an answer another origin may read: collect's, which any origin may post to."""
        return {"Access-Control-Allow-Origin": "*"}

    def content_headers(self, code, ctype, body):
        """Content-Type and Content-Length, except on a 304 (the page script's, script_response.py): it has no content,
        and a Content-Length there would say that the script is empty (RFC 9110 8.6)."""
        if code != HTTPStatus.NOT_MODIFIED:
            self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(body)))

    def send(self, response, cors=False):
        api = not isinstance(self, PublicHandler) and urlsplit(self.path).path.startswith(routes.API)
        response = compressed(response, self.headers, api)
        return self.out(response.status, response.body, response.ctype, response.headers, cors)

    def body_length(self, limit, cors=False):
        """How many bytes of body to read (0 without a Content-Length), or None once the request is refused unread
        (the module docstring): a length that is not one line of digits, one over limit, or Transfer-Encoding."""
        lengths = self.content_lengths()
        length = digits.value(lengths[0], limit) if len(lengths) == 1 else None
        if self.headers.get(TRANSFER_ENCODING) is not None:
            refusal = HTTPStatus.LENGTH_REQUIRED
        elif len(lengths) > 1 or (lengths and not digits.DIGITS.fullmatch(lengths[0])):
            refusal = HTTPStatus.BAD_REQUEST
        elif lengths and length is None:
            refusal = HTTPStatus.REQUEST_ENTITY_TOO_LARGE
        else:
            return length if lengths else 0
        self.leave_body_unread()
        self.out(refusal, REFUSED_BODY[refusal], TEXT, cors=cors)
        return None

    def do_OPTIONS(self):
        self.guarded(self.answer_options)

    def do_GET(self):
        self.guarded(self.answer_get)

    def do_POST(self):
        self.guarded(self.answer_post)

    def answer_options(self):
        if urlsplit(self.path).path != routes.COLLECT:
            return self.out(HTTPStatus.NOT_FOUND, "not found", TEXT)
        self.send_response(HTTPStatus.NO_CONTENT); self.send_header("Access-Control-Allow-Origin", "*")
        for name, value in PREFLIGHT.items():
            self.send_header(name, value)
        self.send_header("Content-Length", "0"); self.end_headers()
        return None

    def answer_get(self):
        u = urlsplit(self.path)
        # A parameter sent empty stays: an empty key is a value of its own (api/sessions.py: no referrer, Direct).
        request = Request(u.path, parse_qs(u.query, keep_blank_values=True), self.headers)
        self.send(answer(routes.LOCAL, "GET", request))

    def answer_post(self):
        u = urlsplit(self.path)
        self.cors = u.path == routes.COLLECT
        n = self.body_length(load_cfg()["local_max_body_bytes"], self.cors)
        if n is not None:
            request = Request(u.path, parse_qs(u.query), self.headers, self.read_body(n), u.query)
            self.send(answer(routes.LOCAL, "POST", request), self.cors)


class PublicHandler(LocalHandler):
    """Server mode's public listener: the page script, collect and a health check, under path_prefix.
    Nothing else: the local page (dashboard, replay, settings) is never served here. cors: collect's answer, which
    the request's own Origin may read (the module docstring says why)."""

    @staticmethod
    def own_headers(code, ctype):
        """no-store but on the page script (and its 304), and nosniff, on every answer: the 503 of a connection past
        the cap too (PublicListener.busy_headers)."""
        return {"Cache-Control": "no-store" if code not in SCRIPT_KEPT or ctype != JS
                else f"public, max-age={load_cfg()['public_script_cache_s']}", "X-Content-Type-Options": "nosniff"}

    def cors_headers(self):
        """The request's own Origin as the one that may read the answer, or nothing for a value no browser sends."""
        origin = self.headers.get("Origin") or ""
        return {"Access-Control-Allow-Origin": origin, "Vary": "Origin"} if ORIGIN.fullmatch(origin) else {}

    def answer_options(self):
        if self.sub() != routes.COLLECT:
            return self.out(HTTPStatus.NOT_FOUND, "not found", TEXT)
        return self.out(HTTPStatus.NO_CONTENT, b"", TEXT, PREFLIGHT, cors=True)

    def sub(self, c=None):
        pre = (c or load_cfg()).get("path_prefix", "")
        p = urlsplit(self.path).path
        if pre and not (p == pre or p.startswith(pre + "/")):
            return None
        return p[len(pre):] or "/"

    def answer_get(self):
        self.send(answer(routes.PUBLIC, "GET", Request(self.sub(), {}, self.headers)))

    def answer_post(self):
        c = load_cfg()
        p = self.sub(c)
        view = routes.resolve(routes.PUBLIC, "POST", p)
        if not view:
            self.leave_body_unread()
            return self.out(HTTPStatus.NOT_FOUND, "not found", TEXT)
        self.cors = p == routes.COLLECT  # a refusal too: cake.js reads its status as final, so it sends no copy
        n = self.body_length(c["public_max_body_bytes"], self.cors)
        if n is not None:
            # As sent: collect checks a Web Bot Auth signature over the target with this query (cake.js's ?z=gzip).
            query = urlsplit(self.path).query
            self.send(view(Request(p, {}, self.headers, self.read_body(n), query)), self.cors)
        return None


class PublicListener(Bounded, Listener):
    """Server mode's public listener: it faces the internet, so it answers at most max_connections connections at once,
    and any more 503 (listener_cap.py)."""

    def busy_headers(self):
        return PublicHandler.own_headers(BUSY, TEXT)


def make_listeners(c):
    """The local listener on 127.0.0.1:<port> and, in server mode, the public one on public_listen (else None)."""
    local, public = Listener((LOCAL_HOST, c["port"]), LocalHandler), None
    if c.get("public_listen"):
        host, _, port = c["public_listen"].rpartition(":")
        public = PublicListener((host.strip("[]"), int(port)), PublicHandler)
    return local, public


def serve():
    """The server, in this process until it is asked to end; then 0, or 1 at once when another process owns the
    data folder, or liveness.py's exit status when its watch ended serve so that it is started again."""
    with contextlib.ExitStack() as owning:
        try:
            owning.enter_context(locks.owner())  # held until serve returns
        except locks.Owned as owned:  # another process owns the data folder: no port bound, nothing written
            print(owned, flush=True)
            return 1
        _serve()
    return liveness.restart_status() or 0  # the watch stopped serve to have it started again (liveness.py)


def _serve():
    from agentcake import dashboard_server  # here: it is made of this module's handler and listener

    process_memory.settle()  # no huge pages, fewer malloc arenas: the memory they keep grows with uptime
    c = ensure_cfg()
    local, public = make_listeners(c)
    dashboard = dashboard_server.listener(c)
    listeners = [listener for listener in (local, public, dashboard) if listener]
    stop_on_signals(listeners)
    stop_api.when_asked(functools.partial(stop_serving, listeners, answer_wait_s=c["health_timeout_s"]))
    print(text("serving", version=__version__, base=base_url(c), home=paths.home()), flush=True)
    upkeep = maintenance.start()  # sealing replay chunks, and the nightly recompression
    checks = updates.start()  # the monthly update of the lists and, on a server, the city database
    warm.start()  # the time zones and the lists, which the first pages would otherwise wait for
    if public:
        print(text("public_listening", listen=c["public_listen"], prefix=c.get("path_prefix") or "/",
                   trust_lb=bool(c.get("trust_lb")), half="on" if srv_secret() else "off", ranges=ranges()["built"]), flush=True)
    for other in listeners[1:]:
        threading.Thread(target=other.serve_forever, daemon=True).start()
    watch = liveness.start(listeners, c)  # READY=1 to systemd; on a server, a hang becomes a restart
    try:
        local.serve_forever()
    finally:
        watch.set()
        upkeep.set()  # no new upkeep round starts; one under way ends with the process (each round commits as it goes)
        checks.set()  # no new check starts; an update under way ends by itself in its own process
        for other in listeners[1:]:
            other.shutdown()  # its loop runs in another thread: wait for it to end before its socket is closed
        for listener in listeners:
            listener.server_close()
    print(text("serve_stopped"), flush=True)
