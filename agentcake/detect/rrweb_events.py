"""Rebuild the raw-event format of the behaviour features from an rrweb recording.

Sessions without raw DOM events (recorded by cake 0.3.x, or PostHog-style recordings) only have rrweb. rrweb keeps
sampled mouse positions, mouse interactions, scroll positions, input lengths and page metas. It has no keydown, no
wheel, no isTrusted, hasFocus or visibility, no screenX/Y, no movementX/Y and no element boxes. The events built
here say so: trust, focus and visibility are taken as given (tr = hf = vs = 1), movement is unknown (mx = my =
None), and the features that need keys, wheels or screen positions must be read with
features.session_features(events, raw_input=False), the model's missing-data variant.

Two steps, as in our study of PostHog replays: interaction_rows() keeps the interaction events as compact rows (the
layout of its PostHog downloads), events_from_rows() turns rows into events. Ported from our own code:
the PostHog study's phcore.py (compress_rrweb, rr_to_lab, win; 2026-11-12), with one
change: a press keeps the pointer type rrweb names (phcore read every click as a mouse's). No feature reads it; the
behaviour model's mouse check does (model.mouse_pointer: a finger's slow pointer is no agent's). A recording holds what
was uploaded: a value of another shape than rrweb records (an object, a list of positions, a number for a place or an
offset) is read as not recorded (shapes.py), and a position without its numbers is no position; an offset no JavaScript
number holds exactly is none either (a time made with it would be no time an upload carries: upload.py).
"""
import itertools

from agentcake.detect.segment import SCRIPTED
from agentcake.detect.shapes import is_measure, list_of, object_of

INCREMENTAL = 3  # protocol: rrweb EventType.IncrementalSnapshot
META = 4  # protocol: rrweb EventType.Meta (width and height of the viewport at a full snapshot)
MOUSE_MOVE = 1  # rrweb IncrementalSource.MouseMove
MOUSE_INTERACTION = 2  # protocol: rrweb IncrementalSource.MouseInteraction
SCROLL = 3  # protocol: rrweb IncrementalSource.Scroll
VIEWPORT_RESIZE = 4  # protocol: rrweb IncrementalSource.ViewportResize
INPUT = 5  # protocol: rrweb IncrementalSource.Input
TOUCH_MOVE = 6  # protocol: rrweb IncrementalSource.TouchMove
DRAG = 12  # protocol: rrweb IncrementalSource.Drag
POSITION_ROWS = {MOUSE_MOVE: "m", DRAG: "m", TOUCH_MOVE: "t"}
# Of an incremental event of each source of the visitor's input and of the viewport's resizes, the fields of its data
# its rows are made of: _incremental_rows reads no other (_read), so that what the judge keeps of a replay recorded
# without raw input (input_or_meta) makes the rows its whole replay makes. Page content (snapshots, DOM mutations,
# media) makes none. An input's text is read as its length (TextLength).
READ = {**dict.fromkeys(POSITION_ROWS, ("positions",)), MOUSE_INTERACTION: ("type", "x", "y", "pointerType"),
        SCROLL: ("x", "y", "id"), VIEWPORT_RESIZE: ("width", "height"), INPUT: ("text", "isChecked", "userTriggered")}
INPUT_SOURCES = frozenset(READ)


class TextLength(int):
    """An input's text as its length, as the judge keeps it (_read). No JSON text parses to one, so a stored event's
    own text is read as a length only when it is a string, as before 0.6.7, and a kept event is still a JSON value
    (an int), which a tool can hash (the eval's content hash). Read back from JSON, a kept event is a stored event
    again, whose number gives no length: the judge reads what it kept in memory only (evidence.py)."""
    __slots__ = ()


