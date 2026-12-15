"""temp_folders.delete(), with which the tests and the run's check delete a folder (tests/temp_folders.py): on Windows,
where another program may hold a file in it a moment longer (a process that has just ended, an antivirus scan), it tries
again for a while, then gives up with the error that kept it."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cake_home  # noqa: E402,F401  (starts the watch in a run of this module alone)
import temp_folders  # noqa: E402


class Delete(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="cake-test-delete-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def held(self, times):
        """shutil.rmtree, failing times on self.folder as when another program holds a file in it; and its tries."""
        real, tries = shutil.rmtree, []

        def rmtree(path, *args, **kwargs):
            if path != self.folder or len(tries) >= times:
                return real(path, *args, **kwargs)
            tries.append(path)
            error = PermissionError(13, "held by another program", path)
            if "onexc" in kwargs:
                return kwargs["onexc"](os.rmdir, path, error)
            return kwargs["onerror"](os.rmdir, path, (PermissionError, error, None))
        return mock.patch.object(shutil, "rmtree", rmtree), tries

    def test_a_folder_is_deleted_and_one_already_gone_is_no_error(self):
        os.makedirs(os.path.join(self.folder, "replays", "2026"))
        self.assertIsNone(temp_folders.delete(self.folder))
        self.assertFalse(os.path.lexists(self.folder))
        self.assertIsNone(temp_folders.delete(self.folder))

    def test_a_folder_another_program_holds_a_moment_is_tried_again(self):
        """On Windows, a file that another program keeps open a moment longer (a process that has just ended, an
        antivirus scan) cannot be deleted: delete() tries again there."""
        held, tries = self.held(2)
        with held:
            self.assertIsNone(temp_folders.delete(self.folder, wait_s=60))
        self.assertEqual(len(tries), 2)
        self.assertFalse(os.path.lexists(self.folder))

    def test_a_folder_still_held_is_given_up_with_its_error(self):
        held, _ = self.held(1000)
        with held:
            error = temp_folders.delete(self.folder, wait_s=0.05)
        self.assertIsInstance(error, PermissionError)
        self.assertTrue(os.path.lexists(self.folder))

    def test_only_windows_waits(self):
        self.assertEqual(temp_folders.wait_for("nt"), temp_folders.WINDOWS_WAIT_S)
        self.assertEqual(temp_folders.wait_for("posix"), 0)


if __name__ == "__main__":
    unittest.main()
