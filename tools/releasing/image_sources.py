#!/usr/bin/env python3
"""What AgentCake's image holds, each part's licence, and the source of the parts whose licence asks for it.

AgentCake's image (Dockerfile) is the python:3.14-slim image (Debian's packages, the python image's own build of
CPython, and pip) plus the AgentCake wheel. Many of Debian's packages are under the GPL or the LGPL, whose terms ask
whoever passes the binaries on to offer their source as well. This tool reads an image as an OCI layout (a tar, as
`docker buildx build --output type=oci,dest=<file>` or `docker save` writes it: image_layout.py) and lists its parts,
and downloads the source of the Debian packages at their exact versions:

    python3 -I tools/releasing/image_sources.py list <image.tar> [--platform linux/amd64] [--json <file>]
        Each Debian package whose files dpkg has put on disk, its version, its source package and version, and the
        licences its copyright file names (the License fields of Debian's machine-readable format and its drafts; for
        a file in another form, its License fields, the licences it names in /usr/share/common-licenses/, and the
        GNU licences it names in words or by their short names). A package without a copyright file of its own takes
        the file of a package built from the same source: Debian lets a package's doc folder point at such a
        package's, and the slim image keeps the copyright files but not those links. A package is marked when a
        licence of its asks for the source (release.json "image_sources" "source_licences": the GPL, LGPL, AGPL, MPL
        and Sleepycat families), and when the image names none, so that its source is offered too. CPython's version
        and the sha256 of its source (the python image's PYTHON_VERSION and PYTHON_SHA256); the Python packages in
        site-packages (pip and AgentCake) and their licences.
        Markdown on standard output; --json writes the same list as JSON, which fetch reads.
    python3 -I tools/releasing/image_sources.py fetch <list.json>... <folder> [--image NAME] [--all] [--sizes]
        Takes the list of each of the image's platforms (their CPython must be the same build) and downloads, once,
        the source of each Debian package marked in any of them (--all: of every package) from snapshot.debian.org,
        Debian's archive of every version it ever published: the files snapshot lists for the source package and
        version in its folder of Debian's pool: its .dsc, which must be that package and version's, and the files the
        .dsc names (not any other snapshot lists, such as a dgit upload's git bundle), each checked against the SHA-1
        snapshot names and the SHA-256 the .dsc gives. CPython's source from python.org, checked against
        PYTHON_SHA256. Names are checked before anything is downloaded, and a package's files written only once all of
        it holds, so nothing goes outside the folder. Writes SOURCES.md into the folder: what it holds and where from,
        each file with its SHA-256 and the address it was downloaded from, under a heading that names the image (NAME,
        or the file names of the lists' images). source_image.py checks such a folder and the source image built from
        it (.github/workflows/image.yml). --sizes downloads only snapshot's lists of files and prints how many bytes
        the files they list come to.

Nothing is published here: the tool only reads an image and downloads public files. The standard library only, with
agentcake/downloads.py's urlopen: a redirect is followed only on the host asked and to HTTPS, and a body cut short is
refused.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)  # run as a script under python3 -I, the repository root is not on sys.path

from agentcake import downloads  # noqa: E402  (the repository goes on sys.path first)
from tools.releasing.image_layout import read_layout  # noqa: E402
from tools.releasing.settings import ReleaseError, load  # noqa: E402
from tools.releasing.source_folder import SOURCES_MD, package_folder, python_source, sources_md  # noqa: E402

STATUS = "var/lib/dpkg/status"  # protocol: dpkg's database of installed packages
NOT_ON_DISK = ("not-installed", "config-files")  # protocol: dpkg's states in which a package's files are gone
BINNMU = re.compile(r"\+b\d+$")  # protocol: Debian's binNMU suffix, a rebuild of the same source version
DOC = re.compile(r"^usr/share/doc/([^/]+)/copyright$")  # protocol: Debian policy 12.5, a package's copyright file
DIST_INFO = re.compile(r"^usr/local/lib/python3[^/]*/site-packages/([^/]+)\.dist-info/METADATA$")  # protocol: PEP 627
FORMAT = re.compile(r"^Format:\s*\S", re.M)  # protocol: copyright-format 1.0, and the DEP-5 drafts before it
LICENSE = re.compile(r"^License:[ \t]*(\S[^\n]*)", re.M)  # protocol: copyright-format 1.0, a License field
COMMON = re.compile(r"/usr/share/common-licenses/([A-Za-z][\w.+-]*\w)")  # protocol: Debian policy 12.5
GNU_WORDS = (("GNU General Public License", "GPL"), ("GNU Lesser General Public License", "LGPL"),
             ("GNU Library General Public License", "LGPL"), ("GNU Affero General Public License", "AGPL"))
GNU_SHORT = re.compile(r"(?<![A-Za-z])([AL]?GPL)(?=v?\d|[^A-Za-z]|$)")  # GPL, LGPLv2.1, AGPL-3; not GPLed
SOURCE_NAME = re.compile(r"[a-z0-9][a-z0-9.+-]+")  # protocol: Debian policy 5.6.1, a source package's name
VERSION = re.compile(r"(?:\d+:)?[A-Za-z0-9.+~-]+")  # protocol: Debian policy 5.6.12, [epoch:]upstream[-revision]
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+~_-]*")  # protocol: the names of a Debian source package's files


def wanted(name):
    return name == STATUS or DOC.match(name) or DIST_INFO.match(name)


# ---------------------------------------------------------------------------------------------------- what it holds
def paragraphs(text):
    """RFC 822-style paragraphs (dpkg's status, Debian's copyright files) as [{field: value}]."""
    found, current, last = [], {}, None
    for line in text.splitlines():
        if not line.strip():
            if current:
                found.append(current)
            current, last = {}, None
        elif line[0] in " \t" and last:
            current[last] += "\n" + line.strip()
        elif ":" in line:
            last, _, value = line.partition(":")
            current[last] = value.strip()
    if current:
        found.append(current)
    return found


def licences(text):
    """The licences a copyright file names, sorted: the License fields of the machine-readable format (a file with a
    Format line); else its License fields, the files in /usr/share/common-licenses/ it points to, and the GNU licences
    it names in words (even broken across lines) or by their short names, each family once."""
    names = set()
    for expression in LICENSE.findall(text):
        names.update(part.strip() for part in re.split(r"\s+(?:or|and)\s+|,", expression) if part.strip())
    if FORMAT.search(text):
        return sorted(names)
    names.update(name.split(".txt")[0] for name in COMMON.findall(text))
    flowing = " ".join(text.split())
    found = [name for words, name in GNU_WORDS if words.lower() in flowing.lower()] + GNU_SHORT.findall(flowing)
    for name in found:
        if not any(n.startswith(name) for n in names):
            names.add(name)
    return sorted(names)


def asks_for_source(names, settings):
    """Whether a licence of the list is of a family that asks for the source: GPL-2+, GPLv3, LGPL-2.1, MPL-2.0 and the
    like (a family's name, then a version, a +, a separator or nothing), not LGPL for GPL."""
    families = settings["image_sources"]["source_licences"]
    return any(re.match(rf"(?i){re.escape(family)}(?=v?\d|[-_ .+]|$)", name) for name in names for family in families)


def debian_packages(files, settings):
    """The installed packages, each with the copyright file it was read from ("" when none) and its licences."""
    found = []
    for package in paragraphs(files.get(STATUS, b"").decode("utf-8", "replace")):
        state = package.get("Status", "").split()[-1:]
        if not state or state[0] in NOT_ON_DISK:
            continue
        name, version = package["Package"], package["Version"]
        source, _, source_version = package.get("Source", name).partition(" ")
        source_version = source_version.strip("()") or BINNMU.sub("", version)
        path = f"usr/share/doc/{name}/copyright"
        found.append({"package": name, "version": version, "architecture": package.get("Architecture", ""),
                      "source": source, "source_version": source_version, "copyright_file": path if path in files
                      else "", "licences": licences(files[path].decode("utf-8", "replace")) if path in files else []})
    by_source = {}
    for row in found:
        if row["copyright_file"]:
            by_source.setdefault((row["source"], row["source_version"]), row)
    for row in found:
        donor = by_source.get((row["source"], row["source_version"]))
        if not row["copyright_file"] and donor:
            row["copyright_file"], row["licences"] = donor["copyright_file"], donor["licences"]
        row["asks_for_source"] = not row["licences"] or asks_for_source(row["licences"], settings)
    return sorted(found, key=lambda p: p["package"])


def python_packages(files):
    found = []
    for path, data in sorted(files.items()):
        if DIST_INFO.match(path):
            metadata = {}
            for line in data.decode("utf-8", "replace").split("\n\n", 1)[0].splitlines():
                key, _, value = line.partition(": ")
                metadata.setdefault(key, value)
            found.append({"name": metadata.get("Name", ""), "version": metadata.get("Version", ""),
                          "licence": metadata.get("License-Expression") or metadata.get("License", "")})
    return found


def inventory(path, platform, settings):
    config, files = read_layout(path, platform, settings, wanted)
    env = dict(entry.partition("=")[::2] for entry in config.get("config", {}).get("Env", []))
    return {"image": os.path.basename(path), "platform": platform,
            "python": {"version": env.get("PYTHON_VERSION", ""), "source_sha256": env.get("PYTHON_SHA256", ""),
                       "licence": settings["image_sources"]["python_licence"]},
            "python_packages": python_packages(files), "debian": debian_packages(files, settings)}


def count(number, thing):
    """"1 Debian package", "2 Debian packages"."""
    return f"{number} {thing}" + ("" if number == 1 else "s")


def markdown(listed):
    debian = listed["debian"]
    marked = [p for p in debian if p["asks_for_source"]]
    unknown = [p for p in marked if not p["licences"]]
    sources = sorted({(p["source"], p["source_version"]) for p in marked})
    lines = [f"# What {listed['image']} ({listed['platform']}) holds", "",
             f"{count(len(debian), 'Debian package')}; the source of {len(marked)} is offered "
             f"({count(len(sources), 'source package')}): {len(marked) - len(unknown)} under a licence that asks for "
             f"it, {len(unknown)} whose licence the image does not say. CPython {listed['python']['version']} "
             f"({listed['python']['licence']}); {count(len(listed['python_packages']), 'Python package')}.", "",
             "| Package | Version | Source package | Licences | Source offered |", "|---|---|---|---|---|"]
    for p in debian:
        names = ", ".join(p["licences"]) or ("(no copyright file)" if not p["copyright_file"] else "(none named)")
        lines.append(f"| {p['package']} | {p['version']} | {p['source']} {p['source_version']} | {names} | "
                     f"{'yes' if p['asks_for_source'] else ''} |")
    lines += ["", "| Python package | Version | Licence |", "|---|---|---|"]
    lines += [f"| {p['name']} | {p['version']} | {p['licence']} |" for p in listed["python_packages"]]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------------- the source
def _get(url, timeout_s):
    """A GET as agentcake/downloads.py makes one: a redirect followed only on the host asked and to HTTPS, a body cut
    short refused."""
    try:
        with downloads.urlopen(url, timeout_s) as response:
            body = response.read()
            downloads.check_whole(response, len(body))
            return body
    except downloads.ATTEMPT_ERRORS as error:
        raise ReleaseError(f"cannot read {url}: {error}") from None


def source_files(source, version, rules, fetch):
    """[(file name, sha1, size)] snapshot.debian.org lists for a source package at a version: for each file, the name
    it has in the package's folder of Debian's pool (/pool/<area>/<prefix>/<source>; the same bytes may be listed
    elsewhere too, under another name)."""
    url = rules["snapshot_srcfiles"].format(source=urllib.parse.quote(source, safe="+"),
                                            version=urllib.parse.quote(version, safe=":+~"))
    try:
        listed, files = json.loads(fetch(url)), set()
        for entry in listed["result"]:
            infos = [info for info in listed["fileinfo"][entry["hash"]] if info["path"].endswith(f"/{source}")]
            if not infos:
                raise ReleaseError(f"{url} lists {entry['hash']} outside {source}'s folder of Debian's pool")
            files.add((infos[0]["name"], entry["hash"], infos[0]["size"]))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise ReleaseError(f"{url} lists no files") from None
    for name, _, _ in files:
        if not FILE_NAME.fullmatch(name):
            raise ReleaseError(f"{url} lists a file named {name!r}, not a source file's name")
    return sorted(files)


def checked(data, algorithm, expected, what):
    got = hashlib.new(algorithm, data).hexdigest()
    if got != expected:
        raise ReleaseError(f"{what}: {algorithm} {got}, not {expected}")
    return data


def source_package(source, version, files, rules, fetch):
    """{name: bytes} of the source package: its .dsc, then the files the .dsc names (snapshot may list more, such as the
    git bundle a dgit upload adds), each checked against the SHA-1 snapshot names and the SHA-256 the .dsc gives. The
    .dsc must be the one of this source package and version."""
    sha1s = {name: sha1 for name, sha1, _ in files}

    def download(name):
        return checked(fetch(rules["snapshot_file"].format(sha1=sha1s[name])), "sha1", sha1s[name], name)

    dscs = [name for name in sha1s if name.endswith(".dsc")]
    if len(dscs) != 1:
        raise ReleaseError(f"snapshot.debian.org lists {len(dscs)} .dsc files for {source} {version}, not one")
    dsc = dscs[0]
    got = {dsc: download(dsc)}
    fields = next((p for p in paragraphs(got[dsc].decode("utf-8", "replace")) if "Checksums-Sha256" in p), None)
    if fields is None:
        raise ReleaseError(f"{dsc} has no Checksums-Sha256")
    if (fields.get("Source"), fields.get("Version")) != (source, version):
        raise ReleaseError(f"{dsc} is the .dsc of {fields.get('Source')} {fields.get('Version')}, not {source} "
                           f"{version}")
    for line in fields["Checksums-Sha256"].splitlines():
        words = line.split()  # sha256, size, name
        if len(words) != 3:
            continue
        sha256, _, name = words
        if name not in sha1s:
            raise ReleaseError(f"{dsc} names {name}, which snapshot.debian.org does not list")
        got[name] = checked(download(name), "sha256", sha256, name)
    return got


def inside(folder, name):
    """folder/name, refused unless it is a file of folder itself."""
    path = os.path.join(folder, name)
    if os.path.dirname(os.path.realpath(path)) != os.path.realpath(folder):
        raise ReleaseError(f"{name!r} would be written outside {folder}")
    return path


def merged(lists):
    """One list of the parts of an image's platforms, from the list of each (`list --json`): their Debian packages
    together, so that fetch_sources downloads each source package once. Their CPython must be one build: the python
    image builds the same release for each platform."""
    pythons = []
    for listed in lists:
        if listed["python"] not in pythons:
            pythons.append(listed["python"])
    if len(pythons) != 1:
        named = [p["version"] for p in pythons]
        if len(set(named)) < len(named):  # one version, built from other source: the hashes tell them apart
            named = [f"{p['version']} (source sha256 {p['source_sha256']})" for p in pythons]
        raise ReleaseError(f"the lists name CPython {' and '.join(named)}: the platforms of one image have one CPython")
    images = list(dict.fromkeys(listed["image"] for listed in lists))
    return {"image": ", ".join(images), "platform": ", ".join(listed["platform"] for listed in lists),
            "python": pythons[0], "debian": [package for listed in lists for package in listed["debian"]]}


def wanted_sources(listed, every=False):
    """(source package, version) of each package the list marks (every: of each package), once each, sorted; refused
    unless each is a Debian source package's name and version."""
    wanted = sorted({(p["source"], p["source_version"]) for p in listed["debian"] if every or p["asks_for_source"]})
    for source, version in wanted:
        if not (SOURCE_NAME.fullmatch(source) and VERSION.fullmatch(version)):
            raise ReleaseError(f"{source!r} {version!r} is not a Debian source package's name and version")
    return wanted


def fetch_sources(listed, folder, settings, every=False, sizes_only=False, fetch=None, name=None):
    """Downloads into folder what `fetch` does (the module's docstring), SOURCES.md naming the image name; returns
    (the files written, the bytes the Debian sources come to; with sizes_only, the bytes of every file snapshot lists
    for them). fetch(url) returns the bytes at url; the default asks the network."""
    rules = settings["image_sources"]
    fetch = fetch or (lambda url: _get(url, rules["timeout_s"]))
    wanted = wanted_sources(listed, every)
    python, url = listed["python"], python_source(listed["python"], rules)
    written, total, packages, rows = [], 0, [], []
    for source, version in wanted:
        files = source_files(source, version, rules, fetch)
        if sizes_only:
            total += sum(size for _, _, size in files)
            continue
        got = source_package(source, version, files, rules, fetch)
        total += sum(len(data) for data in got.values())
        packages.append((source, version, sorted(got)))
        sha1s, package = {file_name: sha1 for file_name, sha1, _ in files}, package_folder(source, version)
        target = inside(folder, package)
        os.makedirs(target, exist_ok=True)
        for file_name, data in got.items():
            with open(inside(target, file_name), "wb") as f:
                f.write(data)
            written.append(os.path.join(target, file_name))
            rows.append((f"{package}/{file_name}", hashlib.sha256(data).hexdigest(),
                         rules["snapshot_file"].format(sha1=sha1s[file_name])))
    if not sizes_only:
        os.makedirs(folder, exist_ok=True)
        path = inside(folder, url.rsplit("/", 1)[1])
        with open(path, "wb") as f:
            f.write(checked(fetch(url), "sha256", python["source_sha256"], url))
        written.append(path)
        rows.append((os.path.basename(path), python["source_sha256"], url))
        with open(os.path.join(folder, SOURCES_MD), "w", encoding="utf-8", newline="\n") as f:
            f.write(sources_md(listed, name, rules, packages, rows))
    return written, total


def main(argv=None):
    parser = argparse.ArgumentParser(description="List what AgentCake's image holds, and download its source.")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="list the image's parts and their licences")
    listing.add_argument("image")
    listing.add_argument("--platform", default="linux/amd64")
    listing.add_argument("--json")
    fetching = commands.add_parser("fetch", help="download the source of the parts whose licence asks for it")
    fetching.add_argument("lists", nargs="+", metavar="list.json", help="the list of each of the image's platforms")
    fetching.add_argument("folder")
    fetching.add_argument("--image", help="the image's name, for SOURCES.md (default: the lists' image files)")
    fetching.add_argument("--all", action="store_true")
    fetching.add_argument("--sizes", action="store_true")
    args = parser.parse_args(argv)
    settings = load()
    try:
        if args.command == "list":
            listed = inventory(args.image, args.platform, settings)
            if args.json:
                with open(args.json, "w", encoding="utf-8") as f:
                    json.dump(listed, f, indent=1)
            print(markdown(listed), end="")
            return 0
        lists = []
        for path in args.lists:
            with open(path, encoding="utf-8") as f:
                lists.append(json.load(f))
        written, total = fetch_sources(merged(lists), args.folder, settings, args.all, args.sizes, name=args.image)
        print(f"image_sources: {len(written)} files written; the Debian sources come to {total} bytes")
        return 0
    except ReleaseError as error:
        print(f"image_sources: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
