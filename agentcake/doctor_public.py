"""`doctor` on a server: AgentCake the way visitors' browsers reach it, and what sits in front of it.

public_checks(c, health, net) -> [(name, verdict, info)] in server mode; doctor.py prints them under public_header(c).
health is /api/health's answer (None when AgentCake did not answer on 127.0.0.1), net a doctor_net.Network.

The subdomain route (public_url set), seven lines in the order a visit takes:
  1 DNS record         public_url's host resolves; to an address in the bundled lists' CDN ranges (a proxy such as
                       Cloudflare's orange cloud) it is a WARN: it works when Caddy reads the visitor's address from
                       the proxy (deploy/Caddyfile does for Cloudflare), and DNS only is still the better choice;
  2 HTTPS certificate  cake.js from public_url opens under Python's default certificate check (chain and name);
  3 this AgentCake     that cake.js holds this installation's site key, else the address leads to another server;
  4 CORS               the upload's answer allows the website's Origin, with one Access-Control-Allow-Origin: else
                       browsers cannot read it and send every batch again (an upload that arrived without its Origin
                       says so); without an answer to the upload, not checked; a preflight (OPTIONS) that does not
                       allow it, or does not succeed (2xx), is a WARN, as cake.js sends a simple request, no preflight;
  5 self-check upload  one upload sent with the website's Origin arrives with Accept-Language, User-Agent and Host as
                       sent, the made-up X-Cake-JA4 sent with it is not read as the visitor's, and its answer is not
                       one cake.js would send the upload again on; a changed header is named, with what came instead
                       (a User-Agent cut at data/doctor.json's shown_chars), the platform in front
                       (doctor_platforms.py) and what to change there, or the code that forwards the uploads when the
                       User-Agent came changed other than as a platform changes it; an upload answered by what is in
                       front (it never arrived) says what to change too: the path rule, or the platform's own setting
                       for that status (CloudFront's 403: the behavior's Allowed HTTP methods);
  6 visitor address    the address AgentCake saw for that upload is not a CDN's (only its network class is kept);
  7 recent visitors    the protection net's state in /api/health, "address_check" (AgentCake's own check that most
                       recent sessions do not come from a CDN's address): failed there, failed here;
  then Memory          on Linux, serve's memory against the most it may hold, and the restarts its watch made
                       (doctor_memory.py, liveness.py), on either route.
A check that finds several problems (CORS: either answer; the self-check: changed headers, an answer cake.js sends the
upload again on, a made-up X-Cake-JA4 taken) says each on a line of its own, under the check's name: each line is at
most 5 sentences and 54 words as doctor prints it (tests/test_doctor_line_length.py).
An 8th check, the website's pages loading cake.js from public_url, is in the website lines (doctor_site.py's
script_addresses() includes public_url). The same-site path (public_url empty) has lines 5 to 7, the upload going
through https://<site_domain><path_prefix>/collect. A line that needs an earlier one that failed is a SKIP saying
which (no DNS record, a resolver that could not answer, no connection, AgentCake not answering on 127.0.0.1, another
server at the address).
Lines 5 and 6 are doctor_selfcheck.py's, moved from here as they were: how the self-check upload is sent, waited for
and read is said there.
"""
import ipaddress
import socket
import ssl
from http import HTTPStatus
from urllib.parse import urlsplit

from agentcake import doctor_memory, doctor_platforms, netfacts, paths
from agentcake.address_check import CDN
from agentcake.datafiles import load
from agentcake.doctor_lines import SKIP, WARN, bounded, said, skipped
from agentcake.doctor_net import DEFAULT_PORTS, HTTPS, Network, exchange, user_agent, valid_until
from agentcake.doctor_platforms import fix_values
from agentcake.doctor_selfcheck import UPLOAD_LINES, send_self_check, upload_lines
from agentcake.site_setup import COLLECT_PATH, SCRIPT_PATH, cake_root
from agentcake.wording import text