# rrweb MouseInteractions -> DOM event type. Focus, blur, touch-move-departed and touch-cancel are no input here.
INTERACTION_TYPES = {
    0: "mouseup",  # rrweb MouseInteractions.MouseUp
    1: "mousedown",  # rrweb MouseInteractions.MouseDown
    2: "click",  # protocol: rrweb MouseInteractions.Click
    3: "contextmenu",  # protocol: rrweb MouseInteractions.ContextMenu
    4: "dblclick",  # protocol: rrweb MouseInteractions.DblClick
    7: "touchstart",  # protocol: rrweb MouseInteractions.TouchStart
    9: "touchend",  # protocol: rrweb MouseInteractions.TouchEnd
}
# rrweb PointerTypes -> PointerEvent.pointerType. rrweb names the type on a click, and on a press whose type is not
# the one the interaction implies (a pen's mousedown); a click that names none is read as a mouse's.
POINTER_TYPES = {0: "mouse", 1: "pen", 2: "touch"}  # protocol: rrweb PointerTypes Mouse, Pen, Touch
CLICK_POINTER = POINTER_TYPES[0]
NO_COORDINATE = -1

# Row layouts by their second field. t is in ms after t0; window is the browser window the row came from (rows
# made here have None: one recording is one window; the PostHog study's downloads name it).
ROW_FIELDS = {
    "m": ("t", "row", "x", "y", "window"),  # mouse move or drag position
    "t": ("t", "row", "x", "y", "window"),  # touch move position
    "c": ("t", "row", "interaction", "x", "y", "window", "pointer_type"),
    "s": ("t", "row", "x", "y", "window", "node"),  # scroll position of a node
    "i": ("t", "row", "length", "checked", "window", "user_triggered"),  # input: text length only
    "v": ("t", "row", "width", "height", "window"),  # viewport resize
    "M": ("t", "row", "path", "kt", "window", "width", "height", "host"),  # page meta
}


def events_from_rrweb(rrweb_events):
    """rrweb events -> events in the raw-event format, in time order, with epoch-ms times."""
    return events_from_rows(interaction_rows(rrweb_events))


def is_viewport_size(event):
    """Whether an rrweb event records the size of the viewport: a meta event or a viewport resize. Of a replay, the
    environment reads only these (env_signals), and of a session's replay the judge keeps only these for it
    (visit_batches.batches); without raw input, the behaviour layer reads its input too (input_or_meta)."""
    resize = event.get("type") == INCREMENTAL and object_of(event.get("data")).get("source") == VIEWPORT_RESIZE
    return event.get("type") == META or resize


def input_or_meta(event):
    """What interaction_rows reads of an rrweb event, as an event it makes the same rows of; None for one it makes none
    of (page content: snapshots, DOM mutations, media): of a meta event its type, time and viewport size, of one of the
    visitor's input (or a viewport resize) its type, time, source and the fields its rows are made of (_read). Of a
    replay recorded without raw input, the judge keeps only these (evidence.py): all that the behaviour layer and the
    active time (activity.py) read of it, in memory that grows with its input, not with what was typed."""
    kind, data = event.get("type"), object_of(event.get("data"))
    timed = {"timestamp": event["timestamp"]} if "timestamp" in event else {}
    if kind == META:
        return {"type": kind, **timed, "data": {"width": data.get("width"), "height": data.get("height")}}
    source = _key(data.get("source"))
    if kind != INCREMENTAL or source not in READ:
        return None
    return {"type": kind, **timed, "data": {"source": source, **_read(source, data)}}


def interaction_rows(rrweb_events, t0=0):
    """rrweb events -> compact interaction rows (ROW_FIELDS), sorted by time. Page content (snapshots, DOM
    mutations) is left out. t0 is subtracted from every time."""
    rows = []
    for event in rrweb_events:
        t = event.get("timestamp", 0) - t0
        data = object_of(event.get("data"))
        if event.get("type") == INCREMENTAL:
            rows.extend(_incremental_rows(t, data))
        elif event.get("type") == META:
            rows.append([t, "M", None, None, None, data.get("width"), data.get("height"), None])
    rows.sort(key=lambda row: row[0])
    return rows


def events_from_rows(rows):
    """Compact rows -> events in the raw-event format, in time order. Each event carries the page path of its
    window's latest page row ("pg")."""
    events, page_of_window = [], {}
    for values in rows:
        row = _named(values)
        if row["row"] == "M":
            page_of_window[row["window"]] = row["path"]
            continue
        base = {"t": float(row["t"]), "tr": 1, "hf": 1, "vs": 1, "pg": page_of_window.get(row.get("window"))}
        event = _event(row, base)
        if event is not None:
            events.append(event)
    events.sort(key=lambda e: e["t"])
    return events


