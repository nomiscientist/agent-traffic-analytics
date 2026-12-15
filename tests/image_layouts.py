"""Made-up images for the tests of tools/releasing/image_layout.py, image_sources.py and source_image.py: OCI layout
tars, as `docker buildx build --output type=oci` or `docker save` writes one, with dpkg's database, Debian copyright
files and a Python package's metadata; and stand-ins for snapshot.debian.org and python.org.
"""
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tempfile

STATUS = """Package: bash
Status: install ok installed
Architecture: amd64
Version: 5.2.37-2+b5

Package: libreadline8t64
Status: install ok installed
Architecture: amd64
Source: readline
Version: 8.2-6

Package: gcc-14-base
Status: install ok installed
Architecture: amd64
Source: gcc-14
Version: 14.2.0-19

Package: libgcc-s1
Status: install ok installed
Architecture: amd64
Source: gcc-14 (14.2.0-19)
Version: 14.2.0-19

Package: libffi8
Status: install ok installed
Architecture: amd64
Source: libffi
Version: 3.4.8-2

Package: zlib1g
Status: install ok installed
Architecture: amd64
Source: zlib (1:1.3.dfsg+really1.3.1-1)
Version: 1:1.3.dfsg+really1.3.1-1+b1

Package: libgone1
Status: deinstall ok config-files
Architecture: amd64
Version: 1.0-1
"""
MACHINE_READABLE = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: readline

Files: *
Copyright: the authors
License: GPL-3+

Files: debian/*
License: GPL-2+ or BSD-3-clause
 the text, indented
"""
FREE_FORM = """bash is under the GNU General Public License.
On Debian systems, the complete text of the GNU General Public License version 3 can be found in
`/usr/share/common-licenses/GPL-3'.
"""
PERMISSIVE = """Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/

Files: *
License: Expat
"""
RUNTIME = PERMISSIVE.replace("Expat", "GPL-3+ with GCC-exception-3.1")
METADATA = "Metadata-Version: 2.4\nName: pip\nVersion: 25.3\nLicense-Expression: MIT\n\nThe description.\n"
PYTHON_SHA256 = hashlib.sha256(b"made-up CPython source").hexdigest()
OCI_INDEX = "application/vnd.oci.image.index.v1+json"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"


def tar_bytes(files, compress=True):
    """A layer: a tar of {name: bytes}, gzip-compressed like the layers Docker pushes."""
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return gzip.compress(out.getvalue(), mtime=0) if compress else out.getvalue()


def layout(test, layers, env=None, uncompressed=(), index_type=OCI_INDEX, single=None, leave_out=(),
           platforms=("amd64", "arm64")):
    """An OCI layout tar of the layers ({name: bytes} each, gzip-compressed but those at the positions in
    uncompressed; or a layer's own bytes, as they are), or of each platform's own ({architecture: [layer]}); its path.
    Its index.json names an index of linux/amd64 and linux/arm64 (index_type; platforms: other architectures), each
    with a config of its own, or with single ("amd64") that platform's manifest alone, as `docker save` writes one.
    Files named in leave_out ("index.json", "config") are left out of the tar."""
    blobs = {}

    def add(data):
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        return digest

    manifests = {}
    for arch in (single,) if single else platforms:
        layer_digests = [add(files if isinstance(files, bytes) else tar_bytes(files, compress=position not in
                                                                              uncompressed))
                         for position, files in enumerate(layers[arch] if isinstance(layers, dict) else layers)]
        config = json.dumps({"architecture": arch, "os": "linux", "config": {"Env": env or [
            "PATH=/usr/local/bin:/usr/bin", "PYTHON_VERSION=3.14.9", f"PYTHON_SHA256={PYTHON_SHA256}"]}}).encode()
        config_digest = add(config)
        if "config" in leave_out:
            del blobs[config_digest]
        manifests[arch] = add(json.dumps({"schemaVersion": 2, "mediaType": OCI_MANIFEST, "config": {
            "digest": config_digest}, "layers": [{"digest": digest} for digest in layer_digests]}).encode())
    if single:
        top = {"mediaType": OCI_MANIFEST, "digest": manifests[single]}
    else:
        entries = [{"mediaType": OCI_MANIFEST, "digest": digest, "platform": {"os": "linux", "architecture": arch}}
                   for arch, digest in manifests.items()]
        top = {"mediaType": index_type, "digest": add(json.dumps({"mediaType": index_type, "manifests": entries})
                                                         .encode())}
    files = {"oci-layout": b'{"imageLayoutVersion": "1.0.0"}', "index.json": json.dumps({"manifests": [top]}).encode()}
    files.update({"blobs/" + digest.replace(":", "/"): data for digest, data in blobs.items()})
    for name in leave_out:
        files.pop(name, None)
    folder = tempfile.mkdtemp(prefix="agentcake-image-sources-")
    test.addCleanup(shutil.rmtree, folder, ignore_errors=True)
    path = os.path.join(folder, "image.tar")
    with open(path, "wb") as f:
        f.write(tar_bytes(files, compress=False))
    return path


def image(test, status=STATUS):
    """The layers of a made-up image: the base's, then one that deletes a package's copyright file and the folder of
    a Python package, and adds pip's. libgcc-s1 has no copyright file, as in the slim image, which keeps only files
    (path-include /usr/share/doc/*/copyright), not the doc folders that point at another package's."""
    copyrights = {"libreadline8t64": MACHINE_READABLE, "bash": FREE_FORM, "zlib1g": PERMISSIVE, "libffi8": PERMISSIVE,
                  "libgone1": FREE_FORM, "gcc-14-base": RUNTIME}
    base = {f"usr/share/doc/{package}/copyright": text.encode() for package, text in copyrights.items()}
    base["var/lib/dpkg/status"] = status.encode()
    wheel = METADATA.replace("pip", "wheel")
    base["usr/local/lib/python3.14/site-packages/wheel-0.1.dist-info/METADATA"] = wheel.encode()
    top = {"usr/share/doc/zlib1g/.wh.copyright": b"",
           "usr/local/lib/python3.14/site-packages/.wh.wheel-0.1.dist-info": b"",
           "usr/local/lib/python3.14/site-packages/pip-25.3.dist-info/METADATA": METADATA.encode()}
    return layout(test, [base, top])


