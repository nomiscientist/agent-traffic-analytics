"""`agentcake doctor` on this computer: each line that prints a value doctor did not write (a page cache's header, an
error's own words, a host name) or an option of its own (each framework's no-store option) stays within 5 sentences
and 54 words as printed, every value at its longest; and a line prints at most data/doctor.json's error_words of an
error's own words, cut before a full stop inside them, as the server's lines do. The errors are the longest Windows
gives, as Python has them (without their last full stop; two of them hold two sentences).

The token line past a page cache (doctor_live.past_the_cache and earlier_token): each way the request past the cache
ends, for each framework's no-store option and the general one, on this computer and on one that names a server, with
each page cache header doctor names (its value longer than a line keeps) and none. The page line of a page that did not
open, and of a certificate Python refused: each entry of data/doctor.json certificate_errors and a code none of them
lists, and of one refused from here or with no route there. Free disk space below its floor. Replay storage that cannot
be written, with each kind of stored replay this Python cannot read, and where a sandbox refuses the write, also as
Windows prints it. The city database that cannot be read, updates that failed, and an AgentCake this computer cannot
reach.

    python3 -I -m unittest discover -s tests -p test_doctor_local_line_length.py -v      (from the AgentCake folder)

A path, an address and a host name are one word each, as tests/test_doctor_line_length.py has them; the server's lines
are that module's. A sentence ends with a full stop before a space or the end, and a line that ends otherwise has one
sentence more (a command at its end).
"""
import errno
import os
import re
import shutil
import sqlite3
import ssl
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from agentcake import codecs, config, doctor, doctor_live, doctor_machine, geoip, paths, updates  # noqa: E402
from agentcake.datafiles import load  # noqa: E402
from agentcake.doctor_lines import SKIP, VERDICT_WORDS  # noqa: E402
from agentcake.wording import raw, text  # noqa: E402

HOST = "shop.brewbean-coffee-roasters.example.com"
PAGE = f"https://{HOST}/collections/single-origin-espresso/"
AGAIN = PAGE + "?cake-doctor=0f9a2e4b6c8d1e3f"  # the address past the cache (doctor's own query string)
SIGN_IN = f"https://{HOST}/wp-login.php?redirect_to=%2Fcollections%2Fsingle-origin-espresso%2F"
HEADER_VALUE = "Served supercache file from PHP while this page was being stored once more"  # more than a line keeps
TIMED_OUT = ("[WinError 10060] A connection attempt failed because the connected party did not properly respond after a"
             " period of time, or established connection failed because connected host has failed to respond")
UNREACHABLE = ("[WinError 1231] The network location cannot be reached. For information about network troubleshooting,"
               " see Windows Help")
FORBIDDEN = "An attempt was made to access a socket in a way forbidden by its access permissions"  # WSAEACCES
NO_ROUTE = "A socket operation was attempted to an unreachable network"  # WSAENETUNREACH
LOCKED = "The process cannot access the file because another process has locked a portion of the file"
POLICY = "This program is blocked by group policy. For more information, contact your system administrator"
REASON = "proxy certificates not allowed, please set the appropriate flag"  # OpenSSL's longest verify message
NAMES_A_SERVER = {"public_url": "https://cake.example.com", "path_prefix": "/cake"}
SENTENCE_END = re.compile(r"\.(?:\s|$)")
MB = 1024 * 1024
TOKEN_CHECK = doctor_live.token_check  # the real one, for a page past the cache without a token


def measured(line):
    """(sentences, words, the line as doctor prints it) of a (check, verdict, info) line."""
    check, verdict, info = line
    printed = text("doctor_line", verdict=text(VERDICT_WORDS[verdict]), check=check, info=info)
    return len(SENTENCE_END.findall(printed)) + (not printed.rstrip().endswith(".")), len(printed.split()), printed


def frameworks():
    """Each framework doctor knows, and one it does not (None)."""
    return sorted({spec["name"] for spec in load("data/frameworks.json")["frameworks"]}) + [None]


def cache_headers():
    """Each page cache header doctor names, with a long value, and none."""
    return [{name: HEADER_VALUE} for name in load("data/doctor.json")["page_cache"]["headers"]] + [{}]


