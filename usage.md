# Usage

Public overview: `README.md` (what this is, install, quick start, roadmap). This file is the operator guide. License: Apache-2.0 (`LICENSE`).

Start here: `docs/project-plan.md`. Phase 0–5 are in. Solids still go through `scripts/phase0/safe.py` only. **Do not switch the kernel.**

## Safe script API

`scripts/phase0/safe.py`

Tested: primitives, extrude (incl. oblique), unconstrained contour extrude, sketch-driven `extrude_contour` / `revolve_contour`, revolve, **sweep path presets** (`L` / `U` / `straight` / `zigzag` / `round_elbow`) plus circle profile, loft / loft_contours, hole, pattern_rectangular / pattern_circular, general boolean, symmetric union, true Mirror, own-body fillet / fillet-by-id, own-body chamfer / chamfer-by-id, recognized unfillet, replay_unfillet, shell both directions, planar cut, translate, Press/Pull (planar face offset), world/offset/face/3-point/axis-point/mid work planes, world/2-point/2-plane/edge work axes, origin/xyz/midpoint/axis∩plane work points, tessellate with face/edge pick ids, **STEP / STL export + import round-trip** (`export_step` / `export_stl` / `export_roundtrip` via OCCT).

usd-brep `write_to_file` is SMLib-native (not OCCT `.brep`). When OCP is present, booleans / fillet / shell / official mirror source prefer OCCT so downstream defeaturing and tessellation see real topology; otherwise face-rebuild bridges usd→OCCT for planar solids.

```text
python3 scripts/phase0/harness.py
```

`--kernel-bugs` reproduces raw usd-brep defects (needs the 1.0.0 wheel). `--refusals-only` needs no kernel.

Pins `usd-brep==1.0.0` when that wheel exists. Phase 5 also needs `pin==4.1.0` and `usd-core==26.8` (UsdPhysics author + Pinocchio FK). Broken B-Rep ops (or no usd-brep wheel) use OCCT/OCP. `requirements.txt` does not pin the OCCT bindings. On Python 3.12, `python3 -m pip install -r requirements.txt` and `python3 -m pip install 'cadquery-ocp==7.8.1.1.post1'` (`import OCP`) were enough for `harness.py` and `viewer.py --check`. Manifold + volume after every destructive call. `copy()` before booleans.

## Viewport + history + sketch + work features + joints

`scripts/phase1/viewer.py` — CAD-chrome viewer plus an open-chain assembly. Solids via `safe.py`. History: `scripts/phase2/history.py`. Sketch: `scripts/phase3/sketch.py` + `scripts/phase3/solver.py`. Work features are named planes / axes / points on the same DAG. Joints: `scripts/phase5/joints.py`.

```text
python3 scripts/phase1/viewer.py
```

Opens http://127.0.0.1:8765/ (`--host` / `--port` / `--no-open`). `--check` runs session ops, including loft, hole, patterns, sketch deepen, timeline edit, sweep presets, session save/open, Press/Pull, chamfer, joint drive, motion study `arm_reach`, document parameters / feature expressions, sketch DOF + conflict names, sketch edit, assembly deepen, and **export (STEP/STL round-trip + USD UsdPhysics)**, then exits.

Chrome layout: top document strip (`Untitled` / `Part 1`) + grouped icon toolbar (Sketch / Create / Modify / Planes / Axes / Points / Joints), left **時間軸** history list, large center 3D view on a neutral engineering backdrop, thin bottom status bar. Same Phase 1–5 IDs and ops; no third-party CAD marks.

**Create / Modify (design-modeling v1):** Loft (ThruSections), Hole (oriented cylinder cut), rectangular + circular Pattern (fuse copies), Chamfer. Via `safe.py` and history ops `loft` / `hole` / `pattern_rect` / `pattern_circ` / `chamfer`.

**Joints** (UsdPhysics prims + Pinocchio `forwardKinematics`; Drive sweeps `q`, not PhysX force):

| Fusion type | What actually drives |
|---|---|
| Rigid | Authors `PhysicsFixedJoint`. Weld / 0-DOF hold. No sweep. |
| Revolute | Authors `PhysicsRevoluteJoint` + `DriveAPI:angular`. Drive 0→90° writes Xforms. |
| Slider | Authors `PhysicsPrismaticJoint` + `DriveAPI:linear`. Drive 0→5 writes Xforms. |
| Cylindrical | Coaxial revolute+prismatic (not a PhysX D6). Drive rotation and/or slide. |
| Pin-Slot | Revolute about Z + prismatic about X (perpendicular). Drive angle and/or slide. |
| Planar | Pinocchio `JointModelPlanar` (XY slide + Z rotate); authors generic `PhysicsJoint`. |
| Ball | Authors `PhysicsSphericalJoint` + `DriveAPI:rotX/rotY/rotZ`. Full 3-DOF RPY drive via Pinocchio `JointModelSpherical` FK. |

Closed loops refused (open-chain only).

**Design-modeling v3 (deeper assembly):**
- **Multi-component** — Joints→Multi loads three named parts; toolbar **New Part** commits the active timeline body into `Session.components` and starts a fresh timeline. `assemble_components` / `assembly_from_components` joins committed meshes with open-chain joints.
- **Joint limits** — Revolute/Slider (etc.) `lower`/`upper`; Drive clamps and **stops at the limit** (`drive_stopped` / `stopped_at_limit` on the snapshot). `POST /api/assembly` action `set_limits`.
- **Motion link** — Joints→Gears demo links `shaft_a`→`shaft_b` at ratio −2 (`driven ≈ driver * ratio + offset`). Still open-chain, no contact. Action `motion_link`.

