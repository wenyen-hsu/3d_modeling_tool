# Usage

Start here: `docs/project-plan.md`. Phase 0–5 are in. Solids still go through `scripts/phase0/safe.py` only. **Do not switch the kernel.**

Local read-only MCP client setup (English and 繁體中文): [`docs/local-mcp.md`](docs/local-mcp.md).

## Safe script API

`scripts/phase0/safe.py`

Its binary Boolean wrappers operate on supplied solids. The viewer's selected-body SO-006 workflow is described below; kernel API support alone is not interactive Combine support.

Tested: primitives, extrude (incl. oblique), unconstrained contour extrude, sketch-driven `extrude_contour` / `revolve_contour`, revolve, simple sweep, loft / loft_contours, hole, pattern_rectangular / pattern_circular, general boolean, symmetric union, true Mirror, own-body fillet / fillet-by-id, own-body chamfer / chamfer-by-id, recognized unfillet, replay_unfillet, shell both directions, planar cut, translate, Press/Pull (planar face offset), world/offset/face/3-point/axis-point/mid work planes, world/2-point/2-plane/edge work axes, origin/xyz/midpoint/axis∩plane work points, tessellate with face/edge pick ids.

usd-brep `write_to_file` is SMLib-native (not OCCT `.brep`). When OCP is present, booleans / fillet / shell / official mirror source prefer OCCT so downstream defeaturing and tessellation see real topology; otherwise face-rebuild bridges usd→OCCT for supported modeling operations. That face rebuild can approximate curved surfaces and is not accepted as exact mass-property provenance.

```text
python3 scripts/phase0/harness.py
```

`--kernel-bugs` reproduces raw usd-brep defects (needs the 1.0.0 wheel). `--refusals-only` needs no kernel.

Pins `usd-brep==1.0.0` when that wheel exists. Phase 5 also needs `pin==4.1.0` and `usd-core==26.8` (UsdPhysics author + Pinocchio FK). Broken B-Rep ops (or no usd-brep wheel) use OCCT/OCP. Manifold + volume after every destructive call. `copy()` before booleans.

## Viewport + history + sketch + work features + joints

`scripts/phase1/viewer.py` — CAD-chrome viewer plus an open-chain assembly. Solids via `safe.py`. History: `scripts/phase2/history.py`. Sketch: `scripts/phase3/sketch.py` + `scripts/phase3/solver.py`. Work features are named planes / axes / points on the same DAG. Joints: `scripts/phase5/joints.py`.

The Solid bodies panel creates offset Box/Cylinder bodies with stable creator-node IDs, selects the active body, and combines one target with one or more tools using Join (union), Cut (difference), or Intersect (intersection). Tool bodies are unioned before the target operation; Keep tools defaults off. Valid disconnected positive-volume output remains one composite body rather than separate editable fragments. Assembly components are not operands. Mass properties and single-body exports use the active body; save the document to preserve all bodies. Documents using `new_body:true` additive body creation, `cylinder` or `combine` history operations, or the optional component `body_id` field are not readable by older app versions. This feature does not establish Fusion parity or native macOS verification.

```text
python3 scripts/phase1/viewer.py
```

Opens http://127.0.0.1:8765/ (`--host` / `--port` / `--no-open`). `--check` runs session and workbench regression checks, including loft, hole, patterns, sketch spline/project, Press/Pull, chamfer, document roundtrip/import validation, physical properties when exact OCCT geometry is available, and joint drive (Ball 3-DOF, Pin-Slot, Planar), then exits.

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