def page_with(headers):
    return doctor_live.Page(200, "", "<html><body>Brew Bean</body></html>", headers, PAGE)


def answered(status, address=AGAIN, server_timing=""):
    """ask_again's stand-in: the page past the cache answered with status at address."""
    return lambda c, page, sent: (AGAIN, doctor_live.Page(status, server_timing, "", {}, address))


def unopened(error):
    """ask_again's stand-in: the page past the cache did not open, for error."""
    def ask(c, page, sent):
        raise doctor_live.PageNotOpened(error, AGAIN)
    return ask


class Lines(unittest.TestCase):
    def setUp(self):
        home = tempfile.mkdtemp(prefix="cake-test-")
        self.addCleanup(shutil.rmtree, home, True)
        patched = mock.patch.dict(os.environ, {"CAKE_HOME": home})
        patched.start()
        self.addCleanup(patched.stop)
        self.checked = []

    def configs(self):
        """(name, settings) on this computer alone and on one that names a server."""
        return [("this computer", config.load_cfg()), ("names a server", dict(config.load_cfg(), **NAMES_A_SERVER))]

    def assertWithinTheRule(self, line, case):
        sentences, words, printed = measured(line)
        self.checked.append(printed)
        self.assertLessEqual(sentences, 5, f"{case}: {printed}")
        self.assertLessEqual(words, 54, f"{case}: {printed}")

    def assertCut(self, line, error):
        """The line prints error's own words, at most error_words of them and none after a full stop inside them."""
        printed, kept = measured(line)[2], error.split(". ", 1)[0].split()[:load("data/doctor.json")["error_words"]]
        self.assertIn(" ".join(kept[:3]), printed)
        if len(error.split()) > len(kept):
            self.assertNotIn(" ".join(error.split()[:len(kept) + 1]), printed)


class PastTheCache(Lines):
    """The token line where the page came without a token and doctor asked for it once more past any page cache."""

    def outcomes(self):
        return {
            "no answer in time": unopened(TimeoutError("timed out")),
            "no answer": unopened(urllib.error.URLError(OSError(TIMED_OUT))),
            "no network": unopened(urllib.error.URLError(OSError(UNREACHABLE))),
            "redirected": answered(200, address=SIGN_IN),
            "an error page": answered(503),
            "no token there either": answered(200),
            "a good token there": answered(200, server_timing='cake;desc="t"'),
        }

    def test_each_way_it_ends_for_each_option_and_cache_header(self):
        line = (text("doctor_live_token"), True, "ok")
        for outcome, ask in self.outcomes().items():
            for setting, c in self.configs():
                for framework in frameworks():
                    for headers in cache_headers():
                        case = f"{outcome}, {setting}, {framework}, {headers or 'no cache header'}"
                        with self.subTest(case), mock.patch.object(doctor_live, "ask_again", ask), \
                                mock.patch.object(doctor_live, "token_check",
                                                  lambda c, token, fw: (line, {"u": 1}) if token
                                                  else TOKEN_CHECK(c, token, fw)):
                            said = doctor_live.past_the_cache(c, page_with(headers), {}, framework)[0]
                            self.assertWithinTheRule(said, case)
                            if outcome in ("no answer", "no network"):
                                self.assertCut(said, TIMED_OUT if outcome == "no answer" else UNREACHABLE)
        self.assertGreater(len(set(self.checked)), len(self.outcomes()))


class AnEarlierRequestsToken(Lines):
    """The token line where a cache kept an earlier request's token and the page past the cache has a good one."""

    def test_for_each_option_and_cache_header(self):
        passing = [(text(key), True, "ok") for key in ("doctor_live_token", "doctor_live_sec_fetch",
                                                         "doctor_live_signature")]
        again = answered(200, server_timing='cake;desc="t"')
        for setting, c in self.configs():
            for framework in frameworks():
                for headers in cache_headers():
                    case = f"{setting}, {framework}, {headers or 'no cache header'}"
                    with self.subTest(case):
                        with mock.patch.object(doctor_live, "ask_again", again), \
                                mock.patch.object(doctor_live, "token_check", lambda *_: (passing[0], {"u": 1})), \
                                mock.patch.object(doctor_live, "token_lines", lambda checked, sent: list(passing)):
                            lines = doctor_live.earlier_token(c, page_with(headers), {}, framework)
                        self.assertWithinTheRule(lines[0], case)


