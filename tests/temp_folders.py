"""Fails a test run that leaves a temporary folder behind, or a process running, naming the test module that made it.

tests/cake_home.py starts it (watch()), and every run that discovers tests/ imports that first, through the test
packages, before any test module; a package of tests that does not import it starts it itself. From then on each folder
tempfile.mkdtemp() makes in the run's process (tempfile.TemporaryDirectory() and cake_home.scratch() make theirs with
it), and each process a test or its helper hands to started() (cake_server.py's CakeServer does), is noted with the test
module whose code asked for it: the innermost test*.py file on the stack (under the module of the test that runs, or of
the one being set up or torn down, when that is another one: a base class or a setUpModule of another test module);
else the test class that runs (a setUpClass that a module of helpers defines); else the test module being set up or
torn down (a setUpModule or a module cleanup that a module of helpers defines); else, in a thread, the module of the
test that runs. When the run ends (unittest's stopTestRun: every test's, class's and module's cleanups have run), each
process still running and each folder still there fail it, as one error a test module for each kind, which lists them
and where each was made; each is killed or deleted as it is listed, so that a failing run leaves nothing behind either,
and a line says what could not be. The run's own data folder (CAKE_HOME as the watch starts: every test's that has no
scratch one) is listed as each test module is imported, as each test ends, after each class and each module is torn
down, and as the run ends: what is new there fails the run the same way, named with the module and the step after
which it was there, and is deleted.

A test deletes what it makes (cake_home.scratch() or an addCleanup does: delete() tries again on Windows, where a file
another program holds a moment longer cannot be deleted) and stops what it started before that, so that nothing it left
running makes the folder again. A folder that tests share is made in setUpClass or setUpModule, not when the module is
imported (a module cleanup added then runs when the first module of the run ends), and deleted by addClassCleanup or
addModuleCleanup, not when the process exits.

It sees only what tempfile.mkdtemp makes in this process, the processes handed to started() and what appears in the
run's own data folder: not the folders and files other processes make elsewhere (an agentcake serve a test starts, node,
Chromium), temporary files, folders made otherwise, processes no test hands to it, anything made after the run ends, nor
a run that is killed. The run's own data folder itself (which the command makes with mktemp, or tests/cake_home.py,
unwatched, when none is given) and the folders of other runs that share the temporary folder are never seen. Imported
twice under two names, the second copy finds tempfile.mkdtemp already watched and changes nothing.
"""
import os
import shutil
import sys
import tempfile
import threading
import time
import traceback
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
WINDOWS_WAIT_S = 2.0  # how long delete() tries a folder again on Windows, as CPython's own tests do
PAUSE_S = (0.01, 0.5)  # its first pause between tries, doubled up to the second
KILL_WAIT_S = 10  # how long a process left running may take to end once killed
MADE = {}  # folder: (test module, where it was made), for every folder tempfile.mkdtemp made in this process
STARTED = {}  # process: (test module, where it was started), for the processes handed to started() and not stopped()
RUN = {"result": None, "test": None}  # the outermost run's result, and (class, id) of the test that runs now
HOME = {"folder": None, "seen": set()}  # the run's own data folder (CAKE_HOME as the watch starts), and what it holds
WROTE = {}  # name in the run's own data folder: (test module, the step after which it was new there, the last time)
FIXTURES = {"_handleModuleFixture": "currentModule", "_handleModuleTearDown": "previousModule"}  # in unittest/suite.py
KINDS = {  # kind: (the error's title, one, more than one, what a test does)
    "folder": ("temporary folders left behind", "temporary folder behind", "temporary folders behind",
               "a test deletes what it makes (cake_home.scratch() or an addCleanup does) and stops what it started "
               "before that, so that nothing makes the folder again; a folder tests share is made in setUpClass or "
               "setUpModule, not at import, and deleted by addClassCleanup or addModuleCleanup"),
    "process": ("processes left running", "process running", "processes running",
                "a test stops what it starts, with an addCleanup or addClassCleanup added once it has started it"),
    "home": ("the run's own data folder written", "entry in the run's own data folder",
             "entries in the run's own data folder", "a test that reaches the data folder gives itself a scratch one "
             "(cake_home.scratch()), so that the tests after it do not find what it left there"),
}


