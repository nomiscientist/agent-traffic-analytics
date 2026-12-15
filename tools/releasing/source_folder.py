"""The folder of the source of AgentCake's image's parts, as tools/releasing/image_sources.py fetch writes it and
source_image.py checks it, which is what the source image (ghcr.io/tartini-ai/agentcake:<version>-source) holds: a
folder for each Debian source package, named for the package and its version, with its .dsc and the files the .dsc
names; CPython's source beside them; and SOURCES.md, which says what the folder holds and where each file came from.
"""
import re

from tools.releasing.settings import ReleaseError

PYTHON_VERSION = re.compile(r"(\d+\.\d+\.\d+)(?:(?:a|b|rc)\d+)?")  # protocol: CPython's, its folder the final's
SOURCES_MD = "SOURCES.md"


def package_folder(source, version):
    """The folder of a source package's files: <source>_<version>, without the version's epoch, as Debian names its
    files."""
    return f"{source}_{version.split(':', 1)[-1]}"


def python_source(python, rules):
    """The address of CPython's source, in python.org's folder of its final version (3.15.0 for 3.15.0rc1)."""
    release = PYTHON_VERSION.fullmatch(python["version"])
    if not release:
        raise ReleaseError(f"{python['version']!r} is not a version of CPython")
    return rules["python_source"].format(folder=release.group(1), version=python["version"])


def sources_md(listed, name, rules, packages, files):
    """SOURCES.md for the folder of listed's sources (image_sources.py's list): the heading names the image (name, or
    the list's image files), then each source package (packages: [(source package, version, its files' names)]),
    CPython's source, and each file (files: [(path in the folder, with /, sha256, the address it came from)], every
    file but SOURCES.md) with its SHA-256 and address."""
    python = listed["python"]
    folders = "".join(f"| {source} | {version} | {', '.join(names)} |\n" for source, version, names in packages)
    rows = "".join(f"| {path} | {sha256} | {address} |\n" for path, sha256, address in sorted(files))
    return (f"# The source of what {name or listed['image']} ({listed['platform']}) holds\n\n"
            f"From {rules['snapshot_srcfiles'].split('/mr/')[0]}, each file checked against its SHA-1 there and the "
            f".dsc's SHA-256 sums:\n\n| Source package | Version | Files |\n|---|---|---|\n{folders}\n"
            f"CPython {python['version']}: {python_source(python, rules)}, sha256 {python['source_sha256']}\n\n"
            "Each file, its SHA-256 and the address it was downloaded from:\n\n| File | SHA-256 | From |\n"
            f"|---|---|---|\n{rows}")
