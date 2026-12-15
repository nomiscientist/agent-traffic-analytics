"""Fails a test run that shows a warning, raises an exception where nothing can catch it or ends a thread with an
exception that nothing catches, naming each and the test module that was running.

tests/cake_home.py starts it (watch()) after tests/temp_folders.py's watch, and a package of tests that does not import
it starts it itself: every run of the tests is checked, a run of one package or one module too. From then on each
warning Python shows (warnings.showwarning: the tests run with -W default, which shows every warning once a place, as
unittest does when no -W is given), each unraisable exception (sys.unraisablehook: one raised in a __del__ method, a
weakref callback or a garbage collection, as a ResourceWarning that a filter makes an error is) and each exception that
ends a thread (threading.excepthook: Python prints it, and the test that started the thread still passes; SystemExit
ends a thread quietly, as Python lets it) is noted, then shown as Python shows it (a warning with its source: the hint
to enable tracemalloc, or where the object was made), with the test that was running: the outermost run's test, else the
test module whose code is on the stack (as temp_folders.made_by() finds it: the module's import, a setUpClass, a
setUpModule). When the run ends (unittest's stopTestRun, after temp_folders' check), a garbage collection finalizes what
only a collection finds (an object that a reference cycle keeps, whose warning would otherwise come as the process
exits, after the run's result); then each distinct one (its category, its message and the place it names) fails the run
as one error, which says how many times it was shown or raised (-W default shows a warning once a place until the
filters change) and while which tests.

Nothing is made an error where it is raised: the code under test runs as it does without the check. A warning that a
test causes on purpose and checks (assertWarns, warnings.catch_warnings(record=True)) or silences (simplefilter
"ignore" in a catch_warnings block) is never shown, so it is not noted, nor is an unraisable exception that a test
catches with a sys.unraisablehook of its own, or the exception of a thread that it catches with a threading.excepthook
of its own. Such a block takes every warning while it lasts, so a test keeps it to the
one call that warns: assertWarns(X) drops the warnings of other classes in its block, and a warning another thread
shows meanwhile (a server a test started) goes into that block's record too.

It sees only this process: not the warnings of the processes a test starts (an agentcake serve, node, Chromium), not
those shown before it starts (as tests/cake_home.py imports AgentCake's paths) or after the run ends (as the process
exits), nor a warning a filter hides, nor a traceback that code which catches an exception prints itself
(traceback.print_exc, a server's handle_error, logging): a release reads the run's log for those, and a test that
expects none captures it itself. Imported twice under two names, the second copy finds the check started and changes
nothing.
"""
import gc
import os
import sys
import threading
import traceback
import unittest
import warnings

import temp_folders

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # a place in the repository is shown from it
NOTED = {}  # (kind, category, message, place): [(test module, the test or the line that ran), ...] in the order shown
SAID = {}  # the same key of an unraisable exception or a thread's: what Python said of it first (what raised it, where)
FAILED = []  # the check's own failures as it noted something: each fails the run too
RUN = {"result": None, "test": None, "ending": False}  # the outermost run's result, its test now, its last collection
END = ("the run's end", "a garbage collection after the last test")  # what ran then, and where
LISTED = 10  # the most tests an error lists, before it says how many more
MARK = "_cake_checks_warnings"  # on unittest.TestResult once the check is started: whichever wrapper is outermost
KINDS = {  # kind: (the error's title, the verb, what a test does)
    "warning": ("{category} shown ({module})", "shown",
                "A run of the tests shows no warning: fix what it warns about (close what is opened, use the newer "
                "form); a test that causes a warning on purpose checks it with assertWarns or "
                "warnings.catch_warnings(record=True), around the one call that warns"),
    "unraisable": ("unraisable {category} ({module})", "raised",
                   "A run of the tests raises no exception where nothing can catch it (a __del__ method, a weakref "
                   "callback, a garbage collection): fix what raised it, and close what is opened before it is let go"),
    "thread": ("{category} in a thread ({module})", "raised",
               "A run of the tests ends no thread with an exception that nothing catches (Python prints it, and "
               "the test that started the thread passes): fix what raised it; a test that makes a thread fail on "
               "purpose catches its exception with a threading.excepthook of its own"),
}


