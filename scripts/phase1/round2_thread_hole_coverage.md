# Round 2 batch A: F2-029 / F2-030

Source: `~/work/round2/rows.json` and `rows.md`, based on
`36a01da337e31ec92e8551e6150ab7da70041401`.

All existing assertions, tolerances and timeouts are retained. No product changes
or production modules are needed. These missing-item recipes are covered by the
native Python row suites; no browser coverage is claimed here.

## Exact test IDs

The aliases below expand to complete unittest IDs (not new wrapper tests).

| Alias | Test ID |
| --- | --- |
| Cosmetic | `scripts.phase1.test_f2_thread_rows.ThreadRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_cosmetic_thread` |
| FullPartial | `scripts.phase1.test_f2_thread_rows.ThreadRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_full_partial_length` |
| Modeled | `scripts.phase1.test_f2_thread_rows.ThreadRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_modeled_thread` |
| Repeat | `scripts.phase1.test_f2_thread_rows.ThreadRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_repeat_thread` |
| Thread | `scripts.phase1.test_f2_thread_rows.ThreadRowTests.test_cmd_so_cmdp_so_solid_create_modify_pattern_hole_and_thread_thread` |
| PlanarHost | `scripts.phase1.test_f2_thread_rows.ThreadRowTests.test_CMD_SO_CMDP_SO_SOLID_CREATE_MODIFY_PATTERN_HOLE_AND_THREAD_THREAD_planar_host_atomic` |
| Countersink | `scripts.phase1.test_f2_hole_rows.HoleRowTests.test_cmd_so_countersink_hole` |
| AtPoint | `scripts.phase1.test_f2_hole_rows.HoleRowTests.test_cmd_so_hole_placement_at_point` |
| FromSketch | `scripts.phase1.test_f2_hole_rows.HoleRowTests.test_cmd_so_hole_placement_from_sketch` |
| Tap | `scripts.phase1.test_f2_hole_rows.HoleRowTests.test_cmd_so_hole_tap_thread_drill_point_variants` |
| Simple | `scripts.phase1.test_f2_hole_rows.HoleRowTests.test_cmd_so_simple_hole` |

## Shared transactional evidence

Both suites' `assert_rejected_unchanged` helpers save through
`Session.save_document_to_backup()` before the invalid action. Existing assertions
compare the geometry/topology/parameters/hierarchy/selection/document-integrity
signature, unchanged backup SHA-256 and serialized document SHA-256. The thread
suite already compared every body's native B-Rep SHA-256; the hole suite now does
so too. New assertions save through the product again after rejection and compare
the actual saved bytes, their SHA-256 and the complete signature to the baseline.
The saves include the native replay artifact, not just an unsaved history dict.

Every specified invalid case below now explicitly matches its complete specific
error message using `assertIn`, allowing only an enclosing exception context.

## Per-row missing-item map

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-COSMETIC-THREAD

- `input_recipe` -> **Cosmetic** (existing): first native radius-5, height-10
  cylinder; M10x1.5 cosmetic thread, length 6.
- `expected_invariant` -> **Cosmetic** (existing native B-Rep hashes, exact volumes,
  native face/edge counts and callout length/pitch; new exact four-turn assertion).
- `invalid_case` -> **Cosmetic** (existing): length 11 on the height-10 host.
- `invalid_expected` -> **Cosmetic** (extended): `thread length is outside the selected cylinder`,
  shared transactional evidence and unchanged original native B-Reps.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-FULL-PARTIAL-LENGTH

- `input_recipe` -> **FullPartial** (existing): modeled M10x1.5, full 10 then partial 6.
- `expected_invariant` -> **FullPartial** (existing): OCCT axial sections and native
  intersection measure extents 0..10 and 0..6, leaving an intact 4 mm remainder;
  new exact stored/callout turn counts 20/3 and 4 supplement measured pitch/roots.
- `invalid_case` -> **FullPartial** (existing): edit the original full-length
  feature to pitch 0.
- `invalid_expected` -> **FullPartial** (extended): `thread pitch must be a finite positive number`
  and shared transactional evidence preserve the original feature and host.
  Because this clause also says "out-of-range thread interval", a second invalid
  edit explicitly requests partial length 11 and asserts
  `thread length is outside the selected cylinder` with the same atomic checks.
  Neither the specified pitch-zero case nor the existing valid recipe is replaced.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-MODELED-THREAD

- `input_recipe` -> **Modeled** (existing): first cylinder, M10x1.5 modeled, length 6.
- `expected_invariant` -> **Modeled** (existing): selectable native B-spline groove
  face, valid single solid with reduced volume, independent OCCT axial sections
  measuring pitch 1.5, phase and extents for lengths 6 and 10; new exact stored and
  callout turn counts 4 and 20/3 supplement that metrology.
- `invalid_case` -> **Modeled** (existing): pitch 0.
- `invalid_expected` -> **Modeled** (extended): `thread pitch must be a finite positive number`
  and shared transactional evidence, including identical native body hashes.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-REPEAT-THREAD

