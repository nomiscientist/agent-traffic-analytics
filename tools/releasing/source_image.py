#!/usr/bin/env python3
"""The source image, ghcr.io/tartini-ai/agentcake:<version>-source: the source of AgentCake's image's parts whose
licence asks for it, and nothing else. image_sources.py fetch writes the folder (source_folder.py says what it holds);
.github/workflows/image.yml builds the image from it, `FROM scratch` with the folder copied into release.json
"image_sources" "image_folder", and pushes it with the image. Two checks, run before anything is pushed, make sure
that it holds those files alone:

    python3 -I tools/releasing/source_image.py context <list.json>... <folder> [--image NAME]
        The folder, which is the source image's build context, for the lists of the image's platforms (image_sources.py
        list --json): it must hold the source of each source package they mark, in its folder (its .dsc, of that
        package and version, and the files the .dsc names, each with the SHA-256 the .dsc gives), CPython's (with the
        SHA-256 the image gives), and SOURCES.md, the one fetch writes for those files and NAME, which lists each file
        with its SHA-256: nothing else, no other file or folder and no link. SOURCES.md must not name what the
        release's scan looks for in a release's files (scan.py: this computer's home folder, the repository's folder,
        the build folder, which is this one, the git user's name and email), nor an e-mail address, nor a host, in an
        address or alone, other than the sources' and the registry of the image NAME names.
    python3 -I tools/releasing/source_image.py contents <image.tar> <folder> --digest DIGEST
        The source image built from the folder, as an OCI layout tar (`docker buildx build --output type=oci`): its
        index.json names the index DIGEST (buildx's containerimage.digest, which is pushed) and nothing else; that
        index lists the platforms of release.json "base_image" "platforms", once each; each blob read hashes to its
        name; and each platform's layers, every entry of each, hold the folder's files in image_folder, with their
        bytes, each once, and nothing else: no other file or folder, no link, no deletion, nothing after a layer's tar
        but zeros, no PAX record but a file's own.

Each problem is printed on standard error, and the command then exits 1; it exits 0 when there is none. The layers
are read as they stream, not into memory. The standard library only.
"""
import argparse
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import urllib.parse
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)  # run as a script under python3 -I, the repository root is not on sys.path

from tools.releasing import image_sources, scan  # noqa: E402  (the repository goes on sys.path first)
from tools.releasing.image_layout import GZIP, WHITEOUT, member_name  # noqa: E402
from tools.releasing.settings import ReleaseError, load  # noqa: E402
from tools.releasing.source_folder import SOURCES_MD, package_folder, python_source, sources_md  # noqa: E402

DSC = ".dsc"  # protocol: a Debian source package's control file, <source>_<version>.dsc
SUMS = "Checksums-Sha256"  # protocol: the .dsc's field of its files' SHA-256 sums
URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s|)>,]+")
# A host alone (example.org/x), not inside a word, a path, an address or a Debian version (+deb13u1.dsc, ~deb13u1).
HOST = re.compile(r"(?<![\w.@/+~:-])((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})(?![\w.-])")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
REGISTRY = re.compile(r"([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)(?::[0-9]+)?/")  # protocol: an image name's registry host
ADDRESSES = ("snapshot_srcfiles", "snapshot_file", "python_source")  # release.json's addresses of the sources
# protocol: POSIX pax keywords that only say what a file's own ustar header says (its name, size, owner and times)
PAX_OWN = {"path", "linkpath", "size", "mtime", "atime", "ctime", "uid", "gid", "uname", "gname"}


def digests(stream):
    """(sha256, sha1) of a binary stream, read in parts."""
    sha256, sha1 = hashlib.sha256(), hashlib.sha1()
    for part in iter(lambda: stream.read(io.DEFAULT_BUFFER_SIZE), b""):
        sha256.update(part)
        sha1.update(part)
    return sha256.hexdigest(), sha1.hexdigest()


# ---------------------------------------------------------------------------------------------------- the folder
def entries(folder):
    """{path in the folder, with /: "file", "folder" or "link"} of everything below folder; a link is not followed,
    and anything else (a pipe, a device) counts as a link."""
    found = {}
    for parent, folders, files in os.walk(folder):
        for name in folders + files:
            path = os.path.join(parent, name)
            kind = ("link" if os.path.islink(path) else "folder" if os.path.isdir(path)
                    else "file" if os.path.isfile(path) else "link")
            found[os.path.relpath(path, folder).replace(os.sep, "/")] = kind
    return found


