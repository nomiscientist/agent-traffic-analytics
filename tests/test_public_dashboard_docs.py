"""The dashboard's two options as SERVER.md and deploy/Caddyfile give them: on the server only, through an SSH tunnel
(the default), or at a web address of the site owner's own, such as https://agentcake.example.com, with a password.
They name the settings, commands and numbers the dashboard listener uses (dashboard_server.py, dashboard_command.py,
defaults.json, data/login.json, data/api.en.json). test_public_dashboard_other_docs.py tests the other documents with
the helpers here.

    python3 -I -m unittest discover -s tests -p test_public_dashboard_docs.py -v      (from the AgentCake folder)

deploy/Caddyfile ships the dashboard's block turned off, each of its lines starting with "#dashboard ": a block for the
example name would have Caddy ask Let's Encrypt for its certificate, and fail, again and again. One sed command of
SERVER.md (and of INSTALL.md, through ssh) names it and turns it on, whatever name it has. Step 3's sed replaces only the
line that opens the site's block, `cake.example.com {`: agentcake.example.com contains cake.example.com, and before
0.6.6 step 3 rewrote the dashboard's commented name too. The block passes the visitor's address in the header the
listener counts wrong passwords by: without it every guess would share one count, and one guesser would make every
owner wait.
"""
import json
import os
import re
import shlex
import tempfile
import unittest

from cake_server import ROOT, SERVER_MD, read
from deploy_files import CADDYFILE, caddyfile_directives, directives
from test_install_docs import code_blocks, part, section

from agentcake import config, netfacts
from agentcake.datafiles import load
from agentcake.wording import product

SECURITY_MD = os.path.join(ROOT, "SECURITY.md")
PRIVACY_MD = os.path.join(ROOT, "PRIVACY.md")
FAQ_MD = os.path.join(ROOT, "docs", "FAQ.md")
CHANGELOG_MD = os.path.join(ROOT, "CHANGELOG.md")
COMPOSE_FILE = os.path.join(ROOT, "docker-compose.yml")
API_WORDS = os.path.join(ROOT, "agentcake", "data", "api.en.json")

MARK = "#dashboard "  # what each line of the dashboard's block in deploy/Caddyfile starts with while it is off
DOMAIN = "<your-domain>"  # SERVER.md's placeholder for the site owner's domain
OWN_DOMAIN = "example.org"  # stands in for it here
SED_EXPRESSION = re.compile(r"^s/([^/]*)/([^/]*)/$")  # sed's s/<from>/<to>/, as SERVER.md writes it
SED_RANGE = re.compile(r"^/([^/]*)/,/([^/]*)/(s/[^/]*/[^/]*/)$")  # /<first line>/,/<last line>/s/<from>/<to>/
TURN_ON = "s/^#dashboard //"  # the expression of SERVER.md's command that turns the block on
INSTALL_NAME = "DASHBOARD_HOSTNAME"  # INSTALL.md's placeholder for the approved name of the dashboard
STEP3_SED = re.compile(r"^sed -i '(s/[^']*)' deploy/Caddyfile$")  # step 3's command, which names the subdomain
OPTION_B, OPTION_A = "On the server only (default)", "At a web address"
INSTALLED_CADDYFILE = "/etc/caddy/agentcake.caddyfile"  # AgentCake's site, with systemd, as SERVER.md installs it
VALIDATE = "sudo -u caddy caddy validate --config /etc/caddy/Caddyfile"
# Where Python's re and GNU sed's basic regular expressions part ways: + ? | ( ) and {n} are operators in Python and
# characters in a BRE, and a backslash before most characters means something else in each; & in a replacement is the
# whole match in sed. The emulation below refuses them rather than guess.
BRE_DIFFERS = re.compile(r"[+?|()]|\{\d|\\[^.^$*\[\]/]")


def joined(text):
    return " ".join(text.split())


