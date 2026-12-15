"""Answers gzipped: the API's JSON answers for the dashboard's own requests, as they are written, and the compiled
pages' files from the gzipped copies a release's build made beside them.

compressed(response, request_headers, api) is what the local and dashboard listeners write (server.LocalHandler.send;
api: the request's path is below routes.API on a listener that serves the API, which the public listener never does,
though its path_prefix may itself begin with /api). A JSON answer to the API goes gzipped, with Content-Encoding: gzip,
to a request the page's own origin sent (Sec-Fetch-Site: same-origin, which every current browser sends with a page's
own fetches) whose Accept-Encoding allows gzip (script_response.accepts_gzip, RFC 9110 12.5.3), when gzip makes it
shorter even with the padding below; to any other request as it is: another site's page's, the website's own pages',
an address typed in, a browser's that sends no Sec-Fetch-Site, a command's. Either way it carries Vary:
Accept-Encoding, Sec-Fetch-Site, added to a Vary the answer has, so that a cache in between keeps the answers apart.
Anything else goes as it is: an answer that is not JSON, one already coded (the page script, script_response.py), one
to a path outside the API (collect, which other origins read, the middleware's /edge, the public health check).
Django's GZipMiddleware, which PostHog's Django serves through, compresses the same way (django/middleware/gzip.py and
django/utils/text.py compress_string, BSD; the approach, not its code): at zlib's default level, 6, only when that is
shorter, and with a file name of a random length under its max_random_bytes, 100, in the gzip header (padded). The
dashboard's answers are JSON of tens of kilobytes that gzip makes some ten times smaller, which a browser at the end of
an internet link gets that much sooner. No setting of this module's is a data file: the files in data/ make the judge's
version (judging.MODEL_DATA), and no verdict depends on how an answer is sent.

page_file(path, root, ctype, headers, request_headers) is a file of the compiled pages (assets.py). A release's build
writes <file>.gz beside each file of a suffix the pages serve whose gzip at level 9 is clearly smaller
(tools/releasing/webapp.py), without a time, as WhiteNoise compressed the static files PostHog 1.0 served when they were
collected (whitenoise/compress.py, MIT; the approach, not its code). A client that accepts gzip gets that copy, with
Content-Encoding: gzip, and any other client the file; both with Vary: Accept-Encoding. Nothing is compressed while
answering: the pages' scripts come to a megabyte. A file without a copy (a checkout's own `npm run build`) goes as it
is, without Vary, and so does one whose copy leads outside the build or whose gzip trailer gives another size than the
file's (a copy left beside a file that changed since, rebuilt or patched in place). The copies have no path of their
own: data/web.json serves no .gz suffix.

BREACH (breachattack.com): from the lengths of many compressed answers that hold both a secret and text of the
attacker's, someone who sees the encrypted traffic can guess the secret a character at a time. No answer holds a
credential: the login is the __Host- cookie, a header, which gzip does not touch; there is no CSRF token (Fetch Metadata
and Origin take its place, dashboard_server.py check 3); the middleware's secret is told only as set or not
(api/sources.py). The answers hold the visitors' data, beside which text an attacker sends as visits can sit (a path,
a referrer, a campaign). The two ways left are closed here as far as they go:
  - requests the attacker's page makes the victim's browser send with its login are never gzipped: one that another
    site or the website's own pages send is refused before its login (check 3), and one from a browser without Fetch
    Metadata (Safari before 16.4), which is answered as a page opened from a link is, goes as it is;
  - the dashboard's own requests, once a guess was planted as a visit: each load of the owner's dashboard shows an
    observer one length of an answer that holds the guess, and the padding hides that length within 100 bytes, against
    a byte or so that a right guess saves, so that one guess needs a great many loads (Heal The Breach, the paper
    Django's padding follows).
The local listener answers this computer only (api/answers.py), whose traffic crosses no network. The pages' files hold
no secret.
"""
import gzip
import os
import pathlib
import secrets
import zlib
from http import HTTPStatus

from agentcake.responses import JSON, Response
from agentcake.script_response import ACCEPT_ENCODING, CONTENT_ENCODING, GZIP, VARY, accepts_gzip