def module_name(path):
    """A test module's file as the report names it: from tests/ (browser/test_x.py), else by its own name."""
    path = os.path.abspath(path)
    if path.startswith(TESTS + os.sep):
        return os.path.relpath(path, TESTS).replace(os.sep, "/")
    return os.path.basename(path)


def module_file(name):
    """The file of the module of that name, else None."""
    return getattr(sys.modules.get(name), "__file__", None)


def test_class(frame):
    """The test class a method frame runs for (its first argument, self or cls, a unittest.TestCase), else None."""
    code = frame.f_code
    if not code.co_argcount:
        return None
    first = frame.f_locals.get(code.co_varnames[0])
    owner = first if isinstance(first, type) else type(first)
    return owner if issubclass(owner, unittest.TestCase) else None


def fixture(frames):
    """(module name, "set up" or "torn down") of the test module unittest sets up or tears down in frames, else None."""
    for frame in frames:
        code = frame.f_code
        if code.co_name in FIXTURES and os.path.basename(code.co_filename) == "suite.py":
            name = frame.f_locals.get(FIXTURES[code.co_name])
            if module_file(name):
                return name, "set up" if code.co_name == "_handleModuleFixture" else "torn down"
    return None


def made_by(frame):
    """(the test module, where) of the code that asked for a folder or started a process, from frame out. The run's is
    the test class that runs, the outermost method of a test class (TestCase.run's self, or the class unittest calls
    setUpClass, tearDownClass or doClassCleanups with), else the module unittest sets up or tears down. The innermost
    test*.py file and its line, under the run's module when that is another one (a base class or a setUpModule of
    another test module, as test_updates.py's ScratchHome is to test_updates_record.py's classes: with ", for" the
    class, or ", as" the module is set up or torn down); else the innermost method of a test class (a setUpClass or
    setUp a helper module defines), with the run's class's module and the method's line; else the module unittest sets
    up or tears down (a setUpModule or a module cleanup a helper module defines), with the line that asked; else, in a
    thread a test started, the test that runs."""
    frames = []
    while frame is not None:
        frames.append(frame)
        frame = frame.f_back
    owner = next(filter(None, map(test_class, reversed(frames))), None)
    if owner is not None and not module_file(owner.__module__):
        owner = None
    fixed = fixture(frames) if owner is None else None
    run = module_name(module_file(owner.__module__ if owner is not None else fixed[0])) if owner or fixed else None
    for frame in frames:
        name = os.path.basename(frame.f_code.co_filename)
        if name.startswith("test") and name.endswith(".py"):
            module = module_name(frame.f_code.co_filename)
            where = f"{module}:{frame.f_lineno}"
            if run is None or run == module:
                return module, where
            return run, f"{where}, for {owner.__qualname__}" if owner else f"{where}, as {' is '.join(fixed)}"
    method = next((frame for frame in frames if test_class(frame) is not None), None)
    if owner is not None and method is not None:
        return run, f"{module_name(method.f_code.co_filename)}:{method.f_lineno}, for {owner.__qualname__}"
    asked = next((frame for frame in frames if frame.f_code.co_filename != tempfile.__file__), None)
    if fixed is not None and asked is not None:
        return run, f"{module_name(asked.f_code.co_filename)}:{asked.f_lineno}, as {' is '.join(fixed)}"
    if threading.current_thread() is not threading.main_thread() and RUN["test"] is not None:
        owner, test = RUN["test"]
        if module_file(owner.__module__):
            return module_name(module_file(owner.__module__)), f"a thread, during {test}"
    return "no test module", "outside any test"


def watched_mkdtemp(real):
    def mkdtemp(suffix=None, prefix=None, dir=None):
        folder = real(suffix, prefix, dir)
        MADE[os.path.abspath(folder)] = made_by(sys._getframe(1))
        return folder
    mkdtemp.real = real
    mkdtemp.__doc__ = real.__doc__
    return mkdtemp


def started(process):
    """Notes a process (a subprocess.Popen) that a test or its helper started and stops before the run ends; returns
    it. One still running when the run ends fails it."""
    STARTED[process] = made_by(sys._getframe(1))
    return process


