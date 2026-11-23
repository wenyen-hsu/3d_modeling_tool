# Open-format acceptance fixtures

These files were authored from the dimensions in [generate.py](generate.py), not
downloaded or converted from another CAD vendor's sample. The geometry and
fixture files are dedicated to the public domain under
[CC0-1.0](https://creativecommons.org/publicdomain/zero/1.0/).
[SHA256SUMS](SHA256SUMS) pins the committed bytes; writers can embed timestamps
and UUIDs, so regeneration will not necessarily reproduce those hashes.

| File | Author tool and native format | Authored geometry |
| --- | --- | --- |
| `rhino-open.3dm` | rhino3dm 8.35.0 / openNURBS (MIT), 3DM v8 | One exact B-Rep, 10 mm cube at the origin |
| `rhino-cylinder.3dm` | Same | One exact B-Rep, radius 3 mm, height 8 mm, base center (4, −2, 5) mm |
| `rhino-extrusion.3dm` | Same | One capped extrusion, outer/inner radius 0.25/0.125 in, height 0.5 in |
| `rhino-mesh.3dm` | Same | One 10 mm cube mesh, 8 vertices and 12 outward triangles |
| `sat-open.sat` | ezdxf 1.4.3 ACIS Builder (MIT), ASCII SAT 7.00 | One straight-edged polyhedral B-Rep, 10 mm cube at the origin |
| `fbx-open.fbx` | cmeel-assimp 6.0.5 CLI (BSD-3-Clause), ASCII FBX 7.5 | One identity mesh node, a 1 cm cube, 8 control points and 12 outward triangles |

The FBX generator writes the centimetre coordinates to a temporary PLY and
uses the Assimp ASCII FBX writer. It does not patch the exported geometry
or units. `test_open_fbx_independent_scene` measures the same committed
bytes with ufbx 0.0.5, independent of Assimp. Rhino/SAT measurements compare
OCCT against the authored dimensions; they are not second-reader evidence.

Source checks (Python 3.12, OCP fallback, no `usd-brep`):

```sh
export CAD_WORKBENCH_ASSIMP="$VIRTUAL_ENV/bin/assimp"
export PYTHONPATH=scripts/phase1
python -m pip install ufbx==0.0.5 playwright==1.52.0
python -m unittest test_open_formats test_open_formats_browser -v
```

Use `CHROME_PATH` if Chrome is not on PATH. The browser suite uses the real
file chooser and locally vendored Three.js. ufbx and Playwright are test-only;
the packaged import readers remain rhino3dm, ezdxf and Assimp.
