# Native macOS package

This packaging target is Apple Silicon arm64 only with a macOS 14.0 minimum. Candidate builds install **only** `requirements-macos.txt`: native `cadquery-ocp-novtk==7.9.3.1.1` matches the Linux gates, without usd-brep or VTK. NumPy 2.5.5 is pinned by URL/SHA-256 to the audited macosx_11_0_arm64 OpenBLAS wheel, not the Accelerate variant. The app retains its declared 14.0 floor even when individual wheels support older systems. `tests/check_macos_minimum.py` audits wheel tags and every bundled Mach-O (including reader/native CLI dependencies), failing if any minimum exceeds `LSMinimumSystemVersion`; a lower dependency minimum does not lower the app floor. Pinocchio drives open-chain kinematics only; this package does not provide contact physics or FEA.

The native AppKit launcher starts the frozen Python backend on `127.0.0.1` using an OS-assigned port, waits for its readiness file, then opens the default browser. Reopening the Dock app opens the running session again. The Quit menu item stops the backend. The packaged request handler preserves the existing viewer API and serves the local Three.js 0.170.0 module and OrbitControls; those source files and the Three.js MIT license are in `vendor/three/`.

`THIRD_PARTY_NOTICES.md`, `THIRD_PARTY_MANIFEST.json` and the complete retained license texts are included in `Contents/Resources/`. The manifest records pinned reader/runtime versions, licenses, redistribution status and conditions. This includes OCP/OCCT, OpenUSD, Pinocchio, Python/OpenSSL, NumPy/OpenBLAS and the GCC Runtime Library Exception, cmeel/Assimp, exchange readers and PyInstaller notices.

## Local MCP stdio (companion bridge)

The macOS package pins `mcp==1.30.0` and collects the SDK server modules, runtime dependencies, distribution metadata, and native extensions. Once the companion `scripts/mcp/server.py` bridge is included in the build, configure an MCP client with this command:

```json
{
  "mcpServers": {
    "3d-modeling-tool": {
      "command": "/Applications/3D Modeling Tool.app/Contents/Resources/Backend/ModelingBackend",
      "args": ["--mcp"]
    }
  }
}
```

Start the app before connecting. The backend writes `~/Library/Application Support/3D Modeling Tool/connection.json` after binding its loopback server; the MCP wrapper reads the live port and PID from that private state and does not launch the app. If the app is stopped or the state is missing or stale, the wrapper exits nonzero with an error on stderr. An explicit `--port N` bypasses connection-file discovery. After restarting the app, reconnect the MCP client so it uses the new session port. The wrapper reserves stdout for the MCP stdio protocol.

The packaged request handler rewrites only the page import map and serves `/vendor/`; other requests continue through the viewer's normal handler. Companion `/guide.js` and `/assistant.js` assets should be exposed by those normal viewer routes rather than duplicated in packaging code. The bridge source is not yet on this packaging branch, so frozen MCP validation is deferred until it is integrated.

After a build contains the bridge, use the stdio smoke harness with the app already running:

```sh
VENV="$HOME/.local/share/uv/3d-modeling-tool-cpython-3.12.16-seeded" \
  ./packaging/macos/tests/smoke_mcp.sh \
  "/path/to/ModelingBackend" "READ_ONLY_TOOL_NAME" '{}'
```

Pass the companion bridge's read-only tool name and a JSON-object argument string. The harness waits for the app's connection state and HTTP listener, initializes the stdio session, lists tools, requires the selected tool to advertise `readOnlyHint`, and calls it. Its diagnostics go to stderr; the frozen executable's stdout is consumed exclusively as MCP protocol data. It does not start the app.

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

`Contents/Resources/BUILD_INFO.json` records the full source commit, source-tree cleanliness, Python/runtime versions, native OCP version, `usd_brep_available: false`, NumPy BLAS identity, platform/minimum macOS and the full licensed-package manifest. The packaged manifest also records these build/source/backend fields. `--runtime-info` rejects missing/wrong/unimportable pinned packages, uncleared/missing licenses, usd-brep presence or a non-OCCT backend. The Assimp executable and its native dependencies/resources are bundled under `cmeel.prefix`; the frozen backend explicitly selects this CLI rather than a host executable.

`PROJECT_MODULES.json` lists every production phase/common/MCP module, including selection filters, spatial sketches and phase7 exchange/insert. The spec bundles the complete scripts tree as source data, preserving `__file__`-relative phase loaders. Freeze/startup checks report every missing catalog entry. A Linux `python -I` subprocess test boots the same loader with a clean sys.path, then imports viewer/history and the full module catalog; a coverage test catches newly added modules absent from the catalog.

The build writes a SHA-256 sidecar next to the DMG. `validate_bundle.sh` checks it, copies the app outside the checkout, verifies signature/arm64/native minimums/resources and runs frozen `--check` and `--check-exchange --report-file ...` with a clean environment. The latter imports committed DXF, IGES, OBJ, STL, Rhino, SAT and FBX fixtures, checks exact versus faceted provenance after JSON replay, rejects the real Rhino mesh fixture, exports 3MF and inserts a stdlib-generated PNG canvas. The report file keeps native OCCT reader diagnostics separate from JSON. It compares actual runtime metadata/module coverage to BUILD_INFO. No host Python/readers/Assimp are available to that backend; host Python is only the smoke-test driver. Subsequent HTTP/API/assembly, SIGTERM/readiness and MCP protocol smoke checks remain separate from GUI acceptance.

The app is ad-hoc signed and **not notarized**. Gatekeeper may require an explicit user approval; this is not a Mac App Store or public distribution release. The bundle is intended to be self-contained and does not require host Python, a checkout, or a network connection for Three.js.
