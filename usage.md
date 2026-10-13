# Usage

Start here: `docs/project-plan.md`. Phase 0–4 are in. Solids still go through `scripts/phase0/safe.py` only. **Do not switch the kernel.**

## Safe script API

`scripts/phase0/safe.py`

Tested: primitives, extrude (incl. oblique), unconstrained contour extrude, sketch-driven `extrude_contour` / `revolve_contour`, revolve, simple sweep, general boolean, symmetric union, true Mirror, own-body fillet / fillet-by-id, recognized unfillet, replay_unfillet, shell both directions, planar cut, translate, Press/Pull (planar face offset), world/offset/face/3-point/axis-point/mid work planes, world/2-point/2-plane/edge work axes, origin/xyz/midpoint/axis∩plane work points, tessellate with face/edge pick ids.

```text
python3 scripts/phase0/harness.py
```

`--kernel-bugs` reproduces raw usd-brep defects (needs the 1.0.0 wheel). `--refusals-only` needs no kernel.

Pins `usd-brep==1.0.0` when that wheel exists. Broken ops (or no wheel) use OCCT/OCP. Manifold + volume after every destructive call. `copy()` before booleans.

## Viewport + history + sketch + work features

`scripts/phase1/viewer.py` — single-part viewer. Solids via `safe.py`. History: `scripts/phase2/history.py`. Sketch: `scripts/phase3/sketch.py` + `scripts/phase3/solver.py`. Work features are named planes / axes / points on the same DAG.

```text
python3 scripts/phase1/viewer.py
```

Opens http://127.0.0.1:8765/ (`--host` / `--port` / `--no-open`). `--check` runs session ops, including sketch extrude/revolve and Press/Pull, then exits.

**Work features** (usable now): world XY/XZ/YZ planes; offset from current plane or a picked face; plane from 3 points; plane from axis + point; midplane; world X/Y/Z axes; axis from 2 points; axis from 2 planes; axis from a picked edge; origin; XYZ point; midpoint; axis ∩ plane. New sketch / contour sit on the current named plane (`plane_ref`). Extrude / revolve pick up a non-default current axis (`axis_ref`). Create / new sketch keep work-feature nodes so references survive replay.

**Sketch** lives on the current work plane. New sketch is a replay node (default constrained 8×4 rectangle). Draw line / circle; add coincident, horizontal, vertical, parallel, tangent, linear dim, radial dim. Under-constrained points can drag. Over-constrained sketches diagnose (error text, not a silent success). Extrude / revolve send the closed loop into `safe.extrude_contour` / `safe.revolve_contour`.

**Press/Pull** offsets a picked planar face along its normal. It is a history node (query + distance). Edit the distance and replay from the root. Zero distance is refused and keeps the last-good body.

Because the sketch is a history node, the right-hand list is labeled **時間軸**. Edit a parameter and replay from the root. Failed replay keeps the last-good body.

What you can edit and replay:

| Node | Editable params |
|---|---|
| box | length, width, height |
| extrude | distance |
| revolve | outer, height |
| contour | distance |
| fillet | radius (edge via query) |
| shell | distance |
| translate | offset x/y/z |
| plane_offset | distance |
| press_pull | distance (face via query) |
| point_xyz | origin x/y/z |
| sketch | live constraints / drag (then replay dependents) |
| sketch_extrude | distance |

No joints, Fusion-style feature tree, or `remove_fillet` button.

UI gate: wrapped API only + `harness.py` green.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
