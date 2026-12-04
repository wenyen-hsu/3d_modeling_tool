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

**Create / Modify (solid-body cohort):** Loft (ThruSections), Hole (oriented cylinder cut), rectangular, circular, and Path Pattern, Mirror, and Chamfer. The whole-solid Pattern and Mirror commands operate on the active body; they do not pattern holes, features, faces, or sketch geometry. The UI defaults to separate live bodies; legacy rectangular/circular pattern history without a `result_mode` retains fused-composite behavior. Mirror supports a user plane and separate, reflected-only, or fused results.

Pattern counts include the unchanged seed and are limited to 100 total instances. Rectangular patterns accept two arbitrary directions and signed spacing. Circular patterns accept signed spans from -360° to 360°; full circles omit the duplicate endpoint. Pattern on Path retains the original `path_start`/`path_end` segment behavior when `path_source` is omitted or `segment`. These whole-solid commands do not claim full Fusion command parity.

**Linked Pattern on Path:** `pattern_path` also accepts `path_source="edge"` with an earlier live `path_body_id` and `path_edge_ref`, or `path_source="sketch"` with an earlier `path_sketch_id` and `path_curve_ref`. Use **Capture path edge**, then click an edge on any visible body to capture its native geometric fingerprint, not a volatile edge index. This stores only the path reference: the active seed body and model selection remain unchanged. Lines, circles/arcs and BSpline body edges are sampled through native OCCT `BRepAdaptor_CompCurve` / `GCPnts_AbscissaPoint` at equal arc lengths. Changed, missing or ambiguous fingerprints reject rather than silently selecting a nearby edge. Linked paths require retained native OCCT source/seed bodies; reconstructed USD faces are not substituted. Sketch references address a circle ID, ordered comma-separated connected line IDs (a polyline), or a spline ID. Sketch splines follow their existing sampled Catmull–Rom display polyline, not an invented exact BSpline. Sketch geometry remains construction input; no profile is extruded or body added for the path.

`path_fraction` in (0,1] trims the traversed fraction of total arc length; `reverse` starts at the opposite end. Count includes the unchanged seed at the chosen start; copies retain the seed's initial offset from that start, so place the seed reference point there when exact path placement is desired. `orientation="identical"` translates only. `path_direction` additionally applies the shortest rotation from the starting tangent to each station tangent, about the path start before translation (banking modes are described below). A radius-20 XY circle trimmed to fraction 0.25 yields stations at 0/45/90 degrees for count 3, with rotations 0/45/90 degrees in path-direction mode. Closed curves include the end station even if it coincides with the start. Segment/linked sources, references, orientation, reverse and fraction are timeline-editable and survive save/reopen/undo/redo. Disconnected curve chains, branch choices, automatic topology retargeting remain unsupported; assembly display still blocks pattern commands.

Sketch arc IDs in either three-point or center-start-end mode are also valid linked paths, including mirrored arcs. They retain exact analytic geometry on the sketch work plane and share arc-length sampling, reverse/partial traversal, orientation and banking with body-edge paths. A radius-20 quarter arc gives stations at 0/45/90 degrees for count 3 without trimming a full circle.

For an exactly opposite tangent, the starting curvature binormal chooses the rotation axis, with a deterministic perpendicular fallback for a straight/undefined curvature. At polyline corners OCCT supplies a one-sided tangent; smooth transport/filleting is not inferred. The panel's active-body readout shows which solid will be copied.

**Sketch Mirror / Rectangular Pattern / Circular Pattern:** separate sketch-toolbar commands operate on selected entity IDs in the active sketch (points, lines, circles and spline control geometry; projected entities are not directly copied). Opening/canceling their EN/zh-TW panel does not edit the document. Mirror keeps the source and adds the solver's point-pair `symmetry` relations plus equal-radius relations for circles. Choose an existing sketch axis line, or supply two UV axis points; the latter creates a fixed auxiliary construction axis excluded from profiles. A zero-length axis rejects. Existing axis lines retain their normal solver freedom unless constrained/fixed by the user. Dragging a source point or editing driving constraints solves the mirrored geometry, rather than baking a one-off reflection.

