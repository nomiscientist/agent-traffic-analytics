"""The name and verification lists: who a User-Agent says it is, whose published range an address is in, and
which operator a Web Bot Auth signer is, all read from files on this computer.

Like PostHog's bot_definitions.py and bot_ip_networks.py, the lists ship with each release: User-Agent names
from botscent, PostHog, ai.robots.txt and our own (names.json), operators' published address ranges (ip_ranges.json),
Web Bot Auth signers (signers.json) and their key directories (keys.json), all built by lists_build.py from
sources.json. Nothing in this module opens a connection. `agentcake lists update`, and `agentcake serve` once a month
(agentcake/updates.py), write a dated copy under <CAKE_HOME>/lists/, which is used while it is at least as new as the
release's own and this version's list build made it (lists_recipe: an update an older version made waits for one).

    Lists.load(bundled_dir, user_root, reuse=None) -> the snapshot in use (the release's own folder is parsed once per
                            process, and a dated copy that `reuse` was read from is not read again while unchanged)
    current()            -> the same for this CAKE_HOME, kept for the process until an update changes it
    .match_ua(ua)        -> {id, name, operator, category: agent | bot, kind, kind_label, row, evidence, sources,
                             browser, by_design, matched} for a declared name (browser: its kind names a browser
                             people also use by hand; by_design: the environment rules that browser matches by
                             design, measured), a dict with id None and `conflict` when the User-Agent declares
                             several, or None
    .ua_hints(ua)        -> [{id, name}] of the forged shapes it has; both read a User-Agent only as far as an
                             upload keeps one (data/sizes.json)
    .match_ip(address)   -> {range, range_id, range_kind, operator, verifies, ranges, cloud, cdn, relay}; else None
    .signer(host)        -> {host, name, ..., keys, keys_fetched_at} or None; .key_directories() -> {host: [JWK]}
    .status(max_age_days, today) -> {built, age_days, max_age_days, stale, location, sources, skipped}
    .named(name)         -> what .name(list_id) gives for the entry a name a verdict kept stands for, or None
    .alike(name)         -> [the name, then each other name of what the pages call one agent: its entry's name now
                            and each name kept for an entry of that name]
    network_span(block)  -> (IP version, first address, last address) of a published block (lists_spans.py)

An address is looked up and dropped: no result, cache or attribute keeps it.

How a name shows in a User-Agent, botscent's token matching rewritten, is lists_tokens.py's.
"""
import copy
import datetime
import functools
import json
import os
import re
import sys
import threading
from collections import namedtuple

from agentcake import datafiles, failure_wait, paths
from agentcake.detect import lists_compat, lists_entries, lists_recipe
from agentcake.detect.lists_spans import Range, address, network_span
from agentcake.detect.lists_tokens import Pattern, inside

BUNDLED_DIR = os.path.join(paths.PACKAGE_DIR, "data", "lists")
SOURCES_FILE = os.path.join(BUNDLED_DIR, "sources.json")
KINDS_FILE = os.path.join(BUNDLED_DIR, "kinds.json")
SNAPSHOT_FILES = ("names.json", "ip_ranges.json", "signers.json", "keys.json")
PUBLISHED_KINDS = ("agent", "bot")
NETWORK_KINDS = ("relay", "cdn", "cloud")
DATED_DIR = re.compile(r"\d{4}-\d{2}-\d{2}")
TICK_S = datafiles.load("data/files.json")["timestamp_tick_s"]  # the longest step of a folder's time (current())


class ListsError(Exception):
    """A snapshot folder is missing a file or holds one that cannot be read."""


class Unreadable(ListsError):
    """This computer could not read a file of it (too many open files, no permission yet): tried again (current())."""


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, MemoryError, ValueError, RecursionError) as error:  # RecursionError: JSON nested past a decoder
        raise (Unreadable if failure_wait.this_computers(error) else ListsError)(  # that recurses
            f"{path}: {str(error) or repr(error)}") from error


def _as_kept(ua):
    """A User-Agent as far as an upload keeps one (data/sizes.json max_chars.user_agent), whatever length a page
    reported."""
    return ua[:datafiles.sizes()["max_chars"]["user_agent"]]


