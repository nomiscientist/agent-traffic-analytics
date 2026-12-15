"""`agentcake doctor`'s lines on server mode's settings, which need no connection: agentcake/doctor_mode.py.

    python3 -I -m unittest discover -s tests -p test_doctor_mode.py -v      (from the AgentCake folder)

A server with neither path_prefix nor public_url (AgentCake at the root of the site's paths) is a WARN: another
computer that copies the server's settings has nothing that names the server (site_setup.names_a_server), so it runs on
its own instead. The line says how to put AgentCake under /cake, as SERVER.md does. A server under a path or on a
subdomain has no such line, and neither has this computer alone.

A public listener on a computer whose data folder is inside the user's home folder is a WARN in conditional words:
0.6.4's guide told the path route's computers to copy the server's public_listen, and such a computer listens on that
address at its next start. A server installed as the Dockerfile and SERVER.md's systemd steps say has the data folder,
/var/lib/cake, as its account's home folder: the home folder itself is not inside it, so it has no such line. A data
folder inside the home folder written otherwise (its name in other letter case on a file system that ignores it,
Windows' long-path prefix) is found all the same. The line gives the commands that turn the listener off; the second sets an empty value. No way of writing
an empty argument gives a Windows program an empty value in both Windows PowerShell 5.1, which drops "", and PowerShell
7, which after the stop-parsing token (--%) passes two quote characters: on Windows the command passes a space, which
config set strips. A .pyz built the way a release's is (test_paths.py) prints the commands in doctor, and they run: in
sh, and on Windows in Windows PowerShell (powershell.exe, 5.1) and PowerShell 7 (pwsh.exe) where it is installed.
Afterwards public_listen is empty, not a space or two quote characters.

Each test has a user's home folder of its own ($HOME, and $USERPROFILE, which Windows reads instead), so where the
data folder is (CAKE_HOME) does not depend on where this computer keeps its temporary files: on Windows they are in the
user's home folder.
"""
import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]
import cake_home  # noqa: E402
import test_paths  # noqa: E402  (its .pyz, built the way a release's is)
from agentcake import config, doctor, doctor_mode, doctor_public, geoip, paths, wording  # noqa: E402
from cake_server import free_port  # noqa: E402
from doctor_public_fixtures import FakeNet  # noqa: E402

SUBDOMAIN = "https://cake.brewbean.example"
ROOT_FIX = "config set path_prefix /cake"  # the command the line of a server at the root gives
LISTEN_OFF = "config set public_listen "  # the command that turns a public listener off, before its empty value
LISTEN_FIX = LISTEN_OFF + '""'  # with it
LISTEN_FIX_WINDOWS = LISTEN_OFF + "' '"  # on Windows: a space, which config set strips
COMMANDS = re.compile(r"run  (.+?)  and then  (.+?)  on this computer")  # the two commands in the listener's line


def listen_fix():
    """The command that turns a public listener off, as this system's doctor prints it."""
    return LISTEN_FIX_WINDOWS if paths.windows() else LISTEN_FIX


class Printed(unittest.TestCase):
    """A scratch data folder outside a scratch home folder, a $CAKE_PORT nothing listens on, and a network where no
    name resolves (doctor_public_fixtures.FakeNet)."""

    def setUp(self):
        self.user_home = tempfile.mkdtemp(prefix="cake-test-user-")
        self.addCleanup(shutil.rmtree, self.user_home, True)
        self.data = tempfile.mkdtemp(prefix="cake-test-")
        self.addCleanup(shutil.rmtree, self.data, True)
        env = mock.patch.dict(os.environ, {"CAKE_HOME": self.data, "CAKE_PORT": str(free_port()),
                                           "HOME": self.user_home, "USERPROFILE": self.user_home})
        env.start()
        self.addCleanup(env.stop)

    def printed(self, **settings):
        config.save_user(**settings)
        out, net = io.StringIO(), FakeNet(None, {}, {})
        with contextlib.redirect_stdout(out), mock.patch.object(doctor_public, "Network", lambda: net):
            doctor.doctor()
        return out.getvalue()

    def warnings_with(self, printed, words):
        return [line for line in printed.splitlines() if line.startswith("[WARN] ") and words in line]