def expected_files(listed, folder, rules, problems):
    """({path: the SHA-256 it must have, None for a .dsc and SOURCES.md}, [(source package, version, its files'
    names)]): what the folder must hold for listed's sources. The files of a source package are those its .dsc names;
    a .dsc of another package or version is a problem."""
    expected, packages = {SOURCES_MD: None}, []
    for source, version in image_sources.wanted_sources(listed):
        package = package_folder(source, version)
        dsc, names = f"{package}/{package}{DSC}", {f"{package}{DSC}"}
        expected[dsc] = None
        path = os.path.join(folder, package, f"{package}{DSC}")
        if os.path.isfile(path) and not os.path.islink(path):
            with open(path, "rb") as f:
                text = f.read().decode("utf-8", "replace")
            fields = next((p for p in image_sources.paragraphs(text) if SUMS in p), {})
            if (fields.get("Source"), fields.get("Version")) != (source, version):
                problems.append(f"{dsc} is not the .dsc of {source} {version}")
            for line in fields.get(SUMS, "").splitlines():
                words = line.split()  # sha256, size, name
                if len(words) == 3:
                    expected[f"{package}/{words[2]}"] = words[0]
                    names.add(words[2])
        packages.append((source, version, sorted(names)))
    expected[python_source(listed["python"], rules).rsplit("/", 1)[1]] = listed["python"]["source_sha256"]
    return expected, packages


def listed_rows(text):
    """{path: sha256} of the files SOURCES.md lists."""
    return dict(re.findall(r"(?m)^\| (\S+) \| ([0-9a-f]{64}) \| \S+ \|$", text))


def privacy_problems(text, folder, settings, name, files):
    """What SOURCES.md must not name: what scan.py looks for in a release's files, an e-mail address, and a host, in
    an address or alone, but the sources' and the registry of the image it names (name). files: the paths of the
    folder's files, whose names can look like hosts (Python-3.14.9.tar.xz) but are not."""
    found = [f"{SOURCES_MD} names {label}" for label, value in
             scan.personal_texts(ROOT, folder, settings["scan"]["min_chars"]).items() if value in text]
    if EMAIL.search(text):
        found.append(f"{SOURCES_MD} names an e-mail address")
    allowed = {urllib.parse.urlsplit(settings["image_sources"][key]).hostname for key in ADDRESSES}
    registry = REGISTRY.match(name or "")
    if registry:
        allowed.add(registry.group(1).lower())
    hosts = set()
    for address in URL.findall(text):
        try:
            host = urllib.parse.urlsplit(address).hostname
        except ValueError:
            host = None
        if host is None and f"{SOURCES_MD} names an address this cannot read" not in found:
            found.append(f"{SOURCES_MD} names an address this cannot read")
        hosts.add(host or "")
    names = {SOURCES_MD} | {path.rsplit("/", 1)[-1] for path in files}
    hosts |= {host.lower() for host in HOST.findall(text) if host not in names}
    if hosts - allowed - {""}:
        found.append(f"{SOURCES_MD} names a host other than the sources' and the image's registry")
    return found  # what was found, never its value: GitHub's log of a public repository is public


def context_problems(lists, folder, settings, name=None):
    """[problem] of the folder as the source image's build context (the module's docstring); [] when there is none."""
    listed, rules, problems = image_sources.merged(lists), settings["image_sources"], []
    expected, packages = expected_files(listed, folder, rules, problems)
    found = entries(folder)
    folders = {package_folder(source, version) for source, version, _ in packages}
    for path, kind in sorted(found.items()):
        if kind == "link":
            problems.append(f"the folder holds {path}, which is not a file")
        elif kind == "folder" and path not in folders:
            problems.append(f"the folder holds the folder {path}, which is not a source package's")
        elif kind == "file" and path not in expected:
            problems.append(f"the folder holds {path}, which is not a source of the image's parts")
    files = sorted(path for path, kind in found.items() if kind == "file" and path in expected)
    problems += [f"the folder lacks {path}" for path in sorted(set(expected) - set(files))]
    if SOURCES_MD not in files:
        return problems
    with open(os.path.join(folder, SOURCES_MD), "rb") as f:
        text = f.read()
    listed_sums, rows = listed_rows(text.decode("utf-8", "replace")), []
    for path in (path for path in files if path != SOURCES_MD):
        with open(os.path.join(folder, *path.split("/")), "rb") as f:
            sha256, sha1 = digests(f)
        for wanted, said in ((expected[path], "its .dsc or the image gives"),
                             (listed_sums.get(path), f"{SOURCES_MD} says")):
            if wanted is not None and sha256 != wanted:
                problems.append(f"{path} has the SHA-256 {sha256}, not the {wanted} {said}")
        address = rules["snapshot_file"].format(sha1=sha1) if "/" in path else python_source(listed["python"], rules)
        rows.append((path, sha256, address))
    if text != sources_md(listed, name, rules, packages, rows).encode("utf-8"):
        problems.append(f"{SOURCES_MD} is not the one fetch writes for these files")
    return problems + privacy_problems(text.decode("utf-8", "replace"), folder, settings, name, files)