class Lists:
    """One snapshot of the lists: the release's own folder or one dated update."""

    def __init__(self, files, kinds, location, signature=None):
        names, ranges = files["names.json"], files["ip_ranges.json"]
        self.built, self.schema, self.location, self.skipped = names["built"], names["schema"], location, []
        self.unread = False  # whether this computer could not read a newer copy (load(), current())
        self.signature = signature  # of the files it was read from (_signature): load() reuses it while they are so
        datetime.date.fromisoformat(self.built)  # a build date that is no date makes the snapshot unreadable (skipped)
        self._kinds = kinds["kinds"]
        self._names = lists_compat.canonical_names(names["names"], kinds.get("retired_ids", {}))
        self._named = lists_compat.named_ids(self._names)
        self._matchers = [(entry, [Pattern(p, names["matching"]) for p in entry["patterns"]])
                          for entry in self._names.values() if entry["patterns"]]
        self._hints = [(hint, re.compile(hint["pattern"])) for hint in names["hints"]]
        self._platforms, self._sources = names["platforms"], names["sources"]
        self._raw_ranges = ranges["ranges"]
        self._ranges = [Range(spec) for spec in ranges["ranges"]]
        self._signers = files["signers.json"]["signers"]
        keys = files["keys.json"]
        self._keys, self._responses, self._keys_fetched_at = keys["directories"], keys["responses"], keys["fetched_at"]

    @classmethod
    def from_dir(cls, directory, location, signature=None):
        files = {name: _read_json(os.path.join(directory, name)) for name in SNAPSHOT_FILES}
        try:
            lists_recipe.check(files, own=location == "bundled")  # a dated copy another build made, or half of one
            return cls(files, _read_json(KINDS_FILE), location, signature)
        except (KeyError, TypeError, ValueError, re.error, OverflowError, RecursionError) as error:  # the last two: a
            raise ListsError(f"{directory}: {error!r}") from error  # source's pattern past re's repeat or nesting limit

    @classmethod
    def load(cls, bundled_dir=BUNDLED_DIR, user_root=None, reuse=None):
        """The release's lists, or the newest update under user_root when it is at least as new and readable; from a
        copy whose files are those `reuse` was read from, as they were then, a shallow copy of `reuse` (its tables)."""
        bundled = _bundled(bundled_dir)
        if not user_root or not os.path.isdir(user_root):
            return bundled
        skipped, unread = [], False
        for name in sorted(os.listdir(user_root), reverse=True):
            folder = os.path.join(user_root, name)
            if not DATED_DIR.fullmatch(name) or not os.path.isdir(folder):
                continue
            signature = _signature(folder)  # taken before reading, so a copy written in meanwhile is read again
            try:
                same = reuse is not None and signature is not None and (reuse.location, reuse.signature) == (
                    folder, signature)
                candidate = copy.copy(reuse) if same else cls.from_dir(folder, folder, signature)
            except ListsError as error:
                skipped.append(str(error))
                unread = unread or isinstance(error, Unreadable)
                continue
            if candidate.schema == bundled.schema and candidate.built >= bundled.built:
                candidate.skipped, candidate.unread = skipped, unread
                return candidate
            break
        bundled.skipped, bundled.unread = skipped, unread
        return bundled

    # names ---------------------------------------------------------------------------------------------------------

    def match_ua(self, ua):
        """The name a User-Agent declares. A match inside a longer one gives way to it (Googlebot-Image over
        Googlebot), and a tool anyone runs (HeadlessChrome, curl) gives way to a named product."""
        if not ua:
            return None
        ua, hits = _as_kept(ua), []
        for entry, patterns in self._matchers:
            spans = [span for span in (p.find(ua) for p in patterns) if span]
            if spans:
                hits.append((max(spans, key=lambda s: s[1] - s[0]), entry))
        hits = [(span, entry) for span, entry in hits if not any(inside(span, other) for other, _ in hits)]
        specific = [hit for hit in hits if not self._kinds[hit[1]["kind"]].get("generic")]
        hits = specific or hits
        if not hits:
            return None
        if len({entry["id"] for _, entry in hits}) == 1:
            span, entry = hits[0]
            return lists_entries.describe(self._kinds, entry, ua[span[0]:span[1]])
        return lists_entries.conflict(self._kinds, [entry for _, entry in hits])

    def name(self, list_id):
        """What a list id stands for, whichever layer found it (User-Agent, signer, page rule)."""
        entry = self._names.get(list_id)
        return lists_entries.describe(self._kinds, entry) if entry else None

    def named(self, kept):
        """What name() gives for the entry a name a verdict kept stands for (lists_compat.named_ids), or None."""
        return self.name(self._named.get(kept))

    def alike(self, kept):
        """[kept, then the other names the pages call by the same name now]: the name of the entry kept stands for now
        (itself when it stands for none, lists_compat.named_ids) and each name kept for an entry of that name, two
        entries' alike when they have one name (api/agent_entries.py)."""
        now = self._now(kept)
        return [kept] + sorted(({name for name in self._named if self._now(name) == now} | {now}) - {kept})

    def _now(self, kept):
        """The name now of the entry kept stands for, else kept."""
        list_id = self._named.get(kept)
        return self._names[list_id]["name"] if list_id else kept

    def match_platform(self, platform):
        """The name a page's navigator.platform declares (botscent page.json), or None."""
        return self.name(self._platforms.get(platform or ""))

    def ua_hints(self, ua):
        """Shapes of a malformed or forged User-Agent: weak signals for the reasons, never a name."""
        ua = _as_kept(ua or "")
        return [{"id": hint["id"], "name": hint["name"]} for hint, regex in self._hints if regex.search(ua)]

    def sources(self):
        return self._sources

    # addresses -----------------------------------------------------------------------------------------------------

    def match_ip(self, value):
        """Every published agent or bot range holding the address, and whether it is a relay, a CDN or a cloud."""
        parsed = address(value)
        if parsed is None:
            return None
        found = {"range": None, "range_id": None, "range_kind": None, "operator": None, "verifies": [], "ranges": [],
                 "cloud": None, "cdn": None, "relay": None}
        for block in self._ranges:
            if not block.contains(*parsed):
                continue
            if block.kind in PUBLISHED_KINDS:
                item = {"range": block.label, "range_id": block.id, "range_kind": block.kind,
                        "operator": block.operator, "verifies": list(block.verifies)}
                if not found["ranges"]:
                    found.update(item)
                found["ranges"].append(item)
                found["verifies"] = list(dict.fromkeys(found["verifies"] + block.verifies))
            elif block.kind in NETWORK_KINDS and found[block.kind] is None:
                found[block.kind] = block.label
        return found

    def first_range(self, value):
        """(label, kind) of the first range of any kind holding the address: 0.3.3's published_range()."""
        parsed = address(value)
        return next(((b.label, b.kind) for b in self._ranges if b.contains(*parsed)), None) if parsed else None

    def raw_ranges(self):
        return self._raw_ranges

    # signers -------------------------------------------------------------------------------------------------------

    def signer_hosts(self):
        return sorted(self._signers)

    def signer(self, host):
        """A Web Bot Auth signer host (exact, as botscent compares it) with its name and bundled keys."""
        info = self._signers.get((host or "").lower())
        if not info:
            return None
        named = self.name(info["name"]) or {}
        response = self._responses.get(host.lower()) or {}
        return {"host": host.lower(), "name": info["name"], "display": named.get("name"),
                "operator": named.get("operator"), "category": named.get("category"), "kind": named.get("kind"),
                "directory": info["directory"], "keys": list(self._keys.get(host.lower(), [])),
                "keys_fetched_at": response.get("fetched_at") or self._keys_fetched_at}

    def key_directories(self):
        """{signer host: [Ed25519 JWK]}: what the Web Bot Auth check verifies against."""
        return {host: list(keys) for host, keys in self._keys.items()}

    def directory_response(self, host):
        """The signer's directory response as fetched: status, signature headers and body, or None."""
        return self._responses.get((host or "").lower())

    # age -----------------------------------------------------------------------------------------------------------

    def status(self, max_age_days=None, today=None):
        """How old the lists in use are against their age limit (sources.json "update", unless given)."""
        max_age_days = update_settings()["max_age_days"] if max_age_days is None else max_age_days
        today = today or datetime.datetime.now(datetime.timezone.utc).date()
        # a clock behind the build date (a wrong clock, a fixed demo clock) reads as the build day, never a negative age
        age = max(0, (today - datetime.date.fromisoformat(self.built)).days)
        return {"built": self.built, "age_days": age, "max_age_days": max_age_days, "stale": age > max_age_days,
                "location": self.location, "sources": self._sources, "skipped": list(self.skipped)}


