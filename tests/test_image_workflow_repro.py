""".github/workflows/image.yml builds AgentCake's image so that it is the same bit for bit whenever and wherever it is
built from the release folder: every build starts from the base image the Dockerfile names by digest, is stamped with
the release's own time and gets the same labels, and the index the same annotations. Before anything is pushed, both
platforms are built again from nothing, which must hold the layers of the images that ran; the pushed image must then
have the digest of that build. A value build-push-action would read otherwise than the builds here (it reads its
labels and annotations as CSV) stops the run before anything is built.

    python3 -I -m unittest discover -s tests -p test_image_workflow_repro.py -v      (from the repository root)

The file is read as text, as test_image_workflow.py reads it.
"""
import re
import unittest

from test_image_workflow import BUILD, EPOCH, PLATFORMS, WORKFLOW, inputs, jobs, step_with, steps, without_comments

CANDIDATES = "Build each platform's image here, without pushing it"
REBUILD = "Build both platforms again, from nothing; it must hold the layers that ran, and the push its digest"
CHECK = "Check that the pushed image is the one built from nothing and holds the tested layers"


def joined(step):
    """A step's commands with their continued lines joined."""
    return re.sub(r"\\\n\s*", "", step)


class Reproducible(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(WORKFLOW, encoding="utf-8") as f:
            cls.text = f.read()
        cls.code = without_comments(cls.text)
        cls.steps = steps(jobs(cls.text)["image"])

    def position(self, needle):
        self.assertIn(needle, self.code)
        return self.code.index(needle)

    def test_every_build_uses_the_base_image_the_dockerfile_names_by_digest(self):
        """The release folder's Dockerfile names its base image by digest; nothing looks up a newer one or passes
        another, and a folder whose Dockerfile names none is refused before anything is built."""
        self.assertEqual(self.code.count("PYTHON_IMAGE"), 1, "only the check that the Dockerfile names its digest")
        self.assertNotIn("--build-arg", self.code)
        self.assertNotIn("imagetools inspect \"$base\"", self.code)
        self.assertNotIn("build-args", inputs(step_with(self.text, BUILD)))
        pinned = "grep -Eqx 'ARG PYTHON_IMAGE=[^ ]+@sha256:[0-9a-f]{64}' \"$folder/Dockerfile\""
        self.assertLess(self.position(pinned), self.position("docker buildx build"))

    def test_every_build_is_stamped_with_the_releases_own_time(self):
        """SOURCE_DATE_EPOCH is the time tools/release.py stamps on every file of the release folder (its commit's):
        BuildKit writes it into the image's config and history, and with rewrite-timestamp onto the files the build
        made, so that two builds on two days give the same bytes."""
        self.assertIn('echo "epoch=$(stat -c %Y "$folder/Dockerfile")"', self.code)
        building = [step for step in self.steps.values() if "docker buildx build" in step or f"uses: {BUILD}@" in step]
        self.assertEqual(len(building), 5, "the images that run, the build from nothing, the push, and the source "
                                           "image's build from nothing and its push (test_image_workflow_source.py)")
        for step in building:
            with self.subTest(step=step.split("\n", 1)[0]):
                self.assertIn(EPOCH, step)
        outputs = re.findall(r"--output \"?(type=[^\s\"]+)", self.code)
        outputs.append(inputs(step_with(self.text, BUILD))["outputs"])
        self.assertEqual(len(outputs), 5)
        for output in outputs:
            self.assertIn("rewrite-timestamp=true", output.split(","))

    def test_every_build_gets_the_same_labels_and_the_index_the_same_annotations(self):
        """The labels and annotations reach every build command, and the push takes no input that would change what
        it builds (an SBOM, other attestations, another Dockerfile or stage, another cache)."""
        image_builds = [step for step in self.steps.values() if "source.Dockerfile" not in step]
        self.assertEqual(sum(step.count("docker buildx build ") for step in image_builds), 2,
                         "the images that run, the build from nothing; the source image has no labels")
        candidates, rebuild = joined(self.steps[CANDIDATES]), joined(self.steps[REBUILD])
        self.assertIn("LABELS: ${{ steps.labels.outputs.labels }}", candidates)
        self.assertIn('labels+=(--label "$label")', candidates)
        self.assertIn('"${labels[@]}" --output type=docker,rewrite-timestamp=true ', candidates)
        for names in ("LABELS: ${{ steps.labels.outputs.labels }}",
                      "ANNOTATIONS: ${{ steps.labels.outputs.annotations }}"):
            self.assertIn(names, rebuild)
        self.assertIn('annotations+=(--annotation "$annotation")', rebuild)
        self.assertIn('--provenance=false "${labels[@]}" "${annotations[@]}" --output '
                      '"type=oci,dest=$RUNNER_TEMP/rebuilt.tar,rewrite-timestamp=true"', rebuild)
        push = step_with(self.text, BUILD)
        self.assertEqual(set(inputs(push)), {"context", "platforms", "provenance", "outputs", "labels", "annotations"})
        self.assertEqual(re.findall(r"(?m)^          ([A-Z_]+):", push.split("\n        with:\n")[0]),
                         ["SOURCE_DATE_EPOCH"])
        self.assertLess(self.position("id: labels"), self.position("docker buildx build"))

    def test_a_double_quote_in_a_label_or_the_description_stops_the_run_before_anything_is_built(self):
        """build-push-action reads its labels and annotations inputs as CSV, which drops a double quote that the
        builds here keep: the push would then have other bytes than the build from nothing. The repository's
        description comes from GitHub's settings, so the run checks rather than assumes."""
        names = self.steps["Name the labels and the index's annotations"]
        self.assertIn('for value in "${labels[@]}" "$description"; do', names)
        self.assertIn("case \"$value\" in *'\"'*)\n", names)
        self.assertIn("description has a double quote: $value\" >&2; exit 1 ;;\n", names)
        self.assertLess(self.position("case \"$value\" in"), self.position("docker buildx build"))

    def test_before_the_push_a_build_from_nothing_must_hold_the_layers_of_the_images_that_ran(self):
        """Both platforms again, without the build cache, into a tar: each platform's layers (their DiffIDs) must be
        those of the image that ran, which a build of its own made, or nothing is pushed. Two separate builds then
        gave the same files, times included."""
        rebuild = joined(self.steps[REBUILD])
        self.assertIn("id: rebuild", rebuild)
        self.assertIn(f"docker buildx build --no-cache --platform {','.join(PLATFORMS)} --provenance=false", rebuild)
        self.assertIn('--metadata-file "$RUNNER_TEMP/rebuilt.json" .', rebuild)
        self.assertIn('tar -xf "$RUNNER_TEMP/rebuilt.tar" -C "$RUNNER_TEMP/rebuilt"', rebuild)
        self.assertIn("for arch in amd64 arm64; do", rebuild)
        self.assertIn(".rootfs.diff_ids", rebuild)
        self.assertIn('docker image inspect "agentcake-candidate:$arch" --format \'{{json .RootFS.Layers}}\'', rebuild)
        self.assertIn('test "$rebuilt" = "$tested"', rebuild)
        digest = 'digest="$(jq -er \'."containerimage.digest"\' "$RUNNER_TEMP/rebuilt.json")"'
        order = [rebuild.index(text) for text in (digest, "grep -Eqx 'sha256:[0-9a-f]{64}' <<< \"$digest\"",
                                                  'echo "digest=$digest" >> "$GITHUB_OUTPUT"')]
        self.assertEqual(order, sorted(order))
        self.assertLess(self.position("id: rebuild"), self.position(f"uses: {BUILD}@"))

    def test_the_pushed_image_must_have_the_digest_of_the_build_from_nothing(self):
        """The push builds from the cache, with the same inputs: its digest must be the build from nothing's, or
        nothing is tagged."""
        check = self.steps[CHECK]
        self.assertIn("DIGEST: ${{ steps.push.outputs.digest }}", check)
        self.assertIn("REBUILT: ${{ steps.rebuild.outputs.digest }}", check)
        self.assertIn('test "$DIGEST" = "$REBUILT"', check)
        self.assertIn("      digest: ${{ steps.push.outputs.digest }}\n", jobs(self.text)["image"])
        self.assertLess(self.position(f"uses: {BUILD}@"), self.position('test "$DIGEST" = "$REBUILT"'))


if __name__ == "__main__":
    unittest.main()
