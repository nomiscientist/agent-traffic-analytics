"""Keeps the tests out of the person's own AgentCake data folder, ~/.cake.

The tests run with CAKE_HOME set to a scratch folder (COMMAND). Importing this module guards the rest of the process:

- from then on paths.home() raises OwnFolder when it would give ~/.cake: a test that empties the environment, or sets
  CAKE_HOME to ~/.cake, fails where AgentCake asks for its data folder, before anything there is read;
- when the temporary folder (TMPDIR, TEMP or TMP) is in ~/.cake, where every test would make its folders, the process
  stops at once (STOPPED), before anything is made;
- when CAKE_HOME was not set, or names ~/.cake or a folder in it, a new scratch folder takes its place before any test
  runs, and the run fails, with COMMAND in its message (STARTED_WITH keeps what CAKE_HOME was): the test packages
  call require() when they are imported, and test_cake_home.py fails too.

Only the strings are compared, in any case (~/.CAKE is ~/.cake on a volume that ignores case), Windows' long-path
prefix and a leading double slash read as the plain path: nothing in ~/.cake is looked at, not even whether it exists.
Symbolic links are not followed, so one elsewhere that leads into ~/.cake is not seen. Test discovery imports the
packages before any test module (they sort before test_*.py), and imports them whichever modules it then loads:
tests/browser starts the guard in every run that discovers tests/, a run of one module too, and the development
repository's own package of tests in a run of its own folder with -t . (started inside a folder, discovery imports no
package of it). A test module that reaches the data folder (the settings, the lists, the database) gives itself a
scratch folder with scratch(), so that it is guarded when it is run some other way too. A test sets CAKE_HOME only
through scratch() or home_at(), which put it back when the test, class or module ends (test_cake_home reads the tests).

OwnFolder is a BaseException, as KeyboardInterrupt is, so that no `except Exception` in AgentCake hides it. Imported
twice under two names, the second copy keeps the first one's real paths.home and STARTED_WITH.
"""
import atexit
import gc
import os
import shutil
import sys
import tempfile
import weakref

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
from agentcake import paths  # noqa: E402

COMMAND = ('CAKE_HOME="$(mktemp -d)" python3 -I -X warn_default_encoding -W default -W error::EncodingWarning '
           "-m unittest discover -s tests -v")
VARIABLE = "CAKE_HOME"
TEMPORARY = ("TMPDIR", "TEMP", "TMP")  # where tempfile makes its folders
STOPPED = 2  # the exit status of a run whose temporary folder is in ~/.cake
LONG_PATH = "\\\\?\\"  # Windows' prefix of a long path, which names the same folder as the path after it


def plain(folder):
    """The absolute path folder as it is compared: in one case, without Windows' long-path prefix, and with one leading
    slash for two (POSIX keeps a leading //, which macOS and Linux read as /)."""
    folder = os.path.normcase(folder).lower()
    if folder.startswith(LONG_PATH):
        folder = folder[len(LONG_PATH):]
    if folder.startswith("//"):
        folder = "/" + folder.lstrip("/")
    return folder


OWN = plain(os.path.abspath(os.path.expanduser("~/.cake")))  # the person's own folder, a string


class OwnFolder(BaseException):
    """A test reached the person's own data folder, ~/.cake."""


class NoScratchHome(Exception):
    """The run started without a scratch CAKE_HOME: test discovery reports a package that raises it as an error."""


def own(value):
    """Whether CAKE_HOME set to value (None or "" when it is not set) gives ~/.cake or a folder in it: strings only."""
    return inside_own(os.path.abspath(os.path.expanduser(value or "~/.cake")))


def inside_own(folder):
    """Whether the absolute path folder is ~/.cake or a folder in it, by the names alone."""
    folder = plain(folder)
    return folder == OWN or folder.startswith(OWN + os.sep)


def require():
    """Fail the run when it started without a scratch CAKE_HOME (a package calls it when imported); the scratch folder
    put in its place keeps the rest of the run away from ~/.cake."""
    if own(STARTED_WITH):
        raise NoScratchHome(f"CAKE_HOME is not set, or names ~/.cake: set it to a new empty folder, as in {COMMAND}")