# ---------------------------------------------------------------------------------------------------- the image
def blob(path, tar, members, digest):
    """The bytes of the layout's blob named digest, which must hash to it."""
    data = tar.extractfile(members["blobs/" + digest.replace(":", "/")]).read()
    if "sha256:" + hashlib.sha256(data).hexdigest() != digest:
        raise ReleaseError(f"{path} holds the blob {digest}, which does not hash to its name")
    return data


def platform_name(platform):
    """os/architecture[/variant] of an index entry's platform."""
    variant = [platform["variant"]] if "variant" in platform else []
    return "/".join([platform["os"], platform["architecture"]] + variant)


def platform_layers(path, tar, members, settings, digest):
    """{platform: [its layers' digests]} of the OCI layout: its index.json names the index digest, and nothing else;
    that index lists release.json's platforms, once each, and nothing else."""
    def read(name):
        return json.loads(blob(path, tar, members, name))

    platforms, named = settings["base_image"]["platforms"], []
    top = json.load(tar.extractfile(members["index.json"]))["manifests"]
    if len(top) != 1:
        raise ReleaseError(f"{path}: index.json names {len(top)} images, not one")
    if top[0]["digest"] != digest:
        raise ReleaseError(f"{path}: index.json names {top[0]['digest']}, not {digest}, which buildx built")
    if top[0].get("mediaType") in settings["base_image"]["index_media_types"]:
        named = [(platform_name(entry["platform"]), entry["digest"]) for entry in read(digest)["manifests"]]
    if sorted(name for name, _ in named) != sorted(platforms):
        raise ReleaseError(f"{path} is not an image of {' and '.join(platforms)}, once each")
    return {name: [layer["digest"] for layer in read(manifest)["layers"]] for name, manifest in named}


def check_blob(path, stream, digest):
    """A layer's blob, read as it streams, must hash to digest; gzip-compressed, it must be one gzip member whose
    header holds no name, comment or extra field, with nothing after it: Python's gzip reader skips all three."""
    sha256, inflate, after, part = hashlib.sha256(), None, b"", stream.read(1 << 20)
    if part[:2] == GZIP:
        inflate = zlib.decompressobj(16 + zlib.MAX_WBITS)  # protocol: RFC 1952 (16 + the window: a gzip wrapper)
        if part[3:4] != b"\0":  # protocol: RFC 1952's FLG byte, 0 when the header holds nothing optional
            raise ReleaseError(f"{path}: its layer {digest}'s gzip header holds a name, a comment or an extra field")
    while part:
        sha256.update(part)
        while inflate is not None and not inflate.eof:  # its output is not kept: at most 1 MiB at a time
            out = inflate.decompress(part, 1 << 20)
            part = inflate.unconsumed_tail
            if not part and len(out) < 1 << 20:
                break
        if inflate is not None and inflate.eof:  # what this part held after the member, or all of it
            after = after or part or inflate.unused_data
        part = stream.read(1 << 20)
    if "sha256:" + sha256.hexdigest() != digest:
        raise ReleaseError(f"{path} holds the blob {digest}, which does not hash to its name")
    if inflate is not None and not inflate.eof:
        raise ReleaseError(f"{path}: its layer {digest} ends inside its gzip stream")
    if after:
        raise ReleaseError(f"{path}: its layer {digest} has data after its gzip stream")


