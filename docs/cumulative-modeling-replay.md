# Cumulative sketch, extrusion, Combine, and assembly replay

This replay uses the original-version-1 document
`scripts/phase1/fixtures/cumulative-modeling-v1.cadworkbench.json`. Its independent
expected values and stable history/body IDs are in
`scripts/phase1/fixtures/cumulative-modeling-expected.json`.

## Replay

1. Start the workbench and use **Open** (`#open-document`) to open the fixture.
   Confirm the document opens through the regular document path and shows bodies
   `n1`, `n3`, and `n4`: unrelated root box (8 mm³), extrusion (80 mm³), and cut
   tool (8 mm³). The sketch is history node `n2`.
2. In the sketch-constraints panel, enter `width` in **Parameter name**, enter
   `12` in **Parameter expression**, and click **Add / update parameter**. The
   extrusion body must replay to 96 mm³ without changing body ID `n3`; the other
   two bodies remain 8 mm³ each.
3. In **Solid bodies**, click the extrusion `n3` to make it active. In **Combine**,
   set **Target body** to `n3`, **Operation** to **Cut**, select only tool `n4`,
   leave **Keep tools** unchecked, and click **Combine selected bodies**. Expect
   target `n3` at 88 mm³ and unrelated root `n1` at 8 mm³. The tool is consumed.
4. Click **Undo** once. Expect `n1=8`, `n3=96`, and `n4=8` mm³. Click **Redo**
   once and expect `n1=8`, `n3=88` mm³.
5. Use **Save + download**, then reopen the saved document through **Open**.
   Confirm it is version 2 and the two live body IDs are still `n1` and `n3`.
6. Select body `n1`. In **Assembly · kinematic only**, set Component ID to
   `unrelated_root`, name to `Unrelated root`, and click **Capture current part**
   to ground it. Select `n3`; set Component ID to `combined_child`, name to
   `Combined child`, parent to `unrelated_root`, Joint ID to `root_slider`, and
   joint type to **Slider**. Keep joint origin at `(0,0,0)`, set axis to
   `(0,0,1)`, lower/upper limits to `-5` and `5`, and click **Capture current
   part**.
7. In the drive controls, select `root_slider`, choose its distance coordinate,
   set the drive start/end to `0` and `3`, and drive it to the endpoint. Expect
   assembly volume 96 mm³, mass 0.0007536 kg, and center of mass
   `(91/12,23/12,15/4)` mm. The child and root centroids should be
   `(70/11,2,4)` mm and `(21,1,1)` mm, respectively.
8. Verify that a modeling **Undo** after capture leaves the assembly snapshot and
   driven pose intact. This is not a claim of assembly-specific undo support.

## Retained-tool active-body Save/Open replay

With the local viewer running, use its JSON API to create the exact offset boxes
(the body-creation panel does not expose an origin field):

1. `POST /api/session/apply` with `{"op":"box","args":{"origin":[0,0,0],"length":10,"width":8,"height":6}}`.
2. `POST /api/session/apply` with `{"op":"box","args":{"origin":[6,1,1],"length":6,"width":6,"height":4,"new_body":true}}`. Record the `active_body_id` from each response as target and tool.
3. `POST /api/session/apply` with `{"op":"combine","args":{"operation":"intersection","target_body_id":"<target-id>","tool_body_ids":["<tool-id>"],"keep_tools":true}}`. Expect target volume 96 mm³ and centroid `(8,4,3)` mm; both body IDs remain live.
4. `POST /api/session/active-body` with `{"body_id":"<tool-id>"}`. Expect tool volume 144 mm³ and centroid `(9,4,3)` mm. `POST /api/document/save` and keep the returned `.cadworkbench.json` document.
5. Switch to the target with `/api/session/active-body`, then reopen the saved JSON through `POST /api/document/import`. Expect the active body to return to the tool ID with volume 144 mm³ and centroid `(9,4,3)` mm; both body IDs remain live.

## Expected-value derivation

The edited target is a `12 × 4 × 2` prism (96 mm³). The tool is fully inside it
and removes `2 × 2 × 2 = 8` mm³, leaving 88 mm³. Subtracting the tool centroid
`(2,2,1)` from the prism centroid `(6,2,1)` by volume weighting gives combined
centroid `(70/11,2,1)` mm. The slider adds 3 mm to its Z coordinate. Steel mass
uses 7850 kg/m³ and cubic-millimeter-to-cubic-meter conversion.

## Automated regression

`scripts/phase1/test_cumulative_modeling.py` opens the checked-in version-1
fixture through `Session.load_document()` and verifies the parameter edit,
Combine, undo/redo, save/reopen, captured assembly, +Z drive, independent
mass/center-of-mass values, MCP snapshot matrices, and modeling undo behavior.
The regression passes in the Python kernel/API environment. No UI replay was
run for this report.
