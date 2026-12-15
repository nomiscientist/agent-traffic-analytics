"""The base image of AgentCake's image, named by its digest, so that every build of a release starts from the same
bytes.

The Dockerfile builds FROM the image its PYTHON_IMAGE argument names: python:3.14-slim, with its digest
(python:3.14-slim@sha256:<digest>). A build today and a build a year from now, GitHub's (.github/workflows/image.yml)
or a server's, start from the same layers; with the release's time (SOURCE_DATE_EPOCH), BuildKit's rewrite-timestamp,
the BuildKit image image.yml pins and its labels (SERVER.md, "AgentCake's image"), they make the same image, bit for
bit. A pinned base gets no fixes by itself, so `release.py refresh` moves the digest before each release to the one
Docker Hub serves for the tag that day, and `release.py build` refuses a Dockerfile whose base image has no digest, or
with a FROM that names neither that argument, an earlier stage nor an image by its digest. release.json "base_image"
names the file, the argument, Docker Hub's addresses and the platforms the image is built for, which the base image
must have.

    named(tree, settings)                       (name:tag, digest or None), as the Dockerfile's argument names them
    served_digest(image, settings, fetch=None)  the digest of the index Docker Hub serves for name:tag now (online)
    refresh(tree, settings, fetch=None)         writes that digest into the argument; True when it changed
    check(tree, settings)                       raises ReleaseError unless the argument names its image by digest
                                                and every FROM names it, an earlier stage or an image by its digest

fetch(url, headers) returns (headers, body) for a GET, the header names in lower case. The default asks the network
anonymously, as `docker pull` does, with agentcake/downloads.py's urlopen: a redirect is followed only on the host
asked and to HTTPS, and a body cut short is refused. A test hands in its own.
"""
import hashlib
import json
import os
import re
import urllib.parse
import urllib.request

from agentcake import downloads
from tools.releasing.settings import ReleaseError

DIGEST = re.compile(r"sha256:[0-9a-f]{64}")  # protocol: an OCI digest, with the algorithm Docker Hub uses
DIGEST_HEADER = "docker-content-digest"  # protocol: the registry API's header for the digest of what it served
SCRATCH = "scratch"  # protocol: Docker's empty image, which FROM names without pulling anything
REFRESH = ("run `python3 -I tools/release.py refresh`, which names the digest Docker Hub serves for the tag, and "
           "commit it")


def _rules(settings):
    return settings["base_image"]


def _lines(tree, settings):
    """The Dockerfile's lines, and the index of its one line that sets the argument."""
    rules = _rules(settings)
    try:
        with open(os.path.join(tree, rules["file"]), encoding="utf-8", newline="") as f:
            lines = f.read().split("\n")
    except OSError as error:
        raise ReleaseError(f"cannot read {rules['file']}: {error}") from None
    head = f"ARG {rules['arg']}="
    at = [index for index, line in enumerate(lines) if line.startswith(head)]
    if len(at) != 1:
        raise ReleaseError(f"{rules['file']} needs exactly one line that starts with {head}; it has {len(at)}")
    return lines, at[0]


def named(tree, settings):
    lines, at = _lines(tree, settings)
    image, _, digest = lines[at].partition("=")[2].strip().partition("@")
    first = image.split("/")[0]
    if "/" in image and ("." in first or ":" in first or first == "localhost"):
        raise ReleaseError(f"{_rules(settings)['file']} names {image}, with a registry: only Docker Hub's images are "
                           "pinned here, written by their short name (python:3.14-slim)")
    if digest and not DIGEST.fullmatch(digest):
        raise ReleaseError(f"{_rules(settings)['file']} names {image} with {digest!r}, which is not a sha256 digest")
    return image, digest or None


def _repository_and_tag(image, rules):
    """Docker Hub's repository and the tag: python:3.14-slim is library/python, 3.14-slim."""
    name, _, tag = image.rpartition(":")
    if not name or "/" in tag:
        raise ReleaseError(f"{rules['file']} names {image} without a tag")
    return (name if "/" in name else f"{rules['official_namespace']}/{name}"), tag


def _get(url, headers, timeout_s):
    request = urllib.request.Request(url, headers=headers)
    try:
        with downloads.urlopen(request, timeout_s) as response:
            body = response.read()
            downloads.check_whole(response, len(body))
            return {name.lower(): value for name, value in response.headers.items()}, body
    except downloads.ATTEMPT_ERRORS as error:
        raise ReleaseError(f"cannot read {url}: {error}") from None