COPY_SUFFIX = ".gz"  # protocol: a file's gzipped copy beside it, as gzip(1) names it (nginx's gzip_static reads it)
LEVEL = zlib.Z_DEFAULT_COMPRESSION  # zlib's default, 6: the level Django's compress_string gives gzip
SEC_FETCH_SITE = "Sec-Fetch-Site"  # protocol: who sent a request, as the browser tells it (Fetch Metadata)
SAME_ORIGIN = "same-origin"  # protocol: Sec-Fetch-Site of a request the page's own origin sent (Fetch Metadata)
VARIES = (ACCEPT_ENCODING, SEC_FETCH_SITE)  # the request's fields an API answer's coding depends on (RFC 9110 12.5.5)
PADDING = 100  # protocol: Django's GZipMiddleware.max_random_bytes, which the padded file name stays under
HEADER, FLAGS = 10, 3  # protocol: RFC 1952, a gzip member's fixed header and the offset of its FLG byte in it
NAME_END = b"\0"  # protocol: RFC 1952, the zero byte that ends a gzip header's file name
ISIZE = 4  # protocol: RFC 1952, a gzip member ends with its input's size in 4 bytes, little-endian
ISIZE_MODULUS = 2 ** 32  # protocol: RFC 1952, ISIZE is the input's size modulo 2**32


def compressed(response, request_headers, api):
    """The Response as the client gets it (the module docstring)."""
    if not api or response.ctype.split(";")[0].strip() != JSON or CONTENT_ENCODING in response.headers:
        return response
    body = response.body.encode() if isinstance(response.body, str) else response.body
    headers = {**response.headers, VARY: varied(response.headers.get(VARY))}
    if request_headers.get(SEC_FETCH_SITE) == SAME_ORIGIN and accepts_gzip(request_headers.get(ACCEPT_ENCODING)):
        packed = gzip.compress(body, LEVEL, mtime=0)
        if len(packed) + PADDING < len(body):
            return Response(response.status, padded(packed), response.ctype, {**headers, CONTENT_ENCODING: GZIP})
    return Response(response.status, body, response.ctype, headers)


def padded(packed):
    """packed with a file name of a random length under PADDING in its gzip header, as Django's compress_string pads
    it, so that the answer's length says less of what gzip made of it (the module docstring)."""
    header = bytearray(packed[:HEADER])
    header[FLAGS] |= gzip.FNAME
    return bytes(header) + b"a" * secrets.randbelow(PADDING) + NAME_END + packed[HEADER:]


def varied(vary):
    """A Vary value that names VARIES: the answer's own, with each added unless it names it (in any case)."""
    named = {name.strip().lower() for name in (vary or "").split(",")}
    missing = [name for name in VARIES if name.lower() not in named]
    return ", ".join(([vary] if vary else []) + missing)


def page_file(path, root, ctype, headers, request_headers):
    """The Response of a file of the compiled pages, inside root (the module docstring)."""
    copy = path + COPY_SUFFIX
    if not _copy_of(path, copy, root):
        return Response(HTTPStatus.OK, pathlib.Path(path).read_bytes(), ctype, headers)
    headers = {**headers, VARY: ACCEPT_ENCODING}
    if accepts_gzip(request_headers.get(ACCEPT_ENCODING)):
        return Response(HTTPStatus.OK, pathlib.Path(copy).read_bytes(), ctype, {**headers, CONTENT_ENCODING: GZIP})
    return Response(HTTPStatus.OK, pathlib.Path(path).read_bytes(), ctype, headers)


def _copy_of(path, copy, root):
    """Whether copy is the file's copy to send: a file inside root, as the file itself is (a link out of the build is
    passed over), whose gzip trailer gives the file's size (ISIZE: one read of 4 bytes), so that a copy left beside a
    file that changed since is never sent for it."""
    if not (os.path.isfile(copy) and os.path.realpath(copy).startswith(root + os.sep)):
        return False
    try:
        with open(copy, "rb") as f:
            f.seek(-ISIZE, os.SEEK_END)
            return int.from_bytes(f.read(ISIZE), "little") == os.path.getsize(path) % ISIZE_MODULUS
    except OSError:  # shorter than a trailer, or gone meanwhile
        return False
