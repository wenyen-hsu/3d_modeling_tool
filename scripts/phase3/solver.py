#!/usr/bin/env python3
"""Independent two-dimensional geometric constraint solver."""

from __future__ import annotations

import copy
import math
from typing import Any

SOLVE_TOL = 1e-6
REFINE_TOL = 1e-12
RANK_TOL = 1e-8
GEOMETRY_TOL = 1e-10
MAX_ITER = 80
REFINE_MAX_ITER = 40

SUPPORTED_CONSTRAINTS = {
    "coincident", "horizontal", "vertical", "parallel", "perpendicular",
    "tangent", "equal", "distance", "horizontal_distance",
    "vertical_distance", "radius", "diameter", "angle", "fix",
    "midpoint", "concentric", "collinear", "symmetry", "curvature",
    "pattern_transform",
}


class SolverError(RuntimeError):
    """A sketch or constraint is invalid."""


def _cross2(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * by - ay * bx


def _dot2(ax: float, ay: float, bx: float, by: float) -> float:
    return ax * bx + ay * by


def _len2(ax: float, ay: float) -> float:
    return math.hypot(ax, ay)


def _wrap_pi(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi


def _oriented_angle(ax: float, ay: float, bx: float, by: float, orientation: float) -> float:
    return math.atan2(
        orientation * _cross2(ax, ay, bx, by),
        orientation * _dot2(ax, ay, bx, by),
    )


def arc_circle(points, mode="three_point"):
    if len(points) != 3 or any(len(p) != 2 or any(not math.isfinite(float(v)) for v in p) for p in points):
        raise SolverError("arc requires three finite points")
    a, b, c = points
    if mode == "center_start_end":
        center = a
        radius = math.hypot(b[0]-a[0], b[1]-a[1])
    elif mode == "three_point":
        bx, by, cx, cy = b[0]-a[0], b[1]-a[1], c[0]-a[0], c[1]-a[1]
        det = 2*(bx*cy-by*cx)
        if abs(det) <= GEOMETRY_TOL * max(1, math.hypot(bx, by)*math.hypot(cx, cy)):
            raise SolverError("arc points are coincident or collinear")
        u, v = bx*bx+by*by, cx*cx+cy*cy
        center = [a[0]+(cy*u-by*v)/det, a[1]+(bx*v-cx*u)/det]
        radius = math.hypot(a[0]-center[0], a[1]-center[1])
    else:
        raise SolverError("unknown arc mode")
    if radius <= GEOMETRY_TOL or math.dist(b, c) <= GEOMETRY_TOL:
        raise SolverError("arc radius and sweep must be nonzero")
    return center[0], center[1], radius


class ConstraintSystem:
    """Points, lines, circles, Catmull-Rom splines, and residual constraints."""

    def __init__(self):
        self.points: dict[str, list[float]] = {}
        self.lines: dict[str, tuple[str, str]] = {}
        self.circles: dict[str, dict[str, Any]] = {}
        self.arcs: dict[str, dict[str, Any]] = {}
        self.splines: dict[str, dict[str, Any]] = {}
        self.constraints: list[dict[str, Any]] = []
        self._pins: list[tuple[str, float, float]] = []

    def add_point(self, pid: str, x: float, y: float) -> str:
        x, y = float(x), float(y)
        if not math.isfinite(x) or not math.isfinite(y):
            raise SolverError("point coordinates must be finite")
        self.points[pid] = [x, y]
        return pid

    def add_line(self, lid: str, a: str, b: str) -> str:
        if a not in self.points or b not in self.points:
            raise SolverError(f"line {lid} references missing points")
        self.lines[lid] = (a, b)
        return lid

    def add_circle(self, cid: str, center: str, radius: float) -> str:
        if center not in self.points:
            raise SolverError(f"circle {cid} references missing center")
        radius = float(radius)
        if not math.isfinite(radius) or radius <= GEOMETRY_TOL:
            raise SolverError(f"circle {cid} radius must be finite and positive")
        self.circles[cid] = {"center": center, "r": radius}
        return cid

    def add_spline(self, sid: str, points: list[str], *, closed: bool = False) -> str:
        if len(points) < 2 or any(pid not in self.points for pid in points):
            raise SolverError(f"spline {sid} references missing or insufficient control points")
        self.splines[sid] = {"points": list(points), "closed": bool(closed)}
        return sid

    @property
    def rounds(self):
        return self.circles.keys() | self.arcs.keys()

    def add_arc(self, aid, points, mode="three_point"):
        if len(points) != 3 or any(pid not in self.points for pid in points):
            raise SolverError("arc requires three existing points")
        arc_circle([self.points[pid] for pid in points], mode)
        self.arcs[aid] = {"points": list(points), "mode": mode}

    def add_constraint(self, kind: str, **kwargs) -> dict:
        if kind not in SUPPORTED_CONSTRAINTS:
            raise SolverError(f"unknown constraint {kind!r}")
        cid = kwargs.pop("id", None) or f"c{len(self.constraints) + 1}"
        if any(con["id"] == cid for con in self.constraints):
            raise SolverError(f"duplicate constraint id {cid!r}")
        row = {"id": str(cid), "kind": kind, **kwargs}
        if kind in {"distance", "horizontal_distance", "vertical_distance", "radius", "diameter", "angle"}:
            try:
                value = float(row["value"])
            except (KeyError, TypeError, ValueError) as exc:
                raise SolverError(f"{cid}: dimension needs a finite numeric value") from exc
            if not math.isfinite(value):
                raise SolverError(f"{cid}: dimension needs a finite numeric value")
            if kind in {"distance", "radius", "diameter"} and value <= 0:
                raise SolverError(f"{cid}: {kind} dimension must be positive")
        self.constraints.append(row)
        try:
            self.validate()
        except Exception:
            self.constraints.pop()
            raise
        return row

    def pin(self, pid: str, x: float, y: float) -> None:
        if pid not in self.points:
            raise SolverError(f"pin missing point {pid}")
        x, y = float(x), float(y)
        if not math.isfinite(x) or not math.isfinite(y):
            raise SolverError("pin coordinates must be finite")
        self._pins.append((pid, x, y))

    def clear_pins(self) -> None:
        self._pins = []

    def _radial_ids(self) -> list[str]:
        return list(self.circles.keys()) + list(self.arcs.keys())

    def _radial_bucket(self, rid: str) -> dict[str, Any]:
        if rid in self.circles:
            return self.circles[rid]
        if rid in self.arcs:
            return self.arcs[rid]
        raise SolverError(f"unknown radial entity {rid}")

    def _var_index(self) -> tuple[list[str], dict[str, int]]:
        names: list[str] = []
        index: dict[str, int] = {}
        for pid in self.points:
            for axis in ("x", "y"):
                index[f"{pid}.{axis}"] = len(names)
                names.append(f"{pid}.{axis}")
        for cid in self.circles:
            index[f"{cid}.r"] = len(names)
            names.append(f"{cid}.r")
        return names, index

    def _pack(self) -> list[float]:
        out: list[float] = []
        for point in self.points.values():
            out.extend((float(point[0]), float(point[1])))
        out.extend(float(circle["r"]) for circle in self.circles.values())
        return out

    def _unpack(self, x: list[float]) -> None:
        i = 0
        for pid in self.points:
            self.points[pid] = [float(x[i]), float(x[i + 1])]
            i += 2
        for cid in self.circles:
            self.circles[cid]["r"] = float(x[i])
            i += 1

    def _require(self, kind: str, want: str, *ids: str) -> None:
        for eid in ids:
            have = next((name for name, rows in (("point", self.points), ("line", self.lines), ("circle", self.circles),
                                                 ("arc", self.arcs), ("spline", self.splines)) if eid in rows), None)
            if have is not None and have != want:
                article = "an" if have[0] in "aeiou" else "a"
                raise SolverError(f"{kind} requires {want} references; {eid!r} is {article} {have}")

    def _pt(self, x: list[float], index: dict[str, int], pid: str) -> tuple[float, float]:
        if pid not in self.points:
            raise SolverError(f"constraint references missing point {pid!r}")
        return x[index[f"{pid}.x"]], x[index[f"{pid}.y"]]

    def _line(self, x: list[float], index: dict[str, int], lid: str):
        if lid not in self.lines:
            raise SolverError(f"constraint references missing line {lid!r}")
        a, b = self.lines[lid]
        ax, ay = self._pt(x, index, a)
        bx, by = self._pt(x, index, b)
        ux, uy = bx - ax, by - ay
        length = _len2(ux, uy)
        if length <= GEOMETRY_TOL:
            raise SolverError(f"line {lid!r} is degenerate")
        return a, b, ax, ay, bx, by, ux, uy, length

    def _circle(self, x: list[float], index: dict[str, int], cid: str):
        if cid in self.arcs:
            arc = self.arcs[cid]
            cx, cy, radius = arc_circle([self._pt(x, index, pid) for pid in arc["points"]], arc["mode"])
            return None, cx, cy, radius
        if cid not in self.circles:
            raise SolverError(f"constraint references missing circle {cid!r}")
        center = self.circles[cid]["center"]
        cx, cy = self._pt(x, index, center)
        radius = x[index[f"{cid}.r"]]
        if not math.isfinite(radius) or radius <= GEOMETRY_TOL:
            raise SolverError(f"circle {cid!r} radius is degenerate")
        return center, cx, cy, radius

    def _point_pair(self, con: dict[str, Any]) -> tuple[str, str]:
        if con.get("a") in self.lines and not con.get("b"):
            return self.lines[con["a"]]
        a, b = con.get("a"), con.get("b")
        if a not in self.points or b not in self.points:
            raise SolverError(f"{con['id']}: expected two sketch points")
        return a, b

    def _spline_kinematics(self, sid: str, endpoint: str, x, index):
        spline = self.splines.get(sid)
        if spline is None:
            raise SolverError(f"constraint references missing spline {sid!r}")
        if spline.get("closed"):
            raise SolverError(f"curvature requires an open spline ({sid})")
        ids = spline.get("points") or []
        if len(ids) < 2:
            raise SolverError(f"spline {sid!r} needs at least two control points")
        if endpoint not in ("start", "end"):
            raise SolverError(f"{sid}: endpoint must be 'start' or 'end'")
        if any(pid not in self.points for pid in ids):
            raise SolverError(f"spline {sid!r} references missing control points")
        kind = spline.get("kind", "fit")
        if kind in ("control", "bezier", "blend"):
            points = [self._pt(x, index, pid) for pid in ids]
            t = 0. if endpoint == "start" else 1.
            if kind == "control":
                from scipy.interpolate import BSpline
                degree = spline.get("degree", min(3, len(points)-1))
                knots = ([k for k, n in zip(spline["knots"], spline["multiplicities"]) for _ in range(n)]
                         if "knots" in spline else
                         [0.]*(degree+1) + [i/(len(points)-degree) for i in range(1, len(points)-degree)] + [1.]*(degree+1))
                weights = spline.get("weights", [1.] * len(points))
                curve = BSpline(knots, [[p[k]*w for k in (0, 1)] for p, w in zip(points, weights)], degree)
                denominator = BSpline(knots, weights, degree)
                t = knots[degree] if endpoint == "start" else knots[-degree-1]
                pos = curve(t)/denominator(t)
                velocity = (curve(t, nu=1)-pos*denominator(t, nu=1))/denominator(t)
                vx, vy = velocity
                ax, ay = ((curve(t, nu=2)-2*velocity*denominator(t, nu=1)-pos*denominator(t, nu=2))/denominator(t)
                          if degree >= 2 else (0., 0.))
            else:
                degree = len(points)-1
                p0, p1, p2 = points[:3] if t == 0 else list(reversed(points[-3:]))
                pos = p0
                sign = 1 if t == 0 else -1
                vx, vy = [sign*degree*(p1[k]-p0[k]) for k in (0, 1)]
                ax, ay = [degree*(degree-1)*(p2[k]-2*p1[k]+p0[k]) for k in (0, 1)]
            speed = _len2(vx, vy)
            if speed <= GEOMETRY_TOL:
                raise SolverError(f"{sid}: curvature endpoint tangent is degenerate")
            return pos, (vx, vy), _cross2(vx, vy, ax, ay)/(speed**3)
        i = 0 if endpoint == "start" else len(ids) - 2
        pids = (ids[max(i - 1, 0)], ids[i], ids[i + 1], ids[min(i + 2, len(ids) - 1)])
        p0, p1, p2, p3 = [self._pt(x, index, pid) for pid in pids]
        if endpoint == "start":
            pos = p1
            vx = 0.5 * (-p0[0] + p2[0])
            vy = 0.5 * (-p0[1] + p2[1])
            ax = 2.0 * p0[0] - 5.0 * p1[0] + 4.0 * p2[0] - p3[0]
            ay = 2.0 * p0[1] - 5.0 * p1[1] + 4.0 * p2[1] - p3[1]
        else:
            pos = p2
            vx = 0.5 * (-p1[0] + p3[0])
            vy = 0.5 * (-p1[1] + p3[1])
            ax = -p0[0] + 4.0 * p1[0] - 5.0 * p2[0] + 2.0 * p3[0]
            ay = -p0[1] + 4.0 * p1[1] - 5.0 * p2[1] + 2.0 * p3[1]
        speed = _len2(vx, vy)
        if speed <= GEOMETRY_TOL:
            raise SolverError(f"{sid}: curvature endpoint tangent is degenerate")
        curvature = _cross2(vx, vy, ax, ay) / (speed ** 3)
        return pos, (vx, vy), curvature

    def _constraint_values(self, con: dict[str, Any], x, index) -> list[float]:
        cid, kind = con["id"], con["kind"]
        a, b = con.get("a"), con.get("b")

        if kind == "coincident":
            if a in self.points and b in self.points:
                ax, ay = self._pt(x, index, a)
                bx, by = self._pt(x, index, b)
                return [ax - bx, ay - by]
            if a in self.points and b in self.lines:
                point, lid = a, b
            elif b in self.points and a in self.lines:
                point, lid = b, a
            else:
                point = a if a in self.points else b if b in self.points else None
                circle = b if point == a else a
                if point is not None and circle in self.rounds:
                    px, py = self._pt(x, index, point)
                    _, cx, cy, radius = self._circle(x, index, circle)
                    distance = _len2(px - cx, py - cy)
                    if distance <= GEOMETRY_TOL:
                        raise SolverError(f"{cid}: point-circle coincidence is degenerate")
                    return [distance - radius]
                raise SolverError(f"{cid}: coincident supports point-point, point-line, or point-circle")
            _p1, _p2, ax, ay, _bx, _by, ux, uy, length = self._line(x, index, lid)
            px, py = self._pt(x, index, point)
            return [_cross2(ux, uy, px - ax, py - ay) / length]

        if kind in ("horizontal", "vertical"):
            if a in self.lines:
                p1, p2 = self.lines[a]
            else:
                p1, p2 = self._point_pair(con)
            ax, ay = self._pt(x, index, p1)
            bx, by = self._pt(x, index, p2)
            return [by - ay if kind == "horizontal" else bx - ax]

        if kind in ("distance", "horizontal_distance", "vertical_distance"):
            p1, p2 = self._point_pair(con)
            ax, ay = self._pt(x, index, p1)
            bx, by = self._pt(x, index, p2)
            target = float(con["value"])
            if kind == "horizontal_distance":
                return [bx - ax - target]
            if kind == "vertical_distance":
                return [by - ay - target]
            distance = _len2(bx - ax, by - ay)
            if distance <= GEOMETRY_TOL:
                raise SolverError(f"{cid}: distance between coincident points is degenerate")
            return [distance - target]

        if kind in ("radius", "diameter"):
            _center, _cx, _cy, radius = self._circle(x, index, a)
            target = float(con["value"])
            return [radius - target if kind == "radius" else 2.0 * radius - target]

        if kind == "parallel" or kind == "perpendicular":
            self._require(kind, "line", a, b)
            _a1, _b1, _ax, _ay, _bx, _by, ux, uy, lu = self._line(x, index, a)
            _a2, _b2, _cx, _cy, _dx, _dy, vx, vy, lv = self._line(x, index, b)
            value = _cross2(ux, uy, vx, vy) if kind == "parallel" else _dot2(ux, uy, vx, vy)
            return [value / (lu * lv)]

        if kind == "equal":
            if a in self.lines and b in self.lines:
                *_, ux, uy, lu = self._line(x, index, a)
                *_, vx, vy, lv = self._line(x, index, b)
                return [lu - lv]
            if a in self.rounds and b in self.rounds:
                return [self._circle(x, index, a)[3] - self._circle(x, index, b)[3]]
            raise SolverError(f"{cid}: equal needs two lines or two circles")

        if kind == "tangent":
            mode = con.get("mode")
            if mode is None:
                mode = "internal" if con.get("inner") else "external"
            if mode not in ("external", "internal"):
                raise SolverError(f"{cid}: tangent mode must be external or internal")
            if a in self.lines and b in self.rounds:
                lid, circle = a, b
            elif b in self.lines and a in self.rounds:
                lid, circle = b, a
            else:
                lid = circle = None
            if lid is not None:
                _p1, _p2, ax, ay, _bx, _by, ux, uy, length = self._line(x, index, lid)
                center, cx, cy, radius = self._circle(x, index, circle)
                del center
                line_side = con.get("line_side", 1.0)
                if line_side not in (1, -1, 1.0, -1.0):
                    raise SolverError(f"{cid}: line-circle tangent side must be +1 or -1")
                return [_cross2(ux, uy, cx - ax, cy - ay) / length - float(line_side) * radius]
            if a in self.rounds and b in self.rounds:
                _p1, ax, ay, r1 = self._circle(x, index, a)
                _p2, bx, by, r2 = self._circle(x, index, b)
                distance = _len2(bx - ax, by - ay)
                if distance <= GEOMETRY_TOL:
                    raise SolverError(f"{cid}: circle-circle tangent centers are degenerate")
                target = r1 + r2 if mode == "external" else abs(r1 - r2)
                return [distance - target]
            raise SolverError(f"{cid}: tangent needs a line and circle or two circles")

        if kind == "midpoint":
            if a not in self.points or b not in self.lines:
                raise SolverError(f"{cid}: midpoint needs a point and a line")
            p1, p2, ax, ay, bx, by, _ux, _uy, _length = self._line(x, index, b)
            del p1, p2
            px, py = self._pt(x, index, a)
            return [px - (ax + bx) * 0.5, py - (ay + by) * 0.5]

        if kind == "concentric":
            if a not in self.rounds or b not in self.rounds:
                raise SolverError(f"{cid}: concentric needs two circles")
            ca, ax, ay, _ra = self._circle(x, index, a)
            cb, bx, by, _rb = self._circle(x, index, b)
            del ca, cb
            return [ax - bx, ay - by]

        if kind == "collinear":
            self._require(kind, "line", a, b)
            _p1, _p2, ax, ay, _bx, _by, ux, uy, lu = self._line(x, index, a)
            _p3, _p4, cx, cy, _dx, _dy, vx, vy, lv = self._line(x, index, b)
            return [_cross2(ux, uy, vx, vy) / (lu * lv), _cross2(ux, uy, cx - ax, cy - ay) / lu]

        if kind == "pattern_transform":
            matrix, offset = con.get("matrix"), con.get("offset")
            if (not isinstance(matrix, list) or len(matrix) != 2
                    or any(not isinstance(row, list) or len(row) != 2 for row in matrix)
                    or not isinstance(offset, list) or len(offset) != 2
                    or any(type(v) not in (int, float) or not math.isfinite(v)
                           for v in [*matrix[0], *matrix[1], *offset])):
                raise SolverError(f"{cid}: invalid pattern transform")
            ax, ay = self._pt(x, index, a)
            bx, by = self._pt(x, index, b)
            return [bx - matrix[0][0] * ax - matrix[0][1] * ay - offset[0],
                    by - matrix[1][0] * ax - matrix[1][1] * ay - offset[1]]

        if kind == "symmetry":
            line_id = con.get("line") or b
            if a not in self.points or b not in self.points or line_id not in self.lines:
                raise SolverError(f"{cid}: symmetry needs two points and an axis line")
            _p1, _p2, ox, oy, _qx, _qy, ux, uy, length = self._line(x, index, line_id)
            ax, ay = self._pt(x, index, a)
            bx, by = self._pt(x, index, b)
            mx, my = (ax + bx) * 0.5 - ox, (ay + by) * 0.5 - oy
            return [_cross2(ux, uy, mx, my) / length, _dot2(bx - ax, by - ay, ux, uy) / length]

        if kind == "fix":
            snapshot = con.get("snapshot")
            if not isinstance(snapshot, dict):
                raise SolverError(f"{cid}: fixed geometry has no persisted snapshot")
            values: list[float] = []
            for pid, xy in snapshot.get("points", {}).items():
                px, py = self._pt(x, index, pid)
                if len(xy) != 2:
                    raise SolverError(f"{cid}: invalid fixed point snapshot")
                values.extend((px - float(xy[0]), py - float(xy[1])))
            for circle, radius in snapshot.get("radii", {}).items():
                values.append(self._circle(x, index, circle)[3] - float(radius))
            if not values:
                raise SolverError(f"{cid}: fixed geometry snapshot is empty")
            return values

        if kind == "angle":
            _p1, _p2, _ax, _ay, _bx, _by, ux, uy, _lu = self._line(x, index, a)
            _p3, _p4, _cx, _cy, _dx, _dy, vx, vy, _lv = self._line(x, index, b)
            measured = math.atan2(_cross2(ux, uy, vx, vy), _dot2(ux, uy, vx, vy))
            target = math.radians(float(con["value"]))
            return [_wrap_pi(measured - target)]

        if kind == "curvature":
            self._require(kind, "spline", a)
            if b not in self.lines and b not in self.circles and b not in self.arcs:
                self._require(kind, "spline", b)
            endpoint = con.get("endpoint")
            pos1, tangent1, curvature1 = self._spline_kinematics(a, endpoint, x, index)
            vx1, vy1 = tangent1
            if b in self.lines:
                p1, p2, _ax, _ay, _bx, _by, ux, uy, _length = self._line(x, index, b)
                line_endpoint = con.get("other_endpoint")
                if line_endpoint not in ("start", "end"):
                    raise SolverError(f"{cid}: curvature needs an explicit line endpoint")
                lx, ly = self._pt(x, index, p1 if line_endpoint == "start" else p2)
                orientation = float(con.get("orientation", 1.0))
                return [
                    pos1[0] - lx,
                    pos1[1] - ly,
                    _oriented_angle(vx1, vy1, ux, uy, orientation),
                    curvature1,
                ]
            if b in self.circles:
                _center, cx, cy, radius = self._circle(x, index, b)
                rx, ry = pos1[0] - cx, pos1[1] - cy
                radial = _len2(rx, ry)
                if radial <= GEOMETRY_TOL:
                    raise SolverError(f"{cid}: spline endpoint at circle center is degenerate")
                orientation = float(con.get("orientation", 1.0))
                circle_direction = float(con.get("circle_direction", 1.0))
                tangent_ccw = (-ry, rx)
                return [
                    radial - radius,
                    _oriented_angle(vx1, vy1, tangent_ccw[0], tangent_ccw[1], orientation),
                    curvature1 - circle_direction / radius,
                ]
            if b in self.splines:
                pos2, tangent2, curvature2 = self._spline_kinematics(
                    b, con.get("other_endpoint"), x, index
                )
                vx2, vy2 = tangent2
                orientation = float(con.get("orientation", 1.0))
                return [
                    pos1[0] - pos2[0],
                    pos1[1] - pos2[1],
                    _oriented_angle(vx1, vy1, vx2, vy2, orientation),
                    curvature1 - orientation * curvature2,
                ]
            raise SolverError(f"{cid}: curvature needs an open spline endpoint and line, circle, or open spline")

        raise SolverError(f"unknown constraint {kind!r}")

    def _residuals(self, x: list[float], *, include_pins: bool = True):
        _names, index = self._var_index()
        residuals: list[float] = []
        owners: list[str] = []
        for con in self.constraints:
            values = self._constraint_values(con, x, index)
            residuals.extend(values)
            owners.extend([con["id"]] * len(values))
        for aid, arc in self.arcs.items():
            if arc["mode"] == "center_start_end":
                center, start, end = [self._pt(x, index, pid) for pid in arc["points"]]
                residuals.append(math.dist(center, start)-math.dist(center, end))
                owners.append(f"arc:{aid}")
        if include_pins:
            for pid, px, py in self._pins:
                ax, ay = self._pt(x, index, pid)
                residuals.extend((ax - px, ay - py))
                owners.extend((f"pin:{pid}", f"pin:{pid}"))
        if any(not math.isfinite(value) for value in residuals):
            raise SolverError("constraint residual is non-finite")
        return residuals, owners

    def validate(self) -> None:
        x = self._pack()
        self._validate_vector(x)

    def _validate_vector(self, x: list[float]) -> None:
        if not self._valid_state(x):
            raise SolverError("Sketch contains non-finite coordinates or a non-positive radius")
        _names, index = self._var_index()
        for lid in self.lines:
            self._line(x, index, lid)
        for aid in self.arcs:
            self._circle(x, index, aid)
        for sid, spline in self.splines.items():
            points = spline.get("points") or []
            if len(points) < 2 or len(set(points)) < 2:
                raise SolverError(f"spline {sid!r} needs at least two distinct control points")
            if any(pid not in self.points for pid in points):
                raise SolverError(f"spline {sid!r} references missing control points")
        self._residuals(x, include_pins=False)

    def _valid_state(self, x: list[float]) -> bool:
        if any(not math.isfinite(value) for value in x):
            return False
        radius_start = len(self.points) * 2
        return all(value > GEOMETRY_TOL for value in x[radius_start:])

    def _jacobian(self, x: list[float], base, owners, *, include_pins: bool):
        if not base:
            return []
        angular_rows = set()
        offset = 0
        for con in self.constraints:
            count = 0
            while offset + count < len(owners) and owners[offset + count] == con["id"]:
                count += 1
            if con["kind"] == "angle":
                angular_rows.add(offset)
            elif con["kind"] == "curvature":
                angular_rows.add(offset + (1 if con.get("b") in self.circles else 2))
            offset += count
        jacobian = [[0.0] * len(x) for _ in base]
        for column, value in enumerate(x):
            step = 1e-6 * max(1.0, abs(value))
            plus = list(x)
            minus = list(x)
            plus[column] += step
            minus[column] -= step
            plus_values = minus_values = None
            if self._valid_state(plus):
                try:
                    plus_values, plus_owners = self._residuals(plus, include_pins=include_pins)
                    if plus_owners != owners:
                        plus_values = None
                except SolverError:
                    plus_values = None
            if self._valid_state(minus):
                try:
                    minus_values, minus_owners = self._residuals(minus, include_pins=include_pins)
                    if minus_owners != owners:
                        minus_values = None
                except SolverError:
                    minus_values = None
            if plus_values is not None and minus_values is not None:
                for row in range(len(base)):
                    plus_delta = _wrap_pi(plus_values[row] - base[row]) if row in angular_rows else plus_values[row] - base[row]
                    minus_delta = _wrap_pi(minus_values[row] - base[row]) if row in angular_rows else minus_values[row] - base[row]
                    jacobian[row][column] = (plus_delta - minus_delta) / (2.0 * step)
            elif plus_values is not None:
                for row in range(len(base)):
                    delta = _wrap_pi(plus_values[row] - base[row]) if row in angular_rows else plus_values[row] - base[row]
                    jacobian[row][column] = delta / step
            elif minus_values is not None:
                for row in range(len(base)):
                    delta = _wrap_pi(base[row] - minus_values[row]) if row in angular_rows else base[row] - minus_values[row]
                    jacobian[row][column] = delta / step
            else:
                raise SolverError("could not linearize a degenerate constraint state")
        if any(not math.isfinite(value) for row in jacobian for value in row):
            raise SolverError("constraint Jacobian contains non-finite values")
        return jacobian

    def _analyze(self, x: list[float], *, include_pins: bool):
        residuals, owners = self._residuals(x, include_pins=include_pins)
        jacobian = self._jacobian(x, residuals, owners, include_pins=include_pins)
        by_constraint: dict[str, float] = {}
        row_groups: dict[str, list[list[float]]] = {}
        for residual, owner, row in zip(residuals, owners, jacobian):
            by_constraint[owner] = max(by_constraint.get(owner, 0.0), abs(residual))
            row_groups.setdefault(owner, []).append(row)
        persistent_rows = [row for con in self.constraints for row in row_groups.get(con["id"], [])]
        intrinsic_rows = [row for owner, rows in row_groups.items() if owner.startswith("arc:") for row in rows]
        persistent_rows.extend(intrinsic_rows)
        rank = _rank(persistent_rows)
        n = len(x)
        redundant: list[str] = []
        cumulative: list[list[float]] = list(intrinsic_rows)
        prior_rank = _rank(cumulative)
        for con in self.constraints:
            group = row_groups.get(con["id"], [])
            next_rows = cumulative + group
            next_rank = _rank(next_rows)
            if next_rank == prior_rank:
                redundant.append(con["id"])
            cumulative = next_rows
            prior_rank = next_rank
        return {
            "residuals": residuals,
            "owners": owners,
            "jacobian": jacobian,
            "constraint_residuals": by_constraint,
            "rank": rank,
            "dof": max(n - rank, 0),
            "redundant_constraint_ids": redundant,
            "residual": max((abs(value) for value in residuals), default=0.0),
        }

    def _descend(self, x, *, include_pins, refine_accepted=False):
        lam = 1e-4
        for _ in range(MAX_ITER):
            residuals, owners = self._residuals(x, include_pins=include_pins)
            jacobian = self._jacobian(x, residuals, owners, include_pins=include_pins)
            current_norm = _norm(residuals)
            if max((abs(value) for value in residuals), default=0.0) <= SOLVE_TOL:
                if refine_accepted:
                    return self._refine_accepted(x, include_pins=include_pins)
                break
            step = _lm_step(jacobian, residuals, lam)
            if step is None:
                lam = min(lam * 8.0, 1e12)
                continue
            accepted = False
            scale = 1.0
            while scale > 1e-5:
                trial = [x[i] + scale * step[i] for i in range(len(x))]
                if self._valid_state(trial):
                    try:
                        trial_residuals, _ = self._residuals(trial, include_pins=include_pins)
                    except SolverError:
                        trial_residuals = None
                    if trial_residuals is not None and _norm(trial_residuals) < current_norm:
                        x = trial
                        lam = max(lam / 3.0, 1e-10)
                        accepted = True
                        break
                scale *= 0.5
            if not accepted:
                lam = min(lam * 8.0, 1e12)
                if lam >= 1e12:
                    break
        return x

    def _refine_accepted(self, x, *, include_pins):
        """Best-effort polish below REFINE_TOL after the original SOLVE_TOL acceptance."""
        step_accepted = list(x)
        best = list(step_accepted)
        try:
            self._validate_vector(best)
            best_residuals, _ = self._residuals(best, include_pins=include_pins)
        except Exception:
            return step_accepted
        best_max = max((abs(value) for value in best_residuals), default=0.0)
        best_norm = _norm(best_residuals)
        lam = 1e-4
        for _ in range(REFINE_MAX_ITER):
            try:
                residuals, owners = self._residuals(x, include_pins=include_pins)
                jacobian = self._jacobian(x, residuals, owners, include_pins=include_pins)
                current_norm = _norm(residuals)
                if max((abs(value) for value in residuals), default=0.0) <= REFINE_TOL:
                    break
                step = _lm_step(jacobian, residuals, lam)
            except Exception:
                break
            if step is None:
                lam = min(lam * 8.0, 1e12)
                continue
            accepted = False
            scale = 1.0
            while scale > 1e-5:
                trial = [x[i] + scale * step[i] for i in range(len(x))]
                if self._valid_state(trial):
                    try:
                        self._validate_vector(trial)
                        trial_residuals, _ = self._residuals(trial, include_pins=include_pins)
                    except Exception:
                        trial_residuals = None
                    if trial_residuals is not None and _norm(trial_residuals) < current_norm:
                        x = trial
                        trial_max = max((abs(value) for value in trial_residuals), default=0.0)
                        trial_norm = _norm(trial_residuals)
                        if trial_max < best_max or (
                            trial_max == best_max and trial_norm < best_norm
                        ):
                            best = list(trial)
                            best_max = trial_max
                            best_norm = trial_norm
                        lam = max(lam / 3.0, 1e-10)
                        accepted = True
                        break
                scale *= 0.5
            if not accepted:
                lam = min(lam * 8.0, 1e12)
                if lam >= 1e12:
                    break
        return best

    def _tangent_side_seeds(self, x):
        """Restart points that place each unsatisfied line-circle tangent on its persisted side."""
        _names, index = self._var_index()
        rows = []
        for con in self.constraints:
            if con.get("kind") != "tangent":
                continue
            a, b = con.get("a"), con.get("b")
            if a in self.lines and b in self.circles:
                lid, cid = a, b
            elif b in self.lines and a in self.circles:
                lid, cid = b, a
            else:
                continue
            side = float(con.get("line_side", 1.0))
            try:
                pa, pb, ax, ay, _bx, _by, ux, uy, length = self._line(x, index, lid)
                center, cx, cy, radius = self._circle(x, index, cid)
            except SolverError:
                continue
            signed = _cross2(ux, uy, cx - ax, cy - ay) / length
            if abs(side * radius - signed) <= SOLVE_TOL:
                continue
            rows.append((pa, pb, center, -uy / length, ux / length, side * radius - signed))
        seeds = []
        for move_circle in (False, True) if rows else ():
            seed = list(x)
            for pa, pb, center, nx, ny, delta in rows:
                moved, shift = ((center,), delta) if move_circle else (tuple(dict.fromkeys((pa, pb))), -delta)
                for pid in moved:
                    seed[index[f"{pid}.x"]] += shift * nx
                    seed[index[f"{pid}.y"]] += shift * ny
            seeds.append(seed)
        return seeds

    def _optimize(self, initial=None, *, include_pins=True, detect_conflicts=True, refine_accepted=False):
        x = list(initial if initial is not None else self._pack())
        if not self._valid_state(x):
            return self._failure("degenerate", "Sketch contains non-finite coordinates or a non-positive radius")
        start = list(x)
        try:
            self._validate_vector(x)
            x = self._descend(x, include_pins=include_pins, refine_accepted=refine_accepted)
            if not self._valid_state(x):
                return self._failure("degenerate", "Solver produced invalid geometry")
            self._validate_vector(x)
            analysis = self._analyze(x, include_pins=include_pins)
            if analysis["residual"] > SOLVE_TOL:
                for seed in self._tangent_side_seeds(start):
                    if not self._valid_state(seed):
                        continue
                    try:
                        candidate = self._descend(
                            seed, include_pins=include_pins, refine_accepted=refine_accepted,
                        )
                        if not self._valid_state(candidate):
                            continue
                        candidate_analysis = self._analyze(candidate, include_pins=include_pins)
                    except (SolverError, KeyError, ValueError, OverflowError, ZeroDivisionError):
                        continue
                    if candidate_analysis["residual"] <= SOLVE_TOL:
                        x, analysis = candidate, candidate_analysis
                        break
        except (SolverError, KeyError, ValueError, OverflowError, ZeroDivisionError) as exc:
            return self._failure("degenerate", str(exc) or "Invalid or degenerate sketch geometry")

        if analysis["residual"] <= SOLVE_TOL:
            status = "underconstrained" if analysis["dof"] > 0 else "solved"
            return self._result(x, status, analysis)

        conflicts = self._find_conflicts(x, analysis, include_pins=include_pins) if detect_conflicts else []
        if conflicts:
            return self._result(
                x,
                "overconstrained",
                analysis,
                diagnosis="Unsatisfied constraints: " + ", ".join(conflicts),
                conflict_constraint_ids=conflicts,
                failure_type="inconsistent_constraints",
            )
        return self._result(
            x,
            "numerical_failure",
            analysis,
            diagnosis="Solver did not reach the residual tolerance; no conflicting set was established",
            failure_type="numerical_or_degenerate",
        )

    def _find_conflicts(self, x, analysis, *, include_pins):
        candidates = [con["id"] for con in self.constraints]
        implicated: list[str] = []
        for cid in candidates:
            probe = self._copy_for_probe()
            probe.constraints = [con for con in probe.constraints if con["id"] != cid]
            result = probe._optimize(x, include_pins=include_pins, detect_conflicts=False)
            if result.get("ok"):
                implicated.append(cid)
        if implicated:
            return implicated
        if include_pins and self._pins:
            probe = self._copy_for_probe()
            probe.clear_pins()
            result = probe._optimize(x, include_pins=False, detect_conflicts=False)
            if result.get("ok"):
                point_ids = {pid for pid, _px, _py in self._pins}
                related = []
                for con in self.constraints:
                    snapshot = con.get("snapshot") or {}
                    refs = {con.get(key) for key in ("a", "b", "line")}
                    refs |= set(snapshot.get("points", {}))
                    if refs & point_ids or any(pid in refs for pid in point_ids):
                        related.append(con["id"])
                return related
        return []

    def _copy_for_probe(self):
        probe = ConstraintSystem()
        probe.points = copy.deepcopy(self.points)
        probe.lines = copy.deepcopy(self.lines)
        probe.circles = copy.deepcopy(self.circles)
        probe.arcs = copy.deepcopy(self.arcs)
        probe.splines = copy.deepcopy(self.splines)
        probe.constraints = copy.deepcopy(self.constraints)
        probe._pins = list(self._pins)
        return probe

    def _failure(self, status: str, diagnosis: str):
        return {
            "status": status,
            "dof": None,
            "can_drag": False,
            "ok": False,
            "diagnosis": diagnosis,
            "failure_type": status,
            "residual": None,
            "constraint_residuals": {},
            "constraint_row_residuals": {},
            "rank": 0,
            "redundant_constraint_ids": [],
            "conflict_constraint_ids": [],
            "points": copy.deepcopy(self.points),
            "circles": copy.deepcopy(self.circles),
            "lines": {lid: [a, b] for lid, (a, b) in self.lines.items()},
        }

    def _result(
        self,
        x,
        status,
        analysis,
        *,
        diagnosis=None,
        conflict_constraint_ids=None,
        failure_type=None,
    ):
        by_rows: dict[str, list[float]] = {}
        for residual, owner in zip(analysis["residuals"], analysis["owners"]):
            by_rows.setdefault(owner, []).append(float(residual))
        points = {}
        circles = {}
        i = 0
        for pid in self.points:
            points[pid] = [float(x[i]), float(x[i + 1])]
            i += 2
        for cid, circle in self.circles.items():
            center_id = circle["center"]
            circles[cid] = {
                "center": center_id,
                "r": float(x[i]),
                "c": points[center_id][:],
            }
            i += 1
        return {
            "status": status,
            "dof": int(analysis["dof"]),
            "can_drag": status == "underconstrained",
            "ok": status in ("solved", "underconstrained"),
            "diagnosis": diagnosis,
            "failure_type": failure_type,
            "residual": float(analysis["residual"]),
            "constraint_residuals": copy.deepcopy(analysis["constraint_residuals"]),
            "constraint_row_residuals": by_rows,
            "rank": int(analysis["rank"]),
            "redundant_constraint_ids": list(analysis["redundant_constraint_ids"]),
            "conflict_constraint_ids": list(conflict_constraint_ids or []),
            "conflict_analysis": "leave-one-constraint-out; implicated set, not a minimal proof"
            if conflict_constraint_ids
            else None,
            "points": points,
            "circles": circles,
            "lines": {lid: [a, b] for lid, (a, b) in self.lines.items()},
        }

    def solve(self, *, refine_accepted=False) -> dict:
        out = self._optimize(refine_accepted=refine_accepted)
        if out.get("ok"):
            for pid, xy in out["points"].items():
                self.points[pid] = list(xy)
            for cid, circle in out["circles"].items():
                self.circles[cid]["r"] = circle["r"]
        return out

    def drag(self, pid: str, u: float, v: float, *, refine_accepted=False) -> dict:
        """Temporarily pin one point, solve, then report persistent DOF."""
        if pid not in self.points:
            raise SolverError(f"drag missing point {pid}")
        probe = self._copy_for_probe()
        probe.pin(pid, u, v)
        dragged = probe._optimize(include_pins=True, refine_accepted=refine_accepted)
        if not dragged.get("ok"):
            dragged["dragged"] = pid
            return dragged

        candidate = [coord for point in dragged["points"].values() for coord in point]
        candidate.extend(dragged["circles"][cid]["r"] for cid in self.circles)
        probe.clear_pins()
        try:
            persistent = probe._analyze(candidate, include_pins=False)
        except (SolverError, KeyError, ValueError, OverflowError) as exc:
            failed = probe._failure("degenerate", str(exc))
            failed["dragged"] = pid
            return failed
        status = "underconstrained" if persistent["dof"] > 0 else "solved"
        result = probe._result(candidate, status, persistent)
        result["dragged"] = pid
        if result["ok"]:
            self.points = copy.deepcopy(result["points"])
            for cid, circle in result["circles"].items():
                self.circles[cid]["r"] = circle["r"]
        return result


def _norm(values: list[float]) -> float:
    return math.sqrt(sum(value * value for value in values))


def _lm_step(jacobian: list[list[float]], residuals: list[float], lam: float):
    m = len(jacobian)
    n = len(jacobian[0]) if jacobian else 0
    if not n or not m:
        return [0.0] * n
    if m <= n:
        matrix = [[0.0] * m for _ in range(m)]
        for i in range(m):
            for k in range(m):
                matrix[i][k] = sum(jacobian[i][p] * jacobian[k][p] for p in range(n))
            matrix[i][i] += lam
        multipliers = _solve_dense(matrix, residuals[:])
        if multipliers is None:
            return None
        return [-sum(jacobian[i][p] * multipliers[i] for i in range(m)) for p in range(n)]
    matrix = [[0.0] * n for _ in range(n)]
    vector = [0.0] * n
    for i in range(m):
        for p in range(n):
            vector[p] -= jacobian[i][p] * residuals[i]
            if jacobian[i][p] == 0:
                continue
            for q in range(n):
                matrix[p][q] += jacobian[i][p] * jacobian[i][q]
    for i in range(n):
        matrix[i][i] += lam
    return _solve_dense(matrix, vector)


def _solve_dense(matrix: list[list[float]], vector: list[float]):
    n = len(vector)
    augmented = [row[:] + [vector[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda row: abs(augmented[row][col]))
        best = abs(augmented[pivot][col])
        if best < 1e-18:
            return None
        if pivot != col:
            augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        divisor = augmented[col][col]
        for j in range(col, n + 1):
            augmented[col][j] /= divisor
        for row in range(n):
            if row == col:
                continue
            factor = augmented[row][col]
            if factor == 0:
                continue
            for j in range(col, n + 1):
                augmented[row][j] -= factor * augmented[col][j]
    result = [augmented[i][n] for i in range(n)]
    return result if all(math.isfinite(value) for value in result) else None


def _rank(jacobian: list[list[float]]) -> int:
    if not jacobian:
        return 0
    rows, columns = len(jacobian), len(jacobian[0])
    matrix = [row[:] for row in jacobian]
    rank = 0
    pivot_row = 0
    for column in range(columns):
        pivot = max(range(pivot_row, rows), key=lambda row: abs(matrix[row][column]), default=None)
        if pivot is None or abs(matrix[pivot][column]) <= RANK_TOL:
            continue
        matrix[pivot_row], matrix[pivot] = matrix[pivot], matrix[pivot_row]
        scale = matrix[pivot_row][column]
        for j in range(column, columns):
            matrix[pivot_row][j] /= scale
        for row in range(rows):
            if row == pivot_row:
                continue
            factor = matrix[row][column]
            if factor == 0:
                continue
            for j in range(column, columns):
                matrix[row][j] -= factor * matrix[pivot_row][j]
        rank += 1
        pivot_row += 1
        if pivot_row == rows:
            break
    return rank
