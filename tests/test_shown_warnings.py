"""A test run that shows a warning, raises an exception where nothing can catch it or ends a thread with an exception
that nothing catches fails, naming what came and the test module that was running (tests/shown_warnings.py).

    CAKE_HOME="$(mktemp -d)" python3 -I -X warn_default_encoding -W default -W error::EncodingWarning \\
        -m unittest discover -s tests -v

Every run that discovers tests/ imports tests/cake_home.py before any test module, which starts the check; a package of
tests that does not import it starts the check itself. Here runs of their own load made-up test modules
(tests/made_up_runs.py), so that what they show is seen.
"""
import ast
import os
import sys
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
import cake_home  # noqa: E402,F401  (starts the check in a run of this module alone)
import made_up_runs  # noqa: E402
import shown_warnings  # noqa: E402
from made_up_runs import HEADER, MODULE, OTHER, made_at  # noqa: E402

IMPORTS = """import gc
import warnings
"""
WARNS = """
class Warns(unittest.TestCase):
    def test_calls_what_is_deprecated(self):
        warnings.warn("an old way of doing it", DeprecationWarning)
"""
UNRAISABLE = """
class Unclosed:
    def __del__(self):
        raise ResourceWarning("a planted unclosed thing")


class Drops(unittest.TestCase):
    def test_drops_what_it_did_not_close(self):
        Unclosed()
"""
LEFT_OPEN = """
class LeavesOpen(unittest.TestCase):
    def test_leaves_a_file_open(self):
        open(os.devnull, "rb")
"""
TRACED = """
import tracemalloc

tracemalloc.start(5)


class LeavesOpen(unittest.TestCase):
    def test_leaves_a_file_open(self):
        open(os.devnull, "rb")
"""
WATCHED_AGAIN = """
real_stop = unittest.TestResult.stopTestRun


def stopTestRun(result):  # another check that wraps the end of the run after this one
    real_stop(result)


unittest.TestResult.stopTestRun = stopTestRun
import shown_warnings  # noqa: E402

shown_warnings.watch()


class Warns(unittest.TestCase):
    def test_warns_once(self):
        warnings.warn("noted once", UserWarning)
"""
IN_A_CYCLE = """
gc.disable()  # only the check's collection as the run ends finds the cycle below


class KeepsInACycle(unittest.TestCase):
    def test_leaves_a_file_open_in_a_cycle(self):
        held = {"file": open(os.devnull, "rb")}
        held["itself"] = held
"""
TWICE = """
def warn():
    warnings.warn("the same warning", UserWarning)


class Twice(unittest.TestCase):
    def test_once(self):
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warn()

    def test_again(self):
        with warnings.catch_warnings():
            warnings.simplefilter("always")
            warn()
"""
ANOTHER = """
class Another(unittest.TestCase):
    def test_shows_another_warning(self):
        warnings.warn("another warning", UserWarning)
"""
AT_IMPORT = """
warnings.warn("a warning as the module is imported", FutureWarning)


class Nothing(unittest.TestCase):
    def test_nothing(self):
        pass
"""
IN_A_THREAD = """
def fails():
    raise ValueError("a planted failure in a thread")


class Starts(unittest.TestCase):
    def test_starts_a_thread_that_fails(self):
        thread = threading.Thread(target=fails, name="made-up worker")
        thread.start()
        thread.join()
"""
THREAD_AT_IMPORT = """
def fails():
    raise RuntimeError("a thread that fails as the module is imported")


thread = threading.Thread(target=fails, name="import worker")
thread.start()
thread.join()


class Nothing(unittest.TestCase):
    def test_nothing(self):
        pass
"""
IN_AN_INNER_RUN = """
class RunsAnother(unittest.TestCase):
    def test_runs_a_run_of_its_own(self):
        class Inner(unittest.TestCase):
            def test_warns(self):
                warnings.warn("a warning of an inner run", UserWarning)
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(Inner)
        self.assertTrue(unittest.TextTestRunner(stream=io.StringIO()).run(tests).wasSuccessful())
"""
CHECKED = """
class Unclosed:
    def __del__(self):
        raise ResourceWarning("caught by the test")


def fails_on_purpose():
    raise ValueError("caught by the test")


class Checks(unittest.TestCase):
    def test_asserts_the_warning(self):
        with self.assertWarns(DeprecationWarning):
            warnings.warn("expected here", DeprecationWarning)

    def test_records_the_warnings(self):
        with warnings.catch_warnings(record=True) as shown:
            warnings.simplefilter("always")
            warnings.warn("recorded here", UserWarning)
            open(os.devnull, "rb")
        self.assertEqual(len(shown), 2)

    def test_silences_a_warning(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            warnings.warn("silenced here", DeprecationWarning)

    def test_closes_what_it_opens(self):
        with open(os.devnull, "rb"):
            pass

    def test_catches_its_unraisable_exception(self):
        caught = []
        with mock.patch.object(sys, "unraisablehook", caught.append):
            Unclosed()
        self.assertEqual([type(found.exc_value) for found in caught], [ResourceWarning])

    def test_catches_its_threads_exception(self):
        caught = []
        with mock.patch.object(threading, "excepthook", caught.append):
            thread = threading.Thread(target=fails_on_purpose)
            thread.start()
            thread.join()
        self.assertEqual([type(found.exc_value) for found in caught], [ValueError])

    def test_ends_a_thread_with_sys_exit(self):
        thread = threading.Thread(target=sys.exit)  # SystemExit ends a thread quietly, as Python lets it
        thread.start()
        thread.join()
"""


