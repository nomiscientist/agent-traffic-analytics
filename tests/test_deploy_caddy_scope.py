"""AgentCake's Caddyfile changes nothing for the other sites of the Caddy that imports it (SERVER.md).

    python3 -I -m unittest discover -s tests -p test_deploy_caddy_scope.py -v      (from the AgentCake folder)

Without Docker, the owner's own Caddy, which may serve their own sites too, imports deploy/Caddyfile as
/etc/caddy/agentcake.caddyfile. So the file holds AgentCake's sites and nothing else: no global options, which Caddy
applies to every site it serves. Compose's Caddy is AgentCake's own: its global options are in deploy/compose.caddyfile,
which docker-compose.yml mounts as /etc/caddy/Caddyfile and which imports AgentCake's sites under the same name as the
owner's Caddy does. Neither file turns HTTP/3 off. A request from Cloudflare's published ranges names its visitor in
CF-Connecting-IP, and AgentCake's site reads that header itself (a remote_ip matcher), instead of the global
trusted_proxies that would make the owner's other sites believe it too. SERVER.md's systemd steps import the file at the
end of the owner's Caddyfile, after any global options of theirs, list the global options Compose's Caddy has and the
owner's may add, and, on an upgrade from a file that still had global options, ask before the new file is installed
whether the owner's other sites need any of them. When a Caddy is at hand (CAKE_CADDY, or caddy on PATH), the real
Caddy reads Compose's two files, and adapts an owner's Caddyfile with and without the import: the import adds
AgentCake's routes and changes nothing else.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(TESTS), TESTS]
from cake_server import ROOT, SERVER_MD, read  # noqa: E402  (needs the path above)
from deploy_files import (CADDYFILE, COMPOSE_CADDYFILE, COMPOSE_FILE, agentcake_proxies,  # noqa: E402
                          caddy_bytes, caddyfile_directives, compose_file, directives, minimum_caddies, mounts)
from test_deploy_route import caddy, cloudflare_ranges  # noqa: E402
from test_install_docs import code_blocks, section  # noqa: E402

IMPORTED_AS = "/etc/caddy/agentcake.caddyfile"  # where both Caddys find AgentCake's sites
IMPORT = "import agentcake.caddyfile"  # the line that brings them in, beside /etc/caddy/Caddyfile
SYSTEMD = "Install with systemd"
UPGRADE = "Upgrading"
INSTALL = f"sudo install -m 644 deploy/Caddyfile {IMPORTED_AS}"
APPEND_IMPORT = f"sudo sed -i '$a {IMPORT}' /etc/caddy/Caddyfile"  # GNU sed: a line after the last one
ASK_FIRST = "Does this Caddy also serve your own sites?"
# The lines of 0.6.6's global options that the owner keeps before the upgrade: read_body for every site, AgentCake's
# too, and the Cloudflare lines if a site of their own is behind Cloudflare's proxy (AgentCake's needs none of them).
KEPT_FOR_EVERY_SITE = "read_body 1m"
CLOUDFLARE_LINES = ("trusted_proxies", "trusted_proxies_strict", "client_ip_headers CF-Connecting-IP")
# read_body ends any request's body after it, an upload's or a stream's: set longer, never left out
LONGER = ("If a site of yours takes requests whose body can last more than a minute, such as large uploads or streams, "
          "set it to the longest time those requests need instead.")
SED_IN_STEP_3 = "with the `sed` command in [Copy the release to the server](#3-copy-the-release-to-the-server)"
CADDY_TIMEOUT_S = 60


def every(found):
    for directive in found:
        yield directive
        yield from every(directive.block or [])


def turned_on(text):
    """The Caddyfile with the dashboard's block turned on, as SERVER.md's sed command does."""
    return caddyfile_directives(text=re.sub(r"(?m)^#dashboard ", "", text))


class Files(unittest.TestCase):
    def test_agentcakes_caddyfile_holds_its_sites_and_no_global_options(self):
        """A block without a name is global options, which apply to every site of the Caddy; an import or a snippet
        would bring in more of them."""
        for found in (caddyfile_directives(), turned_on(read(CADDYFILE))):
            self.assertTrue(found)
            for directive in found:
                with self.subTest(top=directive.tokens):
                    self.assertTrue(directive.tokens, "global options")
                    self.assertNotEqual(directive.tokens[0], "import")
                    self.assertFalse(directive.tokens[0].startswith("("), "a snippet")
                    self.assertIsNotNone(directive.block, "a site is a block")

    def test_composes_caddy_has_its_own_global_options_then_agentcakes_sites(self):
        """Compose's Caddy serves AgentCake alone, so its options may cut off a slow client for every site it has."""
        found = caddyfile_directives(COMPOSE_CADDYFILE)
        self.assertEqual([d.tokens for d in found], [(), tuple(IMPORT.split())])
        (servers,) = directives(found[0].block, "servers")
        self.assertEqual([d.tokens for d in servers.block], [("timeouts",)])
        self.assertEqual({d.tokens[0]: d.tokens[1:] for d in servers.block[0].block},
                         {"read_header": ("1m",), "read_body": ("1m",), "idle": ("5m",)})

    def test_composes_comment_says_each_timeout_for_the_protocols_server_md_does(self):
        """read_body and idle hold over any protocol: Caddy 2.11.6, its first release with them (2.11.5 was tagged,
        never released), gives every request, HTTP/3's too, a reader whose read deadline read_body caps, and its HTTP/3
        server takes idle as its IdleTimeout, which quic-go counts while a connection has no request. read_header is
        Go's HTTP server's alone: said for HTTP/1.1 and HTTP/2, as SERVER.md says it (test_public_dashboard_docs.py)."""
        said = " ".join(line.lstrip("#").strip() for line in read(COMPOSE_CADDYFILE).splitlines()
                        if line.startswith("#"))
        self.assertIn("Over HTTP/1.1 and HTTP/2, a client that takes more than a minute to send a request's headers is "
                      "cut off.", said)
        self.assertIn("Over any protocol, a client that takes more than a minute to send a request's body is cut off "
                      "too (over HTTP/3 since Caddy 2.11.6), and a connection that waits 5 minutes for its next "
                      "request is closed.", said)
        self.assertNotIn("is closed after 5 minutes: one that sends", said)
        self.assertNotIn("holds no connection for long", said)  # over HTTP/3, slow headers hold one of Caddy's
        self.assertIn("A client that sends its headers slowly over HTTP/3 holds a stream of Caddy's, but none of "
                      "AgentCake's: Caddy passes a request on only once it has read it whole.", said)

    def test_compose_mounts_both_files_read_only_where_the_import_finds_them(self):
        """The two files of the release folder, mounted where the owner's Caddy keeps them without Docker."""
        caddy_service = compose_file()["services"]["caddy"]
        where = {target: os.path.normpath(os.path.join(os.path.dirname(COMPOSE_FILE), source))
                 for target, source in mounts(caddy_service).items() if source.startswith(".")}
        self.assertEqual(where, {"/etc/caddy/Caddyfile": COMPOSE_CADDYFILE, IMPORTED_AS: CADDYFILE})
        for entry in caddy_service["volumes"]:
            if entry.startswith("."):
                self.assertTrue(entry.endswith(":ro"), entry)
        self.assertEqual(os.path.basename(IMPORTED_AS), IMPORT.split()[1])

    def test_http3_stays_on(self):
        """`protocols` in global options would turn HTTP/3 off for every site of the Caddy; Caddy 2.11.6 and newer
        apply read_body and its one-minute idle limit for an upload over HTTP/3 as well."""
        for path in (CADDYFILE, COMPOSE_CADDYFILE):
            with self.subTest(file=os.path.relpath(path, ROOT)):
                self.assertEqual([d.tokens for d in every(turned_on(read(path))) if d.tokens[:1] == ("protocols",)],
                                 [])

    def test_only_a_request_from_cloudflares_ranges_names_its_visitor_by_cf_connecting_ip(self):
        """The site's own matcher, which nothing outside it reads: Cloudflare's ranges as the bundled lists have them,
        and the header present. Any other request is named by {client_ip}: the address it came from, or what the
        owner's own trusted_proxies make of it. The two ways differ in that header alone."""
        site = next(d for d in caddyfile_directives() if d.tokens)
        (outer,) = [d for d in site.block if d.tokens[:1] == ("handle",) and len(d.tokens) == 2]
        self.assertEqual(outer.tokens, ("handle", "@agentcake"))
        self.assertEqual([d.tokens for d in outer.block], [("handle", "@cloudflare"), ("handle",)])
        (matcher,) = [d for d in site.block if d.tokens == ("@cloudflare",)]
        self.assertEqual({d.tokens[0]: list(d.tokens[1:]) for d in matcher.block},
                         {"remote_ip": cloudflare_ranges(), "header": ["CF-Connecting-IP", "*"]})
        proxies = agentcake_proxies(site)
        lines = {name: [d.tokens for d in proxy.block] for name, proxy in proxies.items()}
        ip = ("header_up", "X-Cake-Client-IP")
        self.assertIn(ip + ("{http.request.header.CF-Connecting-IP}",), lines["cloudflare"])
        self.assertIn(ip + ("{client_ip}",), lines["others"])
        self.assertEqual([t for t in lines["cloudflare"] if t[:2] != ip], [t for t in lines["others"] if t[:2] != ip])
        self.assertEqual(proxies["cloudflare"].tokens, proxies["others"].tokens)
        names = {d.tokens[0] for d in every([site])}
        self.assertFalse(names & {"trusted_proxies", "client_ip_headers"}, "global options' trust, per site")


