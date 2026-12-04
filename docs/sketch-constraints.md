# Sketch constraints and dimensions

Sketch geometry is stored in plane UV coordinates and solved by the bundled damped least-squares solver. A successful solve requires finite, nondegenerate geometry and a maximum absolute constraint residual no greater than `1e-6`. `solved` means zero remaining degrees of freedom; `underconstrained` means a valid solution with remaining freedom. Numerical/degenerate failures are not reported as proven constraint conflicts. Conflict IDs are a leave-one-constraint-out implicated set, not a minimal conflict proof; consistent dependent constraints are reported as redundant.

## Commands and selections

Entity IDs are available in the sketch payload and can be entered directly in the constraint panel as comma-separated IDs when viewport picking is ambiguous. IDs are unique across entity kinds; ambiguous duplicates are rejected. Horizontal and vertical accept a line ID or two point IDs. Dimensions accept a line ID for line length or two point IDs for point-to-point distance. Distance and radius/diameter values must be positive; horizontal and vertical distances are signed. A fix captures the selected point, line, circle, or spline coordinates/radius when created; the snapshot is persisted and is never recaptured on reopen. “Fix point at origin” explicitly captures a selected point at `[0, 0]`; Unfix deletes its persisted fix constraint.

| Family / dimension | Accepted entity IDs and options |
| --- | --- |
| Horizontal, vertical | One line, or two points |
| Coincident | Two points; point + line (point lies on the infinite line); point + circle (point lies on the circumference) |
| Parallel, perpendicular | Two nondegenerate lines |
| Tangent | Line + circle, or two circles; line-circle side is captured from the nearest signed side (`left` / `right` may be selected), while circle-circle tangency accepts `external` / `internal` mode |
| Equal | Two line lengths, or two circle radii |
| Fix / Unfix | Point, line, circle, or spline |
| Midpoint | Point + line |
| Concentric | Two circles |
| Collinear | Two lines |
| Symmetry | Two points and an explicitly selected axis line |
| Curvature (G2) | Explicit start/end of an open Catmull–Rom spline + a selected line endpoint, a circle circumference point, or another open spline with its own explicit endpoint |
| Distance | Two points or one line (line length) |
| Horizontal / vertical distance | Two points; signed directed difference from the first ID to the second |
| Radius / diameter | One circle |
| Directed angle | Two directed lines, measured from the first line vector to the second in degrees and wrapped to `[-180°, 180°)` |

Curvature enforces endpoint coincidence, aligned tangent, and equal signed curvature from the sampled curve's analytic Catmull–Rom endpoint derivatives. A spline-to-line join has zero curvature and requires choosing the line's start/end point; a spline-to-circle join uses the spline endpoint as the circle contact point. Closed splines, zero endpoint tangents, and unsupported target types are rejected. The UI provides an open-spline drawing path with four control points; the existing closed-spline tool remains available.

For line-circle tangency, the signed side is measured relative to the directed line from its first endpoint to its second. Creation captures the nearest side and persists it; legacy constraints without a side infer it from their pre-solve geometry. `external` / `internal` do not choose the side of an infinite line. For circle-circle tangency, external mode uses the sum of radii and internal mode uses their absolute difference; legacy `inner` flags map to internal mode.

## Expressions and limits

Dimension values can be numbers or scalar expressions using `+`, `-`, `*`, `/`, `**`, unary signs, and named sketch parameters. Parameter names use non-keyword ASCII identifiers (`[A-Za-z_][A-Za-z0-9_]*`). Expressions are bounded to 64 AST nodes, nesting/reference depth 16, 4096 aggregate evaluation nodes per parameter validation, absolute intermediate/result values `<= 1e12`, and exponent magnitude `<= 12`; shared parameter references are memoized. Calls, attributes, indexing, and other Python syntax are rejected. Undefined parameters, cycles, division by zero, non-finite values, and failed solves reject the update transactionally. Parameters and expressions persist with sketch history and are reevaluated on replay. Lengths are millimeters and angles are degrees; this is not a general units engine.

The model currently contains points, lines, circles, and Catmull–Rom splines only. Arcs, ellipses, conics, and other Fusion primitives are unsupported and are not treated as equivalent. Circle-circle tangency is constrained by center distance and explicit internal/external mode; point-line coincidence is on the infinite supporting line.

## Acceptance checks

- Geometric constraint families: independent geometry assertions at `<= 1e-6` residual.
- SK-009: 40 × 20 mm four-sided rectangle with a 90° angle, anchored fully constrained, with conflicting-dimension rollback preserving accepted geometry.
- SK-010: a free line follows DOF `4 → 3 → 2 → 0`; a successful 10 mm drag preserves persistent DOF; incompatible drags leave accepted geometry unchanged.
- Save/reopen and undo/redo preserve parameter expressions, fixed snapshots, constraints, and solver summaries.

Packaged Mac acceptance and installed Mac verification remain pending; this implementation does not claim full Fusion parity.
