"""The HTTP requests of the updates (detect/lists_build.py and geoip_build.py): urllib's, except that a redirect is
followed only on the host that was asked, never from HTTPS to plain HTTP, and that a body cut short fails the attempt.

An update reaches only the public addresses data/lists/sources.json and data/geo.json name (PRIVACY.md, "Where it goes,
and what goes online"), and urllib on its own follows a redirect to any host: DigitalOcean's list answered its address
with one to another host name. A redirect elsewhere fails that download, before anything is asked there, and the update
with it, leaving what is in use as it was; the address in sources.json or geo.json is then changed to where the file
moved. So does one from HTTPS to plain HTTP on the same host: anyone on the way could change what such an answer holds,
a signer's keys among them. A connection that ends before the body does fails the attempt too, so that a file cut
short never passes for the whole one: http.client's read(amt) hands over a body shorter than its Content-Length as if it
were whole, and raises IncompleteRead (an HTTPException, not an OSError) for a chunked one cut off.

    urlopen(request, timeout) -> the answer, as urllib.request.urlopen gives it; an error answer is raised as urllib's
                              HTTPError already closed, its status, reason and headers kept
    check_whole(answer, received)   CutShort when fewer bytes came than the answer's Content-Length announced
    attempts(url, retries, once, failed) -> once()'s answer, tried retries + 1 times while it fails with one of
                              ATTEMPT_ERRORS; after the last, failed(<url>: <its error>) is raised (each fetcher's
                              BuildError)
    RedirectElsewhere         a redirect to another host, or from HTTPS to HTTP (an urllib.error.URLError)
"""
import http.client
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from agentcake import digits

CONTENT_LENGTH = "Content-Length"  # protocol: RFC 9110 8.6
ATTEMPT_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, ValueError)


class RedirectElsewhere(urllib.error.URLError):
    """A source answered with a redirect to a host it doesn't name, or to plain HTTP."""


class CutShort(http.client.HTTPException):
    """A body that ended before the length its answer announced."""


def attempts(url, retries, once, failed):
    for attempt in range(retries + 1):
        try:
            return once()
        except ATTEMPT_ERRORS as error:
            if attempt == retries:
                raise failed(f"{url}: {error}") from error


def check_whole(answer, received):
    announced = answer.headers.get(CONTENT_LENGTH, "")
    if digits.DIGITS.fullmatch(announced) and digits.value(announced, received) is None:  # more than came, as text
        raise CutShort(f"{answer.url}: {received} of the {announced} bytes announced came before the connection ended")


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        asked, new = urlsplit(req.full_url), urlsplit(newurl)
        if new.hostname != asked.hostname or (asked.scheme == "https" and new.scheme != "https"):
            fp.close()  # the redirect's own answer: nothing more is read from it
            where = "another host" if new.hostname != asked.hostname else "without HTTPS"
            raise RedirectElsewhere(f"{req.full_url} redirects to {newurl}, {where}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SameHostRedirects)  # the default handlers, this one in place of the redirects'


def urlopen(request, timeout):
    """The answer; an error answer is raised as urllib's HTTPError closed, with its status, reason and headers: no
    caller may read an error's body, and none does. Left open, the garbage collector would close it, and Python 3.14
    and later warn (ResourceWarning) when it does."""
    try:
        return _OPENER.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        error.close()
        raise
