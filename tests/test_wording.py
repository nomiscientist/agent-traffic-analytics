"""agentcake/wording.py: the words AgentCake prints, and the address of every document of the repository they name.

A wheel and a .pyz carry the package only: SERVER.md, PRIVACY.md and the other documents are in the repository (and
the release folder). So a sentence that names one gives its address too, the repository at this version's tag:
{source}, which product() fills from data/product.json and the version, so no release writes it by hand. The guide a
coding agent follows, INSTALL.md, is {guide}: the raw file at the same tag, the address README's install sentence gives.
On Windows the commands people run are PowerShell's: an entry with a Windows variant (its name and _windows) is printed
there instead, and only there; each variant stands beside an entry of the same kind and is that entry with the changes
WINDOWS_CHANGES lists, so a change to the entry that misses its variant fails here. On Windows no entry holds a command
Windows PowerShell 5.1 cannot run as written.

    python3 -I -m unittest discover -s tests -p test_wording.py -v      (from the repository root)
"""
import json
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import agentcake  # noqa: E402
from agentcake import datafiles, paths, wording  # noqa: E402

DOCUMENT = re.compile(r"[A-Za-z0-9_./-]+\.md\b")
# What each Windows variant changes in its entry, and nothing else. Windows PowerShell 5.1 has no zip and no &&, its
# curl is another command (Invoke-WebRequest), its kill leaves running the node that a dev server's npm.cmd started,
# under its default policy it runs no npm.ps1 (the npm that Node's installer gives PowerShell), and bin/agentcake is
# an sh script; a Windows folder or file has an access list, not the permissions doctor reads elsewhere or mode 600.
WINDOWS_CHANGES = {
    "site_sentence": [("with curl or", "with curl.exe or")],
    "web_not_built": [("npm ci --ignore-scripts && npm run build",
                       "npm.cmd ci --ignore-scripts  and then  npm.cmd run build")],
    **{entry: [("npm install ./{folder}", "npm.cmd install ./{folder}")]
       for entry in ("setup_site_mw_express", "setup_site_mw_next", "setup_site_mw_hono",
                     "doctor_site_middleware_package")},
    "doctor_site_middleware_unlisted": [("npm install --save-prod", "npm.cmd install --save-prod")],
    "eval_from_checkout": [("Run the checkout's bin/{command} eval.",
                            "Run  {python} -I {command}\\__main__.py eval  in the checkout's folder.")],
    "eval_no_thresholds": [("Run the checkout's bin/{command} eval,",
                            "Run  {python} -I {command}\\__main__.py eval  in the checkout's folder,")],
    **{entry: [("stop only that process (kill <PID>),\n  never by port or name",
                "stop only that process and the programs it\n  started (taskkill /PID <PID> /T /F), never by port or name")]
       for entry in ("setup_site_check", "setup_site_check_server")},
    "setup_site_plugin_elsewhere": [("cd {folder} && zip -r ~/{zip_name}.zip {zip_name}",
                                     "{python} -I -m zipfile -c {zip} {plugin}")],
    "doctor_replays_blocked": [("though its permissions allow it", "though it is in the user's own folder")],
    "secret_created": [(" (mode 600, not printed)", " (not printed)")],
    "did_not_stop": [("kill -9 {pid}", "taskkill /PID {pid} /F")],
    **{entry: [("ps -p {pid} -o command=", '(Get-CimInstance Win32_Process -Filter "ProcessId={pid}").CommandLine'),
               ("kill {pid}", "taskkill /PID {pid} /F")]
       for entry in ("stop_unsure_running", "delete_unsure_running")},
    "delete_unchecked": [("lsof -ti tcp:{port} -sTCP:LISTEN",
                          "(Get-NetTCPConnection -LocalPort {port} -State Listen).OwningProcess"),
                         ("kill <PID>", "taskkill /PID <PID> /F")],
    "doctor_mode_listen": [('{launcher} config set public_listen ""', "{launcher} config set public_listen ' '")],
}
# As written, Windows PowerShell 5.1 can't run it: sh's &&, ||, $(...), export, 2>/dev/null, sh scripts and pipes into
# sh, the Unix commands Windows has not (zip, kill, rm -rf, cp -r, chmod, which, lsof, xargs, sudo, xdg-open), curl
# (PowerShell's alias for its own web command), bin/agentcake (an sh script), and npm (Node's npm.ps1, which
# PowerShell's default policy does not run).
POSIX_ONLY = re.compile(r"&&|\|\||\$\(|\bexport [A-Za-z_]+=|2>/dev/null|\|\s*sh\b|\b(?:ba)?sh [.~/]|\bzip -r\b|\bkill <|"
                        r"\brm -rf?\b|\bcp -r\b|\bchmod\b|\bwhich -a\b|\blsof\b|\bxargs\b|\bsudo\b|\bxdg-open\b|"
                        r"\bcurl\b(?!\.exe)|\bbin/|\bnpm (?:ci|install|run)\b")
