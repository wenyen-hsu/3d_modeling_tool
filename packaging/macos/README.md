# Native macOS package

This packaging target is Apple Silicon arm64 only. The pinned macOS wheel tags require at least macOS 14.0 (`numpy` 2.5.5 and `cmeel-octomap` 1.10.0), but the bundled Homebrew CPython 3.12.15 framework and its native libraries declare macOS 26.0 in `LC_BUILD_VERSION`. Therefore this build sets both the Swift deployment target and `LSMinimumSystemVersion` to macOS 26.0. `tests/check_macos_minimum.py` checks the installed wheel tags and every Mach-O binary against the app metadata. It keeps the existing `safe.py` backend and selects its OCCT/OCP fallback on macOS; it does not include or replace the usd-brep kernel. Pinocchio drives open-chain kinematics only; this package does not provide contact physics or FEA.

The native AppKit launcher starts the frozen Python backend on `127.0.0.1` using an OS-assigned port, waits for its readiness file, then opens the default browser. Reopening the Dock app opens the running session again. The Quit menu item stops the backend. The packaged request handler preserves the existing viewer API and serves the local Three.js 0.170.0 module and OrbitControls; those source files and the Three.js MIT license are in `vendor/three/`.

`THIRD_PARTY_NOTICES.md` and the complete retained license texts are included in the app at `Contents/Resources/THIRD_PARTY_NOTICES.md` and `Contents/Resources/ThirdPartyLicenses/`. This includes the OCP/OCCT, OpenUSD, Pinocchio, Python/OpenSSL, NumPy, cmeel native dependencies and PyInstaller notices.

## Build

Requirements: Apple Silicon Mac, Xcode command-line tools, and arm64 CPython 3.12. The script checks the build interpreter and `.venv` version/architecture, uses the ignored repository `.venv/`, installs `requirements-macos.txt`, runs packaging unit checks, freezes the backend with explicit OCP, OpenUSD, Pinocchio, cmeel library, project-source, Three.js and license-resource inclusion, then builds an ad-hoc-signed `.app` and drag-to-Applications DMG.

```text
./packaging/macos/build.sh
./packaging/macos/validate_bundle.sh
```

`validate_bundle.sh` copies the app outside the checkout, verifies the bundle signature and arm64 executable, checks the macOS deployment floor and included native/frontend/license resources, runs the frozen backend `--check` with a clean environment, then starts the copied backend for HTTP/API/assembly and SIGTERM/readiness-cleanup smoke checks. The backend process uses a clean environment and no host Python; the host Python 3.12 is only the smoke-test driver. It does not open the GUI.

The app is ad-hoc signed and **not notarized**. Gatekeeper may require an explicit user approval; this is not a Mac App Store or public distribution release. The bundle is intended to be self-contained and does not require host Python, a checkout, or a network connection for Three.js.
