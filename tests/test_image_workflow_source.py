""".github/workflows/image.yml's source image: in the run that publishes AgentCake's image, it publishes
ghcr.io/tartini-ai/agentcake:<version>-source, the source of the image's parts whose licence asks for it (the GPL and
the LGPL among them) at the versions in the image, for both platforms. The image built from nothing, which is the one
pushed, is listed for each platform (tools/releasing/image_sources.py list); the source of both platforms' packages
and CPython's is downloaded, each file checked (fetch); the folder must hold exactly those files and SOURCES.md, which
names nothing of this machine (source_image.py context); the source image is built from that folder alone, from
nothing and stamped with the release's time, and must hold the folder's files and nothing else (contents) before it is
pushed by digest, as the image that was checked. All of it comes before the image is pushed, and a command that fails
fails the job, so the image is never published without its source; the job that tags the image tags the source image
first, and that tag never moves. SERVER.md says where the source is and how to copy it, THIRD_PARTY.md names it.

    python3 -I -m unittest discover -s tests -p test_image_workflow_source.py -v      (from the repository root)

The file is read as text, as test_image_workflow.py reads it.
"""
import os
import re
import unittest

from release_trees import ROOT, settings
from test_image_workflow import BUILD, EPOCH, PLATFORMS, WORKFLOW, inputs, jobs, step_with, steps, without_comments

CHECKOUT_STEP = "Check out the tools that list the image's parts and download their source, not to build the image"
SOURCES_STEP = "List each platform's parts and download the source their licences ask for, each file checked"
SOURCE_BUILD_STEP = "Build the source image from nothing; it must hold that folder's files and nothing else"
SOURCE_PUSH_STEP = "Push the source image by digest, without a tag; it must be the image that was checked"
SOURCE_TAG_STEP = "Tag the source image before the image; the image is never published without its source"
IMAGE_TAG_STEP = "Tag the image, now that its provenance is signed"
REBUILD_STEP = "Build both platforms again, from nothing; it must hold the layers that ran, and the push its digest"
CHECKOUT = "actions/checkout"
FOLDER = '"$RUNNER_TEMP/source"'
LISTS = '"$RUNNER_TEMP/amd64.json" "$RUNNER_TEMP/arm64.json"'
IS_DIGEST = "grep -Eqx 'sha256:[0-9a-f]{64}' <<< "
# What a tag names now: nothing only when ghcr.io says it isn't there; any other answer (a time-out, a 5xx, a refused
# token) stops the step, so a tag never moves on an answer that was not read.
TAGGED = """          tagged() {
            if docker buildx imagetools inspect "$1" --format '{{json .Manifest}}' > "$RUNNER_TEMP/tagged.json" \\
                2> "$RUNNER_TEMP/tagged.err"; then
              jq -er .digest "$RUNNER_TEMP/tagged.json"
            elif ! grep -q ': not found$' "$RUNNER_TEMP/tagged.err"; then
              cat "$RUNNER_TEMP/tagged.err" >&2
              return 1
            fi
          }
"""


def joined(step):
    """A step's commands with their continued lines joined."""
    return re.sub(r"\\\n\s*", "", step)