class APageThatDidNotOpen(Lines):
    """The page line of a page that did not open, and of one whose certificate Python's check refused."""

    def test_in_the_errors_own_words(self):
        """Also a connection refused from here and one with no route there, in Windows' words for them."""
        for error in (OSError(TIMED_OUT), OSError(UNREACHABLE), PermissionError(errno.EACCES, FORBIDDEN),
                      OSError(errno.ENETUNREACH, NO_ROUTE)):
            words = error.strerror or str(error)
            refused = doctor_live.PageNotOpened(urllib.error.URLError(error), PAGE)
            with self.subTest(error=words):
                with mock.patch.object(doctor_live, "open_page", side_effect=refused):
                    lines = doctor_live.page_checks(config.load_cfg(), PAGE, "next-app")
                self.assertWithinTheRule(lines[0], words)
                self.assertCut(lines[0], words)

    def test_each_certificate_entry_with_a_long_host_name_and_the_checks_own_words(self):
        entries = {spec["codes"][0]: spec["entry"] for spec in load("data/doctor.json")["certificate_errors"]}
        entries[None] = "doctor_live_cert_other"
        for code, entry in entries.items():
            error = ssl.SSLCertVerificationError(1, "certificate verify failed")
            error.verify_code, error.verify_message = code, REASON
            refused = doctor_live.PageNotOpened(urllib.error.URLError(error), PAGE)
            with self.subTest(code=code):
                with mock.patch.object(ssl, "OPENSSL_VERSION_INFO", (3, 5, 0, 0, 0)), \
                        mock.patch.object(doctor_live, "open_page", side_effect=refused):
                    lines = doctor_live.page_checks(config.load_cfg(), PAGE, "next-app")
                self.assertWithinTheRule(lines[0], f"code {code}")
                if "{reason}" in raw(entry):
                    self.assertCut(lines[0], REASON)
        self.assertEqual(len(set(self.checked)), len(entries))


class FreeDiskSpace(Lines):
    def test_below_its_floor(self):
        for floor_mb, free_mb in ((102400, 0), (102400, 102399), (2000, 1999)):
            with self.subTest(floor_mb=floor_mb, free_mb=free_mb):
                c = dict(config.load_cfg(), disk_min_free_mb=floor_mb)
                line = doctor_machine.disk_check(c, lambda path, free=free_mb: (10 ** 15, 0, free * MB))
                self.assertIs(line[1], False)
                self.assertWithinTheRule(line, f"{free_mb} MB free, floor {floor_mb} MB")

    def test_above_its_floor_and_off(self):
        for floor_mb in (2000, 0):
            c = dict(config.load_cfg(), disk_min_free_mb=floor_mb)
            line = doctor_machine.disk_check(c, lambda path: (10 ** 15, 0, 10 ** 13))
            self.assertWithinTheRule(line, f"floor {floor_mb} MB")


