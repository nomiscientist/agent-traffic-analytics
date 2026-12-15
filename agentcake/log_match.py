"""A web server's page requests matched to the visits they opened, and what they say kept.

record(con, envelope, now_ms, c, directory=None) -> counts. The caller (edge_api) holds store.LOCK and commits.

A log line has no token, so it is matched the way N5 says: by the visitor's address, hashed with the salt the uploads
are hashed with (ip_salt.py), its User-Agent, and time. A page view of a visit is a candidate for a line when that page
view's first upload (the requests rows of cake.js's own uploads) came from the same address hash and User-Agent, between
log_match_skew_s before and log_match_window_s after the line's time (settings), and the page view does not continue
there, opened in another session before (visit_batches.continued). Lines are taken in time order, first each by a
candidate whose page URL has the line's path, then the rest by any candidate left; among candidates the one whose first
upload came soonest wins, and one page request opens one page view. A line already kept for that visit (same time,
address hash, User-Agent, method, path, status) is a duplicate, so importing a log twice keeps each line once. That
identity holds neither the query nor the signature's result (a re-import after a key rotation or expiry checks a line
otherwise and must still find it a duplicate), so two requests of one client in the same millisecond that differ only in
their query are one line: of its copies, in one import or one kept before and one in this import, the one whose Web Bot
Auth result ranks highest (webbotauth.OUTCOME_ORDER) is kept, the first of equals, so that a copy whose signature failed
never takes the place of one that verified; a copy kept new in this import chooses its page view where the line's first
copy stood among the import's lines. A line kept before that a copy outranks takes that copy's facts, placed as that
copy's for the page view it opened (below), and its session is judged again (edge_api.py). A line with Web Bot Auth
headers keeps its signature's result as its own only when its path matched its page view's, the page URL was kept whole
(one cut at its cap may be the start of a longer one) and nothing the line says of where it was sent disagrees with
itself or with the page: it names one scheme and one host (its hosts read by that scheme, with its default port
written), each scheme it names (its absolute-form target's, the log's, with or without a Host) is the page's, and, when
the page URL names a host, each host it names is that one: its absolute-form target's own (as a server reads it: RFC
9112 3.2.2), by its scheme, and its Host, which its signature was checked with, by the scheme the log gives, or, when
the log gives none, with the port the Host gives read by the page's (a Host without one is on its scheme's default,
which the page's must be then); in their ASCII form, with a port that is not the scheme's default, as its @authority
keeps it (addresses.host: a host and a port only). A host given that cannot be read is no page's, an absolute-form
target's empty one too, whether or not the page URL names a host; and a page URL whose scheme has hosts (http, https)
but that names none, or one that cannot be read, is no line's page. Then it is kept with "wba_own", the mark of the page
it matched (visit_batches.page_mark), which tells it from a line kept before 0.6.5 and keeps it the visit's own while
its page view's first URL is that page (evidence.py: an upload that comes late can make another the first); else under
"wba_elsewhere" (evidence.WEB_BOT_AUTH_ELSEWHERE), where it names and verifies nothing and its signer only disagrees
with the names the visit claims, and the visit is also judged with it counted, the tab keeping the reading kept apart
only where it is no more of an Agent's (owner list B4, detect/verdict_readings.py): such a line may be another
request's, one whose page never ran cake.js or one on another site of the same log, behind the same address and
User-Agent. The matching itself is the same either way: every line goes to the page view it would go to without a
signature.

A matched line becomes one more requests row: seq NULL, pv the page view it opened, and as facts (JSON) what
netfacts.request_facts keeps of the headers sent (no header order, no origin: a log has neither) and the Sec-Purpose of
the page request as the middleware's token keeps it (edge_token.request_facts: a prefetch is no visit yet, verdict rule
0; an upload keeps only that header's name), with source "log", format, method, path (without the query), status, the
address's published range and network class (lists.match_ip, as for an upload), ip_hash and net_hash
(netfacts.address_hashes), and, for a request with Web Bot Auth headers, the result of verifying it at its own time
against the release's keys (webbotauth.verify_request: over the target as logged, its query too, which the row does not
keep; the named formats all log it) under "wba" (with "wba_own") when the line is its page's own, in
the shape collect.py keeps an upload's in, so that the verdict (evidence.py) weighs both alike, else under
"wba_elsewhere" (above); and logged, the headers its format logs (the import's fields.logged; for an import before
0.6.5, which sent no such list, log_formats.logged_headers), so that one the request did not send reads as missing, not
unknown. A line that matches no visit is dropped whole, and the log is the site's: most often that visitor never ran
cake.js (no consent given, or no JavaScript), or the page was requested in advance and opened later than the window, or
never. Every record's address is looked up and hashed, then dropped; it is in no row, count or message.

counts: records (well-formed ones), matched, duplicates, unmatched, bad (not a record, or one whose reading failed:
anyone can put a line in a site's log, and one line stops neither its batch nor the import; such a batch writes one
line in the log naming the first error, so that a fault making every line bad shows; an error of this computer's own,
a folder, the database or memory, is no line's fault and fails the batch, which `logs import` sends again), and
views_without_address,
candidate page views whose uploads carried no address: no line can match those (log_report explains it).
"""
import contextlib
import json
import os
import sqlite3
import sys
import traceback
from collections import Counter, defaultdict, namedtuple

