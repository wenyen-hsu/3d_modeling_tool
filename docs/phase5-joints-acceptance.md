# AS-002 joint DOF acceptance

This workbench implements open-chain kinematics for Rigid, Revolute, Slider,
Cylindrical, Pin-Slot, Planar, and Ball joints. The USD joint prims and drives
are kinematic authoring metadata, not solver-equivalent compound constraints;
this work does not promise PhysX behavior, contact, collision response, or FEA.
It does not change document version, topology, or v1 migration/checksum and
explicit-save backup behavior.

## USD compatibility-view ownership

The owner facade has one canonical writer for assembly state, USD saves, and
exports. A Stage assigned to `Assembly.stage` is tracked as a caller-owned
compatibility view; retaining that Stage preserves its identity while owner
mutations refresh the view in place. Native Prim handles obtained through the
assembly API retain their marked view Stage.

For marked owner views, `GetRootLayer()` returns the same native layer through
`Sdf.Layer.FindOrOpen`. A caller-held owning root-layer handle can outlive its
Stage; the Assembly tracks those Layer handles weakly and refreshes live ones
from canonical USD during mutation and rollback. The Layer remains a
compatibility view, not an authority for model state, saves, or exports.

There is a narrow ownership exception for a Prim obtained from an external,
unmarked Stage **before** assigning that Stage to `Assembly.stage`: assignment
does not retrofit a Stage lease onto the already-returned native Prim. Callers
must keep the external Stage alive for as long as they use that Prim, including
across owner mutations and rollback. The focused probe verified the Prim
remains usable in those operations while the caller retains the Stage; after
the caller releases it, the Stage is collected and that pre-assignment Prim
expires.

This differs from d737, whose setter held an assigned Stage strongly for the
Assembly's lifetime. The isolated d737 probe observed a pre-assignment Prim
remaining valid while that Assembly retained the Stage, then expiring when the
Assembly was released. No original documentation or assertion was found for
the exact external pre-assignment-Prim sequence, so this replacement does not
claim full backward compatibility for it. Retaining a Stage supplied to the
setter, and using handles returned through the assembly API, are not covered by
this exception.

## Coordinate and frame conventions

The UI exposes the physical coordinates shown below. Angles are degrees and
translations are millimetres. A selected joint's panel reports its supported
DOF, frame convention, primary limits, current targets, and child 4×4 transform.
Set pose submits all coordinates for that joint together; Drive sweeps one
selected coordinate and retains the others.

| Joint | DOF | Coordinates / kinematic transform after rest frame `F` | Limits |
| --- | ---: | --- | --- |
| Rigid | 0 | `F` | Limits do not create motion |
| Revolute | 1 | `angle (deg)`: `F · Rz(angle)` | Primary angle |
| Slider / Prismatic | 1 | `distance (mm)`: `F · Tz(distance)` | Primary distance |
| Cylindrical | 2 | `angle (deg), slide (mm local Z)`: `F · Rz(angle) · Tz(slide)` | Primary angle only |
| Pin-Slot | 2 | `angle (deg), slide (mm rotated local X)`: `F · Rz(angle) · Tx(slide)` | Primary angle only |
| Planar | 3 | `angle (deg), slideX (mm), slideY (mm)`: `F · Tx(slideX) · Ty(slideY) · Rz(angle)` | Primary angle only |
| Ball / Spherical | 3 | `rx, ry, rz (deg)`: `F · Rz(rz) · Ry(ry) · Rx(rx)` | Unsupported |

Pin-Slot's **RZ then PX** order is intentional compatibility with the existing
serialized pose and FK. Its slide direction rotates with the pin; this is a
documented limitation, not a claim of full Fusion joint equivalence. Entered
axes align local Z through the existing frame convention; arbitrary joint-axis
orientation-selection parity is not claimed. Secondary slide limits and Ball
limits are unsupported. USD compound prims are explicitly marked as
`kinematicOnly`.

For an independent off-axis basis, an axis `(0, 3, 4)` has hard-coded frame
columns `x=(-1,0,0)`, `y=(0,-0.8,0.6)`, `z=(0,0.6,0.8)`, so
`F.rotation = [[-1,0,0],[0,-0.8,0.6],[0,0.6,0.8]]`. The Python oracle uses
this matrix directly and does not call production `axis_frame` or Pinocchio.