class AServerAtTheRoot(Printed):
    def test_warns_that_another_computer_cannot_switch_to_it_and_says_how_to_put_it_under_a_path(self):
        printed = self.printed(public_listen=f"127.0.0.1:{free_port()}", path_prefix="", public_url="")
        lines = self.warnings_with(printed, ROOT_FIX)
        self.assertEqual(len(lines), 1, printed)
        self.assertIn("SERVER.md", lines[0])
        line = wording.text("doctor_line", verdict=wording.text("doctor_warn"), check=wording.text("doctor_mode_path"),
                            info=wording.text("doctor_mode_root", launcher=paths.launcher()))
        self.assertEqual(lines[0], line)

    def test_a_server_under_a_path_or_on_a_subdomain_has_no_such_line(self):
        for prefix, public_url in (("/cake", ""), ("", SUBDOMAIN), ("/cake", SUBDOMAIN)):
            with self.subTest(path_prefix=prefix, public_url=public_url):
                printed = self.printed(public_listen=f"127.0.0.1:{free_port()}", path_prefix=prefix,
                                       public_url=public_url)
                self.assertEqual(self.warnings_with(printed, ROOT_FIX), [])

    def test_this_computer_alone_has_no_such_line(self):
        self.assertEqual(self.warnings_with(self.printed(public_listen="", path_prefix=""), ROOT_FIX), [])


class AListenerCopiedFromAServer(Printed):
    def in_the_home_folder(self):
        cake_home.home_at(self.addCleanup, os.path.join(self.user_home, ".cake"))

    def test_with_the_data_folder_in_the_home_folder_it_warns_and_says_how_to_turn_it_off(self):
        self.in_the_home_folder()
        listen = f"0.0.0.0:{free_port()}"
        printed = self.printed(public_listen=listen, path_prefix="/cake")
        lines = self.warnings_with(printed, listen_fix())
        self.assertEqual(len(lines), 1, printed)
        self.assertIn(listen, lines[0])
        self.assertEqual(COMMANDS.search(lines[0]).groups()[0], paths.launcher() + " stop")
        line = wording.text("doctor_line", verdict=wording.text("doctor_warn"),
                            check=wording.text("doctor_mode_server"),
                            info=wording.text("doctor_mode_listen", listen=listen, launcher=paths.launcher()))
        self.assertEqual(lines[0], line)

    def test_a_server_with_its_data_folder_outside_the_home_folder_has_no_such_line(self):
        printed = self.printed(public_listen=f"0.0.0.0:{free_port()}", path_prefix="/cake")
        self.assertEqual(self.warnings_with(printed, LISTEN_OFF), [])

    def test_a_server_installed_as_the_guides_say_has_no_such_line(self):
        for guide in ("Dockerfile", "SERVER.md"):  # the cake account's home folder is the data folder
            with open(os.path.join(ROOT, guide), encoding="utf-8") as f:
                written = f.read()
            homes = set(re.findall(r"--home-dir (\S+)", written))
            self.assertEqual(len(homes), 1, guide)
            self.assertEqual(set(re.findall(r"CAKE_HOME=([^\s'\"]+)", written)), homes, guide)
        os.environ.update(HOME=self.data, USERPROFILE=self.data)  # put back by setUp's patch
        printed = self.printed(public_listen=f"0.0.0.0:{free_port()}", path_prefix="/cake")
        self.assertEqual(self.warnings_with(printed, LISTEN_OFF), [])

    def test_a_data_folder_in_the_home_folder_written_otherwise_warns_too(self):
        written, name = [], os.path.basename(self.user_home)
        other_case = os.path.join(os.path.dirname(self.user_home), name.swapcase())
        if os.path.isdir(other_case) and os.path.samefile(other_case, self.user_home):  # a file system ignoring case
            written.append(os.path.join(other_case, ".cake"))
        if paths.windows():
            written.append("\\\\?\\" + os.path.join(self.user_home, ".cake"))
        if not written:
            self.skipTest("a file system that minds letter case, not Windows")
        for data in written:
            with self.subTest(data):
                cake_home.home_at(self.addCleanup, data)
                printed = self.printed(public_listen=f"0.0.0.0:{free_port()}", path_prefix="/cake")
                self.assertEqual(len(self.warnings_with(printed, listen_fix())), 1, printed)

    def test_this_computer_alone_has_no_such_line(self):
        self.in_the_home_folder()
        self.assertEqual(self.warnings_with(self.printed(public_listen="", path_prefix="/cake"), LISTEN_OFF), [])

    def test_on_windows_the_empty_value_is_a_space_which_config_set_strips(self):
        self.in_the_home_folder()
        config.save_user(public_listen=f"0.0.0.0:{free_port()}", path_prefix="/cake")
        with mock.patch.object(paths, "windows", lambda: True):
            lines = doctor_mode.mode_checks(config.load_cfg())
            infos = [info for _, _, info in lines if LISTEN_OFF in info]
            self.assertEqual(len(infos), 1, lines)
            self.assertEqual(COMMANDS.search(infos[0]).groups()[1], f"{paths.launcher()} {LISTEN_FIX_WINDOWS}")
        self.assertEqual(config.coerce("public_listen", " "), "")