def subpart(markdown, heading):
    """The text under one `#### heading` of INSTALL.md's step 5, up to the next heading."""
    match = re.search(rf"^#### {re.escape(heading)}\n(.*?)(?=^#{{2,4}} |\Z)", markdown, re.M | re.S)
    if not match:
        raise AssertionError(f"no '#### {heading}'")
    return match.group(1)


def sed_expressions(command):
    """The -e expressions of a `sed -i -e … -e … <file>` command, and its file."""
    words = shlex.split(command)
    expressions = [words[i + 1] for i, word in enumerate(words[:-1]) if word == "-e"]
    return expressions, words[-1]


def address(pattern):
    """A sed pattern as Python's re, refused where a BRE would read it otherwise."""
    if BRE_DIFFERS.search(pattern):
        raise AssertionError(f"the emulation can't tell what GNU sed does with /{pattern}/")
    return re.compile(pattern)


def rule(pattern, replacement):
    """(pattern, replacement) of s/<pattern>/<replacement>/, refused where GNU sed would read either otherwise."""
    if "&" in replacement or "\\" in replacement:
        raise AssertionError(f"the emulation can't tell what GNU sed does with s/{pattern}/{replacement}/")
    return address(pattern), replacement


def sed(text, expressions):
    """GNU sed's -e s/…/…/ expressions, applied in order to each line, as `sed -i` does: the first match on a line."""
    rules = []
    for expression in expressions:
        found = SED_EXPRESSION.match(expression)
        if not found:
            raise AssertionError(f"not a plain s/…/…/ expression: {expression}")
        rules.append(rule(found.group(1), found.group(2)))
    lines = []
    for line in text.split("\n"):
        for pattern, replacement in rules:
            line = pattern.sub(replacement, line, count=1)
        lines.append(line)
    return "\n".join(lines)


def sed_range(text, expression):
    """GNU sed's /<first>/,/<last>/s/…/…/: the substitution on each line from one that matches first to the next one
    after it that matches last, both included; then the next range starts again at a line that matches first."""
    found = SED_RANGE.match(expression)
    if not found:
        raise AssertionError(f"not a /…/,/…/s/…/…/ expression: {expression}")
    first, last = address(found.group(1)), address(found.group(2))
    pattern, replacement = rule(*SED_EXPRESSION.match(found.group(3)).groups())
    lines, inside = [], False
    for line in text.split("\n"):
        starts = not inside and first.search(line)
        if inside or starts:
            ends = inside and last.search(line)
            lines.append(pattern.sub(replacement, line, count=1))
            inside = not ends
        else:
            lines.append(line)
    return "\n".join(lines)


def release_entry(changelog, version):
    """The text of CHANGELOG.md's entry for version, released or not, wherever newer entries put it."""
    return re.search(rf"^## {re.escape(version)}(?: \(unreleased\))?\n(.*?)(?=^## |\Z)", changelog, re.M | re.S).group(1)


def sites(text):
    """{site address: its block} of a Caddyfile's text."""
    with tempfile.NamedTemporaryFile("w", suffix=".Caddyfile", delete=False, encoding="utf-8") as f:
        f.write(text)
    try:
        return {d.tokens[0]: d.block for d in caddyfile_directives(f.name) if len(d.tokens) == 1 and d.block is not None}
    finally:
        os.remove(f.name)


def inline_code(markdown):
    """The text of each inline code span, fenced code blocks left out (their fences are backticks too)."""
    prose = re.sub(r"^[ \t]*```.*?^[ \t]*```", "", markdown, flags=re.M | re.S)
    return re.findall(r"`([^`]+)`", prose)


def config_sets(markdown):
    """{setting: value} of each `agentcake config set <setting> <value>` in code blocks and inline code, but a ""."""
    command = product()["command"]
    found = {}
    lines = [line for block in code_blocks(markdown) for line in block] + inline_code(markdown)
    for line in lines:
        words = line.split()
        if words[:3] == [command, "config", "set"] and len(words) == 5 and words[4] != '""':
            found.setdefault(words[3], words[4])
    return found


