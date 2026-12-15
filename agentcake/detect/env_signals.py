"""Signals for the environment rules: what a session's recorded data says about its browser, as one dict.

    from_cake(batches, collect_requests=(), page_requests=None, settings=None) -> signals    cake.js, format v1
    from_lab(payloads, requests=(), settings=None) -> signals                                 the research lab

from_cake reads one visit's batches in cake.js's upload format version 1 (docs/collect-format.md): the `x` signal
records (env, auto, globals, cdp, frames, probes, botd, botscent, and the agent marks' marker and markers, read by
markers.page_marks), the `r` raw input records and the `e` rrweb events, which keep the lab's field names. cake.js
always watches the DOM, so a page view with raw records but no dom_add record had nothing added. `collect_requests`
are the collect endpoint's facts of the upload requests ({"headers": [[name, value], ...] or {name: value},
"ip_class": ...}); `page_requests` maps a page view id to the facts of the request that opened that page: its server
half's ({"headers": ...}) or, without one, the first matching row of an imported log ({"headers": ..., "logged":
[name, ...]}, the headers its log format records). A header the request did not send is null; one the format does not
record is left out, so the rules read it as unknown.

from_lab reads the lab's reports in arrival order: env.js's load, probes, click and summary reports carry a `snap`
(env, auto, botd); raw.js's meta, raw and rrweb reports carry `items` (with dom_add and geo, bs.js's lab_botscent
verdicts and, in the recorder's raw.js, its `overlay` check of Claude in Chrome's indicator); `requests` are the lab
server's log rows (method, path, headers), whose POSTs are the uploads and whose GETs are the page requests.

Both give the same dict, which the rules read:

    {"pages": [{"path", "env", "auto", "botd", "dom_add", "botscent", "hidden_input", "pointer_input",
                "nav": {"headers"},
                "markers": {"list", "from", "spans": [{"marker", "product", "kind", "from", "to"}, ...]}}, ...],
     "collect": {"requests": n, "headers": {name: {"present": k, "values": [...]}}, "ua_as_page", "ip_classes": [...]},
     "viewport_changes": [{"page", "dw", "dh", "doh", "w", "h"}, ...],
     "script_settings": {"hook_dom": true}}

ua_as_page: every upload carried a User-Agent the page reported (navigator.userAgent), false when a front door rewrote
them (CloudFront's defaults: "Amazon CloudFront", no Accept-Language); left out when no page reported one.

A key is left out when the session did not record it, so the rules read it as unknown, not as a miss ("markers" comes
from cake.js on a page view where its mark watch ran, and from the recorder's check of Claude in Chrome's indicator on
a page view where it saw the indicator: markers.py). Header names and event types come from the rule table's "signals"
section, and so do the page record fields that say how the site owner had set cake.js (script_settings: from cake.js
only, a setting true when it was on for any page view of the visit; the lab's own scripts had no settings).
hidden_input and pointer_input come from a page's raw input records (input_signals.py). Names, DOM lookups and header
values are each kept once, in first-seen order; a page view keeps at most the DOM lookups cake.js sends (HOOK_HITS_MAX).
"""
from __future__ import annotations

from collections import Counter, defaultdict, namedtuple

from agentcake import addresses
from agentcake.datafiles import load
from agentcake.detect import hook_frames, interception, markers
from agentcake.detect.shapes import count, distinct, is_finite, list_of, object_of
from agentcake.detect.env_rules import load_rules
from agentcake.detect.input_signals import GEO_ITEM, GEO_LAYOUT, hidden_input, pointer_input
from agentcake.detect.rrweb_events import is_viewport_size

