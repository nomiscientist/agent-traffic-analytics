"""The Dockerfile builds an image that is the same bit for bit whenever and wherever it is built from a release folder.

    python3 -I -m unittest discover -s tests -p test_image_reproducible.py -v      (from the AgentCake folder)

Its base image is named by digest, so that every build starts from the same bytes (`tools/release.py refresh` moves
the digest before a release, test_release_base_image.py). Each stage declares SOURCE_DATE_EPOCH without a default:
the release's build (.github/workflows/image.yml, test_image_workflow.py) gives it the release's time, which its RUN
steps then see too, so pip writes bytecode checked by hash instead of by the time it ran and useradd dates the
account's password the same on every day; a build without it runs as before. Docker is not needed: the Dockerfile is
read the way Docker reads it (deploy_files.py).

SERVER.md ("AgentCake's image") tells anyone how to build the published image again and compare the digests: with the
BuildKit image GitHub builds with (on the builder it makes), the release's time from the release folder as image.yml
takes it, the labels image.yml gives, the timestamps rewritten and the server's one platform, compared with the image
the server runs. A recipe that drifts from image.yml gives another digest. It says what the build dates (the files it
adds, not the base image's) and that a server's own build starts from the base image the release was tested with.
"""
import os
import re
import sys
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from deploy_files import dockerfile_instructions, final_stage  # noqa: E402  (needs the path above)
from test_install_docs import code_blocks, section  # noqa: E402

ROOT = os.path.dirname(TESTS)
EPOCH_ARG = ("ARG", "SOURCE_DATE_EPOCH")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
        return f.read()


def workflow_buildkit():
    """The BuildKit image .github/workflows/image.yml builds with: setup-buildx-action's driver-opts."""
    image, = re.findall(r"^\s*driver-opts: image=(moby/buildkit:\S+@sha256:[0-9a-f]{64})$",
                        read(".github", "workflows", "image.yml"), re.M)
    return image


def rebuild_command():
    """SERVER.md's command that builds the published image again, its continued lines joined."""
    lines = [line for block in code_blocks(section(read("SERVER.md"), "AgentCake's image")) for line in block]
    joined = " ".join(lines).replace("\\ ", "")
    command, = re.findall(r'SOURCE_DATE_EPOCH="[^"]*" docker buildx build .*? \.(?= |$)', joined)
    return command, joined


def stages():
    """The Dockerfile's stages, each a list of (INSTRUCTION, arguments) from its FROM on."""
    found = []
    for instruction in dockerfile_instructions():
        if instruction[0] == "FROM":
            found.append([])
        if found:
            found[-1].append(instruction)
    return found


class Reproducible(unittest.TestCase):
    def test_the_base_image_is_python_3_14_slim_named_by_its_digest(self):
        image, _, digest = final_stage()[0].partition("@")
        self.assertEqual(image, "python:3.14-slim")
        self.assertRegex(digest, r"^sha256:[0-9a-f]{64}$")

    def test_every_stage_gives_its_run_steps_the_releases_time_and_no_time_of_its_own(self):
        self.assertEqual(len(stages()), 2, "the stage that installs the wheel, and the image")
        for stage in stages():
            with self.subTest(stage=stage[0][1]):
                self.assertIn(EPOCH_ARG, stage, "declared without a default: a build not given it runs as before")
                first_run = next(n for n, (instruction, _) in enumerate(stage) if instruction == "RUN")
                self.assertLess(stage.index(EPOCH_ARG), first_run)


class Rebuild(unittest.TestCase):
    def test_server_md_builds_one_platform_on_the_builder_it_made(self):
        command, joined = rebuild_command()
        name, = re.findall(r"docker buildx create --name (\S+)", joined)
        words = command.split()
        self.assertEqual(words[words.index("--builder") + 1], name)
        self.assertEqual(re.findall(r"--platform (\S+)", command), ["linux/amd64"])
        self.assertIn(f"docker buildx rm {name}", joined)

    def test_server_md_compares_with_the_image_the_server_runs(self):
        _, joined = rebuild_command()
        self.assertIn("docker buildx imagetools inspect ghcr.io/tartini-ai/agentcake@sha256:<digest>", joined)
        self.assertNotIn("docker buildx imagetools inspect ghcr.io/tartini-ai/agentcake:<version>", joined)

    def test_server_md_says_what_the_build_dates_and_what_a_servers_own_build_starts_from(self):
        text = " ".join(section(read("SERVER.md"), "AgentCake's image").split())
        self.assertIn("The build gives the image, and every file it adds, the release's time; the base image's files "
                      "keep their own.", text)
        self.assertIn("Fixes that Debian and Python publish later come with a new AgentCake release.", text)

    def test_server_md_builds_again_with_githubs_buildkit_the_releases_time_and_rewritten_timestamps(self):
        command, joined = rebuild_command()
        self.assertIn(f"--driver-opt image={workflow_buildkit()}", joined)
        self.assertTrue(command.startswith('SOURCE_DATE_EPOCH="$(stat -c %Y Dockerfile)" docker buildx build'))
        self.assertIn('echo "epoch=$(stat -c %Y "$folder/Dockerfile")"', read(".github", "workflows", "image.yml"))
        self.assertIn("--no-cache", command.split())
        self.assertIn("--provenance=false", command.split())
        self.assertRegex(command, r"--output type=oci,dest=\S+,rewrite-timestamp=true ")

    def test_server_md_gives_the_labels_image_yml_gives(self):
        command, _ = rebuild_command()
        labels = dict(label.split("=", 1) for label in re.findall(r"--label (\S+)", command))
        workflow = read(".github", "workflows", "image.yml")
        keys = re.findall(r'"(org\.opencontainers\.image\.\w+)=', workflow.split("labels=(", 1)[1].split(")")[0])
        self.assertEqual(sorted(labels), sorted(keys))
        self.assertEqual(labels["org.opencontainers.image.source"],
                         "https://github.com/tartini-ai/agent-traffic-analytics")
        self.assertEqual(labels["org.opencontainers.image.licenses"],
                         re.search(r'^license = "([^"]+)"$', read("pyproject.toml"), re.M).group(1))
        self.assertEqual(labels["org.opencontainers.image.version"], "<version>")


if __name__ == "__main__":
    unittest.main()
