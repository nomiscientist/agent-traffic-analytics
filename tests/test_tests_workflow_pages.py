""".github/workflows/tests.yml's pages job: CONTRIBUTING.md's commands for a change to the local pages (npm ci, npm run
check:ui, npm run build, npm run visual, npm test), each a step of its own in web/, on GitHub's macOS 26 (Arm64), with
the release's Node and the browser the visual baselines are drawn with: Playwright's chromium-1228, which is Chrome
for Testing 149.0.7827.55 (web/scripts/shots.mjs), downloaded from Google's Chrome for Testing storage and checked
against its SHA-256 before it is unpacked. Every page matches its baseline there pixel for pixel, as it does on an
Intel Mac with macOS 26 (all 22, on both, with that build). npm ci takes the release's switches (no install script, no
audit), as the unix job's does. The pages' own tests (npm test) open that browser too: web/scripts/shots.mjs launches
CAKE_CHROME or else chromium-1228 from Playwright's cache, which GitHub's machine does not have, and a test file whose
browser does not start keeps its server open, so npm test waited until the job's time ran out (the first run with
this job, 12/6): the visual comparison and the pages' tests run only once the browser is unpacked. No other step names
a browser.

Run with the tests' command in CONTRIBUTING.md, "Tests and checks", from the repository root.
"""
import os
import re
import unittest

from release_trees import ROOT, settings
from test_tests_workflow import (AFTER_BROWSER, AFTER_NODE, CONTRIBUTING, GIT_BRANCH_STEP, WORKFLOW, block, keys, read,
                                 rules, steps, top_level)

MACHINE = "macos-26"  # GitHub's label for macOS 26 on Arm64: macos-latest moves to the next macOS by itself
CFT_VERSION = "149.0.7827.55"  # Playwright's chromium-1228, the build web/scripts/shots.mjs draws the baselines with
CFT_REVISION = "chromium-1228"  # Playwright's name for it, in the folder of its cache shots.mjs launches it from
SHOTS = os.path.join(ROOT, "web", "scripts", "shots.mjs")
PAGES_README = os.path.join(ROOT, "web", "README.md")
CFT_BUILD = "chrome-mac-arm64"
CFT_SHA256 = "311211b54c429245e2cec0314ee1e314085e9c00350215b95e1a879350786630"  # of chrome-mac-arm64.zip
ZIP = f'"$RUNNER_TEMP/{CFT_BUILD}.zip"'
BROWSER = ("${{ runner.temp }}/" + CFT_BUILD +
           "/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing")
NAME = "    name: macos-26, the local pages"  # a list of failures tells the machines apart by it
BROWSER_COMMANDS = ("npm run visual", "npm test")  # the commands that open a browser (web/scripts/shots.mjs launch())
# Each of CONTRIBUTING.md's commands for the local pages, in its order, with the step name a list of failures shows
STEP_NAMES = {"npm ci --ignore-scripts": "The local pages' packages", "npm run check:ui": "The interface's rules",
              "npm run build": "The local pages, built", "npm run visual": "The pages against their baselines",
              "npm test": "The local pages' tests"}


def page_commands():
    """The commands CONTRIBUTING.md's "Tests and checks" gives for a change to the local pages, one per line."""
    found = re.search(r"For a change to the local pages, also run, in `web/`:\n\n```sh\n(.*?)^```", read(CONTRIBUTING),
                      re.M | re.S)
    return found.group(1).splitlines()


def release_install():
    """npm ci as the release runs it (tools/releasing/release.json)."""
    return " ".join(settings()["web"]["commands"][0])