SITE_ORIGIN = HTTPS + "://{domain}"  # the website, as its pages' Origin
ALLOW_ORIGIN = "Access-Control-Allow-Origin"  # protocol: CORS (the Fetch standard)
PREFLIGHT = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"}  # protocol: CORS
ANY_ORIGIN = "*"  # protocol: CORS's wildcard
# protocol: the resolver's answers that a name has no address (getaddrinfo's EAI_NONAME, and EAI_NODATA where it has one)
NO_ADDRESS = {socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME)}
ORIGIN = "origin"  # protocol: the request header CORS answers to, as collect keeps a header's name
HTTP_SPACE = " \t"  # protocol: HTTP's optional whitespace (RFC 9110 5.6.3), the only spaces Fetch trims
# What a reverse proxy answers when the server behind it does not (RFC 9110 15.6): Caddy's 502 for one.
UPSTREAM_DOWN = (HTTPStatus.BAD_GATEWAY, HTTPStatus.SERVICE_UNAVAILABLE, HTTPStatus.GATEWAY_TIMEOUT)
OWN_IPV4, OWN_IPV6 = "127.0.0.1", "[::1]"  # protocol: this computer's own address in IPv4 and IPv6 (loopback)
ADDRESS_CHECK = "address_check"  # /api/health's field of the protection net: {"sessions", "cdn", "misconfigured"}
# The lines after each one that the next ones need: the self-check's two, CORS's, this AgentCake's, the certificate's.
AFTER_THIS = ("doctor_public_cors",) + UPLOAD_LINES
AFTER_CERTIFICATE = ("doctor_public_this",) + AFTER_THIS
AFTER_DNS = ("doctor_public_cert",) + AFTER_CERTIFICATE


def public_header(c):
    if c.get("public_url"):
        return text("doctor_public_header", url=c["public_url"])
    site = SITE_ORIGIN.format(domain=c["site_domain"]) if c.get("site_domain") else ""
    return text("doctor_public_header_path", url=site + (c.get("path_prefix") or "") + "/")


def public_checks(c, health, net=None):
    net = net or Network()
    lines = subdomain_checks(c, health, net) if c.get("public_url") else path_checks(c, health, net)
    return lines + [visitors_check(c, health)] + doctor_memory.lines(health, c)


def subdomain_checks(c, health, net):
    """Lines 1 to 6 of the subdomain route, each after the ones it needs."""
    root, timeout = cake_root(c), load("data/doctor.json")["public_timeout_s"]
    parts, values = urlsplit(root), fix_values(c, root)
    dns_line, addresses, why = dns_check(net, parts.hostname, parts.port or DEFAULT_PORTS[parts.scheme], values)
    if not addresses:
        return [dns_line] + skipped(AFTER_DNS, why)
    script = exchange(net, root + SCRIPT_PATH, "GET", {"User-Agent": user_agent()}, timeout=timeout)
    lines = [dns_line, certificate_check(root, script, values)]
    if script.answer is None:
        return lines + skipped(AFTER_CERTIFICATE, text("doctor_public_why_https"))
    if not health:  # the public listener is the same process: what answers there now is Caddy's 502, not another server
        return lines + skipped(AFTER_CERTIFICATE, text("doctor_public_why_down"))
    this = this_check(c, root + SCRIPT_PATH, script.answer, values)
    lines.append(this)
    if this[1] is not True:
        return lines + skipped(AFTER_THIS, text("doctor_public_why_other", url=root))
    if not c.get("site_domain"):
        return lines + [(text(key), SKIP, no_site_domain()) for key in AFTER_THIS]
    origin = SITE_ORIGIN.format(domain=c["site_domain"])
    preflight = exchange(net, root + COLLECT_PATH, "OPTIONS", dict(PREFLIGHT, Origin=origin), timeout=timeout)
    upload = send_self_check(c, health, net, root + COLLECT_PATH, origin)
    return lines + cors_checks(origin, preflight, upload) + upload_lines(c, upload, path=False)


def path_checks(c, health, net):
    """Lines 5 and 6 of the same-site path."""
    if not c.get("site_domain"):
        return [(text(key), SKIP, no_site_domain()) for key in UPLOAD_LINES]
    origin = SITE_ORIGIN.format(domain=c["site_domain"])
    upload = send_self_check(c, health, net, origin + (c.get("path_prefix") or "") + COLLECT_PATH, origin)
    return upload_lines(c, upload, path=True)


def no_site_domain():
    return text("doctor_public_no_site_domain", launcher=paths.launcher())


# 1 to 4 ---------------------------------------------------------------------------------------------------------------