from agentcake import addresses, edge_token, ip_salt, netfacts, visit_batches
from agentcake.datafiles import load, sizes
from agentcake.edge_token import ABSOLUTE_FORM
from agentcake.detect import httpsig, lists, webbotauth
from agentcake.evidence import VERIFICATION_FIELDS, WEB_BOT_AUTH, WEB_BOT_AUTH_ELSEWHERE, WEB_BOT_AUTH_OWN
from agentcake.log_formats import LogRecord, logged_headers
from agentcake.units import MS_PER_S
from agentcake.wording import text

SPEC = load("data/logs.json")
SOURCE = "log"
THIS_COMPUTERS = (OSError, sqlite3.Error, MemoryError, lists.ListsError)  # errors no log line causes
COUNTS = ("records", "matched", "duplicates", "unmatched", "bad", "views_without_address")
SIGNATURE_FIELDS = tuple(name.lower() for name in netfacts.SIGNATURE_HEADERS)
USER_AGENT = "user-agent"
SEC_PURPOSE = edge_token.HEADERS["sec_purpose"]

View = namedtuple("View", "session pv first_ms path scheme host whole mark endpoint")
NO_PAGE = (None, None, None, False, None, None)  # a page view whose URL has no address that can be read
Line = namedtuple("Line", "index t_ms key identity path hosts facts")
Kept = namedtuple("Kept", "rowid session pv facts")  # a line kept before: its requests row
RANKS = {outcome: rank for rank, outcome in enumerate(webbotauth.OUTCOME_ORDER)}  # a better result ranks higher


def record(con, envelope, now_ms, c, directory=None):
    """Match and keep the envelope's records (see the module docstring); returns the counts."""
    return record_lines(con, envelope, now_ms, c, directory)[0]


def record_lines(con, envelope, now_ms, c, directory=None):
    """record(), returning (counts, the sessions whose kept lines took a better copy's result: edge_api.py judges
    them, as those it kept new lines for)."""
    counts = Counter(dict.fromkeys(COUNTS, 0))
    salt, verifier = ip_salt.current(con, now_ms), _Verifier(directory)
    fields = envelope.get("fields") if isinstance(envelope.get("fields"), dict) else {}
    logged = fields.get("logged")  # the headers its format logs; an import before 0.6.5 sent no list
    if not isinstance(logged, list):
        logged = logged_headers(envelope["format"], fields.get("missing"))
    lines, failed, first = [], 0, None
    for index, raw in enumerate(envelope["records"]):
        try:
            line = _line(index, raw, envelope["format"], logged, salt, verifier)
        except THIS_COMPUTERS:  # no line's fault: the batch fails, and the import sends it again
            raise
        except Exception as error:  # any other: anyone can put a line in a site's log, and one line stops no import
            line, failed = None, failed + 1
            first = first or _fault(error)
        if line is None:
            counts["bad"] += 1
        else:
            lines.append(line)
    if failed:
        with contextlib.suppress(OSError):  # a log that cannot be written (a closed pipe) fails no batch
            print(text("log_lines_skipped", count=failed, error=first), file=sys.stderr, flush=True)
    counts["records"] = len(lines)
    if not lines:
        return dict(counts), set()
    window_ms, skew_ms = c["log_match_window_s"] * MS_PER_S, c["log_match_skew_s"] * MS_PER_S
    low_ms, high_ms = min(line.t_ms for line in lines) - skew_ms, max(line.t_ms for line in lines) + window_ms
    views, kept, taken, without_address = _candidates(con, low_ms, high_ms)
    counts["views_without_address"] = without_address
    # identity: the copy of a line this import keeps (the first of those with the best result); where its first
    # copy stood among the import's lines
    best, first_at = {}, {}
    for line in sorted(lines, key=lambda each: (each.t_ms, each.index)):  # (_rank); and where its first copy stood
        first_at.setdefault(line.identity, line.index)
        if line.identity not in best or _rank(line.facts) > _rank(best[line.identity].facts):
            best[line.identity] = line
    duplicates = {line.index for line in lines if line.identity in kept or best[line.identity] is not line}
    changed = {_replace(con, kept[identity], line) for identity, line in best.items()
               if identity in kept and _rank(line.facts) > _rank(kept[identity].facts)}
    chosen = {}
    for same_path in (True, False):  # the copy kept chooses where its first copy stood (its copies share t_ms)
        for line in sorted(lines, key=lambda each: (each.t_ms, first_at[each.identity], each.index)):
            if line.index in chosen or line.index in duplicates:
                continue
            view = _choose(line, views.get(line.key, ()), taken, window_ms, skew_ms, same_path)
            if view is not None:
                chosen[line.index] = (view, same_path)
                taken.add((view.session, view.pv))
    for line in lines:
        view, by_path = chosen.get(line.index, (None, False))
        if view is not None:
            con.execute("INSERT INTO requests(session_id, recv_ms, seq, pv, facts) VALUES(?,?,NULL,?,?)",
                        (view.session, line.t_ms, view.pv, json.dumps(_facts(line, view, by_path))))
    counts.update(matched=len(chosen), duplicates=len(duplicates))
    counts["unmatched"] = len(lines) - len(chosen) - len(duplicates)
    return dict(counts), changed


