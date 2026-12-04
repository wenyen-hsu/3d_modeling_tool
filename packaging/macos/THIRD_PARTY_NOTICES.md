# Third-party notices

The app bundle contains the components below. Their full license texts are in
the adjacent `ThirdPartyLicenses` directory in the app's `Contents/Resources`.
The source copies are maintained in `packaging/macos/licenses/`.

| Component | Version | License text |
| --- | --- | --- |
| CadQuery OCP Python bindings (no VTK) | 7.9.3.1.1 | `OCP/LICENSE` (Apache License 2.0) |
| Open CASCADE Technology (OCCT) | 7.9.3 | `OCCT/LICENSE_LGPL_21.txt` and `OCCT/OCCT_LGPL_EXCEPTION.txt` (LGPL 2.1 with OCCT exception) |
| OpenUSD (`usd-core`) | 26.8 | `OpenUSD/LICENSE.txt` (Tomorrow Open Source Technology License 1.0) |
| Pinocchio (`pin`, `libpinocchio`) | 4.1.0 | `Pinocchio/LICENSE` (license text distributed with the wheels) |
| Coal (`coal`, `libcoal`) | 3.0.3 | `Coal/LICENSE` |
| eigenpy | 3.13.0 | `Eigenpy/LICENSE` |
| cmeel | 0.62.0 | `cmeel/LICENSE` |
| cmeel-assimp | 6.0.5 | `cmeel/Assimp/LICENSE` |
| cmeel-boost | 1.90.0 | `cmeel/Boost/LICENSE_1_0.txt` |
| cmeel-console-bridge | 1.0.2.3 | `cmeel/ConsoleBridge/LICENSE` |
| cmeel-octomap | 1.10.0 | `cmeel/Octomap/` (OctoMap, dynamicEDT3D, octovis and icon notices) |
| cmeel-qhull | 8.0.2.1 | `cmeel/Qhull/COPYING.txt` |
| cmeel-tinyxml2 | 11.0.0 | `cmeel/TinyXML2/LICENSE.txt` |
| cmeel-urdfdom | 6.0.0 | `cmeel/Urdfdom/LICENSE` |
| cmeel-zlib | 1.3.2 | `cmeel/Zlib/LICENSE` |
| CPython | 3.12.16 | `Python/LICENSE` (Python Software Foundation License 2.0) |
| OpenSSL | 3.5.9 | `OpenSSL/LICENSE.txt` (Apache License 2.0; linked by the bundled Python runtime) |
| NumPy, audited macosx_11_0_arm64 OpenBLAS wheel | 2.5.5 | `NumPy/LICENSE.txt` and all nested files under `NumPy/numpy/`; BSD/MIT/0BSD/Zlib/CC0 and bundled OpenBLAS/GCC runtime notices |
| SciPy | 1.16.3 | `SciPy/LICENSE.txt` (BSD 3-Clause and bundled-library notices) |
| PyInstaller bootloader | 6.22.3 | `PyInstaller/COPYING.txt` (GPL with the PyInstaller bootloader exception) |
| altgraph | 0.17.5 | `PyInstaller/altgraph-0.17.5_LICENSE` (MIT) |
| macholib | 1.16.4 | `PyInstaller/macholib-1.16.4_LICENSE` (MIT) |
| packaging | 26.4 | `PyInstaller/packaging-26.4_LICENSE`, `PyInstaller/packaging-26.4_LICENSE.APACHE`, and `PyInstaller/packaging-26.4_LICENSE.BSD` (Apache 2.0 or BSD 2-Clause) |
| setuptools | 84.2.1 | `PyInstaller/setuptools-84.2.1_LICENSE` (MIT) |
| Three.js and OrbitControls | 0.170.0 | `Three.js/LICENSE` (MIT License) |

## Exchange readers and redistribution

`THIRD_PARTY_MANIFEST.json` is packaged next to this file and embedded in
`BUILD_INFO.json`. It records each pinned reader/runtime version, license,
redistribution allowance and notice obligations. All listed components permit
redistribution subject to the recorded conditions. Runtime metadata is checked
against those pins before building and by the copied-app verifier.

