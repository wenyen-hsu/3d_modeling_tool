# Usage

Start here: `docs/project-plan.md`. Phase 0–5 are in. Solids still go through `scripts/phase0/safe.py` only. **Do not switch the kernel.**

Local read-only MCP client setup (English and 繁體中文): [`docs/local-mcp.md`](docs/local-mcp.md).

## Safe script API

`scripts/phase0/safe.py`

Its binary Boolean wrappers operate on supplied solids. The viewer's selected-body SO-006 workflow is described below; kernel API support alone is not interactive Combine support.

Tested: primitives, extrude (incl. oblique), unconstrained contour extrude, sketch-driven `extrude_contour` / `revolve_contour`, revolve, simple sweep, loft / loft_contours, hole, pattern_rectangular / pattern_circular, general boolean, symmetric union, true Mirror, own-body fillet / fillet-by-id, own-body chamfer / chamfer-by-id, recognized unfillet, replay_unfillet, shell both directions, planar cut, translate, Press/Pull (planar face offset), legacy axis-point and two-point midplane work features, world/2-point/2-plane/edge work axes, origin/xyz/midpoint/axis∩plane work points, tessellate with face/edge pick ids.

**Construction-plane scope (limited support, not blanket Fusion parity):** Eight editable construction-plane workflows support downstream sketches. Tangent and point-based Perpendicular accept smooth trimmed faces. Angle/Two Edges capture straight model edges; Three Points captures vertices. Along Path supports ordered curved model-edge chains and sketch line/spline/circle paths. Named/typed inputs remain available. Midplane requires named parallel planes. Post-offset and plane resize controls remain outside this scope. The legacy `plane_mid` point-bisector remains separate from the plane-to-plane `plane_midplane` operation.

The command families correspond to Autodesk's [construction tools overview](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-TOOLS.htm): [Offset Plane](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-OFFSET-PLANE.htm), [Plane At Angle](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-PLANE-AT-ANGLE.htm), [Tangent Plane](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-TANGENT-PLANE.htm), [Midplane](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-MIDPLANE.htm), [Perpendicular Plane](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-PLANE-TANGENT-TO-FACE-AT-POINT.htm), [Plane Through Two Edges](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-PLANE-THROUGH-TWO-EDGES.htm), [Plane Through Three Points](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-PLANE-THROUGH-THREE-POINTS.htm), and [Plane Along Path](https://help.autodesk.com/cloudhelp/ENU/Fusion-Model/files/SLD-CONSTRUCT-PLANE-ALONG-PATH.htm). These links describe the reference product; supported reference families above are narrower.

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

**Construction planes:** world XY/XZ/YZ references plus editable Offset Plane, Plane At Angle, Tangent Plane, Midplane, Perpendicular Plane, Plane Through Two Edges, Plane Through Three Points, and Plane Along Path history operations. Created planes have stable history-node references, can be selected for the next sketch, and are replayed from history. Sketch and linked sketch-feature replay resolve the source plane reference; `source_sketch_id`, body IDs, and `new_body` behavior remain history contracts.

Supported reference limits are explicit: Offset accepts named planes or a picked planar face. Tangent accepts any smooth face (including cone, sphere, torus, BSpline and plane) with a point on its trimmed surface. Perpendicular retains named-plane/legacy planar placement, and adds surface-point placement with an angle measured from surface U around the oriented normal; the resulting plane contains that normal. Typed points must be within 0.000001 mm of the face. Undefined normals/U tangents (poles, apices, degeneracies), points outside trims and ambiguous seam normals are rejected; smooth periodic seams are allowed. Viewport face hits are projected to the exact surface; **Use picked point** copies that point into editable XYZ fields. Sphere is available in Create and its radius is editable in history. Angle/Two Edges accept picked straight edges, named axes or typed endpoints; Angle requires the axis in its reference plane and Two Edges rejects skew/parallel lines. Three Points accepts picked vertices, coordinates or named points. Along Path retains its typed segment/named-axis behavior and adds the curved paths described below. The older `plane_mid` and `plane_axis_point` remain for compatibility; user-facing Midplane requires named parallel planes.