@functools.cache
def update_settings():
    """sources.json "update": part of the package, so read once per process."""
    return _read_json(SOURCES_FILE)["update"]


def user_root():
    """<CAKE_HOME>/lists: where `agentcake lists update` and the monthly update put their dated copies."""
    return os.path.join(paths.home(), update_settings()["user_dir"])


_BUNDLED = {}  # folder -> (signature of its files, the Lists parsed from them)


def _bundled(directory):
    """The snapshot in a release's folder, parsed once per process: parsing is the slow part of reading the lists,
    and every CAKE_HOME (each test's, `agentcake serve`, every command) starts from the same files. Parsed again when
    they change (tools/build_lists.py rewrites them). Each caller gets its own shallow copy, so that load() can set
    `skipped` on it; the parsed tables are shared and never changed."""
    signature = _signature(directory)
    kept = _BUNDLED.get(directory)
    if signature is None or kept is None or kept[0] != signature:
        kept = (signature, Lists.from_dir(directory, "bundled"))  # a missing file raises ListsError here
        _BUNDLED[directory] = kept
    return copy.copy(kept[1])


def _signature(directory):
    """(inode, size, modification time) of each file a snapshot is parsed from, or None when one cannot be read: a copy
    renamed in its place (lists_build._swap) or a file written again changes it, another program's file beside not."""
    files = [os.path.join(directory, name) for name in SNAPSHOT_FILES] + [KINDS_FILE]
    try:
        return tuple((stat.st_ino, stat.st_size, stat.st_mtime_ns) for stat in map(os.stat, files))
    except OSError:
        return None