def layer_entries(path, tar, members, digest):
    """([(path, "file", sha256) or (path, "folder" or "link" or "deletion", None)], [problem]) of a layer,
    gzip-compressed or not, whose blob check_blob reads first, then read as it streams: nothing may follow its tar's
    end or a file's bytes but zeros, no entry may have a PAX record but its own name, size, owner and times, and each
    entry's owner is root (COPY's)."""
    member = members["blobs/" + digest.replace(":", "/")]
    check_blob(path, tar.extractfile(member), digest)
    stream = tar.extractfile(member)
    if stream.read(len(GZIP)) == GZIP:
        stream = gzip.GzipFile(fileobj=tar.extractfile(member))
    else:
        stream.seek(0)
    found, problems = [], []
    with tarfile.open(fileobj=stream, mode="r:") as layer:
        for entry in layer:
            name = member_name(entry).rstrip("/")
            problems += [f"its layer {digest}: /{name} has the PAX record {key}"
                         for key in sorted(set(entry.pax_headers) - PAX_OWN)]
            if entry.uid or entry.gid or {entry.uname, entry.gname} - {"", "root"}:
                problems.append(f"its layer {digest}: /{name} has an owner other than root")
            if os.path.basename(name).startswith(WHITEOUT):
                found.append((name, "deletion", None))
            elif entry.isfile():
                found.append((name, "file", digests(layer.extractfile(entry))[0]))
                if stream.read(-entry.size % tarfile.BLOCKSIZE).strip(b"\0"):  # the rest of its last block
                    problems.append(f"its layer {digest}: /{name} has more than zeros after its bytes")
            else:
                found.append((name, "folder" if entry.isdir() else "link", None))
        if layer.pax_headers:
            problems.append(f"its layer {digest} has a global PAX header")
        stream.seek(layer.offset)  # where the tar ended: its end-of-archive zeros, or what tarfile stopped at
        if any(part.strip(b"\0") for part in iter(lambda: stream.read(io.DEFAULT_BUFFER_SIZE), b"")):
            problems.append(f"its layer {digest} has data after its tar's end")
    return found, problems


def contents_problems(path, folder, settings, digest):
    """[problem] of the source image built from the folder, whose index buildx reported as digest (the module's
    docstring); [] when there is none."""
    inside = settings["image_sources"]["image_folder"]
    wanted, folders = {}, {"", inside}
    for name, kind in entries(folder).items():
        if kind == "file":
            with open(os.path.join(folder, *name.split("/")), "rb") as f:
                wanted[f"{inside}/{name}"] = digests(f)[0]
        elif kind == "folder":
            folders.add(f"{inside}/{name}")
    problems, read = [], {}
    try:
        with tarfile.open(path) as tar:
            members = {member_name(member): member for member in tar.getmembers() if member.isfile()}
            for platform, layers in platform_layers(path, tar, members, settings, digest).items():
                held = []
                for layer in layers:
                    if layer not in read:
                        read[layer] = layer_entries(path, tar, members, layer)
                        problems += read[layer][1]
                    held += read[layer][0]
                problems += platform_problems(platform, held, wanted, folders)
    except (OSError, EOFError, KeyError, IndexError, ValueError, TypeError, AttributeError, zlib.error,
            tarfile.TarError) as error:
        problems.append(f"{path} is not an OCI layout this reads: {type(error).__name__} {error}")
    except ReleaseError as error:
        problems.append(str(error))
    return problems


def platform_problems(platform, held, wanted, folders):
    """What one platform's image holds ([(path, kind, sha256)], every entry of its layers in order) that the folder
    does not, what it holds twice, and what it lacks."""
    problems, seen = [], set()
    for name, kind, sha256 in held:
        if name in seen:
            problems.append(f"{platform}: holds /{name} twice")
        seen.add(name)
        if kind == "file" and name in wanted:
            if sha256 != wanted[name]:
                problems.append(f"{platform}: /{name} has other bytes than the folder's")
        elif not (kind == "folder" and name in folders):
            problems.append(f"{platform}: holds /{name}, which the folder does not")
    files = {name for name, kind, _ in held if kind == "file"}
    return problems + [f"{platform}: lacks /{name}" for name in sorted(set(wanted) - files)]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check that the source image holds its sources and nothing else.")
    commands = parser.add_subparsers(dest="command", required=True)
    context = commands.add_parser("context", help="the folder fetch wrote: its sources and SOURCES.md, nothing else")
    context.add_argument("lists", nargs="+", metavar="list.json", help="the list of each of the image's platforms")
    context.add_argument("folder")
    context.add_argument("--image", help="the name fetch gave the image in SOURCES.md (its --image)")
    contents = commands.add_parser("contents", help="the source image built from the folder: its files, nothing else")
    contents.add_argument("image", help="the source image, an OCI layout tar")
    contents.add_argument("folder")
    contents.add_argument("--digest", required=True, help="the index's digest buildx reported (containerimage.digest)")
    args = parser.parse_args(argv)
    settings = load()
    try:
        if args.command == "context":
            lists = []
            for path in args.lists:
                with open(path, encoding="utf-8") as f:
                    lists.append(json.load(f))
            problems = context_problems(lists, args.folder, settings, args.image)
            done = "the folder holds the sources and SOURCES.md, and nothing else"
        else:
            problems = contents_problems(args.image, args.folder, settings, args.digest)
            done = "each platform's image holds the folder's files and nothing else"
    except ReleaseError as error:
        problems = [str(error)]
    for problem in problems:
        print(f"source_image: {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"source_image: {done}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
