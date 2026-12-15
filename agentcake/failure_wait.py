"""How long a failure this computer had is remembered before it is tried again (data/files.json "failure_wait").

A result that later evidence could change is remembered only when nothing later can outrank it: a success, or a failure
of the data itself, kept against what decided it (the files of a database, the revision of a session), so that new data
is read again. A failure of this computer's (too many open files, no memory, no permission yet, a database busy with
another connection, a full disk) says nothing of the data and passes: it is remembered only briefly, as a DNS resolver
remembers a failed resolution (RFC 9520 section 3.2: at least 1 second, at most 5 minutes, longer while it keeps
failing). The city database (geoip.py), a dated copy of the lists (detect/lists.py), a session's likely intent
(visit_intent.py) and a judgement (judge_waits.py) wait this way.

    after(wait=None) -> seconds until the next try: first_s after a first failure (wait None), factor times the wait
                        before after another one in a row, never more than most_s
    clock()          -> seconds of time.monotonic(), which the tests move
    due(kept, state) -> whether what is kept (a tuple with .state and .again_at, or None) is to be read again: nothing
                        kept, kept for another state of the files (a new database, a new copy), or a failure of this
                        computer's whose wait is over
    this_computers(error) -> whether an error is this computer's rather than the data's: an OSError or a MemoryError,
                        but not one the data's own shape or bytes give (a file the data lacks, a folder where a file
                        should be or the other way round, a path that cannot be followed or is too long, a gzip stream
                        that is none), which stays until the data changes; on Windows, where opening a folder is a
                        PermissionError, a folder where a file should be counts as this computer's, as a file another
                        program holds open does, and is tried again after waits from first_s up to most_s; a SQLite
                        error whose result code passes with time or resources (SQLITE_PASSING), not a statement or a
                        value at fault (SQLITE_ERROR, such as malformed JSON in a stored column; SQLITE_CONSTRAINT), nor
                        a damaged database file (SQLITE_CORRUPT, SQLITE_NOTADB, or a read short of what it asked for:
                        SQLITE_IOERR_SHORT_READ, a file cut short), which no wait repairs, nor one Python's sqlite3
                        raises itself (it names no result code: a closed connection, a wrong parameter)

The settings are read once, at import: a wait is decided while this computer may not be able to open a file.
"""
import errno
import gzip
import sqlite3
import time

from agentcake.datafiles import load

SETTINGS = load("data/files.json")["failure_wait"]
THIS_COMPUTERS = (OSError, MemoryError)
THE_DATAS = (FileNotFoundError, IsADirectoryError, NotADirectoryError, gzip.BadGzipFile)
THE_PATHS_SHAPE = frozenset({errno.ELOOP, errno.ENAMETOOLONG})
# primary result codes (sqlite3.Error.sqlite_errorname, before an extended code's suffix): another connection holds the
# database, no memory, an I/O error, a full disk, a file it cannot open, a lock that broke, a statement interrupted, a
# database it may not write for now
SQLITE_PASSING = frozenset({"BUSY", "LOCKED", "NOMEM", "IOERR", "FULL", "CANTOPEN", "PROTOCOL", "INTERRUPT",
                            "READONLY"})
SQLITE_DAMAGED = frozenset({"IOERR_SHORT_READ"})  # fewer bytes than it asked for: a file cut short, as SQLite says
SQLITE = "SQLITE_"


def after(wait=None):
    return SETTINGS["first_s"] if wait is None else min(wait * SETTINGS["factor"], SETTINGS["most_s"])


def clock():
    return time.monotonic()


def due(kept, state):
    return kept is None or kept.state != state or (kept.again_at is not None and clock() >= kept.again_at)


def this_computers(error):
    if isinstance(error, sqlite3.Error):
        name = getattr(error, "sqlite_errorname", None) or ""
        code = name[len(SQLITE):] if name.startswith(SQLITE) else ""
        return code not in SQLITE_DAMAGED and code.split("_")[0] in SQLITE_PASSING
    return (isinstance(error, THIS_COMPUTERS) and not isinstance(error, THE_DATAS)
            and getattr(error, "errno", None) not in THE_PATHS_SHAPE)
