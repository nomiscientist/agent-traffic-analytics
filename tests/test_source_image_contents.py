"""tools/releasing/source_image.py contents: the source image built from the folder image_sources.py fetch wrote, an
OCI layout tar (`docker buildx build --output type=oci`), holds that folder's files under release.json's
"image_sources" "image_folder", each once, and nothing else, on each platform: image.yml runs it before it pushes
anything. An image whose digest is not the one buildx built, a blob that does not hash to its name, an index that does
not list each platform once, a path held twice, a link or a deletion, a layer with more than its tar (a gzip header's
name, data after its gzip stream or its tar, more than zeros after a file), a PAX record beyond a file's own, or an
owner other than root, fails.

    python3 -I -m unittest discover -s tests -p test_source_image_contents.py -v      (from the repository root)

The image's parts, snapshot.debian.org and python.org are stand-ins (image_layouts.py): nothing goes online.
"""
import contextlib
import gzip
import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import unittest

from image_layouts import image, layout, tar_bytes
from release_trees import settings
from test_source_image import BASH_ORIG, fetched, files_of

from tools.releasing import image_sources, source_image


def layer(entries, pax=None, after=b""):
    """A gzip-compressed layer of (name, type, bytes[, PAX records]) entries: tarfile.DIRTYPE, REGTYPE or SYMTYPE
    (bytes: the link's target); pax: a global PAX header's records; after: bytes after the tar's end."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w", format=tarfile.PAX_FORMAT, pax_headers=pax) as tar:
        for name, kind, data, *records in entries:
            info = tarfile.TarInfo(name)
            info.type = kind
            info.pax_headers = records[0] if records else {}
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                info.linkname = data.decode()
            elif kind == tarfile.REGTYPE:
                info.size = len(data)
            tar.addfile(info, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
    return gzip.compress(out.getvalue() + after, mtime=0)


def top_digest(path):
    """The digest index.json names: the index buildx's metadata file gives as containerimage.digest."""
    with tarfile.open(path) as tar:
        return json.load(tar.extractfile("index.json"))["manifests"][0]["digest"]


def rewritten(test, path, change):
    """A copy of the OCI layout tar at path, its files ({name: bytes}) changed by change(files); its path."""
    with tarfile.open(path) as tar:
        files = {member.name: tar.extractfile(member).read() for member in tar.getmembers() if member.isfile()}
    change(files)
    folder = tempfile.mkdtemp(prefix="agentcake-source-image-layout-")
    test.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    out = os.path.join(folder, "image.tar")
    with open(out, "wb") as f:
        f.write(tar_bytes(files, compress=False))
    return out


def with_index(files, change):
    """The layout's files with its index's manifests changed by change(manifests), the index stored under its new
    digest and index.json naming it."""
    top = json.loads(files["index.json"])
    index = json.loads(files["blobs/" + top["manifests"][0]["digest"].replace(":", "/")])
    index["manifests"] = change(index["manifests"])
    data = json.dumps(index).encode()
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    files["blobs/" + digest.replace(":", "/")] = data
    top["manifests"][0]["digest"] = digest
    files["index.json"] = json.dumps(top).encode()