class ServerMd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = read(SERVER_MD)
        cls.flat = " ".join(cls.server.split())
        cls.systemd = section(cls.server, SYSTEMD)
        cls.upgrade = section(cls.server, UPGRADE)

    def test_with_systemd_the_import_goes_after_the_owners_own_lines(self):
        """At the end of the owner's Caddyfile, the import follows any global options of theirs, which Caddy reads only
        as a file's first block; no line of AgentCake's has to come first any more."""
        commands = [line for block in code_blocks(self.systemd) for line in block]
        self.assertIn(INSTALL, commands)
        self.assertIn(APPEND_IMPORT, commands)
        self.assertLess(commands.index(INSTALL), commands.index(APPEND_IMPORT))
        self.assertNotIn("'1i import", self.server)
        self.assertIn("AgentCake's file holds its sites only, and no global options", " ".join(self.systemd.split()))

    def test_server_md_lists_composes_global_options_with_what_each_does_to_every_site(self):
        """With systemd they are the owner's to add: each line as compose.caddyfile has it, said once to apply to
        every site of the Caddy, and when to add it; for read_body, what many slow uploads do without it (Caddy holds
        each of AgentCake's, up to request_buffers, while it reads it)."""
        found = caddyfile_directives(COMPOSE_CADDYFILE)
        timeouts = next(d for d in every(found) if d.tokens == ("timeouts",))
        said = " ".join(self.systemd.split())
        self.assertIn("Global options apply to every site of the same Caddy", said)
        for line in (" ".join(d.tokens) for d in timeouts.block):
            with self.subTest(line=line):
                self.assertRegex(self.systemd, rf"(?m)^- `{re.escape(line)}`: \S")
        self.assertIn("`deploy/compose.caddyfile`", said)
        self.assertIn("Many such clients can use up the server's memory. Add it, even if this Caddy serves AgentCake "
                      f"alone. {LONGER}", said)
        self.assertNotIn("uploads that need more than a minute", self.flat)  # a stream's body ends after it too

    def test_server_md_names_the_least_caddy_that_ends_a_stalled_upload_over_every_protocol(self):
        self.assertIn("Caddy 2.11.6 or newer", self.flat)
        self.assertIn("`caddy version` shows v2.11.6 or newer", self.flat)
        self.assertNotIn("Caddy 2.8 or newer", self.flat)
        self.assertIn("Debian 12 and 13 include Caddy 2.6.2, and Debian 13's trixie-backports has 2.11.2. Both are "
                      "older than 2.11.6.", self.flat)
        self.assertNotIn("you can also use the package in trixie-backports", self.flat)

    def test_the_least_caddy_is_read_with_two_parts_or_three(self):
        """A leftover such as "Caddy 2.8 or newer" is a minimum of its own beside 2.11.6: test_server_docs.py checks
        that SERVER.md names one only, and the image's Caddy against it."""
        for sentence, least in (("You need Caddy 2.11.6 or newer.", (2, 11, 6)),
                                ("Caddy 2.8 or newer reads it.", (2, 8, 0))):
            self.assertEqual(minimum_caddies(sentence), {least}, sentence)
        self.assertEqual(len(minimum_caddies(self.server)), 1)

    def test_an_upgrade_checks_the_caddy_version_first(self):
        """The new file loads in an older Caddy without a word: before 2.11.6 an upload that stops holds its megabyte
        in Caddy's memory for as long as its client stays connected."""
        flat = " ".join(self.upgrade.split())
        checked = flat.index("1. Run `caddy version`. If it shows a version older than v2.11.6, upgrade Caddy first.")
        self.assertLess(checked, flat.index(ASK_FIRST))
        # 0.6.6 offered trixie-backports, whose Caddy `apt upgrade` keeps at 2.11.2: the way up is Caddy's repository
        self.assertIn("Debian's own packages are older, and so is the 2.11.2 of Debian 13's trixie-backports, which "
                      "0.6.6 suggested: `apt upgrade` keeps either. Install Caddy from Caddy's own package repository, "
                      "as [Caddy's guide](https://caddyserver.com/docs/install#debian-ubuntu-raspbian) says.", flat)

    def test_each_request_buffers_line_is_raised_with_the_largest_upload(self):
        """AgentCake's site passes a request on in two ways (Cloudflare's or not), and the dashboard's block in a third:
        a request_buffers left smaller streams a larger upload past Caddy's buffer to AgentCake."""
        found = [d for d in every(turned_on(read(CADDYFILE))) if d.tokens[:1] == ("request_buffers",)]
        self.assertGreater(len(found), 1)
        sizes = {d.tokens[1] for d in found}
        self.assertEqual(len(sizes), 1, f"each line raised with the others: {sorted(sizes)}")
        said = {int(size) * 10 ** 6 for size in re.findall(r"\bup to (\d+) MB\b", self.flat)}
        self.assertEqual(said, {caddy_bytes(sizes.pop())}, "the size SERVER.md names")
        self.assertIn("raise each `request_buffers` line in the Caddyfile to match", self.flat)
        self.assertNotIn("raise `request_buffers` in the Caddyfile to match", self.flat)
        comment = " ".join(line.lstrip("#").strip() for line in read(CADDYFILE).splitlines()
                           if line.startswith("# "))
        self.assertIn("If you raise public_max_body_bytes, raise each request_buffers line with it.", comment)

    def test_the_dashboard_behind_cloudflares_proxy_is_said_to_count_failed_logins_by_its_addresses(self):
        """The dashboard's block names its visitor by {client_ip}: its DNS record stays DNS only (Cloudflare would read
        the password), and behind the proxy the counts of failed logins would be Cloudflare's addresses'."""
        self.assertIn("Behind Cloudflare's proxy, the dashboard would also count failed login attempts by Cloudflare's "
                      "addresses, not by each visitor's.", self.flat)
        dashboard = [d for d in turned_on(read(CADDYFILE)) if d.tokens and d.tokens[0].startswith("agentcake.")]
        (proxy,) = [d for d in every(dashboard) if d.tokens[:1] == ("reverse_proxy",)]
        self.assertIn(("header_up", "X-Cake-Client-IP", "{client_ip}"), [d.tokens for d in proxy.block])
        comment = " ".join(line.lstrip("#").strip() for line in read(CADDYFILE).splitlines()
                           if line.startswith("# "))
        self.assertIn("That is why the name's DNS record stays DNS only (SERVER.md): behind Cloudflare's proxy, that "
                      "address would be Cloudflare's, and Cloudflare could read the dashboard and its password.",
                      comment)
        self.assertNotIn("writes the visitor's address into X-Cake-Client-IP", comment)

    def test_an_upgrade_puts_the_subdomain_in_the_new_file_never_the_old_one(self):
        """Compose's Caddy reads deploy/compose.caddyfile's global options, then the import: a deploy/Caddyfile from
        before 0.6.7 begins with global options of its own, and Caddy doesn't start with it."""
        flat = " ".join(self.upgrade.split())
        self.assertIn("Use the new file, not a copy of your old one: Compose's Caddy doesn't start with a file from "
                      "before 0.6.7, whose global options would come after those of `deploy/compose.caddyfile`.", flat)
        self.assertIn("3. Add your subdomain to the new file, with the `sed` command in "
                      "[Copy the release to the server](#3-copy-the-release-to-the-server).", flat)
        self.assertIn(f"Then add your subdomain to its `deploy/Caddyfile`, {SED_IN_STEP_3}.", flat)  # Compose's
        self.assertEqual(flat.count(SED_IN_STEP_3), 2, "with Docker Compose and systemd")

    def test_an_upgrade_asks_about_the_owners_own_sites_before_it_installs_the_new_file(self):
        """The owner decides before the file whose global options their sites had is replaced: the question, the lines
        that keep the old behaviour, then the install."""
        flat = " ".join(self.upgrade.split())
        step2 = flat.index(f"2. Before you install the new file, add `{KEPT_FOR_EVERY_SITE}` to your own global "
                           "options")
        asked = flat.index(ASK_FIRST)
        installed = flat.index(f"install the new file again as `{IMPORTED_AS}`")
        self.assertLess(step2, asked, "read_body is every owner's, even with AgentCake's site alone: asked of none")
        self.assertLess(asked, installed)
        self.assertIn("It keeps the 1-minute upload limit, on AgentCake's site as on yours, so add it even if this "
                      f"Caddy serves AgentCake alone. {LONGER}", flat[step2:asked])
        for line in CLOUDFLARE_LINES:
            with self.subTest(line=line):
                self.assertIn(f"`{line}", flat[asked:installed])
        self.assertIn("If any of them is behind Cloudflare's proxy, also add", flat[asked:installed])
        self.assertIn("Releases don't update these lines in your global options. Cloudflare lists its current ranges "
                      "at <https://www.cloudflare.com/ips/>.", flat[asked:installed])
        self.assertIn("Leave out the last three lines of the `servers` block if none of your sites is behind "
                      "Cloudflare's proxy", flat[asked:installed])
        self.assertIn("Check and reload Caddy only after step 3, as below.", flat[asked:installed])
        self.assertNotIn("needs neither", flat)
        self.assertIn("AgentCake's own site reads Cloudflare's header itself, and needs none of the Cloudflare lines.",
                      flat)
        self.assertNotIn("needs none of these lines", flat)


