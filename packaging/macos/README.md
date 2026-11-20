# Native macOS package

This packaging target is Apple Silicon arm64 only with a macOS 14.0 minimum. The pinned macOS wheel tags reach macOS 14.0 (`numpy` 2.5.5 and `cmeel-octomap` 1.10.0). The uv-managed CPython 3.12.16 runtime from Astral's relocatable `python-build-standalone` distribution has a maximum native deployment target of macOS 11.0, so the dependency wheels set the actual floor. `tests/check_macos_minimum.py` audits installed wheel tags and every bundled Mach-O binary against the app metadata. It keeps the existing `safe.py` backend and selects its OCCT/OCP fallback on macOS; it does not include or replace the usd-brep kernel. Pinocchio drives open-chain kinematics only; this package does not provide contact physics or FEA.

The native AppKit launcher starts the frozen Python backend on `127.0.0.1` using an OS-assigned port, waits for its readiness file, then opens the default browser. Reopening the Dock app opens the running session again. The Quit menu item stops the backend. The packaged request handler preserves the existing viewer API and serves the local Three.js 0.170.0 module and OrbitControls; those source files and the Three.js MIT license are in `vendor/three/`.

`THIRD_PARTY_NOTICES.md` and the complete retained license texts are included in the app at `Contents/Resources/THIRD_PARTY_NOTICES.md` and `Contents/Resources/ThirdPartyLicenses/`. This includes the OCP/OCCT, OpenUSD, Pinocchio, Python/OpenSSL, NumPy, cmeel native dependencies and PyInstaller notices.

## Build

Requirements: Apple Silicon Mac, Xcode command-line tools, and arm64 CPython 3.12. The validated runtime is CPython 3.12.16 from uv's managed Python distribution, sourced from Astral's [`python-build-standalone`](https://github.com/astral-sh/python-build-standalone) project. uv's [Python installation documentation](https://docs.astral.sh/uv/guides/install-python/) explains that it uses these relocatable distributions because Python.org does not publish distributable macOS binaries. Install uv with Astral's [documented installer](https://docs.astral.sh/uv/getting-started/installation/) and install the latest 3.12 patch separately; the build script never downloads a runtime. See [`ENVIRONMENT_PLAN.md`](ENVIRONMENT_PLAN.md) for exact setup commands and the tested version. Use `PYTHON` to select the managed interpreter and `VENV` for a fresh, seeded virtual environment based on it:

```sh
export PATH="$HOME/.local/bin:$PATH"
uv python install 3.12.16 --managed-python
PYTHON="$(uv python find 3.12.16 --managed-python --no-project --resolve-links)"
VENV="$HOME/.local/share/uv/3d-modeling-tool-cpython-3.12.16-seeded"
uv venv --seed --python "$PYTHON" "$VENV"
export PYTHON VENV
./packaging/macos/build.sh
./packaging/macos/validate_bundle.sh
```

The script requires an existing uv-managed interpreter if `PYTHON` is unset, with runtime downloads disabled during lookup. It checks that the virtual environment was created from the selected interpreter, installs `requirements-macos.txt`, runs packaging unit checks, freezes the backend with explicit OCP, OpenUSD, Pinocchio, cmeel library, project-source, Three.js and license-resource inclusion, then builds an ad-hoc-signed `.app` and drag-to-Applications DMG.

`Contents/Resources/BUILD_INFO.json` records the full source commit, source-tree cleanliness, Python runtime version, platform and minimum macOS version. The build also writes a SHA-256 sidecar next to the DMG. `validate_bundle.sh` verifies that checksum, copies the app outside the checkout, verifies the bundle signature and arm64 executable, checks the build metadata/macOS floor and included native/frontend/license resources, runs the frozen backend `--check` with a clean environment, then starts the copied backend for HTTP/API/assembly and SIGTERM/readiness-cleanup smoke checks. The backend process uses a clean environment and no host Python; the host Python 3.12 is only the smoke-test driver. It does not open the GUI.

The app is ad-hoc signed and **not notarized**. Gatekeeper may require an explicit user approval; this is not a Mac App Store or public distribution release. The bundle is intended to be self-contained and does not require host Python, a checkout, or a network connection for Three.js.
