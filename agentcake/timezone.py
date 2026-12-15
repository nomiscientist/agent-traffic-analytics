"""AgentCake's timezone: the one its pages and its command line write days and times in, as PostHog's project time
zone (Team.timezone) is for PostHog's.

The setting `timezone` (defaults.json) names an IANA zone the timezone database knows (zoneinfo); empty, the default,
AgentCake follows this computer: its days and times are the C library's own (time.localtime: $TZ, else
/etc/localtime), and so is what the pages call them, so that what they count and what they say come from one place.
The database is this computer's; a computer without one (Windows ships none: zoneinfo's search path is empty there)
reads the copy AgentCake brings in data/zoneinfo/ (IANA's zones compiled as the tzdata package has them,
tools/build_zoneinfo.py), which zoneinfo is then pointed at, as Python's documentation suggests tzdata for such a
computer. UTC needs no database: it is datetime's own.

    known(name)            whether the timezone database knows an IANA name, or it is UTC: what `timezone` may be set
                           to. Not localtime, which Debian's and Ubuntu's database holds (a link to /etc/localtime) and
                           zoneinfo lists, though it leaves out posixrules, the other such file: it names no zone.
                           The names are listed once a process, which opens every file of the database; a call
                           while they are being listed waits for that listing rather than listing them again
    warm()                 list them now: serve does when it starts (warm.py), so that the first page finds them
    chosen(c)              the zone the settings c name (a ZoneInfo, or datetime.timezone.utc for UTC); None to follow
                           this computer (also when the name set by hand names no zone)
    machine_name(ms)       this computer's IANA name: $TZ, the zone /etc/localtime links to, /etc/timezone; None when
                           none names one (a $TZ rule as JST-9, a copied /etc/localtime): never a guess. A name only
                           when this computer's clock keeps that zone: the C library's offset and abbreviation are the
                           zone's half a year before ms, at ms and half a year after, as tzlocal checks a name it finds
                           against the clock's offset. A zone the C library cannot read (one only zoneinfo finds: in
                           AgentCake's copy, the tzdata package, a folder of PYTHONTZPATH) leaves the clock on UTC, and
                           Debian's /etc/timezone keeps naming an image's zone when Docker mounts the host's
                           /etc/localtime over it. None on Windows, whose C runtime takes its zone from Windows'
                           settings or a rule in $TZ
    short(zone, ms)        what the pages call zone (None: this computer's) at ms: its abbreviation ("PST", "PDT",
                           "JST", "UTC"), or, when it has none, its offset ("UTC+05:45"): the timezone database writes
                           some zones' as numbers ("+0545"), and Windows' C library calls this computer's zone by its
                           long name in Windows' language ("Pacific Standard Time")
    listed(ms)             [{"name", "label"}] the settings page lists: UTC, then IANA's zone.tab zones
                           (data/timezones.json) the timezone database knows, each with its offset at ms, as PostHog's
                           time zone setting labels them (frontend/src/lib/utils/timezones.ts timeZoneLabel, MIT):
                           "America / Los Angeles (UTC-08:00)"
"""
import datetime
import functools
import os
import threading
import time
import zoneinfo

from agentcake import paths
from agentcake.datafiles import load
from agentcake.units import MS_PER_S, S_PER_DAY, S_PER_HOUR, S_PER_MIN

UTC = "UTC"  # protocol: the timezone database's name of UTC, listed first as PostHog's TimezoneSelect lists it
BUNDLED = os.path.join(paths.PACKAGE_DIR, "data", "zoneinfo")  # the database AgentCake brings
LOCALTIME = "/etc/localtime"  # protocol: where the C library reads this computer's zone when $TZ is unset
TIMEZONE_FILE = "/etc/timezone"  # protocol: Debian's file that names it
TZ_FILE_MARK = ":"  # protocol: $TZ=:<name> names a zone file, as $TZ=<name> does
LOCAL_LINK = "localtime"  # protocol: Debian's zoneinfo/localtime, a link to /etc/localtime, not a zone's name
HALF_YEAR_S = S_PER_DAY * 183  # protocol: half a year: zones that agree less than half the year differ at ms or there


def _words():
    return load("data/api.en.json")["when"]


_LISTING = threading.Lock()  # one call lists the zones, another waits for its result: functools.cache would list again


def _names():
    with _LISTING:
        return _listed()


@functools.cache
def _listed():
    """The zones zoneinfo knows: this computer's database's, or, when it has none, the copy's, which zoneinfo reads from
    here on (a folder: not when the package is imported from inside agentcake.pyz). Not LOCAL_LINK: a copied
    /etc/localtime's path ends in it, and a computer named by it would keep whichever zone it keeps."""
    names = zoneinfo.available_timezones() - {LOCAL_LINK}
    if not names and os.path.isdir(BUNDLED):
        zoneinfo.reset_tzpath([BUNDLED])
        names = zoneinfo.available_timezones() - {LOCAL_LINK}
    return frozenset(names)


