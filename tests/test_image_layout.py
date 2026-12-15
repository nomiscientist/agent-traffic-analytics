"""tools/releasing/image_layout.py: an image's files, read from an OCI layout tar, each layer's deletions applied.

    python3 -I -m unittest discover -s tests -p test_image_layout.py -v      (from the repository root)

Each test writes a small layout of its own (image_layouts.py): an index of two platforms, or one platform's manifest
as `docker save` writes it; layers gzip-compressed, or not; a later layer deleting files of the layers below it with
whiteouts and opaque folders, as the OCI image spec's changesets do, and adding its own.
"""
import os
import unittest

from image_layouts import METADATA, OCI_INDEX, STATUS, image, layout
from release_trees import settings

from tools.releasing import image_layout
from tools.releasing.settings import ReleaseError

DOCKER_LIST = "application/vnd.docker.distribution.manifest.list.v2+json"
STATUS_FILE = "var/lib/dpkg/status"
SITE = "usr/local/lib/python3.14/site-packages"


def every(name):
    return True


class Layers(unittest.TestCase):
    def read(self, layers, platform="linux/amd64", **options):
        return image_layout.read_layout(layout(self, layers, **options), platform, settings(), every)

    def test_a_whiteout_deletes_a_file_or_a_folder_of_the_layers_below(self):
        _, files = image_layout.read_layout(image(self), "linux/amd64", settings(), every)
        self.assertNotIn("usr/share/doc/zlib1g/copyright", files)
        self.assertNotIn(f"{SITE}/wheel-0.1.dist-info/METADATA", files)
        self.assertEqual(files[f"{SITE}/pip-25.3.dist-info/METADATA"], METADATA.encode())
        self.assertIn("usr/share/doc/bash/copyright", files)

    def test_an_opaque_folder_hides_what_the_layers_below_hold_in_it_but_not_what_its_own_layer_adds(self):
        base = {f"{SITE}/wheel-0.1.dist-info/METADATA": b"wheel", "usr/share/doc/libffi8/copyright": b"old"}
        top = {f"{SITE}/.wh..wh..opq": b"", f"{SITE}/pip-25.3.dist-info/METADATA": b"pip",
               "usr/share/doc/libffi8/.wh..wh..opq": b"", "usr/share/doc/libffi8/copyright": b"new"}
        _, files = self.read([base, top])
        self.assertEqual(files, {f"{SITE}/pip-25.3.dist-info/METADATA": b"pip",
                                 "usr/share/doc/libffi8/copyright": b"new"})

    def test_a_whiteout_at_the_top_of_a_layer_deletes_a_top_folder(self):
        _, files = self.read([{STATUS_FILE: STATUS.encode(), "usr/share/doc/bash/copyright": b"bash"},
                              {".wh.var": b""}])
        self.assertEqual(files, {"usr/share/doc/bash/copyright": b"bash"})

    def test_names_written_with_a_leading_dot_slash_are_the_same_files(self):
        _, files = self.read([{f"./{STATUS_FILE}": b"old"}, {f"./{STATUS_FILE}": b"new"}])
        self.assertEqual(files, {STATUS_FILE: b"new"})

    def test_an_uncompressed_layer_is_read_as_docker_save_writes_it(self):
        _, files = self.read([{STATUS_FILE: b"base"}, {"usr/share/doc/bash/copyright": b"bash"}], uncompressed={1})
        self.assertEqual(files, {STATUS_FILE: b"base", "usr/share/doc/bash/copyright": b"bash"})

    def test_only_the_files_wanted_are_kept(self):
        path = layout(self, [{STATUS_FILE: b"status", "usr/bin/bash": b"binary"}])
        _, files = image_layout.read_layout(path, "linux/amd64", settings(), lambda name: name == STATUS_FILE)
        self.assertEqual(files, {STATUS_FILE: b"status"})


class Platforms(unittest.TestCase):
    def test_each_platform_of_an_index_is_read_with_its_own_config(self):
        for index_type in (OCI_INDEX, DOCKER_LIST):
            for platform in ("linux/amd64", "linux/arm64"):
                with self.subTest(index_type=index_type, platform=platform):
                    path = layout(self, [{STATUS_FILE: b"status"}], index_type=index_type)
                    config, _ = image_layout.read_layout(path, platform, settings(), every)
                    self.assertEqual(f"{config['os']}/{config['architecture']}", platform)

    def test_a_platform_the_index_lacks_is_refused(self):
        with self.assertRaisesRegex(ReleaseError, "no linux/riscv64 image; it has linux/amd64, linux/arm64"):
            image_layout.read_layout(layout(self, [{}]), "linux/riscv64", settings(), every)

    def test_one_platforms_manifest_is_read_for_that_platform_and_refused_for_another(self):
        path = layout(self, [{STATUS_FILE: b"status"}], single="amd64")
        self.assertEqual(image_layout.read_layout(path, "linux/amd64", settings(), every)[1], {STATUS_FILE: b"status"})
        with self.assertRaisesRegex(ReleaseError, "holds a linux/amd64 image, not linux/arm64"):
            image_layout.read_layout(path, "linux/arm64", settings(), every)


class Refused(unittest.TestCase):
    def test_a_tar_without_index_json_is_not_an_oci_layout(self):
        path = layout(self, [{}], leave_out=("index.json",))
        with self.assertRaisesRegex(ReleaseError, "no index.json"):
            image_layout.read_layout(path, "linux/amd64", settings(), every)

    def test_a_blob_the_layout_names_but_lacks_is_refused(self):
        path = layout(self, [{}], leave_out=("config",))
        with self.assertRaisesRegex(ReleaseError, r"lacks sha256:[0-9a-f]{64}"):
            image_layout.read_layout(path, "linux/amd64", settings(), every)

    def test_a_file_that_is_not_a_tar_is_refused(self):
        path = layout(self, [{}])
        with open(path, "wb") as f:
            f.write(b"not a tar")
        with self.assertRaisesRegex(ReleaseError, f"cannot read .*{os.path.basename(path)}"):
            image_layout.read_layout(path, "linux/amd64", settings(), every)


if __name__ == "__main__":
    unittest.main()