class StandInSnapshot:
    """snapshot.debian.org's srcfiles and file answers, and python.org's CPython source, from made-up files: for each
    source package of the list, an upstream tarball and a .dsc that names its SHA-256, as Debian's do (file names
    without the version's epoch), each listed under the source package's folder of Debian's pool."""

    def __init__(self, listed, rules, python="3.14.9"):
        self.rules, self.asked, self.packages, self.files, self.python = rules, [], {}, {}, python
        self.extra_info = {}  # sha1: fileinfo entries snapshot lists before the file's own
        for source, version in sorted({(p["source"], p["source_version"]) for p in listed["debian"]}):
            bare = version.split(":", 1)[-1]
            files = {f"{source}_{bare.rsplit('-', 1)[0]}.orig.tar.xz": f"{source} source".encode()}
            files[f"{source}_{bare}.dsc"] = self.dsc(source, version, files).encode()
            self.packages[(source, version)] = files
            for data in files.values():
                self.files[hashlib.sha1(data).hexdigest()] = data

    @staticmethod
    def dsc(source, version, files, checksums="Checksums-Sha256"):
        """A .dsc as Debian's archive serves one: clear-signed, its Checksums-Sha256 (named checksums) between its
        Checksums-Sha1 and its Files (MD5)."""
        def sums(digest):
            return "".join(f" {digest(data).hexdigest()} {len(data)} {name}\n" for name, data in files.items())
        return ("-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\nFormat: 3.0 (quilt)\n"
                f"Source: {source}\nBinary: {source}\nArchitecture: any\nVersion: {version}\n"
                f"Checksums-Sha1:\n{sums(hashlib.sha1)}{checksums}:\n{sums(hashlib.sha256)}"
                f"Files:\n{sums(lambda data: hashlib.md5(data, usedforsecurity=False))}\n"
                "-----BEGIN PGP SIGNATURE-----\n\niQIzBAEBCgAdFiEEc3RhbmQtaW4gc2lnbmF0dXJlLCBub3QgY2hlY2tlZA==\n=st4n\n"
                "-----END PGP SIGNATURE-----\n")

    def add(self, source, version, name, data):
        """Lists one more file for the source package."""
        self.packages[(source, version)][name] = data
        self.files[hashlib.sha1(data).hexdigest()] = data

    def __call__(self, url):
        self.asked.append(url)
        for (source, version), files in self.packages.items():
            if url == self.rules["snapshot_srcfiles"].format(source=source, version=version):
                info = {}
                for name, data in files.items():
                    sha1 = hashlib.sha1(data).hexdigest()
                    info[sha1] = self.extra_info.get(sha1, []) + [
                        {"name": name, "size": len(data), "archive_name": "debian",
                         "path": f"/pool/main/{source[0]}/{source}"}]
                return json.dumps({"result": [{"hash": h} for h in info], "fileinfo": info}).encode()
        for sha1, data in self.files.items():
            if url == self.rules["snapshot_file"].format(sha1=sha1):
                return data
        folder = re.match(r"[0-9.]*[0-9]", self.python).group()  # 3.15.0 for 3.15.0rc1, as python.org files it
        if url == self.rules["python_source"].format(folder=folder, version=self.python):
            return b"made-up CPython source"
        raise AssertionError(f"not a URL the stand-ins answer: {url}")
