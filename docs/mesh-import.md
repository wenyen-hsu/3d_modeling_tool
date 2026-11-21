# Mesh Insert

The shared **Insert Mesh** command accepts triangle meshes as separate mesh bodies. It is not a B-Rep conversion path, and imported meshes are not operands for solid modeling or assembly operations. The shared control is associated with tracker commands `CMD-SU-SURFACE-FORM-MESH-MESH-INSERT` and `CMD-AS-CMDP-AS-ASSEMBLIES-INSPECTION-EXCHANGE-INSERT-TOOLS-SUPPLIER-CONTENT-INSERT-MESH`.

## Supported input

- **STL:** ASCII and binary triangle files.
- **OBJ:** positions and polygon faces, including slash references and negative indices. Concave polygons use safe ear clipping; invalid, self-intersecting, or non-triangulable faces are rejected rather than fan-triangulated.
- **3MF:** core ZIP model meshes, build items, component references, source units, and composed affine instance transforms. External package targets, required extensions, unsupported resources, malformed triangle references, and cyclic/deep component graphs are rejected.

The importer never resolves filesystem paths or URLs from a source file. STL/OBJ require an explicit selected unit; 3MF may use the unit recorded in the model. The scale is explicit and bounded. Coordinates are stored in millimetres.

## Bounds and warnings

Uploads are limited to 8 MiB, 3MF archives to 256 entries and 32 MiB total decompressed data, XML parts to 16 MiB, and each resulting mesh to 100,000 vertices and 100,000 triangles. XML is limited to 400,000 elements and depth 64; component nesting is limited to 128. OBJ polygons are limited to 256 vertices each and an aggregate triangulation-work budget of 2,000,000 units. Coordinates are limited to ±1e9 mm, scale to (0, 1e6], and canonical mesh JSON to 12 MiB. Supported selected units are mm, cm, m, in, and ft; 3MF also supports its declared micron, millimeter, centimeter, inch, foot, or meter unit. The complete version-2 document is checked against its existing 16 MiB limit before an import is accepted. Imports that cannot retain an undo snapshot within the existing 8 MiB undo-history budget are rejected.

Open surfaces, nonmanifold edges, and usable degenerate triangles are represented as mesh geometry with explicit topology warnings. They are not assigned a fabricated solid volume or manifold state. A mesh whose triangles are all degenerate is rejected.

## Persistence and compatibility

`mesh_insert` history nodes embed validated indexed geometry and source/scale metadata in canonical millimetres. Replay, undo/redo, save/open, and recovery do not require the original file. Mesh bodies remain separate from B-Rep bodies and do not change solid selection, physical provenance, or assembly component structure. Existing version-2 document envelopes remain in use; a document that exceeds the saveable size limit is rejected atomically.

This scope covers mesh insertion only. It does not claim STEP support, repair, mesh-to-solid conversion, or other mesh operations.