- `input_recipe` -> **Repeat** (existing): repeat first cylinder's M10x1.5 length-6
  feature onto the second identical cylinder, in modeled and cosmetic modes.
- `expected_invariant` -> **Repeat** (existing): matching parameters, two valid
  single modeled solids and unchanged cosmetic native B-Reps; new exact four-turn
  assertions supplement the existing parameter and callout checks.
- `invalid_case` -> **Repeat** (existing): select the second cylinder's plane as target.
- `invalid_expected` -> **Repeat** (extended): `thread requires a cylindrical face`
  in both modes plus shared transactional evidence, preserving both bodies.

### CMD-SO-CMDP-SO-SOLID-CREATE-MODIFY-PATTERN-HOLE-AND-THREAD-THREAD

- `invalid_expected` -> **PlanarHost** (new): reject a verified planar face with
  `thread requires a cylindrical face`; shared transactional evidence, no thread
  history node, no callout on either cylinder, valid native solids, volume 250pi
  and native counts of three faces and three edges each.

The other three items have prior reviewed credit and are not missing items for
this row. **Thread** retains its original assertions and additionally asserts the
specific pitch-zero error. **PlanarHost** does not substitute pitch zero for the
unsupported-host clause.

### CMD-SO-COUNTERSINK-HOLE

- `input_recipe` -> **Countersink** (existing): diameter 4, depth 10, countersink
  diameter 8 and included angle 90; native ring elevations 10 and 8 measure depth 2.
- `expected_invariant` -> **Countersink** (existing): native removed volume
  152pi/3, one cone with half-angle pi/4, radii 4 to 2 over 2 mm, six planar faces
  with no planar shoulder.
- `invalid_case` -> **Countersink** (existing): countersink diameter 3.
- `invalid_expected` -> **Countersink** (extended): `countersink diameter must exceed hole diameter`
  plus shared transactional evidence.

### CMD-SO-HOLE-PLACEMENT-AT-POINT

- `input_recipe` -> **AtPoint** (existing): top-face point (5,5,10), diameter 4,
  depth 10, native axis -Z.
- `expected_invariant` -> **AtPoint** (existing): native cylinder center (5,5),
  entrance/exit rings at z=10/0, removed volume 40pi, resolved face-point query and
  no sketch placement parameter.
- `invalid_case` -> **AtPoint** (existing): select outside point (25,5,10).
- `invalid_expected` -> **AtPoint** (extended): `picked point is not on the selected face`,
  shared transactional evidence and native blank volume 4000 before the valid cut.

### CMD-SO-HOLE-PLACEMENT-FROM-SKETCH

- `input_recipe` -> **FromSketch** (existing): two diameter-4 sketch circles at
  (15,5) and (5,15), both selected as centers.
- `expected_invariant` -> **FromSketch** (existing): native -Z cylinder axes at
  the two actual sketch centers, disjoint holes, entrance/exit rings, total removed
  volume 80pi and save/open volume verification.
- `invalid_case` -> **FromSketch** (existing): select only the noncircular line.
- `invalid_expected` -> **FromSketch** (extended):
  `hole placement requires selected sketch circles or points`, shared transactional
  evidence and native blank volume 4000 before the valid cut.

The two existing To-extent tests are not cited as substitutes for this recipe.
Their assertions are retained and they also exercise the strengthened helper.

### CMD-SO-HOLE-TAP-THREAD-DRILL-POINT-VARIANTS

- `input_recipe` -> **Tap** (existing): M10x1.5, drill diameter 8.5, effective
  thread length 8, drill-point included angle 118.
- `expected_invariant` -> **Tap** (existing): separately stored parameters and
  resolved center, native cylindrical radius 4.25, native cone half-angle 59 degrees
  and apex z=2-4.25/tan(59 degrees), analytic exit radius and removed volume.
  The exact fixture clips the physical tip at the plate bottom; the untrimmed
  native cone independently proves the requested theoretical axial depth.
- `invalid_case` -> **Tap** (existing): M10x1.5 with diameter 10.5 (>10).
- `invalid_expected` -> **Tap** (extended):
  `tapped hole diameter must match the selected tap-drill size` and shared
  transactional evidence, preventing partial or incorrect cuts.

### CMD-SO-SIMPLE-HOLE

- `input_recipe` -> **Simple** (existing): center of the 20x20x10 fixture,
  diameter 4, depth 10.
- `expected_invariant` -> **Simple** (existing): native removed volume 40pi,
  one entrance and one exit ring, one closed valid native solid.
- `invalid_case` -> **Simple** (existing): depth 0.
- `invalid_expected` -> **Simple** (extended): `hole depth must be a finite positive number`,
  shared transactional evidence and native blank volume 4000 before the valid cut.

## Reproduction

```sh
PYTHONPATH=scripts/phase1:scripts .venv/bin/python -m unittest -v scripts/phase1/test_f2_thread_rows.py scripts/phase1/test_f2_hole_rows.py
```

This runs six thread tests and eight hole tests, including existing counterbore
and To-extent regressions beyond the ten requested ledger rows.