def warm():
    """List the zones now (_names, once a process), as serve does when it starts (warm.py): listing them opens every
    file of the database, which a page that comes meanwhile waits for rather than doing again."""
    _names()


def known(name):
    return name == UTC or (isinstance(name, str) and name in _names())


def chosen(c):
    name = c.get("timezone") or ""
    return _zone(name) if known(name) else None


def _zone(name):
    """The zone of a name known() knows."""
    return datetime.timezone.utc if name == UTC else zoneinfo.ZoneInfo(name)


def machine_name(ms):
    name = _proposed()
    return name if name and _kept(name, ms) else None


def _proposed():
    """The zone $TZ names, else the one /etc/localtime links to, else Debian's /etc/timezone's (the C library reads
    $TZ, else /etc/localtime, and $TZ=:/etc/localtime is the same file); none on Windows, whose C runtime reads no
    IANA name."""
    if os.name == "nt":
        return None
    if "TZ" in os.environ:
        tz = os.environ["TZ"].removeprefix(TZ_FILE_MARK)
        if not (os.path.isabs(tz) and os.path.realpath(tz) == os.path.realpath(LOCALTIME)):
            return _named(tz or UTC)  # an empty $TZ is UTC to the C library
    linked = _named(os.path.realpath(LOCALTIME))
    if linked:
        return linked
    try:
        with open(TIMEZONE_FILE, encoding="utf-8") as f:
            return _named(f.read().strip())
    except OSError:
        return None


def _named(text):
    """The zone text names: text itself, else the longest end of the path text is that names a zone, an absolute
    path's links followed, as tzlocal reads the zone /etc/localtime links to ($TZ=:/etc/localtime names that zone too,
    and so does a link into a timezone database whose folder is a link to its release's, or into its posix/ copy); else
    None, as for a path with a NUL in it, which names no file."""
    if "\0" in text:
        return None
    parts = (os.path.realpath(text) if os.path.isabs(text) else text).split("/")
    return next(("/".join(parts[i:]) for i in range(len(parts)) if known("/".join(parts[i:]))), None)


def _kept(name, ms):
    """Whether this computer's clock keeps the zone name: the C library (time.localtime) gives its offset and
    abbreviation half a year before ms, at ms and half a year after. A name the C library cannot read (a zone only
    zoneinfo finds, a path it looks for in its own folder, a link to no file) leaves the clock on UTC, and a name left
    in /etc/timezone is another zone's: neither names this computer's clock. Nor does a zone whose file has gone since
    zoneinfo read the folder (_names), as a system's update can remove one."""
    try:
        zone = _zone(name)
    except zoneinfo.ZoneInfoNotFoundError:
        return False
    for s in (ms / MS_PER_S - HALF_YEAR_S, ms / MS_PER_S, ms / MS_PER_S + HALF_YEAR_S):
        clock, moment = time.localtime(s), datetime.datetime.fromtimestamp(s, zone)
        if (clock.tm_gmtoff, clock.tm_zone) != (int(moment.utcoffset().total_seconds()), moment.tzname()):
            return False
    return True


def short(zone, ms):
    if zone is None:
        clock = time.localtime(ms / MS_PER_S)
        name, offset_s = clock.tm_zone, clock.tm_gmtoff
    else:
        moment = datetime.datetime.fromtimestamp(ms / MS_PER_S, zone)
        name, offset_s = moment.tzname(), int(moment.utcoffset().total_seconds())
    return name if name and name.isascii() and name.isalpha() else offset(offset_s)


def offset(seconds):
    """"UTC+05:45": an offset from UTC in hours and minutes, as the pages write it."""
    hours, minutes = divmod(abs(seconds) // S_PER_MIN, S_PER_HOUR // S_PER_MIN)
    return _words()["offset"].format(sign="-" if seconds < 0 else "+", hours=hours, minutes=minutes)


def listed(ms):
    zones = sorted(name for name in load("data/timezones.json")["zones"] if known(name) and name != UTC)
    moment = datetime.datetime.fromtimestamp(ms / MS_PER_S, datetime.timezone.utc)
    template = _words()["zone_label"]
    return [{"name": name, "label": template.format(name=name.replace("/", " / ").replace("_", " "),
                                                    offset=offset(_offset_s(moment, name)))}
            for name in [UTC, *zones]]


def _offset_s(moment, name):
    """The offset from UTC of the zone name at moment (an aware datetime), in seconds."""
    return int(moment.astimezone(_zone(name)).utcoffset().total_seconds())