**Sampled joint interference (read-only):** the Assembly panel can check an explicitly selected prismatic (Slider) or revolute joint across its authored finite lower/upper limits. `POST /api/assembly` with `{"action":"check_interference","joint":"...","samples":21}` samples both endpoints and evenly spaced intermediate poses; `samples` must be an integer from 2 through 101 (default 21). Equal limits evaluate one unique pose. Slider coordinates and reported overlap volumes use mm and mm³; revolute coordinates use degrees. Every unordered component pair, including parent/child, is checked with retained native OCCT B-Reps only. Non-native/invalid geometry or a failed OCCT operation makes the whole result unavailable; it is never reported as clear. The conservative budget is at most 1,000 sampled-pose/component-pair operations. A common volume must exceed **1e-6 mm³** to count as volumetric interference; this is a numeric-noise cutoff, not a clearance tolerance. The result reports first and maximum sampled overlap coordinates/volumes per affected pair and is not persisted in the document, assembly snapshot, or MCP state. This is sampled detection only: overlaps between sample poses may be missed, and face/edge contact is excluded. It does not add contact response, dynamics, gravity, or FEA, and it is not continuous collision detection or a clearance guarantee.

**Static current-pose interference (read-only):** the Assembly panel's **Check current pose** action calls `POST /api/assembly` with `{"action":"check_static_interference"}`. It validates the built assembly graph and checks every unordered component pair, including parent/child pairs, at the stored current part poses; all valid built joint kinds are included, with no selected joint, authored limits, or sample count required. Retained native OCCT B-Reps are transformed as copies. The result is transient and is not persisted in the document, assembly snapshot, or MCP state. A common volume must exceed **1e-6 mm³** to count as volumetric interference (numeric-noise cutoff, not a clearance tolerance); face/edge contact is excluded. At most 1,000 pair operations are allowed; larger assemblies report too complex before native geometry work. The result describes only this pose, not joint travel or continuous collision detection, and provides no clearance, contact-response, dynamics, gravity, or FEA guarantee. Geometry or graph errors return unavailable rather than a clear result. Overlap volume is reported in mm³.

**Documents, custom assemblies, and physical properties:** use the document-name field, **Save + download**, **Open**, and **Recover last saved** controls. Version 2 stores `mm` units, replayable history node IDs/parameters/queries/parents, component source histories, materials, grounded-root and joint-frame definitions, limits, drive targets, and undo/redo snapshots. A required SHA-256 integrity block covers every modeled persisted field, including undo/redo, while excluding only the schema version and integrity block. Its canonical JSON uses sorted keys and UTF-8, rejects duplicate keys and non-finite numbers, and normalizes integral finite floats to integers so browser JSON parsing does not change the semantic digest. The digest detects accidental corruption; it is not authentication and does not prove who created a file. Unknown schema fields and unsupported future versions are rejected rather than silently discarded.

Version 1 documents remain readable and migrate to version 2 without changing their logical model; a missing legacy `undo_redo` block is treated as version 1 with empty stacks. Open uploads the original bounded JSON bytes so malformed, truncated, duplicate-key, or checksum-invalid input is rejected before the active document changes. `GET /api/document` remains a read-only serialization endpoint; explicit Save uses `POST /api/document/save`, writes the validated version 2 document atomically, and downloads that exact response. The server never accepts a user-supplied filesystem path.

Explicit Save keeps one local last-saved backup on this device, separate from locale preferences and independent of the browser origin or server port. Its file is `last-saved-document.cadworkbench.json` beside `preferences.json` in the application-data directory. Open does not replace it, and there is no autosave, backup history, network backup, or silent recovery. A truncated or invalid import leaves both the active model and backup unchanged and offers **Recover last saved**; recovery validates and replays the stored candidate before replacing the active model and never overwrites that backup. Documents are limited to 16 MiB, 1,000 history nodes per history, 100 components, and 200 joints.

Capture the current modeled part to ground the first assembly component, then select an existing parent and a joint kind to add later parts. Component histories and per-part materials persist; **Clear assembly** removes only assembly state and keeps the modeling history. The toolbar joint examples are explicitly labeled demos. Drive the selected joint from the Assembly panel.

Mass and geometric centroid are reported only when the solid is retained as a native OCCT B-Rep and OCCT volume properties succeed. USD-derived geometry that would require approximate face reconstruction reports properties as unavailable; no bounding-box center is substituted. Mass uses homogeneous per-part density (`kg/m³ × mm³ / 1e9`); assembly volume and mass are additive across components, without overlap subtraction. Assembly COM transforms each part centroid through its current rigid pose and mass-weights the results. This is a static mass/COM calculation, not contact dynamics, collision response, gravity simulation, or FEA.