Rectangular sketch patterns accept `count_u`/`count_v` (including the seed), normalized 2D `dir_u`/`dir_v`, and signed `spacing_u`/`spacing_v`. Circular sketch patterns accept `count`, UV `center` and signed `angle_deg` in [-360,360] excluding zero; full circles omit the duplicate endpoint. An entity's reference center coincident with the pattern center rejects. Both commands add solver-backed point transforms and equal-radius relations, so source dragging/driving dimensions remain associated. `suppressed` lists omitted copy indices, with seed index 0 reserved and rectangular indices `v*count_u+u`. Counts must be integers 1–100, with at most 100 total instances and 200 copied control points per group.

Groups persist inside the sketch node's `patterns` parameters, with deterministic generated entity/relation IDs. Reopen the sketch pattern panel and choose a saved group to edit its source IDs, axis/center, counts, spacing, directions, angle or suppression. The API equivalents are `/api/sketch` actions `mirror`, `pattern_rect`, `pattern_circ` with `params`, or `update_pattern` with group `id` and partial `params`. Generated relations are edited through their group, not individually. Save/reopen/undo/redo preserve the groups and solver relations; edits rebuild downstream sketch features transactionally. Native region extrusion/revolution is described below; suppressed instances produce no profile. Copying arbitrary source constraints, automatic dependency retargeting and sketch sheet-metal behavior remain outside this bounded implementation. This does not claim full sketch/Fusion parity.

**Multi-region sketch profiles:** native OCCT planar splitting decomposes solved, non-construction line segments, circles, three-point arcs and Catmull–Rom splines into bounded atomic face regions. Intersections split overlapping shapes into individually selectable regions; two 10×10 squares at X=0/5 give three 50 mm² regions. Nested loops produce annular faces with exact holes; inner disks are also selectable but unselected by default, with alternating nested islands selected. Thus a 10×10 square with a radius-2 inner circle extrudes by default to 100−4π mm³ at unit depth. A three-square 4×4 sketch pattern at spacing 6 extruded 2 yields three bodies totaling 96 mm³. Mirrored/patterned lines and curves participate normally.

Sketch Extrude/Revolve open an EN/zh-TW multi-select region picker; the same picker is available in feature timeline fields and the Sketch regions button. Region tooltips identify their stable IDs and UV centroids. API parameters are `region_ids` (nonempty distinct IDs, or omitted/null for the default regions), `distance` or `angle_deg`, and `result_mode="separate"|"fused"`. Disjoint selected regions create separate exact native bodies; fused groups all results into one body, which can contain disconnected solids rather than inventing connecting material. Extrusion's existing cut/join operation still modifies its target body and requires connected joins. Revolve supports signed nonzero spans through ±360° and the existing construction-axis reference.

Region IDs fingerprint source-entity boundaries, preserving selections across dimension/point edits that retain the boundary topology, save/reopen and undo/redo. Boundary incidence distinguishes equal-provenance regions; remaining ambiguities additionally use geometric fingerprints; split/merge edits that invalidate an explicit selection reject rather than silently retargeting it. No full topological naming guarantee is claimed. Open/dangling contours, zero-area profiles, empty or stale selections and failed native sweeps reject transactionally, preserving the previous document, selection and saved native bytes. Regions require OCCT and have a 2000 native-curve-segment budget.

Splines use exact piecewise cubic Bézier equivalents of the sketch's Catmull–Rom definition, not display-polyline approximations. Analytic arcs can be defined with sketch `arcs[id]={"points":[start_id,middle_id,end_id]}` or the `/api/sketch` `arc` action using three existing solved point IDs; arcs are rendered, pickable and patternable. Their control points use existing point constraints; dedicated analytic arc constraint/creation tools are not added. Construction lines and projected display helpers do not become profiles. This is native planar region support, not general nonplanar or sheet-metal region modeling.

**Feature pattern (bounded native tool replay):** `pattern_feature` accepts `seed_feature_id` referencing an earlier same-body hole, cut/join `extrude` or `sketch_extrude`, Press/Pull, fillet or chamfer. Legacy `seed_hole_id` remains supported; conflicting IDs reject. Ordinary new-body extrusions are not feature seeds. Cut/join rectangular extrusion seeds use `operation="cut"|"join"`, `size_xy`, `origin` (profile centre), `direction`, and `distance`; sketch extrusion seeds use the same operation with their solved profile/plane. These operations preserve the active body ID, rather than replacing the document or adding a body. The panel filters eligible seeds by type and offers linear, rectangular, circular and path layouts; seed IDs, layout and layout parameters are timeline-editable and survive save/reopen/undo/redo. Assembly display blocks feature patterns.

