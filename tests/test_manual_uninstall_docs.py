"""What docs/manual-install.md and its Chinese translation remove when a person uninstalls AgentCake, against the code
and the files that the release installs, and what stopping it keeps. tests/manual_docs.py holds what this module
shares with tests/test_manual_install_docs.py and tests/test_manual_upgrade_docs.py.

    python3 -I -m unittest discover -s tests -v      (from the AgentCake folder)

Every command of the manual that deletes, removes or disables something is whole and removes only what the release
installed: uv's package and its Python, the default data folder, docker-compose.yml's containers, images and volumes
(the volumes only in the step that keeps or deletes the data, each choice the volumes of one service),
deploy/cake.service's folders, unit and user, SERVER.md's place for the program and the caddy package. The data folder
it names is the one AgentCake uses without CAKE_HOME, read from its code. Stopping AgentCake shows only the commands
that stop and start it, so it removes nothing.
"""
import os
import re
import sys
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from cake_server import ROOT  # noqa: E402  (needs the path above)
from manual_docs import (FENCED, INLINE_CODE, MANUAL_EN, MANUAL_ZH, SERVER_MD, ManualDocuments, commands,  # noqa: E402
                         default_data_folder, read_here, shown_in_order, whole_steps, windows_path)
from deploy_files import compose_file  # noqa: E402
from test_install_docs import code_blocks, part, section  # noqa: E402
from tools.releasing import settings as release_settings  # noqa: E402
from tools.releasing.project import Project  # noqa: E402

COMPOSE_FILE = os.path.join(ROOT, "docker-compose.yml")
SERVICE_FILE = os.path.join(ROOT, "deploy", "cake.service")

# How SERVER.md's systemd steps add AgentCake's site to Caddy: the dated copy of the package's Caddyfile that they save
# first, AgentCake's Caddyfile beside it, and the line at its end that imports AgentCake's. Each manual's uninstall
# removes all three.
CADDY_INSTALL = re.compile(r"^sudo install -m 644 deploy/Caddyfile (/etc/caddy/\S+)$", re.M)
CADDY_IMPORT = re.compile(r"^sudo sed -i '\$a (import \S+)' /etc/caddy/Caddyfile$", re.M)
CADDY_COPY = re.compile(r"^sudo cp -p /etc/caddy/Caddyfile (/etc/caddy/Caddyfile\.\S+)\$\(date \+%F\)$", re.M)
# A command that deletes, removes or disables something, at the start of a code block's line or of inline code.
DESTRUCTIVE = re.compile(r"(?:sudo )?(?:rm|userdel|deluser|apt(?:-get)? (?:purge|remove|autoremove)|"
                         r"Remove-Item|rmdir|rd|ri|del|erase|"  # PowerShell's, and its other names for it
                         r"docker (?:compose down|rmi|image (?:rm|prune)|volume (?:rm|prune)|system prune)|"
                         r"systemctl disable|uv (?:tool|python) uninstall)(?:\s|$)")
# Each manual's section that stops AgentCake, and the only commands that it may show: those that stop and start it.
STOP = {MANUAL_EN: "Stop AgentCake", MANUAL_ZH: "停止 AgentCake"}
STOP_COMMANDS = {"agentcake stop", "agentcake start", "docker compose stop", "docker compose start",
                 "sudo systemctl stop cake", "sudo systemctl start cake"}
# Each manual's part that uninstalls AgentCake run by Docker Compose, and how its step that keeps or deletes the data
# begins: the only step of the part with a `docker volume` command.
DOCKER = {MANUAL_EN: ("On a server with Docker Compose", "Keep or delete the data."),
          MANUAL_ZH: ("在使用 Docker Compose 的服务器上", "保留或删除数据。")}
# Where each manual names the data folder on your computer: "Keep or delete the data folder, `~/.cake`."
DATA_FOLDER = {MANUAL_EN: re.compile(r"data folder, `(~/[^`]+)`"), MANUAL_ZH: re.compile(r"数据文件夹 `(~/[^`]+)`")}


def compose_volumes():
    """{service: the names of the named volumes that it mounts, in order}, in docker-compose.yml's order: each service's
    `volumes:` lines that name a volume (a file of the folder starts with . or /), by the volume's own name."""
    text = read_here(COMPOSE_FILE)
    services, volumes = text.split("\nservices:\n", 1)[1].split("\nvolumes:\n", 1)
    names = dict(re.findall(r"^  ([\w-]+):\n    name: (\S+)$", volumes, re.M))
    found = {}
    for service, body in re.findall(r"^  ([\w-]+):\n((?:(?:    |#).*\n)*)", services, re.M):
        mounts = re.search(r"^    volumes:\n((?:      - .*\n)+)", body, re.M)
        keys = re.findall(r"^      - ([\w-]+):", mounts.group(1), re.M) if mounts else []
        if keys:
            found[service] = [names[key] for key in keys]
    return found


