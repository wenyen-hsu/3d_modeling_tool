# STEP import and export

The viewer provides STEP import at `POST /api/step/import` and download at
`GET /api/step/export?scope=active|all`. Uploads are raw STEP bytes with
`Content-Type: application/step`; `.step` and `.stp` are accepted by the UI.

Import is limited to 8 MiB, 100 closed valid solids, and 5 MiB total of
embedded native BRep data. STEP source units are explicitly converted to
millimetres. Each accepted solid is stored in the document history as a
self-contained `import_step` creator node; no STEP file path is required to
replay, save, reopen, or edit the imported part. The existing 16 MiB document
and 8 MiB undo/redo limits still apply. Unsupported loose surfaces, shells,
wires, edges, and other non-solid roots are rejected rather than discarded.

STEP import keeps geometry only. Placements are flattened into world
coordinates and each solid becomes an independent fixed-shape history node.
Source assembly structure and poses, product names, colors, metadata, and
parametric design history are not preserved. Opening STEP replaces the entire
current document, including its part bodies, construction planes/axes/points/UCS,
user/text/model parameters, configuration snapshots and their active selection,
components, assembly, and undo/redo state; it does
not change the last-saved backup. Failed Open STEP preserves these features and
parameters. Use explicit Save to update that backup. STEP export includes only
the active configuration's current solid geometry, not parameter definitions,
expressions, or inactive configurations.

Cosmetic thread overlays and callouts are document metadata: JSON preserves
them, STEP export omits them, and Open STEP clears them. Failed Open STEP
preserves them. Modeled threads export as their actual solid geometry.

Export writes millimetre STEP geometry from native OCCT solids only; unsupported
non-native shapes are rejected and never tessellated. `scope=active` (the
default) exports the active model body; `scope=all` exports all model bodies.
Neither scope includes assembly components or their poses.