Feature layouts reuse whole-solid station transforms: linear count/spacing/direction; rectangular count_u/count_v, spacing_u/spacing_v and dir_u/dir_v; circular count/angle_deg and axis_origin/axis_dir; or the segment/edge/sketch linked path, reverse/fraction and tangent orientation parameters above. Counts include the already-applied seed (1–100 total); instances do not create live bodies. The path start is a reference, not an instruction to relocate the seed.

`adjust` re-evaluates each hole extent or Press/Pull face on the current body and rebuilds fillets/chamfers on each instance's edges. Fixed-profile, fixed-distance extrusion tools have no variable termination reference, so their adjust and identical results coincide. `identical` rigidly copies the native seed extrusion/Press/Pull tool, or the seed fillet/chamfer's exact removed/added material tool. Hole instances accept the existing `distance` extent, precise `blind` depth, `through` body, and planar `to_object` target_point/target_normal. Identical holes retain the seed cylinder and anchor it to each local entry for through/To Object extents; adjust re-evaluates the local termination. The wedge z_top=10+0.1x, bottom z=0, stations x=0/20/40 still give adjust depths 10/12/14 mm and identical depths 10/10/10 mm.

Both compute modes require unique transformed edge fingerprints for every fillet/chamfer instance; neither falls back to a nearest edge or transient edge index. Missing, ambiguous, consumed or stale edges reject with the failing instance number, restoring the entire previous document, selection and geometry. Cut tools with no material effect and disconnected joins also reject. The EN/zh-TW panel uses generic tool-compute labels, not hole-depth labels. Native OCCT B-Reps are required. The underlying hole tool still only supports planar To Object targets: curved/face-linked targets are not invented here. Arbitrary other feature types, suppression, automatic topology retargeting and optimized topology comparison remain unsupported. `optimized` and unknown modes reject explicitly; this is not full Fusion parity.

**Construction Geometry Pattern:** `pattern_construction` defaults to the legacy linear layout when `layout` is absent and references an existing named construction item with `seed_kind` (`plane`, `axis`, or `point`) and `seed_ref`. It translates copies at `i * spacing` for `count` 1–100 including the unchanged seed. Spacing is a finite signed number. An omitted/null `direction` defaults to the seed plane's normal, the seed axis's direction, or +X for points; custom directions are normalized and must be finite and nonzero even for count 1. A z=0 plane with count 3 and spacing 5 produces the seed plus z=5 and z=10 planes. Orientations and the current work feature stay unchanged. Copies have deterministic `construction-<feature hash>-<instance>` names usable as downstream construction references. The panel and timeline support editing, save/reopen and undo/redo; no active solid is required, but assembly display blocks the command. These are construction definitions and viewport helpers only: no sketch curves/profiles are copied or inferred, no solid is created, and the body set, volumes and topology are unaffected.

Construction `layout="circular"` uses `axis_origin`/`axis_dir` or an earlier named construction `axis_ref`, `count` including the seed, and signed `angle_deg` in [-360,360] excluding zero. Full circles omit the duplicate endpoint. Points rotate in position; plane origins, normals and X directions, and axis origins/directions rotate together. A point at (10,0,0), or a +X-normal plane through it, gives four stations at 0/90/180/270 degrees around Z. A zero axis is rejected even for count one.

Construction `layout="path"` reuses the segment, stable body-edge and sketch-curve sources of Pattern On Path above, with equal native arc-length stations, `reverse`, `path_fraction`, and `orientation="identical"|"path_direction"`. Origins retain the seed's offset from the chosen path start; keep orientation translates definitions without rotating their basis, while follow orientation applies the tangent-relative rotation. A point at (20,0,0) on an XY radius-20 quarter circle yields (20,0,0), (14.142136,14.142136,0), (0,20,0); a following plane's normal rotates 0/45/90 degrees. Linked sketch inputs remain available when creating downstream sketches on generated planes. Circular/path transforms require OCCT but never construct or copy a solid or sketch entity. Layout, axis reference, source references and traversal parameters are editable, reopenable and undoable; generated IDs remain tied to the pattern node and instance. Invalid axes/spans, coincident segments or stale path references reject transactionally, preserving construction definitions, document/selection and saved native bytes. The EN/zh-TW panel offers all three layouts; rectangle layouts and automatic edge retargeting remain unsupported.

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

