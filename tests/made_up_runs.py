"""What tests/test_temp_folders.py and test_temp_folders_home.py share: runs of made-up test modules, each with a
temporary folder and a data folder of its own (tests/temp_folders.py's check fails a run that leaves something there).

    MODULE, OTHER, HELPERS      the made-up test modules' file names, and the made-up module of helpers'
    HEADER                      the start of a made-up test module: it imports tests/cake_home.py, which starts the watch
    made_at(code)               the line of a made-up module that makes its folder
    Runs                        a test case with run_modules(files) and run_module(code, helper)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
CHILD_TIMEOUT_S = 120
MODULE, OTHER, HELPERS = "test_made_up.py", "test_made_up_too.py", "made_up_helper.py"
PREFIX = "cake-test-made-up-"
HEADER = f"""import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, {TESTS!r})
import cake_home  # noqa: E402  (as the test packages do in a run of the suite, it starts the watch)
import temp_folders  # noqa: E402

PREFIX = {PREFIX!r}
"""


def made_at(code, header=HEADER, marks=("mkdtemp(", "TemporaryDirectory(")):
    """The line of a made-up module (header, then code) that makes its folder: the first that calls one of marks."""
    lines = (header + code).splitlines()
    return next(number for number, line in enumerate(lines, 1) if any(mark in line for mark in marks))


class Runs(unittest.TestCase):
    def run_modules(self, files):
        """(exit status, output, what is left in its temporary folder) of a run of made-up modules (file name: text),
        with a new temporary folder and data folder of its own (self.home); colours off, as Python 3.13 and later may
        colour it."""
        tests = tempfile.mkdtemp(prefix="cake-test-temp-folders-")
        self.addCleanup(shutil.rmtree, tests, True)
        temporary, self.home = os.path.join(tests, "tmp"), os.path.join(tests, "home")
        os.mkdir(temporary)
        os.mkdir(self.home)
        for name, text in files.items():
            with open(os.path.join(tests, name), "w", encoding="utf-8") as module:
                module.write(text)
        env = dict(os.environ, TMPDIR=temporary + os.sep, TEMP=temporary, TMP=temporary, NO_COLOR="1",
                   CAKE_HOME=self.home)
        env.pop("FORCE_COLOR", None)
        run = subprocess.run([sys.executable, "-I", "-X", "warn_default_encoding", "-W", "default", "-W",
                              "error::EncodingWarning", "-m", "unittest", "discover", "-s", tests, "-p",
                              "test_made_up*.py"], capture_output=True, text=True, encoding="utf-8",
                             errors="backslashreplace", env=env, timeout=CHILD_TIMEOUT_S)
        return run.returncode, run.stdout + run.stderr, sorted(os.listdir(temporary))

    def run_module(self, code, helper=None):
        """run_modules() of one made-up test module, beside a made-up module of helpers if given."""
        return self.run_modules({MODULE: HEADER + code, **({HELPERS: helper} if helper is not None else {})})
