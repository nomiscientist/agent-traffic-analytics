"""The dashboard listener: the dashboard at a web address (option A, SERVER.md), for Caddy on this server only.

serve() (server.py) asks listener(c) for it beside the other two. With dashboard_listen and dashboard_url both set it
listens on dashboard_listen, which config.py allows on 127.0.0.1 or [::1] only: Caddy, the only way in, passes
https://agentcake.<domain> to it, and nothing outside this server can connect to it without HTTPS. It says so in one
line, with whether a password is set. A value written into config.json by hand is held to config set's rules all the
same (config.refused): with one they refuse or change, 0.0.0.0 for one, it does not listen, and says which and what
they take. With only one of the two set it does not listen, and says why; nor on an address it cannot listen on (a
port another listener holds, [::1] where IPv6 is off), which one line names: AgentCake goes on taking visits without
it rather than failing to start. With both empty
(option B, the default) it does not listen either, and the password and every login are deleted: turning A off ends
them.

Every request passes these checks in this order before its view (routes.DASHBOARD) sees it; the first one it fails is
its answer, and a POST's body is left unread:
  1. One Host, naming dashboard_url's host (in any case, with no port or 443), else 421: a request for another name, a
     name an attacker points at this server's address included (DNS rebinding), never reaches a view, nor one with
     two Host headers (RFC 9112 3.2; Caddy refuses those). X-Forwarded-Host, -Proto and -For are never read: Caddy
     passes the Host the browser sent.
  2. A route of the table, else 404.
  3. Where it comes from, before its login (as Django checks a POST's origin before a view's login): the answer is
     the same whether the browser has a login or not, and no login is looked up for a request refused here.
     A POST comes from the dashboard's own page (OWASP's CSRF cheat sheet), else 403: Sec-Fetch-Site same-origin when
     the browser sends it, else an Origin that is dashboard_url, neither refused; same-site is not enough, since the
     website's own pages are same-site. Then its body is JSON (415): a form cannot send that, and a script of another
     site cannot without a preflight, which is never allowed. The login's own POST is checked too (login CSRF).
     A GET of the API that the browser says another site or the website's pages sent (Sec-Fetch-Site cross-site or
     same-site) is refused too, 403: SameSite=Lax sends the cookie with both, and though neither can read the
     answer, its size and time would say something of the data (Fetch Metadata's resource isolation policy). The
     pages themselves open from a link anywhere, as Lax intends; a GET the owner typed or bookmarked (none), and one
     from a browser that sends no Sec-Fetch-Site, are answered.
  4. A route that needs a login: a password set (503, naming the address that sets one, while none is), then a login
     that has not ended in the request's cookie (401). The login and the account's sign-up (api/login.py sign_up)
     need none: they are the way in. It runs again just before the view, after the body is read: a login that the
     command ends (a password set again) while a slow body comes, or while a GET waits for its turn, acts no more.
  5. A POST's body framed by one Content-Length within public_max_body_bytes, as on the public listener, and read within
     the body's deadline (read_body, slow_clients.Deadlines).
As on the public listener, at most max_connections connections are answered at once, and any more 503 with Retry-After
(listener_cap.py, and DashboardListener below).
The views are the local page's own, without its check that a request comes from this computer (answers.answered),
which these checks take the place of, and api/login.py's. Every answer carries data/login.json's headers, an error's
too, and those http.server writes itself (a request it cannot read; a method with no do_ method, and OPTIONS answered
the same way, so no preflight succeeds), and Cache-Control: no-store unless it names its own (the pages' files). No
answer carries a CORS header, and the Server header names the product only, not the Python it runs on. A NUL in a page's
path, which no browser sends, is 404 (assets.web_file).
"""
import os
import socket
import sys
from http import HTTPStatus
from urllib.parse import parse_qs, urlsplit

from agentcake import config, dashboard_password, paths, routes, store
from agentcake.api import answers, login
from agentcake.config import load_cfg
from agentcake.datafiles import load
from agentcake.listener_cap import Bounded
from agentcake.responses import JSON, Request, not_found
from agentcake.server import Listener, LocalHandler
from agentcake.wording import error_line, text

HTTPS_PORT = 443  # protocol: the port of an https:// address that names none (RFC 9110 4.2.2)
SEC_FETCH_SITE = "Sec-Fetch-Site"  # protocol: who sent a request, as the browser tells it (Fetch Metadata)
SAME_ORIGIN = "same-origin"  # protocol: Sec-Fetch-Site of a request from the page's own origin (Fetch Metadata)
# protocol: Sec-Fetch-Site of a request a page of another site sent, or one of another host of the same site (the
# website's own pages: https://www.example.com beside https://agentcake.example.com)
OTHER_SITES = ("cross-site", "same-site")
CACHE_CONTROL = "Cache-Control"


def settings():
    return load("data/login.json")


