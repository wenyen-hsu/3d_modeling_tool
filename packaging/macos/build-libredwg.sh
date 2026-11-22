#!/bin/bash
set -euo pipefail

WORK="$1"
PREFIX="$2"
export MACOSX_DEPLOYMENT_TARGET="14.0"
VERSION="0.14"
SHA256="62ebb73b984f865960f20ed26619ea5f8789d5e3fd088fa40a2598384da81275"

if [[ "$(uname -s)" != "Darwin" || "$(uname -m)" != "arm64" ]]; then
  echo 'LibreDWG packaging requires native macOS arm64.' >&2
  exit 1
fi
for tool in curl shasum tar make pkg-config xcrun; do
  command -v "$tool" >/dev/null || { echo "Missing LibreDWG build tool: $tool" >&2; exit 1; }
done
mkdir -p "$WORK" "$PREFIX"
ARCHIVE="$WORK/libredwg-$VERSION.tar.xz"
if [[ ! -f "$ARCHIVE" ]]; then
  curl --fail --location --retry 3 "https://ftp.gnu.org/gnu/libredwg/libredwg-$VERSION.tar.xz" -o "$ARCHIVE"
fi
echo "$SHA256  $ARCHIVE" | shasum -a 256 -c -
tar -xf "$ARCHIVE" -C "$WORK"
export CC="$(xcrun --find clang)"
export CFLAGS="-O2 -arch arm64 -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET -isysroot $(xcrun --sdk macosx --show-sdk-path)"
export LDFLAGS="-arch arm64 -mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET"
export PKG_CONFIG_LIBDIR="/usr/lib/pkgconfig"
export PKG_CONFIG_PATH=""
cd "$WORK/libredwg-$VERSION"
./configure --prefix="$PREFIX" --host=aarch64-apple-darwin \
  --disable-bindings --disable-docs --disable-shared --enable-static --without-mimalloc
make -j2
make install
for name in dwgread dwg2dxf dxf2dwg; do
  test -x "$PREFIX/bin/$name"
  if otool -L "$PREFIX/bin/$name" | tail -n +2 | awk '{print $1}' | \
      /usr/bin/grep -Ev '^(/usr/lib/|/System/Library/)' ; then
    echo "LibreDWG must not depend on non-system dynamic libraries: $name" >&2
    exit 1
  fi
done