# An empty argument. Windows PowerShell 5.1 drops one when it starts a program, and after PowerShell's stop-parsing token
# (--%) PowerShell 7 passes two quote characters instead (both seen on GitHub's Windows machines): no way of writing it
# gives a program an empty value in both. A command on Windows passes a space, which config set strips (config.coerce).
# It ends a line, or comes before a space or before the backtick that closes a command in Markdown.
EMPTY_ARGUMENT = re.compile(r"""(?<=\s)(?:""|'')(?=[\s`]|$)""")
# api.en.json: a note, the On a server tab's Linux lines, and the commands that set the dashboard password on the
# Linux server that opens the dashboard at a web address (api/login.py)
NOT_FOR_THIS_COMPUTER = ("$comment", "setup_server", "login")
# Printed off Windows only: stop takes an answer for an AgentCake from before 0.6.5 on macOS and Linux alone, as none
# ran on Windows (daemon.stop; test_next_steps.py's OlderOnWindows), and says a signal was refused there alone, as it
# signals nothing on Windows (daemon._signal_to_stop)
ELSEWHERE_ONLY = ("stop_older_running", "stop_not_allowed")
WORD_FILES = ("copy.en.json", "api.en.json", "coverage.en.json", "judging.en.json")
RELEASE_SETTINGS = os.path.join(ROOT, "tools", "releasing", "release.json")


def joined(entry):
    """A copy entry as one string: a list of lines joined, a table as JSON."""
    if isinstance(entry, list):
        return "\n".join(entry)
    return entry if isinstance(entry, str) else json.dumps(entry)


def strings(value, where=""):
    """Every string of a word file, with where it is."""
    if isinstance(value, dict):
        for key, inner in value.items():
            if not key.startswith(("$", "_")):
                yield from strings(inner, f"{where}.{key}")
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from strings(inner, f"{where}[{index}]")
    elif isinstance(value, str):
        yield where, value


def repository_documents(text):
    """The documents of the repository a text names that the package does not carry."""
    return [name for name in DOCUMENT.findall(text)
            if os.path.isfile(os.path.join(ROOT, name)) and not name.startswith("agentcake/")]


def without_comments(source):
    """A page's source without its comments (/* … */, {/* … */} and // to the end of a line)."""
    return re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", source, flags=re.S))


class Source(unittest.TestCase):
    def test_source_is_the_repository_at_this_versions_tag(self):
        with open(RELEASE_SETTINGS, encoding="utf-8") as f:
            tag = json.load(f)["tag_prefix"] + agentcake.__version__
        self.assertEqual(wording.product()["source"],
                         f"https://github.com/tartini-ai/agent-traffic-analytics/blob/{tag}")

    def test_every_document_a_sentence_names_comes_with_its_address(self):
        named = 0
        for name in WORD_FILES:
            with open(os.path.join(ROOT, "agentcake", "data", name), encoding="utf-8") as f:
                words = json.load(f)
            for where, text in strings(words):
                for document in repository_documents(text):
                    named += 1
                    with self.subTest(f"{name}{where}: {document}"):
                        self.assertIn("{source}/" + document, text)
        self.assertGreater(named, 0)

    def test_every_document_a_page_names_links_to_its_address(self):
        """The local pages name a document only as a DocumentLink, which links to it at {source} (vite.config.ts)."""
        named = 0
        for folder, _, files in os.walk(os.path.join(ROOT, "web", "src")):
            for file in files:
                if not file.endswith(".tsx"):
                    continue
                with open(os.path.join(folder, file), encoding="utf-8") as f:
                    text = without_comments(f.read())
                for document in repository_documents(text):
                    named += 1
                    with self.subTest(f"{file}: {document}"):
                        self.assertNotIn(document, re.sub(r'<DocumentLink path="[^"]+" />', "", text))
        self.assertGreater(named, 0)

    def test_the_address_is_filled_in_where_the_words_are_printed(self):
        sentence = wording.text("site_sentence", launcher="agentcake")
        self.assertIn(wording.product()["guide"], sentence)
        self.assertNotIn("{guide}", sentence)

    def test_the_sentence_asks_for_network_access_when_the_download_fails_in_readmes_words(self):
        """An agent whose sandbox has no network cannot read the guide, so the sentence it was given is all it has;
        the local page's and setup --print's say what README's install instructions say."""
        sentence = wording.text("site_sentence", launcher="agentcake")
        asked = "If the download fails, ask for network access."
        self.assertIn(asked, sentence)
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn(asked, f.read())
        self.assertLess(sentence.index("download the guide"), sentence.index(asked))


