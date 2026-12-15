"""tools/releasing/source_image.py: the source image (ghcr.io/tartini-ai/agentcake:<version>-source) holds the source
of the image's parts whose licence asks for it, and SOURCES.md, and nothing else. .github/workflows/image.yml runs two
checks before it pushes anything: `context`, here, on the folder image_sources.py fetch wrote, which the source image
is built from, and `contents` (test_source_image_contents.py), on the source image built from it. Any other file or
folder, a file missing or with other bytes, a link, a SOURCES.md other than the one fetch writes for those files, or
one that names a path of this computer, an e-mail address or a host other than the sources' and the image's own
registry, fails.

    python3 -I -m unittest discover -s tests -p test_source_image.py -v      (from the repository root)

The image's parts, snapshot.debian.org and python.org are stand-ins (image_layouts.py): nothing goes online.
"""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from image_layouts import StandInSnapshot, image
from release_trees import settings

from tools.releasing import image_sources, source_image

NAME = "ghcr.io/example/agentcake:1.0"
OTHER_HOST = "a host other than the sources' and the image's registry"
BASH_ORIG = "bash_5.2.37-2/bash_5.2.37.orig.tar.xz"
DSC = "bash_5.2.37-2/bash_5.2.37-2.dsc"


def fetched(test, listed, name=NAME):
    """A new folder holding what image_sources.py fetch writes for the list, from the stand-ins; its path."""
    folder = tempfile.mkdtemp(prefix="agentcake-source-image-")
    test.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    rules = settings()
    image_sources.fetch_sources(listed, folder, rules, fetch=StandInSnapshot(listed, rules["image_sources"]), name=name)
    return folder


def files_of(folder):
    """{path in the folder, with /: bytes} of every file in it."""
    found = {}
    for parent, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(parent, name)
            with open(path, "rb") as f:
                found[os.path.relpath(path, folder).replace(os.sep, "/")] = f.read()
    return found