**Work features** (usable): world XY/XZ/YZ planes; offset from current plane or a picked face; plane from 3 points; plane from axis + point; midplane; world X/Y/Z axes; axis from 2 points; axis from 2 planes; axis from a picked edge; origin; XYZ point; midpoint; axis ∩ plane.

**Sketch** lives on the current work plane. New sketch is a replay node (keeps the solid so Project Edges can see the part). Line / circle / **closed spline** / **projected body edges**. Because the sketch is a history node, the left-hand list is labeled **時間軸**. Failed replay keeps the last-good body.

**Press/Pull workflow:** choose Press/Pull to open the pending tool, select a visible face, enter a signed distance in mm, then explicitly Apply (or press Enter in the form). Positive distance grows outward; negative distance cuts inward. The distance starts blank; Apply stays disabled until a valid face and finite non-zero distance of at least `1e-6 mm` are present. Cancel or Escape closes the pending tool without changing geometry or history. An existing valid face selection may be retained when opening the tool. Face edits are unavailable while an assembly is displayed. The interactive API requires an explicit distance and face query/selection; it does not use the legacy history default distance.

**Chamfer** equal-distance on own vertical edges (or picked edge ids); Fusion `chamferFeatures` stand-in via `safe.chamfer_*`.

This remains a work-in-progress modeling and open-chain assembly workbench, not a Fusion 360 or Onshape equivalent. It has no Fusion-style feature tree, contact/collision, PhysX force dynamics, FEA, SURFACE/MESH/sheet metal/CAM/drawings, or `remove_fillet` button.

UI gate: wrapped API only + `harness.py` green + `viewer.py --check` green.

## Workbench localization and optional UI modules

The workbench language selector switches between English (`en`) and Traditional Chinese (`zh-TW`). Initial locale priority is a valid application preference, a valid `cadworkbench.locale` browser storage value, then the browser language (`zh*` selects Traditional Chinese; other languages select English). The server persists only `{"locale":"en"}` or `{"locale":"zh-TW"}` in `~/Library/Application Support/3D Modeling Tool/preferences.json` on macOS; Linux uses `$XDG_CONFIG_HOME/3D Modeling Tool/preferences.json` or `~/.config/3D Modeling Tool/preferences.json`. Malformed or unavailable preferences fall back without blocking the page. Locale changes update only explicitly marked text/attributes and the document title; they do not reload or mutate the model document, user names, field values, selection, or camera state.

`/static/ui-i18n.js` is a dependency-free classic script loaded synchronously before the workbench module. Its `window.WorkbenchUI` API provides `getLocale()`, `setLocale("en" | "zh-TW")`, `t("namespace.key", params)`, `registerMessages(namespace, { en, "zh-TW" })`, and `applyTranslations(root)`. Safe ASCII camelCase namespaces/message-key segments are accepted, and message keys may contain dot-separated segments. Messages use `data-i18n` on leaf spans and `data-i18n-title`, `data-i18n-placeholder`, `data-i18n-aria-label`, or `data-i18n-option` for attributes and options. Interpolation returns plain text; render user values with `textContent` or an appropriate attribute, never `innerHTML`. Locale changes dispatch `workbench:languagechange` with `{ locale }`; dynamically created UI should keep stable message keys and literal user content in interpolation parameters rather than translating names or IDs.

The index includes empty `#help-panel-host` and `#assistant-panel-host` extension points and a `<!-- workbench-modules -->` marker. `viewer.py` inserts `defer` scripts there, in guide-then-assistant order, only when the corresponding regular files exist under `scripts/phase1/static/`. The aliases are `/guide.js` and `/assistant.js`; `/static/` serves confined JS, CSS, and JSON assets only. Root-rendering integrations can call `_inject_optional_modules` to prepare the locale bootstrap and optional module scripts together. Optional modules should load at this marker after WorkbenchUI is available; no module stubs or guide/assistant logic are bundled by the localization layer.