| Reader/runtime | Version | License and packaged text |
| --- | --- | --- |
| ezdxf | 1.4.3 | MIT; `Readers/ezdxf-LICENSE` |
| rhino3dm/openNURBS | 8.35.0 | MIT; `Readers/rhino3dm-LICENSE` |
| trimesh | 4.10.1 | MIT; `Readers/trimesh-LICENSE.md` |
| fonttools | 4.68.0 | MIT and external OFL-1.1 font notices; `Readers/fonttools-LICENSE*` |
| pyparsing | 3.3.3 | MIT; `Readers/pyparsing-LICENSE` |
| typing_extensions | 4.16.0 | PSF-2.0; `MCP/typing-extensions-4.16.0_LICENSE` |
| Assimp CLI/native library, cmeel-assimp | 6.0.5 | BSD-3-Clause; `cmeel/Assimp/LICENSE` |
| cmeel | 0.62.0 | BSD-2-Clause; `cmeel/LICENSE` |
| cmeel-zlib | 1.3.2 | Zlib; `cmeel/Zlib/LICENSE` |

Open uses rhino3dm for supported 3DM solids and meshes, ezdxf for straight-edged
polyhedral SAT, and Assimp for the supported ASCII FBX mesh scene subset. No JT
reader or independent test reader is bundled.

The NumPy wheel SHA-256 is
`b96e9ee49ccbdb5676359f852a4497f7a9c5df6c377d8877f5330d6fd3ff42e4`.

The CPython 3.12 rhino3dm wheel is locked to `macosx_14_0_universal2`
(including arm64), SHA-256
`b94beb50307693d28d958c02373d71610680bdc39e1a70f0c982df95597109db`.
Its MIT license text matches the packaged `Readers/rhino3dm-LICENSE` byte-for-byte.
The NumPy Mach-O payload uses `libscipy_openblas64_.dylib`, not Accelerate;
no separately loaded GCC runtime dylibs were found in its load commands.
The full wheel license at `NumPy/LICENSE.txt` includes the OpenBLAS BSD notices,
the GCC runtime notice (`GPL-3.0-or-later WITH GCC-exception-3.1`), complete GPLv3,
and GCC Runtime Library Exception 3.1 text. The exception permits the applicable
runtime redistribution; these notices are retained even without separately
loaded GCC dylibs.

Pillow, networkx and lxml are source-test fixture/independent-oracle dependencies,
not production #43 dependencies. The production 3MF writer uses stdlib XML/ZIP;
PNG/JPEG canvas validation uses bounded stdlib parsing. They are not required by
this candidate's Mac requirements.

## MCP SDK runtime dependencies

The macOS requirements pin `mcp==1.30.0`. The dependency versions below are the
arm64 CPython 3.12 resolution observed in the managed build environment; the
SDK's transitive requirements are not all individually version-pinned. Their
distribution license files are retained under `licenses/MCP/` and copied to
`Contents/Resources/ThirdPartyLicenses/MCP/`.

| Component | Resolved version | License text |
| --- | --- | --- |
| MCP Python SDK | 1.30.0 | `MCP/mcp-1.30.0_LICENSE` (MIT) |
| annotated-types | 0.8.0 | `MCP/annotated-types-0.8.0_LICENSE` (MIT) |
| AnyIO | 4.16.0 | `MCP/anyio-4.16.0_LICENSE` (MIT) |
| attrs | 26.1.0 | `MCP/attrs-26.1.0_LICENSE` (MIT) |
| certifi | 2026.10.23 | `MCP/certifi-2026.10.23_LICENSE` (MPL 2.0) |
| cffi | 2.1.1 | `MCP/cffi-2.1.1_LICENSE` (MIT-0) |
| click | 8.5.1 | `MCP/click-8.5.1_LICENSE.txt` (BSD 3-Clause) |
| cryptography | 50.0.2 | `MCP/cryptography-50.0.2_LICENSE`, `MCP/cryptography-50.0.2_LICENSE.APACHE`, and `MCP/cryptography-50.0.2_LICENSE.BSD` (Apache 2.0 or BSD 3-Clause) |
| h11 | 0.16.0 | `MCP/h11-0.16.0_LICENSE.txt` (MIT) |
| httpcore | 1.0.9 | `MCP/httpcore-1.0.9_LICENSE.md` (BSD 3-Clause) |
| httpx | 0.29.0 | `MCP/httpx-0.29.0_LICENSE.md` (BSD 3-Clause) |
| httpx-sse | 0.4.3 | `MCP/httpx-sse-0.4.3_LICENSE` (MIT) |
| idna | 3.20 | `MCP/idna-3.20_LICENSE.md` (BSD 3-Clause) |
| jsonschema | 4.26.0 | `MCP/jsonschema-4.26.0_COPYING` (MIT) |
| jsonschema-specifications | 2025.9.1 | `MCP/jsonschema-specifications-2025.9.1_COPYING` (MIT) |
| pycparser | 3.12 | `MCP/pycparser-3.12_LICENSE` (BSD 3-Clause) |
| pydantic | 2.14.4 | `MCP/pydantic-2.14.4_LICENSE` (MIT) |
| pydantic-core | 2.50.5 | `MCP/pydantic-core-2.50.5_LICENSE` (MIT) |
| pydantic-settings | 2.16.3 | `MCP/pydantic-settings-2.16.3_LICENSE` (MIT) |
| PyJWT | 2.15.1 | `MCP/pyjwt-2.15.1_LICENSE` (MIT) |
| python-dotenv | 1.2.4 | `MCP/python-dotenv-1.2.4_LICENSE` (BSD 3-Clause) |
| python-multipart | 0.0.34 | `MCP/python-multipart-0.0.34_LICENSE.txt` (Apache 2.0) |
| referencing | 0.37.0 | `MCP/referencing-0.37.0_COPYING` (MIT) |
| rpds-py | 2026.9.1 | `MCP/rpds-py-2026.9.1_LICENSE` (MIT) |
| sse-starlette | 3.7.0 | `MCP/sse-starlette-3.7.0_LICENSE` (BSD 3-Clause) |
| Starlette | 1.10.0 | `MCP/starlette-1.10.0_LICENSE.md` (BSD 3-Clause) |
| typing-extensions | 4.16.0 | `MCP/typing-extensions-4.16.0_LICENSE` (PSF 2.0) |
| typing-inspection | 0.4.5 | `MCP/typing-inspection-0.4.5_LICENSE` (MIT) |
| Uvicorn | 0.55.0 | `MCP/uvicorn-0.55.0_LICENSE.md` (BSD 3-Clause) |