class OnWindows(Printed):
    """Windows is no server (INSTALL.md): a public listener there, with or without trust_lb, is a WARN, first of the
    server mode's lines, that says so, that visitor locations are off and that a server runs Linux, as INSTALL.md says,
    in at most 5 sentences and 54 words, as every line of doctor's (tests/test_doctor_line_length.py). A system that is
    no server is stood in (geoip.server_system) where doctor runs whole, so that the rest of it runs as on this one."""

    def line(self):
        return wording.text("doctor_line", verdict=wording.text("doctor_warn"),
                            check=wording.text("doctor_mode_server"), info=wording.text("doctor_mode_windows_server"))

    def printed_on(self, server_system, **settings):
        with mock.patch.object(geoip, "server_system", lambda: server_system):
            return self.printed(**settings)

    def test_a_public_listener_is_told_that_its_system_is_no_server(self):
        for trust_lb in (True, False):
            with self.subTest(trust_lb=trust_lb):
                printed = self.printed_on(False, public_listen=f"0.0.0.0:{free_port()}", path_prefix="/cake",
                                          trust_lb=trust_lb)
                self.assertEqual([line for line in printed.splitlines() if line == self.line()], [self.line()],
                                 printed)

    def test_the_line_names_windows_linux_and_the_guide_in_at_most_5_sentences_and_54_words(self):
        info = wording.text("doctor_mode_windows_server")
        for words in ("Windows", "Linux", f"{wording.product()['source']}/INSTALL.md"):
            self.assertIn(words, info)
        self.assertLessEqual(len(re.findall(r"\.(?:\s|$)", info)), 5, info)
        self.assertLessEqual(len(info.split()), 54, info)

    def test_windows_is_the_system_that_is_no_server(self):
        config.save_user(public_listen=f"0.0.0.0:{free_port()}", path_prefix="/cake")
        for windows in (True, False):
            with self.subTest(windows=windows), mock.patch.object(paths, "windows", lambda: windows):
                lines = doctor_mode.mode_checks(config.load_cfg())
                self.assertEqual(lines[:1] == [(wording.text("doctor_mode_server"), doctor_mode.WARN,
                                                wording.text("doctor_mode_windows_server"))], windows, lines)

    def test_this_computer_alone_and_a_server_system_have_no_such_line(self):
        self.assertNotIn(self.line(), self.printed_on(False, public_listen="", path_prefix="/cake"))
        self.assertNotIn(self.line(), self.printed_on(True, public_listen=f"0.0.0.0:{free_port()}",
                                                      path_prefix="/cake", trust_lb=True))


class TheCommandItPrints(test_paths.Scratch):
    """doctor from a .pyz on a computer whose data folder (the scratch folder's home) is in the user's home folder (the
    scratch folder): the commands of its listener's line, run in each shell this computer has."""
    LISTEN = "0.0.0.0:8080"

    def commands(self, pyz):
        env = dict(self.env, HOME=self.scratch, USERPROFILE=self.scratch)
        printed = subprocess.run([sys.executable, pyz, "doctor"], env=env, capture_output=True, encoding="utf-8",
                                 errors="replace")  # AgentCake writes UTF-8 on Windows, whatever the code page
        lines = [line for line in printed.stdout.splitlines() if line.startswith("[WARN] ") and listen_fix() in line]
        self.assertEqual(len(lines), 1, printed.stdout + printed.stderr)
        self.assertIn(paths.quoted(pyz), lines[0])
        return COMMANDS.search(lines[0]).groups()

    def shells(self):
        if os.name != "nt":
            return {"sh": ["sh", "-c"]}
        return {name: [name, "-NoProfile", "-NonInteractive", "-Command"] for name in ("powershell.exe", "pwsh.exe")}

    def test_turn_the_listener_off_in_each_shell(self):
        config.save_user(public_listen=self.LISTEN, path_prefix="/cake")
        commands = self.commands(self.build_pyz())
        for name, shell in self.shells().items():
            with self.subTest(name):
                if not shutil.which(name):
                    self.skipTest(f"no {name} on this computer")
                config.save_user(public_listen=self.LISTEN)
                for command in commands:
                    ran = subprocess.run(shell + [command], env=self.env, capture_output=True, encoding="utf-8",
                                         errors="replace")
                    self.assertEqual(ran.returncode, 0, f"{command}\n{ran.stdout}{ran.stderr}")
                self.assertEqual(config.load_cfg()["public_listen"], "")


if __name__ == "__main__":
    unittest.main()
