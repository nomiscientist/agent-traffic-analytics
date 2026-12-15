"""A visit's stored uploads, given back in cake.js's upload format, for the readers built on its batches.

batches(con, session_id) -> one batch per page view, in the order the page views' first records were made:
{"v", "s", "pv", "seq", "t", "u", "e", "r", "x"}, with the page view's header (t, u) from its first batch in the
batches table and its records from the streams in time order, each once (a batch sent twice was stored once).
env_signals.from_cake reads these as it reads cake.js's own batches. A cake 0.3.4 visit has no page views: it
comes back as one batch with pv None and the session's URL. A page view that began in an earlier session of the tab
and went on in this one (a new session begun on the page after 30 minutes without activity, session_split.py) brings
its signal records from that session too, those of BROUGHT: the page record, the environment and the checks were made
once, when the page opened, and they describe the browser this session runs in as well, and the start of the watch on
agent marks says that the watch runs on the page. botscent's records come too, with only their reasons that describe
the browser and its machine (env_rules.json botscent.machine_reasons, among them 1Password's credential accessors,
which name Muse's cloud browser), from any of its records (cake.js makes one when the page opens, at each change
botscent reports, a while later and at the exit): whenever botscent found them, they describe the browser this
session runs in as well. What an agent product showed at a moment of that session (a mark it drew, botscent's other
reasons, which name such marks too, and the verdict and name botscent drew from all of them) and the page's other
moments stay there: an agent that acted before the session began is no evidence of who acts in it, nor is a DOM
lookup the page's exit record lists from before it (hookHits, each with its time). A page view whose page record is
in this session opened here and brings nothing, whatever page view id another session used.

batches(con, session_id, raw) -> the judge's reading (evidence.py), raw a list: every record of every stream, each
decoded once, with the texts of its field names and values one string each (of all the session's records), the same
records equal in the same order; of the replay, only the events the environment reads (rrweb_events.is_viewport_size).
Each raw input record comes with its page view (pg) and is added to raw too, in time order, for the behaviour layer:
the environment and the behaviour layer read the one record, and neither changes it.

collect_requests(con, session_id) -> the network facts of the visit's upload requests (netfacts.request_facts),
oldest first, in from_cake's collect_requests shape: {"headers": [[name, value], ...]}, with "ip_class" when the
address was looked up (no key: unknown). The server half of each page is in the srv table (batches.token_id), and in
the requests rows of source "log" a web server's log added: page requests, which are left out here.

first_urls(con, session_id) -> {pv: (parts, whole)} of the URL its first batch with one gave: its parts
(addresses.split; None when it cannot be read, or when urlsplit would not read it as written: with a tab, a line break
or another control character in it, which it removes, or a space at either end) and whether it is whole (not when it
is as long as the cap upload.py cuts it at: it may be the start of a longer one). log_match.py matches log lines by
these URLs, and evidence.py checks the lines against them when it reads them: an upload that comes late (by seq) can
make another URL the first.

page_mark(parts) -> a short mark of a page: its URL's scheme, host and path (parts as first_urls gives them), what a
log line is matched by, hashed (no address is kept); its host as a line's is compared (addresses.host: lower case,
without its scheme's default port), so one page written two ways has one mark. A line log_match.py matched as its page
view's own keeps its page's mark, and evidence.py counts it as the visit's own while the page view's first URL has that
mark.

log_page_requests(con, session_id) -> {pv: {"headers", "logged"}} for the matched log-imported page requests of one
visit, first log row per page view winning; legacy rows without "logged" infer it from named formats or fall back to [].

continued(con, session_id, views) -> the page views among views that continue in this session, opened in another one
before: no page request now is theirs (log_match.py), nor a line kept for one (evidence.py).

raw_record(record) -> a raw input record as the judge reads it: collect keeps what an upload held (anything with a
time), and cake.js copies what the browser reports, which a page's script can redefine; a field the judge reads
(RAW_TEXTS, RAW_NUMBERS, RAW_BOX) that holds a value of another type than cake.js sends is left out, read as not
recorded, as touch_device.py reads the environment record; so is a position (RAW_PAIRS) one of whose two numbers is
not there. A record cake.js made comes back as it is. batches() gives the raw records so, and evidence.py hands them to
the behaviour layer so.
"""
import hashlib
import json

from agentcake import addresses, log_formats, streams
from agentcake.datafiles import sizes
from agentcake.detect.env_rules import load_rules
from agentcake.detect.rrweb_events import is_viewport_size
from agentcake.detect.shapes import is_measure
from agentcake.upload import FORMAT_VERSION, RECORD_FIELDS