**External references:** Publish a source ID in a modeled document, then save. In a destination assembly with a grounded root, pick that saved Workbench JSON. External Component and Insert Component reference the active or specified solid body; Insert Derive requires an explicit source body ID. Enter a rest-world XYZ placement in mm and an optional existing parent. Links save the source document ID, selected body ID, revision digest, and replayable geometry. Refresh accepts an updated copy of the same source with the same body ID; Break link retains the cached snapshot. There is no background polling or source writeback, and sketches, construction objects, or complete external assembly trees cannot be derived.

**Fastener Stack Analysis:** Select a native cylindrical shank, its nominal diameter, and the captured plate/washer components. The report uses current assembly transforms to check compatible coaxial through-bores and contiguous axial intervals and reports shank exposure. It does not validate threads, fit tolerances, seating forces, or supplier parts.

**Texture Extrude:** Add a faceted, closed relief along +Z on an active axis-aligned native rectangular box. Supply a rectangular 2–16 × 2–16 grid of heights in mm, or an opaque PNG of that size scaled from 0.001 mm to the specified white height. The lower-left model XY corner uses the first sample in the first row. The base, added and total volumes are reported separately; history stores the height samples, not the image file. Arbitrary mesh or selected-face displacement is not supported.

**Sampled joint interference (read-only):** the Assembly panel can check an explicitly selected prismatic (Slider) or revolute joint across its authored finite lower/upper limits. `POST /api/assembly` with `{"action":"check_interference","joint":"...","samples":21}` samples both endpoints and evenly spaced intermediate poses; `samples` must be an integer from 2 through 101 (default 21). Equal limits evaluate one unique pose. Slider coordinates and reported overlap volumes use mm and mm³; revolute coordinates use degrees. Every unordered component pair, including parent/child, is checked with retained native OCCT B-Reps only. Non-native/invalid geometry or a failed OCCT operation makes the whole result unavailable; it is never reported as clear. The conservative budget is at most 1,000 sampled-pose/component-pair operations. A common volume must exceed **1e-6 mm³** to count as volumetric interference; this is a numeric-noise cutoff, not a clearance tolerance. The result reports first and maximum sampled overlap coordinates/volumes per affected pair and is not persisted in the document, assembly snapshot, or MCP state. This is sampled detection only: overlaps between sample poses may be missed, and face/edge contact is excluded. It does not add contact response, dynamics, gravity, or FEA, and it is not continuous collision detection or a clearance guarantee.

**Static current-pose interference (read-only):** the Assembly panel's **Check current pose** action calls `POST /api/assembly` with `{"action":"check_static_interference"}`. It validates the built assembly graph and checks every unordered component pair, including parent/child pairs, at the stored current part poses; all valid built joint kinds are included, with no selected joint, authored limits, or sample count required. Retained native OCCT B-Reps are transformed as copies. The result is transient and is not persisted in the document, assembly snapshot, or MCP state. A common volume must exceed **1e-6 mm³** to count as volumetric interference (numeric-noise cutoff, not a clearance tolerance); face/edge contact is excluded. At most 1,000 pair operations are allowed; larger assemblies report too complex before native geometry work. The result describes only this pose, not joint travel or continuous collision detection, and provides no clearance, contact-response, dynamics, gravity, or FEA guarantee. Geometry or graph errors return unavailable rather than a clear result. Overlap volume is reported in mm³.

**Documents, custom assemblies, and physical properties:** use the document-name field, **Save + download**, **Open**, and **Recover last saved** controls. Version 2 stores `mm` units, replayable history node IDs/parameters/queries/parents, component source histories, materials, grounded-root and joint-frame definitions, limits, drive targets, and undo/redo snapshots. A required SHA-256 integrity block covers every modeled persisted field, including undo/redo, while excluding only the schema version and integrity block. Its canonical JSON uses sorted keys and UTF-8, rejects duplicate keys and non-finite numbers, and normalizes integral finite floats to integers so browser JSON parsing does not change the semantic digest. The digest detects accidental corruption; it is not authentication and does not prove who created a file. Unknown schema fields and unsupported future versions are rejected rather than silently discarded.

