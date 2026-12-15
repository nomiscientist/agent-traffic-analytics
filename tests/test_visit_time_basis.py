"""agentcake/visit_time.py's basis, the one a time is kept under: it follows every file of the package, not the version,
and the codecs this Python reads; an entry that cannot be read as a file (one gone, a named pipe, one this user may not
read) is not part of it, nor stops the server from starting. The rounds' budget is in a file the judge is not made
of, so that keeping times judges no session again.

    python3 -I -m unittest discover -s tests -p test_visit_time_basis.py -v
"""
import json
import os
import shutil
import tempfile
import threading
import unittest
from unittest import mock

from agentcake import codecs, datafiles, judging, paths, visit_time

WAIT_S = 2.0  # more than reading a folder of two files takes on a busy computer


class Basis(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cake-basis-test-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.addCleanup(visit_time.basis.cache_clear)  # the other tests read the package's own
        for name, text in (("web_time.py", "a = 1\n"), ("api/visits.py", "b = 2\n")):
            self.write(name, text)

    def write(self, name, text):
        path = os.path.join(self.folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def basis(self):
        visit_time.basis.cache_clear()
        with mock.patch.object(paths, "PACKAGE_DIR", self.folder):
            return visit_time.basis()

    def test_any_change_to_a_file_of_the_package_gives_another_basis(self):
        """A release's candidates keep its version number, and so does a checkout being edited: the basis follows the
        files themselves, Python's caches and hidden files aside, and the codecs this Python reads; a short one, as
        every visits row and its index entry hold it."""
        first = self.basis()
        self.assertRegex(first, "^[0-9a-f]{16}$")
        self.write("__pycache__/web_time.cpython-314.pyc", "cached")
        self.write("api/__pycache__/visits.cpython-314.pyc", "cached")
        self.write(".DS_Store", "a Finder's")
        self.assertEqual(self.basis(), first, "caches and hidden files aside")
        with mock.patch.object(codecs, "readable", return_value=(*codecs.readable(), "another")):
            self.assertNotEqual(self.basis(), first, "a Python that reads other codecs")
        self.write("api/new.py", "")
        added = self.basis()
        self.assertNotEqual(added, first, "a file added")
        self.write("api/visits.py", "b = 3\n")
        self.assertNotEqual(self.basis(), added, "a file changed")

    def test_a_file_gone_between_the_listing_and_its_reading_is_not_part_of_it(self):
        """An editor's temporary file in a checkout being edited (vim writes and deletes one to probe a folder): the
        server still starts, and the basis is that of the files there."""
        there = self.basis()
        listed = [(self.folder, ["api"], ["4913", "web_time.py"]),
                  (os.path.join(self.folder, "api"), [], ["visits.py"])]
        visit_time.basis.cache_clear()
        walk = mock.Mock(return_value=listed)
        with mock.patch.object(paths, "PACKAGE_DIR", self.folder), mock.patch.object(os, "walk", walk):
            self.assertEqual(visit_time.basis(), there)
        walk.assert_called_once_with(self.folder)  # the basis came from that listing, the file gone from it

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no named pipes")
    def test_a_named_pipe_in_the_folder_is_not_part_of_it(self):
        """Opening one waits for a writer: the server would never start. It is no module of the package."""
        there = self.basis()
        pipe = os.path.join(self.folder, "api", "pipe")
        os.mkfifo(pipe)
        found = []
        reading = threading.Thread(target=lambda: found.append(self.basis()), daemon=True)
        reading.start()
        reading.join(WAIT_S)
        if reading.is_alive():  # a writer that comes and goes ends the wait, and the thread with it
            os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))
            reading.join(WAIT_S)
            self.fail("it waited for the pipe's writer")
        self.assertEqual(found, [there])

    @unittest.skipIf(os.name == "nt" or getattr(os, "geteuid", lambda: 0)() == 0, "a file every user here may read")
    def test_a_file_this_user_may_not_read_is_not_part_of_it(self):
        """One another user left in a checkout (0600): the server still starts, as Python could not load it either."""
        there = self.basis()
        self.write("api/theirs.py", "c = 3\n")
        theirs = os.path.join(self.folder, "api", "theirs.py")
        os.chmod(theirs, 0)
        self.addCleanup(os.chmod, theirs, 0o600)
        self.assertEqual(self.basis(), there)


class Budget(unittest.TestCase):
    def test_a_change_to_the_rounds_budget_leaves_the_judges_version(self):
        """A verdict keeps the version of the judge it was made by (judging.model_version): the fingerprint of the
        judge's files, every data file but those of judging.NOT_JUDGE among them. Were the rounds' budget in one of
        them, the release that set it would make every verdict an older judge's: every session judged again after the
        upgrade, and again after going back, each one's kept time made stale as it is. Here the judge's files and the
        budget's are copied, the budget changed: the version stays, and the rounds read the budget changed (no other
        file holds one)."""
        root = tempfile.mkdtemp(prefix="cake-judge-test-")
        self.addCleanup(shutil.rmtree, root)
        for name in {*judging.model_files(paths.PACKAGE_DIR), visit_time.SETTINGS_FILE}:
            os.makedirs(os.path.dirname(os.path.join(root, name)), exist_ok=True)
            shutil.copyfile(os.path.join(paths.PACKAGE_DIR, name), os.path.join(root, name))
        before = judging.fingerprint(root)
        path = os.path.join(root, visit_time.SETTINGS_FILE)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["time_refresh"] = {**data["time_refresh"], "round_ms": data["time_refresh"]["round_ms"] + 1,
                                "batch": data["time_refresh"]["batch"] + 1}
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        self.assertEqual(judging.fingerprint(root), before)
        datafiles.load.cache_clear()
        try:
            with mock.patch.object(paths, "PACKAGE_DIR", root):
                read = visit_time.settings()
        finally:
            datafiles.load.cache_clear()
        self.assertEqual({key: read[key] for key in ("round_ms", "batch")},
                         {key: data["time_refresh"][key] for key in ("round_ms", "batch")})
        self.assertNotIn("time_refresh", datafiles.load("data/web_analytics.json"))
        self.assertEqual(set(visit_time.settings()) - {"_about"}, {"round_ms", "batch"})


if __name__ == "__main__":
    unittest.main()
