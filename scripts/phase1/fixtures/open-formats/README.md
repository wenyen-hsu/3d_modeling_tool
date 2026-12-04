# Open-format acceptance fixtures

The generated fixtures were authored from the dimensions in
[generate.py](generate.py). Their geometry and files are dedicated to the public domain under
[CC0-1.0](https://creativecommons.org/publicdomain/zero/1.0/).
[SHA256SUMS](SHA256SUMS) pins the committed bytes; writers can embed timestamps
and UUIDs, so regeneration will not necessarily reproduce those hashes.

| File | Author tool and native format | Authored geometry |
| --- | --- | --- |
| `rhino-open.3dm` | rhino3dm 8.35.0 / openNURBS (MIT), 3DM v8 | One exact B-Rep, 10 mm cube at the origin |
| `rhino-cylinder.3dm` | Same | One exact B-Rep, radius 3 mm, height 8 mm, base center (4, −2, 5) mm |
| `rhino-extrusion.3dm` | Same | One capped extrusion, outer/inner radius 0.25/0.125 in, height 0.5 in |
| `rhino-mesh.3dm` | Same | One 10 mm cube mesh, 8 vertices and 12 outward triangles |
| `rhino-native-extrusion.3dm` | McNeel Rhinoceros 8 Commercial, build 2025-04-10 (embedded metadata), 3DM v8 | One axis-aligned capped rectangular extrusion in mm; 8 vertices, 12 edges, 6 faces and approximately 5431.118 mm³ |
| `sat-open.sat` | ezdxf 1.4.3 ACIS Builder (MIT), ASCII SAT 7.00 | One straight-edged polyhedral B-Rep, 10 mm cube at the origin |
| `fbx-open.fbx` | cmeel-assimp 6.0.5 CLI (BSD-3-Clause), ASCII FBX 7.5 | One identity mesh node, a 1 cm cube, 8 control points and 12 outward triangles |

The native Rhino fixture is the unmodified
[McNeel Rhino.Inside BatchOperation sample](https://github.com/mcneel/rhino-developer-samples/blob/8462fc3487f8b7a58595ef73f6a5c09f92717f60/rhino.inside/dotnet-netcore/BatchOperation/files/01.3dm),
declared as an input in the [sample project](https://github.com/mcneel/rhino-developer-samples/blob/8462fc3487f8b7a58595ef73f6a5c09f92717f60/rhino.inside/dotnet-netcore/BatchOperation/BatchOperation.csproj).
The [McNeel redistribution grant](LICENSE-McNeel.txt) applies to this sample,
not CC0. The generator does not regenerate these bytes. The gate computes
expected volume from the recorded profile and path dimensions, not imported volume.
The independent native test compares cadmpeg's measured bounds and eight
swept profile corners with the workbench import. It asserts cadmpeg's
`volume.shell-open` diagnostic for the standalone caps. It then triangulates
the CADIR cap boundary curves and linear spans of the lateral NURBS surface,
checks that each edge is shared by two oppositely oriented triangles, and
compares the signed divergence-theorem volume with the workbench import.

The FBX generator passes centimetre coordinates through temporary PLY to the
Assimp ASCII FBX writer without patching geometry or units.
The gate reads the same checked-in cube bytes with independent parsers:
[cadmpeg](https://github.com/cadmpeg/cadmpeg/releases/tag/v0.6.12) for the
Rhino B-Rep (native Rust decoder, independent of openNURBS),
[ufbx](https://github.com/ufbx/ufbx) for the FBX scene (independent of Assimp),
and [cq-acis](https://github.com/monozukuri-ai/cq-acis/tree/v0.4.2) for SAT
(independent of ezdxf; both paths use OCCT for solid measurement).

Source checks (Python 3.12, OCP fallback, no `usd-brep`):

Download the platform binary from the pinned cadmpeg release above and verify
its published SHA-256. Set the environment variable to the extracted executable:

```sh
export CAD_WORKBENCH_ASSIMP="$VIRTUAL_ENV/bin/assimp"
export CAD_WORKBENCH_CADMPEG="/absolute/path/to/cadmpeg"
python -m pip install -r requirements-dev.txt
python scripts/phase1/test_open_formats_gate.py
```

Use `CHROME_PATH` if Chrome is not on PATH. The gate fails on skips; it requires
the product readers (rhino3dm, ezdxf and Assimp) and all three independent readers.
The cadmpeg tests also fail without the reader when invoked directly with unittest.
The browser suite uses the real file chooser and locally vendored Three.js.
cadmpeg, ufbx, cq-acis and Playwright are test-only and do not change the packaged readers.
