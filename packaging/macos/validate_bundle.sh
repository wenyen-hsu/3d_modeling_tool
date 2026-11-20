#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
APP_PATH="${1:-$SCRIPT_DIR/dist/3D Modeling Tool.app}"
VENV="${VENV:-$REPO_ROOT/.venv}"
DMG_PATH="${DMG_PATH:-$SCRIPT_DIR/dist/3D Modeling Tool-arm64.dmg}"
if [[ ! -d "$APP_PATH" ]]; then
  echo "App bundle not found: $APP_PATH" >&2
  exit 1
fi

COPY_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/modeling-tool-install-check.XXXXXX")"
trap 'rm -rf "$COPY_ROOT"' EXIT
COPY_APP="$COPY_ROOT/3D Modeling Tool.app"
SOURCE_COMMIT="$(git -C "$REPO_ROOT" rev-parse HEAD)"
ditto "$APP_PATH" "$COPY_APP"

codesign --verify --deep --strict "$COPY_APP"
BACKEND_DIR="$COPY_APP/Contents/Resources/Backend"
BACKEND="$BACKEND_DIR/ModelingBackend"
if [[ ! -x "$BACKEND" ]]; then
  echo "Bundled backend is missing: $BACKEND" >&2
  exit 1
fi

ARCH_INFO="$(file -b "$BACKEND")"
echo "$ARCH_INFO"
if [[ "$ARCH_INFO" != *arm64* ]]; then
  echo "Bundled backend is not Apple Silicon arm64." >&2
  exit 1
fi

INTERNAL_DIR="$BACKEND_DIR/_internal"
if [[ ! -d "$INTERNAL_DIR" ]]; then
  INTERNAL_DIR="$BACKEND_DIR"
fi
for asset in \
  "$INTERNAL_DIR/vendor/three/build/three.module.js" \
  "$INTERNAL_DIR/vendor/three/examples/jsm/controls/OrbitControls.js" \
  "$INTERNAL_DIR/vendor/three/LICENSE" \
  "$INTERNAL_DIR/cmeel.prefix/lib/libpinocchio_default.dylib" \
  "$COPY_APP/Contents/Resources/THIRD_PARTY_NOTICES.md" \
  "$COPY_APP/Contents/Resources/BUILD_INFO.json" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/OCP/LICENSE" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/OCCT/LICENSE_LGPL_21.txt" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/OpenUSD/LICENSE.txt" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/OpenSSL/LICENSE.txt" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/Pinocchio/LICENSE" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/Python/LICENSE" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/NumPy/LICENSE.txt" \
  "$COPY_APP/Contents/Resources/ThirdPartyLicenses/MCP/mcp-1.30.0_LICENSE"; do
  if [[ ! -s "$asset" ]]; then
    echo "Required bundled resource is missing: $asset" >&2
    exit 1
  fi
done

"$VENV/bin/python" "$SCRIPT_DIR/tests/check_macos_minimum.py" "$COPY_APP" "$SOURCE_COMMIT"

if [[ ! -f "$DMG_PATH" || ! -f "$DMG_PATH.sha256" ]]; then
  echo "DMG or checksum sidecar is missing: $DMG_PATH" >&2
  exit 1
fi
(cd "$(dirname "$DMG_PATH")" && shasum -a 256 -c "$(basename "$DMG_PATH").sha256")

echo 'Running bundled --check with a clean environment (no host Python, no UI server).'
env -i HOME="$HOME" PATH=/usr/bin:/bin "$BACKEND" --check

echo 'Running copied-app HTTP/API/assembly server smoke with a clean environment.'
"$VENV/bin/python" "$SCRIPT_DIR/tests/smoke_server.py" "$BACKEND" "$COPY_ROOT"
if [[ -f "$REPO_ROOT/scripts/mcp/server.py" ]]; then
  echo 'Running copied-app frozen MCP protocol and benign assembly smoke.'
  "$VENV/bin/python" "$SCRIPT_DIR/tests/smoke_mcp_assembly.py" "$BACKEND"
else
  echo 'Skipping frozen MCP protocol smoke; companion bridge is not in this checkout.'
fi
echo 'Copied-app validation passed.'