class ManualUninstallDocuments(ManualDocuments):
    """What a person removes to uninstall AgentCake by hand is what the release installed, and only that."""

    def test_uv_uninstalls_the_package_that_it_installed(self):
        name = Project(ROOT, release_settings.load()).name
        self.assertIn(f"uv tool uninstall {name}", commands(self.en))

    def test_the_local_data_folder_is_agentcakes_default(self):
        default = default_data_folder()
        for path, markdown in self.manuals.items():
            self.assertEqual(set(DATA_FOLDER[path].findall(markdown)), {default}, os.path.relpath(path, ROOT))
        self.assertIn(f"rm -rf {default}", commands(self.en))

    def test_each_choice_removes_the_docker_volumes_of_one_service(self):
        """Each manual's `docker volume rm` commands, in code blocks and inline, in the order of the manual: the data's
        choice removes AgentCake's volume and nothing else, then the certificates' choice Caddy's, so a volume moved to
        the other choice fails. All of them are in the Docker part's step that keeps or deletes the data, and no other
        part of the manual shows a `docker volume` command, so a volume that another step removes, before the reader
        chooses or in another setup's part, fails too."""
        volumes = compose_volumes()
        self.assertEqual(set(volumes), {"agentcake", "caddy"}, volumes)  # the services that mount a volume
        expected = ["docker volume rm " + " ".join(volumes[service]) for service in ("agentcake", "caddy")]
        for path, markdown in self.manuals.items():
            heading, keep = DOCKER[path]
            holding, = [step for step in whole_steps(part(markdown, heading)) if step.startswith(keep)]
            self.assertEqual([line for line in shown_in_order(holding) if line.startswith("docker volume")],
                             expected, os.path.relpath(path, ROOT))
            elsewhere = shown_in_order(markdown.replace(holding, "", 1))
            self.assertEqual([line for line in elsewhere if "docker volume" in line], [], os.path.relpath(path, ROOT))

    def test_stopping_removes_nothing(self):
        """The commands of each manual's section that stops AgentCake, in code blocks and inline, are only those that
        stop and start it: none deletes, removes or disables anything, whatever its options, not even what an
        uninstall removes."""
        for path, markdown in self.manuals.items():
            stop = shown_in_order(section(markdown, STOP[path]))
            self.assertTrue(stop, path)
            self.assertEqual(set(stop) - STOP_COMMANDS, set(), os.path.relpath(path, ROOT))

    def test_the_caddy_lines_removed_are_the_ones_server_md_adds(self):
        systemd = section(read_here(SERVER_MD), "Install with systemd")
        installed, = CADDY_INSTALL.findall(systemd)
        imported, = CADDY_IMPORT.findall(systemd)
        copy, = CADDY_COPY.findall(systemd)
        for path, markdown in self.manuals.items():
            with self.subTest(manual=os.path.relpath(path, ROOT)):
                self.assertIn(f"`{installed}`", markdown)
                self.assertIn(f"`{imported}`", markdown)
                self.assertRegex(markdown, re.escape(f"`{copy}") + r"\d{4}-\d\d-\d\d`")  # the copy to delete
        self.assertNotIn("deploy/Caddyfile /etc/caddy/Caddyfile\n", systemd, "the package's Caddyfile stays")
        checked, = [block for block in code_blocks(systemd) if any("caddy validate" in line for line in block)]
        self.assertNotIn("sudo systemctl reload caddy", checked, "Caddy reloads only after the check passed")

    def test_the_manuals_delete_agentcakes_folders_and_nothing_else(self):
        """Each command that deletes, removes or disables something, in a code block or inline, whole with its
        options: the default data folder; deploy/cake.service's data folder, unit file, user and service, and the folder
        of /opt that SERVER.md installs its program in; uv's package and the Python that INSTALL.md has uv bring;
        Compose's containers and images, without its volumes
        (test_each_choice_removes_the_docker_volumes_of_one_service);
        the caddy package."""
        service, server = read_here(SERVICE_FILE), read_here(SERVER_MD)
        home, = re.findall(r"^Environment=CAKE_HOME=(\S+)$", service, re.M)
        user, = re.findall(r"^User=(\S+)$", service, re.M)
        program, = re.findall(r"^ExecStart=\S+ -I (\S+)", service, re.M)
        unit = "/etc/systemd/system/" + os.path.basename(SERVICE_FILE)
        folder, = set(re.findall(r"(/opt/[^/\s`]+)/", section(server, "Install with systemd")))
        python, = set(re.findall(r"^uv tool install --python (\S+) ", "\n".join(commands(self.install)), re.M))
        self.assertTrue(program.startswith(folder + "/"), program)
        self.assertIn(f"deploy/cake.service {unit}", server)
        expected = {f"rm -rf {default_data_folder()}",
                    f"Remove-Item -Recurse -Force {windows_path(default_data_folder())}",
                    f"sudo rm -rf {home}", f"sudo rm -rf {folder}",
                    f"sudo rm {unit}", f"sudo userdel {user}",
                    f"sudo systemctl disable --now {os.path.splitext(os.path.basename(SERVICE_FILE))[0]}",
                    f"uv tool uninstall {Project(ROOT, release_settings.load()).name}", f"uv python uninstall {python}",
                    "docker compose down --rmi all", "sudo apt purge caddy"}
        # the images of earlier releases that an upgrade kept: the published image at another version, and the one
        # Compose built on the server before 0.6.6, named after the project and the service
        compose = compose_file()
        published = compose["services"]["agentcake"]["image"].rsplit(":", 1)[0]
        expected |= {f"docker image rm {published}:<version>", f"docker image rm {compose['name']}-agentcake"}
        for path, markdown in self.manuals.items():
            lines = commands(markdown) + INLINE_CODE.findall(FENCED.sub("", markdown))
            removals = {line for line in lines if DESTRUCTIVE.match(line) and not line.startswith("docker volume ")}
            self.assertEqual(removals, expected, os.path.relpath(path, ROOT))


if __name__ == "__main__":
    unittest.main()
