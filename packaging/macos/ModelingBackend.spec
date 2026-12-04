from pathlib import Path
import json
import sys

from PyInstaller.utils.hooks import collect_all, copy_metadata


PACKAGE_DIR = Path(SPECPATH).resolve()
REPO_ROOT = PACKAGE_DIR.parents[1]
sys.path.insert(0, str(PACKAGE_DIR))
from bundle_data import project_script_datas  # noqa: E402
SITE_PACKAGES = Path(sys.prefix) / "lib" / "python3.12" / "site-packages"
CMEEL_PREFIX = SITE_PACKAGES / "cmeel.prefix"

datas = [
    *project_script_datas(REPO_ROOT),
    (str(PACKAGE_DIR / "vendor"), "vendor"),
    (str(PACKAGE_DIR / "THIRD_PARTY_MANIFEST.json"), "metadata"),
    (str(PACKAGE_DIR / "PROJECT_MODULES.json"), "metadata"),
]
binaries = []
hiddenimports = []

project_modules = json.loads((PACKAGE_DIR / "PROJECT_MODULES.json").read_text())
missing = [name for name in project_modules if not (REPO_ROOT / name).is_file()]
if missing:
    raise RuntimeError(f"missing project modules in source data: {', '.join(missing)}")

for package in ("OCP", "pxr", "pinocchio", "scipy", "numpy", "ezdxf", "rhino3dm", "trimesh", "fontTools"):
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

manifest = json.loads((PACKAGE_DIR / "THIRD_PARTY_MANIFEST.json").read_text())
for package in manifest["python_packages"]:
    datas += copy_metadata(package["distribution"])

hiddenimports += [
    "pyparsing",
    "typing_extensions",
    "_cffi_backend",
    "cryptography.hazmat.bindings._rust",
    "pydantic_core._pydantic_core",
    "rpds.rpds",
]

for library in (CMEEL_PREFIX / "lib").glob("*.dylib"):
    binaries.append((str(library), "cmeel.prefix/lib"))

assimp = CMEEL_PREFIX / "bin" / "assimp"
if not assimp.is_file():
    raise RuntimeError(f"required native Assimp CLI is missing: {assimp}")
binaries.append((str(assimp), "cmeel.prefix/bin"))

for name in ("dwgread", "dwg2dxf", "dxf2dwg"):
    executable = PACKAGE_DIR / "build" / "libredwg" / "bin" / name
    if not executable.is_file():
        raise RuntimeError(f"required native LibreDWG CLI is missing: {executable}")
    binaries.append((str(executable), "libredwg/bin"))

for relative in ("share/pinocchio", "share/coal", "share/urdfdom", "share/eigenpy", "share/assimp", "share/doc/assimp"):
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
analyzed_modules = {entry[0] for entry in a.pure}
for package in manifest["python_packages"]:
    if "wheel_license_files" in package and package["distribution"] not in analyzed_modules:
        raise RuntimeError(f"attributed distribution is absent from frozen modules: {package['distribution']}")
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