After a push, run `scripts/cleanup-worktrees.sh` so sibling `3d_modeling_tool-*` worktrees do not stay under `~/Documents`. Future edits: worktree under `/tmp`, or delete the worktree before finishing. Only `~/Documents/3d_modeling_tool` may remain.

## Form core (script API)

A "T-spline body" (form) here is an editable polygon control cage evaluated as a
Catmull-Clark subdivision limit surface with sharp-crease rules. T-splines with
no T-junctions correspond to uniform bicubic B-spline / Catmull-Clark surfaces;
this is not Autodesk T-spline T-junction or local-refinement parity. Insert Point
splits an edge and produces n-gon adjacent faces, not T-junction refinement.

`scripts.phase4.tspline` is pure Python, with no OCCT dependency. Cage definitions
contain `vertices`, `faces`, sorted `creases`, sorted `frozen`, and `finished`.
Creation functions return a cage; `form_modify(cage, command, **params)` returns
an independent cage or raises `TSplineError`, leaving its input unchanged.
Selections use zero-based vertex/face indices and edges `[a, b]`. `form_finish`
locks modification until `form_edit` reopens the cage. Frozen vertices cannot be
moved. Interpolate can write its residual into an optional `report` dictionary.

`display_mesh` uses level 2 by default, or level 1 for large cages to stay below
approximately 60,000 triangles. `stats` uses a denser level-4 limit-projected
mesh for area/volume estimates; open cages have `limit_volume: null`.
`form_to_brep(cage, converter=safe.tspline_patches_to_solid)` samples level-4,
17-by-17 limit-projected grids and constructs a native OCCT solid with one spline face per
cage face for all-quad cages. If any face is not a quad, conversion first applies
one Catmull-Clark level to the entire cage; the B-rep face count then equals the
sum of the original polygon side counts. This refinement does not change the
persistent cage. Open forms cannot be converted to solids.

The conversion fits uniform interpolating bicubic splines through the limit
samples, including shared boundary samples. This reproduces regular bicubic
regions and approximates extraordinary vertices and crease endpoints; it is
not an exact symbolic subdivision-surface representation. Conversion accuracy
tests compare native solid volume to independently evaluated level-6/7/8
limit-projected meshes, require the final reference change below 0.01%, and
bound conversion volume error below 0.1%. The coarser display/statistics meshes
are not accuracy references.

Match, Pull, and B-rep-face conversion take injected samplers/projectors; the
native implementations are `safe.edge_polyline`, `safe.closest_points_on_body`,
and `safe.face_uv_grid`. UV face sampling covers the UV bounding rectangle, not
the trimmed face interior.

Forms are replay-derived history definitions and participate in undo/redo,
save/open, and saved-document recovery. `POST /api/form` accepts
`{"action":"apply","op":"form_box","params":{}}` (and the other form ops),
or `{"action":"select","form_id":"n2","filter":"tspline_body"}`.
Selection rejects solid-body ids. Payloads expose `forms` and `active_form_id`;
form selection is transient, not a history edit. Form-to-B-rep adds a new native
solid without replacing existing solid bodies and removes the converted form.
Adding a sketch while forms exist preserves their history. Creating an ordinary
non-`new_body` solid replaces the whole model, dropping form nodes while retaining
work features.

The bilingual Form toolbar provides Create, Modify, Convert, Finish, and Reopen
actions. Choose a command and edit its prefilled parameters in the Form panel,
then Apply. Vectors and polylines use JSON; edges use `a-b, c-d`; vertex/face IDs
use comma-separated integers. Blank sketch profiles use the latest sketch;
without a sketch, explicit example profiles are prefilled. Boundary operations
need open forms and matching boundary IDs; Thicken needs an open form, while
conversion to a solid needs a closed form. Defaults derive element IDs from the
active cage, but topology-dependent operations may require different selections.
The purple limit surface is overlaid with a cream cage, orange crease edges,
and red frozen vertices. Click cage points to toggle vertex IDs (blue).
Enable **T-Spline Bodies** to ignore solid picks and select only forms.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/fusion-design-composition.md` — Design workspace → tabs → panels → commands → feature/sketch objects; gap table vs viewer  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
