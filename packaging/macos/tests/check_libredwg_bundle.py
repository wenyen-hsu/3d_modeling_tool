from __future__ import annotations

import hashlib
import json
import plistlib
import subprocess
import sys
import tarfile
from pathlib import Path

from check_macos_minimum import macho_minimum, version_tuple


def check_source(resources: Path) -> None:
    manifest = json.loads((resources / "THIRD_PARTY_MANIFEST.json").read_text())
    entry = next(row for row in manifest["native_components"] if row["name"] == "LibreDWG")
    archive, script = [resources / name for name in entry["corresponding_source"]]
    if hashlib.sha256(archive.read_bytes()).hexdigest() != entry["source_sha256"]:
        raise RuntimeError("LibreDWG Corresponding Source checksum mismatch")
    if not script.is_file() or not script.stat().st_size:
        raise RuntimeError("LibreDWG Corresponding Source build script is missing")
    license_path = resources / "ThirdPartyLicenses" / entry["license_files"][0]
    with tarfile.open(archive) as source:
        license_file = source.extractfile(f'libredwg-{entry["version"]}/COPYING')
        if license_file is None or license_file.read() != license_path.read_bytes():
            raise RuntimeError("LibreDWG COPYING differs from the shipped source")


def check_bundle(app: Path) -> None:
    resources = app / "Contents/Resources"
    check_source(resources)
    with (app / "Contents/Info.plist").open("rb") as stream:
        minimum = str(plistlib.load(stream)["LSMinimumSystemVersion"])
    backend = resources / "Backend"
    internal = backend / "_internal" if (backend / "_internal").is_dir() else backend
    for name in ("dwgread", "dwg2dxf", "dxf2dwg"):
        binary = internal / "libredwg/bin" / name
        architecture = subprocess.run(["file", "-b", str(binary)], check=True, capture_output=True, text=True).stdout
        if "arm64" not in architecture or "Mach-O" not in architecture:
            raise RuntimeError(f"LibreDWG binary is not Mach-O arm64: {binary}")
        minimums = macho_minimum(binary)
        if not minimums or any(version_tuple(value) > version_tuple(minimum) for value in minimums):
            raise RuntimeError(f"LibreDWG minos exceeds app minimum {minimum}: {binary}")
    print("LibreDWG arm64, deployment floor, source checksum, build script and COPYING verified.")


if __name__ == "__main__":
    check_bundle(Path(sys.argv[1]))