Version 1 documents remain readable and migrate to version 2 without changing their logical model; a missing legacy `undo_redo` block is treated as version 1 with empty stacks. Open uploads the original bounded JSON bytes so malformed, truncated, duplicate-key, or checksum-invalid input is rejected before the active document changes. `GET /api/document` remains a read-only serialization endpoint; explicit Save uses `POST /api/document/save`, writes the validated version 2 document atomically, and downloads that exact response. The server never accepts a user-supplied filesystem path.

Explicit Save keeps one local last-saved backup on this device, separate from locale preferences and independent of the browser origin or server port. Its file is `last-saved-document.cadworkbench.json` beside `preferences.json` in the application-data directory. Open does not replace it, and there is no autosave, backup history, network backup, or silent recovery. A truncated or invalid import leaves both the active model and backup unchanged and offers **Recover last saved**; recovery validates and replays the stored candidate before replacing the active model and never overwrites that backup. Documents are limited to 16 MiB, 1,000 history nodes per history, 100 components, and 200 joints.

Capture the current modeled part to ground the first assembly component, then select an existing parent and a joint kind to add later parts. Component histories and per-part materials persist; **Clear assembly** removes only assembly state and keeps the modeling history. The toolbar joint examples are explicitly labeled demos. Drive the selected joint from the Assembly panel.

The default factories prefer native OCCT when installed. Modeling operations retain those B-Reps through transforms, mirror, patterns, hole replay, circular profile extrusion and history replay; they do not round-trip through USD or rebuild sampled faces. Exact volume, geometric centroid and centroidal inertia come from OCCT volume integration. Foreign SMLib-native exports are not passed to the OCCT topology reader, and approximate face/bounding-box reconstruction is not accepted as an exact modeling source.

`physical.part` measures the active body; `bodies[].physical` measures each live body; `physical.model` adds all live bodies with volume-weighted centroids and parallel-axis inertia (no overlap subtraction, even for overlapping separate bodies). Available exact records carry `exact: true`, `accuracy: "exact"`, `volume_mm3`, `centroid_mm`, geometric `inertia_mm5` (unit-density volume inertia), and material-scaled `inertia_kg_mm2`. Tensors are symmetric 3×3 matrices about each record's centroid, in model axes; off-diagonal entries follow the inertia-tensor sign convention. The properties panel shows the active body's exact inertia and additive live-body volume/centroid. UI numbers are rounded for display; API numbers retain kernel precision.

Without OCCT, supported USD factory fallbacks remain approximate for this measurement contract: `exact: false`, `accuracy: "approximate"`, `available: false`, with no invented centroid/inertia. The UI explicitly labels approximate geometry, prefixes its body-list volume with `≈`, and withholds exact mass properties. Empty or invalid geometry reports `accuracy: "unavailable"`. No bounding-box center is substituted. Mass uses homogeneous per-part density (`kg/m³ × mm³ / 1e9`); assembly volume and mass are additive across components, without overlap subtraction. Assembly COM transforms each part centroid through its current rigid pose and mass-weights the results. Aggregate assembly inertia/dynamics are not implemented. This is a static mass/COM calculation, not contact dynamics, collision response, gravity simulation, or FEA.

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

**Sketch** lives on the current work plane. New sketch is a replay node (keeps the solid so Project Edges can see the part). Line / circle / **arc** / **rectangle** / **polygon** / **closed spline** / **projected body edges**. **Construction** lines/circles/arcs constrain only (excluded from solid contours). **Equation variables** (`d1`, `d2 = d1/2`) drive named dims; changing a var replays dependent `sketch_extrude` / `sketch_revolve`. Because the sketch is a history node, the left-hand list is labeled **時間軸**. Failed replay keeps the last-good body.

When creating a linked Project from picked edges with `POST /api/sketch`, send the pick-time `topology_revision` with `sources` entries containing `kind:"edge"`, `id`, and the active `body_id` (or `edge_ids` with a top-level `body_id`). If the body or revision no longer matches, pick the edge again. The revision is not saved; existing links still replay under their original ordinal-based contract.

**Design-modeling v3 (sketch edit):** Toolbar Trim / Extend / Offset / Sk fillet / Mirror. `/api/sketch` actions `trim`, `extend`, `offset`, `fillet`, `mirror`. Constraints **concentric** and **equal** (radii or line lengths). Trim/extend lines to a cutter; offset a closed loop; fillet a shared corner with an arc; mirror across a construction line (axis points weld so halves close). All solvable and extrudable through `safe.py`.

