# Assembly server API (document v3)

`Session.kinematics` is the transactional native-OCCT kernel. It coexists with
the legacy `Session.assembly` adapter: existing demo, `capture_component`, drive,
and interference actions retain their previous contracts. New captures use
`kin_add_component`; they retain a replayable snapshot of a modeled body's
history and its native solid, independent of subsequent modeling edits.
`clear` and session reset clear both assemblies without changing the other
operation's semantics. The bilingual Assembly kinematics panel at the top of
the sidebar exposes typed forms for every operation below. Animate plays all
returned world poses in the viewport and then restores the server's pose.
Rejections show the server's error without applying its failure payload.

The **F7 components fixture** / **F7 元件治具** button appends BODY-A and
selects **Internal Component** / **Internal 元件**. Enter a component ID/name,
source body, parent ID (`ROOT` for the current design), and local point/Z/X
frame, then Apply. Component readouts report the unique containment path,
native source volume, local and root-space matrices, and absence of an external
document link. Containment is distinct from joint parentage: ungrounded internal
occurrences retain free relative motion while inheriting their container's
coordinate frame. Existing flat component USD Xforms remain in world space;
`internalComponent` custom data records the containment path and local frame.

Send JSON to `POST /api/assembly` with `action` and the fields below. Identifiers
are strings; transforms are row-major 4×4 right-handed rigid matrices, with
translation in column 4, in millimeters. Origin frames are component-local.

| Action | Fields |
| --- | --- |
| `kin_fixture` | no fields; replaces only the kinematics assembly with native 10 mm BASE/LINK cubes (LINK world X = 15 mm), plus `base_origin` and `link_origin`; preserves modeled bodies and legacy assembly |
| `kin_components_fixture` | no fields; appends native 10 mm cube `BODY-A` (1000 mm³) to modeled bodies for FX-F7-COMPONENTS; preserves existing bodies and assemblies; rejects an existing BODY-A rather than overwriting it |
| `kin_create_internal_component` | `cid`, `body_id`, optional `parent` (virtual `ROOT` or an existing component ID), `name` (defaults to cid), `local_transform` (identity); retained native internal occurrence, no external document link |
| `kin_add_component` | `cid`, optional `name`, `body_id` (defaults to active modeled body), `pose` (identity), `grounded` (false), `material` |
| `kin_delete_component` | `cid` (must be unused by relationships) |
| `kin_ground` / `kin_unground` | `cid`; ground optionally accepts `grounded` |
| `kin_add_origin` | `oid`, `cid`, optional `point`, `z`, `x` |
| `kin_delete_origin` | `oid` (must be unused) |
| `kin_add_joint` | `jid`, `kind`, `parent`, `child`, `parent_origin`, `child_origin` |
| `kin_as_built` | `jid`, `kind`, `parent`, `child`, `world_origin` (world matrix or existing origin ID) |
| `kin_constrain_components` | `rid`, `parent`, `child`, `relations` |
| `kin_rigid_group` | `gid`, `members`; overlapping groups merge |
| `kin_move_group` | `gid`, `translation` (three numbers) |
| `kin_move_component` | `cid`, `pose` (free component only) |
| `kin_set_coordinates` | `jid`, `coordinates` (nonempty coordinate/value object) |
| `kin_drive` / `kin_animate` | `jid`, `coordinate`, `start`, `end`, optional `steps`, `restore` |
| `kin_edit_joint` | `jid`, `limits` (coordinate → `[min,max]`) |
| `kin_lock_joint` | `jid`, optional `locked` (true; false unlocks) |
| `kin_suppress_joint` | `jid`, optional `suppressed` (true; false unsuppresses) |
| `kin_add_motion_link` | `lid`, `source`, `target`, `ratio`, optional `offset`, `source_coordinate`, `target_coordinate` |
| `kin_add_contact_set` | `pairs` (nonempty list of two-component ID lists) |
| `kin_contact_distances` | no fields; requires a contact set |
| `kin_measure_dof` | `parent`, `child`, optional positive `translation` (10 mm), `angle` (10°) |

Joint kind aliases: `rigid`/`fixed`, `revolute`, `slider`/`prismatic`,
`cylindrical`, `pin-slot`/`pin_slot`, `planar`, `ball`/`spherical`.
Coordinates: revolute `angle`; slider `distance`; cylindrical and pin-slot
`angle,slide`; planar `slide_x,slide_y,angle`; ball `rx,ry,rz`. Rotations use
degrees. Limits reject explicit out-of-range requests, never clamp them.

Relations are objects with `kind` (`plane` or `axis`), `parent_frame`,
`child_frame` (local matrices or origin IDs), and optional plane `distance`.
The result is the solved constraint rank. As-Built preserves both world poses.
Contact sets automatically enable geometric stopping for move, group move,
coordinate set, drive, and animation; no contact force or dynamics is computed.

Responses include the usual session payload and `result`, or `frames` for
drive/animate. Drive defaults to `restore=false`; animate defaults to true.
`steps` is the number of intervals (1–100), returning up to `steps + 1`
samples including both endpoints, or stopping early on contact.
`GET /api/session` exposes the separate `kinematics` state, including component
world `pose` matrices, local source meshes, origins, joints, limits, flags,
groups, links, constraints, contact pairs, and a DOF summary. `kin_measure_dof`
returns the independent numerical six-twist oracle in `result`; it is read-only.
Rejected actions return HTTP 400 without committing any candidate state.

## Selected-component interference

`POST /api/assembly` with
`{"action":"check_static_interference","component_ids":["A","B"]}` checks only
pairs within those captured assembly occurrence IDs, using their current world
poses and native solids. For each reported pair, `common_bounds_mm` contains
world-space `min` and `max` XYZ vectors of the common solid region, alongside
`part_ids`, `part_names` and `volume_mm3`. The current-pose check is read-only,
excludes face/edge-only contact, and does not guarantee clearance over motion.

Omit `component_ids` for the existing all-pairs behavior and response shape.
An explicit empty list, null, unknown ID, or duplicate ID returns HTTP 400
with `status: "invalid_selection"`. A valid singleton returns `no_pairs`.
This selects captured assembly occurrences, not document body IDs or
components from the separate `kin_*` API.

## Persistence and rejection signatures

All saves are v3. The optional top-level `kinematics` block contains `sources`
(component source histories/body IDs/materials) and `assembly` (declarative
kernel state). It is omitted when no new assembly exists, preserving semantic
SHA-256 for v1/v2 migrations. The integrity digest covers this entire block.
Open, import, and recovery replay native source solids, validate the full
relationship graph/frames/limits/poses, rebuild FK and USD, and generate the
candidate payload before replacing live state. Saved world matrices are
validated to 1e-9. Opening/importing never rewrites the explicitly saved backup.

`Session.document_signature()` returns SHA-256 signatures of geometry,
topology, history parameters, assembly hierarchy, selection, complete document
content, integrity status, and the literal last-saved backup bytes. The HTTP
F7 tests compare these before/after every row's invalid case, including real
backup-file bytes rather than only the semantic document digest.
