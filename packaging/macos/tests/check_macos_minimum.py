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
    return tuple(int(part) for part in value.split("."))


def wheel_minimum() -> tuple[tuple[int, ...], list[str]]:
    highest: tuple[int, ...] = (0, 0)
    sources: list[str] = []
    for distribution in importlib.metadata.distributions():
        wheel = distribution.read_text("WHEEL") or ""
        for line in wheel.splitlines():
            match = re.search(r"macosx_(\d+)_(\d+)_", line)
            if not match:
                continue
            version = (int(match.group(1)), int(match.group(2)))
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
    if build_info.get("python_runtime") != platform.python_version():
        raise RuntimeError("BUILD_INFO.json Python version does not match the build runtime")
    if platform.machine() != "arm64":
        raise RuntimeError("minimum-version audit must run with arm64 Python")

    wheel_version, wheel_sources = wheel_minimum()
    native_versions: list[tuple[tuple[int, ...], str, Path]] = []
    for path in app.rglob("*"):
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
    expected = max(wheel_version, native_version)
    declared_version = version_tuple(declared)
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
    if declared_version != expected:
        raise RuntimeError(
            "LSMinimumSystemVersion must equal the maximum wheel/native minimum "
            f"({'.'.join(map(str, expected))}), not {declared}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
