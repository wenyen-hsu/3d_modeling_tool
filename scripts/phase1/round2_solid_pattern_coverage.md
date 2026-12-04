# Round 2 batch B: F2-031 through F2-035

Source: `~/work/round2/rows.json` and `rows.md`. This batch adds native
acceptance evidence on top of batch A; it does not change product behavior.
Every requested command and option already exists at the requested base.
No production module or packaging change is needed.

## Test IDs

Aliases expand to the following complete unittest IDs.

| Alias | Test ID |
| --- | --- |
| Align | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLID_MODIFY_ALIGN_orientation` |
| Pipe | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PIPE_AND_BOUNDARY_FILL_PIPE_annuli` |
| Rib | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_RIB_overlap` |
| Sweep | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_SWEEP_path_length` |
| Web | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_SOLIDS_FROM_SKETCHES_WEB_overlap` |
| Coil | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_COIL_HEIGHT_AND_PITCH_envelope` |
| ConstructionValid | `scripts.phase1.test_construction_pattern.ConstructionPatternTests.test_exact_plane_fixture_preserves_bodies_sketches_and_current_work_features` |
| ConstructionInvalid | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_CONSTRUCTION_GEOMETRY_PATTERN_nonfinite_spacing` |
| Mirror | `scripts.phase1.test_f2_pattern_rows.PatternRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_mirror` |
| Compute | `scripts.phase1.test_f2_pattern_rows.PatternRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_pattern_compute_optimized_identical_adjust` |
| Optimized | `scripts.phase1.test_f2_pattern_rows.PatternRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_COMPUTE_OPTIMIZED_IDENTICAL_ADJUST_fixed_tool` |
| Path | `scripts.phase1.test_f2_round2_solid_rows.Round2SolidRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_PATTERN_AND_MIRROR_PATTERN_ON_PATH_stations` |
| Rectangular | `scripts.phase1.test_f2_pattern_rows.PatternRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_pattern_and_mirror_rectangular_pattern` |

## Shared transactional evidence

New tests reuse the batch-A thread suite's `assert_rejected_unchanged` helper.
The existing pattern suite's helper receives the same save-after-rejection
extension. Before and after each invalid action the helpers compare the complete
document signature (including geometry, topology, parameters and selection),
the serialized document SHA-256, backup SHA-256 and each native body's B-Rep hash.
They then save through `Session.save_document_to_backup()` again and compare
the actual saved bytes, SHA-256 and signature to the pre-invalid baseline.
The existing assertions and tolerances are unchanged.

All invalid actions below explicitly assert the listed specific error message.
None of these missing-item recipes explicitly requires a UI-only workflow;
this map claims native Python coverage, not new CDP or visual coverage.

## Per-row missing-item map

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-SOLID-MODIFY-ALIGN

- `expected_invariant` -> **Align** (new): exact source/target inputs (origins
  0 and z=20, same +Z normals), native volume 1000, six faces and bounds z=20..30.
  Corresponding native vertices each move by (0,0,20), and corresponding native
  face normal/X/Y directions and face orientations remain unchanged. This is
  explicitly stronger than comparing an unmarked cube's bounding box.
- Additional full-row rejection: zero target normal;
  `gp_Dir() - input vector has zero norm`, with shared transactional evidence.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PIPE-AND-BOUNDARY-FILL-PIPE

- `expected_invariant` -> **Pipe** (new): actual native cylinder radii 2 and 3
  on the same Z axis; planar caps at z=0/10 each have concentric radius-2 and
  radius-3 boundary circles and area 5pi. Native volume 50pi, one valid solid.
- Additional full-row rejection: inner radius 3 equals outer radius 3;
  `pipe requires positive wall thickness`, with shared transactional evidence.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-SOLIDS-FROM-SKETCHES-RIB

- `expected_invariant` -> **Rib** (new): exact separated-wall fixture, native
  host volume 400 and final volume 600. Capture the actual native prism used by
  the rib feature, not an independently invented box or just final-minus-host;
  measure its native volume 200 and its OCCT common volume with the host as zero.
  Also measure final-minus-host as 200 and assert one valid final native solid.
- Additional full-row rejection: center (25,5,0);
  `rib must connect the host into one solid; detached features are refused`,
  with shared transactional evidence.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-SOLIDS-FROM-SKETCHES-SWEEP

- `expected_invariant` -> **Sweep** (new): radius-2 profile on the radius-10
  quarter arc. Read the actual toroidal face's major/minor radii and trimmed
  angular interval to independently measure path length 5pi. Native cap normals
  match the actual path tangents, native volume is 20pi^2, and the result is one
  closed valid native solid.
- Additional full-row rejection: profile radius 11;
  `profile radius reaches the arc center: self-intersecting sweep`, with shared
  transactional evidence.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-SOLIDS-FROM-SKETCHES-WEB

- `expected_invariant` -> **Web** (new): same separated-wall fixture, host
  volume 400 and final volume 800. Capture the actual native web prism and
  independently measure volume 400, zero common volume with the host and
  final-minus-host volume 400; assert one valid final native solid.
- Additional full-row rejection: thickness 0; `invalid thickness`, with shared
  transactional evidence.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-COIL-HEIGHT-AND-PITCH

- `expected_invariant` -> **Coil** (new): height 20/pitch 5 derives 4 turns;
  height 19/pitch 5 derives the legal 3.8 turns. Measure native end-cap center
  separation, then compare native face/edge signatures and bounding boxes with
  the corresponding revolution/height mode for both cases. Save/open the
  height/pitch document and compare its native signature again.
  The persisted history `op` distinguishes `coil_height_pitch` (height/pitch
  drivers) from `coil_revolution_height` (revolutions/height drivers).
  Both schemas retain unused default parameter fields; the assertion does not
  pretend their parameter key sets differ.
- Additional full-row rejection: pitch 0; `invalid pitch`, with shared
  transactional evidence.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-CONSTRUCTION-GEOMETRY-PATTERN

- `input_recipe` -> **ConstructionValid** (cited existing): `world-xy`, count 3,
  spacing 5; the original z=0 plane counts as the first instance.
- `expected_invariant` -> **ConstructionValid** (cited existing): exactly two
  generated planes, seed plus copies at z=0/5/10; body state, original sketch
  parameters and sketch count unchanged; no extra solid bodies or sketch curves.
- `invalid_case` -> **ConstructionInvalid** (new): NaN, positive infinity and
  negative infinity spacing, both creation and editing an existing valid pattern.
- `invalid_expected` -> **ConstructionInvalid** (new):
  `construction pattern spacing must be a finite number`, shared transactional
  evidence, complete construction-feature state and sketch definitions unchanged.
  The rejection fixture includes an explicitly marked construction line, so
  preserving its construction status is not a vacuous assertion.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-MIRROR

- `input_recipe` -> **Mirror** (cited existing): x=2..12 cube, x=0 mirror plane.
- `expected_invariant` -> **Mirror** (cited existing): reflected bounds
  x=-12..-2, two disjoint bodies totaling 2000, equal near/far/center distances
  from the plane, unchanged source native B-Rep.
- `invalid_case` -> **Mirror** (cited existing): degenerate zero-normal plane.
- `invalid_expected` -> **Mirror** (extended): `mirror normal must be non-zero`
  and shared transactional evidence, preserving the original source body.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-PATTERN-COMPUTE-OPTIMIZED-IDENTICAL-ADJUST

- `input_recipe` -> **Compute** (cited existing): exact 6000 mm^3 wedge with
  z_top=10+0.1x, x=0 To Object seed, pattern stations x=0/20/40.
- `expected_invariant` -> **Compute** (cited existing): independent OCCT
  difference/probe-volume depths 10/12/14 for Adjust and 10/10/10 for Identical.
  **Optimized** (cited existing) compares fixed-distance seed volume and native
  face/edge signatures to Identical, verifies one seed evaluation and persistence.
  The wedge's variable termination explicitly rejects Optimized; it is not
  represented as supported on this fixture.
- `invalid_case` -> **Compute** (cited existing): unknown compute mode, from both
  the existing Adjust and Identical patterns.
- `invalid_expected` -> **Compute** (extended):
  `feature compute must be adjust, identical, or optimized`, shared transactional
  evidence, old mode retained and its depths independently remeasured.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-PATTERN-ON-PATH

- `input_recipe` -> **Path** (new): origin 10 mm cube, segment (0,0,0)..(24,0,0),
  count 3 including the original, separate bodies.
- `expected_invariant` -> **Path** (new): actual native bounds at stations
  0/12/24 with first/last origins at the path endpoints, 2 mm gaps, unchanged
  10x10x10 dimensions, three valid single solids, native total volume 3000.
- `invalid_case` -> **Path** (new): coincident path endpoints (0,0,0).
- `invalid_expected` -> **Path** (new):
  `pattern_path: path endpoints must be distinct`, with shared transactional
  evidence; no overlapping partial instances can be committed.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-PATTERN-AND-MIRROR-RECTANGULAR-PATTERN

- `input_recipe` -> **Rectangular** (cited existing): origin 10 mm cube,
  count_u=3, spacing_u=20, +X, including original, separate bodies.
- `expected_invariant` -> **Rectangular** (cited existing): native bounds at
  x=0/20/40, unchanged dimensions, three valid bodies and total volume 3000.
- `invalid_case` -> **Rectangular** (cited existing): count_u=1.5.
- `invalid_expected` -> **Rectangular** (extended):
  `pattern_rectangular count_u must be a positive integer`, shared transactional
  evidence, unchanged original native B-Rep and no partial pattern.

## Reproduction

```sh
PYTHONPATH=scripts/phase1:scripts .venv/bin/python -m unittest -v scripts/phase1/test_f2_round2_solid_rows.py scripts/phase1/test_f2_pattern_rows.py scripts/phase1/test_construction_pattern.py
```

Eight new tests, eight existing pattern-row tests and six existing construction
pattern tests. Native OCCT is required; the new suite explicitly checks that
usd-brep is absent. No browser or visual verification is claimed for this batch.
