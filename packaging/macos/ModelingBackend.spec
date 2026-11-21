from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all, copy_metadata


PACKAGE_DIR = Path(SPECPATH).resolve()
REPO_ROOT = PACKAGE_DIR.parents[1]
SITE_PACKAGES = Path(sys.prefix) / "lib" / "python3.12" / "site-packages"
CMEEL_PREFIX = SITE_PACKAGES / "cmeel.prefix"

datas = [
    (str(REPO_ROOT / "scripts"), "project/scripts"),
    (str(PACKAGE_DIR / "vendor"), "vendor"),
]
binaries = []
hiddenimports = []

for package in ("OCP", "pxr", "pinocchio", "scipy"):
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

MCP_PACKAGES = (
    "mcp.server",
    "mcp.shared",
    "anyio",
    "certifi",
    "cffi",
    "cryptography",
    "httpx",
    "httpx_sse",
    "jsonschema",
    "jwt",
    "multipart",
    "pydantic",
    "pydantic_core",
    "pydantic_settings",
    "rpds",
    "sse_starlette",
    "starlette",
    "uvicorn",
)

for package in MCP_PACKAGES:
    package_datas, package_binaries, package_hiddenimports = collect_all(package)
    datas += package_datas
    binaries += package_binaries
    hiddenimports += package_hiddenimports

for package in ("mcp", "cryptography"):
    datas += copy_metadata(package, recursive=True)

hiddenimports += [
    "_cffi_backend",
    "cryptography.hazmat.bindings._rust",
    "pydantic_core._pydantic_core",
    "rpds.rpds",
]

for library in (CMEEL_PREFIX / "lib").glob("*.dylib"):
    binaries.append((str(library), "cmeel.prefix/lib"))

for relative in ("share/pinocchio", "share/coal", "share/urdfdom", "share/eigenpy"):
    resource = CMEEL_PREFIX / relative
    if resource.is_dir():
        datas.append((str(resource), f"cmeel.prefix/{relative}"))

a = Analysis(
    [str(PACKAGE_DIR / "backend.py")],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["vtk", "matplotlib", "tkinter"],
    noarchive=False,
    optimize=1,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ModelingBackend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch="arm64",
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ModelingBackend",
)
