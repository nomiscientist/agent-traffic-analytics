"""A test run that leaves a temporary folder behind, or a process running, fails, naming the test module that made it
(tests/temp_folders.py).

    CAKE_HOME="$(mktemp -d)" python3 -I -X warn_default_encoding -W default -W error::EncodingWarning \\
        -m unittest discover -s tests -v

Every run that discovers tests/ imports tests/cake_home.py before any test module, which starts the watch: each
folder tempfile.mkdtemp makes in the run, and each process a test hands to temp_folders.started(), is looked for when
the run ends. Here runs of their own load made-up test modules, with a temporary folder of their own, so that
everything they leave is seen.
"""
import os
import sys
import unittest
import weakref
from unittest import mock

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
import cake_home  # noqa: E402,F401  (starts the watch in a run of this module alone)
import made_up_runs  # noqa: E402
import temp_folders  # noqa: E402
from made_up_runs import HEADER, HELPERS, MODULE, OTHER, PREFIX, made_at  # noqa: E402

LEAKS = {  # the code of a made-up test module that leaves a folder, by the case's name
    "a test's folder": """
class Keeps(unittest.TestCase):
    def test_keeps_its_folder(self):
        tempfile.mkdtemp(prefix=PREFIX)
""",
    "a folder made at import": """
FOLDER = tempfile.mkdtemp(prefix=PREFIX)


class Nothing(unittest.TestCase):
    def test_nothing(self):
        pass
""",
    "a TemporaryDirectory kept from import on": """
KEEP = tempfile.TemporaryDirectory(prefix=PREFIX)


class Nothing(unittest.TestCase):
    def test_nothing(self):
        pass
""",
    "a class's folder that only setUpClass knows": """
class Keeps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix=PREFIX)

    def test_nothing(self):
        pass
""",
    "a folder made again by a thread after its cleanup": """
class Again(unittest.TestCase):
    def test_a_thread_writes_after_the_cleanup(self):
        folder = tempfile.mkdtemp(prefix=PREFIX)
        go = threading.Event()

        def later():
            go.wait(60)
            os.makedirs(os.path.join(folder, "replays"), exist_ok=True)
        thread = threading.Thread(target=later)
        thread.start()
        self.addCleanup(thread.join)  # cleanups run last added first: the folder goes, then the thread makes it again
        self.addCleanup(go.set)
        self.addCleanup(shutil.rmtree, folder)
""",
    "a folder with another one in it, listed once": """
class Nested(unittest.TestCase):
    def test_keeps_a_folder_with_another_in_it(self):
        tempfile.mkdtemp(prefix=PREFIX, dir=tempfile.mkdtemp(prefix=PREFIX))
""",
    "a folder of a run that a test runs, which only the outermost run checks": """
class RunsAnother(unittest.TestCase):
    def test_runs_a_run_of_its_own(self):
        class Inner(unittest.TestCase):
            def test_keeps_its_folder(self):
                tempfile.mkdtemp(prefix=PREFIX)
        tests = unittest.defaultTestLoader.loadTestsFromTestCase(Inner)
        self.assertTrue(unittest.TextTestRunner(stream=io.StringIO()).run(tests).wasSuccessful())
""",
}
HELPER = f"""import tempfile
import unittest


class Shared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix={PREFIX!r})
"""  # made_up_helper.py: a test class's setUpClass that a module of helpers defines
FROM_A_HELPER = """
from made_up_helper import Shared


class UsesIt(Shared):
    def test_nothing(self):
        pass
"""
HELPER_MODULE = f"""import tempfile


def setUpModule():
    tempfile.mkdtemp(prefix={PREFIX!r})
"""  # made_up_helper.py: a setUpModule that a module of helpers defines
BASE = """
class Base(unittest.TestCase):  # with no test of its own, as test_updates.py's ScratchHome is to other modules' classes
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix=PREFIX)
"""
FROM_ANOTHER_TEST_MODULE = """
from test_made_up import Base


class Child(Base):
    def test_nothing(self):
        pass
"""
CALLED_ON_ITS_CLASS = """
class Base(unittest.TestCase):  # with no test of its own: a test of another module calls its helper on this class
    @classmethod
    def scratch(cls):
        return tempfile.mkdtemp(prefix=PREFIX)
"""
CALLS_IT = """
from test_made_up import Base


class Calls(unittest.TestCase):
    def test_calls_it(self):
        Base.scratch()
"""
SETS_UP_ANOTHER = """
def setUpModule():  # this module has no test: another test module takes it as its own
    tempfile.mkdtemp(prefix=PREFIX)
"""
NOTHING = """
class Nothing(unittest.TestCase):
    def test_nothing(self):
        pass
"""
IN_A_THREAD = """
class InAThread(unittest.TestCase):
    def test_a_thread_makes_a_folder(self):
        thread = threading.Thread(target=tempfile.mkdtemp, kwargs={"prefix": PREFIX})
        thread.start()
        thread.join()
"""
LEFT_RUNNING = """
class Starts(unittest.TestCase):
    def test_starts_a_process(self):
        temp_folders.started(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
"""
HELD = """
real_rmtree = shutil.rmtree


def held(path, *args, **kwargs):  # another program holds what this module makes, as one can on Windows
    if os.path.basename(path).startswith(PREFIX):
        raise PermissionError(13, "held by another program", path)
    return real_rmtree(path, *args, **kwargs)


shutil.rmtree = held


class Keeps(unittest.TestCase):
    def test_keeps_its_folder(self):
        tempfile.mkdtemp(prefix=PREFIX)
"""
CLEAN = """
def setUpModule():
    unittest.addModuleCleanup(shutil.rmtree, tempfile.mkdtemp(prefix=PREFIX))


class Cleans(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cake_home.scratch(cls.addClassCleanup)

    def test_deletes_what_it_makes(self):
        folder = tempfile.mkdtemp(prefix=PREFIX)
        self.addCleanup(shutil.rmtree, folder)
        self.addCleanup(temp_folders.delete, tempfile.mkdtemp(prefix=PREFIX))
        with tempfile.TemporaryDirectory(prefix=PREFIX):
            pass
        os.rmdir(tempfile.mkdtemp(prefix=PREFIX))

    def test_stops_what_it_starts(self):
        process = temp_folders.started(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]))
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
"""


