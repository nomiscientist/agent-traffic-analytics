""".github/workflows/tests.yml: when a test-<name> branch is pushed, it runs what a pull request passes
(CONTRIBUTING.md, "Tests and checks") on GitHub's machines, in one run: Linux and macOS with the oldest Python AgentCake
supports and the release's Python, with the browser tests; Windows x64 with both, Windows Arm64 with the release's. Each
machine reports every failure, Linux and macOS run CONTRIBUTING.md's commands as they are written (a new scratch
CAKE_HOME for the tests), Windows keeps its own defaults with a scratch CAKE_HOME of its own and the tests' other
scratch folders (TEMP, TMP) on the runner's disk, a file opened without an encoding fails the tests, the browser tests
have Node, web/'s packages, the built local pages and a Chrome that starts, nothing reads a secret or keeps a
credential, the token can only read, and every action is pinned by commit, as release.yml pins it. .gitattributes checks
text files out with LF line endings everywhere, so the tests read the same bytes on each system. A third job checks the
local pages on macOS: tests/test_tests_workflow_pages.py.

Run with the tests' command in CONTRIBUTING.md, "Tests and checks", from the repository root.

The files are read as text (no YAML parser in the standard library): each check compares the lines that do the thing,
comments left out, so that a line added next to them fails as well.
"""
import os
import re
import unittest

from release_trees import ROOT, settings

WORKFLOW = os.path.join(ROOT, ".github", "workflows", "tests.yml")
RELEASE_WORKFLOW = os.path.join(ROOT, ".github", "workflows", "release.yml")
# The step before each checkout, so that its git init prints no hint (test_workflow_checkouts.py)
GIT_BRANCH = "git config --global init.defaultBranch main"
GIT_BRANCH_STEP = ["      - name: Git's default branch, named before the checkout's git init",
                   f"        run: {GIT_BRANCH}"]
ATTRIBUTES = os.path.join(ROOT, ".gitattributes")
CONTRIBUTING = os.path.join(ROOT, "CONTRIBUTING.md")
PYPROJECT = os.path.join(ROOT, "pyproject.toml")
LINUX, MACOS = "ubuntu-latest", "macos-latest"  # GitHub's labels for its newest Linux and macOS machines
CHROME = {LINUX: "/usr/bin/google-chrome",  # the Google Chrome each of GitHub's machines has installed
          MACOS: '"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"'}
X64 = "windows-2025"  # GitHub's labels: Windows Server 2025 on x64
ARM64 = "windows-11-arm"  # and Windows 11 on Arm64
AFTER_PYTHON = "if: ${{ !cancelled() && steps.python.outcome == 'success' }}"
AFTER_NODE = "if: ${{ !cancelled() && steps.node.outcome == 'success' }}"
AFTER_BROWSER = "if: ${{ !cancelled() && steps.browser.outcome == 'success' }}"  # the pages job's, which comes after Node
# PEP 597; -W default first, since with any -W unittest no longer shows the other warnings itself, and a later -W wins
ENCODING_ERRORS = ["-X", "warn_default_encoding", "-W", "default", "-W", "error::EncodingWarning"]
PROBE = 'python -I -c "import platform, sys; print(sys.version, platform.machine())"'  # which Python and CPU ran
# CONTRIBUTING.md's scratch data folder in front of the tests: a new one for every run, $(mktemp -d) quoted or not
SCRATCH = re.compile(r'^CAKE_HOME=(?:"\$\(mktemp -d\)"|\$\(mktemp -d\)) ')
WINDOWS_CAKE_HOME = "          CAKE_HOME: ${{ runner.temp }}\\cake-home"  # a data folder in the runner's temp
# Where Python's tempfile puts the tests' other scratch folders on Windows: the runner's temporary folder too, on the
# disk the checkout is on, not the system disk TEMP and TMP name by default, where writing stalled for minutes at times
WINDOWS_TEMP = ["          TEMP: ${{ runner.temp }}", "          TMP: ${{ runner.temp }}"]
WINDOWS_TESTS_ENV = ["        env:", WINDOWS_CAKE_HOME] + WINDOWS_TEMP
# Each machine's own name: a list of failures tells the machines apart by it
UNIX_NAME = "    name: ${{ matrix.os }}, Python ${{ matrix.python }}"
WINDOWS_NAME = "    name: ${{ matrix.os }} ${{ matrix.architecture }}, Python ${{ matrix.python }}"
UNIX_ENV = ["    env:", "      CAKE_CHROME: ${{ matrix.chrome }}"]  # the browser every browser test launches
# Each command's step name, as a list of failures shows it: the probe first, the checks in CONTRIBUTING.md's order,
# the tests last (named Tests)
STEP_NAMES = {"Python and machine": PROBE, "Nothing hard-coded": "python3 tools/check_hardcode.py",
              "Standard library only": "python3 tools/check_imports.py",
              "Standard library only, in tools": "python3 tools/check_imports.py tools",
              "Small files": "python3 tools/check_size.py"}