FIELD_OF_STREAM = {stream: key for key, stream, _ in RECORD_FIELDS}
SIGNALS_STREAM = "env"  # the stream cake.js's signal records ("x") are kept in
PAGE_RECORD = "page"  # protocol: the signal record cake.js makes when a page view opens (docs/collect-format.md)
SESSION_RECORD = "session"  # protocol: the one it makes when it begins a new tab session on an open page
LOOKUPS_RECORD, LOOKUPS = "globals", "hookHits"  # protocol: the exit record and its list of watched DOM lookups
RAW_KEY, RRWEB_KEY = FIELD_OF_STREAM["raw"], FIELD_OF_STREAM["rrweb"]  # the upload fields of raw input and rrweb
PAGE_FIELD = "pg"  # the page view a raw input record the judge reads was stored under (evidence.py)
LOG_SOURCE = "log"  # log_match.SOURCE: the requests rows `agentcake logs import` adds
# protocol: the signal records (docs/collect-format.md) cake.js makes once when a page opens to describe its browser,
# and the agent marks' watch (its start and exit records, never a mark): what a continued page view brings
BROUGHT = frozenset({"page", "env", "auto", "cdp", "probes", "botd", "frames", "markers"})
# protocol: botscent's record, its list of reasons, and what a continued page view keeps of one beside the reasons that
# describe the browser and its machine: when it was made and botscent's version, never its verdict or the name it gave
BOTSCENT_RECORD, REASONS, BOTSCENT_KEPT = "botscent", "reasons", ("t", "ty", "ver")
# protocol: the raw record fields the judge reads (docs/collect-format.md, "r: raw input records"), by the type cake.js
# sends: text, a number (none for a value it has not, as null; one beyond what a JavaScript number counts in whole
# units is no measure, shapes.is_measure), and the target's box
RAW_TEXTS = ("ty", "pt", "kc", "it", "s", "pg")
RAW_NUMBERS = ("tr", "hf", "vs", "cx", "cy", "sx", "sy", "mx", "my", "pr", "d", "rp", "ic")
RAW_BOX, BOX_SIDES = "r", 4  # protocol: [left, top, width, height]
RAW_PAIRS = (("cx", "cy"), ("sx", "sy"), ("mx", "my"))  # a position: both numbers or neither


def collect_requests(con, session_id, left_out=()):
    """The uploads' request facts as env_signals.from_cake reads them, but those of a page view in left_out (one the
    verdict's rule 0 leaves out, evidence.py)."""
    out = []
    for pv, text in con.execute("SELECT pv, facts FROM requests WHERE session_id=? ORDER BY recv_ms, rowid",
                                (session_id,)):
        facts = json.loads(text)
        if facts.get("source") == LOG_SOURCE or pv in left_out:  # a log line is no upload; None: a legacy view's
            continue
        out.append({"headers": facts["headers"], **({"ip_class": facts["ip_class"]} if "ip_class" in facts else {})})
    return out


def first_urls(con, session_id):
    """The page views' first URLs (see the module docstring)."""
    found, cap = {}, sizes()["max_chars"]["url"]
    for pv, url in con.execute("SELECT pv, url FROM batches WHERE session_id=? ORDER BY pv, seq", (session_id,)):
        if pv not in found and url:
            found[pv] = (addresses.split(url) if url.isprintable() and url == url.strip(" ") else None), len(url) < cap
    return found


def page_mark(parts):
    """A short mark of a page (see the module docstring)."""
    text = "\n".join((parts.scheme, addresses.host(parts.netloc, parts.scheme) or "", parts.path or "/"))
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:sizes()["page_mark_hex"]]


def log_page_requests(con, session_id):
    """Matched log-imported page requests of one visit, as {pv: {"headers", "logged"}} for env_signals.from_cake."""
    out = {}
    for pv, text in con.execute("SELECT pv, facts FROM requests WHERE session_id=? ORDER BY recv_ms, rowid",
                                (session_id,)):
        if pv is None or pv in out:
            continue
        facts = json.loads(text)
        if facts.get("source") != LOG_SOURCE:
            continue
        logged = facts.get("logged")
        if not isinstance(logged, list):
            logged = log_formats.logged_headers(facts.get("format")) or []
        out[pv] = {"headers": facts.get("headers") or [], "logged": logged}
    return out


