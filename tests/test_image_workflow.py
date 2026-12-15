""".github/workflows/image.yml: when the maintainer publishes a release, it builds the published release folder's own
Dockerfile, with the released wheel checked against SHA256SUMS, for linux/amd64 and linux/arm64, from the base image
the Dockerfile names by digest and stamped with the release's own time, so that the image is the same bit for bit
whenever and wherever it is built (test_image_workflow_repro.py); runs both images before anything is pushed; builds
both again from nothing, which must hold the tested layers; pushes them to ghcr.io by digest, checks that the pushed
image is that one and holds the tested layers, has GitHub sign the build's provenance, and only then tags them: the
version, and latest for the newest release only. A version's image is published once, and runs go one at a time.
GITHUB_TOKEN with the least each job needs (only the job that signs, which runs no third-party action, gets the
identity token), every action pinned by commit, and the images that run the build by digest. docker-compose.yml pulls
that image at this version.

    python3 -I -m unittest discover -s tests -v      (from the repository root)

The file is read as text (no YAML parser in the standard library): each check looks for the line that does the thing.
"""
import os
import re
import sys
import tomllib
import unittest
from urllib.parse import urlsplit

from release_trees import ROOT

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [ROOT, TESTS]
import agentcake  # noqa: E402  (needs the path above)
from deploy_files import compose_file  # noqa: E402

WORKFLOW = os.path.join(ROOT, ".github", "workflows", "image.yml")
PYPROJECT = os.path.join(ROOT, "pyproject.toml")
PLATFORMS = ("linux/amd64", "linux/arm64")
REGISTRY = "ghcr.io"
# What each job may do with GITHUB_TOKEN, and nothing more: read the release and push the package by digest; sign the
# provenance, push it next to the image and tag the image.
JOB_PERMISSIONS = {"image": {"contents": "read", "packages": "write"},
                   "publish": {"packages": "write", "id-token": "write", "attestations": "write"}}
BUILD = "docker/build-push-action"
ATTEST = "actions/attest"
# The images that run code in the build, besides the base image the Dockerfile names: they are pinned by digest.
PINNED_IMAGES = ("tonistiigi/binfmt", "moby/buildkit")
# The images' labels: the repository's address and the release's version, commit and licence (its tag, its commit, its
# wheel), so that each platform's image can be built again from the release folder bit for bit (SERVER.md); the index
# carries them and the repository's description, from GitHub's settings, which GitHub's package page reads from it.
LABEL_KEYS = ("source", "version", "revision", "licenses")
EPOCH = "SOURCE_DATE_EPOCH: ${{ steps.release.outputs.epoch }}"


def without_comments(text):
    """The workflow's lines without YAML comments (a line that is one, or a ` # ...` at the end), which may name what
    the workflow leaves out."""
    lines = (re.sub(r"\s+#\s.*$", "", line) for line in text.splitlines() if not line.lstrip().startswith("#"))
    return "\n".join(lines)


def project():
    """pyproject.toml's [project] table."""
    with open(PYPROJECT, "rb") as f:
        return tomllib.load(f)["project"]


def repository():
    """owner/name of the repository pyproject.toml's Source names (the one the release is published from)."""
    return urlsplit(project()["urls"]["Source"]).path.strip("/")


def jobs(text):
    """{job id: its text}, in order."""
    found = re.split(r"(?m)^  ([\w-]+):\n", text.split("\njobs:\n", 1)[1])[1:]
    return dict(zip(found[::2], found[1::2]))


def steps(job):
    """{step name: its text} of a job, in order."""
    found = re.split(r"(?m)^      - name: ", job.split("\n    steps:\n", 1)[1])[1:]
    return {step.split("\n", 1)[0]: step for step in found}


def step_with(text, uses):
    """The text of the one step, of any job, that uses this action."""
    found = [step for job in jobs(text).values() for step in steps(job).values() if f"uses: {uses}@" in step]
    if len(found) != 1:
        raise AssertionError(f"{len(found)} steps use {uses}")
    return found[0]


