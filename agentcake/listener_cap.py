"""The listeners that face the internet answer a bounded number of connections at once: server mode's public listener
(server.PublicListener) and the dashboard's at a web address (dashboard_server.DashboardListener). The local listener on
127.0.0.1 has no bound: only this computer reaches it.

Each connection is answered in a thread of its own (socketserver.ThreadingMixIn), so a flood of connections, slow ones
above all, used to take as many threads, each with the memory its request takes (a body up to public_max_body_bytes,
more once unzipped). slow_clients.py drops a slow client at its deadline; this bounds how many are held meanwhile.
Bounded, a mixin before the listener's class among its bases, answers at most max_connections connections at once
(data/listener.json). The next one is refused by the listener's own loop, without a thread (refuse()): 503 Service
Unavailable with Retry-After: busy_retry_after_s (RFC 9110 15.6.4 and 10.2.3) and Connection: close, in the listener's
HTTP version, with its Server header and the headers its other answers carry (busy_headers(): the public listener's
from PublicHandler.own_headers, the dashboard's with its security headers). A place is taken when a connection is given
its thread, and is free again when that thread ends (its request answered or dropped, and lingered on: server.linger)
or when no thread could be started for it. A listener that refuses says so in the log, at most once every
busy_log_every_s, from a thread of its own: a line written to a log no one reads (a full pipe) never returns, and the
loop must not wait for it.

The refusal never waits for the client either: the listener's loop takes every connection, and one that waited would
hold up the others. So nothing of the request is read before the answer: the answer goes out at once (a socket written
nothing yet holds it whole), and its sending half is closed. The connection is then closed in stages, as RFC 9112 9.6
says and server.linger does for the connections answered: closed at once, it would answer what the client sends next
with a reset, which can drop the answer before the client reads it (Windows drops what it has not read yet). After a
turn of the loop (service_actions), all that the client has sent is read and dropped without waiting (ended),
linger_read_bytes at a time and at most linger_turn_bytes a turn: an upload that came at once, as a proxy passes one on
once it has read it whole, is read on one turn, and a client that keeps sending holds up the loop no longer than that
takes. The connection is closed once the client has closed its end, or linger_s after the refusal: Apache httpd's
lingering close, which reads all a client sends until it stops, in a thread of its own. A turn follows each connection
the loop takes, so the refused connections that wait are all read at most every linger_sweep_s: read on each turn, a
flood's refusals would each cost as many reads as connections wait. One whose linger_s has passed is read and closed
on the next turn. At most busy_closing_most
refused connections wait so, more than max_connections: a burst's refused client may send its request after the next
refusals, and its connection, closed before that request arrived, would answer it with a reset. Past that, the one
that waited longest is closed at once. A page on another origin can't read the 503, which carries no CORS header (the
request is never read), so cake.js sees an upload that failed: it keeps the batch and sends it again later, as it does
after a 502 or 503 it can read (retry_statuses, data/cakejs.json).

A proxy in front decides how long a slow request holds a place here. The shipped Caddyfile has Caddy read each upload
AgentCake takes whole before it passes it on (request_buffers, as large as public_max_body_bytes; a larger upload keeps
its Content-Length and is refused at its headers); Caddy 2.11.6 and newer close an upload idle for a minute over every
protocol, and Compose's own Caddy one that takes more than a minute in all (read_body, deploy/compose.caddyfile).
nginx reads each upload whole by default (proxy_request_buffering). A client that sends its body slowly then holds a
connection to the proxy and none here. One that comes here directly, or through a proxy that passes a body on as it
arrives, is dropped at its deadline (slow_clients.py): its body within body_most_s at most.

uvicorn's --limit-concurrency answers 503 past its limit the same way, and nginx's limit_conn answers 503 by default;
waitress's connection_limit and Go's netutil.LimitListener stop accepting instead, which leaves clients waiting in the
listen backlog with nothing said (the approach, not their code).

    Bounded            for the listener's class: process_request (its loop, each connection),
                       process_request_thread (each connection's thread), service_actions (its loop, after each turn:
                       the refused connections closed in stages), server_close, busy_headers() (the 503's own headers)
    refuse(connection, protocol, headers) -> None    the 503, on the listener's loop
    ended(connection) -> bool    a refused client's upload read and dropped without waiting, up to linger_turn_bytes:
                                 whether the client has closed its end
"""
import collections
import contextlib
import email.utils
import socket
import sys
import threading
import time
from http import HTTPStatus

from agentcake.datafiles import load
from agentcake.responses import TEXT
from agentcake.units import S_PER_MIN
from agentcake.wording import product, text

BUSY_BODY = "busy"  # the 503's body, as "not found" is a 404's (server.py)
BUSY = HTTPStatus.SERVICE_UNAVAILABLE  # protocol: a server that can't answer now, for a while (RFC 9110 15.6.4)
CRLF = "\r\n"  # protocol: what ends each line of an answer's head (RFC 9112 2.1)
HEAD_CHARSET = "latin-1"  # protocol: an answer's head is bytes, ISO-8859-1 at most (RFC 9110 5.5)