class ReplayStorage(Lines):
    def refusals(self):
        return [OSError(number, os.strerror(number)) for number in (errno.EPERM, errno.EACCES)] + \
               [OSError(errno.EACCES, LOCKED), OSError(errno.EPERM, POLICY)]

    def test_a_write_a_sandbox_refuses_as_each_system_says_it(self):
        for windows in (False, True):
            for refusal in self.refusals():
                with self.subTest(windows=windows, error=refusal.strerror):
                    with mock.patch.object(paths, "windows", lambda windows=windows: windows), \
                            mock.patch.object(doctor, "write_refusal", lambda place, refusal=refusal: refusal), \
                            mock.patch.object(doctor, "sandbox_refused", lambda error, place: True):
                        line = doctor.replay_storage()
                    self.assertIs(line[1], SKIP)
                    self.assertWithinTheRule(line, f"windows {windows}, {refusal.strerror}")
                    self.assertCut(line, refusal.strerror)

    def test_a_folder_that_cannot_be_written_with_each_kind_of_replay_this_python_cannot_read(self):
        """Each kind of stored replay doctor names (doctor.unreadable_words), its counts at their longest, with zlib's
        words where this Python has no lzma (new replays are stored with zlib there); a database it could not count,
        its error's own words cut as the refusal's are."""
        def counted(*kinds):
            return lambda wanted: {codec: (1234567, 1234567) for codec in wanted if codec in kinds}

        def not_counted(error):
            def kept_in(wanted):
                raise sqlite3.OperationalError(error)
            return kept_in

        cases = {"zstd, on a Python with lzma": (("lzma", "zlib"), counted("zstd"), None),
                 "zstd and lzma, on a Python with neither": (("zlib",), counted("zstd", "lzma"), None),
                 "zstd and lzma, on a Python with zstd but without lzma":
                     (("zlib", "zstd"), counted("zstd", "lzma"), None),
                 "lzma, on a Python without it": (("zlib", "zstd"), counted("lzma"), None),
                 "zstd left for the night, on a Python without lzma": (("zlib", "zstd"), counted("zstd"), None),
                 "zstd left for the night, on a Python with lzma": (("lzma", "zlib", "zstd"), counted("zstd"), None)}
        for error in (LOCKED, POLICY):  # the longest, and one with a full stop inside
            cases[f"a database it could not count ({error}), on a Python without lzma"] = \
                (("zlib",), not_counted(error), error)
        for refusal in self.refusals():
            for case, (readable, kept_in, count_error) in cases.items():
                with self.subTest(error=refusal.strerror, case=case):
                    with mock.patch.object(doctor, "write_refusal", lambda place, refusal=refusal: refusal), \
                            mock.patch.object(doctor, "sandbox_refused", lambda error, place: False), \
                            mock.patch.object(codecs, "readable", lambda readable=readable: readable), \
                            mock.patch.object(doctor, "_kept_in", kept_in):
                        line = doctor.replay_storage()
                    self.assertIs(line[1], False)
                    self.assertWithinTheRule(line, f"{case}, {refusal.strerror}")
                    self.assertCut(line, refusal.strerror)
                    if count_error:
                        self.assertCut(line, count_error)


class ErrorsOfThisComputer(Lines):
    """The city database that cannot be read, updates that failed, and an AgentCake this computer cannot reach."""

    def test_the_city_database_cannot_be_read(self):
        for error in (f"~/.cake/geo: [WinError 33] {LOCKED}", f"~/.cake/geo: {POLICY}"):
            with self.subTest(error=error), mock.patch.object(geoip, "status", lambda today=None: {"errors": [error]}):
                line = doctor_machine.places_check(config.load_cfg())
                self.assertWithinTheRule(line, error)
                self.assertCut(line, error)

    def test_updates_that_failed(self):
        cap = updates.settings()["error_chars"]
        for error in (f"<urlopen error {TIMED_OUT}>"[:cap], f"<urlopen error {UNREACHABLE}>"[:cap]):
            for auto in (True, False):
                for failing in (True, False):
                    found = {"auto": auto, "failing": failing, "failures": 1234,
                             "last": {"at": "2026-12-06T09:30:00+00:00", "ok": False, "error": error}}
                    with self.subTest(error=error, auto=auto, failing=failing), \
                            mock.patch.object(updates, "status", lambda c, found=found: found), \
                            mock.patch.object(geoip, "looks_up_places", lambda c: True):
                        line = doctor_machine.updates_check(config.load_cfg())
                        self.assertWithinTheRule(line, f"{error}, auto {auto}, failing {failing}")
                        self.assertCut(line, error)

    def test_agentcake_cannot_be_reached(self):
        base = config.base_url(config.load_cfg())
        for problem, error in ((doctor.BLOCKED, FORBIDDEN), (TIMED_OUT, TIMED_OUT), (UNREACHABLE, UNREACHABLE)):
            with self.subTest(error=error):
                line = doctor.not_reached(doctor.Reach(None, problem, error), base)[0]
                self.assertWithinTheRule(line, error)
                self.assertCut(line, error)


if __name__ == "__main__":
    unittest.main()