class MadeUpRuns(made_up_runs.Runs):
    def run_warning(self, code, **others):
        """run_modules() of a made-up module (code), beside others (file name: code), each with IMPORTS."""
        files = {MODULE: HEADER + IMPORTS + code, **{name: HEADER + IMPORTS + text for name, text in others.items()}}
        status, output, _ = self.run_modules(files)
        return status, output

    def test_a_run_that_shows_a_warning_fails_naming_it_its_place_and_the_module(self):
        status, output = self.run_warning(WARNS)
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: DeprecationWarning shown ({MODULE})", output)
        self.assertEqual(output.count("ERROR: DeprecationWarning shown"), 1, output)
        self.assertIn("DeprecationWarning: an old way of doing it", output)
        self.assertRegex(output, rf"at \S*{MODULE}:{made_at(IMPORTS + WARNS, marks=('warnings.warn(',))}\n")
        self.assertIn(f"shown 1 time: {MODULE} (test_made_up.Warns.test_calls_what_is_deprecated)", output)

    def test_an_unraisable_resource_warning_fails_the_run(self):
        """An exception raised in a __del__ method, as -W error makes of a ResourceWarning, reaches no test."""
        status, output = self.run_warning(UNRAISABLE)
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: unraisable ResourceWarning ({MODULE})", output)
        self.assertIn("ResourceWarning: a planted unclosed thing", output)
        self.assertRegex(output, rf"at \S*{MODULE}:{made_at(IMPORTS + UNRAISABLE, marks=('raise ',))}\n")
        self.assertIn(f"raised 1 time: {MODULE} (test_made_up.Drops.test_drops_what_it_did_not_close)", output)

    def test_a_file_left_open_fails_the_run(self):
        status, output = self.run_warning(LEFT_OPEN)
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: ResourceWarning shown ({MODULE})", output)
        self.assertIn("ResourceWarning: unclosed file", output)
        self.assertIn("ResourceWarning: Enable tracemalloc to get the object allocation traceback", output)

    def test_a_warning_is_shown_as_python_shows_it_with_where_its_object_was_made(self):
        """The check notes a warning, then shows it as Python does, with its source (the object left unclosed): with
        tracemalloc on, where that object was made."""
        status, output = self.run_warning(TRACED)
        self.assertEqual(status, 1, output)
        self.assertIn("Object allocated at (most recent call last):", output)
        line = made_at(IMPORTS + TRACED, marks=("open(os.devnull",))
        self.assertRegex(output, rf"File \"\S*{MODULE}\", lineno {line}")

    def test_a_check_started_again_under_another_wrapper_notes_each_warning_once(self):
        status, output = self.run_warning(WATCHED_AGAIN)
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("ERROR: UserWarning shown"), 1, output)
        self.assertIn(f"shown 1 time: {MODULE} (test_made_up.Warns.test_warns_once)", output)

    def test_what_only_a_garbage_collection_finds_is_found_before_the_run_ends(self):
        """An object a reference cycle keeps is finalized when the collector next runs, which may be after the last
        test: the check collects before it reports."""
        status, output = self.run_warning(IN_A_CYCLE)
        self.assertEqual(status, 1, output)
        self.assertIn("ERROR: ResourceWarning shown (the run's end)", output)
        self.assertIn("ResourceWarning: unclosed file", output)
        self.assertIn("at a garbage collection after the last test\n", output)
        self.assertIn("shown 1 time: the run's end (a garbage collection after the last test)", output)

    def test_each_distinct_warning_is_one_error_however_often_it_is_shown(self):
        status, output = self.run_warning(TWICE, **{OTHER: ANOTHER})
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("ERROR: UserWarning shown"), 2, output)
        self.assertIn(f"ERROR: UserWarning shown ({MODULE})", output)
        self.assertIn(f"ERROR: UserWarning shown ({OTHER})", output)
        self.assertIn(f"shown 2 times: {MODULE} (test_made_up.Twice.test_again, test_made_up.Twice.test_once)",
                      output)
        self.assertIn(f"shown 1 time: {OTHER} (test_made_up_too.Another.test_shows_another_warning)", output)

    def test_a_warning_as_a_module_is_imported_is_that_modules(self):
        status, output = self.run_warning(AT_IMPORT)
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: FutureWarning shown ({MODULE})", output)
        self.assertIn(f"shown 1 time: {MODULE} ({MODULE}:{made_at(IMPORTS + AT_IMPORT, marks=('warn(',))})",
                      output)

    def test_an_exception_that_ends_a_thread_fails_the_run_naming_the_thread_and_the_test(self):
        """Python prints it (threading.excepthook) and the test that started the thread still passes: the run fails."""
        status, output = self.run_warning(IN_A_THREAD)
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("ERROR: ValueError in a thread"), 1, output)
        self.assertIn(f"ERROR: ValueError in a thread ({MODULE})", output)
        self.assertIn("  ValueError: a planted failure in a thread\n", output)
        self.assertRegex(output, rf"at \S*{MODULE}:{made_at(IMPORTS + IN_A_THREAD, marks=('raise ',))}\n")
        self.assertIn("  Exception in thread made-up worker\n", output)
        self.assertIn(f"raised 1 time: {MODULE} (test_made_up.Starts.test_starts_a_thread_that_fails)", output)
        self.assertIn("Exception in thread made-up worker:\nTraceback (most recent call last):", output,
                      "Python's own printing stays")

    def test_an_exception_that_ends_a_thread_as_a_module_is_imported_is_that_modules(self):
        status, output = self.run_warning(THREAD_AT_IMPORT)
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: RuntimeError in a thread ({MODULE})", output)
        line = made_at(IMPORTS + THREAD_AT_IMPORT, marks=("raise ",))
        self.assertIn(f"raised 1 time: {MODULE} ({MODULE}:{line})", output)

    def test_a_warning_of_a_run_that_a_test_runs_is_the_outermost_runs(self):
        status, output = self.run_warning(IN_AN_INNER_RUN)
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("ERROR: UserWarning shown"), 1, output)
        self.assertIn(f"ERROR: UserWarning shown ({MODULE})", output)
        self.assertIn("UserWarning: a warning of an inner run", output)

    def test_a_run_that_checks_catches_or_silences_its_warnings_and_closes_what_it_opens_passes(self):
        status, output = self.run_warning("\nfrom unittest import mock\n" + CHECKED)
        self.assertEqual(status, 0, output)
        self.assertNotIn(" shown (", output)
        self.assertNotIn("unraisable", output)
        self.assertNotIn(" in a thread (", output)
        self.assertNotIn("Exception in thread", output)