class Bounded:
    """For a socketserver.ThreadingMixIn listener, before it among the bases: at most max_connections connections
    answered at once (each in its thread), any further one refused with 503 on the listener's loop and closed in
    stages (the module docstring). Only the listener's loop touches _closing, but for server_close once it has ended.
    Its listen backlog is the system's most (socket.SOMAXCONN; socketserver's is 5): a burst's connections wait there
    for the loop to take them, where a full backlog drops them unanswered and their clients try again a second or more
    later (nginx listens with 511, gunicorn and uvicorn with 2048)."""

    request_queue_size = socket.SOMAXCONN

    def __init__(self, *args, **kwargs):
        self._places, self._held, self._said_at = threading.Lock(), 0, None
        self._closing = collections.deque()  # (deadline, connection) of each refused connection not closed yet
        self._swept = time.monotonic()  # when service_actions last read them all
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._take():
            refuse(request, self.RequestHandlerClass.protocol_version, self.busy_headers())
            self._close_later(request)
            self._say_full()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:  # no thread could be started for it: its place is free again
            self._give_back()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._give_back()

    def service_actions(self):
        """After each turn of the listener's loop (serve_forever: at least every poll_interval, and after each
        connection it takes), each refused connection whose linger_s has passed is closed, the oldest first (each
        waits as long); at most every linger_sweep_s, each whose client has closed its end too (the module
        docstring)."""
        super().service_actions()
        now = time.monotonic()
        while self._closing and self._closing[0][0] <= now:
            connection = self._closing.popleft()[1]
            ended(connection)  # what its client sent so far is read: closed unread, it would be reset
            self.close_request(connection)
        if now < self._swept + load("data/listener.json")["linger_sweep_s"]:
            return
        self._swept = now
        for _ in range(len(self._closing)):
            deadline, connection = self._closing.popleft()
            if ended(connection):
                self.close_request(connection)
            elif now < deadline:
                self._closing.append((deadline, connection))
            else:  # what the client sent so far is read: closed unread, it would be reset
                self.close_request(connection)

    def server_close(self):
        super().server_close()
        while self._closing:
            self.close_request(self._closing.popleft()[1])

    def busy_headers(self):
        """The headers of the 503 beside its own: those the listener's other answers carry (a listener names them)."""
        return {}

    def _close_later(self, connection):
        """Past busy_closing_most waiting, the one that waited longest is closed at once (the module docstring), what
        its client sent so far read first: closed unread, it would be reset, which can drop the answer."""
        settings = load("data/listener.json")
        self._closing.append((time.monotonic() + settings["linger_s"], connection))
        while len(self._closing) > settings["busy_closing_most"]:
            oldest = self._closing.popleft()[1]
            ended(oldest)
            self.close_request(oldest)

    def _take(self):
        with self._places:
            if self._held >= load("data/listener.json")["max_connections"]:
                return False
            self._held += 1
            return True

    def _give_back(self):
        with self._places:
            self._held -= 1

    def _say_full(self):
        """One line in the log, at most once every busy_log_every_s, from a thread of its own (the module
        docstring); none when no thread can be had for it."""
        settings, now = load("data/listener.json"), time.monotonic()
        every_s = settings["busy_log_every_s"]
        if self._said_at is not None and now - self._said_at < every_s:
            return
        self._said_at = now
        line = text("listener_full", address=_named(self.server_address), count=settings["max_connections"],
                    minutes=int(every_s // S_PER_MIN))  # whole minutes, two or more (test_listener_cap.py)
        with contextlib.suppress(RuntimeError):  # no thread to be had: the refusals go on unsaid
            threading.Thread(target=_say, args=(line,), name="cake-listener-full", daemon=True).start()


def refuse(connection, protocol, headers):
    """Answer 503 on the listener's own loop, which never waits for the client, and close the sending half (the
    module docstring); headers: the listener's own beside those of every 503 (busy_headers)."""
    settings = load("data/listener.json")
    body = BUSY_BODY.encode()
    head = [f"{protocol} {BUSY.value} {BUSY.phrase}", f"Server: {product()['name']}",
            f"Date: {email.utils.formatdate(usegmt=True)}", f"Content-Type: {TEXT}", f"Content-Length: {len(body)}",
            f"Retry-After: {settings['busy_retry_after_s']}", *(f"{name}: {value}" for name, value in headers.items()),
            "Connection: close"]
    with contextlib.suppress(OSError):  # a client already gone: its connection is closed after the next turn
        connection.setblocking(False)  # first: the loop reads it later, never waiting (Bounded.service_actions)
        connection.send((CRLF.join(head) + CRLF + CRLF).encode(HEAD_CHARSET) + body)
        connection.shutdown(socket.SHUT_WR)


def ended(connection):
    """Reads and drops all the client has sent, without waiting, linger_read_bytes at a time and at most
    linger_turn_bytes (the module docstring): whether it has closed its end, or the connection failed."""
    settings = load("data/listener.json")
    read, most = 0, settings["linger_turn_bytes"]
    while read < most:
        try:
            chunk = connection.recv(min(settings["linger_read_bytes"], most - read))
        except BlockingIOError:  # nothing more yet
            return False
        except OSError:  # reset, or gone
            return True
        if not chunk:
            return True
        read += len(chunk)
    return False  # more may have come: on the next turn


def _say(line):
    print(line, file=sys.stderr, flush=True)


def _named(address):
    host, port, *_ = address  # IPv6's has flow info and scope id too
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
