#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
BUILD_DIR="$SCRIPT_DIR/build"
DIST_DIR="$SCRIPT_DIR/dist"
APP_PATH="$DIST_DIR/3D Modeling Tool.app"
DMG_PATH="$DIST_DIR/3D Modeling Tool-arm64.dmg"
PYTHON="${PYTHON:-python3.12}"
VENV="${VENV:-$REPO_ROOT/.venv}"
MINIMUM_MACOS_VERSION="26.0"

if [[ "$(uname -m)" != "arm64" ]]; then
  echo "Build must run natively on Apple Silicon (arm64)." >&2
  exit 1
fi
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3.12 is required. Set PYTHON to a native arm64 Python 3.12 executable." >&2
  exit 1
fi
BUILD_PYTHON_INFO="$("$PYTHON" -c 'import platform, sys; print(f"{sys.version_info.major}.{sys.version_info.minor} {platform.machine()}")')"
if [[ "$BUILD_PYTHON_INFO" != "3.12 arm64" ]]; then
  echo "Python 3.12 arm64 is required; found $BUILD_PYTHON_INFO." >&2
  exit 1
fi
for tool in swiftc hdiutil codesign ditto; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "Required macOS tool not found: $tool" >&2
    exit 1
  fi
done

if [[ ! -x "$VENV/bin/python" ]]; then
  "$PYTHON" -m venv "$VENV"
fi
VENV_PYTHON_INFO="$("$VENV/bin/python" -c 'import platform, sys; print(f"{sys.version_info.major}.{sys.version_info.minor} {platform.machine()}")')"
if [[ "$VENV_PYTHON_INFO" != "3.12 arm64" ]]; then
  echo "The build virtual environment must use Python 3.12 arm64; found $VENV_PYTHON_INFO." >&2
  exit 1
fi
"$VENV/bin/python" -m pip install -r "$SCRIPT_DIR/requirements-macos.txt"
PYTHONPATH="$SCRIPT_DIR" "$VENV/bin/python" -m unittest discover -s "$SCRIPT_DIR/tests" -p 'test_*.py'

rm -rf "$BUILD_DIR" "$APP_PATH" "$DMG_PATH"
mkdir -p "$BUILD_DIR/pyinstaller-dist" "$BUILD_DIR/pyinstaller-work" "$BUILD_DIR/stage"
(
  cd "$REPO_ROOT"
  "$VENV/bin/python" -m PyInstaller \
    --noconfirm \
    --clean \
    --distpath "$BUILD_DIR/pyinstaller-dist" \
    --workpath "$BUILD_DIR/pyinstaller-work" \
    "$SCRIPT_DIR/ModelingBackend.spec"
)

APP_STAGE="$BUILD_DIR/stage/3D Modeling Tool.app"
mkdir -p "$APP_STAGE/Contents/MacOS" "$APP_STAGE/Contents/Resources"
cp "$SCRIPT_DIR/Info.plist" "$APP_STAGE/Contents/Info.plist"
ditto "$BUILD_DIR/pyinstaller-dist/ModelingBackend" "$APP_STAGE/Contents/Resources/Backend"
cp "$SCRIPT_DIR/THIRD_PARTY_NOTICES.md" "$APP_STAGE/Contents/Resources/THIRD_PARTY_NOTICES.md"
ditto "$SCRIPT_DIR/licenses" "$APP_STAGE/Contents/Resources/ThirdPartyLicenses"
swiftc \
  -parse-as-library \
  -O \
  -target "arm64-apple-macos$MINIMUM_MACOS_VERSION" \
  -sdk "$(xcrun --sdk macosx --show-sdk-path)" \
  -framework AppKit \
  -o "$APP_STAGE/Contents/MacOS/ModelingToolLauncher" \
  "$SCRIPT_DIR/ModelingToolLauncher.swift"
chmod 755 "$APP_STAGE/Contents/MacOS/ModelingToolLauncher"
plutil -lint "$APP_STAGE/Contents/Info.plist"

mkdir -p "$DIST_DIR"
ditto "$APP_STAGE" "$APP_PATH"
codesign --force --deep --sign - "$APP_PATH"
codesign --verify --deep --strict "$APP_PATH"

DMG_STAGE="$BUILD_DIR/dmg"
mkdir -p "$DMG_STAGE"
ditto "$APP_PATH" "$DMG_STAGE/3D Modeling Tool.app"
ln -s /Applications "$DMG_STAGE/Applications"
hdiutil create -volname "3D Modeling Tool" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_PATH"

printf 'Built app: %s\n' "$APP_PATH"
printf 'Built drag-to-Applications DMG: %s\n' "$DMG_PATH"
du -sh "$APP_PATH" "$DMG_PATH"