def continued(con, session_id, views):
    """The page views among views that continue in this session, opened in another one before: this session has no page
    record of them, and cake.js began it on them (its session record says so by itself, kept or not the session it
    opened in) or an earlier session of the same tab holds them (the collector cut the tab's visit, session_split.py).
    Their page request came before, in that other session: a request now is another tab's (log_match.py), and so is a
    line kept for one (evidence.py). Another tab's session with the same page view id says nothing (Codex review,
    rounds 5 and 6)."""
    wanted, kinds = {pv for pv in views if pv is not None}, {}
    if not wanted:
        return set()
    for _, _, text, page in streams.read_events(con, session_id, [SIGNALS_STREAM], with_page=True):
        record = json.loads(text) if page in wanted else None
        kind = record.get("ty") if isinstance(record, dict) else None
        if isinstance(kind, str):  # a kind that is no text, which the upload reader keeps, says nothing
            kinds.setdefault(page, set()).add(kind)
    unopened = {pv for pv in wanted if PAGE_RECORD not in kinds.get(pv, ())}
    began_here = {pv for pv in unopened if SESSION_RECORD in kinds.get(pv, ())}
    return began_here | _held_earlier_in_tab(con, session_id, unopened - began_here)


def _held_earlier_in_tab(con, session_id, views):
    """Of views, those an earlier session of this session's tab holds (none in a data folder from before session_split,
    which has no session_web): one begun no later, as the collector received it. session_split cuts a tab's next session
    only once the one before is there, so a tab's sessions never began in the other order; but uploads that waited in
    the browser come in together, and then two of its sessions began in the same millisecond (Codex review, round 7,
    item 2)."""
    tabs = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_web'").fetchone()
    if not views or not tabs:
        return set()
    earlier = con.execute(
        "SELECT w.session_id FROM session_web w JOIN sessions s ON s.id = w.session_id JOIN sessions me ON me.id = ? "
        "WHERE w.tab_id = (SELECT tab_id FROM session_web WHERE session_id = ?) AND w.session_id != me.id "
        "AND s.start_ms <= me.start_ms",
        (session_id, session_id)).fetchall()
    held = set()
    for (other,) in earlier:
        held |= {pv for pv in views - held
                 if con.execute("SELECT 1 FROM batches WHERE session_id=? AND pv=? LIMIT 1", (other, pv)).fetchone()}
    return held


def batches(con, session_id, raw=None):
    heads = {}
    for pv, t, url in con.execute("SELECT pv, t, url FROM batches WHERE session_id=? ORDER BY pv, seq", (session_id,)):
        heads.setdefault(pv, (t, url))
    views, texts = {}, {}
    for _, stream, text, page in streams.read_events(con, session_id, with_page=True):
        view = views.setdefault(page, {key: [] for key in FIELD_OF_STREAM.values()})
        key, record = FIELD_OF_STREAM[stream], json.loads(text)
        if raw is None:
            view[key].append(raw_record(record) if key == RAW_KEY else record)
        elif key == RAW_KEY:  # the judge's: the one record the environment and the behaviour layer read
            record = _shared(record, texts)
            record[PAGE_FIELD] = page if page is None else texts.setdefault(page, page)
            record = raw_record(record)
            view[key].append(record)
            raw.append(record)
        elif key != RRWEB_KEY or is_viewport_size(record):
            view[key].append(_shared(record, texts))
    if not views:
        return []
    _earlier_signals(con, session_id, views)
    url = (con.execute("SELECT url FROM sessions WHERE id=?", (session_id,)).fetchone() or (None,))[0]
    out = []
    for pv, records in views.items():
        made, page_url = heads.get(pv, (None, url))
        out.append({"v": FORMAT_VERSION, "s": session_id, "pv": pv, "seq": 0, "t": made, "u": page_url, **records})
    return out


def _shared(record, texts):
    """The record with each field name and text value the string of that text in texts (see the module docstring)."""
    if not isinstance(record, dict):
        return record
    share = texts.setdefault
    return {share(name, name): share(value, value) if type(value) is str else value for name, value in record.items()}


def raw_record(record):
    """The record without the fields the judge reads that hold another type than cake.js sends (see the docstring)."""
    wrong = [name for name in RAW_TEXTS if record.get(name) is not None and not isinstance(record[name], str)]
    wrong += [name for name in RAW_NUMBERS if record.get(name) is not None and not is_measure(record[name])]
    box = record.get(RAW_BOX)
    if box is not None and not (isinstance(box, list) and len(box) == BOX_SIDES and all(map(is_measure, box))):
        wrong.append(RAW_BOX)
    for pair in RAW_PAIRS:
        given = [name for name in pair if name in record]
        if given and any(record.get(name) is None or name in wrong for name in pair):
            wrong += given
    return {name: value for name, value in record.items() if name not in wrong} if wrong else record