def stopped(process):
    """Forgets a process that was stopped (it may end before the run does without being noted so)."""
    STARTED.pop(process, None)


def wait_for(system):
    """How long delete() tries a folder again on a system of that os.name."""
    return WINDOWS_WAIT_S if system == "nt" else 0


def delete(folder, wait_s=None):
    """Deletes folder as far as it can: None once it is gone (or was not there), else the error that kept a part of it.
    Tries again for up to wait_s (default: wait_for(os.name), only on Windows, where a file that another program holds
    a moment longer, a process that has just ended or an antivirus scan, cannot be deleted)."""
    deadline = time.monotonic() + (wait_for(os.name) if wait_s is None else wait_s)
    pause = PAUSE_S[0]
    while True:
        errors = []
        try:
            if sys.version_info >= (3, 12):
                shutil.rmtree(folder, onexc=lambda function, path, error: errors.append(error))
            else:  # onexc is new in 3.12, where onerror is deprecated
                shutil.rmtree(folder, onerror=lambda function, path, info: errors.append(info[1]))
        except OSError as error:
            errors.append(error)
        if not os.path.lexists(folder):
            return None
        if time.monotonic() + pause > deadline:
            return errors[0] if errors else FileExistsError(f"{folder} was made again as it was deleted")
        time.sleep(pause)
        pause = min(2 * pause, PAUSE_S[1])


def kill(process):
    """Kills a process left running, waits for it and closes its pipes: what came of it, for the report."""
    try:
        process.kill()
        process.wait(timeout=KILL_WAIT_S)
    except Exception as error:  # noqa: BLE001 (the report says it)
        return f"not killed, {error}"
    for pipe in (process.stdin, process.stdout, process.stderr):
        if pipe is not None:
            pipe.close()
    return "killed now"


def home_entries():
    """The names in the run's own data folder now (none when it is not there)."""
    try:
        return set(os.listdir(HOME["folder"]))
    except (OSError, TypeError):
        return set()


def note_home(module, step):
    """What is new in the run's own data folder, noted as written by a test module (the name of a module of the run)
    in a step of the run (the test that ended, its class's or its own teardown, its import)."""
    if not HOME["folder"]:
        return
    now = home_entries()
    path = module_file(module)
    for name in now - HOME["seen"]:
        WROTE[name] = (module_name(path) if path else "no test module", step)
    HOME["seen"] = now


def remove(path):
    """Deletes an entry of the run's own data folder: None once it is gone, else the error that kept it."""
    if os.path.isdir(path) and not os.path.islink(path):
        return delete(path)
    try:
        os.remove(path)
    except OSError as error:
        return error
    return None


def leftovers():
    """{test module: [(folder, where it was made)]} of the noted folders that are still there, each once: a folder in
    another one that is left is deleted with it."""
    left = sorted(folder for folder in list(MADE) if os.path.lexists(folder))
    found = {}
    for folder in left:
        if not any(folder.startswith(outer + os.sep) for outer in left):
            module, where = MADE[folder]
            found.setdefault(module, []).append((folder, where))
    return found


class Check(unittest.TestCase):
    """What the check found, as one of the run's errors."""

    def __init__(self, title):
        super().__init__()
        self.title = title

    def __str__(self):
        return self.title

    def id(self):
        return self.title

    def shortDescription(self):
        return None


def add(result, kind, module, lines):
    """One error of result for a test module's processes (kind "process"), folders (kind "folder") or entries in the
    run's own data folder (kind "home")."""
    title, one, more, advice = KINDS[kind]
    text = f"{module} left {len(lines)} {one if len(lines) == 1 else more}: {advice}.\n" + "\n".join(lines) + "\n"
    result.errors.append((Check(f"{title} ({module})"), text))


