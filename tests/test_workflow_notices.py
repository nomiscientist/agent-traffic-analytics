"""THIRD_PARTY.md's rows for what builds a release: every action the release's workflows run (release.yml, pypi.yml,
image.yml) with the version and commit each pins and the workflow it runs in, and the BuildKit and binfmt images
image.yml builds the image with. The base image's row says when the refresh moves its digest and where
tools/releasing/image_sources.py downloads the source of its parts from (release.json).

    python3 -I -m unittest discover -s tests -p test_workflow_notices.py -v      (from the repository root)

Only text is read, so this module runs on Windows too.
"""
import os
import re
import unittest
import urllib.parse

from release_trees import ROOT, settings

WORKFLOWS = ("release.yml", "pypi.yml", "image.yml")
ACTION = re.compile(r"^\s*(?:- )?uses: ([\w-]+/[\w-]+)@([0-9a-f]{40}) # (v[\d.]+)$", re.M)
BUILD_TOOLS = "Build and test tools (not shipped)"
SERVER_INSTALL = "Server install (`Dockerfile`, `.dockerignore`, `docker-compose.yml`, `deploy/`)"


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def rows(heading):
    """THIRD_PARTY.md's table under one `## heading`: each row's cells (Name, Version / commit, Licence, Where, How)."""
    text = read("THIRD_PARTY.md").split(f"\n## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return [[cell.strip() for cell in line.strip().strip("|").split(" | ")] for line in text.splitlines()
            if line.startswith("| ") and not line.startswith("| Name |")]


def row(heading, name):
    """The row whose Name cell lists name (names in a cell are separated by commas)."""
    found = [cells for cells in rows(heading) if name in [part.strip() for part in cells[0].split(",")]]
    if len(found) != 1:
        raise AssertionError(f"THIRD_PARTY.md has {len(found)} rows for {name} under {heading}")
    return found[0]


class BuildTools(unittest.TestCase):
    def test_every_action_a_release_workflow_runs_has_a_row_with_its_version_commit_and_workflow(self):
        for workflow in WORKFLOWS:
            text = read(".github", "workflows", workflow)
            actions = ACTION.findall(text)
            self.assertEqual(len(actions), text.count("uses:"), f"{workflow}: an action not pinned as the others")
            for action, commit, version in actions:
                with self.subTest(workflow=workflow, action=action):
                    cells = row(BUILD_TOOLS, action)
                    self.assertIn(f"{version} (`{commit[:8]}`)", cells[1])
                    self.assertIn(f"`.github/workflows/{workflow}`", cells[3])

    def test_the_images_image_yml_builds_with_have_rows_with_their_versions(self):
        workflow = read(".github", "workflows", "image.yml")
        for name, pattern in (("BuildKit (`moby/buildkit`)", r"driver-opts: image=moby/buildkit:(v[\d.]+)@sha256:"),
                              ("binfmt (`tonistiigi/binfmt`) with QEMU's user-mode emulators",
                               r"image: docker\.io/tonistiigi/binfmt:(qemu-v[\d.]+)@sha256:")):
            with self.subTest(name=name):
                version, = re.findall(pattern, workflow)
                cells = row(BUILD_TOOLS, name)
                self.assertTrue(cells[1].startswith(f"{version}, by digest"), cells[1])
                self.assertIn("`.github/workflows/image.yml`", cells[3])

    def test_the_base_images_row_says_when_its_digest_moves_and_where_its_parts_source_comes_from(self):
        release = settings()
        cells = row(SERVER_INSTALL, "python:3.14-slim (Docker Official Image)")
        self.assertIn(f"at most {release['lists']['max_age_days']} days before each release's commit", cells[1])
        sources = release["image_sources"]
        for address in (sources["snapshot_srcfiles"], sources["python_source"]):
            self.assertIn(f"`{urllib.parse.urlsplit(address).hostname}`", cells[2])


if __name__ == "__main__":
    unittest.main()
