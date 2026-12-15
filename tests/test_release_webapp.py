"""tools/releasing/webapp.py: the web build's commands run in web/, and web/dist is copied into the
package, into the folder agentcake/data/web.json names; a commit without that file cannot have its pages served.
Beside each copied file of a suffix the pages serve (web.json "types") goes its gzipped copy, <file>.gz, when that is
under 95% of its size (release.json web.precompress: level 9), written as GzipFile writes it with no time and no name,
so that its header is the same on every platform and its deflate stream depends on the file and the build's zlib
alone; a .gz the web build itself left is not shipped, and the release stops unless each copy is the gzip of the file
beside it. agentcake/compression.py serves the copies to a browser that accepts gzip; the wheel, the .pyz and the
release folder all carry them.

    python3 -I -m unittest discover -s tests -v      (from the repository root)

npm itself is replaced by a stand-in that writes web/dist (the real build runs in tools/release.py build), with the
third-party notices the real build writes there (tests/test_release_notices.py checks what notices.py refuses).
"""
import gzip
import json
import os
import pathlib
import random
import tarfile
import unittest
import zipfile
import zlib
from unittest import mock

import release_platforms  # noqa: F401  (on Windows it skips this module: no release is built there)
from release_trees import ROOT, make_tree, scratch, settings, write

from tools.releasing import archive, pyz, webapp, wheel
from tools.releasing.project import Project
from tools.releasing.settings import ReleaseError

WEB = settings()["web"]
WEB_JSON = {WEB["settings_file"]: json.dumps({"folders": {"release": "web", "checkout": ["web", "dist"]}, "types": {
    ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".png": "image/png"}}) + "\n"}
SCRIPT = "console.log('a page script, long enough that gzip pays');\n" * 200
HARD = random.Random(20261213).randbytes(20000)  # bytes gzip cannot shorten, the same every run
NEAR = {"near-97.js": HARD + b"a" * 640, "near-90.js": HARD + b"a" * 2300}  # what gzip at level 9 makes of their size
HEADER = bytes.fromhex("1f8b08000000000002ff")  # deflate, no flag, no time, XFL 2 (level 9), OS 255 (unknown)
EPOCH = 1794528000  # 2026-11-12 00:00:00 UTC, a made-up commit time
NOTICES = {WEB["notices"]["settings_file"]: json.dumps({"file": "NOTICES.txt"}),
           WEB["notices"]["lockfile"]: json.dumps({"packages": {"node_modules/made-up-ui": {"version": "1.0.0"}}})}


def stand_in_npm(command, folder, tree):
    """What `npm run build` leaves behind; `npm ci` leaves nothing that is shipped."""
    if command == WEB["commands"][-1]:
        write(folder, "dist/index.html", "<!doctype html>\n")
        write(folder, "dist/assets/app-1a2b3c.js", "console.log(1)\n")
        write(folder, "dist/NOTICES.txt", "NOTICES\n\n  made-up-ui 1.0.0 (MIT)\n\n" + "=" * 80
              + "\nmade-up-ui 1.0.0\nLicense: MIT\n\n----- LICENSE -----\n\nMIT License\n")


