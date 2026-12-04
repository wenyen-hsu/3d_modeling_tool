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

With the local viewer running:

1. Under **Create independent body**, choose **Box**. Set **Origin offset (mm)**
   X/Y/Z to `0, 0, 0` and **Length**, **Width**, **Height** to `10, 8, 6`, then
   click **Create body**. This is the target.
2. Set **Origin offset (mm)** X/Y/Z to `6, 1, 1` and dimensions to `6, 6, 4`,
   then click **Create body** again. This is the tool.
3. In **Combine**, choose the target, set **Operation** to **Intersect**, select
   the tool under **Tool bodies**, check **Keep tools**, and click **Combine
   selected bodies**. Expect target volume 96 mm³ and centroid `(8,4,3)` mm;
   the tool remains at 144 mm³ with centroid `(9,4,3)` mm.
4. In **Solid bodies**, click the tool to make it active and confirm its volume
   and centroid in **Part properties**. Click **Save + download** and keep the
   downloaded `.cadworkbench.json` file.
5. Click the target in **Solid bodies**, then click **Open** and choose that
   downloaded file. Expect the tool to be active again, with volume 144 mm³ and
   centroid `(9,4,3)` mm; both bodies remain live.

## Cumulative model STEP export and replacement replay

This flow extends the version-1 fixture replay above. It documents the UI path;
no browser or native-app verification is claimed here.

1. Open the cumulative fixture and repeat the width edit, `n3` minus `n4` Cut
   with **Keep tools** unchecked, and Undo/Redo. Confirm the final model has
   `n1=8` mm³ and `n3=88` mm³ with live IDs `n1` and `n3`.
2. In **Assembly · kinematic only**, capture `n1` as the root component and
   `n3` as its child with a **Slider** joint along `+Z`, limits `-5` and `5`.
   Drive `root_slider` from `0` to `3`. This moves the captured child pose to
   `z=3`; it must not move or duplicate the model solids used by STEP export.
3. Select `n1` in **Solid bodies**, click **Save + download**, then select `n3`
   and reopen the actual downloaded file with **Open**. Before making another
   selection, confirm `n1` is active. Set **Export scope** to **Active body**
   and click **Export STEP**; the file should contain only the 8 mm³ root box.
   Set scope to **All model bodies** and export again; expect exactly two
   solids: root `n1` at 8 mm³ and plate `n3` at 88 mm³. Their bounds must remain
   at `z=0..2`, not the assembly-driven `z=3..5`, with no captured-component
   duplicates.
4. Select `n3`, use **Save + download** again, select `n1`, and reopen that
   actual download. Confirm `n3` is active before any further selection; an
   **Active body** export should contain only the 88 mm³ plate.
5. Open the previously exported all-body file with **Open STEP** and accept
   the whole-document replacement. Confirm it creates two native imported
   solids. Use **Save + download**, change the active body, and reopen that JSON
   file with **Open**; both imported solids and the saved active-body selection
   must replay without the source STEP file.
6. To check replacement recovery, keep a saved full cumulative model, attempt
   an invalid **Open STEP** and confirm the document and saved backup are
   unchanged. Then open a valid STEP file, use **Recover last saved**, and
   confirm the saved full model, assembly pose, and selection return.

### Independent STEP geometry oracle and limits

The automated regression constructs its expected geometry directly with OCCT,
independently of the workbench model: a `2×2×2` root box at `(20,0,0)` and a
`12×4×2` box at the origin cut by a `2×2×2` box at `(1,1,0)`. A direct STEP
reader checks valid millimetre solids, exact native bounds, volumes, centroids,
and symmetric-difference volume below `1e-5` mm³:

| Solid | Bounds `(xmin,ymin,zmin,xmax,ymax,zmax)` mm | Volume | Centroid mm |
| --- | --- | ---: | --- |
| Root `n1` | `(20,0,0,22,2,2)` | 8 mm³ | `(21,1,1)` |
| Plate `n3` | `(0,0,0,12,4,2)` | 88 mm³ | `(70/11,2,1)` |

STEP import is geometry-only: it accepts up to 8 MiB, 100 closed valid solids,
and 5 MiB of embedded native BRep data, normalizes source units to millimetres,
and does not preserve source history or assembly structure/poses. **Open STEP**
replaces the current document but leaves the last-saved backup unchanged.
**Export STEP** uses native OCCT solids and exports the active model body or all
model bodies, never assembly components or their poses. The existing public
STEP contracts and limitations are unchanged; see
`docs/step-import-export.md` for the complete list.

The STEP regression explicitly controls and restores OCCT's kernel and writer
units. Its one-inch cube has STEP Cartesian coordinates of 0 and 1 inch,
asserted from the file text, and must import with 25.4 mm edges and volume
16387.064 mm³. A separate 1 mm cube expressed in inches must remain 1 mm³,
guarding against double-scaling. Production import scaling is unchanged.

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