# The lab's report kinds that start a page view: env.js's first report and raw.js's first report of a page.
ENV_VIEW_START = "load"
RAW_VIEW_START = "meta"
RAW_EVENTS = "raw"
RRWEB_EVENTS = "rrweb"
BOTSCENT_ITEM = "lab_botscent"
DOM_ADD_ITEM = "dom_add"
BOTD_PROP_PREFIX = "botdprop_"  # env.js names BotD's distinctive-property groups botdprop_<kind>
PAGE_METHOD = "GET"
COLLECT_METHOD = "POST"
USER_AGENT = load("data/edge.json")["headers"]["user_agent"]  # the upload header ua_as_page compares with the page's
DOM_FIELDS = ("tag", "nattr", "attrs", "open_shadow", "disp", "parent", "how")
HOOK_FLAGS = ("pptr", "utilityScript", "puppeteerEval")
HOOK_HITS_MAX = load("data/cakejs.json")["script"]["env"]["hook"]["hits_max"]  # the DOM lookups cake.js keeps of a page
# cake.js format v1: the signal records that hold what the lab sent in env.js's `snap.auto`, and the fields they hold
# (docs/collect-format.md, "The research lab's field names"). `frames` is sent once per visit and holds for all of it.
CAKE_AUTO_FIELDS = {"auto": ("globalsAtLoad", "errorStack", "docInterception"),
                    "globals": ("globalsAtEnd", "hookHits"),
                    "cdp": ("runtimeEnableLeak",),
                    "probes": ("permissions", "workerConsistency", "nativeTampering", "uaFullVersion", "systemFontNames")}
CAKE_VISIT_RECORD = "frames"  # never from a page the verdict's rule 0 leaves out (from_cake's left_out, evidence.py)
CAKE_BOTSCENT_RECORD = "botscent"
CAKE_PAGE_RECORD = "page"
CAKE_RECORD_KEYS = ("t", "ty")

_View = namedtuple("_View", "path first reports")  # one script's reports of one page view; first = arrival index
_Paired = namedtuple("_Paired", "first path env raw")
_Size = namedtuple("_Size", "key width height outer")  # a viewport size and when it was seen (page, source, time)
_Parts = namedtuple("_Parts", "path env autos botd items raw_ran dom_watch botscent nav window window_t rrweb marks")


def _globals(scans):
    """env.js's global-variable scans at load and at the end, as one union; BotD's property groups become a list of
    the group names found, so an empty scan reads as a known 'none found'."""
    found = defaultdict(list)
    for scan in scans:
        for name, names in object_of(scan).items():
            found[name] += [item for item in list_of(names) if isinstance(item, str)]  # a scan finds names only
    out = {name: distinct(items) for name, items in found.items() if not name.startswith(BOTD_PROP_PREFIX)}
    out["botd_props"] = sorted(name[len(BOTD_PROP_PREFIX):] for name, items in found.items()
                               if name.startswith(BOTD_PROP_PREFIX) and items)
    return out


def _auto(autos, frame_patterns):
    """The lab's `auto` layout from one or more reports of it, later reports winning; frame_patterns: the signal
    table's hook_frames, whose tools' frames the kept stacks are read for."""
    if not autos:
        return None
    merged = interception.settled([auto.get(interception.FIELD) for auto in autos])  # agreed, not the latest
    for auto in autos:  # later reports add the asynchronous checks; keep the latest recorded value of each
        merged.update({key: value for key, value in auto.items() if value is not None and key != interception.FIELD})
    merged["globals"] = _globals([auto.get(key) for auto in autos for key in ("globalsAtLoad", "globalsAtEnd")])
    for key in ("globalsAtLoad", "globalsAtEnd"):
        merged.pop(key, None)
    leaks = [auto["runtimeEnableLeak"] for auto in autos if isinstance(auto.get("runtimeEnableLeak"), dict)]
    if leaks:  # the probe runs in rounds; the report with the most rounds has seen the most
        merged["runtimeEnableLeak"] = max(leaks, key=lambda leak: count(leak.get("rounds")))
    if "hookHits" in merged:  # only when the page's DOM methods were wrapped; flags and whose frames, not stacks
        hooks = []
        for hit in (hit for auto in autos for hit in list_of(auto.get("hookHits")) if isinstance(hit, dict)):
            flags = {"fn": hit.get("fn"), **{f: hit.get(f) for f in HOOK_FLAGS},
                     **hook_frames.frames(hit.get("stack"), frame_patterns)}
            if flags not in hooks:
                hooks.append(flags)
                if len(hooks) == HOOK_HITS_MAX:  # cake.js sends at most this many for a page
                    break
        merged["hookHits"] = hooks
    return merged


def _botscent(items):
    reasons = []
    for item in items:
        for reason in list_of(item.get("reasons")):
            if reason not in reasons:
                reasons.append(reason)
    last = items[-1]
    return {"reasons": reasons, "type": last.get("type"), "agent_name": last.get("agent"), "version": last.get("ver")}