# the lists in use for a user_root: the folder's (inode, mtime) when read, the Lists, when they are read again if they
# are (current()), and the wait after this computer's failure and its end, if any
_InUse = namedtuple("_InUse", "state lists again_at wait retry_at")
_CURRENT = {}  # user_root -> _InUse
_READING = threading.Lock()  # one call reads the lists at a time


def current():
    """The lists in use for this CAKE_HOME, kept for the process and read again once another process (the monthly
    update, `agentcake lists update`) renamed a new copy into its folder (lists_build.write_snapshot), as geoip.py
    notices a new city database, and once more a timestamp tick (TICK_S) after the first read of each state of the
    folder, whatever its time says: a change in the tick of the state read can leave its time as it was (as git reads
    again a file whose time is not older than its index: "racy git"). They stay the same object until another copy is
    read (collect.py keeps its verifier for them): the copy in use is not read again while its files are as they were
    (Lists.load's reuse), and a read that skipped a copy keeps them in place of lists that Lists.load ranks below them,
    while their copy is there; they say what it found (skipped, unread). A copy or folder this computer could not read
    is tried again by one call once failure_wait's wait is over (the read a tick later is no try); one that fails for a
    reason of its own waits for an update. A folder's failure is logged once, and again by a new run, which uses the
    release's lists until it can list the folder."""
    root = user_root()
    try:  # taken before reading, so a copy renamed in meanwhile is read at the next call
        found = os.stat(root)
        state = found.st_ino, found.st_mtime_ns
    except OSError:  # no update yet
        state = None
    kept = _CURRENT.get(root)
    if not failure_wait.due(kept, state):
        return kept.lists
    if not _READING.acquire(blocking=kept is None or kept.state != state):
        return kept.lists  # another call is reading it again
    try:  # as the call before this one left it
        return _read(root, state, kept) if failure_wait.due(kept := _CURRENT.get(root), state) else kept.lists
    finally:
        _READING.release()


def _read(root, state, kept):
    """Read the lists for this state of the folder, keep them (_CURRENT) and give them."""
    same, now = kept is not None and kept.state == state, failure_wait.clock()
    try:
        fresh = Lists.load(BUNDLED_DIR, root, kept and kept.lists)
    except (ListsError, OSError, MemoryError) as error:  # the folder could not be listed, or the release's lists read
        fresh = kept.lists if kept else _bundled(BUNDLED_DIR)  # a run's first read: the release's lists, if they read
        said = "the lists in use stay" if kept else "the release's lists are used for now"
        mine = isinstance(error, Unreadable) or failure_wait.this_computers(error)
        was, fresh.skipped, fresh.unread = fresh.skipped, [f"{root}: {str(error) or repr(error)}"], mine
        if not (same and was == fresh.skipped):  # once a state; this computer's once while it lasts
            print(f"agentcake: {said}, for {fresh.skipped[0]}", file=sys.stderr)
    if kept and _stays(fresh, kept.lists):
        kept.lists.skipped, kept.lists.unread = fresh.skipped, fresh.unread
        fresh = kept.lists
    early = same and kept.retry_at is not None and now < kept.retry_at  # the read a tick later, before the wait's end
    wait = (kept.wait if early else failure_wait.after(kept.wait if same else None)) if fresh.unread else None
    retry_at = (kept.retry_at if early else now + wait) if fresh.unread else None
    tick_at = None if same or state is None else now + TICK_S  # once, a tick after the first read of a state
    again_at = min((at for at in (retry_at, tick_at) if at is not None), default=None)
    _CURRENT[root] = _InUse(state, fresh, again_at, wait, retry_at)
    return fresh


def _stays(fresh, in_use):
    """Whether the lists in use stay in place of those a read found: the same parse (the release's lists, _bundled; the
    copy in use, unchanged), or lists that a read which skipped a copy fell back on, which Lists.load ranks below those
    in use (by build date, ISO; a dated copy before the release's; then by folder, a date), while their copy is still
    there: once it is gone, what the read found is what a restart would use."""
    def rank(found):
        return found.built, found.location != "bundled", found.location
    return fresh._names is in_use._names or bool(fresh.skipped) and rank(fresh) < rank(in_use) and (
        in_use.location == "bundled" or os.path.isdir(in_use.location))


def reload():
    _CURRENT.clear()