**Picked construction references:** click **Pick** for the desired slot, then click a model edge or
yellow vertex in the canvas. Vertex targets appear while a vertex slot is armed. Picking advances
to the next slot automatically. Each reference stores its own body ID and geometric query, so
switching active bodies between picks is allowed when the resulting geometry is valid. Use
**Clear picked references / use typed values** to return to typed/named inputs. Replays retain the
source-body history and re-resolve the references after dimension edits. Queries include normalized
vertex/endpoint positions within the source body bounds plus capture index/count guards. Replay
matches geometry, not just the old index: reordering is supported; missing/ambiguous matches,
count changes or missing bodies reject transactionally. These are not persistent kernel topology
names: non-affine geometry edits may conservatively require repicking. Distinct edges sharing
endpoints are no longer collapsed; formerly collapsed edges are appended to preserve old display IDs.

**Curved Along Path:** arm **Pick path**, then click one or more model edges in traversal order;
the slot keeps appending until Create/Update (Clear picks restarts the chain). All edges must belong
to one captured body. Lines, arcs/circles and BSpline edges are supported. Alternatively choose
**Sketch path**, select the earlier source sketch node, and enter ordered line/spline/circle IDs,
comma separated. Sketch references are live and retain their source history, even after creating a
new downstream sketch. Sketch splines interpolate the existing Catmull–Rom samples as OCCT BSplines,
not an exact conversion of the Catmull–Rom representation. Circles are exact closed OCCT paths.

Chains are auto-oriented and built into OCCT wires. The first edge uses its native parameter
direction unless reversal is needed to connect the next edge; a closed circle starts at its native
seam. Disconnected/out-of-order chains, duplicate
edges and branched endpoint junctions reject (connection tolerance 1e-7 mm). Station distance is
arc length from the start; fraction is total arc-length proportion. Values outside [0, length] or
[0, 1] reject without clamping. Closed paths allow both endpoints; at a G1-discontinuous corner,
the outgoing segment supplies the tangent (including the closed seam). Target mode finds the
nearest projection at any distance; distinct stations tied within 1e-7 mm reject. Shared junction
and closed-seam duplicates represent one station, not a tie. A target on a circle's axis rejects
when that circle supplies the nearest tied points.
The plane normal is the unit tangent. Its X direction is world Z projected perpendicular to that
tangent; when |tangent·Z| > .999, world X is projected instead. Legacy typed segment/named-axis
frames remain unchanged. New captured queries normalize against exact BRep bounds rather than the
mesh-expanded viewport box. Curved-edge queries include parameter samples to distinguish
curves sharing endpoints; non-affine topology/geometry changes can conservatively require repicking.

**Other work features:** world X/Y/Z axes; axis from 2 points; axis from 2 planes; axis from a picked edge; origin; XYZ point; midpoint; axis ∩ plane.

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

## Construction-plane browser acceptance

The optional Python Playwright runner drives the integrated viewer's real controls, not application
helpers. Install the pinned dev dependency in the existing app environment:

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
# Use installed Chrome (the tested Linux command):
PATH="/home/ubuntu/.local/share/nodejs/node-v22.23.5-linux-x64/bin:$PATH" \
  .venv/bin/python scripts/phase1/test_construction_planes_app.py \
  --browser-executable "$(command -v google-chrome)" \
  --out "$HOME/construction-plane-acceptance" --source-checks