def scratch(add_cleanup, prefix="cake-test-"):
    """A new scratch folder as CAKE_HOME until add_cleanup's cleanups run (unittest.addModuleCleanup in setUpModule,
    cls.addClassCleanup in setUpClass, self.addCleanup in a test), then deleted (temp_folders.delete(), which tries
    again on Windows); returns the folder."""
    folder = tempfile.mkdtemp(prefix=prefix)
    add_cleanup(temp_folders.delete, folder)
    add_cleanup(let_go, folder)  # cleanups run last added first: before the folder is deleted
    return home_at(add_cleanup, folder)


def let_go(folder):
    """This process lets go of the files AgentCake keeps open in folder, so that the folder can be deleted: geoip keeps
    each city database it opened mapped (mmap), and Windows deletes no mapped file (WinError 32). For a cleanup that
    runs before the folder is deleted (scratch() adds one); geoip is asked only when it has been imported. A database
    that something still holds after that is in a reference cycle (the error of an update that failed keeps the frame
    that opened it): a collection ends it, which runs only then."""
    geoip = sys.modules.get("agentcake.geoip")
    if geoip is None:
        return
    inside = os.path.normcase(os.path.abspath(folder))
    held = []
    for opened in geoip._OPENED.copy():  # noqa: SLF001 (its cache of open databases)
        place = os.path.normcase(os.path.abspath(opened))
        if place == inside or place.startswith(inside + os.sep):
            found = geoip._OPENED.pop(opened, None)  # noqa: SLF001
            if found is not None and isinstance(found.found, geoip.Database):
                held.append(weakref.ref(found.found))
            found = None
    if any(database() is not None for database in held):
        gc.collect()


def home_at(add_cleanup, folder):
    """folder as CAKE_HOME until add_cleanup's cleanups run, for a test that keeps its data folder in a folder of its
    own (which it deletes); returns the folder. The cleanups put back the environment as it was (put_back())."""
    before = dict(os.environ)
    os.environ[VARIABLE] = folder
    add_cleanup(put_back, before)
    return folder


def put_back(before):
    """os.environ as it was (before), changing only the variables that differ. mock.patch.dict's stop empties it and
    then fills it again, and a thread a test left running (a server of its class) may read it meanwhile: here no
    variable that was there is ever missing."""
    for key in [key for key in os.environ if key not in before]:
        del os.environ[key]
    for key, value in before.items():
        if os.environ.get(key) != value:
            os.environ[key] = value


def guarded_home():
    """paths.home() while the tests run: the folder it gives is the one checked."""
    home = REAL_HOME()
    if inside_own(home):
        raise OwnFolder("a test reached the person's own AgentCake data folder, ~/.cake: give it a scratch CAKE_HOME "
                        "first (cake_home.scratch() in the test, setUpClass or setUpModule)")
    return home


REAL_HOME = getattr(paths.home, "real", paths.home)  # the same, should this file be imported twice
STARTED_WITH = getattr(paths.home, "started_with", os.environ.get(VARIABLE))
guarded_home.real, guarded_home.started_with = REAL_HOME, STARTED_WITH
paths.home = guarded_home  # first: whatever happens next, the data folder AgentCake asks for is checked
if any(own(os.environ[name]) for name in TEMPORARY if os.environ.get(name)):
    sys.stderr.write(f"The temporary folder (TMPDIR, TEMP or TMP) is in ~/.cake, where every test would make its "
                     f"folders: nothing ran. Set it elsewhere, then: {COMMAND}\n")
    sys.stderr.flush()
    os._exit(STOPPED)
if own(os.environ.get(VARIABLE)):
    # the run's own data folder, which no test makes: made with the mkdtemp that tests/temp_folders.py does not watch
    unwatched = getattr(tempfile.mkdtemp, "__dict__", {}).get("real", tempfile.mkdtemp)
    os.environ[VARIABLE] = unwatched(prefix="cake-tests-")
    atexit.register(shutil.rmtree, os.environ[VARIABLE], True)
if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import shown_warnings  # noqa: E402
import temp_folders  # noqa: E402

temp_folders.watch()  # from here on, a run that leaves a temporary folder behind fails (tests/temp_folders.py)
shown_warnings.watch()  # and so does a run that shows a warning (tests/shown_warnings.py)
