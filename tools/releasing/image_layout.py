"""An image's files, read from an OCI layout tar: what tools/releasing/image_sources.py lists.

`docker buildx build --output type=oci,dest=<file>` writes such a tar (with a docker-container builder, or with Docker's
containerd image store), and so does `docker save` from Docker 25 on. Its index.json names an index of platforms
(release.json "base_image" "index_media_types": OCI's, or Docker's manifest list), or one platform's manifest, whose
config must then be of the platform asked for. The image's layers, gzip-compressed or not, apply in order: each one's
deletions (whiteouts and opaque folders) to the files of the layers below it, then its own files.

    read_layout(path, platform, settings, wanted)  (config, {path: bytes} of the files whose path wanted() keeps)
"""
import gzip
import io
import json
import tarfile

from tools.releasing.settings import ReleaseError

WHITEOUT, OPAQUE = ".wh.", ".wh..wh..opq"  # protocol: the OCI image spec's layer changesets
GZIP = b"\x1f\x8b"  # protocol: RFC 1952, the first two bytes of gzip data


def member_name(member):
    """A tar member's path, without the / and ./ that some writers put first (./, /./x); "" for the root (. or ./)."""
    name = member.name
    while name.startswith(("/", "./")):
        name = name[2:] if name.startswith("./") else name.lstrip("/")
    return "" if name == "." else name


def read_layout(path, platform, settings, wanted):
    try:
        with tarfile.open(path) as tar:
            blobs = {member_name(m): tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
    except (OSError, tarfile.TarError) as error:
        raise ReleaseError(f"cannot read {path}: {error}") from None
    if "index.json" not in blobs:
        raise ReleaseError(f"{path} is not an OCI layout: it has no index.json (`docker save` writes one from Docker "
                           "25 on)")

    def blob(digest):
        try:
            return blobs["blobs/" + digest.replace(":", "/")]
        except KeyError:
            raise ReleaseError(f"{path} lacks {digest}, which it names: was it saved with every platform?") from None

    try:
        descriptor = json.loads(blobs["index.json"])["manifests"][0]
        while descriptor.get("mediaType") in settings["base_image"]["index_media_types"]:
            choices = json.loads(blob(descriptor["digest"]))["manifests"]
            named = {f"{d['platform']['os']}/{d['platform']['architecture']}": d for d in choices if "platform" in d}
            if platform not in named:
                raise ReleaseError(f"{path} has no {platform} image; it has {', '.join(sorted(named))}")
            descriptor = named[platform]
        manifest = json.loads(blob(descriptor["digest"]))
        config = json.loads(blob(manifest["config"]["digest"]))
        held = f"{config['os']}/{config['architecture']}"
        layers = [layer["digest"] for layer in manifest["layers"]]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
        raise ReleaseError(f"{path} is not an OCI layout this reads: {type(error).__name__} {error}") from None
    if held != platform:
        raise ReleaseError(f"{path} holds a {held} image, not {platform}")
    files = {}
    for digest in layers:
        data = blob(digest)
        try:
            apply_layer(files, gzip.decompress(data) if data[:2] == GZIP else data, wanted)
        except (OSError, EOFError, tarfile.TarError) as error:
            raise ReleaseError(f"{path}: its layer {digest} cannot be read: {error}") from None
    return config, files


def apply_layer(files, data, wanted):
    """One layer over the files of the layers below it: its deletions (whiteouts, and opaque folders, which hide what
    the layers below have in them) apply to those, then its own files are added."""
    gone, emptied, added = set(), set(), {}
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar.getmembers():
            folder, _, base = member_name(member).rpartition("/")
            prefix = f"{folder}/" if folder else ""
            if base == OPAQUE:
                emptied.add(prefix)
            elif base.startswith(WHITEOUT):
                gone.add(prefix + base[len(WHITEOUT):])
            elif member.isfile() and wanted(prefix + base):
                added[prefix + base] = tar.extractfile(member).read()
    for name in list(files):
        if name in gone or any(name.startswith(g + "/") for g in gone) or any(name.startswith(e) for e in emptied):
            del files[name]
    files.update(added)
