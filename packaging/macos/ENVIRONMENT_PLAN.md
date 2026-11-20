# macOS build environment

Use uv's managed CPython builds from Astral's relocatable `python-build-standalone` project. This keeps the runtime under the user's home directory and does not install into `/Library/Frameworks` or alter system Python. The verified Apple Silicon runtime is `cpython-3.12.16-macos-aarch64-none` (CPython 3.12.16, OpenSSL 3.5.9); it declares macOS 11.0 native deployment targets. The pinned wheels set the package floor at macOS 14.0.

Official references:

- uv installation: <https://docs.astral.sh/uv/getting-started/installation/>
- uv managed Python: <https://docs.astral.sh/uv/guides/install-python/>
- Astral relocatable runtimes: <https://github.com/astral-sh/python-build-standalone>

Install uv without modifying shell startup files, install the exact runtime, and build in a fresh seeded virtual environment:

```sh
mkdir -p "$HOME/.local/bin"
curl -LsSf https://astral.sh/uv/install.sh | env UV_UNMANAGED_INSTALL="$HOME/.local/bin" sh
export PATH="$HOME/.local/bin:$PATH"

# Use the latest available 3.12 security patch instead when refreshing the pin:
# uv python install 3.12 --managed-python
uv python install 3.12.16 --managed-python
PYTHON="$(uv python find 3.12.16 --managed-python --no-project --resolve-links)"
"$PYTHON" -c 'import platform, ssl, sys; print(sys.version); print(platform.machine()); print(ssl.OPENSSL_VERSION)'

VENV="$HOME/.local/share/uv/3d-modeling-tool-cpython-3.12.16-seeded"
uv venv --seed --python "$PYTHON" "$VENV"
export PYTHON VENV
./packaging/macos/build.sh
./packaging/macos/validate_bundle.sh
```

To select the latest patch automatically, use `uv python install 3.12 --managed-python`, then resolve it with `uv python find 3.12 --managed-python --no-project --resolve-links` and set a new versioned `VENV` path. Record the exact interpreter version from the command above; `BUILD_INFO.json` records it in the app. The build script only finds an already-installed managed interpreter (`UV_PYTHON_DOWNLOADS=never`) and never downloads a runtime. `PYTHON` and `VENV` can be overridden for other preinstalled arm64 CPython 3.12 environments.