# Alternatively install Playwright's bundled browser, then omit --browser-executable:
.venv/bin/python -m playwright install chromium
```

By default this starts `scripts/phase1/viewer.py --no-open` on a free loopback port with a temporary
`HOME`, `XDG_CONFIG_HOME`, and `APPDATA`, and terminates the process/removes that profile on exit.
The browser uses a fresh context, not your Chrome profile. `--app-root`, `--python`, and `--headed`
are available. Never attach this suite to an instance holding user documents: resets and explicit
saves are destructive, including replacement of the last-saved recovery backup. An existing app
must be a dedicated disposable instance with an already-isolated app-data directory:

```sh
.venv/bin/python scripts/phase1/test_construction_planes_app.py \
  --base-url http://127.0.0.1:8765 --allow-reset \
  --browser-executable "$(command -v google-chrome)" --out "$HOME/plane-target-results"
.venv/bin/python scripts/phase1/test_construction_planes_app_runner.py  # pure CLI/snapshot checks
```

Non-loopback URLs additionally require `--allow-remote`. `--revision SHA` for an external target is
recorded as **supplied/unverified**; the API cannot confirm its server revision. Spawned targets
record the app checkout SHA and dirty flag, alongside the harness hash, OS/Python, and browser version.

`--out` receives `report.json`, downloaded `.cadworkbench.json` fixtures with SHA-256 provenance,
failure screenshots, and server/source-check logs. Any failure or unrun required case exits nonzero.
The eight plane cases create/edit/select-next/sketch/closed-spline/extrude/save/Open/Recover via UI;
HTTP is explicitly labeled **fixture setup/body/face/edge selection** or **read-only assertion**,
not canvas-picking evidence. Persistence compares the full serialized document plus canonical
history, geometry, work features, active body, selection and undo/redo availability; no timestamps
or model fields in that projection are stripped. Rejection checks compare the complete session and
document, not the persistence projection.

Evidence tiers are separate: **browser-integrated** (this runner), **source** (existing suites via
`--source-checks`), and **native Mac** (not claimed here). Source mode runs the existing construction
planes, cumulative modeling, document recovery, phase-0 harness, `viewer.py --check`, and Node i18n
suites; it records each command, exit code and log. Representative revolve replay remains covered
by `test_rotated_plane_sketch_extrude_and_revolve_replay` in the source construction suite, not by
browser revolve geometry. Six additional face cases build a sphere, a BSpline loft, and a sloped
sketch-revolved cone through UI, canvas-pick a face, use the picked point, and exercise Tangent and
Perpendicular through downstream recompute and Save/Open/Recover. Their canvas targets are computed
from read-only mesh snapshots in the default camera view, not injected browser helpers. These cases
provide face-picking evidence; legacy safety fixtures still use HTTP selections. Four `picked-*` browser cases create
a box through UI, canvas-pick all construction slots, build a dependent sketch/solid, edit the
source box length in history, and assert rigid recomputation plus UI Save/Open/Recover.
Three `path-*` cases additionally cover a canvas-picked cylinder circle, a two-edge chain, and a
UI-created sketch spline path. They edit fraction, distance and the upstream source (including the
source sketch's plane), assert downstream rigid recomputation, and exercise UI Save/Open/Recover.
The runner's unsupported-case list is empty; this is not a claim of arbitrary Fusion parity.

Final clean-commit verification on this environment:

```sh
PATH="$HOME/.local/share/nodejs/node-v22.23.5-linux-x64/bin:$PATH" \
  .venv/bin/python scripts/phase1/test_construction_planes_app.py \
  --browser-executable "$HOME/.local/bin/google-chrome" --source-checks --out "$HOME/cp-final-$(git rev-parse --short HEAD)"
.venv/bin/python scripts/phase1/test_construction_planes_app_runner.py
```

Loft history exposes its existing `sections` parameter as JSON XYZ rings (`null` restores the
default sections). The curved-face fixture uses three equal square sections with a lateral bulge
in the middle, producing genuinely curved BSpline side faces rather than the default planar sides.

## Plans

`docs/project-plan.md`  
`docs/next-plan.md`  
`docs/fusion-design-composition.md` — Design workspace → tabs → panels → commands → feature/sketch objects; gap table vs viewer  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
