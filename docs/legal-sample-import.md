# Legal sample import — source evidence, not installed-Mac acceptance

Scope: the 27 **Real format source files** and two **Supplier/fastener catalog content**
rows in the [blocked-groups snapshot](https://app.devin.ai/attachments/5b3dfeea-1c13-4bae-97d6-c983a24b141b/next-blocked-groups.json).
The unrelated STEP, export, Insert DXF/SVG, and fastener stack rows are not included.
The frozen base is `b991c2d38ee0ddec67de739d1037a8c6e622dad3`.

## Fixtures and evidence

All files listed below are original, generated from simple geometry (not vendor downloads).
The fixture artifacts, including the two explicitly labelled mocks, are dedicated to the
public domain under [CC0-1.0](https://creativecommons.org/publicdomain/zero/1.0/).
Their source is [the generator](../scripts/phase1/fixtures/legal-import/generate.py)
and the [committed bytes](../scripts/phase1/fixtures/legal-import/), not a third-party
catalogue. Some exporters embed time/UUID metadata, so re-generation is not a way to
recover the hashed bytes. Hashes are SHA-256 of the checked-in bytes.

| Canonical row ID | Fixture, format and authoring version | SHA-256 | Scope / check |
|---|---|---|---|
| CMD-F7-FORMAT-OPEN-IGES | `iges-open.igs`, IGES 5.3 B-Rep, OCCT 7.9.3 / OCP 7.9.3.1.1 | `c5878ca6ecdb6764fd994b698d03802725f17d2d99e75f8335774ff44cf39e51` | Native OCCT transfer of one solid; test `test_iges`; `iges-{valid,invalid}.png`. Separate record-level check, not an independent full CAD reader. |
| CMD-F7-FORMAT-OPEN-OBJ | `obj-open.obj`, Wavefront OBJ (unversioned ASCII subset), original generator v1 | `82777bc3b5e0d1a6c2a8134e7486bf0e48d1312f4d3dec80609c5d176a60392b` | One closed triangle mesh, mm by convention, sewn to OCCT solid; `test_obj`; `obj-{valid,invalid}.png`; independent trimesh 4.10.1. |
| CMD-F7-FORMAT-OPEN-STL | `stl-open.stl`, unversioned binary STL, original generator v1 | `fa23de20cd400b43da77099a900074409159f55b409e415665a14a7f1223af49` | One closed mesh, mm by convention, OCCT RWStl and sewing; `test_stl`; `stl-{valid,invalid}.png`; independent trimesh 4.10.1. |
| CMD-F7-FORMAT-OPEN-DXF | `two-entities-dxf-open.dxf`, AutoCAD R2000 / AC1015 ASCII, ezdxf 1.4.3 | `dc6415dfac245363dbcd4f382578850adb2bc689d16a5d80203d337b9c1daffc` | LINE+CIRCLE in an existing editable XY sketch with original layer labels retained as metadata; no 3D solid implied. `test_dxf`; `dxf-{valid,invalid}.png`; independent ezdxf 1.4.3. |
| CMD-F7-FORMAT-OPEN-RHINO | `rhino-open.3dm`, 3DM v8, rhino3dm 8.17.0 | `d3f90f9b9a9f7635b9ee208b33f6e9f2db0a6ec28ca992f5cc6ce4c01b044f6c` | Optional openNURBS reader, single mm B-Rep with planar straight-edged faces, rebuilt and checked in OCCT. `test_rhino`; `rhino-{valid,invalid}.png`. Independent different-parser measurement not qualified. |
| CMD-F7-FORMAT-OPEN-SAT | `sat-open.sat`, ACIS SAT 7.00, ezdxf 1.4.3 ACIS Builder | `eb294e79fa8238108c9e2d620403232cd79f97046c4e75f75d6f1466bcaa9708` | Optional open reader, one mm planar polygonal shell only, rebuilt and checked in OCCT. `test_sat`; `sat-{valid,invalid}.png`. Independent different-parser measurement not qualified. |
| CMD-F7-FORMAT-OPEN-FBX | `fbx-open.fbx`, FBX 7.5 ASCII, Assimp 6.0 (cmeel-assimp 6.0.5), generator normalizes control points and units | `db59d0acc55ee782b67efd2228aa052c5bd592c0c0a27b17da15b21c4432c18a` | Optional Assimp reader, one untransformed closed triangle mesh sewn to OCCT solid. `test_fbx`; `fbx-{valid,invalid}.png`. Separate record-level check, not an independent full FBX reader. |
| CMD-AS-CMDP-AS-ASSEMBLIES-INSPECTION-EXCHANGE-INSERT-TOOLS-SUPPLIER-CONTENT-INSERT-FASTENER | `mock-M6x20-fastener.igs`, IGES 5.3 B-Rep, OCCT 7.9.3 / OCP 7.9.3.1.1 | `cf6107939773bd84da43ec53d240da802c9390134d3267f96566a7bca3281156` | Sample only: 6 mm × 20 mm smooth shank on +Z with a simplified head; not ISO compliance or a vendor SKU. No host-hole reference placement command or stale-hole rejection yet. |
| CMD-AS-CMDP-AS-ASSEMBLIES-INSPECTION-EXCHANGE-INSERT-TOOLS-SUPPLIER-CONTENT-MANUFACTURER-SUPPLIER-COMPONENTS | `mock-SUP-PLATE-001.igs`, IGES 5.3 B-Rep, OCCT 7.9.3 / OCP 7.9.3.1.1 | `86c0aa360b74041151f224b9ea41773b5eb00799f2a221526a3597e3f4531eb0` | Sample only: local plate mock, not an actual supplier ID. No licensed redistributable SKU/revision established from McMaster-Carr/TraceParts or a manufacturer; no catalog-to-assembly import, provenance verification, or bad-revision case. |

The format tests check fixture hash, HTTP success, unit/geometry invariants, native
save/reopen, and rejection with an unchanged session and last saved bytes. The browser
script exercises the real Open file picker for each listed format, including malformed
bytes under the original extension. For exact tested Git SHA, browser version, invalid
input hashes, native save hashes and screenshot receipts, see the companion shared
ledger evidence. None of the rows below or sample-only mocks has valid/invalid UI evidence.

The six solid-format tests also assert each body's public `native_exact` flag before
and after HTTP JSON save/reopen: IGES, planar SAT and the validated planar Rhino B-Rep
are true; sewn OBJ, STL and FBX triangles remain false.

Supplemental rejection fixture `rhino-mesh-reject.3dm` is a genuine 3DM v8 file written
with rhino3dm 8.17.0 containing one valid, closed Mesh (8 vertices, 6 quad faces, mm),
not a B-Rep. It is also CC0-1.0. SHA-256:
`9420d9bfe730da9e27914d899f33abcf2fbacbeea0ce0f80c7838a2eb347e270`.
Its [generator](../scripts/phase1/fixtures/legal-import/generate-rhino-mesh.py) and
committed bytes are separate from the accepted Rhino B-Rep fixture. The HTTP test
`test_rhino_mesh_fixture_http_rejection_preserves_document_history_backup_and_selection`
requires 400 and unchanged document, history, backup and nonempty face selection.
The browser runner exercises the same file through Open, requires visible rejection
with unchanged document/backup, and captures `rhino-mesh-invalid.png`.

## Exact row blockers

Tool names below identify a way to author/read the required representation; they
do not confer permission to redistribute sample content or guarantee a particular
tool/license will translate the file. An open parser for only a preview, container,
or triangulation does not by itself qualify the planned representation.

| Canonical row ID | Missing file or implementation prerequisite |
|---|---|
| CMD-F7-FORMAT-OPEN-123D | `.123dx`; no licensed versioned cube fixture. Autodesk 123D Design is discontinued; archive extraction is not a native geometry/history decoder. Needs a lawful legacy author/translator and a geometry reader. |
| CMD-F7-FORMAT-OPEN-ALIAS | `.wire`; no licensed versioned cube fixture or native Alias wire reader in OCCT. Needs Autodesk Alias or a licensed Alias Wire translator. |
| CMD-F7-FORMAT-OPEN-AUTOCAD-DWG | Native DWG with the planned two mm entities/layers not provisioned. GNU LibreDWG provides open DWG/DXF conversion; this host could not build 0.13.4 (`configure: error: pkg-config not found`), and no converter is wired into Open. Not inherently dependent on proprietary software. |
| CMD-F7-FORMAT-OPEN-CATIA-V5 | `.CATPart`; no redistributable cube with writer release and native revision established. Needs CATIA V5 or a licensed native CATIA translator for the planned B-Rep. STEP exported from it does not cover this row. |
| CMD-F7-FORMAT-OPEN-FUSION-DESIGN-F3D | `.f3d`; no redistributable native Fusion archive or independent geometry reader. Needs licensed Fusion export/translation; unpacking or opening a STEP substitute is not native open. |
| CMD-F7-FORMAT-OPEN-FUSION-TEMPLATE-F3Z | `.f3z`; no licensed two-occurrence archive with all referenced native designs. Needs Fusion and resolution of archived links, placements, and the underlying F3D documents. |
| CMD-F7-FORMAT-OPEN-INVENTOR-IAM | `.iam` plus authoring-version-matched referenced `.ipt` parts for the planned 2-box assembly. Needs Inventor or a licensed native assembly translator able to resolve occurrences. |
| CMD-F7-FORMAT-OPEN-JT | No licensed versioned `.jt` cube with exact geometry. Open tessellation readers do not establish the native B-Rep payload; needs NX/JT authoring and a qualified JT B-Rep translator (Siemens or OCCT commercial JT, for example). |
| CMD-F7-FORMAT-OPEN-PARASOLID | `.x_t`; no redistributable versioned Parasolid cube. A text stream is not a defined OCCT input. Needs Parasolid or a licensed native XT translator; SAT/STEP will not substitute. |
| CMD-F7-FORMAT-OPEN-PROENGINEER-CREO | Creo `.prt`; no licensed Creo-authored cube or native reader. Needs Creo or licensed translator; do not route by `.prt` alone because NX uses the same suffix. |
| CMD-F7-FORMAT-OPEN-PROENGINEER-GRANITE | `.g`; no licensed Granite version/fixture. Needs PTC Granite interoperability tooling or licensed translator; distinct from Creo neutral and native part files. |
| CMD-F7-FORMAT-OPEN-PROENGINEER-NEUTRAL | `.neu`; no exact Creo Neutral cube or qualified reader. Needs Creo Neutral exporter/reader or a licensed compatible translator; unrelated `.neu` FE mesh formats are not substitutes. |
| CMD-F7-FORMAT-OPEN-SIEMENS-NX | NX `.prt`; no native licensed cube with NX version. Needs NX or a licensed NX translator, not the identically suffixed Creo reader or an XT export. |
| CMD-F7-FORMAT-OPEN-SKETCHUP | `.skp`; no redistributable versioned planned cube or integrated independent reader for native instances/transforms. Trimble SketchUp/SDK or a qualified independent SKP decoder needed; DAE/OBJ exports and thumbnails do not qualify. |
| CMD-F7-FORMAT-OPEN-SMT | Text `.smt`; no redistributable ShapeManager versioned cube or verified ShapeManager reader. Similarity to ACIS SAT does not establish compatibility. Needs a lawful Autodesk ShapeManager author/translator. |
| CMD-F7-FORMAT-OPEN-SMT-BINARY | Binary `.smb`; no lawful native sample or ShapeManager binary reader. SAT, SAB and SMT checks say nothing about SMB; needs licensed Autodesk tooling. |
| CMD-F7-FORMAT-OPEN-SOLID-EDGE | Native `.par`; no redistributable versioned Solid Edge cube. Needs Solid Edge or a licensed native `.par` translator; an extracted/converted XT does not validate the part container. |
| CMD-F7-FORMAT-OPEN-SOLIDWORKS | `.sldprt`; no licensed versioned SolidWorks cube. Needs SolidWorks or a licensed part translator; preview meshes and STEP are not native import. |
| CMD-F7-FORMAT-OPEN-TSM | `.tsm`; no lawful versioned sample or qualified reader for its T-spline data. Needs a compatible licensed Autodesk/T-Splines author/translator plus validation of the resulting geometry. |
| CMD-F7-FORMAT-OPEN-TSS | `.tss`; no licensed versioned Fusion/Form-compatible T-spline scene with the planned 4×4 cage, and no editable T-spline cage/evaluation backend on this base. Needs lawful compatible authoring/reader and the Form foundation; an evaluated mesh alone cannot qualify. |

## Reproduce

Use the source viewer with its native OCP fallback (do not install `usd-brep` for this
check). Base acceptance environment: Python 3.12, pin 4.1.0, usd-core 26.8,
cadquery-ocp-novtk 7.9.3.1.1. For these additional source-only rows install
ezdxf 1.4.3, rhino3dm 8.17.0, trimesh 4.10.1, and Playwright 1.56.0.
Set `CAD_WORKBENCH_ASSIMP` to an absolute path to the Assimp CLI (the venv
Assimp wrapper provided by cmeel-assimp works). These optional readers are not
claimed to be bundled in a macOS distribution. The viewer imports up to 2 MiB
per file; OBJ and STL lack a reliable format unit declaration, so their numerical
coordinates are interpreted as mm. The shell/planarity restrictions above are
intentional, not broad format compatibility or feature-history retention.

```sh
export CAD_WORKBENCH_ASSIMP="$VIRTUAL_ENV/bin/assimp"
CHECK_INDEPENDENT_READERS=1 python -m unittest discover -s scripts/phase1 -p test_exchange_open.py -v
python scripts/phase1/exchange-open-browser.py "$HOME/exchange-open-evidence"
```
