"""`ping`: one self-check visit, marked as a test so it never counts as a real visit. It asks for the page
script first, as a page would, then sends one upload of an empty page view of the local page to collect (until
0.4.0 the visit went to the demo shop).

http_get(url, timeout) -> (status or None, text) is the small GET that ping and doctor use against the local server.
local() opens every request to this computer's AgentCake (ping's, doctor's, the log importer's): never through a
proxy, which urllib would take for 127.0.0.1 too from HTTP_PROXY or, on macOS and Windows, the system's settings, and
over plain HTTP (HTTP, config.base_url's), with no TLS settings to load.
selfcheck_upload(c, site) -> (session id, body) is that upload, of a page of site (an origin such as
http://127.0.0.1:7878); doctor sends one through the public address in server mode (doctor_public.py).
"""
import functools
import json
import secrets
import urllib.error
import urllib.request

from agentcake import __version__
from agentcake.config import base_url, ensure_cfg
from agentcake.datafiles import sizes
from agentcake.site_setup import SCRIPT_PATH
from agentcake.wording import product, text

HTTP = "http"  # protocol: the scheme of this computer's AgentCake (config.base_url), which local() opens
# urllib's handlers for plain HTTP: build_opener's but its proxy, FTP, file, data and HTTPS handlers
HTTP_HANDLERS = (urllib.request.UnknownHandler, urllib.request.HTTPHandler, urllib.request.HTTPDefaultErrorHandler,
                 urllib.request.HTTPRedirectHandler, urllib.request.HTTPErrorProcessor)


@functools.cache
def local():
    """The opener for this computer's AgentCake, over plain HTTP: no proxy, and no HTTPS handler, which since Python
    3.12 loads the TLS settings as it is made, which can fail (an SSLKEYLOGFILE that cannot be written) where no
    request needs them."""
    opener = urllib.request.OpenerDirector()
    for handler in HTTP_HANDLERS:
        opener.add_handler(handler())
    return opener


def http_get(url, timeout):
    try:
        with local().open(url, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "ignore")
    except urllib.error.HTTPError as e:  # an error answer: its status line, its body not read
        e.close()
        return None, str(e)
    except Exception as e:
        return None, str(e)


def selfcheck_upload(c, site):
    """(session id, body) of one self-check upload: an empty page view of site's front page, marked as a test."""
    session_id = "selfcheck" + secrets.token_hex(sizes()["random_bytes"]["selfcheck_id"])
    return session_id, json.dumps({"k": c["site_key"], "s": session_id, "u": site + "/?cake=selfcheck",
                                   "ua": f"{product()['command']}-selfcheck/{__version__}", "test": True,
                                   "e": []}).encode()


def ping():
    """One self-check visit, marked as a test (it never counts as a real session)."""
    c = ensure_cfg(); b = base_url(c)
    st, _ = http_get(b + SCRIPT_PATH, c["http_timeout_s"])
    _, body = selfcheck_upload(c, b)
    try:
        with local().open(urllib.request.Request(b + "/collect", data=body, method="POST"),
                          timeout=c["http_timeout_s"]):
            pass
        print(text("ping_sent", status=st)); return 0
    except urllib.error.HTTPError as e:  # an error answer: its status line, its body not read
        e.close()
        print(text("ping_failed", error=e)); return 1
    except Exception as e:
        print(text("ping_failed", error=e)); return 1