def report(result):
    """Each test module's processes still running, then its folders still there, then what it put in the run's own data
    folder, as errors of result (the run fails): each killed or deleted as it is listed."""
    running = {}
    for process, (module, where) in list(STARTED.items()):
        if process.poll() is None:
            args = process.args if isinstance(process.args, (list, tuple)) else str(process.args).split()
            shown = " ".join(os.path.basename(str(part)) for part in args[-3:])
            line = f"  process {process.pid}, {shown} (started at {where}): {kill(process)}"
            running.setdefault(module, []).append(line)
    for module, lines in sorted(running.items()):
        add(result, "process", module, lines)
    for module, folders in sorted(leftovers().items()):
        lines = []
        for folder, where in folders:
            kept = delete(folder)
            state = "deleted now" if kept is None else f"not deleted, {kept}"
            lines.append(f"  {folder} (made at {where}): {state}")
        add(result, "folder", module, lines)
    written = {}
    for name, (module, step) in sorted(WROTE.items()):
        if os.path.lexists(os.path.join(HOME["folder"], name)):
            kept = remove(os.path.join(HOME["folder"], name))
            state = "deleted now" if kept is None else f"not deleted, {kept}"
            written.setdefault(module, []).append(f"  {name} (there after {step}): {state}")
    for module, lines in sorted(written.items()):
        add(result, "home", module, lines)


def watch():
    """Note the folders tempfile.mkdtemp makes from now on, and what each step of the run writes into the run's own data
    folder: as unittest's loader is given each test module (once it is imported), as each test ends, and after each
    class's and module's teardown (unittest's suite.py; these run for the run's last class and module too, once its
    last test has ended). When the outermost test run ends, note it once more, then check the folders, the processes
    handed to started() and the data folder's entries."""
    if getattr(tempfile.mkdtemp, "real", None):
        return  # this module imported before under another name: its copy watches
    tempfile.mkdtemp = watched_mkdtemp(tempfile.mkdtemp)
    HOME["folder"] = os.environ.get("CAKE_HOME") or None
    HOME["seen"] = home_entries()
    start_run, stop_run, start_test, stop_test = (unittest.TestResult.startTestRun, unittest.TestResult.stopTestRun,
                                                  unittest.TestResult.startTest, unittest.TestResult.stopTest)
    load = unittest.TestLoader.loadTestsFromModule
    class_down, module_down = unittest.TestSuite._tearDownPreviousClass, unittest.TestSuite._handleModuleTearDown

    def loadTestsFromModule(loader, module, *args, **kwargs):
        if RUN["result"] is None:
            note_home(module.__name__, f"{module.__name__} was imported")
        return load(loader, module, *args, **kwargs)

    def _tearDownPreviousClass(suite, test, result):
        previous = getattr(result, "_previousTestClass", None)
        class_down(suite, test, result)
        if result is RUN["result"] and previous is not None and previous is not getattr(test, "__class__", None):
            note_home(previous.__module__, f"{previous.__qualname__} was torn down")

    def _handleModuleTearDown(suite, result):
        previous = suite._get_previous_module(result)  # noqa: SLF001 (suite.py's own)
        module_down(suite, result)
        if result is RUN["result"] and previous is not None:
            note_home(previous, f"{previous} was torn down")

    def startTestRun(result):
        if RUN["result"] is None:
            RUN["result"] = result
        start_run(result)

    def stopTestRun(result):
        try:
            if result is RUN["result"]:
                if RUN["test"] is not None:
                    note_home(RUN["test"][0].__module__, "the run's last test")
                report(result)
        except Exception:  # noqa: BLE001 (the check's own failure fails the run too, which still ends as it ends)
            result.errors.append((Check("the check of temporary folders"), traceback.format_exc()))
        finally:
            stop_run(result)

    def startTest(result, test):
        RUN["test"] = (type(test), test.id())  # not the test itself, which unittest lets go once it has run
        start_test(result, test)

    def stopTest(result, test):
        stop_test(result, test)
        if result is RUN["result"]:
            note_home(type(test).__module__, test.id())

    unittest.TestResult.startTestRun, unittest.TestResult.stopTestRun = startTestRun, stopTestRun
    unittest.TestResult.startTest, unittest.TestResult.stopTest = startTest, stopTest
    unittest.TestLoader.loadTestsFromModule = loadTestsFromModule
    unittest.TestSuite._tearDownPreviousClass = _tearDownPreviousClass  # noqa: SLF001
    unittest.TestSuite._handleModuleTearDown = _handleModuleTearDown  # noqa: SLF001
