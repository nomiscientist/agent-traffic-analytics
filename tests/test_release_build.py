"""tools/release.py and tools/releasing/build.py: the command refuses a folder that is not empty and
a tag that is not v<version> before building anything, a commit whose lists its own list build didn't make, and a
commit whose Dockerfile names its base image without a digest, and says which tools differ from release.json
"toolchain".

    python3 -I -m unittest discover -s tests -v      (from the repository root)

The whole build (npm ci, the web build, esbuild) is run by hand and in .github/workflows/release.yml; its output is
checked there.
"""
import calendar
import os
import shutil
import subprocess
import sys
import types
import unittest
from unittest import mock

import release_platforms  # noqa: F401  (on Windows it skips this module: no release is built there)
from release_trees import ROOT, scratch, settings, write

from agentcake.detect import lists, lists_recipe
from tools.releasing import build, caddyfile, source
from tools.releasing import project as project_module
from tools.releasing.settings import SETTINGS_FILE, ReleaseError

RELEASE = os.path.join(ROOT, "tools", "release.py")


def release(*args):
    return subprocess.run([sys.executable, "-I", RELEASE, *args], capture_output=True, text=True, encoding="utf-8",
                          cwd=ROOT)


class Refusals(unittest.TestCase):
    def test_a_folder_that_is_not_empty_is_refused_and_left_alone(self):
        out = scratch(self)
        write(out, "older.whl", "an older release\n")
        done = release("build", "--out", out)
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not empty", done.stderr)
        self.assertEqual(os.listdir(out), ["older.whl"])

    def test_a_tag_that_is_not_v_version_is_refused(self):
        out = os.path.join(scratch(self), "dist")
        done = release("build", "--out", out, "--tag", "v0.0.0-not-this")
        self.assertEqual(done.returncode, 1)
        self.assertIn("does not match the version", done.stderr)
        self.assertFalse(os.path.exists(out))


    def test_a_commit_whose_lists_its_list_build_didnt_make_is_refused_before_anything_is_built(self):
        # the commit's lists carry no fingerprint (lists_recipe.py), whatever this checkout's lists carry: the build
        # stops at the lists' checks
        folder = os.path.dirname(settings()["lists"]["names_file"])

        def export(repository, commit, tree):
            for path in (SETTINGS_FILE, *lists_recipe.FILES):  # the release's settings and the list build, as here
                rel = os.path.relpath(path, ROOT)
                os.makedirs(os.path.dirname(os.path.join(tree, rel)), exist_ok=True)
                shutil.copy2(path, os.path.join(tree, rel))
            for name in lists.SNAPSHOT_FILES:
                write(tree, os.path.join(folder, name), '{"built": "2026-12-02"}\n')

        tree, built = os.path.join(scratch(self), "tree"), calendar.timegm((2026, 12, 2, 12, 0, 0))
        with mock.patch.object(source, "export", side_effect=export), \
                mock.patch.object(source, "commit_time", return_value=built), \
                mock.patch.object(project_module, "Project", return_value=types.SimpleNamespace(version="1.2.3")), \
                mock.patch.object(build.bundled_lists, "check_fresh", return_value=0), \
                mock.patch.object(caddyfile, "check") as caddy:
            with self.assertRaisesRegex(ReleaseError, "release.py refresh"):
                build.prepare(ROOT, "HEAD", tree, None, lambda line: None)
        caddy.assert_not_called()

    def test_a_commit_whose_dockerfile_names_no_base_image_digest_is_refused_before_anything_is_built(self):
        """Without the digest, the release folder's image would be built from whatever the tag names that day: not
        the same image twice. The build stops before the local pages are built and says what to run."""
        rule = settings()["base_image"]

        def export(repository, commit, tree):
            rel = os.path.relpath(SETTINGS_FILE, ROOT)
            os.makedirs(os.path.dirname(os.path.join(tree, rel)), exist_ok=True)
            shutil.copy2(SETTINGS_FILE, os.path.join(tree, rel))
            write(tree, rule["file"], f"ARG {rule['arg']}=python:3.14-slim\nFROM ${{{rule['arg']}}}\n")

        tree = os.path.join(scratch(self), "tree")
        with mock.patch.object(source, "export", side_effect=export), \
                mock.patch.object(source, "commit_time", return_value=calendar.timegm((2026, 12, 2, 12, 0, 0))), \
                mock.patch.object(project_module, "Project", return_value=types.SimpleNamespace(version="1.2.3")), \
                mock.patch.object(build.bundled_lists, "check_fresh", return_value=0), \
                mock.patch.object(build.bundled_lists, "check_recipe"), \
                mock.patch.object(caddyfile, "check"), \
                mock.patch.object(build.webapp, "build") as pages:
            with self.assertRaisesRegex(ReleaseError, r"release\.py refresh"):
                build.prepare(ROOT, "HEAD", tree, None, lambda line: None)
        pages.assert_not_called()


class Toolchain(unittest.TestCase):
    def test_a_tool_other_than_the_toolchains_is_pointed_out(self):
        changed = dict(settings(), toolchain={"python": "0.0.1", "node": build.node_version()})
        used, notes = build.toolchain_notes(changed, "0.0.0")
        self.assertEqual(used["esbuild"], "0.0.0")
        self.assertIn("zlib", used)
        self.assertEqual(len(notes), 1)
        self.assertIn("python", notes[0])


if __name__ == "__main__":
    unittest.main()