def _incremental_rows(t, data):
    source = _key(data.get("source"))
    if source not in READ:
        return []  # DOM mutations, media, canvas, fonts and the like: page content, not input
    data = _read(source, data)
    if source in POSITION_ROWS:
        return [[t + _offset(pos["timeOffset"]), POSITION_ROWS[source], round(pos["x"]), round(pos["y"]), None]
                for pos in data["positions"]]
    if source == MOUSE_INTERACTION:
        return [[t, "c", _key(data["type"]), _coordinate(data, "x"), _coordinate(data, "y"), None,
                 _key(data["pointerType"])]]
    if source == SCROLL:
        return [[t, "s", round(_measure(data["x"])), round(_measure(data["y"])), None, data["id"]]]
    if source == VIEWPORT_RESIZE:
        return [[t, "v", data["width"], data["height"], None]]
    length = None if data["text"] is None else int(data["text"])
    return [[t, "i", length, data["isChecked"], None, data["userTriggered"]]]  # INPUT


def _read(source, data):
    """Of an incremental event's data, the fields its rows are made of (READ), each None when it has none: of its
    positions those with a place (a position without one is no move), each its place and time offset alone; an input's
    text as its length (a TextLength: a string's, or the one kept already; none of anything else)."""
    read = {name: data.get(name) for name in READ[source]}
    if source in POSITION_ROWS:
        read["positions"] = [{"x": pos["x"], "y": pos["y"], "timeOffset": pos.get("timeOffset")}
                             for pos in map(object_of, list_of(read["positions"]))
                             if is_measure(pos.get("x")) and is_measure(pos.get("y"))]
    if source == INPUT:
        text = read["text"]
        kept = text if isinstance(text, TextLength) else None
        read["text"] = TextLength(len(text)) if isinstance(text, str) else kept
    return read


def _coordinate(data, axis):
    return round(data[axis]) if is_measure(data.get(axis)) else NO_COORDINATE


def _measure(value):
    return value if is_measure(value) else 0


def _offset(value):
    """A position's timeOffset in ms, as rrweb records one; another value, or one no JavaScript number holds exactly,
    is none (0)."""
    return value if is_measure(value) else 0


def _key(value):
    """A value a table can be looked up by: an object, a list or true and false (no rrweb code or type is one, and
    Python takes true for the code 1) is none."""
    return None if isinstance(value, (dict, list, bool)) else value


def _named(values):
    """A row as a dict of its fields; fields missing at the end of a short row are None."""
    names = ROW_FIELDS.get(values[1], ("t", "row"))
    return dict(itertools.zip_longest(names, values[:len(names)]))


def _event(row, base):
    kind = row["row"]
    if kind == "m":
        return {**base, "ty": "mousemove", "cx": row["x"], "cy": row["y"], "mx": None, "my": None}
    if kind == "t":
        return {**base, "ty": "pointermove", "cx": row["x"], "cy": row["y"]}
    if kind == "c":
        ty = INTERACTION_TYPES.get(row["interaction"])
        if ty is None:
            return None
        event = {**base, "ty": ty, "cx": row["x"], "cy": row["y"]}
        if row.get("pointer_type") in POINTER_TYPES:
            event["pt"] = POINTER_TYPES[row["pointer_type"]]
        if ty == "click":
            event["d"] = 1  # rrweb keeps no detail: read as a button's click, not the keyboard's (detail 0)
            event.setdefault("pt", CLICK_POINTER)
        return event
    if kind == "s":
        return {**base, "ty": "scroll"}
    if kind == "i":  # rrweb's userTriggered false: a script set the field, not the visitor (segment.SCRIPTED)
        scripted = {"tr": SCRIPTED} if row.get("user_triggered") is False else {}
        return {**base, "ty": "input", "it": "insertText", "len": row["length"], **scripted}
    return None