@unittest.skipUnless(caddy(), "needs Caddy (set CAKE_CADDY to its executable)")
class RealCaddy(unittest.TestCase):
    """The real Caddy adapts the files as Compose's Caddy and an owner's Caddy read them."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="agentcake-caddy-scope-")
        self.addCleanup(shutil.rmtree, self.folder, True)

    def write(self, name, text):
        with open(os.path.join(self.folder, name), "w", encoding="utf-8") as f:
            f.write(text)
        return os.path.join(self.folder, name)

    def adapt(self, path):
        done = subprocess.run([caddy(), "adapt", "--config", path, "--adapter", "caddyfile"], capture_output=True,
                              text=True, encoding="utf-8", timeout=CADDY_TIMEOUT_S)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("not formatted", done.stderr)
        return json.loads(done.stdout)

    def test_composes_caddy_reads_its_two_files_as_written_and_formatted(self):
        self.write(os.path.basename(IMPORTED_AS), read(CADDYFILE))
        servers = self.adapt(self.write("Caddyfile", read(COMPOSE_CADDYFILE)))["apps"]["http"]["servers"]
        self.assertTrue(servers)
        for server in servers.values():
            self.assertEqual((server.get("read_header_timeout"), server.get("read_timeout"),
                              server.get("idle_timeout")), (60 * 10 ** 9, 60 * 10 ** 9, 300 * 10 ** 9))
            self.assertNotIn("protocols", server)
        formatted = subprocess.run([caddy(), "fmt", COMPOSE_CADDYFILE], capture_output=True, text=True,
                                   encoding="utf-8", timeout=CADDY_TIMEOUT_S)
        self.assertEqual(formatted.stdout, read(COMPOSE_CADDYFILE))

    def test_the_import_adds_agentcakes_routes_and_changes_nothing_else_of_the_owners_caddy(self):
        """An owner's Caddyfile with global options and a site of its own on the same port as AgentCake's: imported,
        AgentCake's file adds its routes, and the server's every setting, the owner's site's routes and the owner's
        global options stay as they were. AgentCake's site runs on http:// here, so Caddy skips HTTPS for its name: that
        entry is AgentCake's own."""
        site = next(d for d in caddyfile_directives() if d.tokens).tokens[0]
        self.write(os.path.basename(IMPORTED_AS),
                   read(CADDYFILE).replace(f"\n{site} {{", f"\nhttp://{site}:18080 {{"))
        own = ("{\n\tadmin off\n\temail owner@example.com\n}\n\n"
               "http://own.example.com:18080 {\n\treverse_proxy 127.0.0.1:9\n}\n")
        before = self.adapt(self.write("Caddyfile", own))
        after = self.adapt(self.write("Caddyfile", own + IMPORT + "\n"))
        (server,) = after["apps"]["http"]["servers"].values()
        (alone,) = before["apps"]["http"]["servers"].values()
        owners = [route for route in server["routes"] if "own.example.com" in json.dumps(route.get("match"))]
        self.assertEqual(owners, alone["routes"])
        self.assertEqual(len(server["routes"]), len(alone["routes"]) + 1, "AgentCake's site, one route")
        server["routes"] = alone["routes"]
        skipped = server.get("automatic_https", {}).get("skip", [])
        if site in skipped:  # AgentCake's site on http:// in this test: Caddy skips HTTPS for that name alone
            skipped.remove(site)
        self.assertEqual(after, before, "beside AgentCake's route, the adapted configuration is the owner's alone")


if __name__ == "__main__":
    unittest.main()
