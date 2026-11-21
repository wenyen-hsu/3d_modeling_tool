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

### Document parameters

Open **Timeline → Parameters**. Add named numeric values or equations, such as `width = 20` and `height = width / 2`, and select a unit (mm, deg, or unitless). Use those names in sketch dimensions or scalar model parameters. Existing sketch-local names take precedence within their sketch. Model parameter rows show the feature ID, current expression, evaluated value, and unit.

Use **Apply** to commit individual table edits or **Compute All** to commit staged user and model parameter edits together and replay the complete timeline. A failed calculation keeps the last valid geometry and parameters. Assembly component captures remain independent snapshots; Compute All re-evaluates their relationships without replacing the captures. Parameter edits participate in Undo/Redo and native document Save/Open.

In **Parameters → Configurations**, start from **Default** and enter the desired user and text parameter expressions without clicking **Apply**. Enter a unique configuration ID and click **Add Configuration** to save the table as a named snapshot. This leaves the current model and Default values unchanged. Choose a configuration from **Active configuration** to replay the same timeline with its saved values, or choose **Default** to restore the original table.

To edit named configurations, open **Configuration parameter columns** and choose an existing numeric user parameter shared by the variants, or choose a timeline feature and one of its scalar parameters. Enter the expression for each variant and click **Apply column**. A blank feature cell inherits the timeline's default expression. A column edit only commits if all affected configurations can replay. Creation, switching, and column edits support Undo/Redo, and the configuration values and active choice are saved with the document.

In **Configuration aspects**, select a named configuration and save its suppressed features, hidden bodies, asset IDs and custom properties. Suppression replays eligible modifiers and explicit new-body features; it rejects an edit if the resulting timeline cannot replay. Hiding a body leaves its geometry intact. A material supplies the density used in the active part's mass readout; a solid-color appearance changes the part view. Create a rule with `"process":"configuration"` to reuse these model changes across configurations, e.g. `{"process":"configuration","suppressed":["n3"],"hidden":["n4"],"material_id":"MAT-AL","appearance_id":"AP-BLUE"}`. Assign it by its rule ID. Sheet-metal and plastic process parameters are saved metadata; no bend, flat-pattern, or plastic feature commands are generated. Captured assembly components are unchanged.

In **Theme Tables**, save variants under a reusable table ID and assign them with a map such as `{"Finish":"AL"}`. A variant can supply `suppressed` and `hidden` ID lists, `material_id`, `appearance_id`, `rule_id` and `properties`. Suppression and visibility selections accumulate across themes, the configuration rule and the row. For assets and properties, the row overrides the rule and theme, and the rule overrides the theme; competing assignments from separate tables are rejected. Assets, theme assignments and properties are local to the document; they round-trip through Save/Open and participate in Undo/Redo.

Text parameters are literal strings. With a sketch present, add a sketch label with a template such as `Part: ${PART_CODE}` and a position in the sketch plane. Labels don't change profiles or solids. **Import/Export CSV** exchanges user and text definitions using UTF-8 columns `name,type,unit,expression`. Import updates matching names only when their types and units agree, and rejects duplicate names in a file.

## Workbench localization and optional UI modules

The workbench language selector switches between English (`en`) and Traditional Chinese (`zh-TW`). Initial locale priority is a valid application preference, a valid `cadworkbench.locale` browser storage value, then the browser language (`zh*` selects Traditional Chinese; other languages select English). The server persists only `{"locale":"en"}` or `{"locale":"zh-TW"}` in `~/Library/Application Support/3D Modeling Tool/preferences.json` on macOS; Linux uses `$XDG_CONFIG_HOME/3D Modeling Tool/preferences.json` or `~/.config/3D Modeling Tool/preferences.json`. Malformed or unavailable preferences fall back without blocking the page. Locale changes update only explicitly marked text/attributes and the document title; they do not reload or mutate the model document, user names, field values, selection, or camera state.

`/static/ui-i18n.js` is a dependency-free classic script loaded synchronously before the workbench module. Its `window.WorkbenchUI` API provides `getLocale()`, `setLocale("en" | "zh-TW")`, `t("namespace.key", params)`, `registerMessages(namespace, { en, "zh-TW" })`, and `applyTranslations(root)`. Safe ASCII camelCase namespaces/message-key segments are accepted, and message keys may contain dot-separated segments. Messages use `data-i18n` on leaf spans and `data-i18n-title`, `data-i18n-placeholder`, `data-i18n-aria-label`, or `data-i18n-option` for attributes and options. Interpolation returns plain text; render user values with `textContent` or an appropriate attribute, never `innerHTML`. Locale changes dispatch `workbench:languagechange` with `{ locale }`; dynamically created UI should keep stable message keys and literal user content in interpolation parameters rather than translating names or IDs.

The index includes empty `#help-panel-host` and `#assistant-panel-host` extension points and a `<!-- workbench-modules -->` marker. `viewer.py` inserts `defer` scripts there, in guide-then-assistant order, only when the corresponding regular files exist under `scripts/phase1/static/`. The aliases are `/guide.js` and `/assistant.js`; `/static/` serves confined JS, CSS, and JSON assets only. Root-rendering integrations can call `_inject_optional_modules` to prepare the locale bootstrap and optional module scripts together. Optional modules should load at this marker after WorkbenchUI is available; no module stubs or guide/assistant logic are bundled by the localization layer.

After a push, run `scripts/cleanup-worktrees.sh` so sibling `3d_modeling_tool-*` worktrees do not stay under `~/Documents`. Future edits: worktree under `/tmp`, or delete the worktree before finishing. Only `~/Documents/3d_modeling_tool` may remain.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/fusion-design-composition.md` — Design workspace → tabs → panels → commands → feature/sketch objects; gap table vs viewer  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