# Before the Python steps on Linux and macOS: what the browser tests need, each in its folder (None: the root)
BROWSER_STEPS = ["The local pages' packages", "The local pages, built", "esbuild, for cake.js",
                 "A Chromium that starts"]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_bytes_as_text(path):
    """The file's text with its line endings as they are (open() would turn a CR alone into a line's end)."""
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def rules(text):
    """The workflow's lines that say something: no blank lines, no comment lines, no comment at the end of a line."""
    return [re.sub(r"\s+#.*$", "", line) for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")]


def attribute_rules(text):
    """.gitattributes' rules as Git reads them: a line ends at LF (with the CR before it, if any), not at a CR alone;
    blank lines and comment lines (# after spaces and tabs) say nothing. A " # ..." after a rule stays: Git reads it as
    more attributes and drops the rule, "#" being no attribute's name."""
    lines = (line.removesuffix("\r") for line in text.split("\n"))
    return [line for line in lines if line.strip(" \t\r") and not line.lstrip(" \t\r").startswith("#")]


def top_level(text):
    """[(key, its lines)] for each top-level key of a workflow, in order."""
    blocks = []
    for line in rules(text):
        if line[0].isspace():
            blocks[-1][1].append(line)
        else:
            blocks.append((line.split(":", 1)[0], [line]))
    return blocks


def block(lines, head):
    """head (a line with its indent) and the lines indented further below it."""
    start = lines.index(head)
    indent = len(head) - len(head.lstrip())
    end = next((index for index in range(start + 1, len(lines))
                if len(lines[index]) - len(lines[index].lstrip()) <= indent), len(lines))
    return lines[start:end]


def steps(job):
    """The job's steps, each as its lines, in order."""
    found = []
    for line in block(job, "    steps:")[1:]:
        if line.startswith("      - "):
            found.append([line])
        else:
            found[-1].append(line)
    return found


def keys(lines, indent):
    """The keys at indent (counting a list item's dash as indent) in lines, in order."""
    return [line.strip().lstrip("- ").split(":", 1)[0] for line in lines
            if len(line) - len(line.lstrip(" -")) == indent]


def pull_request_commands():
    """The commands CONTRIBUTING.md's "Tests and checks" gives a pull request, one per line."""
    found = re.search(r"^## Tests and checks\n.*?^```sh\n(.*?)^```", read(CONTRIBUTING), re.M | re.S)
    return found.group(1).splitlines()


def on_windows(command):
    """A command of CONTRIBUTING.md as the Windows job runs it: without the scratch CAKE_HOME in front (the step's env
    gives the tests one, as PowerShell has no VAR=value prefix); python, since python.org's Python on Windows has no
    python3; and the tests with default-encoding warnings as errors and the other warnings shown (after -I), since a
    file opened there without an encoding is read and written in the code page. CONTRIBUTING.md may already have the
    switches."""
    words = SCRATCH.sub("", command).split()
    words[0] = "python"
    if "unittest" in words and "warn_default_encoding" not in words:
        words[words.index("-I") + 1:words.index("-I") + 1] = ENCODING_ERRORS
    return " ".join(words)


def minor(version):
    """"3.14.7" -> "3.14"."""
    return ".".join(version.split(".")[:2])


def pythons():
    """The oldest Python AgentCake supports and the release's, as "3.11" and "3.14"."""
    oldest = re.search(r'(?m)^requires-python = ">=([\d.]+)"$', read(PYPROJECT)).group(1)
    return oldest, minor(settings()["toolchain"]["python"])


def matrix_rows(job):
    """The rows of a job's matrix, and the strategy's other lines."""
    strategy = block(job, "    strategy:")
    rows = [line for line in strategy if line.startswith("          - ")]
    return rows, [line for line in strategy if line not in rows]


def pins(text):
    """{action: the commit it is pinned to} of a workflow's uses: lines."""
    return dict(action.split("@", 1) for action in re.findall(r"uses:\s*(\S+)", text))


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = read(WORKFLOW)
        cls.lines = rules(cls.text)
        cls.blocks = dict(top_level(cls.text))
        cls.unix = block(cls.blocks["jobs"], "  unix:")
        cls.windows = block(cls.blocks["jobs"], "  windows:")
        cls.pages = block(cls.blocks["jobs"], "  pages:")

    def the_tests_command(self):
        """CONTRIBUTING.md's one command that runs the tests."""
        tests = [command for command in pull_request_commands() if " -m unittest " in command]
        self.assertEqual(len(tests), 1, tests)
        return tests[0]

    def test_it_has_a_name_a_trigger_a_token_and_three_jobs_and_nothing_else(self):
        self.assertEqual([key for key, _ in top_level(self.text)], ["name", "on", "permissions", "jobs"])
        self.assertEqual(keys(self.blocks["jobs"], 2), ["unix", "windows", "pages"])

    def test_it_runs_when_a_test_branch_is_pushed_only(self):
        self.assertEqual(self.blocks["on"], ["on:", "  push:", '    branches: ["test-*"]'])

    def test_linux_and_macos_run_the_oldest_and_the_release_python_with_the_machines_chrome(self):
        rows, others = matrix_rows(self.unix)
        self.assertEqual(others, ["    strategy:", "      fail-fast: false", "      matrix:", "        include:"])
        self.assertEqual(sorted(rows), sorted(f'          - {{os: {os_name}, python: "{python}", chrome: '
                                              f'{CHROME[os_name]}}}' for os_name in (LINUX, MACOS)
                                              for python in pythons()))
        self.assertIn("    runs-on: ${{ matrix.os }}", self.unix)

    def test_windows_x64_runs_the_oldest_and_the_release_python_and_arm64_the_release_python(self):
        oldest, release = pythons()
        rows, others = matrix_rows(self.windows)
        self.assertEqual(others, ["    strategy:", "      fail-fast: false", "      matrix:", "        include:"])
        machines = [(X64, "x64", oldest), (X64, "x64", release), (ARM64, "arm64", release)]
        self.assertEqual(sorted(rows), sorted(f'          - {{os: {os_name}, architecture: {architecture}, '
                                              f'python: "{python}"}}' for os_name, architecture, python in machines))
        self.assertIn("    runs-on: ${{ matrix.os }}", self.windows)

    def checkout_and_python(self, job, python_with):
        """The job's first three steps: git's default branch, the checkout of the pushed commit as it is, without
        credentials, and the machine's Python; returns the steps after them."""
        branch, checkout, setup, *others = steps(job)
        self.assertEqual(branch, GIT_BRANCH_STEP)
        self.assertEqual((keys(checkout, 8), keys(setup, 8)), (["uses", "with"], ["uses", "id", "with"]))
        self.assertTrue(checkout[0].startswith("      - uses: actions/checkout@"))
        self.assertEqual(block(checkout, "        with:")[1:], ["          persist-credentials: false"])
        self.assertTrue(setup[0].startswith("      - uses: actions/setup-python@"))
        self.assertEqual(setup[1], "        id: python")
        self.assertEqual(block(setup, "        with:")[1:], python_with)
        return others

    def test_linux_and_macos_set_up_what_the_browser_tests_need_as_the_release_does_then_run_the_commands(self):
        """Node is the release's; web/'s packages and esbuild are installed with the release's command (no install
        script of any package runs), the local pages are built as the release builds them, and the Chrome must start;
        then CONTRIBUTING.md's commands as they are written there, the probe first and the tests last. No condition,
        container or other key on the job, each machine's own name, a timeout of an hour, no two steps with one name:
        no step can skip, move, or soften another."""
        self.assertEqual(keys(self.unix, 4), ["name", "runs-on", "timeout-minutes", "strategy", "env", "steps"])
        self.assertIn(UNIX_NAME, self.unix)
        self.assertEqual(block(self.unix, UNIX_NAME), [UNIX_NAME], "the name goes on in the line below")
        self.assertIn("    timeout-minutes: 60", self.unix)
        node, *commands = self.checkout_and_python(self.unix, ["          python-version: ${{ matrix.python }}"])
        self.assertEqual(keys(node, 8), ["uses", "id", "with"])
        self.assertTrue(node[0].startswith("      - uses: actions/setup-node@"))
        self.assertEqual(node[1:], ["        id: node", "        with:",
                                    f'          node-version: "{settings()["toolchain"]["node"]}"'])
        web, cakejs = settings()["web"], settings()["cakejs"]
        install, build = (" ".join(command) for command in web["commands"])
        browser = [(BROWSER_STEPS[0], web["folder"], install), (BROWSER_STEPS[1], web["folder"], build),
                   (BROWSER_STEPS[2], cakejs["tools_folder"], " ".join(cakejs["install"])),
                   (BROWSER_STEPS[3], None, "node tests/browser/chromium.mjs")]
        tests = self.the_tests_command()
        checks = [command for command in pull_request_commands() if command != tests]
        named = {run: name for name, run in STEP_NAMES.items()}
        self.assertLessEqual(set(checks), set(named), "a command of CONTRIBUTING.md that has no step name here")
        python = [("Python and machine", PROBE.replace("python ", "python3 ", 1))] + \
            [(named[run], run) for run in checks] + [("Tests", tests)]
        names = [command[0][len("      - name: "):] for command in commands]
        self.assertEqual(len(set(names)), len(names), "a list of failures tells the steps apart by their names")
        self.assertEqual(commands, [[f"      - name: {name}", f"        {AFTER_NODE}"]
                                    + ([f"        working-directory: {folder}"] if folder else [])
                                    + [f"        run: {run}"] for name, folder, run in browser]
                         + [[f"      - name: {name}", f"        {AFTER_PYTHON}", f"        run: {run}"]
                            for name, run in python])

    def test_the_browser_tests_launch_the_machines_chrome_and_nothing_else_names_a_browser(self):
        """CAKE_CHROME, the browser every browser script launches (tests/browser/chromium.mjs), is the job's, for the
        check that it starts and for the tests alike; playwright-core is web/'s own (no CAKE_PLAYWRIGHT). The pages job
        compares the pages with a browser of its own (tests/test_tests_workflow_pages.py)."""
        self.assertEqual(block(self.unix, "    env:"), UNIX_ENV)
        self.assertEqual([line for line in self.lines if "CAKE_CHROME" in line and line not in self.pages],
                         UNIX_ENV[1:])
        self.assertNotIn("CAKE_PLAYWRIGHT", self.text)

    def test_windows_runs_the_commands_with_its_own_defaults_after_its_python(self):
        """No condition, container or other key on the job, each machine's own name, a timeout of an hour, each
        machine's Python, then the commands with nothing but their name, their guard and their line, no two steps
        with one name, the tests last with their CAKE_HOME: no step can skip, move, or soften one, and the data folder
        goes with the tests' line, not with another step's."""
        self.assertEqual(keys(self.windows, 4), ["name", "runs-on", "timeout-minutes", "strategy", "steps"])
        self.assertIn(WINDOWS_NAME, self.windows)
        self.assertEqual(block(self.windows, WINDOWS_NAME), [WINDOWS_NAME], "the name goes on in the line below")
        self.assertIn("    timeout-minutes: 60", self.windows)
        commands = self.checkout_and_python(self.windows, ["          python-version: ${{ matrix.python }}",
                                                           "          architecture: ${{ matrix.architecture }}"])
        tests = on_windows(self.the_tests_command())
        checks = [on_windows(command) for command in pull_request_commands() if on_windows(command) != tests]
        named = {on_windows(run): name for name, run in STEP_NAMES.items() if name != "Python and machine"}
        self.assertLessEqual(set(checks), set(named), "a command of CONTRIBUTING.md that has no step name here")
        expected = [("Python and machine", PROBE)] + [(named[run], run) for run in checks] + [("Tests", tests)]
        names = [command[0][len("      - name: "):] for command in commands]
        self.assertEqual(len(set(names)), len(names), "a list of failures tells the steps apart by their names")
        self.assertEqual(commands, [[f"      - name: {name}", f"        {AFTER_PYTHON}", f"        run: {run}"]
                                    + (WINDOWS_TESTS_ENV if run == tests else []) for name, run in expected])

    def test_every_job_runs_what_a_pull_request_passes_and_fails_on_a_default_encoding(self):
        """Every command of CONTRIBUTING.md and nothing else in each job, besides git's default branch, the line that
        says which Python and CPU ran and, on Linux and macOS, what the browser tests need."""
        commands = pull_request_commands()
        self.assertTrue(commands)
        for command in commands:
            self.assertTrue(SCRATCH.sub("", command).startswith("python3 "), command)
        for job, expected in ((self.unix, [PROBE.replace("python ", "python3 ", 1)] + commands),
                              (self.windows, [PROBE] + [on_windows(command) for command in commands])):
            runs = [line[len("        run: "):] for line in job if line.startswith("        run: ")
                    and not line.startswith(("        run: npm ", "        run: node ")) and line != GIT_BRANCH_STEP[1]]
            self.assertEqual(len([line for line in job if "run:" in line]),
                             len([line for line in job if line.startswith("        run: ")]))  # one line, one command
            self.assertEqual(sorted(runs), sorted(expected))
        self.assertIn("python -I -X warn_default_encoding -W default -W error::EncodingWarning -m unittest discover "
                      "-s tests -v", [line[len("        run: "):] for line in self.windows if "run: " in line])

    def test_every_machine_and_every_command_reports_its_own_failures(self):
        """One machine failing does not stop the others, one command failing does not skip the ones after it, and no
        failure is taken for a pass; none runs when the Python (or, for npm and node, the Node) of the machine could not
        be set up, and in the pages job what opens the browser none when it could not be unpacked (the steps of that job
        are each compared in test_tests_workflow_pages)."""
        self.assertEqual(self.lines.count("      fail-fast: false"), 2)
        self.assertNotIn("continue-on-error", self.text)
        self.assertEqual(len(re.findall(r"(?m)^      - uses: actions/setup-python@\S+ # .+\n        id: python$",
                                        self.text)), 2)
        self.assertRegex(self.text, r"(?m)^      - uses: actions/setup-node@\S+ # .+\n        id: node$")
        for job in (self.unix, self.windows, self.pages):  # the pages job has Node only
            runs = [index for index, line in enumerate(job) if line.startswith("        run: ")]
            self.assertTrue(runs)
            for index in runs:
                if job[index] == GIT_BRANCH_STEP[1]:
                    continue  # before the checkout, when nothing is set up yet: failing, it fails the job
                step = next(start for start in range(index, -1, -1) if job[start].startswith("      - "))
                if job is self.pages:
                    guards = (AFTER_NODE, AFTER_BROWSER)
                elif job[index].startswith(("        run: npm ", "        run: node ")):
                    guards = (AFTER_NODE,)
                else:
                    guards = (AFTER_PYTHON,)
                self.assertIn(job[step + 1], [f"        {guard}" for guard in guards], job[index])

    def test_the_tests_get_a_scratch_cake_home_never_a_folder_in_the_home_folder(self):
        """CAKE_HOME, AgentCake's data folder: on Linux and macOS a new folder from mktemp, in CONTRIBUTING.md's own
        line; on Windows a folder in the runner's temporary folder, set in the tests' own env (a job's env cannot name
        runner.temp, and PowerShell has no VAR=value prefix). Nothing else sets it."""
        unix_tests = block(self.unix, "      - name: Tests")
        self.assertTrue(unix_tests[-1].startswith("        run: "), unix_tests)
        self.assertRegex(unix_tests[-1][len("        run: "):], SCRATCH)  # $(mktemp -d) quoted or not
        self.assertEqual(block(block(self.windows, "      - name: Tests"), "        env:"), WINDOWS_TESTS_ENV)
        self.assertEqual([line for line in self.lines if "CAKE_HOME" in line], [unix_tests[-1], WINDOWS_CAKE_HOME])

    def test_on_windows_the_tests_scratch_folders_are_on_the_runners_disk(self):
        """TEMP and TMP, where Python's tempfile puts a scratch folder on Windows, name the runner's temporary folder
        in the tests' own env: on the system disk, where they point by default, writing stalled now and then for
        minutes, and with it every test that writes files (a serve starting among them). Linux and macOS keep their
        own, and nothing else sets them, TMPDIR included."""
        self.assertEqual(block(block(self.windows, "      - name: Tests"), "        env:")[2:], WINDOWS_TEMP)
        self.assertEqual([line for line in self.lines if re.search(r"\b(TEMP|TMP|TMPDIR)\b", line)], WINDOWS_TEMP)

    def test_python_keeps_each_systems_defaults(self):
        """No UTF-8 mode and no encoding variables: the tests see the encoding each system gives a program (on
        Windows, its code page)."""
        for setting in ("PYTHONUTF8", "PYTHONIOENCODING", "-X utf8", "chcp", "LANG", "LC_ALL"):
            self.assertNotIn(setting, self.text)

    def test_nothing_reads_a_secret_keeps_a_credential_or_writes(self):
        """The token can only read and no checkout keeps it; no secret, token or write of any kind (a cache is
        uploaded too) is named anywhere."""
        self.assertEqual(self.blocks["permissions"], ["permissions:", "  contents: read"])
        self.assertEqual([line for line in self.lines if line.lstrip().startswith("permissions:")], ["permissions:"])
        checkouts = [line for line in self.lines if "uses: actions/checkout@" in line]
        self.assertEqual(len(checkouts), len(keys(self.blocks["jobs"], 2)))  # one a job
        self.assertEqual(self.lines.count("          persist-credentials: false"), len(checkouts))
        for writing in ("write", "secrets", "token", "TOKEN", "gh ", "upload-artifact", "cache", "ssh-key"):
            self.assertEqual([line for line in self.lines if writing in line], [], writing)

    def test_every_action_is_pinned_by_commit_as_the_release_pins_it(self):
        """Every use, in every job: two jobs set up Node, and one pin may not hide the other."""
        uses = re.findall(r"uses:\s*(\S+)", self.text)
        self.assertEqual(sorted({use.split("@", 1)[0] for use in uses}),
                         ["actions/checkout", "actions/setup-node", "actions/setup-python"])
        release = pins(read(RELEASE_WORKFLOW))
        for use in uses:
            self.assertRegex(use, r"^[\w-]+/[\w-]+@[0-9a-f]{40}$")
            action, pin = use.split("@", 1)
            self.assertEqual(pin, release[action], use)

    def test_no_other_workflow_runs_the_tests(self):
        """windows.yml, which ran the Windows job on windows-test-<name> branches, is this file's windows job now; the
        others run for a release. GitHub runs the .yml and .yaml files of the folder; another file there (Finder's, an
        editor's) runs nothing."""
        workflows = [name for name in os.listdir(os.path.dirname(WORKFLOW)) if name.endswith((".yml", ".yaml"))]
        self.assertEqual(sorted(workflows), ["image.yml", "pypi.yml", "release.yml", "tests.yml"])


class LineEndings(unittest.TestCase):
    def test_text_files_are_checked_out_with_lf_line_endings_on_every_system(self):
        """The first rule makes every text file LF; the others mark the images and fonts, and nothing else, as binary:
        no later rule brings another line ending back for some files, and no text file is taken for binary."""
        self.assertEqual(attribute_rules(read_bytes_as_text(ATTRIBUTES)),
                         ["* text=auto eol=lf", "*.png binary", "*.ttf binary", "*.ico binary"])


if __name__ == "__main__":
    unittest.main()
