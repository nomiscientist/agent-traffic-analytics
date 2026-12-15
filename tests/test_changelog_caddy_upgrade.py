"""What 0.6.7's release notes tell an owner who upgrades with Caddy in front, said as SERVER.md and the files of the
release say it.

    python3 -I -m unittest discover -s tests -p test_changelog_caddy_upgrade.py -v      (from the AgentCake folder)

From 0.6.7 on, deploy/Caddyfile holds AgentCake's sites only, and no global options: Docker Compose's Caddy takes its
global timeouts from deploy/compose.caddyfile, which imports deploy/Caddyfile (docker-compose.yml mounts both), and
with systemd the owner's Caddy imports AgentCake's file at the end of its own Caddyfile. 0.6.6's file began with a
`servers` block, which applied to every site of the owner's Caddy: an upload that took more than a minute in all was
cut off, and a request from Cloudflare's ranges was read as coming from the visitor that CF-Connecting-IP names. The
notes' "Upgrading from 0.6.6" says in plain words what the owner's other sites lose once the new file is installed, and
AgentCake's own site with them (the upload limit), and the one step that keeps it: their own global options, before
the install, as SERVER.md's Upgrading says, read_body even with AgentCake's site alone. It names the least Caddy
AgentCake's site needs, SERVER.md's own, which an owner checks with `caddy version` before the upgrade
(trixie-backports' 2.11.2, which 0.6.6 offered, is older), says that every upgrade puts the subdomain and the
dashboard's block in the new file, that Compose's own global options keep the timeouts and not the Cloudflare lines,
that a dashboard behind Cloudflare's proxy should be set to DNS only, and that nginx (the path option) keeps what it
does. The sentence of the notes that said deploy/Caddyfile stays as it is, true of 0.6.6, is gone, and with it
"Nothing else changes", which the release's other upgrade notes follow.
"""
import os
import re
import sys
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from cake_server import ROOT, SERVER_MD, read  # noqa: E402  (needs the path above)

CHANGELOG_MD = os.path.join(ROOT, "CHANGELOG.md")
COMPOSE_YML = os.path.join(ROOT, "docker-compose.yml")
RELEASE = "0.6.7"  # the release that took the global options out of deploy/Caddyfile
UPGRADING = "### Upgrading from 0.6.6"
MINIMUM_CADDY = re.compile(r"\bCaddy (\d+\.\d+(?:\.\d+)?) or newer\b")  # 2.8 as well as 2.11.6
# What 0.6.6's global options did to every site, and the lines of them that keep it (SERVER.md's step 1 copies them)
LOST = ("An upload that took more than a minute in all was cut off",
        "a request from Cloudflare's IP address ranges was read as coming from the visitor that "
        "`CF-Connecting-IP` names")
KEPT_BY = ("read_body 1m", "trusted_proxies", "trusted_proxies_strict", "client_ip_headers CF-Connecting-IP")


def release_entry(changelog, version):
    """The text of CHANGELOG.md's entry for version, released or not, wherever newer entries put it."""
    entry = re.search(rf"^## {re.escape(version)}(?: \(unreleased\))?\n(.*?)(?=^## |\Z)", changelog, re.M | re.S)
    return entry.group(1)


def subsection(entry, heading):
    """An entry's `### ` section by its heading, up to the next one."""
    return re.search(rf"^{re.escape(heading)}\n(.*?)(?=^### |\Z)", entry, re.M | re.S).group(1)


def flat(text):
    """Markdown with its line breaks and list indents as single spaces, so that a sentence reads whole."""
    return re.sub(r"\s*\n\s*(?:- )?", " ", text)


