from __future__ import annotations

import argparse
import importlib.metadata
import json
import platform
import plistlib
import re
import subprocess
from pathlib import Path


def version_tuple(value: str) -> tuple[int, ...]:
    parts = tuple(int(part) for part in value.split("."))
    return parts + (0,) * max(0, 3 - len(parts))


def validate_minimums(declared: str, wheel_version: tuple[int, ...], native_versions: list) -> None:
    if not native_versions:
        raise RuntimeError("no Mach-O binaries found in the app bundle")
    ceiling = version_tuple(declared)
    if version_tuple(".".join(map(str, wheel_version))) > ceiling:
        raise RuntimeError("wheel deployment target exceeds LSMinimumSystemVersion")
    for version, value, path in native_versions:
        if version > ceiling:
            raise RuntimeError(f"bundled Mach-O minimum {value} exceeds LSMinimumSystemVersion {declared}: {path}")


def wheel_minimum() -> tuple[tuple[int, ...], list[str]]:
    highest: tuple[int, ...] = (0, 0)
    sources: list[str] = []
    for distribution in importlib.metadata.distributions():
        wheel = distribution.read_text("WHEEL") or ""
        for line in wheel.splitlines():
            match = re.search(r"macosx_(\d+)_(\d+)_", line)
            if not match:
                continue
            version = version_tuple(f"{match.group(1)}.{match.group(2)}")
            if version > highest:
                highest = version
                sources = [f"{distribution.metadata.get('Name')}=={distribution.version}"]
            elif version == highest:
                sources.append(f"{distribution.metadata.get('Name')}=={distribution.version}")
    if highest == (0, 0):
        raise RuntimeError("no macOS wheel tags were found in the build environment")
    return highest, sorted(set(sources))


def macho_minimum(binary: Path) -> list[str]:
    output = subprocess.run(
        ["otool", "-l", str(binary)], check=True, capture_output=True, text=True
    ).stdout
    lines = output.splitlines()
    minimums: list[str] = []
    for index, line in enumerate(lines):
        if "cmd LC_BUILD_VERSION" in line:
            command = lines[index + 1 : index + 8]
            platform = next((row for row in command if row.strip().startswith("platform ")), "")
            if platform.strip() != "platform 1":
                continue
            minimum = next(
                (match.group(1) for row in command if (match := re.search(r"\bminos\s+(\d+(?:\.\d+)+)", row))),
                None,
            )
            if minimum is not None:
                minimums.append(minimum)
        elif "cmd LC_VERSION_MIN_MACOSX" in line:
            command = lines[index + 1 : index + 6]
            minimum = next(
                (match.group(1) for row in command if (match := re.search(r"\bversion\s+(\d+(?:\.\d+)+)", row))),
                None,
            )
            if minimum is not None:
                minimums.append(minimum)
    return minimums


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    parser.add_argument("expected_commit")
    args = parser.parse_args()
    app = args.app
    with (app / "Contents/Info.plist").open("rb") as stream:
        declared = str(plistlib.load(stream)["LSMinimumSystemVersion"])
    build_info = json.loads(
        (app / "Contents/Resources/BUILD_INFO.json").read_text(encoding="utf-8")
    )
    if build_info.get("source_commit") != args.expected_commit:
        raise RuntimeError("BUILD_INFO.json source_commit does not match the checkout")
    if build_info.get("minimum_macos") != declared:
        raise RuntimeError("BUILD_INFO.json minimum_macos does not match Info.plist")
    if build_info.get("platform") != "macOS-arm64":
        raise RuntimeError("BUILD_INFO.json platform must be macOS-arm64")
    if build_info.get("usd_brep_available") is not False or build_info.get("occt_available") is not True:
        raise RuntimeError("BUILD_INFO.json must declare native OCCT without usd-brep")
    if build_info.get("ocp_version") != "7.9.3.1.1":
        raise RuntimeError("packaged OCP must match the gated 7.9.3.1.1 runtime")
    manifest = json.loads((app / "Contents/Resources/THIRD_PARTY_MANIFEST.json").read_text())
    if not manifest.get("python_packages") or build_info.get("third_party") != manifest:
        raise RuntimeError("BUILD_INFO.json must contain the packaged license/version manifest")
    for key in ("source_commit", "source_tree_clean", "ocp_version", "usd_brep_available",
                "occt_available", "minimum_macos", "platform", "python_runtime"):
        if key not in manifest.get("build", {}) or manifest["build"][key] != build_info[key]:
            raise RuntimeError(f"packaged license manifest build field differs from BUILD_INFO.json: {key}")
    if build_info.get("python_runtime") != platform.python_version():
        raise RuntimeError("BUILD_INFO.json Python version does not match the build runtime")
    if platform.machine() != "arm64":
        raise RuntimeError("minimum-version audit must run with arm64 Python")

    wheel_version, wheel_sources = wheel_minimum()
    native_versions: list[tuple[tuple[int, ...], str, Path]] = []
    for path in app.rglob("*"):
        name = path.name.lower().replace("-", "_")
        if name == "usd_brep" or name.startswith(("usd_brep.", "usd_brep_")):
            raise RuntimeError(f"usd-brep must not be present in the bundle: {path}")
        if not path.is_file():
            continue
        description = subprocess.run(
            ["file", "-b", str(path)], check=True, capture_output=True, text=True
        ).stdout
        if "Mach-O" not in description:
            continue
        versions = macho_minimum(path)
        if not versions:
            raise RuntimeError(f"no macOS deployment target found in {path}")
        native_versions.extend((version_tuple(value), value, path) for value in versions)
    if not native_versions:
        raise RuntimeError("no Mach-O binaries found in the app bundle")

    native_version = max(value for value, _, _ in native_versions)
    wheel_version_str = ".".join(str(part) for part in wheel_version)
    native_version_str = ".".join(str(part) for part in native_version)
    print(
        "macOS minimum audit: "
        f"wheel tags {wheel_version_str} ({', '.join(wheel_sources)}); "
        f"max Mach-O minos {native_version_str}; Info.plist {declared}"
    )
    print(
        "Build metadata audit: "
        f"source_commit={build_info['source_commit']}; "
        f"Python={build_info['python_runtime']}; "
        f"platform={build_info['platform']}; "
        f"minimum_macos={build_info['minimum_macos']}; "
        f"source_tree_clean={build_info['source_tree_clean']}"
    )
    validate_minimums(declared, wheel_version, native_versions)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