class Caddyfile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.caddyfile = read(CADDYFILE)
        cls.server = read(SERVER_MD)
        commands = [line for block in code_blocks(cls.server) for line in block]
        (cls.turn_on,) = [line for line in commands if line.startswith("sed ") and TURN_ON in line]
        (cls.turn_off,) = [line for line in commands if line.startswith("sed ") and f"s/^/{MARK}/" in line]
        (step3,) = [STEP3_SED.match(line).group(1) for line in commands
                    if STEP3_SED.match(line) and "sslip.io" not in line]
        cls.step3 = step3
        cls.settings = config_sets(part(cls.server, OPTION_A))

    def turned_on(self, step3_name, step3=None):
        """deploy/Caddyfile after step 3's sed (SERVER.md's, or step3) with step3_name, then the dashboard's command."""
        named = sed(self.caddyfile, [(step3 or self.step3).replace(f"cake.{DOMAIN}", step3_name)])
        expressions, target = sed_expressions(self.turn_on.replace(DOMAIN, OWN_DOMAIN))
        self.assertEqual(target, "deploy/Caddyfile")
        return named, sed(named, expressions)

    def test_the_dashboards_block_ships_turned_off(self):
        marked = [line for line in self.caddyfile.splitlines() if line.startswith(MARK)]
        self.assertTrue(marked)
        self.assertEqual(set(sites(self.caddyfile)), {"cake.example.com"}, "only the subdomain for visits is served")

    def test_step3_names_the_subdomains_block_and_nothing_else(self):
        """Not the comments above it, and not the dashboard's commented block, whose name contains the subdomain's."""
        named = sed(self.caddyfile, [self.step3.replace(f"cake.{DOMAIN}", f"cake.{OWN_DOMAIN}")])
        changed = [(old, new) for old, new in zip(self.caddyfile.split("\n"), named.split("\n")) if old != new]
        self.assertEqual(changed, [("cake.example.com {", f"cake.{OWN_DOMAIN} {{")])

    def test_servers_command_names_the_dashboard_and_turns_its_block_on(self):
        for step3_name in ("cake.example.com", f"cake.{OWN_DOMAIN}", f"visits.{OWN_DOMAIN}",
                           "cake.203-0-113-10.sslip.io"):
            with self.subTest(subdomain=step3_name):
                before, after = self.turned_on(step3_name)
                found = sites(after)
                self.assertEqual(set(found), {step3_name, f"agentcake.{OWN_DOMAIN}"})
                self.assertEqual(found[step3_name], sites(before)[step3_name], "the subdomain's block is unchanged")
                self.assertFalse([line for line in after.splitlines() if line.startswith(MARK)])
        # step 3 before 0.6.6 renamed the dashboard's commented block too (agentvisits.…), as on servers set up then
        before, after = self.turned_on(f"visits.{OWN_DOMAIN}", f"s/cake\\.example\\.com/cake.{DOMAIN}/")
        self.assertIn(f"{MARK}agentvisits.{OWN_DOMAIN} {{", before.split("\n"))
        self.assertEqual(set(sites(after)), {f"visits.{OWN_DOMAIN}", f"agentcake.{OWN_DOMAIN}"})

    def test_the_block_sends_its_name_to_the_dashboard_listener_with_the_visitors_address(self):
        _, after = self.turned_on(f"cake.{OWN_DOMAIN}")
        block = sites(after)[f"agentcake.{OWN_DOMAIN}"]
        (proxy,) = directives(block, "reverse_proxy")
        self.assertEqual(proxy.tokens[1:], (self.settings["dashboard_listen"],))
        header_up = [d.tokens[1:] for d in directives(proxy.block, "header_up")]
        self.assertEqual(header_up, [(netfacts.lb_headers()["ip"], "{client_ip}")], "and Host passes on unchanged")
        self.assertEqual([d.tokens[0] for d in block], ["reverse_proxy"], "the listener adds its own headers")

    def test_servers_command_turns_the_block_off_again(self):
        """Turned off, the block is the shipped one with the dashboard's name; turned on again, it is as before."""
        named, on = self.turned_on(f"cake.{OWN_DOMAIN}")
        expressions, target = sed_expressions(self.turn_off)
        self.assertEqual(target, "deploy/Caddyfile")
        (expression,) = expressions
        off = sed_range(on, expression)
        first, _ = sed_expressions(self.turn_on.replace(DOMAIN, OWN_DOMAIN))
        self.assertEqual(off, sed(named, first[:1]), "the shipped block, commented, with the dashboard's name")
        self.assertEqual(set(sites(off)), {f"cake.{OWN_DOMAIN}"})
        self.assertEqual(sed(off, first), on, "and the command that turns it on gives back the same block")

    def test_the_commands_edit_the_caddyfile_in_place(self):
        """Without -i, sed prints the file and changes nothing, and every test above would still pass."""
        for command in (self.turn_on, self.turn_off):
            with self.subTest(command=command):
                self.assertEqual(shlex.split(command)[:2], ["sed", "-i"])

    def test_with_systemd_the_same_commands_edit_the_file_caddy_reads(self):
        """AgentCake's site is /etc/caddy/agentcake.caddyfile, which the owner's own Caddyfile imports and whose servers
        block they may have moved: installing deploy/Caddyfile again would undo that, or replace their Caddyfile."""
        commands = [line for block in code_blocks(part(self.server, OPTION_A)) for line in block]
        for command in (self.turn_on, self.turn_off):
            with self.subTest(command=command):
                self.assertIn("sudo " + command.replace("deploy/Caddyfile", INSTALLED_CADDYFILE), commands)
        self.assertNotIn("deploy/Caddyfile /etc/caddy/Caddyfile", self.server)

    def test_the_emulation_refuses_what_gnu_sed_reads_otherwise(self):
        for expression in ("s/^#dashboard agent.+ {/x/", "s/a\\+/x/", "s/a/&b/", "s/(a)/x/", "s/a{2}/x/"):
            with self.subTest(expression=expression):
                with self.assertRaises(AssertionError):
                    sed("a", [expression])

    def test_the_settings_name_the_listener_and_the_address_the_block_serves(self):
        self.assertEqual(set(self.settings), set(config.DASHBOARD_SETTINGS))
        for key, value in self.settings.items():
            value = value.replace(DOMAIN, OWN_DOMAIN)
            with self.subTest(setting=key):
                self.assertEqual(config.coerce(key, value), value, "config set keeps it as it is")
        self.assertEqual(self.settings["dashboard_url"], f"https://agentcake.{DOMAIN}")
        self.assertIn(f"agentcake.{DOMAIN} {{/", self.turn_on, "the name the command writes is dashboard_url's")