class UpgradingFrom066(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.section = subsection(release_entry(read(CHANGELOG_MD), RELEASE), UPGRADING)
        cls.text = flat(cls.section)
        cls.server = read(SERVER_MD)

    def test_deploy_caddyfile_is_said_to_hold_agentcakes_sites_only(self):
        """From now on: with systemd, the upgrade itself takes away what 0.6.6's options did to the other sites."""
        self.assertIn("`deploy/Caddyfile` now holds AgentCake's sites only, and no global options: from now on it "
                      "changes nothing for the other sites of your Caddy. With systemd, installing it also ends what "
                      "0.6.6's global options did to them, as below.", self.text)
        self.assertNotIn("`deploy/Caddyfile`, the settings and the page script stay as they are", self.text)
        self.assertNotIn("protocols h1 h2", self.text)

    def test_what_the_owners_other_sites_lose_and_the_one_step_that_keeps_it(self):
        for lost in LOST:
            self.assertIn(lost, self.text)
        self.assertIn("Once you install the new file, your other sites lose both, and AgentCake's site loses the "
                      "upload limit.", self.text)
        self.assertIn("To keep either, copy its lines into your own global options before you install the new file, "
                      "as SERVER.md's [Upgrading](SERVER.md#upgrading) says.", self.text)
        self.assertIn("Keep `read_body 1m` even if this Caddy serves AgentCake alone: it limits the uploads to "
                      "AgentCake's site too. If a site of yours takes requests whose body can last more than a minute, "
                      "set it to the longest time those requests need instead.", self.text)
        self.assertNotIn("uploads that need more than a minute", self.text)  # a stream's body ends after it too
        self.assertIn("AgentCake's own site reads Cloudflare's header itself, and needs none of the Cloudflare lines.",
                      self.text)
        self.assertNotIn("needs none of them", self.text)

    def test_the_step_it_points_to_is_in_server_md_with_the_lines_that_keep_it(self):
        self.assertRegex(self.server, r"(?m)^## Upgrading$")
        upgrading = flat(re.search(r"^## Upgrading\n(.*?)(?=^## )", self.server, re.M | re.S).group(1))
        kept, ask, install = (upgrading.index("2. Before you install the new file, add `read_body 1m`"),
                              upgrading.index("Does this Caddy also serve your own sites?"),
                              upgrading.index("install the new file again as `/etc/caddy/agentcake.caddyfile`"))
        self.assertLess(kept, ask, "read_body is every owner's: it comes before the question about their own sites")
        self.assertLess(ask, install, "the question comes before the install")
        for line in KEPT_BY:
            self.assertIn("`" + line, upgrading[kept:install])
        self.assertIn("SERVER.md also lists each global option, what it does to every site, and when to add it.",
                      self.text)
        self.assertIn("Global options apply to every site of the same Caddy", self.server)

    def test_composes_two_files_are_named_as_docker_compose_mounts_them(self):
        self.assertIn("`deploy/compose.caddyfile`", self.text)
        self.assertIn("`docker-compose.yml` mounts both.", self.text)
        self.assertIn("with the same timeouts that AgentCake's file had in its global options before", self.text)
        self.assertNotIn("the global options that AgentCake's file had before (the same timeouts)", self.text)
        self.assertIn("The Cloudflare lines of those global options are gone: AgentCake's site reads Cloudflare's "
                      "header itself.", self.text)
        self.assertIn("Don't copy your old `deploy/Caddyfile` over the new one: Compose's Caddy doesn't start with "
                      "0.6.6's file.", self.text)
        compose = read(COMPOSE_YML)
        for mount in ("./deploy/compose.caddyfile:/etc/caddy/Caddyfile:ro",
                      "./deploy/Caddyfile:/etc/caddy/agentcake.caddyfile:ro"):
            self.assertIn(mount, compose)
        for name in re.findall(r"`(deploy/[\w.]+|docker-compose\.yml)`", self.section):
            with self.subTest(file=name):
                self.assertTrue(os.path.isfile(os.path.join(ROOT, name)))

    def test_the_least_caddy_is_server_mds_and_holds_over_http3(self):
        named = MINIMUM_CADDY.findall(self.text)
        self.assertEqual(named, MINIMUM_CADDY.findall(flat(self.server))[:1] or ["SERVER.md names none"])
        self.assertIn(f"With systemd and Caddy, check first that `caddy version` shows v{named[0]} or newer. Debian's "
                      "own packages are older, and so is the 2.11.2 of Debian 13's trixie-backports: install Caddy's "
                      "own, as SERVER.md says.", self.text)
        self.assertIn("and so is the 2.11.2 of Debian 13's trixie-backports, which 0.6.6 suggested", flat(self.server))
        self.assertIn(f"1. Run `caddy version`. If it shows a version older than v{named[0]}, upgrade Caddy first.",
                      flat(self.server))
        self.assertIn("closes an upload that sends nothing for a minute, over HTTP/1.1, HTTP/2 and HTTP/3 alike",
                      self.text)

    def test_every_upgrade_puts_the_subdomain_and_the_dashboards_block_in_the_new_file(self):
        """The new file has the subdomain's placeholder and the dashboard's block turned off, as every release has: an
        owner who left them out would have no site for either name. SERVER.md says both for Compose and systemd."""
        self.assertIn("As at every upgrade, add your subdomain to the new `deploy/Caddyfile`, and if you open the "
                      "dashboard at a web address, turn its block on again in that file, as SERVER.md's "
                      "[Upgrading](SERVER.md#upgrading) says.", self.text)
        upgrading = flat(re.search(r"^## Upgrading\n(.*?)(?=^## )", self.server, re.M | re.S).group(1))
        self.assertEqual(upgrading.count("with the `sed` command in [Copy the release to the server]"), 2)
        self.assertEqual(upgrading.count("also turn on the dashboard's block in that file"), 2)

    def test_a_dashboard_behind_cloudflares_proxy_is_told_to_go_dns_only(self):
        """0.6.6's trusted_proxies, global, named the visitor to the dashboard too; AgentCake's dashboard block names
        the address it came from, as SERVER.md's DNS only for it has it."""
        self.assertIn("If the dashboard's DNS record is set to Proxied, set it to DNS only, as SERVER.md says. Behind "
                      "Cloudflare's proxy, Caddy now names Cloudflare's address to the dashboard, which then counts "
                      "failed login attempts by it.", self.text)
        self.assertIn("Behind Cloudflare's proxy, the dashboard would also count failed login attempts by Cloudflare's "
                      "addresses", flat(self.server))

    def test_request_buffers_and_the_proxies_that_keep_what_they_do(self):
        self.assertIn("(`request_buffers 1MB`)", self.text)
        self.assertIn("add `request_buffers 1MB` inside each of its `reverse_proxy` blocks", self.text)
        self.assertIn("If you raised `public_max_body_bytes`, raise each `request_buffers` line in that file with it.",
                      self.text)
        self.assertIn("With nginx in front of your site (the path option), nothing changes as long as "
                      "`proxy_request_buffering` stays on, its default.", self.text)
        self.assertIn("`deploy/cake.service`, the settings and the page script stay as they are.", self.text)
        self.assertNotIn("Nothing else changes", self.text)  # the release's other upgrade notes follow it

    def test_the_way_back_and_a_site_of_the_owners_own(self):
        """Going back to 0.6.6 needs no backup restored: 0.6.6 names the columns it writes, keeps 0.6.7's triggers
        (CREATE ... IF NOT EXISTS) and served and judged a database 0.6.7 had upgraded. Its Caddyfile begins with
        global options, which Caddy can't load after those that now begin /etc/caddy/Caddyfile, and it reads
        X-Cake-Client-IP as 0.6.7 does: Caddy stays as it is. A site of the owner's own that sends {client_ip} names a
        visitor behind Cloudflare's proxy only while the Cloudflare lines stay in the global options."""
        self.assertNotIn("install its files again", self.text)
        self.assertIn("You don't need to restore the backup this time: 0.6.6 opens the database as 0.6.7 left it, "
                      "with the visits recorded since the upgrade, and classifies the sessions again.", self.text)
        self.assertIn("With systemd and Caddy, leave Caddy as it is: 0.6.6 works behind AgentCake's new site as 0.6.7 "
                      "does.", self.text)
        self.assertIn("that names the visitor behind Cloudflare's proxy only while your global options keep the "
                      "Cloudflare lines", self.text)
        # 0.6.6 has no hold after restarts in a row (restart_loop.py), and 0.6.7 classified long sessions in less memory
        self.assertIn("As it does, it needs as much memory as it always did (see Memory). A long session, such as one "
                      "recorded while 0.6.7 ran, can make it restart again and again, even if none did before the "
                      "upgrade.", self.text)
        # SERVER.md's way back, which the entry sends the owner to, says the same for this release, before the steps
        # that restore the backup: an owner who reads them first loses the visits recorded since the upgrade
        server = flat(self.server)
        exception = server.index("Back from 0.6.7 to 0.6.6, you don't need to restore the backup: 0.6.6 opens the "
                                 "database as 0.6.7 left it, with the visits recorded since, and classifies the sessions "
                                 "again. As it does, it needs as much memory as it always did: a long session, such as "
                                 "one recorded while 0.6.7 ran, can make it restart again and again. With systemd, also "
                                 "leave Caddy as it is: 0.6.6 works behind 0.6.7's site,")
        self.assertLess(server.index("Restore the backup before the previous program starts"), exception)
        self.assertLess(exception, server.index("With systemd, stop the service, and restore the backup."))
        self.assertLess(exception, server.index("Run `docker compose down` in the new folder, and restore the backup."))
        # every release from 0.6.0 to 0.6.6 began its file with a lone servers block of global options
        # (test_server_upgrade_docs.py: Caddy is checked and reloaded in the sentence that changes it back)
        self.assertIn("make them match the previous release's `deploy/Caddyfile` again, moving any global options at "
                      "the top of that file into your own, and then check Caddy and reload it", server)
        self.assertIn("Each file before 0.6.7 begins with such options, a `servers` block, which Caddy can't load "
                      "after those at the top of `/etc/caddy/Caddyfile`.", server)
        intro = flat(release_entry(read(CHANGELOG_MD), RELEASE).split("\n### ")[0])  # the GitHub release's summary
        self.assertNotIn("so it changes nothing for the other sites", intro)
        self.assertIn("With systemd, installing it ends what 0.6.6's global options did to the other sites of your "
                      "Caddy", intro)


if __name__ == "__main__":
    unittest.main()