`vtk` and `matplotlib` are explicitly excluded from the frozen app. The pinned
OCP distribution does not require VTK.

## LibreDWG 0.14 (DWG exchange)

Copyright (C) Free Software Foundation, Inc. and LibreDWG contributors.
LibreDWG is licensed under GNU GPL version 3 or, at your option, any later version
(GPL-3.0-or-later), without warranty. The complete license is in
`ThirdPartyLicenses/LibreDWG/COPYING`; individual copyright notices are retained
in the accompanying source archive.

`dwgread`, `dwg2dxf` and `dxf2dwg` are separate executables invoked via subprocess using
ordinary DWG/DXF and JSON files. LibreDWG is not linked into the application. Its GPL
rights are not restricted by any application terms.

Corresponding Source accompanies every app in `Contents/Resources/third_party_source/`:
the unmodified official `libredwg-0.14.tar.xz` and `build-libredwg.sh` used to
configure, compile and install the static LibreDWG executables for arm64 macOS 14.
Run `bash build-libredwg.sh /absolute/work /absolute/install` on native macOS arm64
with Xcode command-line tools, make and pkg-config. No SWIG bindings or docs are
built. Source URL: `https://ftp.gnu.org/gnu/libredwg/libredwg-0.14.tar.xz`;
SHA256: `62ebb73b984f865960f20ed26619ea5f8789d5e3fd088fa40a2598384da81275`.

ODA File Converter is not bundled. Users may separately install it and explicitly
opt in to that backend, subject to ODA's own terms.

## Three.js source provenance

The vendored JavaScript and license are unmodified files from the official npm
release archive:

`https://registry.npmjs.org/three/-/three-0.170.0.tgz`

The npm registry reports SHA-1 `6087f97aab79e9e9312f9c89fcef6808642dfbb7`
and SHA-512 integrity
`FQK+LEpYc0fBD+J8g6oSEyyNzjp+Q7Ks1C568WWaoMRLW+TkNNWmenWeGgJjV105Gd+p/2ql1ZcjYvNiPZBhuQ==`.
The files were compared byte-for-byte against that archive:

| File | SHA-256 |
| --- | --- |
| `vendor/three/build/three.module.js` | `ce1fa418de16a19495a9f72495580e3015d7745c296d3ce0485897f902ddedfb` |
| `vendor/three/examples/jsm/controls/OrbitControls.js` | `80efaadea4f8a636a65fb0bd08bfef62f3d93a0bb94e2e7500f23176c5c07f4e` |
| `vendor/three/LICENSE` | `4c40a1ef62450b857c3b2aaf294936304cd552d965fbcd9d32d4c5bcf4ba4454` |