**Design-modeling v2 (sketch deepen):** `/api/sketch` actions `arc`, `rectangle`, `polygon`, `construction`, `variable` (plus existing line/circle/spline/project/constrain/drag). Toolbar: Arc / Rect / Polygon / Constr / Vars.

**Design-modeling v2 (editable timeline):** Left **時間軸** lists committed features with editable params (distance / angle / radius / …). Change a field and hit that row’s Replay (`POST /api/session/edit`) to recompute the affected history. Face/edge picks are semantic queries (`role` / `direction` + near), so later fillet / chamfer / Press-Pull still hit the same entity after an upstream size edit. Replay failure stops at the failing step (`failed_at`), restores the last-good graph, and surfaces `last_error`.

**Design-modeling v3 (deeper parameters):**
- **Parameter table** — left panel lists document parameters; Add / rename / Set / delete via `POST /api/parameters` (`set` / `rename` / `delete`). Changing a value replays history; unchanged standalone primitive results are reused from cache while dependent operations are reevaluated.
- **Feature expressions** — timeline fields accept numbers or expressions (`d1*2`, `2+1`) for extrude distance, fillet radius, pattern counts, box sizes, etc. Resolved against the parameter table at replay.
- **Sketch constraint status** — sketch responses report remaining DOF and conflicting constraint IDs (`dof`, `conflict_constraint_ids`); the current UI does not expose a persistent status control.

**3D sketch / spatial curves** (`scripts/phase3/sketch3d.py`, history op `sketch3d`, `POST /api/sketch3d` with `{"action":"add","entity":{...}}` / `{"action":"delete","entity_id":...}` / `{"action":"new"}`; **3D sketch · spatial curves** panel): world-millimetre Point, Line, Arc (center/radius/normal with start and end on the declared circle), Circle, Ellipse (orthogonal major/minor vectors), Rectangle (perpendicular `u`/`v` edges, closed), fit Spline (`GeomAPI_Interpolate`), Conic (rational quadratic Bézier from start/end/shoulder and `rho` in (0,1)), and Text (glyph outlines from `StdPrs_BRepTextBuilder` on the plane given by anchor/`u`/`v`). **Include 3D geometry** references one active-body edge by viewport edge ID as a non-profile curve; **Intersection curve** is the native `BRepAlgoAPI_Section` of the active body (or one `face_id`) with a plane, rejected when it yields no curve. Every entity is rebuilt as an OCCT edge on replay; invalid input is rejected with a reason and leaves history, the 3D sketch, undo/redo, and the saved document unchanged. Tests: `scripts/phase1/test_sketch3d.py`, `scripts/phase1/test_sketch3d_http.sh`. Not yet: dragging/constraints on 3D entities, editing an entity in place, and using 3D sketch curves as sweep/loft paths.

**Modeling modes (native OCCT solids):** use **Modeling mode** in the left panel. Parametric is the default. **Change to Direct Modeling Mode** checks replay before replacing the timeline with a native B-rep snapshot, preserving each body's exactness/provenance. It keeps live solid bodies and their IDs, but discards the previous timeline, sketches, work features, and undo/redo history. Save a parametric copy first if you need to keep the feature definitions. Direct solid edits such as Press/Pull and Combine update the bodies without adding timeline nodes; Undo and Redo still work for edits made after entering direct mode.

**Change to Parametric Modeling Mode** starts a timeline with one **Base Feature** containing the live solids. **Create Base Feature** does the same with an explicitly selected active body; other live solids stay in the document. New features can replay from this geometry; the old history and parameters are not reconstructed. The base is read-only as a feature recipe, not an editable Base Feature session or a recognized-feature tree. Direct mode does not offer parametric sketches, construction tools, or replay-based unfillet. The transition refuses non-native solids rather than approximating them. Mode, geometry and eligible undo history persist in Save/Open/Recover; older builds cannot open the new checkpoint records.

The local API accepts `POST /api/session/modeling-mode` with `{"action":"direct"}`, `{"action":"parametric"}`, or `{"action":"create_base_feature","body_id":"…"}`. Re-pick geometry after a switch; for checkpoint-backed models send the current `active_body_id` as `body_id` and `topology_revision` when posting face/edge indices to `/api/session/select`. Explicit Press/Pull queries in these models must match the current face frame.