def place(filename, lineno):
    """A file and line as the report names it: from the repository when the file is in it, else as Python gave it.
    What the collection as the run ends finalizes names that collection (an object's own finalizer, written in C, names
    the line that runs Python code then: collect()'s)."""
    if not filename:
        return "an unknown place"
    if RUN["ending"] and os.path.abspath(filename) == os.path.abspath(__file__):
        return END[1]
    path = os.path.abspath(filename)
    if path.startswith(ROOT + os.sep):
        path = os.path.relpath(path, ROOT).replace(os.sep, "/")
    return f"{path}:{lineno}"


def innermost(trace):
    """The last entry of a traceback, where its exception was raised; None for no traceback."""
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    return trace


def last_frame(trace):
    """(file, line) where an exception was raised, from its traceback, else (None, None)."""
    trace = innermost(trace)
    if trace is None:
        return None, None
    return trace.tb_frame.f_code.co_filename, trace.tb_lineno


def text(value, show=str):
    """show(value) (str or repr), or what value is when that fails: a report names every object."""
    try:
        return show(value)
    except Exception:  # noqa: BLE001 (an object whose str() or repr() fails is still named)
        return f"<{type(value).__name__}, whose {show.__name__}() failed>"


def said(unraisable):
    """The line Python writes first of an unraisable exception: in what it was raised."""
    heading = unraisable.err_msg or "Exception ignored in"
    return heading if unraisable.object is None else f"{heading}: {text(unraisable.object, repr)}"


def test_module(test):
    """A test's module as the report names it (browser/test_x.py), else its module's name."""
    path = temp_folders.module_file(type(test).__module__)
    return temp_folders.module_name(path) if path else type(test).__module__


def running(frame):
    """(test module, what ran) as something is shown: the collection as the run ends, else the outermost run's test,
    else the test module whose code is on the stack from frame out (temp_folders.made_by(): its import, a setUpClass, a
    setUpModule; a thread's, the test that runs)."""
    if RUN["ending"]:
        return END
    return RUN["test"] or temp_folders.made_by(frame)


def key_of(kind, category, message, where):
    """What makes a warning, an unraisable exception or a thread's distinct: its kind, category, message and place."""
    return kind, getattr(category, "__name__", str(category)), message, where


def note(kind, category, message, where, frame):
    """Notes something shown (kind "warning"), raised where nothing can catch it ("unraisable") or that ended a thread
    ("thread"), with what ran: first
    found, so that an attribution that fails notes nothing. Another thread may find the entry made and still empty."""
    ran = running(frame)
    NOTED.setdefault(key_of(kind, category, message, where), []).append(ran)


def lines(kind, category, message, where, seen):
    """The text of one error: what came, where, how many times and while which tests (each once, in the order seen)."""
    _, verb, advice = KINDS[kind]
    by_module = {}
    for module, ran in seen:
        if ran not in by_module.setdefault(module, []):
            by_module[module].append(ran)
    listed, room = [], LISTED
    for module, ran in by_module.items():
        if room > 0:
            listed.append(f"{module} ({', '.join(ran[:room])})")
        room -= len(ran)
    times = f"{len(seen)} time{'' if len(seen) == 1 else 's'}"
    tail = f", and {-room} more" if room < 0 else ""
    said = SAID.get((kind, category, message, where))
    said_line = [f"  {said}"] if said else []
    return [f"{advice}.", f"  {category}: {message}", f"  at {where}", *said_line,
            f"  {verb} {times}: {'; '.join(listed)}{tail}"]


def report(result):
    """Each distinct warning, unraisable exception and thread's exception noted, as an error of result (the run fails),
    each on its own (an
    entry another thread has only begun, still empty, is left out); then the check's own failures as it noted them."""
    for (kind, category, message, where), seen in list(NOTED.items()):
        seen = list(seen)
        if not seen:
            continue
        try:
            title = KINDS[kind][0].format(category=category, module=seen[0][0])
            body = "\n".join(lines(kind, category, message, where, seen)) + "\n"
        except Exception:  # noqa: BLE001 (this entry's failure is the run's error; the others are still reported)
            title, body = f"the check of warnings, as it reported {category}", traceback.format_exc()
        result.errors.append((temp_folders.Check(title), body))
    for failure in FAILED:
        result.errors.append((temp_folders.Check("the check of warnings, as it noted one"), failure))


