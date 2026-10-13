# Usage

Start here: `docs/project-plan.md`. Phase 0 is done. Phase 1 script basics are wrapped and tested. The Phase 1 viewport is a single-part product surface and may **only** call `scripts/phase0/safe.py`. **Do not switch the kernel.**

## Safe script API

`scripts/phase0/safe.py`

Tested: primitives, extrude (incl. oblique), unconstrained contour extrude, revolve, simple sweep, general boolean, symmetric union, true Mirror, own-body fillet / fillet-by-id, recognized unfillet, replay_unfillet, shell both directions, planar cut, translate, world/offset/face work planes, tessellate with face/edge pick ids.

```text
python3 scripts/phase0/harness.py
```

`--kernel-bugs` reproduces raw usd-brep defects (needs the 1.0.0 wheel). `--refusals-only` needs no kernel.

Pins `usd-brep==1.0.0` when that wheel exists. Broken ops (or no wheel) use OCCT/OCP. Manifold + volume after every destructive call. `copy()` before booleans.

## Viewport

`scripts/phase1/viewer.py` — single-part viewer (shaded faces + B-Rep edges). Every solid is built through `safe.py`.

```text
python3 scripts/phase1/viewer.py
```

Opens http://127.0.0.1:8765/ (`--host` / `--port` / `--no-open`). `--check` runs the session ops and exits.

**In the viewer:** box, extrude, revolve, sweep, unconstrained contour → extrude, boolean, mirror, fillet, shell, planar cut, move, recognized unfillet, unfillet via replay copy, world XY/XZ/YZ and offset/face work planes. Click a face or edge to pick (fillet uses a picked edge; cut / offset plane use a picked face). Command log is a replayable macro — not a timeline. No sketch solver, editable feature tree, joints, or `remove_fillet` button.

UI gate: wrapped API only + `harness.py` green.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
