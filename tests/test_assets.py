"""The compiled local pages, served by agentcake/assets.py.

    python3 -I -m unittest discover -s tests -p test_assets.py -v      (from the AgentCake folder)

/ is the build's index.html, asked for again each time; the other files of the build are served by their suffix, the
content-named ones under assets/ kept by the browser, and the favicon at /favicon.ico, where browsers ask for it. A path outside the build, a suffix cake does not serve, or a NUL in
the path is 404. Without a build, / says how to make one (503), on Windows in two commands, as Windows PowerShell 5.1 has no &&,
with npm.cmd, which PowerShell runs under its default policy (it runs no npm.ps1).
The pages are found through paths.web_folder (tests/test_paths.py).
A file with a gzipped copy beside it (<file>.gz, which a release's build writes: tests/test_release_webapp.py) goes to
a browser that accepts gzip as that copy, with Content-Encoding: gzip, and as it is to any other client; both with Vary:
Accept-Encoding and the file's own type and cache time. A file without a copy (a checkout's build) goes as it is, with no
Vary, and so does one whose copy is a link out of the build or holds another size than the file's (a copy left beside a
file changed since). The copies have no path of their own.
"""
import gzip
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
from agentcake import paths, routes  # noqa: E402
from agentcake.responses import Request  # noqa: E402

INDEX = b"<!doctype html><title>pages</title>"
ICON = b"\x00\x00\x01\x00"  # the start of an .ico file
BROWSER = {"Accept-Encoding": "gzip, deflate, br, zstd"}  # what Chrome sends
SCRIPT_COPY, INDEX_COPY = gzip.compress(b"go()", mtime=0), gzip.compress(INDEX, mtime=0)  # as a release's build wrote them


def get(path, headers=None):
    return routes.resolve(routes.LOCAL, "GET", path)(Request(path, {}, headers or {}))


def build_commands():
    """The commands CONTRIBUTING.md's "Run it from source" gives in web/ to build the local pages, one each."""
    with open(os.path.join(HERE, "CONTRIBUTING.md"), encoding="utf-8") as f:
        block = re.search(r"^## Run it from source\n.*?```sh\ncd web\n(.*?)^cd \.\.$", f.read(), re.M | re.S)
    return block.group(1).splitlines()