class DashboardHandler(LocalHandler):
    header_names = frozenset()  # the names of the headers sent so far with the answer being written, in lower case

    def send_response(self, code, message=None):
        self.header_names = set()
        super().send_response(code, message)

    def send_header(self, keyword, value):
        self.header_names.add(keyword.lower())
        super().send_header(keyword, value)

    def end_headers(self):
        """The security headers on every answer, and no-store on each that names no Cache-Control of its own."""
        for name, value in settings()["headers"].items():
            super().send_header(name, value)
        if CACHE_CONTROL.lower() not in self.header_names:
            super().send_header(CACHE_CONTROL, settings()["cache_control"])
        super().end_headers()

    def answer_options(self):
        """No preflight: no other origin may send this listener a request it would not send without one."""
        self.send_error(HTTPStatus.NOT_IMPLEMENTED)

    def answer_get(self):
        self.answer_dashboard("GET")

    def answer_post(self):
        self.answer_dashboard("POST")

    def answer_dashboard(self, method):
        c = load_cfg()
        u = urlsplit(self.path)
        route = routes.route_for(routes.DASHBOARD, method, u.path)
        refusal = self.refusal(c, method, route)
        if refusal is not None:
            if method == "POST":
                self.leave_body_unread()
            return self.send(refusal)
        n = self.body_length(c["public_max_body_bytes"]) if method == "POST" else 0
        if n is None:  # refused unread (body_length answered)
            return None
        # As the local listener reads them: a GET keeps a parameter sent empty (api/sessions.py: no referrer).
        query = parse_qs(u.query, keep_blank_values=method == "GET")
        request = Request(u.path, query, self.headers, self.read_body(n) if n else b"")
        handler = getattr(route.view, "handler", route.view)

        def view():
            """Check 4 again, at the view: a login the command ended while the body came, or while a GET waited for
            its turn, acts no more (the module docstring)."""
            again = self.login_refusal() if route.login else None
            return again if again is not None else answers.answered(handler, request)
        return self.send(store.answered(method, view))

    def refusal(self, c, method, route):
        """The answer of the first check this request fails (the module docstring), or None."""
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or not own_host(hosts[0], c["dashboard_url"]):
            return answers.error(HTTPStatus.MISDIRECTED_REQUEST, "dashboard_host", url=c["dashboard_url"])
        if route is None:
            return not_found()
        if method == "POST":
            if not from_dashboard(self.headers, c["dashboard_url"]):
                return answers.error(HTTPStatus.FORBIDDEN, "cross_site")
            if (self.headers.get("Content-Type") or "").split(";")[0].strip().lower() != JSON:
                return answers.error(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "json_only")
        elif route.path.startswith(routes.API) and self.headers.get(SEC_FETCH_SITE) in OTHER_SITES:
            return answers.error(HTTPStatus.FORBIDDEN, "cross_site")
        return self.login_refusal() if route.login else None

    def login_refusal(self):
        """Check 4: a password set, then a login that has not ended in the request's cookie; None when both hold."""
        if login.password() is None:
            return login.no_password()
        if not login.logged_in(self.headers, login.clock_ms()):
            return answers.error(HTTPStatus.UNAUTHORIZED, "log_in")
        return None


def own_host(host, url):
    """Whether a Host header names the dashboard: dashboard_url's host (kept in lower case), with no port or 443."""
    name = urlsplit(url).hostname
    return bool(host) and host.lower() in (name, f"{name}:{HTTPS_PORT}")


def from_dashboard(headers, url):
    """Whether a POST comes from the dashboard's own page: Sec-Fetch-Site decides when the browser sends it (every
    current one does), else Origin must be dashboard_url itself (the browsers before Fetch Metadata send Origin on a
    POST); a request with neither is refused."""
    site = headers.get(SEC_FETCH_SITE)
    if site is not None:
        return site == SAME_ORIGIN
    return headers.get("Origin") == url


class DashboardListener(Bounded, Listener):
    """The dashboard listener: Caddy passes the internet's requests on to it, so it answers at most max_connections
    connections at once, and any more 503 (listener_cap.py), which carries the security headers too."""

    def busy_headers(self):
        return {**settings()["headers"], CACHE_CONTROL: settings()["cache_control"]}


class Listener6(DashboardListener):
    """A listener on [::1]."""
    address_family = socket.AF_INET6


def listener(c):
    """The dashboard listener on dashboard_listen, bound and not yet serving, or None (the module docstring)."""
    listen, url = c.get("dashboard_listen"), c.get("dashboard_url")
    if not listen and not url:
        _forget()
        return None
    if not (listen and url):
        print(text("dashboard_half_set"), file=sys.stderr, flush=True)
        return None
    wrong = config.refused(c, config.DASHBOARD_SETTINGS)
    if wrong:
        print(text("dashboard_invalid", key=wrong[0], value=c[wrong[0]], rule=wrong[1]), file=sys.stderr, flush=True)
        return None
    host, _, port = listen.rpartition(":")
    host = host.strip("[]")
    try:
        made = (Listener6 if ":" in host else DashboardListener)((host, int(port)), DashboardHandler)
    except OSError as error:  # the module docstring: AgentCake goes on without it
        print(text("dashboard_not_listening", listen=listen, error=error_line(error)), file=sys.stderr, flush=True)
        return None
    password = "dashboard_password_set" if login.started() else "dashboard_password_none"
    print(text("dashboard_listening", listen=listen, url=url, password=text(password)), flush=True)
    return made


def _forget():
    """Option B: a password or logins left from A are deleted. Without cake.db there are none, and none is made."""
    if not os.path.exists(paths.db_file()):
        return
    with store.LOCK:
        con = store.db()
        try:
            if dashboard_password.current(con) is not None or con.execute("SELECT 1 FROM dashboard_logins").fetchone():
                dashboard_password.forget(con)
        finally:
            con.close()