class TheCheck(unittest.TestCase):
    def test_a_failure_of_the_check_itself_fails_the_run_which_still_ends(self):
        result = unittest.TestResult()
        with mock.patch.dict(shown_warnings.RUN, {"result": result}), \
                mock.patch.object(shown_warnings, "collect"), \
                mock.patch.object(shown_warnings, "report", side_effect=RuntimeError("the check broke")):
            result.stopTestRun()
        self.assertEqual([str(test) for test, _ in result.errors], ["the check of warnings"])
        self.assertIn("RuntimeError: the check broke", result.errors[0][1])

    def test_a_warning_it_cannot_place_leaves_nothing_half_noted(self):
        noted = {}
        with mock.patch.object(shown_warnings, "NOTED", noted), \
                mock.patch.object(shown_warnings, "running", side_effect=RuntimeError("no frame")):
            with self.assertRaises(RuntimeError):
                shown_warnings.note("warning", UserWarning, "cannot be placed", "x.py:1", None)
        self.assertEqual(noted, {})

    def test_each_warning_noted_is_reported_whatever_another_entry_holds(self):
        """An entry another thread has only begun to note (an empty list, an unraisable exception's words not yet kept)
        drops none of the others, nor the check's own failures."""
        result = unittest.TestResult()
        noted = {("warning", "UserWarning", "begun", "x.py:1"): [],
                 ("unraisable", "ResourceWarning", "no words yet", "y.py:2"): [("test_a.py", "test_a.T.test_one")],
                 ("warning", "UserWarning", "whole", "z.py:3"): [("test_b.py", "test_b.T.test_two")]}
        with mock.patch.object(shown_warnings, "NOTED", noted), mock.patch.object(shown_warnings, "SAID", {}), \
                mock.patch.object(shown_warnings, "FAILED", ["Traceback: the check broke as it noted one"]):
            shown_warnings.report(result)
        self.assertEqual([str(test) for test, _ in result.errors],
                         ["unraisable ResourceWarning (test_a.py)", "UserWarning shown (test_b.py)",
                          "the check of warnings, as it noted one"])

    def test_every_package_of_the_tests_starts_it(self):
        """A run of one package alone imports no other: each starts the check itself, through tests/cake_home.py or by
        calling shown_warnings.watch()."""
        packages = sorted(name for name in os.listdir(TESTS)
                          if os.path.isfile(os.path.join(TESTS, name, "__init__.py")))
        self.assertIn("browser", packages)
        for package in packages:
            with self.subTest(package), open(os.path.join(TESTS, package, "__init__.py"), encoding="utf-8") as f:
                self.assertTrue(starts_the_check(ast.parse(f.read())), f"tests/{package}/__init__.py")


def starts_the_check(tree):
    """Whether a package's code imports tests/cake_home.py (which starts the check) or calls shown_warnings.watch()."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(alias.name == "cake_home" for alias in node.names):
            return True
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "shown_warnings.watch":
            return True
    return False


if __name__ == "__main__":
    unittest.main()