def _earlier_signals(con, session_id, views):
    """Put before each page view's own signal records those of BROUGHT the tab's earlier sessions kept for it, the
    oldest session's first, so that they stay in the order they were made. Only a page view the session continues
    has them: one whose page record (made when it opened) is its own opened here, whatever page view id another
    session used. A page view cake.js began a new tab session on (its session record) takes them from any earlier
    session of that page view, as does one the collector cut (session_split.py) from a session that began so; another
    one the collector cut, from the tab's own earlier sessions only. A botscent record comes with them as _brought
    gives it. A continued page view's exit record keeps only the DOM lookups made since its own records begin
    (_since)."""
    signals = FIELD_OF_STREAM[SIGNALS_STREAM]
    shared = {pv for pv, view in views.items() if pv is not None
              and not any(isinstance(record, dict) and record.get("ty") == PAGE_RECORD for record in view[signals])}
    for pv in shared:  # whether or not an earlier session is still kept
        first = _first_time(views[pv])
        views[pv][signals] = [_since(record, first) for record in views[pv][signals]]
    if not shared:
        return
    # cake.js since 0.6.2 begins a new tab id on the page itself (its session record): any earlier session of that
    # page view; else the collector cut the tab (session_split.py): the tab's own earlier sessions only
    rotated = {pv for pv in shared if any(_began_here(record) for record in views[pv][signals])}
    tabs = con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'session_web'").fetchone()
    same_tab, joined, first = (("MAX(w.tab_id IS (SELECT tab_id FROM session_web WHERE session_id = ?))",
                                "LEFT JOIN session_web w ON w.session_id = b.session_id", (session_id,)) if tabs
                               else ("0", "", ()))  # a data folder from before session_split, read as it is
    earlier = con.execute(
        f"SELECT b.session_id, {same_tab} FROM batches b JOIN sessions s ON s.id = b.session_id {joined} WHERE b.pv IN "
        "(SELECT value FROM json_each(?)) AND b.session_id != ? AND s.start_ms <= (SELECT start_ms FROM sessions WHERE "
        "id=?) GROUP BY b.session_id ORDER BY MIN(s.start_ms), b.session_id",
        (*first, json.dumps(sorted(shared)), session_id, session_id)).fetchall()
    for other, same_tab in earlier:  # the collector cut this session from one cake.js began on the page view
        if same_tab:
            rotated |= {page for _, _, text, page in streams.read_events(con, other, [SIGNALS_STREAM], with_page=True)
                        if page in shared and _began_here(json.loads(text))}
    brought, machine = {}, load_rules().botscent.get("machine_reasons", ())
    for other, same_tab in earlier:
        for _, _, text, page in streams.read_events(con, other, [SIGNALS_STREAM], with_page=True):
            record = _brought(json.loads(text), machine) if page in rotated or (same_tab and page in shared) else None
            if record is not None:
                brought.setdefault(page, []).append(record)
    for page, records in brought.items():
        views[page][signals] = records + views[page][signals]


def _brought(record, machine):
    """An earlier session's signal record as a continued page view brings it, or None for one that stays there: a
    record of BROUGHT as it is; a botscent record with only its reasons that describe the browser and its machine
    (machine: env_rules.json botscent.machine_reasons), when it has one, and without the verdict and the name
    botscent drew from all its reasons, the page's moments among them."""
    kind = record.get("ty") if isinstance(record, dict) else None
    if not isinstance(kind, str):
        return None
    if kind in BROUGHT:
        return record
    reasons = record.get(REASONS) if kind == BOTSCENT_RECORD else None
    kept = [reason for reason in reasons if reason in machine] if isinstance(reasons, list) else []
    return {**{key: record[key] for key in BOTSCENT_KEPT if key in record}, REASONS: kept} if kept else None


def _began_here(record):
    """Whether a signal record is the session record cake.js begins a new tab session on a page with."""
    return isinstance(record, dict) and record.get("ty") == SESSION_RECORD


def _first_time(view):
    """When the session's own records of a page view begin: the earliest time of its raw and signal records."""
    times = [record.get("t") for key in (RAW_KEY, FIELD_OF_STREAM[SIGNALS_STREAM]) for record in view[key]
             if isinstance(record, dict)]
    return min((t for t in times if is_measure(t)), default=None)


def _since(record, first):
    """A continued page view's exit record with only the DOM lookups (hookHits, each with its time) made since the
    session began: like an agent's marks, one made in an earlier session is no evidence of who acts in this one."""
    hits = record.get(LOOKUPS) if isinstance(record, dict) and record.get("ty") == LOOKUPS_RECORD else None
    if first is None or not isinstance(hits, list):
        return record
    return dict(record, **{LOOKUPS: [hit for hit in hits  # a lookup whose time is unreadable is none of this session's
                                     if isinstance(hit, dict) and is_measure(hit.get("t")) and hit["t"] >= first]})