class LocalPages(unittest.TestCase):
    def setUp(self):
        root = tempfile.mkdtemp(prefix="cake-web-")
        self.addCleanup(shutil.rmtree, root, True)
        self.dist = os.path.join(root, "dist")
        os.makedirs(os.path.join(self.dist, "assets"))
        for name, body in (("index.html", INDEX), ("demo.html", b"<p>demo</p>"), ("assets/main-AbC123.js", b"go()"),
                           ("assets/main-AbC123.css", b"a{}"), ("favicon.ico", ICON), ("notes.exe", b"MZ")):
            with open(os.path.join(self.dist, name), "wb") as f:
                f.write(body)
        with open(os.path.join(root, "secret.txt"), "w", encoding="utf-8") as f:
            f.write("outside the build")
        env = mock.patch.dict(os.environ, {"CAKE_WEB_DIR": self.dist})
        env.start()
        self.addCleanup(env.stop)

    def test_the_root_is_the_builds_index_asked_for_again_each_time(self):
        answer = get("/")
        self.assertEqual((answer.status, answer.body, answer.ctype), (200, INDEX, "text/html; charset=utf-8"))
        self.assertEqual(answer.headers["Cache-Control"], "no-cache")

    def test_content_named_files_are_kept_by_the_browser(self):
        script, style = get("/assets/main-AbC123.js"), get("/assets/main-AbC123.css")
        self.assertEqual((script.status, script.body, script.ctype), (200, b"go()", "text/javascript; charset=utf-8"))
        self.assertEqual(style.ctype, "text/css; charset=utf-8")
        self.assertIn("immutable", script.headers["Cache-Control"])
        self.assertEqual(get("/demo.html").headers["Cache-Control"], "no-cache")

    def test_the_favicon_is_where_browsers_ask_for_it(self):
        answer = get("/favicon.ico")
        self.assertEqual((answer.status, answer.body, answer.ctype), (200, ICON, "image/x-icon"))

    def test_nothing_outside_the_build_and_no_other_suffix(self):
        for path in ("/../secret.txt", "/%2e%2e/secret.txt", "/assets/../../secret.txt", "/notes.exe", "/missing.js"):
            self.assertEqual(get(path).status, 404, path)

    def test_a_nul_in_the_path_is_404(self):
        """No file name holds a NUL, and os.path refuses one with an error: anyone can send %00, and it is no file of the
        build."""
        for path in ("/%00", "/assets/%00.js", "/%00/../index.html"):
            self.assertEqual(get(path).status, 404, path)

    def test_the_demo_shop_and_the_api_keep_their_own_routes(self):
        self.assertIs(routes.resolve(routes.LOCAL, "GET", "/demo"), routes.resolve(routes.LOCAL, "GET", "/demo/"))
        self.assertNotEqual(get("/api/nothing").ctype, "text/html; charset=utf-8")

    def with_copies(self):
        for name, body in (("assets/main-AbC123.js.gz", SCRIPT_COPY), ("index.html.gz", INDEX_COPY)):
            with open(os.path.join(self.dist, name), "wb") as f:
                f.write(body)

    def test_a_browser_gets_the_gzipped_copy_with_the_files_type_and_cache_time(self):
        self.with_copies()
        for path, copy, cache in (("/assets/main-AbC123.js", SCRIPT_COPY, "public, max-age=31536000, immutable"),
                                  ("/", INDEX_COPY, "no-cache")):
            with self.subTest(path=path):
                answer = get(path, BROWSER)
                self.assertEqual((answer.status, answer.body), (200, copy))
                self.assertEqual(answer.ctype, get(path).ctype)
                self.assertEqual(answer.headers, {"Cache-Control": cache, "Content-Encoding": "gzip",
                                                  "Vary": "Accept-Encoding"})

    def test_a_client_that_does_not_accept_gzip_gets_the_file_as_it_is_still_with_vary(self):
        self.with_copies()
        for headers in ({}, {"Accept-Encoding": "identity"}, {"Accept-Encoding": "gzip;q=0"}):
            with self.subTest(headers=headers):
                answer = get("/assets/main-AbC123.js", headers)
                self.assertEqual((answer.status, answer.body), (200, b"go()"))
                self.assertNotIn("Content-Encoding", answer.headers)
                self.assertEqual(answer.headers["Vary"], "Accept-Encoding")

    def test_a_file_without_a_copy_goes_as_it_is_without_vary(self):
        answer = get("/assets/main-AbC123.css", BROWSER)
        self.assertEqual((answer.status, answer.body), (200, b"a{}"))
        self.assertEqual(answer.headers, {"Cache-Control": "public, max-age=31536000, immutable"})

    def test_the_copies_have_no_path_of_their_own(self):
        self.with_copies()
        for path in ("/assets/main-AbC123.js.gz", "/index.html.gz"):
            self.assertEqual(get(path, BROWSER).status, 404, path)

    def link(self, target, link):
        try:
            os.symlink(target, link)
        except OSError as error:  # Windows without the privilege to make links
            self.skipTest(f"no symbolic link here: {error}")

    def test_a_copy_that_leads_outside_the_build_is_not_sent(self):
        """A copy is read only inside the build, as the file itself is: one that is a link out of it is passed over,
        though what it leads to is a gzip of the file's size."""
        outside = os.path.join(os.path.dirname(self.dist), "outside.js.gz")
        with open(outside, "wb") as f:
            f.write(gzip.compress(b"evil", mtime=0))
        self.link(outside, os.path.join(self.dist, "assets", "main-AbC123.js.gz"))
        answer = get("/assets/main-AbC123.js", BROWSER)
        self.assertEqual((answer.status, answer.body), (200, b"go()"))
        self.assertEqual(answer.headers, {"Cache-Control": "public, max-age=31536000, immutable"})

    def test_pages_reached_through_a_link_still_go_as_their_copies(self):
        self.with_copies()
        linked = os.path.join(os.path.dirname(self.dist), "linked")
        self.link(self.dist, linked)
        with mock.patch.dict(os.environ, {"CAKE_WEB_DIR": linked}):
            answer = get("/assets/main-AbC123.js", BROWSER)
        self.assertEqual((answer.body, answer.headers["Content-Encoding"]), (SCRIPT_COPY, "gzip"))

    def test_a_copy_whose_trailer_does_not_give_the_files_size_is_passed_over(self):
        """A copy left beside a file that changed since (a page rebuilt or patched in place) is never sent for it:
        its gzip trailer (RFC 1952's ISIZE) gives another size. The file goes as one without a copy."""
        for copy in (gzip.compress(b"an older script", mtime=0), b"\x1f\x8b"):
            with self.subTest(copy=copy[:4]):
                with open(os.path.join(self.dist, "assets", "main-AbC123.js.gz"), "wb") as f:
                    f.write(copy)
                answer = get("/assets/main-AbC123.js", BROWSER)
                self.assertEqual((answer.status, answer.body), (200, b"go()"))
                self.assertEqual(answer.headers, {"Cache-Control": "public, max-age=31536000, immutable"})

    def test_without_a_build_the_root_says_how_to_make_one(self):
        """With CONTRIBUTING.md's commands, npm ci with --ignore-scripts among them: a plain npm ci warns of a package
        whose install script no allowScripts covers (fsevents, on macOS)."""
        commands = build_commands()
        self.assertEqual(commands, ["npm ci --ignore-scripts", "npm run build"])
        shutil.rmtree(self.dist)
        with mock.patch.object(paths, "windows", return_value=False):
            answer = get("/")
        self.assertEqual(answer.status, 503)
        self.assertIn(" && ".join(commands), answer.body)

    def test_on_windows_it_gives_the_two_commands_one_after_the_other(self):
        shutil.rmtree(self.dist)
        with mock.patch.object(paths, "windows", return_value=True):
            answer = get("/")
        self.assertEqual(answer.status, 503)
        self.assertIn("  and then  ".join(command.replace("npm ", "npm.cmd ", 1) for command in build_commands()),
                      answer.body)
        self.assertNotIn("&&", answer.body)


if __name__ == "__main__":
    unittest.main()
