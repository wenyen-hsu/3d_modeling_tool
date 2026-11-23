# Round 2 batch C: mesh and sheet metal

Recipes: `/home/ubuntu/work/round2/rows.json`. Existing assertions, tolerances,
and timeouts are unchanged. Mesh measurements reopen the actual product backup,
then independently integrate triangles and count coordinate-edge incidence;
they do not use the product's area, volume, or watertightness measurements.

## Exact tests

The four existing row tests in `scripts.phase1.test_f5_mesh_rows.MeshRowTests`
are extended, not replaced:

- `test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_mesh_bodies`:
  closed cube 12 triangles, area 24, volume 8; open patch 2 triangles, area 4;
  closed/open readback, unchanged geometry/normals and wrong-type form rejection.
- `test_cmd_cv_cmdp_cv_construction_and_selection_selection_filters_mesh_face_groups`:
  G_TOP exactly t0/t1, no merge, saved group membership, closed readback as above,
  specific `entity_not_found` for G99.
- `test_cmd_su_surface_form_mesh_mesh_insert`: six real STL/OBJ/3MF imports,
  explicit cm/scale 2, open/nonmanifold warnings; saved 2/3 triangles, area 400/600,
  non-watertight; exact syntax/index errors and atomic rejection.
- `test_cmd_su_cmdp_su_surface_form_mesh_mesh_preparation_create_face_group`:
  G_USER exactly t0/l0, complete disjoint partition, nonexistent t99 rejection;
  saved 12 triangles, area 600, volume 1000, watertight and consistently wound.

All these rejection helpers save through the product before and after, comparing
actual bytes, SHA-256, geometry/topology/parameters/hierarchy/selection signatures,
mesh geometry/normals, filtered selection, and every native body's B-Rep hash.

`scripts.phase1.test_f5_round2_mesh_rows.Round2MeshRowTests` adds:

- `test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_MESH_MODIFICATION_REDUCE_closed_cube_atomic`:
  saved fan reduced to 4 triangles/area 100; closed cube impossible target rejected
  specifically, preserving face-group identity; saved cube 12 triangles/area 600/
  volume 1000, closed and consistently wound.
- `test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_MESH_MODIFICATION_SEPARATE_provenance_readback`:
  two saved cubes, each 8 vertices/12 triangles/area 600/volume 1000; total 2000.
  Output IDs map to original mesh ID, component index and original triangle IDs;
  each output's actual world-coordinate triangles equal its source component.
  Mapping survives save/open/replay. Single-component rejection is atomic.
- `test_CMD_SU_CMDP_SU_SURFACE_FORM_MESH_MESH_MODIFICATION_TEXTURE_EXTRUDE_saved_bytes`:
  ragged and NaN grids rejected specifically with saved-byte/signature checks;
  10 mm box plus exact 1/2/3/4 height grid; saved native display mesh has 14
  triangles, volume 1250, area `600 + 100*sqrt(1.05)`, closed/consistent winding,
  and exact corner heights 11/12/13/14.

`scripts.phase6.test_round2_sheet_rows.Round2SheetRowTests` adds:

- `test_CMD_HI_CMDP_HI_SHEET_METAL_PARAMETERS_TIMELINE_FLANGE_EDGE_FLANGE_short_edge`:
  actual 1 mm edge, 20 mm requested flange, specific short-edge rejection;
  full product-save byte/SHA/signature atomicity. Valid 100x50 base, 90 degree/
  20 mm flange; OCCT B-Rep readback radii 2/3.5; flat thickness 1.5, width 100,
  length `70 + pi/2*(2 + .42*1.5)` and analytic native flat volume.
- `test_CMD_HI_CMDP_HI_SHEET_METAL_PARAMETERS_TIMELINE_FLAT_PATTERN_UPDATE_FLAT_PATTERN_missing_version`:
  contour 20/30, width 100, thickness 1.5, R=2, K=.42; edit 30 to 35 and update.
  Saved-document frozen-source OCCT B-Rep readback flat lengths `50+BA`/`55+BA`,
  thickness, width and volume. Stale old snapshot with deleted source revision
  explicitly rejected by pure command and history preparation, preserving model,
  native formed/flattened B-Reps.
- `test_CMD_HI_CMDP_HI_SHEET_METAL_PARAMETERS_TIMELINE_FLAT_PATTERN_UPDATE_FLAT_PATTERN_session_versionless_atomic`:
  save a valid stale document and backup, then delete only the active Session's
  flat snapshot source revision in memory. The normal Session update command
  rejects specifically, retaining the post-setup full document signature,
  live sheet state, payload, undo/redo, filtered selection, and OCCT-readback
  formed/flat B-Rep hashes and volumes. Native saved bytes/SHA, backup bytes/SHA,
  and a second product backup save remain unchanged. No persistence validation
  is relaxed; the versionless state is explicitly in-memory test setup.

## Existing raw-CDP UI recipes

`scripts/phase1/test_f2_f5_rows_browser.mjs` supplies real filter-checkbox clicks,
viewport picking, file chooser imports with units/scale typing, and face-group
commands. Exact TAP names start with `browser: <row_id>:`. Arbitrary T-Spline IDs,
G99 and t99 cannot be typed in the UI and remain Python coverage, as explicitly
reported by the browser tests. No new browser assertion or visual claim is added.

## Product fixes, whole round

Batch A/B: none. Batch C:

1. `scripts/phase2/history.py`: Separate results expose per-output source mesh,
   first-face-order component index and source triangle IDs, reproducibly on replay.
2. `scripts/phase6/sheet_metal.py`, `history_adapter.py`: missing/invalid flat source
   revision rejects explicitly before recomputing/replacing a flat snapshot.

No production module is added; packaging manifest unchanged.

## Uncovered clauses (not passing claims)

- Create Face Group `invalid_expected`: the phrase requiring disconnected members
  to reject contradicts its explicit valid disconnected t0/l0 recipe. Unknown-face
  rejection and saved-byte atomicity are covered; disconnected-membership rejection
  is not, since it would break the stated valid operation.