def write(folder, name, data=b"more"):
    path = os.path.join(folder, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


class Context(unittest.TestCase):
    def setUp(self):
        self.settings = settings()
        self.listed = image_sources.inventory(image(self), "linux/amd64", self.settings)
        self.folder = fetched(self, self.listed)

    def problems(self, folder=None, lists=None, name=NAME):
        return source_image.context_problems(lists or [self.listed], folder or self.folder, self.settings, name)

    def copy(self):
        """A copy of the folder fetch wrote, to change."""
        folder = os.path.join(tempfile.mkdtemp(prefix="agentcake-source-image-copy-"), "source")
        self.addCleanup(shutil.rmtree, os.path.dirname(folder), ignore_errors=True)
        shutil.copytree(self.folder, folder)
        return folder

    def test_the_folder_fetch_wrote_passes(self):
        self.assertEqual(self.problems(), [])

    def test_any_other_file_or_folder_fails(self):
        """A file of any name anywhere, an empty folder, or the source of a package whose licence asks for none
        (libffi: Expat)."""
        for name in ("notes.txt", ".env", "bash_5.2.37-2/extra.patch", "bash_5.2.37-2/.git/config", "drafts/notes.md",
                     "libffi_3.4.8-2/libffi_3.4.8-2.dsc"):
            with self.subTest(name=name):
                folder = self.copy()
                write(folder, name)
                self.assertIn(f"the folder holds {name}, which is not a source of the image's parts",
                              self.problems(folder))
        folder = self.copy()
        os.mkdir(os.path.join(folder, "empty"))
        self.assertIn("holds the folder empty, which is not a source package's", " ".join(self.problems(folder)))

    def test_a_file_missing_fails(self):
        for name in (BASH_ORIG, DSC, "Python-3.14.9.tar.xz", "SOURCES.md"):
            with self.subTest(name=name):
                folder = self.copy()
                os.remove(os.path.join(folder, *name.split("/")))
                self.assertIn(f"the folder lacks {name}", self.problems(folder))

    def test_a_file_with_other_bytes_fails(self):
        """A source's SHA-256 is the one its .dsc gives (CPython's: the image's PYTHON_SHA256); a .dsc's is the one
        SOURCES.md says, which snapshot.debian.org's file has."""
        for name, said in ((BASH_ORIG, "its .dsc or the image gives"), (DSC, "SOURCES.md says"),
                           ("Python-3.14.9.tar.xz", "its .dsc or the image gives")):
            with self.subTest(name=name):
                folder = self.copy()
                with open(os.path.join(folder, *name.split("/")), "ab") as f:
                    f.write(b"\nmore\n")
                self.assertTrue([p for p in self.problems(folder)
                                 if p.startswith(f"{name} has the SHA-256 ") and p.endswith(f" {said}")])
        folder = self.copy()
        path = os.path.join(folder, *DSC.split("/"))
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.replace("Version: 5.2.37-2\n", "Version: 5.2.37-3\n"))
        self.assertIn(f"{DSC} is not the .dsc of bash 5.2.37-2", self.problems(folder))

    def test_a_link_fails(self):
        """A link to a file or to a folder, and anything else but a file or a folder (a pipe)."""
        for name, make in (("bash_5.2.37-2/link.tar.xz", lambda folder, path: os.symlink(
                               os.path.join(folder, BASH_ORIG), path)),
                           ("bash-link", lambda folder, path: os.symlink(os.path.join(folder, "bash_5.2.37-2"), path)),
                           ("bash_5.2.37-2/pipe", lambda folder, path: os.mkfifo(path))):
            with self.subTest(name=name):
                folder = self.copy()
                try:
                    make(folder, os.path.join(folder, *name.split("/")))
                except (OSError, AttributeError):  # Windows: no right to make links, no pipes in a folder
                    self.skipTest("this computer can't make it")
                self.assertIn(f"the folder holds {name}, which is not a file", self.problems(folder))

    def test_a_sources_md_other_than_the_one_fetch_writes_fails(self):
        for change in (b"\nAn internal note.\n", b""):
            with self.subTest(change=change):
                folder = self.copy()
                path = os.path.join(folder, "SOURCES.md")
                with open(path, "rb") as f:
                    text = f.read()
                with open(path, "wb") as f:
                    f.write(text + change if change else text.replace(b"| bash |", b"| dash |"))
                self.assertIn("SOURCES.md is not the one fetch writes for these files", " ".join(self.problems(folder)))

    def test_a_sources_md_naming_a_path_of_this_computer_or_another_host_fails(self):
        """The release's scan (scan.py: this computer's home folder, the repository, the build folder, the git user),
        and the sources' hosts only: SOURCES.md says where each file came from, and nothing of ours. The problem says
        what it found, not its value, which GitHub's public log would show."""
        home, root = os.path.expanduser("~"), os.path.abspath(source_image.ROOT)
        for name, found, value in ((os.path.join(home, "image.tar"), "this computer's home folder", home),
                                   (os.path.join(root, "image.tar"), "the repository's folder", root),
                                   ("https://example.org/x", OTHER_HOST, "example.org")):
            with self.subTest(name=name):
                if len(value) < self.settings["scan"]["min_chars"]:
                    self.skipTest(f"{found} is shorter than the scan looks for (a home folder like /root)")
                listed = image_sources.inventory(image(self), "linux/amd64", self.settings)
                folder = fetched(self, listed, name=name)
                problems = " ".join(self.problems(folder, [listed], name))
                self.assertIn(f"SOURCES.md names {found}", problems)
                self.assertNotIn(value, problems)
        folder = self.copy()
        with open(os.path.join(folder, "SOURCES.md"), "a", encoding="utf-8", newline="\n") as f:
            f.write(f"Fetched into {folder}.\n")
        problems = " ".join(self.problems(folder))
        self.assertIn("SOURCES.md names the build folder", problems)
        self.assertNotIn(folder, problems)

    def test_sources_md_names_no_host_alone_nor_an_e_mail_address_but_the_images_registry_passes(self):
        """A host is looked for alone too, not only in an address: only the sources' hosts and the registry of the
        image SOURCES.md names (ghcr.io, in ghcr.io/example/agentcake:1.0) pass. Debian's file names, whose versions
        hold words such as deb13u1.dsc after a + or a ~, are not hosts."""
        self.assertEqual(self.problems(), [])
        for text, found, value in (("See notes.example.org/build for the run.", OTHER_HOST, "notes.example"),
                                   ("Ask builder@example.org.", "an e-mail address", "builder"),
                                   ("From https://[x/", "an address this cannot read", "[x")):
            with self.subTest(text=text):
                folder = self.copy()
                with open(os.path.join(folder, "SOURCES.md"), "a", encoding="utf-8", newline="\n") as f:
                    f.write(text + "\n")
                problems = " ".join(self.problems(folder))
                self.assertIn(f"SOURCES.md names {found}", problems)
                self.assertNotIn(value, problems)
        sources = source_image.privacy_problems("| audit | 1:4.0.2-2+deb13u1 | audit_4.0.2-2+deb13u1.dsc, "
                                                "x_1.0+dfsg.orig.tar.xz, y_2~deb13u1.tar.xz |\n", self.folder,
                                                self.settings, NAME, ())
        self.assertEqual(sources, [])

    def test_both_platforms_lists_give_the_sources_of_both(self):
        """linux/arm64's list lacks zlib's package and has one of its own: the folder must hold both's sources."""
        arm64 = json.loads(json.dumps(self.listed))
        arm64["platform"] = "linux/arm64"
        bash = next(p for p in arm64["debian"] if p["package"] == "bash")
        arm64["debian"] = [p for p in arm64["debian"] if p["source"] != "zlib"] + [
            dict(bash, package="libarm1", version="1.0-1", source="armsrc", source_version="1.0-1")]
        both = image_sources.merged([self.listed, arm64])
        folder = fetched(self, both)
        self.assertEqual(self.problems(folder, [self.listed, arm64]), [])
        self.assertIn("lacks armsrc_1.0-1", " ".join(self.problems(self.folder, [self.listed, arm64])))

    def test_context_exits_1_and_names_each_problem(self):
        listing = os.path.join(tempfile.mkdtemp(prefix="agentcake-source-image-list-"), "amd64.json")
        self.addCleanup(shutil.rmtree, os.path.dirname(listing), ignore_errors=True)
        with open(listing, "w", encoding="utf-8") as f:
            json.dump(self.listed, f)
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(source_image.main(["context", listing, self.folder, "--image", NAME]), 0)
        self.assertIn("source_image: the folder holds the sources and SOURCES.md, and nothing else", printed.getvalue())
        folder = self.copy()
        write(folder, "notes.txt")
        os.remove(os.path.join(folder, "Python-3.14.9.tar.xz"))
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(source_image.main(["context", listing, folder, "--image", NAME]), 1)
        for problem in ("the folder holds notes.txt, which is not a source of the image's parts",
                        "the folder lacks Python-3.14.9.tar.xz"):
            self.assertIn(f"source_image: {problem}\n", said.getvalue())


if __name__ == "__main__":
    unittest.main()
