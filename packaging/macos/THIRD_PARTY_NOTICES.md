# Third-party notices

The app bundle contains the components below. Their full license texts are in
the adjacent `ThirdPartyLicenses` directory in the app's `Contents/Resources`.
The source copies are maintained in `packaging/macos/licenses/`.

| Component | Version | License text |
| --- | --- | --- |
| CadQuery OCP Python bindings | 7.8.1.1.post1 | `OCP/LICENSE` (Apache License 2.0) |
| Open CASCADE Technology (OCCT) | 7.8.1 | `OCCT/LICENSE_LGPL_21.txt` and `OCCT/OCCT_LGPL_EXCEPTION.txt` (LGPL 2.1 with OCCT exception) |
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
| NumPy | 2.5.5 | `NumPy/LICENSE.txt` and all nested files under `NumPy/numpy/` |
| PyInstaller bootloader | 6.22.3 | `PyInstaller/COPYING.txt` (GPL with the PyInstaller bootloader exception) |
| Three.js and OrbitControls | 0.170.0 | `Three.js/LICENSE` (MIT License) |

`vtk` and `matplotlib` are build-environment dependencies and are explicitly
excluded from the frozen app.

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