def _rank(facts):
    """Where a line's Web Bot Auth result stands (webbotauth.OUTCOME_ORDER), kept as its page's own or apart alike:
    the result of its own check; none for a line without one."""
    found = facts.get(WEB_BOT_AUTH) or facts.get(WEB_BOT_AUTH_ELSEWHERE)
    return RANKS.get(found.get("outcome"), 0) if isinstance(found, dict) else 0


def _replace(con, kept, line):
    """Give a kept line the facts of a copy whose result outranks its own, placed as that copy's (_facts) for the page
    view the kept line opened; returns its session."""
    page = _first_urls(con, kept.session).get(kept.pv, NO_PAGE)
    view = View(kept.session, kept.pv, None, *page)
    con.execute("UPDATE requests SET facts=? WHERE rowid=?",
                (json.dumps(_facts(line, view, view.path == line.path)), kept.rowid))
    return kept.session


# ---------------------------------------------------------------- one record
def _fault(error):
    """A line's error as the log names it: its kind and where it was raised, never what it says, which may quote the
    line (its address is in no message: the module docstring)."""
    frames = traceback.extract_tb(error.__traceback__)
    where = f" ({os.path.basename(frames[-1].filename)}, line {frames[-1].lineno})" if frames else ""
    return type(error).__name__ + where


def _line(index, raw, format_name, logged, salt, verifier):
    """The Line of a record /edge received, or None when it is not one. Its address leaves nothing behind but the
    look-up's result and the two salted hashes."""
    record = _well_formed(raw)
    if record is None:
        return None
    hashes = netfacts.address_hashes(salt, record.ip)
    if not hashes:
        return None
    facts = netfacts.request_facts(record.headers, None, False, netfacts.look_up(record.ip))
    purpose = edge_token.request_facts("", record.headers, ())["sp"]  # what the middleware's token keeps of it
    if purpose is not None:
        facts["headers"].append([SEC_PURPOSE, purpose])
    facts.pop("names", None)
    facts.pop("origin", None)
    path = record.path or ""  # matched whole: only the fact kept is cut at the cap
    facts.update(source=SOURCE, format=format_name, method=record.method,
                 path=path[:sizes()["max_chars"]["token_path"]], status=record.status, **hashes)
    if logged is not None:
        facts["logged"] = logged
    signature = verifier.check(record)
    if signature is not None:
        facts[WEB_BOT_AUTH] = signature
    key = (hashes["ip_hash"], _header_value(facts["headers"], USER_AGENT))
    return Line(index, record.t_ms, key, _identity(key, record.t_ms, facts), path, _line_hosts(record), facts)


