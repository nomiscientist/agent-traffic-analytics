"""tools/releasing/base_image.py: the Dockerfile names its base image by digest, and a refresh moves the digest.

    python3 -I -m unittest discover -s tests -v      (from the repository root)

AgentCake's image is reproducible bit for bit only while every build starts from the same base image, so the
Dockerfile's PYTHON_IMAGE argument names python:3.14-slim with its digest, and the release build refuses one without.
refresh() asks Docker Hub's registry, as an anonymous client does, for the index it serves for the tag, checks that
the digest is the hash of the bytes it got and that the index has every platform the image is built for, and writes
that digest into the argument, the rest of the Dockerfile as it is. Every FROM must name that argument, an earlier
stage or an image by its digest. Docker Hub is a stand-in here: nothing goes online. The requests themselves go to a
stand-in on 127.0.0.1 (test_downloads.py's), which redirects elsewhere or ends its answers early.
"""
import hashlib
import json
import os
import re
import unittest
import urllib.parse

import release_platforms  # noqa: F401  (on Windows it skips this module: no release is built there)
from release_trees import ROOT, make_tree, settings
from test_downloads import BODY, LOOPBACK, CutShort, Redirects

from tools.releasing import base_image
from tools.releasing.settings import ReleaseError

OLD_DIGEST = "sha256:" + "1" * 64
DOCKERFILE = f"""# a made-up Dockerfile
ARG PYTHON_IMAGE=python:3.14-slim@{OLD_DIGEST}

FROM ${{PYTHON_IMAGE}} AS install
RUN true

FROM ${{PYTHON_IMAGE}}
CMD ["--version"]
"""
TOKEN = "made-up-token"
REFRESH_WORDS = "an earlier stage nor an image named by its digest"
INDEX_TYPE = "application/vnd.oci.image.index.v1+json"


def index(*platforms, media_type=INDEX_TYPE):
    """An index as Docker Hub serves one: a manifest per platform, and the attestations it adds (unknown/unknown)."""
    manifests = [{"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": "sha256:" + str(n) * 64,
                  "size": 1000, "platform": {"os": platform.split("/")[0], "architecture": platform.split("/")[1]}}
                 for n, platform in enumerate(platforms, start=2)]
    manifests.append({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": "sha256:" + "9" * 64,
                      "size": 800, "platform": {"os": "unknown", "architecture": "unknown"}})
    return json.dumps({"schemaVersion": 2, "mediaType": media_type, "manifests": manifests}).encode()


class StandInHub:
    """Docker Hub's token service and registry, for one repository and tag: answers what fetch() asks."""

    def __init__(self, body, digest_header=None):
        self.body, self.asked = body, []
        self.digest_header = digest_header or "sha256:" + hashlib.sha256(body).hexdigest()

    def fetch(self, url, headers):
        self.asked.append((url, dict(headers)))
        rules = settings()["base_image"]
        if url.startswith(rules["token_url"] + "?"):
            return {"content-type": "application/json"}, json.dumps({"token": TOKEN}).encode()
        if url.startswith(rules["registry"]):
            return {"content-type": INDEX_TYPE, "docker-content-digest": self.digest_header}, self.body
        raise AssertionError(f"asked for {url}")


class Repository(unittest.TestCase):
    def test_the_dockerfile_names_python_3_14_slim_by_its_digest(self):
        base_image.check(ROOT, settings())
        image, digest = base_image.named(ROOT, settings())
        self.assertEqual(image, "python:3.14-slim")
        self.assertRegex(digest, r"^sha256:[0-9a-f]{64}$")

    def test_the_platforms_are_those_the_image_is_built_for(self):
        """The platforms the base image must have are those image.yml pushes, builds from nothing and loops over."""
        with open(os.path.join(ROOT, ".github", "workflows", "image.yml"), encoding="utf-8") as f:
            workflow = f.read()
        platforms = settings()["base_image"]["platforms"]
        self.assertIn("platforms: " + ",".join(platforms), workflow)
        self.assertEqual(set(re.findall(r"--platform (\S+)", workflow)) - {'"linux/$arch"'}, {",".join(platforms)})
        loops = re.findall(r"for arch in ([^;]+); do", workflow)
        self.assertGreaterEqual(len(loops), 4, "the images built, run, built from nothing and pushed")
        self.assertEqual(set(loops), {" ".join(platform.split("/")[1] for platform in platforms)})