def _headers(headers, names, logged=None):
    """Request headers ([name, value] pairs or a dict) as {lower-case name: value} for the names the rules read (never
    cookies or credentials); a logged header the request did not send is null, an unlogged one stays absent."""
    known = names if logged is None else {str(name).lower() for name in logged}
    out = dict.fromkeys(name for name in names if name in known)
    pairs = headers.items() if isinstance(headers, dict) else headers or []
    for name, value in pairs:
        key = str(name).lower()
        if value is not None and key in names and out.get(key) is None:
            out[key] = value
    return out


def _collect(requests, names, page_agents):
    """The upload requests' headers counted per name, ua_as_page (page_agents: what the page reported) and networks."""
    if not requests:
        return None
    headers = {name: {"present": 0, "values": []} for name in names}
    for request in requests:
        for name, value in _headers(request.get("headers"), names).items():
            if value is not None:
                headers[name]["present"] += 1
                headers[name]["values"].append(value)
    for header in headers.values():
        header["values"] = distinct(header["values"])
    out = {"requests": len(requests), "headers": headers}
    if page_agents:
        sent = headers.get(USER_AGENT) or {"present": 0, "values": []}
        out["ua_as_page"] = sent["present"] == len(requests) and set(sent["values"]) <= set(page_agents)
    if any("ip_class" in request for request in requests):
        out["ip_classes"] = sorted({request["ip_class"] for request in requests if request.get("ip_class")})
    return out


def _observations(index, parts):
    """The viewport sizes one page view recorded, in order: the environment snapshot's (at load in the lab, so it
    comes first; at its own time in cake.js), raw geo records and rrweb's sizes."""
    out = []
    if isinstance(parts.window, dict):
        key = (index, 0, 0) if parts.window_t is None else (index, 1, parts.window_t)
        out.append(_Size(key, parts.window.get("iw"), parts.window.get("ih"), parts.window.get("oh")))
    for item in parts.items:
        if item.get("ty") == GEO_ITEM and isinstance(item.get("g"), list):
            geometry = dict(zip(GEO_LAYOUT, item["g"]))
            out.append(_Size((index, 1, item.get("t") or 0), geometry.get("iw"), geometry.get("ih"),
                             geometry.get("oh")))
    for event in filter(is_viewport_size, parts.rrweb):
        data = object_of(event.get("data"))
        out.append(_Size((index, 1, event.get("timestamp") or 0), data.get("width"), data.get("height"), None))
    return out


def _changes(observations):
    """Each change of viewport size between one observation and the next (an outer-height change only when both
    observations recorded the outer height): sizes in numbers a float holds, any other value not recorded."""
    changes, previous = [], None
    for size in sorted(observations, key=lambda o: o.key):
        if not is_finite(size.width) or not is_finite(size.height):
            continue
        if previous is not None and (size.width, size.height) != (previous.width, previous.height):
            change = {"page": size.key[0], "dw": size.width - previous.width, "dh": size.height - previous.height,
                      "w": size.width, "h": size.height}
            if is_finite(size.outer) and is_finite(previous.outer):
                change["doh"] = size.outer - previous.outer
            changes.append(change)
        previous = size
    return changes


def _assemble(parts_per_page, collect_requests, settings, left_out=()):
    """The signals dict from each page view's parts, in page order, and the upload requests (left_out: indexes)."""
    pages, observations = [], []
    for index, parts in enumerate(parts_per_page):
        page = {"path": parts.path}
        if parts.env is not None:
            page["env"] = parts.env
        auto = _auto(parts.autos, settings.get("hook_frames"))  # a table without it: the bundled one
        if auto is not None:
            page["auto"] = auto
        if parts.botd is not None:
            page["botd"] = parts.botd
        if parts.raw_ran:
            if parts.dom_watch:  # without the DOM watch, no dom_add record means unknown, not "nothing added"
                page["dom_add"] = [{key: item.get(key) for key in DOM_FIELDS}
                                   for item in parts.items if item.get("ty") == DOM_ADD_ITEM]
            page["hidden_input"] = hidden_input(parts.items, settings["hidden_input"])
            page["pointer_input"] = pointer_input(parts.items, settings["pointer_input"])
        if parts.botscent:
            page["botscent"] = _botscent(parts.botscent)
        if parts.nav is not None:
            page["nav"] = {"headers": _headers(parts.nav.get("headers"), settings["network_headers"], parts.nav.get("logged"))}
        if parts.marks is not None:
            page["markers"] = parts.marks
        pages.append(page)
        observations += _observations(index, parts)
    signals = {"pages": pages}
    page_agents = [p.env["userAgent"] for i, p in enumerate(parts_per_page) if isinstance(p.env, dict) and i not in
                   left_out and isinstance(p.env.get("userAgent"), str) and p.env["userAgent"]]
    collect = _collect(list(collect_requests), settings["network_headers"], page_agents)
    if collect is not None:
        signals["collect"] = collect
    if observations:
        signals["viewport_changes"] = _changes(observations)
    return signals


