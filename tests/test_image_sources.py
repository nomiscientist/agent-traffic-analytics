"""tools/releasing/image_sources.py: what AgentCake's image holds, each part's licence, and which parts' licences ask
for their source (the GPL and the LGPL among them).

    python3 -I -m unittest discover -s tests -p test_image_sources.py -v      (from the repository root)

Each test writes a small OCI layout of its own (image_layouts.py): two platforms, layers holding dpkg's database,
Debian copyright files of both forms and a Python package's metadata, the second layer deleting what the first had.
test_image_layout.py reads layouts of every shape; test_image_sources_fetch.py downloads the source.
"""
import contextlib
import io
import json
import os
import unittest

from image_layouts import PYTHON_SHA256, StandInSnapshot, image
from release_trees import settings

from tools.releasing import image_sources


class List(unittest.TestCase):
    def setUp(self):
        self.settings = settings()
        self.listed = image_sources.inventory(image(self), "linux/amd64", self.settings)
        self.debian = {p["package"]: p for p in self.listed["debian"]}

    def test_it_lists_every_installed_debian_package_with_its_source_package_and_version(self):
        self.assertEqual(sorted(self.debian), ["bash", "gcc-14-base", "libffi8", "libgcc-s1", "libreadline8t64",
                                               "zlib1g"])  # libgone1: removed, its configuration files left
        self.assertEqual((self.debian["bash"]["source"], self.debian["bash"]["source_version"]), ("bash", "5.2.37-2"))
        self.assertEqual((self.debian["libreadline8t64"]["source"], self.debian["libreadline8t64"]["source_version"]),
                         ("readline", "8.2-6"))
        self.assertEqual(self.debian["zlib1g"]["source_version"], "1:1.3.dfsg+really1.3.1-1")

    def test_it_reads_the_licences_of_both_forms_of_copyright_file(self):
        self.assertEqual(self.debian["libreadline8t64"]["licences"], ["BSD-3-clause", "GPL-2+", "GPL-3+"])
        self.assertEqual(self.debian["bash"]["licences"], ["GPL-3"])
        self.assertEqual(self.debian["bash"]["copyright_file"], "usr/share/doc/bash/copyright")
        self.assertTrue(self.debian["libreadline8t64"]["asks_for_source"])
        self.assertTrue(self.debian["bash"]["asks_for_source"])
        self.assertFalse(self.debian["libffi8"]["asks_for_source"])

    def test_a_package_without_a_copyright_file_takes_the_one_of_its_source_package(self):
        self.assertEqual(self.debian["libgcc-s1"]["licences"], ["GPL-3+ with GCC-exception-3.1"])
        self.assertEqual(self.debian["libgcc-s1"]["copyright_file"], "usr/share/doc/gcc-14-base/copyright")
        self.assertTrue(self.debian["libgcc-s1"]["asks_for_source"])

    def test_a_package_whose_licence_the_image_does_not_say_is_offered_with_its_source(self):
        self.assertEqual(self.debian["zlib1g"]["licences"], [])  # a later layer deleted its copyright file
        self.assertEqual(self.debian["zlib1g"]["copyright_file"], "")
        self.assertTrue(self.debian["zlib1g"]["asks_for_source"])

    def test_it_names_cpython_and_the_python_packages_the_image_still_holds(self):
        self.assertEqual(self.listed["python"]["version"], "3.14.9")
        self.assertEqual(self.listed["python"]["source_sha256"], PYTHON_SHA256)
        self.assertEqual(self.listed["python_packages"], [{"name": "pip", "version": "25.3", "licence": "MIT"}])

    def test_a_free_form_file_names_a_gnu_licence_in_words_even_across_a_line_break(self):
        text = "The overall license is the GNU Lesser General Public\nLicense, version 2.1 (or any later version).\n"
        self.assertEqual(image_sources.licences(text), ["LGPL"])

    def test_a_free_form_files_copyleft_notice_counts_beside_a_permissive_licence(self):
        text = ("Parts are under the BSD licence, in /usr/share/common-licenses/BSD.\n\nThis library is free software; "
                "you can redistribute it under the terms of the GNU Lesser General Public\nLicense as published by the "
                "Free Software Foundation; either version 2.1 of the License, or (at your option) any later version.\n")
        self.assertEqual(image_sources.licences(text), ["BSD", "LGPL"])
        self.assertTrue(image_sources.asks_for_source(image_sources.licences(text), self.settings))

    def test_a_free_form_file_names_the_affero_gpl_and_the_short_names_of_gnu_licences(self):
        for text, names in (("under the GNU Affero General Public License, version 3", ["AGPL"]),
                            ("distributed under the GNU GPL", ["GPL"]), ("licensed LGPLv2.1 or later", ["LGPL"]),
                            ("the AGPL-3 applies", ["AGPL"]), ("GPL'd code (GPLv2+)", ["GPL"]),
                            ("This code is GPLed nowhere; see GPLDOC.", [])):
            with self.subTest(text=text):
                self.assertEqual(image_sources.licences(text), names)

    def test_a_dep5_draft_file_and_a_free_form_files_license_fields_are_read(self):
        for form in ("http://dep.debian.net/deps/dep5", "http://svn.debian.org/wsvn/dep/web/deps/dep5.mdwn?op=file"):
            with self.subTest(format=form):
                text = f"Format: {form}\n\nFiles: *\nCopyright: the authors\nLicense: GPL-2+\n the text\n"
                self.assertEqual(image_sources.licences(text), ["GPL-2+"])
        self.assertEqual(image_sources.licences("Copyright: the authors\nLicense: MPL-2.0\n the text\n"), ["MPL-2.0"])

    def test_a_package_whose_files_are_on_disk_is_listed_whatever_dpkg_is_still_doing_with_it(self):
        """dpkg's states: unpacked, half-configured, triggers-awaited and triggers-pending packages have their files
        in the image (half-installed ones some of them); config-files and not-installed ones have none."""
        states = {"install ok unpacked": True, "install ok half-configured": True, "install ok triggers-awaited": True,
                  "install ok triggers-pending": True, "install reinstreq half-installed": True,
                  "deinstall ok config-files": False, "purge ok not-installed": False}
        status = "".join(f"Package: p{n}\nStatus: {state}\nArchitecture: amd64\nVersion: 1.0-1\n\n"
                         for n, state in enumerate(states))
        listed = image_sources.inventory(image(self, status), "linux/amd64", self.settings)
        self.assertEqual(sorted(p["package"] for p in listed["debian"]),
                         [f"p{n}" for n, listed_too in enumerate(states.values()) if listed_too])

    def test_licences_of_the_gpl_lgpl_agpl_mpl_and_sleepycat_families_ask_for_the_source_and_no_others(self):
        """Berkeley DB's Sleepycat licence asks that its binaries come with how to get its complete source."""
        for names, asks in ((["GPL-2+"], True), (["LGPL-2.1+"], True), (["GPLv3"], True), (["GPL"], True),
                            (["AGPL-3"], True), (["MPL-2.0"], True), (["GPL-3+ with Autoconf exception"], True),
                            (["Sleepycat"], True),
                            (["GFDL-1.3+"], False), (["BSD-3-clause", "Expat"], False), (["public-domain"], False),
                            ([], False)):
            with self.subTest(names=names):
                self.assertEqual(image_sources.asks_for_source(names, self.settings), asks)

    def test_the_markdown_counts_what_asks_for_the_source(self):
        text = image_sources.markdown(self.listed)
        self.assertIn("6 Debian packages; the source of 5 is offered (4 source packages): 4 under a licence that asks "
                      "for it, 1 whose licence the image does not say", text)
        self.assertIn("| libreadline8t64 | 8.2-6 | readline 8.2-6 | BSD-3-clause, GPL-2+, GPL-3+ | yes |", text)
        self.assertIn("| zlib1g | 1:1.3.dfsg+really1.3.1-1+b1 | zlib 1:1.3.dfsg+really1.3.1-1 | (no copyright file) | "
                      "yes |", text)
        self.assertIn("| libffi8 | 3.4.8-2 | libffi 3.4.8-2 | Expat |  |", text)

    def test_the_markdown_says_one_of_a_kind_in_the_singular(self):
        one = dict(self.listed, debian=[p for p in self.listed["debian"] if p["package"] == "libreadline8t64"])
        self.assertIn("1 Debian package; the source of 1 is offered (1 source package): 1 under a licence that asks "
                      "for it, 0 whose licence the image does not say. CPython 3.14.9 (PSF-2.0); 1 Python package.\n",
                      image_sources.markdown(one))

    def test_list_writes_the_json_that_fetch_reads(self):
        path = image(self)
        out = os.path.join(os.path.dirname(path), "list.json")
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            self.assertEqual(image_sources.main(["list", path, "--json", out]), 0)
        self.assertIn("# What image.tar (linux/amd64) holds", printed.getvalue())
        with open(out, encoding="utf-8") as f:
            listed = json.load(f)
        self.assertEqual(listed, self.listed)
        snapshot = StandInSnapshot(listed, self.settings["image_sources"])
        written, total = image_sources.fetch_sources(listed, os.path.dirname(path), self.settings, sizes_only=True,
                                                     fetch=snapshot)
        self.assertEqual((written, total), ([], sum(len(data) for (source, _), files in snapshot.packages.items()
                                                   if source != "libffi" for data in files.values())))


class Settings(unittest.TestCase):
    def test_the_addresses_are_snapshot_debian_org_and_python_org(self):
        rules = settings()["image_sources"]
        self.assertTrue(rules["snapshot_srcfiles"].startswith("https://snapshot.debian.org/mr/package/"))
        self.assertTrue(rules["snapshot_file"].startswith("https://snapshot.debian.org/file/"))
        self.assertTrue(rules["python_source"].startswith("https://www.python.org/ftp/python/"))


if __name__ == "__main__":
    unittest.main()