class PagesJob(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(WORKFLOW)
        cls.lines = rules(cls.text)
        cls.jobs = dict(top_level(cls.text))["jobs"]
        cls.pages = block(cls.jobs, "  pages:")

    def test_it_runs_on_the_macos_the_baselines_match_with_the_release_node(self):
        """No matrix, condition, container or other key; its own name, a timeout; git's default branch, the checkout
        of the pushed commit without credentials, then the release's Node."""
        self.assertEqual(keys(self.pages, 4), ["name", "runs-on", "timeout-minutes", "steps"])
        self.assertIn(NAME, self.pages)
        self.assertIn(f"    runs-on: {MACHINE}", self.pages)
        self.assertIn("    timeout-minutes: 30", self.pages)
        branch, checkout, node = steps(self.pages)[:3]
        self.assertEqual(branch, GIT_BRANCH_STEP)
        self.assertEqual(checkout[1:], ["        with:", "          persist-credentials: false"])
        self.assertTrue(checkout[0].startswith("      - uses: actions/checkout@"), checkout)
        self.assertTrue(node[0].startswith("      - uses: actions/setup-node@"), node)
        self.assertEqual(node[1:], ["        id: node", "        with:",
                                    f'          node-version: "{settings()["toolchain"]["node"]}"'])

    def test_the_browser_is_the_baselines_build_checked_by_its_hash_before_it_is_unpacked(self):
        """The build shots.mjs draws the baselines with: another there changes the version and the hash here."""
        self.assertIn(f"/ms-playwright/{CFT_REVISION}/", read(SHOTS))
        browser = steps(self.pages)[3]
        self.assertEqual(browser, [
            "      - name: The browser the baselines are drawn with", f"        {AFTER_NODE}", "        id: browser",
            "        run: |",
            f"          curl -fsSL -o {ZIP} https://storage.googleapis.com/chrome-for-testing-public/{CFT_VERSION}/"
            f"mac-arm64/{CFT_BUILD}.zip",
            f'          echo "{CFT_SHA256}  $RUNNER_TEMP/{CFT_BUILD}.zip" | shasum -a 256 -c -',
            f'          unzip -q {ZIP} -d "$RUNNER_TEMP"'])

    def test_every_npm_ci_contributing_gives_runs_no_install_script_as_the_releases_does(self):
        """npm warns of a package with an install script that no allowScripts covers (fsevents, on macOS), and no
        package needs its script: the release runs npm ci with --ignore-scripts (tools/releasing/release.json), and so
        does each npm ci CONTRIBUTING.md gives, to run this checkout and for a change to the local pages."""
        given = [line.strip() for line in read(CONTRIBUTING).splitlines() if line.strip().startswith("npm ci")]
        self.assertEqual(len(given), 2)
        self.assertIn("--ignore-scripts", release_install().split())
        for command in given:
            self.assertIn("--ignore-scripts", command.split(), command)

    def test_every_npm_ci_the_pages_readme_gives_runs_no_install_script_as_the_releases_does(self):
        """web/README.md, the local pages' own, gives npm ci twice: in what a release runs, and as the command that
        installs the pages' packages. Both take --ignore-scripts, as CONTRIBUTING.md's do (above)."""
        given = re.findall(r"npm ci\b[^`#\n]*", read(PAGES_README))
        self.assertEqual(len(given), 2, given)
        for command in given:
            self.assertIn("--ignore-scripts", command.split(), command)

    def test_it_runs_contributings_commands_for_the_local_pages_each_in_a_step_of_its_own(self):
        """In CONTRIBUTING.md's order, each in web/ after the Node, so one failing does not skip the others; npm ci
        with the release's switches; the visual comparison and the pages' tests, which open a browser, run once the one
        downloaded is unpacked and name it, and no other step names one."""
        commands = page_commands()
        self.assertEqual(commands, list(STEP_NAMES))
        expected = []
        for command in commands:
            guard = AFTER_BROWSER if command in BROWSER_COMMANDS else AFTER_NODE
            step = [f"      - name: {STEP_NAMES[command]}", f"        {guard}", "        working-directory: web"]
            if command in BROWSER_COMMANDS:
                step += ["        env:", f"          CAKE_CHROME: {BROWSER}"]
            expected.append(step + [f"        run: {release_install() if command.startswith('npm ci') else command}"])
        self.assertEqual(steps(self.pages)[4:], expected)

    def test_no_other_job_draws_or_compares_the_pages(self):
        start = self.jobs.index("  pages:")  # the other jobs' lines, by place: a copy of a pages line is still there
        others = self.jobs[:start] + self.jobs[start + len(self.pages):]
        for word in ("visual", "check:ui", "npm test", "chrome-for-testing", "shasum"):
            self.assertEqual([line for line in others if word in line], [], word)