class Refresh(unittest.TestCase):
    def setUp(self):
        self.rules = settings()["base_image"]
        self.tree = make_tree(self, {self.rules["file"]: DOCKERFILE})
        self.path = os.path.join(self.tree, self.rules["file"])

    def text(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def test_it_writes_the_digest_docker_hub_serves_and_keeps_the_rest_of_the_dockerfile(self):
        hub = StandInHub(index(*self.rules["platforms"]))
        self.assertTrue(base_image.refresh(self.tree, settings(), fetch=hub.fetch))
        self.assertEqual(self.text(), DOCKERFILE.replace(OLD_DIGEST, hub.digest_header))
        self.assertEqual(base_image.named(self.tree, settings()), ("python:3.14-slim", hub.digest_header))
        base_image.check(self.tree, settings())

    def test_it_asks_for_the_tags_index_anonymously_with_a_pull_token(self):
        hub = StandInHub(index(*self.rules["platforms"]))
        base_image.refresh(self.tree, settings(), fetch=hub.fetch)
        (token_url, token_headers), (manifest_url, headers) = hub.asked
        self.assertEqual(token_headers, {}, "no credentials")
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(token_url).query)
        self.assertEqual(query, {"service": [self.rules["token_service"]],
                                 "scope": [f"repository:{self.rules['official_namespace']}/python:pull"]})
        self.assertEqual(manifest_url, f"{self.rules['registry']}{self.rules['official_namespace']}/python/manifests/"
                                       "3.14-slim")
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(headers["Accept"].split(", "), self.rules["index_media_types"])

    def test_a_second_refresh_changes_nothing(self):
        hub = StandInHub(index(*self.rules["platforms"]))
        base_image.refresh(self.tree, settings(), fetch=hub.fetch)
        before = self.text()
        self.assertFalse(base_image.refresh(self.tree, settings(), fetch=hub.fetch))
        self.assertEqual(self.text(), before)

    def test_a_dockerfile_without_a_digest_gets_one(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(DOCKERFILE.replace(f"@{OLD_DIGEST}", ""))
        hub = StandInHub(index(*self.rules["platforms"]))
        self.assertTrue(base_image.refresh(self.tree, settings(), fetch=hub.fetch))
        self.assertEqual(self.text(), DOCKERFILE.replace(OLD_DIGEST, hub.digest_header))

    def test_an_index_without_one_of_the_images_platforms_is_refused_and_nothing_is_written(self):
        hub = StandInHub(index(self.rules["platforms"][0]))
        with self.assertRaisesRegex(ReleaseError, self.rules["platforms"][-1]):
            base_image.refresh(self.tree, settings(), fetch=hub.fetch)
        self.assertEqual(self.text(), DOCKERFILE)

    def test_one_platforms_image_instead_of_an_index_is_refused(self):
        body = json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
                           "config": {}, "layers": []}).encode()
        with self.assertRaisesRegex(ReleaseError, "index"):
            base_image.refresh(self.tree, settings(), fetch=StandInHub(body).fetch)
        self.assertEqual(self.text(), DOCKERFILE)

    def test_bytes_that_are_not_the_digest_docker_hub_names_are_refused(self):
        hub = StandInHub(index(*self.rules["platforms"]), digest_header="sha256:" + "a" * 64)
        with self.assertRaisesRegex(ReleaseError, "sha256:" + "a" * 64):
            base_image.refresh(self.tree, settings(), fetch=hub.fetch)
        self.assertEqual(self.text(), DOCKERFILE)