class Build(unittest.TestCase):
    def test_the_commands_run_in_web_and_dist_goes_into_the_package(self):
        tree = make_tree(self, {**WEB_JSON, **NOTICES, "web/package.json": "{}\n"})
        with mock.patch("tools.releasing.commands.run", side_effect=stand_in_npm) as run:
            target = webapp.build(tree, settings())
        self.assertEqual([call.args[0] for call in run.call_args_list], WEB["commands"])
        self.assertTrue(all(call.args[1] == os.path.join(tree, "web") for call in run.call_args_list))
        self.assertEqual(target, os.path.join(tree, "agentcake", "web"))
        self.assertTrue(os.path.isfile(os.path.join(target, "assets", "app-1a2b3c.js")))
        self.assertTrue(os.path.isfile(os.path.join(target, "NOTICES.txt")))

    def test_a_build_that_wrote_no_notices_stops_the_release(self):
        tree = make_tree(self, {**WEB_JSON, **NOTICES, "web/package.json": "{}\n"})

        def without_notices(command, folder, tree):
            stand_in_npm(command, folder, tree)
            if command == WEB["commands"][-1]:
                os.remove(os.path.join(folder, "dist", "NOTICES.txt"))

        with mock.patch("tools.releasing.commands.run", side_effect=without_notices), \
                self.assertRaisesRegex(ReleaseError, "the compiled pages have no NOTICES.txt"):
            webapp.build(tree, settings())

    def test_each_served_file_gets_its_gzipped_copy_when_that_pays(self):
        """The script compresses well: its copy is a level 9 deflate stream behind a header with no time and no name.
        A file gzip makes 97% of its size gets no copy, one it makes 90% does. index.html is 16 bytes, which gzip makes
        larger; a PNG's bytes do not compress; NOTICES.txt and a source map are no files the pages serve. None of these
        gets a copy."""
        self.assertEqual((WEB["precompress"]["level"], WEB["precompress"]["keep_below"]), (9, 0.95))
        for name, data in NEAR.items():
            share = len(gzip.compress(data, 9, mtime=0)) / len(data)
            self.assertTrue(0.96 < share < 0.98 if name == "near-97.js" else 0.89 < share < 0.91, (name, share))
        target = self.build_pages()
        copy = pathlib.Path(target, "assets", "app-1a2b3c.js.gz").read_bytes()
        stream = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
        self.assertEqual(copy[:10], HEADER)
        self.assertEqual(copy[10:-8], stream.compress(SCRIPT.encode()) + stream.flush())
        self.assertEqual(gzip.decompress(copy), SCRIPT.encode())
        near = pathlib.Path(target, "assets", "near-90.js.gz").read_bytes()
        self.assertEqual(gzip.decompress(near), NEAR["near-90.js"])
        for name in ("index.html.gz", "assets/photo-9f8e.png.gz", "NOTICES.txt.gz", "assets/app-1a2b3c.js.map.gz",
                     "assets/near-97.js.gz"):
            self.assertFalse(os.path.exists(os.path.join(target, name)), name)

    def test_a_gz_the_web_build_left_is_not_shipped(self):
        """Every copy is this build's: one the web build wrote beside a file is replaced, one beside no file goes."""
        left = {"dist/assets/app-1a2b3c.js.gz": b"an older copy", "dist/assets/gone.js.gz": b"x"}
        target = self.build_pages(left)
        self.assertEqual(gzip.decompress(pathlib.Path(target, "assets", "app-1a2b3c.js.gz").read_bytes()),
                         SCRIPT.encode())
        self.assertFalse(os.path.exists(os.path.join(target, "assets", "gone.js.gz")))

    def test_a_second_build_at_another_time_writes_the_same_copies(self):
        with mock.patch("time.time", return_value=1797000000.0):
            first = pathlib.Path(self.build_pages(), "assets", "app-1a2b3c.js.gz").read_bytes()
        with mock.patch("time.time", return_value=1797000061.0):
            again = pathlib.Path(self.build_pages(), "assets", "app-1a2b3c.js.gz").read_bytes()
        self.assertEqual(again, first)

    def test_a_copy_that_is_not_its_files_gzip_or_has_no_file_stops_the_release(self):
        """By name: a copy of another file, one that is no gzip at all, and one cut short alike."""
        folder = scratch(self)
        write(folder, "assets/app.js", SCRIPT)
        good = gzip.compress(SCRIPT.encode(), 9, mtime=0)
        pathlib.Path(folder, "assets", "app.js.gz").write_bytes(good)
        webapp.check_copies(folder)
        for copy in (gzip.compress(b"another script", mtime=0), b"an older copy", good[:-8]):
            with self.subTest(copy=copy[:4]):
                pathlib.Path(folder, "assets", "app.js.gz").write_bytes(copy)
                with self.assertRaisesRegex(ReleaseError, "app.js.gz is not the gzip of the file beside it"):
                    webapp.check_copies(folder)
        os.remove(os.path.join(folder, "assets", "app.js"))
        with self.assertRaisesRegex(ReleaseError, "app.js.gz has no file beside it"):
            webapp.check_copies(folder)

    def build_pages(self, left=None):
        """webapp.build of a tree whose pages hold a long script, its source map, two files gzip shortens a little and
        a PNG beside what stand_in_npm writes, and whatever left gives (path in web/: bytes)."""
        tree = make_tree(self, {**WEB_JSON, **NOTICES, "web/package.json": "{}\n"})

        def pages(command, folder, tree):
            stand_in_npm(command, folder, tree)
            if command == WEB["commands"][-1]:
                write(folder, "dist/assets/app-1a2b3c.js", SCRIPT)
                write(folder, "dist/assets/app-1a2b3c.js.map", json.dumps({"mappings": SCRIPT}))
                pathlib.Path(folder, "dist", "assets", "photo-9f8e.png").write_bytes(os.urandom(4096))
                written = {**{f"dist/assets/{name}": data for name, data in NEAR.items()}, **(left or {})}
                for name, data in written.items():
                    pathlib.Path(folder, name).write_bytes(data)

        with mock.patch("tools.releasing.commands.run", side_effect=pages):
            return webapp.build(tree, settings())

    def test_a_commit_without_web_json_stops_the_release_before_npm_runs(self):
        tree = make_tree(self, {"web/package.json": "{}\n"})
        with mock.patch("tools.releasing.commands.run") as run, self.assertRaisesRegex(ReleaseError, "web.json"):
            webapp.build(tree, settings())
        run.assert_not_called()


class Shipped(unittest.TestCase):
    """The wheel, the .pyz and the release folder carry the copies: each takes every file of the package
    (project.package_files), and release.json "package_files" leaves no .gz out."""

    def test_the_wheel_the_pyz_and_the_release_folder_carry_the_copies(self):
        name, copy = "agentcake/web/assets/app-1a2b3c.js.gz", gzip.compress(SCRIPT.encode(), 9, mtime=0)
        bootstrap = settings()["pyz"]["bootstrap"]
        tree = make_tree(self, {"agentcake/web/assets/app-1a2b3c.js": SCRIPT,
                                bootstrap: pathlib.Path(ROOT, bootstrap).read_text(encoding="utf-8")})
        pathlib.Path(tree, name).write_bytes(copy)
        project, out = Project(tree, settings()), scratch(self)
        wheel_path = wheel.build(project, out, EPOCH, settings())
        with zipfile.ZipFile(wheel_path) as built:
            self.assertEqual(built.read(name), copy)
        with zipfile.ZipFile(pyz.build(project, out, EPOCH, settings())) as built:
            self.assertEqual(built.read(name), copy)
        with tarfile.open(archive.build(project, out, EPOCH, settings(), wheel_path)) as built:
            self.assertEqual(built.extractfile(f"{project.sdist_base()}/{name}").read(), copy)


if __name__ == "__main__":
    unittest.main()