def _facts(line, view, by_path):
    """The facts a matched line is kept with: its signature's result apart unless the line is its page view's own
    request, kept with its page's mark then (see the module docstring)."""
    if WEB_BOT_AUTH not in line.facts:
        return line.facts
    if _own(line, view, by_path):
        return dict(line.facts, **{WEB_BOT_AUTH_OWN: view.mark})
    facts = {name: value for name, value in line.facts.items() if name != WEB_BOT_AUTH}
    return dict(facts, **{WEB_BOT_AUTH_ELSEWHERE: line.facts[WEB_BOT_AUTH]})


def _own(line, view, by_path):
    """Whether a matched line is its page view's own request: of its path, of a page URL kept whole whose host can be
    read, naming one place (_one_place), and each scheme and host it names the page's (_same)."""
    return (by_path and view.whole and view.host != addresses.UNREADABLE and _one_place(line.hosts)
            and all(_same(scheme, host, view) for scheme, host in line.hosts))


def _one_place(hosts):
    """Whether what a line names of where it was sent can be one place: one scheme, and one host by it, each with the
    scheme's default port written (Host: shop.example beside https://shop.example:443/account is one; a host that
    cannot be read is no page's anyway: _same)."""
    schemes = {scheme for scheme, _ in hosts if scheme}
    if len(schemes) > 1:
        return False
    scheme = next(iter(schemes), None)
    named = {addresses.host(host, scheme, default=True) for _, host in hosts if host and host != addresses.UNREADABLE}
    return len(named) <= 1


def _same(scheme, host, view):
    """Whether a scheme and host a line names (either may be None: not given) can be its page's: never a host that
    cannot be read; a scheme the page's when it names one; a host the page's when it names one, by the scheme they
    share or, with no scheme from the line, with the port the line gives read by the page's (view.endpoint)."""
    if host == addresses.UNREADABLE or (None not in (scheme, view.scheme) and scheme != view.scheme):
        return False
    if host is None or view.host is None:
        return True
    return host == view.host or (scheme is None and host == view.endpoint)


def _well_formed(raw):
    """A LogRecord from a record as logs.to_json() writes it ({t, ip, m, u, s, h, sc, hd}), or None."""
    caps = SPEC["edge"]["max_chars"]
    if not isinstance(raw, dict):
        return None
    t_ms, ip, method, target, status = raw.get("t"), raw.get("ip"), raw.get("m"), raw.get("u"), raw.get("s")
    host, scheme, headers = raw.get("h"), raw.get("sc"), raw.get("hd")
    ok = (type(t_ms) is int and t_ms >= 0 and type(status) is int and short_text(ip, caps["ip"])
          and short_text(method, caps["method"]) and short_text(target, caps["target"])
          and (host is None or short_text(host, caps["host"]))
          and (scheme is None or short_text(scheme, caps["scheme"]))
          and isinstance(headers, dict)
          and all(short_text(name, caps["field"]) and short_text(value, caps["header"])
                  for name, value in headers.items()))
    if not ok:
        return None
    return LogRecord(t_ms, ip, method, target, None, status, host, scheme,
                     {name.lower(): value for name, value in headers.items()})


def short_text(value, cap):
    """Whether value is a text field an /edge envelope may hold: a string, not empty, of at most cap characters
    (data/logs.json edge.max_chars; edge_api checks the envelope's own fields with it too)."""
    return isinstance(value, str) and 0 < len(value) <= cap


def _line_hosts(record):
    """Where a log line's request says it was sent, each once as (scheme, addresses.host()), either None when not
    given: its absolute-form target's (whose host is never missing: an empty one cannot be read), then its Host by the
    scheme the log gives (with no scheme, with any port it gives: one its signature's check may have read as https's
    default is still the port it names)."""
    absolute = ABSOLUTE_FORM.match(record.target or "")
    scheme, _, authority = absolute.group(0).lower().partition("://") if absolute else (None, None, None)
    came = (record.scheme or "").lower() or None
    named = ((scheme, addresses.host(authority, scheme) or addresses.UNREADABLE) if absolute else (None, None),
             (came, addresses.host(record.host, came)))
    return tuple(pair for pair in dict.fromkeys(named) if pair != (None, None))


def _header_value(pairs, name):
    """The first value of the header name (any case) among stored [name, value] pairs, or None."""
    return next((value for key, value in pairs or () if str(key).lower() == name), None)


def _identity(key, t_ms, facts):
    return key + (t_ms, facts["method"], facts["path"], facts["status"])