class WindowsVariants(unittest.TestCase):
    """wording.raw() and text() on Windows (paths.windows() stood in) and elsewhere, with a made-up copy file."""

    COPY = {"step": "run  {launcher} start  (sh)",
            "step" + wording.WINDOWS_SUFFIX: "run  {launcher} start  (PowerShell)",
            "plain": "the same everywhere"}

    def words(self, windows):
        real = datafiles.load
        made_up = mock.patch.object(datafiles, "load", side_effect=lambda name: self.COPY if name == wording.COPY_FILE
                                    else real(name))
        return made_up, mock.patch.object(paths, "windows", return_value=windows)

    def test_on_windows_an_entry_with_a_windows_variant_prints_the_variant(self):
        made_up, platform = self.words(windows=True)
        with made_up, platform:
            self.assertEqual(wording.text("step", launcher="agentcake"), "run  agentcake start  (PowerShell)")

    def test_elsewhere_the_entry_itself_prints(self):
        made_up, platform = self.words(windows=False)
        with made_up, platform:
            self.assertEqual(wording.text("step", launcher="agentcake"), "run  agentcake start  (sh)")

    def test_an_entry_without_a_variant_prints_on_windows_too(self):
        made_up, platform = self.words(windows=True)
        with made_up, platform:
            self.assertEqual(wording.raw("plain"), "the same everywhere")

    def test_every_variant_stands_beside_an_entry_of_the_same_kind(self):
        copy = datafiles.load(wording.COPY_FILE)
        for name in [name for name in copy if name.endswith(wording.WINDOWS_SUFFIX)]:
            with self.subTest(name):
                entry = name[:-len(wording.WINDOWS_SUFFIX)]
                self.assertIn(entry, copy)
                self.assertIs(type(copy[name]), type(copy[entry]))

    def test_every_variant_is_its_entry_with_the_changes_windows_needs(self):
        copy = datafiles.load(wording.COPY_FILE)
        variants = {name[:-len(wording.WINDOWS_SUFFIX)] for name in copy if name.endswith(wording.WINDOWS_SUFFIX)}
        self.assertEqual(variants, set(WINDOWS_CHANGES))
        for entry, changes in WINDOWS_CHANGES.items():
            with self.subTest(entry):
                changed = joined(copy[entry])
                for posix, windows in changes:
                    self.assertEqual(changed.count(posix), 1, posix)
                    changed = changed.replace(posix, windows)
                self.assertEqual(changed, joined(copy[entry + wording.WINDOWS_SUFFIX]))

    def test_on_windows_no_entry_holds_a_command_windows_powershell_cannot_run(self):
        copy = datafiles.load(wording.COPY_FILE)
        with mock.patch.object(paths, "windows", return_value=True):
            for entry in [name for name in copy if name not in ("about", *ELSEWHERE_ONLY)
                          and not name.endswith(wording.WINDOWS_SUFFIX)]:
                with self.subTest(entry):
                    self.assertIsNone(POSIX_ONLY.search(joined(wording.raw(entry))))

    def test_on_windows_no_command_passes_an_empty_argument(self):
        words = {f"copy {name}": joined(text) for name, text in self.on_windows().items()}
        words.update({f"api {name}": joined(text) for name, text in datafiles.load("data/api.en.json").items()
                      if name not in NOT_FOR_THIS_COMPUTER})
        for name, text in words.items():
            with self.subTest(name):
                self.assertEqual([line for line in text.splitlines() if EMPTY_ARGUMENT.search(line)], [])

    def test_the_empty_argument_is_found_where_a_command_can_print_it(self):
        """At the end of a line, before a space, and before the backtick that closes a command in Markdown; not a
        space in quotes, which Windows' commands pass."""
        command = wording.product()["command"]
        for line in (f'  {command} config set public_listen ""', f"run  {command} config set path_prefix ''  and then",
                     f'run `{command} config set public_listen ""`.', f"run `{command} config set path_prefix ''` there"):
            with self.subTest(line):
                self.assertIsNotNone(EMPTY_ARGUMENT.search(line))
        self.assertIsNone(EMPTY_ARGUMENT.search(f"run `{command} config set public_listen ' '` there"))

    def on_windows(self):
        """Each entry of copy.en.json as Windows prints it."""
        copy = datafiles.load(wording.COPY_FILE)
        with mock.patch.object(paths, "windows", return_value=True):
            return {name: wording.raw(name) for name in copy if name != "about" and not name.endswith(
                wording.WINDOWS_SUFFIX)}

    def test_the_commands_the_pages_give_for_this_computer_run_in_powershell_too(self):
        """They have no Windows variant (answers.words() reads api.en.json as it is). The On a server tab's lines are
        for a Linux server."""
        words = datafiles.load("data/api.en.json")
        for entry in [name for name in words if name not in NOT_FOR_THIS_COMPUTER]:
            with self.subTest(entry):
                self.assertIsNone(POSIX_ONLY.search(joined(words[entry])))


class Guide(unittest.TestCase):
    """The local page's sentence and README's install sentence send a coding agent to the same guide: INSTALL.md at
    this version's tag as a raw file, which curl and the GitHub CLI download as Markdown. The page at {source} is HTML,
    which an agent that downloads it can't read reliably."""

    def test_guide_is_the_raw_install_md_at_this_versions_tag(self):
        with open(RELEASE_SETTINGS, encoding="utf-8") as f:
            tag = json.load(f)["tag_prefix"] + agentcake.__version__
        self.assertEqual(wording.product()["guide"],
                         f"https://raw.githubusercontent.com/tartini-ai/agent-traffic-analytics/{tag}/INSTALL.md")

    def test_readme_names_the_same_guide(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn(wording.product()["guide"], f.read())


if __name__ == "__main__":
    unittest.main()