# ---------------------------------------------------------------- cake.js, upload format version 1

def _cake_page_views(batches):
    """Each page view's records in arrival order, keeping one copy of a batch sent twice (s, pv, seq); page views in
    page order (the page record's number, else the first batch's time)."""
    seen, views = set(), defaultdict(list)
    for batch in batches:
        key = (batch.get("s"), batch.get("pv"), batch.get("seq"))
        if key not in seen:
            seen.add(key)
            views[batch.get("pv")].append(batch)
    ordered = []
    for pv, view in views.items():
        view.sort(key=lambda batch: batch.get("seq") or 0)
        signals = [record for batch in view for record in batch.get("x") or []]
        number = next((r.get("n") for r in signals if r.get("ty") == CAKE_PAGE_RECORD and is_finite(r.get("n"))),
                      None)
        first_t = min((batch.get("t") or 0) for batch in view)
        ordered.append(((number is None, number or 0, first_t), pv, view, signals))
    return [(pv, view, signals) for _, pv, view, signals in sorted(ordered, key=lambda entry: entry[0])]


def _cake_parts(pv, view, signals, visit, page_requests):
    by_type = defaultdict(list)
    for record in (record for record in signals if isinstance(record.get("ty"), str)):  # of a kind cake.js sends
        by_type[record["ty"]].append(record)
    auto = {}
    for record_type, fields in CAKE_AUTO_FIELDS.items():
        for record in by_type[record_type]:
            auto.update({field: record[field] for field in fields if field in record})
    if "ipcFlooding" in visit:
        auto["ipcFlooding"] = visit["ipcFlooding"]
    if "iframeSharesRealm" in visit:  # the lab kept it inside nativeTampering
        tampering = dict(object_of(auto.get("nativeTampering")))
        tampering["iframeSharesRealm"] = visit["iframeSharesRealm"]
        auto["nativeTampering"] = tampering
    env_record = by_type["env"][-1] if by_type["env"] else None
    env = env_record.get("env") if env_record and isinstance(env_record.get("env"), dict) else None
    botd = by_type["botd"][-1] if by_type["botd"] else None
    raw = [record for batch in view for record in batch.get("r") or []]
    url = next((batch.get("u") for batch in view if batch.get("u")), None)
    return _Parts(path=addresses.path(url), env=env, autos=[auto] if auto else [],
                  botd={k: v for k, v in botd.items() if k not in CAKE_RECORD_KEYS} if botd else None,
                  items=raw, raw_ran=bool(raw), dom_watch=True, botscent=by_type[CAKE_BOTSCENT_RECORD],
                  nav=(page_requests or {}).get(pv),
                  window=env.get("window") if isinstance(env, dict) else None,
                  window_t=env_record.get("t") if env_record else None,
                  rrweb=[event for batch in view for event in batch.get("e") or []],
                  marks=markers.page_marks(signals, raw=raw, until=_last_time(signals + raw)))


def _last_time(records):
    times = [record.get("t") for record in records if isinstance(record.get("t"), (int, float))]
    return max(times) if times else None


def cake_page_order(batches):
    """The page view ids of a visit's batches in the order from_cake lists its pages: what lines up facts kept per
    page view (the server half, prerendering) with the signals' pages and the environment hits' page indexes."""
    return [pv for pv, _, _ in _cake_page_views(list(batches))]


def _script_settings(views, names):
    """How the site owner had set the page script, as the page records say: a setting is true when it was on for any
    page view (the owner can change it between two page views); empty when no page record said."""
    found = {}
    for _, _, signals in views:
        for record in signals:
            if record.get("ty") != CAKE_PAGE_RECORD:
                continue
            for name in names:
                if name in record:
                    found[name] = found.get(name) is True or record[name] is True
    return found


