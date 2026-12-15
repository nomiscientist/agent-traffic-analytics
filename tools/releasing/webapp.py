"""The local pages in the release: web/ built by `npm ci --ignore-scripts && npm run build`, copied into the package.

The pages are built in the exported commit (source.py), from its package-lock.json, so no local node_modules or
uncommitted file takes part. `npm run build` ends with check:dist, which fails when sample data reached web/dist. The
result goes into the package, in the folder agentcake/data/web.json names ("folders" -> "release"), which is where
agentcake.paths.web_folder() looks first: inside the package, so a wheel installed anywhere has its pages. The
build also writes the bundled packages' licence notices into web/dist; notices.py checks they were copied. Beside each
copied file of a suffix the pages serve goes its gzipped copy when that pays (precompress), which agentcake/compression.py
sends to a browser that accepts gzip: the wheel, the .pyz and the release folder all carry the copies. Each is written
as reproducible.py writes the release folder's gzip, with GzipFile, no time and no name: its header is the same on
every platform, and its deflate stream depends on the file and on the zlib that compressed it, which the build's
summary names (build.py). A .gz the web build itself left goes first, so that every copy is this build's, and the
release stops unless each copy is the gzip of the file beside it (check_copies).
"""
import gzip
import io
import json
import os
import pathlib
import shutil
import zlib

from tools.releasing import commands, notices
from tools.releasing.settings import ReleaseError, package_folder

COPY_SUFFIX = ".gz"  # protocol: a file's gzipped copy beside it, as gzip(1) names it (agentcake/compression.py reads it)


def build(tree, settings):
    """Compile the pages in tree and copy them into the package; returns the folder they were copied to."""
    web = settings["web"]
    folder = os.path.join(tree, web["folder"])
    target = package_folder(tree, settings, web)
    if os.path.exists(target):
        raise ReleaseError(f"{os.path.relpath(target, tree)} is already in the commit: the compiled pages go there")
    for command in web["commands"]:
        commands.run(command, folder, tree)
    shutil.copytree(os.path.join(folder, web["dist"]), target)
    notices.check(tree, settings, target)
    precompress(target, tree, web)
    return target


def precompress(target, tree, web):
    """Write <file>.gz beside each file under target of a suffix the pages serve (the tree's web.json "types") whose
    gzip at web.precompress level is under keep_below of its size (release.json says why), after removing any .gz the
    web build left; then check_copies."""
    with open(os.path.join(tree, web["settings_file"]), encoding="utf-8") as f:
        served = json.load(f)["types"]
    rules = web["precompress"]
    for folder, _, names in os.walk(target):
        for name in names:
            if name.endswith(COPY_SUFFIX):
                os.remove(os.path.join(folder, name))
    for folder, _, names in os.walk(target):
        for name in sorted(names):
            if os.path.splitext(name)[1].lower() not in served:
                continue
            data = pathlib.Path(folder, name).read_bytes()
            copy = gzipped(data, rules["level"])
            if len(copy) < rules["keep_below"] * len(data):
                pathlib.Path(folder, name + COPY_SUFFIX).write_bytes(copy)
    check_copies(target)


def gzipped(data, level):
    """data in gzip as GzipFile writes it with no time and no name (the module docstring)."""
    out = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=out, compresslevel=level, mtime=0) as f:
        f.write(data)
    return out.getvalue()


def check_copies(target):
    """Stop the release unless every <file>.gz under target is the gzip of the file beside it."""
    for folder, _, names in os.walk(target):
        for name in sorted(names):
            if not name.endswith(COPY_SUFFIX):
                continue
            copy, path = pathlib.Path(folder, name), pathlib.Path(folder, name[:-len(COPY_SUFFIX)])
            where = os.path.relpath(copy, target)
            if not path.is_file():
                raise ReleaseError(f"the compiled pages' {where} has no file beside it")
            try:
                same = gzip.decompress(copy.read_bytes()) == path.read_bytes()
            except (OSError, EOFError, zlib.error):  # no gzip, or one cut short
                same = False
            if not same:
                raise ReleaseError(f"the compiled pages' {where} is not the gzip of the file beside it")