def inputs(step):
    """{input: value} of a step's `with:` block, a value on its own line or a block (`|`) of lines."""
    found = {}
    block = step.split("\n        with:\n", 1)[1] if "\n        with:\n" in step else ""
    for key, value in re.findall(r"(?m)^          ([\w-]+): ?(.*)$", block):
        found[key] = value
    return found


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(WORKFLOW, encoding="utf-8") as f:
            cls.text = f.read()
        cls.code = without_comments(cls.text)
        cls.jobs = jobs(cls.text)
        cls.steps = steps(cls.jobs["image"])
        cls.image = re.search(r"(?m)^  IMAGE: (\S+)$", cls.text).group(1)

    def position(self, needle):
        self.assertIn(needle, self.code)
        return self.code.index(needle)

    # ------------------------------------------------------------------------------------------- when and where
    def test_it_runs_when_a_release_is_published_or_by_hand_only(self):
        self.assertRegex(self.text, r"(?m)^on:\n  release:\n    types: \[published\]\n  workflow_dispatch:\n\n")
        self.assertNotIn("inputs:", self.code, "no input: a run by hand is for the tag it runs on")

    def test_it_runs_in_the_published_repository_and_for_a_tag_only(self):
        """A fork's release, or a run by hand on a branch, builds and pushes nothing; the job that signs and tags
        runs only after the one that built, for its digest."""
        self.assertEqual(list(self.jobs), ["image", "publish"])
        condition = re.search(r"(?m)^    if: (.+)$", self.jobs["image"]).group(1)
        self.assertIn(f"github.repository == '{repository()}'", condition)
        self.assertIn("github.ref_type == 'tag'", condition)
        self.assertRegex(self.jobs["publish"], r"(?m)^    needs: image$")

    def test_runs_go_one_at_a_time(self):
        """Two runs at once could each name latest before the other tags: the second waits for the first."""
        self.assertRegex(self.text, r"(?m)^concurrency:\n  group: image\n  cancel-in-progress: false\n")

    def test_the_release_must_be_published(self):
        """A run by hand can name a tag whose release is still a draft: it stops before downloading anything."""
        self.assertLess(self.position("--json isDraft --jq .isDraft)\" = false"), self.position("gh release download"))

    # ------------------------------------------------------------------------------------------- the token
    def test_the_token_has_the_least_each_job_needs(self):
        self.assertRegex(self.text, r"(?m)^permissions:\n  contents: read\n\n")
        for name, expected in JOB_PERMISSIONS.items():
            with self.subTest(job=name):
                granted = re.search(r"(?m)^    permissions:\n((?:      .+\n)+)", self.jobs[name]).group(1)
                self.assertEqual(dict(re.findall(r"^      ([\w-]+): (\w+)", granted, re.M)), expected)
        self.assertNotIn("contents: write", self.text)

    def test_only_github_s_own_action_runs_where_the_identity_token_is(self):
        """The job that may mint the identity token Sigstore certifies runs no third-party action: it logs in with
        docker itself and tags with docker buildx."""
        self.assertEqual(re.findall(r"uses: ([\w-]+/[\w-]+)@", self.jobs["publish"]), [ATTEST])
        self.assertNotIn("id-token", self.jobs["image"])

    def test_the_token_is_github_token_alone(self):
        self.assertNotIn("secrets.", self.code)
        self.assertEqual(inputs(step_with(self.text, "docker/login-action"))["password"], "${{ github.token }}")
        login = steps(self.jobs["publish"])["Log in to ghcr.io"]
        self.assertIn("TOKEN: ${{ github.token }}", login)
        self.assertIn('docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin', login)

    def test_every_action_is_pinned_by_commit(self):
        uses = re.findall(r"uses:\s*(\S+)", self.text)
        self.assertTrue(uses)
        for action in uses:
            self.assertRegex(action, r"^[\w-]+/[\w-]+@[0-9a-f]{40}$")

    def test_the_images_that_run_the_build_are_pinned_by_digest(self):
        for name in PINNED_IMAGES:
            with self.subTest(image=name):
                pinned = rf"(?m)(?:docker\.io/|image=){re.escape(name)}:[\w.-]+@sha256:[0-9a-f]{{64}}$"
                self.assertRegex(self.code, pinned)

    # ------------------------------------------------------------------------------------------- what is built
    def test_it_builds_the_published_release_folder_after_checking_it(self):
        """The release's own files, not a checkout: the folder and the wheel inside it are checked against
        SHA256SUMS, and the folder's Dockerfile builds in it (its .dockerignore lets the wheel alone in)."""
        download = re.search(r"gh release download .+", self.code).group(0)
        for pattern in ('--pattern "*.tar.gz"', "--pattern SHA256SUMS"):
            self.assertIn(pattern, download)
        # One checkout, of the tools that download the image's source (test_image_workflow_source.py), into a folder
        # of its own that no build of the image reads.
        self.assertEqual(self.code.count("uses: actions/checkout@"), 1)
        self.assertIn("          path: repository\n", self.code)
        self.assertNotIn("git clone", self.code)
        checks = [match.start() for match in re.finditer(r"SHA256SUMS \| .*sha256sum -c", self.code)]
        self.assertEqual(len(checks), 2, "the folder, then the wheel unpacked from it")
        self.assertLess(max(checks), self.position("docker buildx build"))
        self.assertIn('test "$(ls "$folder/dist")" = "$wheel"', self.code)
        self.assertEqual(inputs(step_with(self.text, BUILD))["context"], "${{ steps.release.outputs.folder }}")
        self.assertIn('echo "folder=release/$folder"', self.code)

    def test_the_folders_compose_file_must_name_this_image_at_this_version(self):
        self.assertIn('config --images | grep -Fx "$IMAGE:$version"', self.code)
        self.assertLess(self.position("config --images"), self.position("docker buildx build"))

    # ------------------------------------------------------------------------------------------- tested, then pushed
    def test_a_versions_image_is_published_once(self):
        """A run for a version whose image is already on ghcr.io stops, logged in, before it builds: a version's tag
        never moves to other bytes."""
        stop = self.steps["Stop if this version already has its image; a version's image is published once"]
        self.assertIn('if docker buildx imagetools inspect "$IMAGE:$VERSION" > /dev/null 2>&1; then', stop)
        self.assertIn("exit 1", stop)
        self.assertLess(self.position("uses: docker/login-action@"), self.position('inspect "$IMAGE:$VERSION"'))
        self.assertLess(self.position('inspect "$IMAGE:$VERSION"'), self.position("uses: docker/setup-qemu-action@"))

    def test_nothing_is_pushed_before_both_platforms_ran(self):
        """Each platform is built into this machine's Docker, linux/arm64 under QEMU, and run: the release's version,
        the released wheel's files with their bytes, healthy. Only then the push."""
        self.assertIn("platforms: arm64", self.code)
        self.assertIn("for arch in amd64 arm64; do", self.code)
        test = self.position('docker run --rm --platform "linux/$arch" "agentcake-candidate:$arch" --version')
        self.assertLess(test, self.position(f"uses: {BUILD}@"))
        for check in ('= "agentcake $VERSION"', "sha256sum --quiet --strict -c", "{{.State.Health.Status}}",
                      '[ "$health" != healthy ]'):
            self.assertIn(check, self.code)
        self.assertLess(self.position("--output type=docker,rewrite-timestamp=true"), test)

    def test_the_wheel_check_reads_every_file_but_record(self):
        """pip writes RECORD again when it installs; every other file of the wheel is in the image as it is."""
        self.assertIn('if not name.endswith(("/", ".dist-info/RECORD")):', self.code)
        self.assertIn('print(f"{hashlib.sha256(wheel.read(name)).hexdigest()}  {name}")', self.code)

    def test_it_pushes_both_platforms_to_ghcr_by_digest_without_a_tag(self):
        build = inputs(step_with(self.text, BUILD))
        self.assertEqual(build["platforms"], ",".join(PLATFORMS))
        self.assertEqual(build["outputs"], "type=image,name=${{ env.IMAGE }},push-by-digest=true,name-canonical=true,"
                                           "push=true,rewrite-timestamp=true")
        self.assertNotIn("tags", build)
        self.assertNotIn("push", build)
        self.assertEqual(inputs(step_with(self.text, "docker/login-action"))["registry"], REGISTRY)
        self.assertEqual(self.image, f"{REGISTRY}/{repository().split('/')[0]}/{project()['name']}")

    def test_the_pushed_images_hold_the_tested_layers(self):
        """The images that ran came from a build of their own: the pushed image's layers (their DiffIDs) must be
        theirs, as the registry serves them (test_image_workflow_repro.py checks the build from nothing too)."""
        check = self.steps["Check that the pushed image is the one built from nothing and holds the tested layers"]
        self.assertIn("DIGEST: ${{ steps.push.outputs.digest }}", check)
        self.assertIn('(index .Image \\"linux/$arch\\").RootFS.DiffIDs', check)
        self.assertIn('docker image inspect "agentcake-candidate:$arch" --format \'{{json .RootFS.Layers}}\'', check)
        self.assertIn('test "$pushed" = "$tested"', check)
        self.assertLess(self.position(f"uses: {BUILD}@"), self.position("RootFS.DiffIDs"))

    def test_tags_are_the_version_and_latest_for_the_newest_release_only(self):
        """latest moves only to the newest release that is not a pre-release or a draft, by version: a fix for an
        older version published later never moves it back."""
        tags = self.steps["Name the tags; latest only for the newest release that is not a pre-release"]
        self.assertIn("--exclude-drafts --exclude-pre-releases", tags)
        self.assertIn('--json isPrerelease --jq .isPrerelease', tags)
        self.assertIn('if [ "$prerelease" = false ]; then echo "$GITHUB_REF_NAME"; fi', tags)
        self.assertIn("sort -V | tail -n 1", tags)
        self.assertIn('echo "$IMAGE:$VERSION"', tags)
        self.assertIn('if [ "$newest" = "$GITHUB_REF_NAME" ]; then echo "$IMAGE:latest"; fi', tags)
        self.assertEqual(self.code.count(":latest"), 1)

    def test_the_image_and_its_index_carry_the_oci_labels(self):
        """org.opencontainers.image.source links the package to the repository; GitHub's package page reads a
        multi-platform image's description from its index. The images' labels come from the release alone; the
        description, which GitHub's settings hold, is only on the index."""
        names = self.steps["Name the labels and the index's annotations"]
        labels = re.search(r"(?s)labels=\((.*?)\)\n", names).group(1)
        self.assertEqual(re.findall(r'"org\.opencontainers\.image\.(\w+)=', labels), list(LABEL_KEYS))
        self.assertIn('"org.opencontainers.image.source=$GITHUB_SERVER_URL/$GITHUB_REPOSITORY"', labels)
        self.assertIn('"org.opencontainers.image.revision=$GITHUB_SHA"', labels)
        self.assertIn('"org.opencontainers.image.licenses=$LICENSES"', labels)
        self.assertIn('"org.opencontainers.image.description=$description"', names)
        annotations = "printf 'index:%s\\n' \"${labels[@]}\" \"org.opencontainers.image.description=$description\""
        self.assertIn(annotations, names)
        build = inputs(step_with(self.text, BUILD))
        self.assertEqual(build["labels"], "${{ steps.labels.outputs.labels }}")
        self.assertEqual(build["annotations"], "${{ steps.labels.outputs.annotations }}")

    def test_only_the_published_image_carries_the_version_label_server_md_reads(self):
        """SERVER.md tells the published image from one the server built itself (Compose's fallback; on Docker's
        containerd image store that one has a digest too) by the version label, which only this workflow sets."""
        with open(os.path.join(ROOT, "SERVER.md"), encoding="utf-8") as f:
            server_md = f.read()
        self.assertIn('{{index .Config.Labels "org.opencontainers.image.version"}}', server_md)
        with open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8") as f:
            self.assertNotIn("org.opencontainers.image.version", f.read())

    def test_github_signs_the_provenance_of_the_pushed_digest(self):
        attest = inputs(step_with(self.text, ATTEST))
        self.assertEqual(attest["subject-name"], "${{ env.IMAGE }}")
        self.assertEqual(attest["subject-digest"], "${{ needs.image.outputs.digest }}")
        self.assertIn("      digest: ${{ steps.push.outputs.digest }}\n", self.jobs["image"])
        self.assertEqual(attest["push-to-registry"], "true")
        self.assertEqual(attest["create-storage-record"], "false")
        self.assertEqual(inputs(step_with(self.text, BUILD))["provenance"], "false", "BuildKit's unsigned one is off")
        self.assertLess(self.position(f"uses: {BUILD}@"), self.position(f"uses: {ATTEST}@"))

    def test_the_image_is_tagged_only_once_its_provenance_is_signed(self):
        """A tag only ever names a signed image: imagetools copies the one signed index under each tag, and each
        tag is read back."""
        tag = steps(self.jobs["publish"])["Tag the image, now that its provenance is signed"]
        self.assertIn("TAGS: ${{ needs.image.outputs.tags }}", tag)
        never_moves = 'if [ -n "$tagged" ] && [ "$tagged" != "$DIGEST" ]; then'
        self.assertIn(never_moves, tag)
        self.assertLess(tag.index(never_moves), tag.index("imagetools create"))
        self.assertIn('docker buildx imagetools create "${args[@]}" "$IMAGE@$DIGEST"', tag)
        self.assertIn('| jq -r .digest)" = "$DIGEST"', tag)
        self.assertLess(self.position(f"uses: {ATTEST}@"), self.position("imagetools create"))
        self.assertIn("      tags: ${{ steps.tags.outputs.tags }}\n", self.jobs["image"])


class ComposePullsThisVersion(unittest.TestCase):
    def test_compose_pulls_the_published_image_at_this_version_or_builds_it_here(self):
        """docker-compose.yml names the image this release publishes: a release folder pulls its own version (the
        workflow refuses to push for a folder whose compose file names another). When the server can't pull it, a
        release just published or ghcr.io out of reach, Compose builds it from the same folder, under the same name.
        SERVER.md names the image, and its "AgentCake's image" says how to build it on purpose."""
        with open(WORKFLOW, encoding="utf-8") as f:
            image = re.search(r"(?m)^  IMAGE: (\S+)$", f.read()).group(1)
        service = compose_file()["services"]["agentcake"]
        self.assertEqual(service["image"], f"{image}:{agentcake.__version__}")
        self.assertEqual(service["build"], ".")
        with open(os.path.join(ROOT, "SERVER.md"), encoding="utf-8") as f:
            server_md = f.read()
        self.assertIn(f"`{image}:<version>`", server_md)
        building = re.search(r"(?ms)^## AgentCake's image\n(.*?)(?=^## )", server_md).group(1)
        self.assertIn("```sh\ndocker compose build\n```", building)


if __name__ == "__main__":
    unittest.main()