## Reproducible fixture and expected matrices

Open the checked-in v1 document
`scripts/phase1/fixtures/as002-seven-joints-v1.cadworkbench.json`. It contains
eight asymmetric benign boxes and seven directly-parented joints with the exact
IDs `rigid`, `revolute`, `slider`, `cylindrical`, `pin_slot`, `planar`, and
`ball`; all axes are +Z and child-local offsets are identity. The file is an
original version-1 document without a v2 integrity block. The independent
row-major 4×4 matrices for zero, nonzero, lower, and upper cases are stored in
`scripts/phase1/fixtures/as002-seven-joints-expected.json`, along with units,
DOFs, and the **0.01 mm / 0.1°** maximum pose errors. Those matrices are
computed from explicit Rx/Ry/Rz and translation products, not from Pinocchio or
production `axis_frame`.

Use the exact coordinate entries under each joint's `cases` key in that JSON
when entering **Set pose**. The fixture uses origins `(0,0,0)`, `(20,0,0)`, …,
`(120,0,0)` mm in the joint order above; do not substitute the demos or an
origin from another example.

| Joint ID | Zero | Nonzero | Lower case | Upper case |
| --- | --- | --- | --- | --- |
| `rigid` | no coordinates | drive/set disabled | no motion | no motion |
| `revolute` | angle 0° | angle 90° | angle −90° | angle 90° |
| `slider` | distance 0 mm | distance 1 mm | distance −2 mm | distance 2 mm |
| `cylindrical` | angle 0°, slide 0 mm | angle 90°, slide 3 mm | angle −90°, slide 3 mm | angle 90°, slide 3 mm |
| `pin_slot` | angle 0°, slide 0 mm | angle 90°, slide 4 mm | angle −90°, slide 4 mm | angle 90°, slide 4 mm |
| `planar` | angle 0°, X 0 mm, Y 0 mm | angle 90°, X 2 mm, Y −1 mm | angle −90°, X 2 mm, Y −1 mm | angle 90°, X 2 mm, Y −1 mm |
| `ball` | Rx/Ry/Rz 0° | 90°/90°/90° | −90°/90°/90° | 90°/90°/90° |

The `ball` lower/upper rows are explicit out-of-stored-range cases, not limits:
its document stores −15°/15° numeric fields, but Ball limits are unsupported.
The `rigid` stored limits likewise do not create motion. Revolute, Cylindrical,
Pin-Slot, and Planar primary angular limits are −90°/90°; Slider limits are
−2 mm/2 mm. Omitted angular bounds retain ±180° defaults and omitted slider
bounds retain ±1,000,000 mm defaults.

## UI/API replay steps

1. Load the exact v1 fixture above through the normal Open/document API. Select
   each listed joint ID and confirm its DOF, coordinate selector, units, axis
   convention, effective numeric limits, current targets, and child 4×4 matrix.
2. Enter all coordinates for each Zero, Nonzero, Lower, and Upper row in **Set
   pose** and compare the readout with the matching full matrix in
   `as002-seven-joints-expected.json`. Verify fixed controls stay disabled.
3. For isolated Drive cases, start with all coordinates nonzero: Revolute
   angle; Slider distance; Cylindrical angle and slide; Pin-Slot angle and
   slide; Planar angle, X, and Y; Ball Rx, Ry, and Rz. Sweep one selected
   coordinate at a time and verify every other physical target is unchanged.
   Pin-Slot slide is along the rotated local X axis by compatibility design.
4. Save the loaded v1 document as v2 through the normal API; reopen the saved
   result and verify all seven targets and transforms. Open/Recover must not
   rewrite the explicit-save backup; only explicit Save updates it. The
   automated API test performs this round trip without hand-editing v2 data.
5. For frame alignment beyond this seven-joint fixture, run the kernel/API
   regression's rotated/off-axis nested-parent and non-identity child-local
   case. Its independent `(0,3,4)` basis is documented above.

The Python kernel/API regressions are `scripts/phase5/test_joints.py`; Node
UI/i18n regressions are `scripts/phase1/test_joint_controls.mjs` and
`scripts/phase1/test_ui_i18n.mjs`. Automated checks do not perform native Mac
UI acceptance; the native replay remains to be run on the installed Mac build.