class ServerMd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = read(SERVER_MD)
        cls.dashboard = section(cls.server, "The dashboard")
        cls.option_a = joined(part(cls.server, OPTION_A))
        cls.option_b = part(cls.server, OPTION_B)
        cls.login = load("data/login.json")

    def test_the_setup_options_table_offers_both(self):
        row = re.search(r"^\| Dashboard access \|(.+)$", section(self.server, "Two setup options"), re.M).group(1)
        self.assertIn("SSH tunnel", row)
        self.assertIn("web address", row)

    def test_the_tunnel_keeps_alive_and_can_reconnect(self):
        tunnels = [line for block in code_blocks(self.option_b) for line in block if " -L " in line]
        self.assertTrue(tunnels)
        for tunnel in tunnels:
            self.assertIn("-o ServerAliveInterval=30", tunnel)
        self.assertTrue([line for line in tunnels if line.startswith("while true; do ssh ")], "a loop that reconnects")
        # ssh catches Ctrl+C and exits, so bash and zsh run on to `sleep 5` and the loop opens the tunnel again; a
        # second Ctrl+C during that wait ends the loop (tried in both shells, in a pty, on a test server)
        self.assertIn("press Ctrl+C twice: once to close ssh, and once more within 5 seconds", joined(self.option_b))

    def test_caddys_timeouts_are_claimed_for_the_protocols_they_hold_for(self):
        """read_header is Go's HTTP server's, so HTTP/1.1's and HTTP/2's; read_body and idle hold over HTTP/3 too: since
        2.11.6 Caddy caps a body's reads itself (http.ResponseController), and quic-go's HTTP/3 IdleTimeout is idle."""
        step3 = joined(part(self.server, "3. Copy the release to the server"))
        self.assertIn("Over HTTP/1.1 and HTTP/2, Caddy closes the connection when a client takes more", step3)
        self.assertIn("Over any protocol, AgentCake itself drops a request that arrives too slowly.", step3)
        claims = [claim.strip(" -") for claim in re.split(r"(?<=\.) ", step3) if "Caddy closes" in claim]
        self.assertTrue(claims)
        for claim in claims:
            with self.subTest(claim=claim):
                anywhere = claim.endswith(("to send a request's body.", "stays idle for 5 minutes."))
                self.assertTrue(claim.startswith("Over any protocol, " if anywhere else "Over HTTP/1.1 and HTTP/2, "))

    def test_a_log_driver_of_ones_own_needs_the_logging_blocks_changed(self):
        """docker-compose.yml sets the json-file driver for its log limits, over a driver set in daemon.json."""
        step4 = joined(part(self.server, "4. Start AgentCake"))
        self.assertIn("If you set a log driver in Docker's `daemon.json`, edit or remove the `logging` blocks", step4)

    def test_the_password_commands_are_the_ones_agentcake_prints(self):
        with open(API_WORDS, encoding="utf-8") as f:
            words = json.load(f)["login"]
        command = product()["command"]
        for setup in ("docker", "systemd"):
            with self.subTest(setup=setup):
                self.assertIn(words[setup].format(command=command), self.option_a)
        self.assertIn(f"{command} dashboard password", [line for block in code_blocks(self.dashboard) for line in block])

    def test_it_states_the_numbers_the_listener_uses_with_their_rules(self):
        """Each number with the rule it belongs to: the wait is one address's (login_limits.py: in a row, cleared by a
        login), a login is never extended, and the total closes logging in (test_anyone_can_close_logging_in)."""
        login = self.login
        self.assertIn(f"The password needs at least {login['min_chars']} characters. It can't be one character "
                      "repeated. It can't contain AgentCake's name, your site's domain, or the dashboard's name.",
                      self.option_a)
        self.assertIn(f"After {login['address_tries']} failed login attempts in a row from one IP address, that address "
                      f"waits {login['address_wait_minutes']} minutes.", self.option_a)
        self.assertIn(f"A login lasts {login['session_days']} days. Using the dashboard doesn't extend it.",
                      self.option_a)

    def test_with_systemd_caddy_is_checked_before_it_reloads(self):
        """As SERVER.md installs and upgrades AgentCake's site: caddy validate, then a reload, or a restart without the
        admin endpoint. Turning the block on restarts AgentCake first, whose dashboard listener the block sends to."""
        commands = [line for block in code_blocks(part(self.server, OPTION_A)) for line in block]
        self.assertEqual(commands.count(VALIDATE), 2, "turning it on and turning it off")
        self.assertEqual(self.option_a.count("Once it prints `Valid configuration`, run `sudo systemctl reload caddy`, "
                                             "or `sudo systemctl restart caddy` if your global options have "
                                             "`admin off`."), 2)
        self.assertIn("With systemd, run `sudo systemctl restart cake`, and then check Caddy's settings:", self.option_a)

    def test_logins_end_and_logging_in_opens_again(self):
        for words in ("**Log out** in the dashboard ends that login.", "Setting the password again ends every login.",
                      "Changing it in Settings ends every login except yours.",
                      "To open it again, set the password again on the server. The tunnel still opens the dashboard."):
            with self.subTest(words=words):
                self.assertIn(words, self.option_a)

    def test_turning_it_off_empties_both_settings_and_restarts(self):
        """config_sets leaves out an empty value, which turns a setting off: here it is the point. The restarts after
        each sed are what make Caddy read the changed file (both tried on a test server: the name stops answering, and
        answers again once turned on)."""
        command = product()["command"]
        part_a = part(self.server, OPTION_A)
        lines = [joined(line) for block in code_blocks(part_a) for line in block]
        for key in config.DASHBOARD_SETTINGS:
            with self.subTest(setting=key):
                self.assertIn(f'{command} config set {key} ""', lines)
        self.assertIn("Empty both settings, and then restart AgentCake. This deletes the account and every login.",
                      self.option_a)
        self.assertIn("Restart AgentCake and Caddy. With Docker Compose, run `docker compose restart agentcake caddy`.",
                      self.option_a)
        self.assertIn("Turn off the dashboard's block. With Docker Compose, run this in the release folder, and then "
                      "run `docker compose restart caddy`:", self.option_a)

    def test_the_settings_table_has_both_settings(self):
        rows = re.findall(r"^\| `([a-z_]+)` \|", section(self.server, "Settings"), re.M)
        for key in config.DASHBOARD_SETTINGS:
            self.assertIn(key, rows)

    def test_the_firewall_opens_no_new_port_for_it(self):
        port = config_sets(part(self.server, OPTION_A))["dashboard_listen"].rpartition(":")[2]
        row = re.search(rf"^\| {port} [^|]*\| ([^|]+) \|", section(self.server, "Firewall"), re.M)
        self.assertTrue(row, f"a row for port {port}")
        self.assertTrue(row.group(1).strip().startswith("Closed"))

    def test_upgrading_turns_the_block_on_in_the_new_release(self):
        upgrading = joined(section(self.server, "Upgrading"))
        self.assertEqual(upgrading.count("also turn on the dashboard's block"), 2, "with Docker Compose and systemd")
        self.assertIn("(#at-a-web-address)", upgrading)

    def test_an_sslip_io_name_for_the_dashboard_names_its_risk(self):
        risks = joined(part(self.server, "Sites without their own domain"))
        self.assertIn("fake login page", risks)
        self.assertIn("Your browser would send them your login", risks, "the cookie goes without any typing")

    def test_the_dashboards_dns_record_is_dns_only(self):
        """A record proxied by Cloudflare would let Cloudflare read the dashboard and its password."""
        step = re.search(r"^1\. (Add a DNS record for the dashboard's name.*?)(?=^2\. )", part(self.server, OPTION_A),
                         re.M | re.S)
        self.assertTrue(step)
        self.assertIn("DNS only", step.group(1))

    def test_anyone_can_close_logging_in(self):
        self.assertIn(f"After {self.login['total_tries']} failed login attempts in a row from anywhere, logging in closes. "
                      "Anyone on the internet can cause this on purpose.", self.option_a)

    def test_delete_all_data_keeps_the_account_and_the_logins(self):
        self.assertIn("**Delete all data** in Settings doesn't delete the account or the logins.", self.option_a)

    def test_the_drafts_wider_than_the_code_stay_out(self):
        """Each sentence of an earlier draft the review found wider than the code: doctor checks only that the name
        resolves; the page files load without a login, not the data; the cookie, not the browser's rule for names,
        keeps the login."""
        server = joined(self.server).lower()
        for old in ("The dashboard's name points to this server", "Its pages open without a login",
                    "Browsers keep each name's cookies and scripts apart", "Logging in is on.",
                    "logging in turns off", "To open the dashboard at a web address of your own instead"):
            with self.subTest(old=old):
                self.assertNotIn(old.lower(), server)


if __name__ == "__main__":
    unittest.main()
