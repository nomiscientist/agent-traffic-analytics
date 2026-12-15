"""tools/releasing/image_sources.py's fetch: the source of the Debian packages whose licence asks for it, at their exact
versions, from snapshot.debian.org, and CPython's from python.org.

    python3 -I -m unittest discover -s tests -p test_image_sources_fetch.py -v      (from the repository root)

snapshot.debian.org and python.org are stand-ins (image_layouts.py): nothing goes online. A source package's files are
written only once each matches the SHA-1 snapshot names, the .dsc names the package and version asked for, and each
file it names is listed and has the SHA-256 it gives (a file the .dsc doesn't name is left out); nothing a list or
snapshot names is written outside the folder. fetch takes the list of each of the image's platforms and downloads each
source package once. The requests themselves go to a stand-in on 127.0.0.1 (test_downloads.py's), which redirects
elsewhere or ends its answers early.
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from image_layouts import PYTHON_SHA256, StandInSnapshot, image
from release_trees import settings
from test_downloads import BODY, LOOPBACK, CutShort, Redirects

from tools.releasing import image_sources
from tools.releasing.settings import ReleaseError

BASH = ("bash", "5.2.37-2")
BASH_ORIG = "bash_5.2.37.orig.tar.xz"
BASH_DEBIAN = "bash_5.2.37-2.debian.tar.xz"


class Fetch(unittest.TestCase):
    def setUp(self):
        self.settings = settings()
        self.listed = image_sources.inventory(image(self), "linux/amd64", self.settings)
        self.folder = tempfile.mkdtemp(prefix="agentcake-image-sources-out-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.snapshot = StandInSnapshot(self.listed, self.settings["image_sources"])

    def fetch(self, **options):
        return image_sources.fetch_sources(self.listed, self.folder, self.settings, fetch=self.snapshot, **options)

    def refused(self, pattern):
        """fetch fails with a ReleaseError, having written nothing."""
        with self.assertRaisesRegex(ReleaseError, pattern):
            self.fetch()
        self.assertEqual(os.listdir(self.folder), [])

    def relist(self, files, dsc_names=None, **dsc):
        """bash at snapshot: files, and a .dsc naming dsc_names' files (files when None), written with dsc's
        version= or checksums= in place of its own."""
        source, version = dsc.pop("source", BASH[0]), dsc.pop("version", BASH[1])
        named = files if dsc_names is None else dsc_names
        self.snapshot.packages[BASH] = {}
        for name, data in dict(files, **{"bash_5.2.37-2.dsc": StandInSnapshot.dsc(source, version, named, **dsc)
                                         .encode()}).items():
            self.snapshot.add(*BASH, name, data)

    def test_it_downloads_each_source_package_a_licence_asks_for_and_cpython_checked_and_says_where_from(self):
        written, total = self.fetch()
        names = sorted(os.path.relpath(path, self.folder).replace(os.sep, "/") for path in written)
        self.assertEqual(names, ["Python-3.14.9.tar.xz", "bash_5.2.37-2/bash_5.2.37-2.dsc",
                                 "bash_5.2.37-2/bash_5.2.37.orig.tar.xz", "gcc-14_14.2.0-19/gcc-14_14.2.0-19.dsc",
                                 "gcc-14_14.2.0-19/gcc-14_14.2.0.orig.tar.xz", "readline_8.2-6/readline_8.2-6.dsc",
                                 "readline_8.2-6/readline_8.2.orig.tar.xz",
                                 "zlib_1.3.dfsg+really1.3.1-1/zlib_1.3.dfsg+really1.3.1-1.dsc",
                                 "zlib_1.3.dfsg+really1.3.1-1/zlib_1.3.dfsg+really1.3.1.orig.tar.xz"])
        self.assertFalse(any("libffi" in url for url in self.snapshot.asked))  # Expat asks for no source
        with open(os.path.join(self.folder, "readline_8.2-6", "readline_8.2.orig.tar.xz"), "rb") as f:
            self.assertEqual(f.read(), b"readline source")
        with open(os.path.join(self.folder, "SOURCES.md"), encoding="utf-8") as f:
            sources = f.read()
        self.assertIn("| readline | 8.2-6 | readline_8.2-6.dsc, readline_8.2.orig.tar.xz |", sources)
        self.assertIn(f"sha256 {PYTHON_SHA256}", sources)
        fetched = [data for (source, _), files in self.snapshot.packages.items() if source != "libffi"
                   for data in files.values()]
        self.assertEqual(total, sum(len(data) for data in fetched))

    def test_sources_md_lists_every_file_with_its_sha256_and_the_address_it_came_from(self):
        """Each file the folder holds, by its path there, with its SHA-256 and the address it was downloaded from: a
        Debian source package's file is snapshot.debian.org's /file/<its SHA-1>, CPython's source python.org's. The
        heading names the image as given."""
        written, _ = self.fetch(name="ghcr.io/example/agentcake:1.0")
        with open(os.path.join(self.folder, "SOURCES.md"), encoding="utf-8") as f:
            sources = f.read()
        self.assertEqual(sources.split("\n", 1)[0], "# The source of what ghcr.io/example/agentcake:1.0 (linux/amd64) "
                                                    "holds")
        rules, rows = self.settings["image_sources"], []
        for name in sorted(os.path.relpath(path, self.folder).replace(os.sep, "/") for path in written):
            with open(os.path.join(self.folder, *name.split("/")), "rb") as f:
                data = f.read()
            address = (rules["python_source"].format(folder="3.14.9", version="3.14.9") if "/" not in name
                       else rules["snapshot_file"].format(sha1=hashlib.sha1(data).hexdigest()))
            rows.append(f"| {name} | {hashlib.sha256(data).hexdigest()} | {address} |")
        self.assertEqual([line for line in sources.splitlines() if re.match(r"\| \S+ \| [0-9a-f]{64} \| ", line)], rows)
        self.assertEqual(len(rows), 9)

    def test_sizes_downloads_only_the_lists_of_files(self):
        written, total = self.fetch(sizes_only=True)
        self.assertEqual(written, [])
        self.assertGreater(total, 0)
        self.assertTrue(all("/srcfiles" in url for url in self.snapshot.asked))
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_file_whose_bytes_do_not_match_its_hash_is_refused(self):
        first = next(iter(self.snapshot.files))
        self.snapshot.files[first] = b"changed on the way"
        self.refused("sha1")

    def test_a_source_file_whose_bytes_are_not_the_ones_the_dsc_names_is_refused(self):
        self.relist({BASH_ORIG: b"other bash source"}, dsc_names={BASH_ORIG: b"bash source"})
        self.refused("sha256")

    def test_a_file_snapshot_lists_that_the_dsc_does_not_name_is_left_out(self):
        """As debianutils 5.23.2's git bundle (debianutils_5.23.2.git.tar.xz), which its dgit upload added: the source
        package is its .dsc and the files the .dsc names."""
        self.snapshot.add(*BASH, BASH_DEBIAN, b"the git history")  # its SHA-1 matches, but the .dsc doesn't name it
        written, total = self.fetch()
        self.assertNotIn(os.path.join(self.folder, "bash_5.2.37-2", BASH_DEBIAN), written)
        self.assertNotIn(self.settings["image_sources"]["snapshot_file"].format(
            sha1=hashlib.sha1(b"the git history").hexdigest()), self.snapshot.asked)
        self.assertEqual(sorted(os.listdir(os.path.join(self.folder, "bash_5.2.37-2"))),
                         ["bash_5.2.37-2.dsc", BASH_ORIG])
        with open(os.path.join(self.folder, "SOURCES.md"), encoding="utf-8") as f:
            self.assertIn("| bash | 5.2.37-2 | bash_5.2.37-2.dsc, bash_5.2.37.orig.tar.xz |", f.read())
        self.assertEqual(total, sum(os.path.getsize(path) for path in written if "Python-" not in path))

    def test_a_file_the_dsc_names_that_snapshot_does_not_list_is_refused(self):
        self.relist({BASH_ORIG: b"bash source"}, dsc_names={BASH_ORIG: b"bash source", BASH_DEBIAN: b"packaging"})
        self.refused(rf"bash_5\.2\.37-2\.dsc names {BASH_DEBIAN}, which snapshot\.debian\.org does not list")

    def test_a_dsc_without_sha256_sums_is_refused(self):
        self.relist({BASH_ORIG: b"bash source"}, checksums="Checksums-Sha1")
        self.refused("bash_5.2.37-2.dsc has no Checksums-Sha256")

    def test_the_dsc_of_another_source_package_or_version_is_refused(self):
        for dsc in ({"version": "5.2.37-3"}, {"source": "dash"}):
            with self.subTest(**dsc):
                self.relist({BASH_ORIG: b"bash source"}, **dsc)
                self.refused(r"bash_5\.2\.37-2\.dsc is the \.dsc of .*, not bash 5\.2\.37-2")

    def test_the_name_snapshot_lists_in_the_source_packages_own_folder_is_the_one_used(self):
        orig = hashlib.sha1(b"bash source").hexdigest()
        self.snapshot.extra_info[orig] = [{"name": "dash_0.5.12.orig.tar.xz", "size": 11, "archive_name": "debian",
                                           "path": "/pool/main/d/dash"}]
        written, _ = self.fetch()
        self.assertIn(os.path.join(self.folder, "bash_5.2.37-2", BASH_ORIG), written)
        self.assertFalse(any("dash" in path for path in written))

    def test_a_file_name_that_would_leave_the_folder_is_refused(self):
        for name in ("../outside.tar.xz", "/tmp/outside.tar.xz", ".hidden.tar.xz"):
            with self.subTest(name=name):
                self.relist({BASH_ORIG: b"bash source", name: b"outside"})
                self.refused(f"lists a file named {re.escape(repr(name))}")
        self.assertFalse(os.path.exists(os.path.join(os.path.dirname(self.folder), "outside.tar.xz")))

    def test_a_source_package_version_or_cpython_version_that_names_no_release_is_refused(self):
        bash = next(p for p in self.listed["debian"] if p["package"] == "bash")
        for field, value in (("source", "../bash"), ("source_version", "5.2/../../x"), ("source", "Bash")):
            with self.subTest(**{field: value}):
                kept, bash[field] = bash[field], value
                self.refused("is not a Debian source package's name and version")
                bash[field] = kept
        self.listed["python"]["version"] = "3.14.9/../../x"
        self.refused("is not a version of CPython")

    def test_cpythons_pre_release_comes_from_the_folder_of_its_final_version(self):
        self.listed["python"]["version"] = self.snapshot.python = "3.15.0rc1"
        written, _ = self.fetch()
        self.assertIn(os.path.join(self.folder, "Python-3.15.0rc1.tar.xz"), written)
        self.assertIn("https://www.python.org/ftp/python/3.15.0/Python-3.15.0rc1.tar.xz", self.snapshot.asked)

    def test_cpython_whose_hash_is_not_the_images_is_refused(self):
        self.listed["python"]["source_sha256"] = "0" * 64
        with self.assertRaisesRegex(ReleaseError, "Python-3.14.9.tar.xz"):
            self.fetch()


class Platforms(unittest.TestCase):
    """The lists of the image's two platforms, fetched together: linux/arm64's lacks zlib's package and has one of its
    own, built from a source package of its own."""

    def setUp(self):
        self.settings = settings()
        self.amd64 = image_sources.inventory(image(self), "linux/amd64", self.settings)
        self.arm64 = json.loads(json.dumps(self.amd64))
        bash = next(p for p in self.arm64["debian"] if p["package"] == "bash")
        self.arm64["platform"] = "linux/arm64"
        self.arm64["debian"] = [p for p in self.arm64["debian"] if p["source"] != "zlib"] + [
            dict(bash, package="libarm1", version="1.0-1", source="armsrc", source_version="1.0-1")]
        self.folder = tempfile.mkdtemp(prefix="agentcake-image-sources-out-")
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def fetched(self, written):
        return sorted({os.path.relpath(os.path.dirname(path), self.folder) for path in written} - {"."})

    def test_the_lists_of_both_platforms_give_each_source_package_once(self):
        both = image_sources.merged([self.amd64, self.arm64])
        snapshot = StandInSnapshot(both, self.settings["image_sources"])
        written, _ = image_sources.fetch_sources(both, self.folder, self.settings, fetch=snapshot)
        self.assertEqual(self.fetched(written), ["armsrc_1.0-1", "bash_5.2.37-2", "gcc-14_14.2.0-19", "readline_8.2-6",
                                                 "zlib_1.3.dfsg+really1.3.1-1"])
        lists = [url for url in snapshot.asked if "/srcfiles" in url]
        self.assertEqual(len(lists), len(set(lists)))
        with open(os.path.join(self.folder, "SOURCES.md"), encoding="utf-8") as f:
            self.assertEqual(f.readline(), "# The source of what image.tar (linux/amd64, linux/arm64) holds\n")

    def test_lists_of_two_cpython_builds_are_refused(self):
        self.arm64["python"]["version"] = "3.14.8"
        with self.assertRaisesRegex(ReleaseError, "CPython 3.14.9 and 3.14.8"):
            image_sources.merged([self.amd64, self.arm64])

    def test_fetch_takes_the_list_of_each_platform_then_the_folder(self):
        paths = []
        for listed in (self.amd64, self.arm64):
            paths.append(os.path.join(tempfile.mkdtemp(prefix="agentcake-image-sources-list-"), "list.json"))
            self.addCleanup(shutil.rmtree, os.path.dirname(paths[-1]), ignore_errors=True)
            with open(paths[-1], "w", encoding="utf-8") as f:
                json.dump(listed, f)
        snapshot = StandInSnapshot(image_sources.merged([self.amd64, self.arm64]), self.settings["image_sources"])
        with mock.patch.object(image_sources, "_get", lambda url, timeout_s: snapshot(url)), \
                mock.patch("sys.stdout"):
            self.assertEqual(image_sources.main(["fetch", *paths, self.folder, "--image", "ghcr.io/example/x:1"]), 0)
        self.assertIn("armsrc_1.0-1", os.listdir(self.folder))
        self.assertIn("zlib_1.3.dfsg+really1.3.1-1", os.listdir(self.folder))
        with open(os.path.join(self.folder, "SOURCES.md"), encoding="utf-8") as f:
            self.assertEqual(f.readline(),
                             "# The source of what ghcr.io/example/x:1 (linux/amd64, linux/arm64) holds\n")


class Network(unittest.TestCase):
    """The downloads: urllib's, except that a redirect is followed only on the host asked and to HTTPS, and that a
    body cut short fails, each a ReleaseError that names what could not be read (agentcake/downloads.py)."""

    def test_an_answer_gives_its_body(self):
        stand_in = Redirects()
        self.addCleanup(stand_in.close)
        self.assertEqual(image_sources._get(stand_in.base + "/same", 5), BODY)

    def test_a_redirect_to_another_host_is_refused_before_anything_is_asked_there(self):
        stand_in = Redirects()
        self.addCleanup(stand_in.close)
        with self.assertRaisesRegex(ReleaseError, f"cannot read {re.escape(stand_in.base)}/elsewhere"):
            image_sources._get(stand_in.base + "/elsewhere", 5)
        self.assertEqual(stand_in.asked, [(LOOPBACK, "/elsewhere")])

    def test_a_body_cut_short_is_refused(self):
        stand_in = CutShort()
        self.addCleanup(stand_in.close)
        for path in ("/length", "/chunked"):
            with self.subTest(path=path), self.assertRaisesRegex(ReleaseError, f"cannot read .*{path}"):
                image_sources._get(stand_in.base + path, 5)


if __name__ == "__main__":
    unittest.main()