class Contents(unittest.TestCase):
    """The source image as BuildKit builds it from the folder (`FROM scratch`, `COPY . /<folder>/`): a layer of the
    folders and files under release.json's "image_sources" "image_folder", the same for each platform."""

    def setUp(self):
        self.settings = settings()
        self.listed = image_sources.inventory(image(self), "linux/amd64", self.settings)
        self.folder = fetched(self, self.listed)
        self.inside = self.settings["image_sources"]["image_folder"]
        self.files = files_of(self.folder)

    def entries(self, files=None):
        """The layer's entries: its folders, then its files (in any order: the check doesn't depend on it)."""
        files = self.files if files is None else files
        folders = sorted({self.inside} | {f"{self.inside}/{name.rsplit('/', 1)[0]}" for name in files if "/" in name})
        return ([(name + "/", tarfile.DIRTYPE, b"") for name in folders] +
                [(f"{self.inside}/{name}", tarfile.REGTYPE, data) for name, data in sorted(files.items())])

    def problems(self, layers, digest=None, **options):
        path = layout(self, layers, **options)
        return self.check(path, digest)

    def check(self, path, digest=None):
        """contents' problems for the layout at path, given the digest buildx would report (index.json's)."""
        return source_image.contents_problems(path, self.folder, self.settings, digest or top_digest(path))

    def test_an_image_of_exactly_the_folder_passes(self):
        self.assertEqual(self.problems([layer(self.entries())]), [])
        self.assertEqual(self.problems([{f"{self.inside}/{name}": data for name, data in self.files.items()}]), [])

    def test_any_other_file_or_folder_fails_on_each_platform(self):
        """In a gzip-compressed layer or in a tar as it is."""
        for extra in (("etc/passwd", tarfile.REGTYPE, b"root"), (f"{self.inside}/notes.txt", tarfile.REGTYPE, b"x"),
                      (f"{self.inside}/bash_5.2.37-2/.env", tarfile.REGTYPE, b"x"), ("root/", tarfile.DIRTYPE, b"")):
            for compressed in (True, False):
                with self.subTest(extra=extra[0], compressed=compressed):
                    blob = layer(self.entries() + [extra])
                    problems = self.problems([blob if compressed else gzip.decompress(blob)])
                    for platform in ("linux/amd64", "linux/arm64"):
                        self.assertIn(f"{platform}: holds /{extra[0].rstrip('/')}, which the folder does not",
                                      " ".join(problems))

    def test_each_platforms_own_layers_are_checked(self):
        """Each platform's manifest names its own layers: a file only linux/arm64's image holds fails there alone."""
        problems = self.problems({"amd64": [layer(self.entries())],
                                  "arm64": [layer(self.entries()), layer([("etc/passwd", tarfile.REGTYPE, b"root")])]})
        self.assertIn("linux/arm64: holds /etc/passwd, which the folder does not", problems)
        self.assertEqual([problem for problem in problems if problem.startswith("linux/amd64")], [])

    def test_a_file_missing_or_with_other_bytes_fails(self):
        missing = {name: data for name, data in self.files.items() if name != BASH_ORIG}
        self.assertIn(f"linux/amd64: lacks /{self.inside}/{BASH_ORIG}", " ".join(self.problems([layer(
            self.entries(missing))])))
        changed = dict(self.files, **{BASH_ORIG: b"other bytes"})
        self.assertIn(f"linux/arm64: /{self.inside}/{BASH_ORIG} has other bytes than the folder's", " ".join(
            self.problems([layer(self.entries(changed))])))

    def test_a_link_or_a_deletion_fails(self):
        for extra in ((f"{self.inside}/link", tarfile.SYMTYPE, b"/etc/passwd"),
                      (f"{self.inside}/hard", tarfile.LNKTYPE, f"{self.inside}/SOURCES.md".encode()),
                      (f"{self.inside}/.wh.SOURCES.md", tarfile.REGTYPE, b"")):
            with self.subTest(extra=extra[0]):
                self.assertIn(f"linux/amd64: holds /{extra[0]}, which the folder does not", " ".join(
                    self.problems([layer(self.entries() + [extra])])))

    def test_every_entry_of_every_layer_is_checked_not_only_the_last_one_of_a_path(self):
        """A path held twice on one platform fails, whether a later layer covers it or one layer holds it twice: the
        covered bytes are in the image's blobs all the same."""
        changed = dict(self.files, **{BASH_ORIG: b"other bytes"})
        bash = [entry for entry in self.entries() if entry[0].endswith(BASH_ORIG)]
        for layers in ([layer(self.entries(changed)), layer(self.entries())],
                       [layer(self.entries(changed) + bash)]):
            with self.subTest(layers=len(layers)):
                problems = " ".join(self.problems(layers))
                self.assertIn(f"linux/amd64: holds /{self.inside}/{BASH_ORIG} twice", problems)
                self.assertIn(f"linux/amd64: /{self.inside}/{BASH_ORIG} has other bytes than the folder's", problems)

    def test_the_image_is_the_one_whose_digest_buildx_reports_and_each_blob_hashes_to_its_name(self):
        """index.json must name the digest buildx reports, and that index alone; the index, each manifest and each
        layer must hash to the digest that names them."""
        path = layout(self, [layer(self.entries())])
        other = "sha256:" + "0" * 64
        self.assertIn(f"index.json names {top_digest(path)}, not {other}", " ".join(self.check(path, other)))
        twice = rewritten(self, path, lambda files: files.update(
            {"index.json": json.dumps({"manifests": json.loads(files["index.json"])["manifests"] * 2}).encode()}))
        self.assertIn("index.json names 2 images, not one", " ".join(self.check(twice)))

        def other_bytes(kind):
            def change(files):
                for name, data in files.items():
                    if name.startswith("blobs/") and (data[:2] == b"\x1f\x8b") == (kind == "layer") and (
                            kind != "manifest" or b'"layers"' in data):
                        files[name] = gzip.compress(gzip.decompress(data), mtime=1) if kind == "layer" else data + b" "
                        return
            return change
        for kind in ("layer", "manifest"):
            with self.subTest(kind=kind):
                self.assertIn("which does not hash to its name", " ".join(self.check(rewritten(self, path,
                                                                                               other_bytes(kind)))))

    def test_the_index_lists_each_platform_once(self):
        path = rewritten(self, layout(self, [layer(self.entries())]), lambda files: with_index(
            files, lambda manifests: manifests + manifests[:1]))
        self.assertIn("is not an image of linux/amd64 and linux/arm64, once each", " ".join(self.check(path)))

    def test_a_layer_with_more_than_its_tar_or_with_pax_records_beyond_a_files_own_fails(self):
        """Bytes after the tar's end, a global PAX header, and a file's PAX records other than its own name, size,
        owner and times (a comment, an extended attribute) are in the pushed blob: each fails."""
        sources_md = f"{self.inside}/SOURCES.md"
        for layers, found in (([layer(self.entries(), after=b"hidden")], "has data after its tar's end"),
                              ([layer(self.entries(), pax={"comment": "hidden"})], "has a global PAX header"),
                              ([layer([e + ({"comment": "hidden"},) if e[0] == sources_md else e
                                       for e in self.entries()])], f"/{sources_md} has the PAX record comment"),
                              ([layer([e + ({"SCHILY.xattr.user.note": "hidden"},) if e[0] == sources_md else e
                                       for e in self.entries()])],
                               f"/{sources_md} has the PAX record SCHILY.xattr.user.note")):
            with self.subTest(found=found):
                self.assertIn(found, " ".join(self.problems(layers)))

    def test_a_layers_gzip_stream_is_one_member_whose_header_holds_no_name_comment_or_extra_field(self):
        """Python's gzip reader skips a header's name and comment, and reads a second member as more of the first:
        bytes there are in the pushed blob all the same."""
        raw = gzip.decompress(layer(self.entries()))
        named = io.BytesIO()
        with gzip.GzipFile(filename="notes.txt", mode="wb", fileobj=named, mtime=0) as f:
            f.write(raw)
        for blob, found in ((named.getvalue(), "gzip header holds a name, a comment or an extra field"),
                            (layer(self.entries()) + b"hidden", "has data after its gzip stream"),
                            (layer(self.entries()) + gzip.compress(b"", mtime=0), "has data after its gzip stream"),
                            (layer(self.entries())[:-12], "ends inside its gzip stream")):
            with self.subTest(found=found):
                self.assertIn(found, " ".join(self.problems([blob])))
        self.assertEqual(self.problems([raw]), [])  # a layer may be an uncompressed tar

    def test_a_files_padding_holds_zeros_and_its_owner_is_root(self):
        """The bytes between a file's end and the tar's next block, which tarfile skips, must be zeros; each entry's
        owner is root (COPY's), its name not printed, which GitHub's public log would show."""
        sources_md = f"{self.inside}/SOURCES.md"
        data = self.files["SOURCES.md"]
        self.assertTrue(len(data) % tarfile.BLOCKSIZE)
        raw = bytearray(gzip.decompress(layer(self.entries())))
        raw[raw.index(data) + len(data)] = ord("x")
        self.assertIn(f"/{sources_md} has more than zeros after its bytes",
                      " ".join(self.problems([gzip.compress(bytes(raw), mtime=0)])))
        for records in ({"uname": "builder"}, {"gname": "builder"}, {"uid": "1000"}, {"gid": "1000"}):
            with self.subTest(records=records):
                problems = " ".join(self.problems([layer([e + (records,) if e[0] == sources_md else e
                                                          for e in self.entries()])]))
                self.assertIn(f"/{sources_md} has an owner other than root", problems)
                self.assertNotIn("builder", problems)

    def test_names_with_a_dot_or_a_slash_first_are_the_same_paths(self):
        """Some writers name a layer's root ./ and each entry ./<path>, or /./<path>: the same paths, which pass."""
        entries = self.entries()
        for named in ([("./", tarfile.DIRTYPE, b"")] + [("./" + name, *rest) for name, *rest in entries],
                      [("/./" + name, *rest) for name, *rest in entries]):
            with self.subTest(first=named[0][0]):
                self.assertEqual(self.problems([layer(named)]), [])

    def test_a_malformed_layout_is_a_problem_not_a_traceback(self):
        path = layout(self, [layer(self.entries())])
        not_objects = rewritten(self, path, lambda files: with_index(files, lambda manifests: ["x"] * 2))
        platform_text = rewritten(self, path, lambda files: with_index(
            files, lambda manifests: [dict(m, platform="linux/amd64") for m in manifests]))
        corrupt = layout(self, [gzip.compress(b"x" * 1024)[:10] + b"\xff" * 64])
        for broken in (not_objects, platform_text, corrupt):
            with self.subTest(broken=broken):
                problems = " ".join(self.check(broken))
                self.assertTrue(problems)
                self.assertNotIn("Traceback", problems)

    def test_an_image_without_a_platform_or_with_another_fails(self):
        """A manifest alone (`docker save`'s), an index of linux/amd64 alone, or one with linux/386 too, whose layers
        would not be checked."""
        for options in ({"single": "amd64"}, {"platforms": ("amd64",)}, {"platforms": ("amd64", "arm64", "386")}):
            with self.subTest(options=options):
                problems = self.problems([layer(self.entries())], **options)
                self.assertIn("is not an image of linux/amd64 and linux/arm64, once each", " ".join(problems))

    def test_contents_exits_1_and_names_each_problem(self):
        path = layout(self, [layer(self.entries())])
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(source_image.main(["contents", path, self.folder, "--digest", top_digest(path)]), 0)
        self.assertIn("source_image: each platform's image holds the folder's files and nothing else",
                      printed.getvalue())
        path = layout(self, [layer(self.entries() + [("etc/passwd", tarfile.REGTYPE, b"root")])])
        with contextlib.redirect_stderr(io.StringIO()) as said:
            self.assertEqual(source_image.main(["contents", path, self.folder, "--digest", top_digest(path)]), 1)
        for platform in ("linux/amd64", "linux/arm64"):
            self.assertIn(f"source_image: {platform}: holds /etc/passwd, which the folder does not\n", said.getvalue())


if __name__ == "__main__":
    unittest.main()