class SourceImage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(WORKFLOW, encoding="utf-8") as f:
            cls.text = f.read()
        cls.code = without_comments(cls.text)
        cls.jobs = jobs(cls.text)
        cls.steps = steps(cls.jobs["image"])
        cls.names = list(cls.steps)
        cls.inside = settings()["image_sources"]["image_folder"]

    def before(self, first, then):
        self.assertLess(self.names.index(first), self.names.index(then), f"{first!r} comes before {then!r}")

    def test_the_tools_come_from_the_tags_commit_and_the_image_is_built_from_the_release_folder_alone(self):
        """The image's builds stay in the published release folder; the checkout, at the release's tag, only gives
        the tools that list the image's parts and download their source, and keeps no token."""
        checkout = inputs(step_with(self.text, CHECKOUT))
        self.assertEqual(checkout, {"path": "repository", "persist-credentials": "false"})
        self.before(REBUILD_STEP, CHECKOUT_STEP)
        for name, step in self.steps.items():
            if "docker buildx build" in step and "source.Dockerfile" not in step:
                with self.subTest(step=name):
                    self.assertIn("working-directory: ${{ steps.release.outputs.folder }}", step)
        self.assertEqual(inputs(step_with(self.text, BUILD))["context"], "${{ steps.release.outputs.folder }}")
        for name in (SOURCES_STEP, SOURCE_BUILD_STEP):
            self.assertIn("working-directory: repository", self.steps[name])

    def test_it_lists_both_platforms_of_the_image_built_from_nothing_and_fetches_their_source_together(self):
        """The layout the build from nothing wrote is the image pushed (its digest is checked against the push): its
        two platforms' lists go to fetch together, which downloads each source package once and checks each file."""
        sources = joined(self.steps[SOURCES_STEP])
        self.assertIn("for arch in amd64 arm64; do", sources)
        self.assertIn('python3 -I tools/releasing/image_sources.py list "$RUNNER_TEMP/rebuilt.tar" --platform '
                      '"linux/$arch" --json "$RUNNER_TEMP/$arch.json"', sources)
        self.assertIn(f'python3 -I tools/releasing/image_sources.py fetch {LISTS} {FOLDER} --image "$IMAGE:$VERSION"',
                      sources)
        self.assertIn("VERSION: ${{ steps.release.outputs.version }}", sources)
        self.before(REBUILD_STEP, SOURCES_STEP)

    def test_the_folders_files_have_the_same_modes_on_any_runner(self):
        """COPY keeps the files' modes, which fetch's files get from the umask: the step sets it first."""
        self.assertRegex(self.steps[SOURCES_STEP], r"\n        run: \|\n          umask 022\n")

    def test_the_build_context_must_hold_exactly_the_sources_and_sources_md_before_anything_is_built(self):
        sources = joined(self.steps[SOURCES_STEP])
        context = f'python3 -I tools/releasing/source_image.py context {LISTS} {FOLDER} --image "$IMAGE:$VERSION"'
        self.assertIn(context, sources)
        self.assertLess(sources.index("image_sources.py fetch"), sources.index(context))
        self.before(SOURCES_STEP, SOURCE_BUILD_STEP)

    def test_the_source_image_is_built_from_that_folder_alone_from_nothing_with_the_releases_time(self):
        """FROM scratch, the folder copied into one folder of the image; the Dockerfile outside the folder, so the
        context is the folder; both platforms, BuildKit's unsigned provenance off, stamped with the release's time."""
        build = joined(self.steps[SOURCE_BUILD_STEP])
        self.assertIn(f"printf 'FROM scratch\\nCOPY . /{self.inside}/\\n' > \"$RUNNER_TEMP/source.Dockerfile\"", build)
        self.assertIn(f'docker buildx build --no-cache --platform {",".join(PLATFORMS)} --provenance=false --file '
                      f'"$RUNNER_TEMP/source.Dockerfile" --output "type=oci,dest=$RUNNER_TEMP/source.tar,'
                      f'rewrite-timestamp=true" --metadata-file "$RUNNER_TEMP/source.json" {FOLDER}\n', build)
        for name in (SOURCE_BUILD_STEP, SOURCE_PUSH_STEP):
            self.assertIn(EPOCH, self.steps[name])

    def test_the_source_images_contents_are_checked_before_it_is_pushed(self):
        """contents gets the digest buildx reports, which must be one (jq -e: not null), so the image checked is the
        one whose digest is pushed; then context checks the folder again, so the folder built from is still the
        inventory's; the step's output is that digest."""
        build = joined(self.steps[SOURCE_BUILD_STEP])
        digest = 'digest="$(jq -er \'."containerimage.digest"\' "$RUNNER_TEMP/source.json")"'
        contents = (f'python3 -I tools/releasing/source_image.py contents "$RUNNER_TEMP/source.tar" {FOLDER} '
                    '--digest "$digest"')
        again = f'python3 -I tools/releasing/source_image.py context {LISTS} {FOLDER} --image "$IMAGE:$VERSION"'
        order = [build.index(text) for text in ("docker buildx build", digest, IS_DIGEST + '"$digest"', contents,
                                                again, 'echo "digest=$digest" >> "$GITHUB_OUTPUT"')]
        self.assertEqual(order, sorted(order))
        self.assertIn("VERSION: ${{ steps.release.outputs.version }}", build)
        self.assertIn("id: source\n", build)
        self.before(SOURCE_BUILD_STEP, SOURCE_PUSH_STEP)

    def test_it_is_pushed_by_digest_and_must_be_the_image_that_was_checked(self):
        push = joined(self.steps[SOURCE_PUSH_STEP])
        self.assertIn(f'docker buildx build --platform {",".join(PLATFORMS)} --provenance=false --file '
                      '"$RUNNER_TEMP/source.Dockerfile" --output "type=image,name=$IMAGE,push-by-digest=true,'
                      'name-canonical=true,push=true,rewrite-timestamp=true" --metadata-file '
                      f'"$RUNNER_TEMP/source-pushed.json" {FOLDER}\n', push)
        self.assertIn("CHECKED: ${{ steps.source.outputs.digest }}", push)
        pushed = 'pushed="$(jq -er \'."containerimage.digest"\' "$RUNNER_TEMP/source-pushed.json")"'
        order = [push.index(text) for text in (pushed, IS_DIGEST + '"$pushed"', 'test "$pushed" = "$CHECKED"',
                                               'echo "digest=$pushed" >> "$GITHUB_OUTPUT"')]
        self.assertEqual(order, sorted(order))
        self.assertIn("id: source_push\n", push)
        self.assertIn("      source_digest: ${{ steps.source_push.outputs.digest }}\n", self.jobs["image"])

    def test_nothing_is_pushed_unless_the_source_is_complete_and_checked(self):
        """The source steps come before the image's push, none of them can be skipped (no if:), and any command that
        fails fails the job (GitHub runs `shell: bash` with -e and pipefail): nothing lets one go on."""
        self.before(SOURCE_PUSH_STEP, next(name for name, step in self.steps.items() if f"uses: {BUILD}@" in step))
        self.assertRegex(self.jobs["image"], r"(?m)^    defaults:\n      run:\n        shell: bash\n")
        self.assertNotIn("continue-on-error", self.code)
        for name in (CHECKOUT_STEP, SOURCES_STEP, SOURCE_BUILD_STEP, SOURCE_PUSH_STEP):
            with self.subTest(step=name):
                self.assertNotRegex(self.steps[name], r"(?m)^        if:")
                self.assertNotIn("|| true", self.steps[name])
                self.assertNotIn("set +e", self.steps[name])

    def test_the_source_image_is_tagged_before_the_image_and_its_tag_never_moves(self):
        publish = steps(self.jobs["publish"])
        names = list(publish)
        self.assertEqual(names.index(SOURCE_TAG_STEP) + 1, names.index(IMAGE_TAG_STEP))
        tag = publish[SOURCE_TAG_STEP]
        self.assertNotRegex(tag, r"(?m)^        if:")
        self.assertIn("DIGEST: ${{ needs.image.outputs.source_digest }}", tag)
        self.assertIn('tag="$IMAGE:$VERSION-source"', tag)
        self.assertIn('tagged="$(tagged "$tag")"', tag)
        never_moves = 'if [ -n "$tagged" ] && [ "$tagged" != "$DIGEST" ]; then'
        self.assertIn(never_moves, tag)
        self.assertLess(tag.index(never_moves), tag.index("imagetools create"))
        self.assertIn('docker buildx imagetools create --tag "$tag" "$IMAGE@$DIGEST"', tag)
        self.assertIn('test "$(docker buildx imagetools inspect "$tag" --format \'{{json .Manifest}}\' | '
                      'jq -r .digest)" = "$DIGEST"', tag)

    def test_a_tag_counts_as_absent_only_when_ghcr_io_says_it_is_not_found(self):
        """Both tag steps read what a tag names with the same function: a failed read other than "not found" stops
        the step, so a tag never moves on an answer it could not read (no `|| true`)."""
        publish = steps(self.jobs["publish"])
        for name, call in ((SOURCE_TAG_STEP, 'tagged="$(tagged "$tag")"'),
                           (IMAGE_TAG_STEP, 'tagged="$(tagged "$IMAGE:$VERSION")"')):
            with self.subTest(step=name):
                self.assertIn(TAGGED, publish[name])
                self.assertIn(call, publish[name])
                self.assertLess(publish[name].index(TAGGED), publish[name].index(call))
                self.assertNotIn("|| true", publish[name])