Mode switches and direct edits are locked with HTTP 423 `geometry_verifying` while an embedded preview is being verified. Native-only direct and Base Feature documents support embedded replay and authenticated local geometry/measurement caches; portable embeds never supply trusted measurements. Switches and edits bind caches to the new history and native geometry.

Form/T-spline cages, sheet-metal bodies, and surface/curve bodies are rejected atomically, including in mixed documents. A mesh-only document is also rejected. With at least one native OCCT solid, raw mesh bodies are retained unchanged and read-only in direct mode; mesh-derived OCCT solids retain their non-exact provenance through direct snapshots, Base Features and Save/Open. Checkpoints retaining raw meshes use fresh replay rather than replay artifacts or local replay/measurement caching. Direct mesh edits are rejected without changing the document or saved bytes.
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

STEP export uses the active configuration's replayed geometry, including rule- or theme-driven suppression. STEP does not carry these configuration definitions, assets, appearance assignments or theme tables. Open STEP replaces and clears them; a failed Open STEP preserves them. Hidden bodies retain their geometry and remain available to All Bodies export.

Text parameters are literal strings. With a sketch present, add a sketch label with a template such as `Part: ${PART_CODE}` and a position in the sketch plane. Labels don't change profiles or solids. **Import/Export CSV** exchanges user and text definitions using UTF-8 columns `name,type,unit,expression`. Import updates matching names only when their types and units agree, and rejects duplicate names in a file.

## Sketch arcs and path banking

The sketch toolbar provides **3-point arc** (start, through point, end) and **Center-start-end arc**. Click the three points on the work plane for a rubber-band preview, or enter UV coordinates in the Arc panel. Center mode projects the last click onto the start radius and sweeps counterclockwise; use three-point mode to choose the other sweep. Snapping to existing sketch points is shared with Line/Circle (8 screen pixels). Snapping aligns coordinates; add Coincident constraints to keep independently created endpoints associated. Escape/Cancel clears the preview without modifying the sketch. The Arc panel's saved-arc selector edits source arcs; generated arcs are edited through their source or owning pattern. Both definitions are persisted in the sketch timeline node and support document undo/redo and save/reopen. Radius, tangent, point-on-support-circle, point coincidence and symmetry constraints use the existing solver; mirrored and patterned arcs retain analytic geometry and participate in region extrusion/revolution. Three collinear points, zero radius, zero sweep and nonfinite coordinates reject atomically. Rounded three-point input describes its actual circumcircle (not an implicitly rounded radius).

Solid and construction linked/segment path patterns accept `banking: minimal | frenet | fixed_up`, `up_vector: [x,y,z]`, and finite `bank_deg`. Banking requires **Follow path direction**. `minimal` preserves the legacy shortest tangent alignment; `frenet` uses tangent, curvature normal and binormal, falling back at zero curvature to the initial normal carried by minimal rotation. `fixed_up` projects the user up vector perpendicular to each evaluated tangent; parallel/zero vectors reject rather than selecting an arbitrary frame. Frames are relative to the seed frame, so the seed remains unchanged. `bank_deg` is a terminal twist about the travel tangent, interpolated from zero at the seed to the requested angle at the last station of the selected extent (also for reversed/partial paths). A reversed legacy straight segment retains its existing negative-displacement convention. The create panel and timeline expose these parameters with EN/zh-TW labels; failures retain English API diagnostics plus localized structured codes. Rejections preserve history, selection, construction definitions, backup and native bodies. Frenet frames may flip across inflections; configurable frame smoothing and continuous collision/parallel-up checks between stations are not provided.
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

## Sketch region compatibility

Sketch extrusion/revolve definitions saved before region selection retain their previous
profile interpretation and body IDs on replay and ordinary timeline edits. New features
record `result_mode` and `region_ids` and default to separate bodies for selected regions.
The timeline's Sketch regions button explicitly opts an older feature into region selection.
Curves used only as constraint references should be marked construction geometry in new
region-based profiles; open text paths remain guides rather than material boundaries.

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
`docs/v3-test-report.md` — hands-on v3 retest (pass/fail per manual step)  
`docs/fusion-design-composition.md` — Design workspace → tabs → panels → commands → feature/sketch objects; gap table vs viewer  
`docs/fusion-modeling-scope.md`  
`docs/fusion360-feasibility-plan.md`  
`docs/phase-0-kernel-validation.md`