def collect():
    """A garbage collection, whose warnings are the run's end's: an object only a collection finds (one a reference
    cycle keeps) is finalized before the report, not as the process exits."""
    RUN["ending"] = True
    try:
        gc.collect()
    finally:
        RUN["ending"] = False


def check(result):
    """The collection, then the report; the check's own failure fails the run too, which still ends as it ends."""
    try:
        collect()
        report(result)
    except Exception:  # noqa: BLE001 (it is the run's error)
        result.errors.append((temp_folders.Check("the check of warnings"), traceback.format_exc()))


def shown_message(frame, message):
    """The warnings.WarningMessage that warnings._showwarnmsg() is showing, when it is the caller in frame (as it is for
    every warning Python shows): with its source, which showwarning() is not given. Else None."""
    if frame is None or frame.f_code.co_name != "_showwarnmsg":
        return None
    shown = frame.f_locals.get("msg")
    return shown if getattr(shown, "message", None) is message else None


def watch():
    """Note each warning shown, each unraisable exception and each exception that ends a thread from now on, with the
    test that runs (the outermost run's, from unittest's startTest to its stopTest); when the outermost run ends,
    collect and report them."""
    if getattr(unittest.TestResult, MARK, False):
        return  # started before, by this module or its copy imported under another name: that one checks
    show, hook, thread_hook = warnings.showwarning, sys.unraisablehook, threading.excepthook
    start_run, stop_run, start_test, stop_test = (unittest.TestResult.startTestRun, unittest.TestResult.stopTestRun,
                                                  unittest.TestResult.startTest, unittest.TestResult.stopTest)

    def showwarning(message, category, filename, lineno, file=None, line=None):
        caller = sys._getframe(0).f_back
        try:
            note("warning", category, text(message), place(filename, lineno), caller)
        except Exception:  # noqa: BLE001 (reported as the run ends; the warning is still shown)
            FAILED.append(traceback.format_exc())
        whole = shown_message(caller, message)
        if whole is None:
            show(message, category, filename, lineno, file, line)
        else:
            warnings._showwarnmsg_impl(whole)  # noqa: SLF001 (what _showwarnmsg() does when showwarning is Python's)

    def unraisablehook(unraisable):
        try:
            found = ("unraisable", unraisable.exc_type, text(unraisable.exc_value),
                     place(*last_frame(unraisable.exc_traceback)))
            SAID.setdefault(key_of(*found), said(unraisable))  # before the entry, which a report may read at once
            note(*found, sys._getframe(0).f_back)
        except Exception:  # noqa: BLE001 (reported as the run ends; the exception is still written)
            FAILED.append(traceback.format_exc())
        hook(unraisable)

    def excepthook(args):
        try:
            if args.exc_type is not SystemExit:  # Python's own hook ends a thread quietly on exactly that one
                last = innermost(args.exc_traceback)
                found = ("thread", args.exc_type, text(args.exc_value), place(*last_frame(last)))
                name = args.thread.name if args.thread is not None else threading.get_ident()
                SAID.setdefault(key_of(*found), f"Exception in thread {text(name)}")  # as Python says it
                # from where it was raised: the thread's stack no longer holds its code (a test module's, at its import)
                note(*found, last.tb_frame if last is not None else sys._getframe(0).f_back)
        except Exception:  # noqa: BLE001 (reported as the run ends; Python's hook still prints the exception)
            FAILED.append(traceback.format_exc())
        thread_hook(args)

    def startTestRun(result):
        if RUN["result"] is None:
            RUN["result"] = result
        start_run(result)

    def stopTestRun(result):
        try:
            stop_run(result)
        finally:
            if result is RUN["result"]:
                check(result)

    def startTest(result, test):
        if result is RUN["result"]:
            RUN["test"] = (test_module(test), test.id())
        start_test(result, test)

    def stopTest(result, test):
        stop_test(result, test)
        if result is RUN["result"]:
            RUN["test"] = None

    setattr(unittest.TestResult, MARK, True)
    warnings.showwarning, sys.unraisablehook, threading.excepthook = showwarning, unraisablehook, excepthook
    unittest.TestResult.startTestRun, unittest.TestResult.stopTestRun = startTestRun, stopTestRun
    unittest.TestResult.startTest, unittest.TestResult.stopTest = startTest, stopTest