def served_digest(image, settings, fetch=None):
    rules = _rules(settings)
    fetch = fetch or (lambda url, headers: _get(url, headers, rules["timeout_s"]))
    repository, tag = _repository_and_tag(image, rules)
    query = urllib.parse.urlencode({"service": rules["token_service"], "scope": f"repository:{repository}:pull"})
    try:
        token = json.loads(fetch(f"{rules['token_url']}?{query}", {})[1])["token"]
    except (ValueError, KeyError, TypeError):
        raise ReleaseError(f"{rules['token_url']} gave no token to pull {repository}") from None
    url = f"{rules['registry']}{repository}/manifests/{tag}"
    headers, body = fetch(url, {"Accept": ", ".join(rules["index_media_types"]), "Authorization": f"Bearer {token}"})
    digest = "sha256:" + hashlib.sha256(body).hexdigest()
    if headers.get(DIGEST_HEADER, digest) != digest:
        raise ReleaseError(f"{url} names {headers[DIGEST_HEADER]}, but what it sent hashes to {digest}")
    try:
        index = json.loads(body)
        kind, manifests = index.get("mediaType"), index.get("manifests") or []
        platforms = {f"{m['platform']['os']}/{m['platform']['architecture']}" for m in manifests if "platform" in m}
    except (ValueError, AttributeError, KeyError, TypeError):
        raise ReleaseError(f"{url} sent no index of platforms") from None
    if kind not in rules["index_media_types"]:
        raise ReleaseError(f"{url} sent {kind}, not an index of platforms: AgentCake's image needs "
                           f"{', '.join(rules['platforms'])}")
    missing = [platform for platform in rules["platforms"] if platform not in platforms]
    if missing:
        raise ReleaseError(f"{image} on Docker Hub has no {', '.join(missing)} image, which AgentCake's image is built "
                           "for")
    return digest


def refresh(tree, settings, fetch=None):
    image, _ = named(tree, settings)
    lines, at = _lines(tree, settings)
    written = f"ARG {_rules(settings)['arg']}={image}@{served_digest(image, settings, fetch)}"
    if written == lines[at]:
        return False
    lines[at] = written
    path = os.path.join(tree, _rules(settings)["file"])
    with open(path + ".tmp", "w", encoding="utf-8", newline="") as f:
        f.write("\n".join(lines))
    os.replace(path + ".tmp", path)
    return True


def _instructions(lines):
    """The Dockerfile's instructions as Docker reads them: comment lines left out, also inside an instruction, and a
    line that ends with a backslash continued on the next. (A Dockerfile that makes another character its escape reads
    as other instructions here: check() then refuses rather than passes it.)"""
    found, current = [], []
    for line in lines:
        if line.lstrip().startswith("#") or (current and not line.strip()):
            continue
        continued = line.rstrip().endswith("\\")
        current.append(line.rstrip()[:-1] if continued else line)
        if not continued:
            found.append(" ".join(current))
            current = []
    return (found + [" ".join(current)]) if current else found


def _unpinned(lines, rules):
    """The images FROM names that are neither the argument, an earlier stage (any case) nor named by digest."""
    stages, unpinned = {SCRATCH}, []
    for words in (instruction.split() for instruction in _instructions(lines)):
        if not words or words[0].upper() != "FROM":
            continue
        image, *rest = [word for word in words[1:] if not word.startswith("--")] or [""]
        if (image not in (f"${rules['arg']}", f"${{{rules['arg']}}}") and image.lower() not in stages
                and not DIGEST.fullmatch(image.rpartition("@")[2])):
            unpinned.append(image)
        if len(rest) == 2 and rest[0].upper() == "AS":
            stages.add(rest[1].lower())
    return unpinned


def check(tree, settings):
    rules = _rules(settings)
    image, digest = named(tree, settings)
    if digest is None:
        raise ReleaseError(f"{rules['file']} names its base image, {image}, without its digest, so two builds of the "
                           f"release could start from different bytes: {REFRESH}")
    unpinned = _unpinned(_lines(tree, settings)[0], rules)
    if unpinned:
        raise ReleaseError(f"{rules['file']} builds FROM {unpinned[0]}, which is neither the {rules['arg']} argument, "
                           "an earlier stage nor an image named by its digest: a build on another day could start "
                           "from other bytes")