def dns_check(net, host, port, values=None):
    """(the line, the addresses host resolves to: [] when none, why the lines after it are not checked then): a name
    without an address says to add the record; a resolver that cannot answer (for now, or at all) says only that.
    values: what the fix for a CDN names (fix_values); with them, a name that leads to an address of a CDN's ranges is
    a WARN, which the self-check's lines below follow up. The dashboard's name (doctor_dashboard.py) has no such lines,
    and passes none."""
    name, shown = text("doctor_public_dns"), host.rstrip(".")  # an absolute name's dot would end a sentence
    try:
        addresses = net.resolve(host, port)
    except OSError as error:  # socket.gaierror
        missing = getattr(error, "errno", None) in NO_ADDRESS
        line = text("doctor_public_dns_none" if missing else "doctor_public_dns_again", host=shown, error=said(error))
        return (name, False, line), [], text("doctor_public_why_dns" if missing else "doctor_public_why_dns_again")
    for address in addresses if values is not None else ():
        cdn = (netfacts.look_up(address) or {}).get(CDN)
        if cdn:
            fix = doctor_platforms.dns_fix(doctor_platforms.by_range(cdn), **values)
            line = text("doctor_public_dns_cdn", host=shown, address=address, cdn=cdn, fix=fix)
            return (name, WARN, line), addresses, None
    return (name, True, text("doctor_public_dns_info", host=shown, addresses=listed(addresses))), addresses, None


def listed(addresses):
    """The addresses a line names: data/doctor.json's shown_addresses of them, then how many more."""
    shown = load("data/doctor.json")["shown_addresses"]
    if len(addresses) <= shown:
        return ", ".join(addresses)
    return text("doctor_public_dns_more", addresses=", ".join(addresses[:shown]), count=len(addresses) - shown)


def certificate_check(root, script, values):
    name, host = text("doctor_public_cert"), values["host"]
    hint, error = text("doctor_public_cert_hint", host=host), script.error
    if isinstance(error, ssl.SSLCertVerificationError):  # before SSLError, of which it is one
        reason = bounded(unstopped(error.verify_message or error.reason), load("data/doctor.json")["error_words"])
        hint = text("doctor_public_cert_dates_hint", host=host) if outside_dates(error) else hint
        return name, False, text("doctor_public_cert_bad", reason=reason, hint=hint)
    if isinstance(error, ssl.SSLError):  # no certificate for the name at all, for one
        return name, False, text("doctor_public_cert_bad", reason=unstopped(error.reason or said(error)), hint=hint)
    if error is not None:
        return name, False, text("doctor_public_cert_no_connection", host=host, error=said(error), hint=hint)
    if urlsplit(root).scheme != HTTPS:
        return name, WARN, text("doctor_public_cert_http", url=root, host=host)
    return name, True, text("doctor_public_cert_info", host=host, until=valid_until(script.certificate))


def outside_dates(error):
    """Whether a certificate was refused for its dates, not valid yet or expired (data/doctor.json certificate_errors:
    the codes of doctor_live_cert_dates): the clock and the renewal, not the DNS record and the ports, say why."""
    codes = next(entry["codes"] for entry in load("data/doctor.json")["certificate_errors"]
                 if entry["entry"] == "doctor_live_cert_dates")
    return getattr(error, "verify_code", None) in codes


def unstopped(words):
    """An error's words without the full stop some end with (Python's "Hostname mismatch, ... for 'x'."): the line
    gives them one."""
    return str(words).removesuffix(".")


def this_check(c, url, answer, values):
    name, site_key = text("doctor_public_this"), c.get("site_key")
    if answer.status == HTTPStatus.OK and site_key and site_key in answer.body.decode("utf-8", "replace"):
        return name, True, text("doctor_public_this_info", url=url)
    if answer.status in UPSTREAM_DOWN:
        return name, False, text("doctor_public_this_upstream", url=url, status=answer.status,
                                 listen=upstream(c.get("public_listen") or ""), **values)
    return name, False, text("doctor_public_this_other", url=url, status=answer.status, **values)


def upstream(listen):
    """Where a reverse proxy on this server sends requests for public_listen listen (host:port): listen itself, or,
    where it takes all of this computer's addresses (0.0.0.0, [::]), which no request can be sent to, this computer's
    own address on the same port. That is 127.0.0.1, also for [::] where this server's sockets take IPv4 on an IPv6
    address (listener.Listener turns IPV6_V6ONLY off there), as a server can be without IPv6's ::1; [::1] where they
    cannot."""
    host, _, port = listen.rpartition(":")
    try:
        address = ipaddress.ip_address(host.removeprefix("[").removesuffix("]"))
    except ValueError:  # a host name, or no address at all
        return listen
    if not address.is_unspecified:
        return listen
    ipv6_only = isinstance(address, ipaddress.IPv6Address) and not socket.has_dualstack_ipv6()
    return f"{OWN_IPV6 if ipv6_only else OWN_IPV4}:{port}"