class _Verifier:
    """Web Bot Auth verification of a record at the time it was logged, against the release's keys (or the
    directory given); a record without any of its headers is not verified."""

    def __init__(self, directory):
        self.directory = directory

    def check(self, record):
        if not any(name in record.headers for name in SIGNATURE_FIELDS):
            return None
        request = httpsig.Request(record.method, record.scheme or SPEC["default_scheme"], record.host or "",
                                  record.target, list(record.headers.items()))
        result = webbotauth.verify_request(request, self._directory(), record.t_ms / MS_PER_S)
        return {name: getattr(result, name) for name in VERIFICATION_FIELDS}

    def _directory(self):
        if self.directory is None:
            try:
                keys = lists.current().key_directories()
            except lists.ListsError:  # no readable lists: every signer is unknown, so declared
                keys = {}
            self.directory = webbotauth.KeyDirectory(keys, webbotauth.default_settings())
        return self.directory


# ---------------------------------------------------------------- the visits around the lines
def _candidates(con, low_ms, high_ms):
    """The page views whose first upload arrived between low_ms and high_ms, by (address hash, User-Agent), but those
    that continue in their session, opened in another one before (visit_batches.continued, read only for page views in
    the window); the lines kept already for these visits, by identity (Kept: the first of those with one identity), and
    the page views they opened; and how many page views had no address to match by."""
    views, kept, taken, without = defaultdict(list), {}, set(), 0
    sessions = con.execute("SELECT id FROM sessions WHERE end_ms >= ? AND start_ms <= ?", (low_ms, high_ms))
    for (session,) in sessions.fetchall():
        first_uploads = {}
        for rowid, pv, recv_ms, seq, text in con.execute("SELECT rowid, pv, recv_ms, seq, facts FROM requests "
                                                         "WHERE session_id=? ORDER BY recv_ms, rowid", (session,)):
            if seq is not None:  # an upload of cake.js format v1
                first_uploads.setdefault(pv, (recv_ms, text))
                continue
            facts = json.loads(text) if pv is not None else {}  # a cake 0.3.4 upload has no page view
            if facts.get("source") == SOURCE:
                key = (facts.get("ip_hash"), _header_value(facts.get("headers"), USER_AGENT))
                kept.setdefault(_identity(key, recv_ms, facts), Kept(rowid, session, pv, facts))
                taken.add((session, pv))
        in_window = {pv: first for pv, first in first_uploads.items() if low_ms <= first[0] <= high_ms}
        if not in_window:
            continue
        pages, continued = _first_urls(con, session), visit_batches.continued(con, session, in_window)
        for pv, (first_ms, text) in in_window.items():
            if pv in continued:
                continue
            facts = json.loads(text)
            ip_hash, user_agent = facts.get("ip_hash"), _header_value(facts.get("headers"), USER_AGENT)
            if not ip_hash or user_agent is None:  # no line can match it
                without += not ip_hash  # only an address missing is counted: doctor names it
                continue
            views[(ip_hash, user_agent)].append(View(session, pv, first_ms,
                                                     *pages.get(pv, NO_PAGE)))
    return views, kept, taken, without


def _first_urls(con, session):
    """(path, scheme, host, whole, mark, endpoint) of each page view's URL, as its first batch gave it
    (visit_batches.first_urls; the mark when it is whole; endpoint: its host with its port written even when it is its
    scheme's default); an address that cannot be read has no path to match, only a time."""
    return {pv: _page(parts, whole) for pv, (parts, whole) in visit_batches.first_urls(con, session).items()}


def _page(parts, whole):
    if not parts:
        return NO_PAGE
    scheme = parts.scheme.lower() or None
    if scheme in httpsig.DEFAULT_PORTS and not parts.netloc:  # https:///account: a scheme of hosts, and none named
        return ((parts.path or "/"), scheme, addresses.UNREADABLE, whole, None, addresses.UNREADABLE)
    host = addresses.host(parts.netloc, parts.scheme)
    return ((parts.path or "/"), scheme, host, whole,
            visit_batches.page_mark(parts) if whole else None, addresses.host(parts.netloc, parts.scheme, default=True))


def _choose(line, views, taken, window_ms, skew_ms, same_path):
    best, best_gap = None, None
    for view in views:
        gap = view.first_ms - line.t_ms
        if (view.session, view.pv) in taken or not -skew_ms <= gap <= window_ms:
            continue
        if same_path and view.path != line.path:
            continue
        if best is None or gap < best_gap:
            best, best_gap = view, gap
    return best