class Check(unittest.TestCase):
    def setUp(self):
        self.rules = settings()["base_image"]

    def test_a_dockerfile_without_a_digest_is_refused_with_what_to_do(self):
        tree = make_tree(self, {self.rules["file"]: DOCKERFILE.replace(f"@{OLD_DIGEST}", "")})
        with self.assertRaisesRegex(ReleaseError, r"release\.py refresh"):
            base_image.check(tree, settings())

    def test_a_dockerfile_without_the_argument_or_with_two_is_refused(self):
        line = f"ARG PYTHON_IMAGE=python:3.14-slim@{OLD_DIGEST}\n"
        for text in (DOCKERFILE.replace(line, ""), DOCKERFILE.replace(line, line + line)):
            with self.subTest(lines=text.count(line)):
                tree = make_tree(self, {self.rules["file"]: text})
                with self.assertRaisesRegex(ReleaseError, "exactly one"):
                    base_image.check(tree, settings())

    def test_an_image_named_with_a_registry_is_refused_with_docker_hubs_short_name(self):
        """Docker Hub's own long name too: the refusal says to write the short one."""
        for image in ("registry.example/python:3", "docker.io/library/python:3.14-slim"):
            with self.subTest(image=image):
                tree = make_tree(self, {self.rules["file"]: DOCKERFILE.replace("python:3.14-slim", image)})
                with self.assertRaisesRegex(ReleaseError, r"Docker Hub's images.*short name \(python:3\.14-slim\)"):
                    base_image.check(tree, settings())

    def test_every_from_names_the_argument_an_earlier_stage_or_an_image_by_its_digest(self):
        """A FROM that names an image by its tag starts a build a year from now from other bytes, though image.yml's
        two builds, on the same day, agree. FROM is read as Docker reads it: in any case, its lines continued, comment
        lines left out, its flags skipped."""
        digest = "sha256:" + "2" * 64
        passing = {"the argument without braces": "FROM $PYTHON_IMAGE AS other\n",
                   "a platform flag": "FROM --platform=$BUILDPLATFORM ${PYTHON_IMAGE} AS other\n",
                   "an earlier stage, in another case": "FROM INSTALL AS other\n",
                   "an image by its digest": f"FROM debian:13-slim@{digest} AS other\n",
                   "no image": "FROM scratch AS other\n"}
        for case, stage in passing.items():
            with self.subTest(passes=case):
                base_image.check(make_tree(self, {self.rules["file"]: DOCKERFILE + stage}), settings())
        refused = {"a tag": ("FROM python:3.14-slim AS other\n", "python:3.14-slim"),
                   "lower case": ("from python:3.14-slim as other\n", "python:3.14-slim"),
                   "a platform flag": ("FROM --platform=linux/amd64 python:3.14-slim\n", "python:3.14-slim"),
                   "a continued line": ("FROM \\\n# a comment\n  python:3.14-slim AS other\n", "python:3.14-slim"),
                   "another argument": ("FROM ${OTHER_IMAGE} AS other\n", "${OTHER_IMAGE}"),
                   "a later stage": ("FROM later AS other\nFROM ${PYTHON_IMAGE} AS later\n", "later")}
        for case, (stage, image) in refused.items():
            with self.subTest(refused=case):
                tree = make_tree(self, {self.rules["file"]: DOCKERFILE + stage})
                with self.assertRaisesRegex(ReleaseError, rf"FROM {re.escape(image)}, .*{REFRESH_WORDS}"):
                    base_image.check(tree, settings())


class Network(unittest.TestCase):
    """The requests to Docker Hub: urllib's, except that a redirect is followed only on the host asked and to HTTPS,
    and that a body cut short fails, each a ReleaseError that names what could not be read (agentcake/downloads.py)."""

    def test_an_answer_gives_its_headers_in_lower_case_and_its_body(self):
        stand_in = Redirects()
        self.addCleanup(stand_in.close)
        headers, body = base_image._get(stand_in.base + "/same", {"Accept": "text/plain"}, 5)
        self.assertEqual((headers["content-length"], body), (str(len(BODY)), BODY))

    def test_a_redirect_to_another_host_is_refused_before_anything_is_asked_there(self):
        stand_in = Redirects()
        self.addCleanup(stand_in.close)
        with self.assertRaisesRegex(ReleaseError, f"cannot read {re.escape(stand_in.base)}/elsewhere"):
            base_image._get(stand_in.base + "/elsewhere", {}, 5)
        self.assertEqual(stand_in.asked, [(LOOPBACK, "/elsewhere")])

    def test_a_body_cut_short_is_refused(self):
        stand_in = CutShort()
        self.addCleanup(stand_in.close)
        for path in ("/length", "/chunked"):
            with self.subTest(path=path), self.assertRaisesRegex(ReleaseError, f"cannot read .*{path}"):
                base_image._get(stand_in.base + path, {}, 5)


if __name__ == "__main__":
    unittest.main()