def cors_checks(origin, preflight, upload):
    """Whether browsers on the website read the upload's answer: it allows origin (_allows); not checked without an
    answer to the upload, or without the upload, for the reason the self-check's lines give then. cake.js sends a simple
    request (text/plain), with no preflight, so a preflight that does not allow origin, or does not succeed (2xx), is a
    WARN of its own; a line for each. An upload that reached AgentCake without its Origin header got no
    Access-Control-Allow-Origin for it: the line names that."""
    name = text("doctor_public_cors")
    answered = upload.exchange.answer if upload else None
    if answered is None:
        why = text("doctor_public_why_cors" if upload else "doctor_public_why_local")  # None: never sent (upload_lines)
        return [(name, SKIP, text("doctor_public_not_checked", why=why))]
    lines, options = [], preflight.answer
    if options is None or not _succeeded(options.status) or not _allows(options, origin):
        status = options.status if options else text("doctor_public_cors_none")
        problem = text("doctor_public_cors_options", status=status, allow=_allowed(options))
        lines.append((name, WARN, text("doctor_public_cors_preflight", problem=problem)))
    if not _allows(answered, origin):
        if upload.arrival is not None and ORIGIN not in [str(n).lower() for n in upload.arrival.get("names", ())]:
            lines.append((name, False, text("doctor_public_cors_origin_removed", origin=origin)))
        else:
            problem = text("doctor_public_cors_upload", allow=_allowed(answered))
            lines.append((name, False, text("doctor_public_cors_bad", problem=problem, origin=origin)))
    return lines or [(name, True, text("doctor_public_cors_info", status=options.status, origin=origin))]


def _succeeded(status):
    return HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES  # protocol: HTTP's 2xx


def _fields(answer):
    """An answer's Access-Control-Allow-Origin fields, trimmed of HTTP's own spaces only, as Fetch reads them."""
    return [value.strip(HTTP_SPACE) for key, value in (answer.headers if answer else ())
            if key.lower() == ALLOW_ORIGIN.lower()]


def _allows(answer, origin):
    """One Access-Control-Allow-Origin field, the website's origin or "*" (the Fetch standard: several fields or values
    are none a browser accepts)."""
    fields = _fields(answer)
    return len(fields) == 1 and fields[0] in (origin, ANY_ORIGIN)


def _allowed(answer):
    """What an answer's Access-Control-Allow-Origin says, as a line says it: none, its one field as it came (bounded,
    also in characters: origins a comma joins are one word), or how many origins its fields hold (Codex review, B7
    round 6, item 5)."""
    fields = _fields(answer)
    if not fields:
        return text("doctor_public_cors_none")
    if len(fields) > 1:
        origins = [part for field in fields for part in field.split(",") if part.strip(HTTP_SPACE)]
        return text("doctor_public_cors_several", count=max(len(origins), len(fields)))
    doctor = load("data/doctor.json")
    return bounded(fields[0], doctor["shown_words"], doctor["shown_chars"].get(ALLOW_ORIGIN))


# 7 ----------------------------------------------------------------------------------------------------------------

def visitors_check(c, health):
    name = text("doctor_public_visitors")
    if not health:
        return name, SKIP, text("doctor_public_not_checked", why=text("doctor_public_why_down"))
    state = health.get(ADDRESS_CHECK)
    if not isinstance(state, dict):  # an AgentCake from before the protection net
        return name, SKIP, text("doctor_public_visitors_unknown")
    sessions, cdn = state.get("sessions") or 0, state.get("cdn") or 0
    if state.get("misconfigured"):
        path = not c.get("public_url")
        url = SITE_ORIGIN.format(domain=c.get("site_domain") or "") if path else cake_root(c)
        fix = doctor_platforms.address_fix([], path, **fix_values(c, url))
        return name, False, text("doctor_public_visitors_cdn", cdn=cdn, sessions=sessions, fix=fix)
    if not sessions:
        return name, True, text("doctor_public_visitors_none")
    return name, True, text("doctor_public_visitors_info", cdn=cdn, sessions=sessions)