def from_cake(batches, collect_requests=(), page_requests=None, settings=None, left_out=()):
    """Signals of one visit (one `s`) from cake.js's batches (module docstring); no visit record from left_out."""
    settings = settings or load_rules().signals
    views = _cake_page_views(list(batches))
    visit = next(({k: v for k, v in record.items() if k not in CAKE_RECORD_KEYS} for pv, _, signals in views
                  if pv not in left_out for record in signals if record.get("ty") == CAKE_VISIT_RECORD), {})
    parts = [_cake_parts(pv, view, signals, visit, page_requests) for pv, view, signals in views]
    signals = _assemble(parts, collect_requests, settings, {i for i, (pv, _, _) in enumerate(views) if pv in left_out})
    script = _script_settings(views, settings["script_settings"])
    if script:
        signals["script_settings"] = script
    return signals


# ---------------------------------------------------------------- the research lab

def _split(payloads, marker, start):
    """Reports carrying `marker`, grouped into page views: a `start` report opens a view of its path, any other
    report joins the latest view of its path. Returns _View tuples in opening order."""
    views, latest = [], {}
    for index, report in enumerate(payloads):
        if marker not in report:
            continue
        path = report.get("page")
        if report.get("kind") == start or path not in latest:
            latest[path] = len(views)
            views.append(_View(path, index, []))
        views[latest[path]].reports.append(report)
    return views


def _pair(payloads):
    """Page views in load order, each with its env.js and raw.js reports: the k-th view of a path in one script is
    the k-th view of that path in the other (raw.js's meta report often arrives before env.js's load report)."""
    env_views = _split(payloads, "snap", ENV_VIEW_START)
    raw_views = _split(payloads, "items", RAW_VIEW_START)
    raw_by_path = defaultdict(list)
    for view in raw_views:
        raw_by_path[view.path].append(view)
    seen, paired = Counter(), []
    for view in env_views:
        k = seen[view.path]
        seen[view.path] += 1
        raw = raw_by_path[view.path][k] if k < len(raw_by_path[view.path]) else None
        first = min(view.first, raw.first) if raw else view.first
        paired.append(_Paired(first, view.path, view.reports, raw.reports if raw else []))
    for path, views in raw_by_path.items():  # raw.js views beyond what env.js reported for that path
        paired += [_Paired(view.first, path, [], view.reports) for view in views[seen[path]:]]
    return sorted(paired, key=lambda view: view.first)


def _lab_parts(view, nav):
    snaps = [report["snap"] for report in view.env if isinstance(report.get("snap"), dict)]
    env = next((snap["env"] for snap in snaps if isinstance(snap.get("env"), dict)), None)
    botd = [snap["botd"] for snap in snaps if snap.get("botd") is not None]
    items = [item for report in view.raw if report.get("kind") == RAW_EVENTS for item in report.get("items") or []]
    return _Parts(path=view.path, env=env, autos=[snap["auto"] for snap in snaps if isinstance(snap.get("auto"), dict)],
                  botd=botd[-1] if botd else None, items=items,
                  raw_ran=any(report.get("kind") == RAW_EVENTS for report in view.raw),
                  dom_watch=any(item.get("ty") == DOM_ADD_ITEM for item in items),  # some lab raw.js had no watch
                  botscent=[item for item in items if item.get("ty") == BOTSCENT_ITEM], nav=nav,
                  window=env.get("window") if isinstance(env, dict) else None, window_t=None,
                  rrweb=[event for report in view.raw if report.get("kind") == RRWEB_EVENTS
                         for event in report.get("items") or []], marks=markers.recorder_marks(items))


def from_lab(payloads, requests=(), settings=None):
    """Signals of one lab session (see the module docstring)."""
    settings = settings or load_rules().signals
    payloads, requests = list(payloads), list(requests)
    navs = defaultdict(list)
    for request in requests:
        if request.get("method") == PAGE_METHOD:
            navs[request.get("path")].append(request)
    taken, parts = Counter(), []
    for view in _pair(payloads):
        k = taken[view.path]
        taken[view.path] += 1
        parts.append(_lab_parts(view, navs[view.path][k] if k < len(navs[view.path]) else None))
    uploads = [request for request in requests if request.get("method") == COLLECT_METHOD]
    return _assemble(parts, uploads, settings)