class MadeUpRuns(made_up_runs.Runs):
    def test_a_run_that_leaves_a_folder_fails_naming_the_module_and_the_line_that_made_it(self):
        for case, code in LEAKS.items():
            with self.subTest(case):
                status, output, left = self.run_module(code)
                self.assertEqual(status, 1, output)
                self.assertIn(f"ERROR: temporary folders left behind ({MODULE})", output)
                self.assertEqual(output.count("ERROR: temporary folders left behind"), 1, output)
                self.assertIn(f"{MODULE} left 1 temporary folder behind", output)
                self.assertRegex(output, rf"{PREFIX}\w+ \(made at {MODULE}:{made_at(code)}\): deleted now")
                self.assertEqual(left, [], "the folder is deleted once reported")

    def test_each_module_that_leaves_folders_is_an_error_of_its_own(self):
        keeps = LEAKS["a test's folder"]
        status, output, left = self.run_modules({MODULE: HEADER + keeps, OTHER: HEADER + keeps})
        self.assertEqual(status, 1, output)
        for module in (MODULE, OTHER):
            self.assertIn(f"ERROR: temporary folders left behind ({module})", output)
            self.assertIn(f"{module} left 1 temporary folder behind", output)
        self.assertEqual(output.count("ERROR: temporary folders left behind"), 2, output)
        self.assertEqual(left, [])

    def test_a_folder_made_in_a_thread_is_the_running_tests(self):
        status, output, left = self.run_module(IN_A_THREAD)
        self.assertEqual(status, 1, output)
        self.assertIn(f"{MODULE} left 1 temporary folder behind", output)
        self.assertIn("(made at a thread, during test_made_up.InAThread.test_a_thread_makes_a_folder)", output)
        self.assertEqual(left, [])

    def test_a_folder_a_helpers_setupclass_makes_is_the_test_classs(self):
        status, output, left = self.run_module(FROM_A_HELPER, HELPER)
        self.assertEqual(status, 1, output)
        self.assertIn(f"{MODULE} left 1 temporary folder behind", output)
        self.assertIn(f"(made at {HELPERS}:{made_at('', HELPER)}, for UsesIt)", output)
        self.assertEqual(left, [])

    def test_a_folder_a_base_class_of_another_test_module_makes_is_the_module_of_the_test_that_runs(self):
        """test_updates_record.py's classes build on test_updates.py's ScratchHome, whose setUp makes the folder: the
        module to look at is the one whose test ran, with the line that made it."""
        status, output, left = self.run_modules({MODULE: HEADER + BASE, OTHER: HEADER + FROM_ANOTHER_TEST_MODULE})
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: temporary folders left behind ({OTHER})", output)
        self.assertIn(f"{OTHER} left 1 temporary folder behind", output)
        self.assertIn(f"(made at {MODULE}:{made_at(BASE)}, for Child)", output)
        self.assertNotIn(f"{MODULE} left", output)
        self.assertEqual(left, [])

    def test_a_folder_a_helper_on_another_test_modules_class_makes_is_the_module_of_the_test_that_runs(self):
        """The helper runs for that class (cls), not for the test that calls it."""
        status, output, left = self.run_modules({MODULE: HEADER + CALLED_ON_ITS_CLASS, OTHER: HEADER + CALLS_IT})
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: temporary folders left behind ({OTHER})", output)
        self.assertIn(f"(made at {MODULE}:{made_at(CALLED_ON_ITS_CLASS)}, for Calls)", output)
        self.assertNotIn(f"{MODULE} left", output)
        self.assertEqual(left, [])

    def test_a_folder_the_setupmodule_of_another_test_module_makes_is_the_modules_it_sets_up(self):
        other = HEADER + "from test_made_up import setUpModule\n" + NOTHING
        status, output, left = self.run_modules({MODULE: HEADER + SETS_UP_ANOTHER, OTHER: other})
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: temporary folders left behind ({OTHER})", output)
        self.assertIn(f"(made at {MODULE}:{made_at(SETS_UP_ANOTHER)}, as test_made_up_too is set up)", output)
        self.assertNotIn(f"{MODULE} left", output)
        self.assertEqual(left, [])

    def test_a_folder_a_helpers_setupmodule_makes_is_the_modules_it_sets_up_not_the_one_before(self):
        status, output, left = self.run_modules({MODULE: HEADER + NOTHING, HELPERS: HELPER_MODULE,
                                                 OTHER: HEADER + "from made_up_helper import setUpModule\n" + NOTHING})
        self.assertEqual(status, 1, output)
        self.assertIn(f"{OTHER} left 1 temporary folder behind", output)
        self.assertIn(f"(made at {HELPERS}:{made_at('', HELPER_MODULE)}, as test_made_up_too is set up)", output)
        self.assertNotIn(f"{MODULE} left", output)
        self.assertEqual(left, [])

    def test_a_process_left_running_fails_the_run_and_is_killed(self):
        status, output, left = self.run_module(LEFT_RUNNING)
        self.assertEqual(status, 1, output)
        self.assertIn(f"ERROR: processes left running ({MODULE})", output)
        self.assertIn(f"{MODULE} left 1 process running", output)
        self.assertRegex(output, rf"\(started at {MODULE}:{made_at(LEFT_RUNNING, marks=('started(',))}\): killed now")
        self.assertEqual(left, [])

    def test_a_folder_that_cannot_be_deleted_says_why(self):
        status, output, left = self.run_module(HELD)
        self.assertEqual(status, 1, output)
        self.assertIn(f"{MODULE} left 1 temporary folder behind", output)
        self.assertRegex(output, rf"\(made at {MODULE}:{made_at(HELD)}\): not deleted, \[Errno 13\] held by another")
        self.assertEqual([name[:len(PREFIX)] for name in left], [PREFIX])

    def test_a_run_that_deletes_what_it_makes_and_stops_what_it_starts_passes(self):
        status, output, left = self.run_module(CLEAN)
        self.assertEqual(status, 0, output)
        self.assertNotIn("left behind", output)
        self.assertNotIn("left running", output)
        self.assertEqual(left, [])


class TheCheck(unittest.TestCase):
    def test_a_failure_of_the_check_itself_fails_the_run_which_still_ends(self):
        result = unittest.TestResult()
        with mock.patch.dict(temp_folders.RUN, {"result": result}), \
                mock.patch.object(temp_folders, "report", side_effect=RuntimeError("the check broke")):
            result.stopTestRun()
        self.assertEqual([str(test) for test, _ in result.errors], ["the check of temporary folders"])
        self.assertIn("RuntimeError: the check broke", result.errors[0][1])

    def test_it_keeps_no_test_alive_once_the_test_has_run(self):
        """A test's attributes go with it once it has run (a database connection, which Windows keeps its file for)."""
        class Probe(unittest.TestCase):
            def test_nothing(self):
                pass
        test = Probe("test_nothing")
        held = weakref.ref(test)
        with mock.patch.dict(temp_folders.RUN):
            test.run(unittest.TestResult())
            del test
            self.assertIsNone(held())


if __name__ == "__main__":
    unittest.main()