**Design-modeling v3 (export / interchange):**
- **STEP / STL** — timeline header **STEP** / **STL** writes the current solid via OCCT (`safe.export_step` / `export_stl`); default paths under `scripts/phase1/exports/`. Export API runs a volume round-trip (`export_roundtrip`) before returning. `POST /api/export` with `format: "step"|"stl"`.
- **USD stage** — **USD** writes the open-chain assembly as `.usda` with UsdPhysics joints (`Assembly.export_usd`); reopened with `Usd.Stage.Open` (usdview-openable). `POST /api/export` with `format: "usd"`.

**Design-modeling v2 (product polish):**
- **Sweep presets** — Create→Sweep with `preset` (`L`/`U`/`straight`/`zigzag`/`round_elbow`) or custom `profile`/`path`/`radius`/`transition` via `safe.sweep` / history op `sweep`.
- **Session Save/Open** — timeline header Save / Open stores the command log as JSON under `scripts/phase1/sessions/` (`POST /api/session/save` / `/api/session/open`). Not `.f3d`; solids rebuild by replaying through `safe.py`.
- **Drive sequences** — Joints→Arm loads a two-revolute open-chain demo; Sequence runs motion study `arm_reach` (`drive_sequence` / `MOTION_STUDIES`). Still open-chain, no contact.

**Work features** (usable): world XY/XZ/YZ planes; offset from current plane or a picked face; plane from 3 points; plane from axis + point; midplane; world X/Y/Z axes; axis from 2 points; axis from 2 planes; axis from a picked edge; origin; XYZ point; midpoint; axis ∩ plane.

**Sketch** lives on the current work plane. New sketch is a replay node (keeps the solid so Project Edges can see the part). Line / circle / **arc** / **rectangle** / **polygon** / **closed spline** / **projected body edges**. **Construction** lines/circles/arcs constrain only (excluded from solid contours). **Equation variables** (`d1`, `d2 = d1/2`) drive named dims; changing a var replays dependent `sketch_extrude` / `sketch_revolve`. Because the sketch is a history node, the left-hand list is labeled **時間軸**. Failed replay keeps the last-good body.

**Design-modeling v3 (sketch edit):** Toolbar Trim / Extend / Offset / Sk fillet / Mirror. `/api/sketch` actions `trim`, `extend`, `offset`, `fillet`, `mirror`. Constraints **concentric** and **equal** (radii or line lengths). Trim/extend lines to a cutter; offset a closed loop; fillet a shared corner with an arc; mirror across a construction line (axis points weld so halves close). All solvable and extrudable through `safe.py`.

**Design-modeling v2 (sketch deepen):** `/api/sketch` actions `arc`, `rectangle`, `polygon`, `construction`, `variable` (plus existing line/circle/spline/project/constrain/drag). Toolbar: Arc / Rect / Polygon / Constr / Vars.

**Design-modeling v2 (editable timeline):** Left **時間軸** lists committed features with editable params (distance / angle / radius / …). Change a field and hit that row’s Replay (`POST /api/session/edit`) to rebuild from the root. Face/edge picks are semantic queries (`role` / `direction` + near), so later fillet / chamfer / Press-Pull still hit the same entity after an upstream size edit. Replay failure stops at the failing step (`failed_at`), restores the last-good graph, and surfaces `last_error`.

**Design-modeling v3 (deeper parameters):**
- **Parameter table** — left panel lists document parameters; Add / rename / Set / delete via `POST /api/parameters` (`set` / `rename` / `delete`). Changing a value replays the whole timeline.
- **Feature expressions** — timeline fields accept numbers or expressions (`d1*2`, `2+1`) for extrude distance, fillet radius, pattern counts, box sizes, etc. Resolved against the parameter table at replay.
- **Sketch constraint status** — `#sketch-status` shows remaining DOF; over-constrained responses name conflicting constraint ids (`conflicts`) instead of failing silently.

**Press/Pull** offsets a picked planar face along its normal (query + distance).

**Chamfer** equal-distance on own vertical edges (or picked edge ids); Fusion `chamferFeatures` stand-in via `safe.chamfer_*`.

No Fusion-style feature tree, contact/collision, PhysX, FEA, SURFACE/MESH/sheet metal/CAM/drawings, or `remove_fillet` button.

UI gate: wrapped API only + `harness.py` green + `viewer.py --check` green.

**v3 completed + tested (2026-11-24 Asia/Taipei):** Options D→G→E→F landed on private `main`. Hands-on retest of every “What to test manually” step from the v3 completion notes ran against a live `viewer.py` (HTTP API + browser UI). One UI bug found and fixed: `paintSelection` crashed when assembly meshes lacked vertex colors. Full step table, expected vs actual, screenshots: store report [`docs/v3-test-report.md`](../docs/v3-test-report.md) (also mirrored under the Project Agent Store).

After a push, run `scripts/cleanup-worktrees.sh` so sibling `3d_modeling_tool-*` worktrees do not stay under `~/Documents`. Future edits: worktree under `/tmp`, or delete the worktree before finishing. Only `~/Documents/3d_modeling_tool` may remain.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/v3-test-report.md` — hands-on v3 retest (pass/fail per manual step)  
`docs/fusion-design-composition.md` — Design workspace → tabs → panels → commands → feature/sketch objects; gap table vs viewer  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`

## Maintenance

`CONTRIBUTING.md` — Python 3.12 install, `harness.py`, `viewer.py --check`, pull requests, style.  
`SECURITY.md` — private vulnerability reports.  
`CHANGELOG.md` — `[Unreleased]` records the current v3 baseline.  
`.github/workflows/ci.yml` — the same gates on push and pull request.  
`pyproject.toml` — package metadata and dependencies. Not published to PyPI.  
`docs/oss-readme-snippet.md` — README draft. The public README is already on `main`. Do not paste this file over it.