class Docs(unittest.TestCase):
    """Where the source is and how to copy it: SERVER.md's "AgentCake's image", and THIRD_PARTY.md's row of the base
    image."""

    def test_server_md_says_where_the_source_is_and_how_to_copy_it(self):
        with open(os.path.join(ROOT, "SERVER.md"), encoding="utf-8") as f:
            image = re.search(r"(?ms)^## AgentCake's image\n(.*?)(?=^## )", f.read()).group(1)
        inside = settings()["image_sources"]["image_folder"]
        self.assertIn("`ghcr.io/tartini-ai/agentcake:<version>-source`", image)
        commands = ("docker create --name agentcake-source ghcr.io/tartini-ai/agentcake:<version>-source none",
                    f"docker cp agentcake-source:/{inside} agentcake-<version>-source", "docker rm agentcake-source",
                    "docker image rm ghcr.io/tartini-ai/agentcake:<version>-source")
        self.assertIn("\n```sh\n" + "\n".join(commands) + "\n```\n", image)
        self.assertIn("`SOURCES.md`", image)
        self.assertIn("From 0.6.7 on, each release also publishes", " ".join(image.split()))

    def test_third_party_md_names_the_source_image(self):
        with open(os.path.join(ROOT, "THIRD_PARTY.md"), encoding="utf-8") as f:
            row = next(line for line in f if line.startswith("| python:3.14-slim "))
        self.assertIn("`ghcr.io/tartini-ai/agentcake:<version>-source`", row)
        self.assertIn("From 0.6.7 on, each release publishes", row)


if __name__ == "__main__":
    unittest.main()
