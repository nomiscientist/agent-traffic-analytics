"""A test run that writes into the run's own data folder (CAKE_HOME: every test's that has no scratch one) fails, naming
the test module whose step wrote there: a test, a class's or a module's teardown, the module's import
(tests/temp_folders.py); what it wrote is deleted.

    python3 -I -m unittest discover -s tests -p test_temp_folders_home.py -v      (from the AgentCake folder)

Here runs of their own load made-up test modules (tests/made_up_runs.py), with a data folder of their own.
"""
import os
import sys
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, TESTS)
import cake_home  # noqa: E402,F401  (starts the watch in a run of this module alone)
import made_up_runs  # noqa: E402
from made_up_runs import HEADER, MODULE, OTHER  # noqa: E402

WRITES_HOME = """
from agentcake import paths


class Writes(unittest.TestCase):
    def test_writes_into_the_runs_data_folder(self):
        with open(os.path.join(paths.home(), "judging.json"), "w", encoding="utf-8") as f:
            f.write("{}")

    def test_writes_into_a_scratch_one(self):
        cake_home.scratch(self.addCleanup)
        with open(os.path.join(paths.home(), "judging.json"), "w", encoding="utf-8") as f:
            f.write("{}")
"""
SECOND_COPY = """
import importlib.util
from unittest import mock

from agentcake import paths


class SecondCopy(unittest.TestCase):
    def test_a_second_copy_without_a_data_folder_makes_the_runs_own(self):
        self.addCleanup(setattr, paths, "home", paths.home)
        spec = importlib.util.spec_from_file_location("cake_home_again", cake_home.__file__)
        with mock.patch.dict(os.environ, {"CAKE_HOME": ""}):
            spec.loader.exec_module(importlib.util.module_from_spec(spec))
"""
WRITE = """
from agentcake import paths


def write():
    with open(os.path.join(paths.home(), "judging.json"), "w", encoding="utf-8") as f:
        f.write("{}")
"""
NOTHING = """
class Nothing(unittest.TestCase):
    def test_nothing(self):
        pass
"""
AS_IT_IS_IMPORTED = WRITE + """
write()
""" + NOTHING
AS_ITS_CLASS_IS_TORN_DOWN = WRITE + """

class Writes(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        write()

    def test_nothing(self):
        pass
"""
AS_IT_IS_TORN_DOWN = WRITE + """

def tearDownModule():
    write()
""" + NOTHING


class DataFolder(made_up_runs.Runs):
    def written(self, output, module, step):
        """The run failed for what the made-up module wrote in step, which was deleted, and for nothing else."""
        self.assertIn(f"ERROR: the run's own data folder written ({module})", output)
        self.assertEqual(output.count("ERROR: the run's own data folder written"), 1, output)
        self.assertIn(f"{module} left 1 entry in the run's own data folder", output)
        self.assertIn(f"judging.json (there after {step}): deleted now", output)

    def test_a_test_that_writes_into_the_runs_own_data_folder_fails_the_run(self):
        """The next test would find what it left there (the run's data folder is every test's that has no scratch one):
        named with the test after which it was there, and deleted."""
        status, output, left = self.run_module(WRITES_HOME)
        self.assertEqual(status, 1, output)
        self.written(output, MODULE, "test_made_up.Writes.test_writes_into_the_runs_data_folder")
        self.assertNotIn("test_writes_into_a_scratch_one", output)
        self.assertEqual((left, os.listdir(self.home)), ([], []))

    def test_the_runs_own_data_folder_is_not_a_tests(self):
        """Made when CAKE_HOME names none (tests/cake_home.py), it is deleted as the run's process exits."""
        status, output, left = self.run_module(SECOND_COPY)
        self.assertEqual(status, 0, output)
        self.assertNotIn("left behind", output)
        self.assertEqual(left, [])

    def test_a_module_that_writes_there_as_it_is_imported_is_named(self):
        status, output, left = self.run_modules({MODULE: HEADER + AS_IT_IS_IMPORTED, OTHER: HEADER + NOTHING})
        self.assertEqual(status, 1, output)
        self.written(output, MODULE, "test_made_up was imported")
        self.assertEqual((left, os.listdir(self.home)), ([], []))

    def test_a_class_that_writes_there_as_it_is_torn_down_is_named_not_the_module_after_it(self):
        status, output, left = self.run_modules({MODULE: HEADER + AS_ITS_CLASS_IS_TORN_DOWN, OTHER: HEADER + NOTHING})
        self.assertEqual(status, 1, output)
        self.written(output, MODULE, "Writes was torn down")
        self.assertEqual((left, os.listdir(self.home)), ([], []))

    def test_the_last_module_that_writes_there_as_it_is_torn_down_is_named(self):
        """After the run's last test: its last class and module are torn down then."""
        status, output, left = self.run_module(AS_IT_IS_TORN_DOWN)
        self.assertEqual(status, 1, output)
        self.written(output, MODULE, "test_made_up was torn down")
        self.assertEqual((left, os.listdir(self.home)), ([], []))


if __name__ == "__main__":
    unittest.main()
