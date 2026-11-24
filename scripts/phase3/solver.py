#!/usr/bin/env python3
"""Independent 2D geometric constraint solver.

SolveSpace-equivalent: constraints are residual equations, solved with
damped Newton / Levenberg–Marquardt. Not usd-brep. Not a 3D assembly
solver. Not joints.

First constraint set: coincident, horizontal, vertical, parallel,
tangent, linear distance, radial dimension. Arcs share radius + endpoint
on-circle residuals with circles.
"""

from __future__ import annotations

import math
from typing import Any

TOL = 1e-7
RANK_TOL = 1e-8
MAX_ITER = 40


class SolverError(RuntimeError):
    """Sketch failed to solve or is inconsistent."""


def _cross2(ax, ay, bx, by) -> float:
    return ax * by - ay * bx


def _len2(ax, ay) -> float:
    return math.hypot(ax, ay)


class ConstraintSystem:
    """Points + circles + arcs + residual constraints."""

    def __init__(self):
        self.points: dict[str, list[float]] = {}
        self.lines: dict[str, tuple[str, str]] = {}
        self.circles: dict[str, dict[str, Any]] = {}
        self.arcs: dict[str, dict[str, Any]] = {}
        self.constraints: list[dict[str, Any]] = []
        self._pins: list[tuple[str, float, float]] = []

    def add_point(self, pid: str, x: float, y: float) -> str:
        self.points[pid] = [float(x), float(y)]
        return pid

    def add_line(self, lid: str, a: str, b: str) -> str:
        if a not in self.points or b not in self.points:
            raise SolverError(f"line {lid} references missing points")
        self.lines[lid] = (a, b)
        return lid

    def add_circle(self, cid: str, center: str, radius: float) -> str:
        if center not in self.points:
            raise SolverError(f"circle {cid} references missing center")
        if radius <= 0:
            raise SolverError(f"circle {cid} radius must be positive")
        self.circles[cid] = {"center": center, "r": float(radius)}
        return cid

    def add_arc(
        self,
        aid: str,
        center: str,
        start: str,
        end: str,
        radius: float,
        *,
        ccw: bool = True,
    ) -> str:
        if center not in self.points:
            raise SolverError(f"arc {aid} references missing center")
        if start not in self.points or end not in self.points:
            raise SolverError(f"arc {aid} references missing endpoints")
        if radius <= 0:
            raise SolverError(f"arc {aid} radius must be positive")
        self.arcs[aid] = {
            "center": center,
            "start": start,
            "end": end,
            "r": float(radius),
            "ccw": bool(ccw),
        }
        return aid

    def add_constraint(self, kind: str, **kwargs) -> dict:
        cid = kwargs.pop("id", None) or f"c{len(self.constraints) + 1}"
        row = {"id": cid, "kind": kind, **kwargs}
        self.constraints.append(row)
        return row

    def pin(self, pid: str, x: float, y: float) -> None:
        if pid not in self.points:
            raise SolverError(f"pin missing point {pid}")
        self._pins.append((pid, float(x), float(y)))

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
            index[f"{pid}.x"] = len(names)
            names.append(f"{pid}.x")
            index[f"{pid}.y"] = len(names)
            names.append(f"{pid}.y")
        for rid in self._radial_ids():
            index[f"{rid}.r"] = len(names)
            names.append(f"{rid}.r")
        return names, index

    def _pack(self) -> list[float]:
        x: list[float] = []
        for pid in self.points:
            x.extend(self.points[pid])
        for rid in self._radial_ids():
            x.append(float(self._radial_bucket(rid)["r"]))
        return x

    def _unpack(self, x: list[float]) -> None:
        i = 0
        for pid in self.points:
            self.points[pid] = [float(x[i]), float(x[i + 1])]
            i += 2
        for rid in self._radial_ids():
            self._radial_bucket(rid)["r"] = max(float(x[i]), 1e-6)
            i += 1

    def _pt(self, x: list[float], index: dict[str, int], pid: str) -> tuple[float, float]:
        return x[index[f"{pid}.x"]], x[index[f"{pid}.y"]]

    def _point_on_radius(self, label, center, pid, rid, x, index, row) -> None:
        cx, cy = self._pt(x, index, center)
        px, py = self._pt(x, index, pid)
        rval = x[index[f"{rid}.r"]]
        dx, dy = px - cx, py - cy
        length = _len2(dx, dy)
        if length < 1e-12:
            row(label, -rval, {f"{rid}.r": -1.0, f"{pid}.x": 1.0})
            return
        inv = 1.0 / length
        row(
            label,
            length - rval,
            {
                f"{pid}.x": dx * inv,
                f"{pid}.y": dy * inv,
                f"{center}.x": -dx * inv,
                f"{center}.y": -dy * inv,
                f"{rid}.r": -1.0,
            },
        )

    def _residuals(self, x: list[float]) -> tuple[list[float], list[list[float]], list[str]]:
        names, index = self._var_index()
        n = len(names)
        r: list[float] = []
        J: list[list[float]] = []
        labels: list[str] = []

        def row(label: str, value: float, grads: dict[str, float]) -> None:
            r.append(value)
            jac = [0.0] * n
            for key, g in grads.items():
                jac[index[key]] = g
            J.append(jac)
            labels.append(label)

        # Arc endpoints must lie on the arc radius (built-in geometry).
        for aid, arc in self.arcs.items():
            self._point_on_radius(f"{aid}.start", arc["center"], arc["start"], aid, x, index, row)
            self._point_on_radius(f"{aid}.end", arc["center"], arc["end"], aid, x, index, row)

        for con in self.constraints:
            kind = con["kind"]
            cid = con["id"]
            if kind == "coincident":
                ax, ay = self._pt(x, index, con["a"])
                bx, by = self._pt(x, index, con["b"])
                row(f"{cid}.x", ax - bx, {f"{con['a']}.x": 1.0, f"{con['b']}.x": -1.0})
                row(f"{cid}.y", ay - by, {f"{con['a']}.y": 1.0, f"{con['b']}.y": -1.0})
            elif kind == "horizontal":
                a, b = self.lines[con["a"]]
                _ax, ay = self._pt(x, index, a)
                _bx, by = self._pt(x, index, b)
                row(cid, by - ay, {f"{b}.y": 1.0, f"{a}.y": -1.0})
            elif kind == "vertical":
                a, b = self.lines[con["a"]]
                ax, _ay = self._pt(x, index, a)
                bx, _by = self._pt(x, index, b)
                row(cid, bx - ax, {f"{b}.x": 1.0, f"{a}.x": -1.0})
            elif kind == "parallel":
                a1, b1 = self.lines[con["a"]]
                a2, b2 = self.lines[con["b"]]
                ax, ay = self._pt(x, index, a1)
                bx, by = self._pt(x, index, b1)
                cx, cy = self._pt(x, index, a2)
                dx, dy = self._pt(x, index, b2)
                ux, uy = bx - ax, by - ay
                vx, vy = dx - cx, dy - cy
                lu, lv = _len2(ux, uy), _len2(vx, vy)
                if lu < 1e-12 or lv < 1e-12:
                    row(cid, 1.0, {f"{b1}.x": 1.0})
                    continue
                cross = _cross2(ux, uy, vx, vy)
                scale = lu * lv
                s = cross / scale
                inv = 1.0 / scale
                row(
                    cid,
                    s,
                    {
                        f"{a1}.x": (-vy) * inv - s * (-ux) / (lu * lu),
                        f"{a1}.y": vx * inv - s * (-uy) / (lu * lu),
                        f"{b1}.x": vy * inv - s * ux / (lu * lu),
                        f"{b1}.y": (-vx) * inv - s * uy / (lu * lu),
                        f"{a2}.x": uy * inv - s * (-vx) / (lv * lv),
                        f"{a2}.y": (-ux) * inv - s * (-vy) / (lv * lv),
                        f"{b2}.x": (-uy) * inv - s * vx / (lv * lv),
                        f"{b2}.y": ux * inv - s * vy / (lv * lv),
                    },
                )
            elif kind == "tangent":
                self._tangent_rows(con, x, index, row)
            elif kind == "distance":
                self._distance_rows(con, x, index, row)
            elif kind == "radius":
                target_id = con["a"]
                if target_id not in self.circles and target_id not in self.arcs:
                    raise SolverError(f"{cid}: radius needs a circle or arc")
                rval = x[index[f"{target_id}.r"]]
                target = float(con["value"])
                row(cid, rval - target, {f"{target_id}.r": 1.0})
            elif kind == "concentric":
                self._concentric_rows(con, x, index, row)
            elif kind == "equal":
                self._equal_rows(con, x, index, row)
            else:
                raise SolverError(f"unknown constraint {kind!r}")

        for pid, px, py in self._pins:
            ax, ay = self._pt(x, index, pid)
            row(f"pin:{pid}.x", ax - px, {f"{pid}.x": 1.0})
            row(f"pin:{pid}.y", ay - py, {f"{pid}.y": 1.0})
        return r, J, labels

    def _distance_rows(self, con, x, index, row) -> None:
        cid = con["id"]
        target = float(con["value"])
        if con.get("a") in self.lines and "b" not in con:
            p1, p2 = self.lines[con["a"]]
        else:
            p1, p2 = con["a"], con["b"]
        ax, ay = self._pt(x, index, p1)
        bx, by = self._pt(x, index, p2)
        dx, dy = bx - ax, by - ay
        length = _len2(dx, dy)
        if length < 1e-12:
            row(cid, -target, {f"{p2}.x": 1.0, f"{p1}.x": -1.0})
            return
        inv = 1.0 / length
        row(
            cid,
            length - target,
            {
                f"{p1}.x": -dx * inv,
                f"{p1}.y": -dy * inv,
                f"{p2}.x": dx * inv,
                f"{p2}.y": dy * inv,
            },
        )

    def _curve_center_r(self, eid: str):
        if eid in self.circles:
            return self.circles[eid]["center"], eid
        if eid in self.arcs:
            return self.arcs[eid]["center"], eid
        return None, None

    def _concentric_rows(self, con, x, index, row) -> None:
        cid = con["id"]
        a, b = con["a"], con["b"]
        ca, _ = self._curve_center_r(a)
        cb, _ = self._curve_center_r(b)
        if ca is None or cb is None:
            raise SolverError(f"{cid}: concentric needs two circles or arcs")
        ax, ay = self._pt(x, index, ca)
        bx, by = self._pt(x, index, cb)
        row(f"{cid}.x", ax - bx, {f"{ca}.x": 1.0, f"{cb}.x": -1.0})
        row(f"{cid}.y", ay - by, {f"{ca}.y": 1.0, f"{cb}.y": -1.0})

    def _equal_rows(self, con, x, index, row) -> None:
        cid = con["id"]
        a, b = con["a"], con["b"]
        # Equal radii (circles/arcs).
        if (a in self.circles or a in self.arcs) and (b in self.circles or b in self.arcs):
            ra = x[index[f"{a}.r"]]
            rb = x[index[f"{b}.r"]]
            row(cid, ra - rb, {f"{a}.r": 1.0, f"{b}.r": -1.0})
            return
        # Equal line lengths.
        if a in self.lines and b in self.lines:
            a1, a2 = self.lines[a]
            b1, b2 = self.lines[b]
            ax, ay = self._pt(x, index, a1)
            bx, by = self._pt(x, index, a2)
            cx, cy = self._pt(x, index, b1)
            dx, dy = self._pt(x, index, b2)
            ux, uy = bx - ax, by - ay
            vx, vy = dx - cx, dy - cy
            la, lb = _len2(ux, uy), _len2(vx, vy)
            if la < 1e-12:
                row(cid, -lb, {f"{a2}.x": 1.0})
                return
            if lb < 1e-12:
                row(cid, la, {f"{b2}.x": 1.0})
                return
            inva, invb = 1.0 / la, 1.0 / lb
            row(
                cid,
                la - lb,
                {
                    f"{a1}.x": -ux * inva,
                    f"{a1}.y": -uy * inva,
                    f"{a2}.x": ux * inva,
                    f"{a2}.y": uy * inva,
                    f"{b1}.x": vx * invb,
                    f"{b1}.y": vy * invb,
                    f"{b2}.x": -vx * invb,
                    f"{b2}.y": -vy * invb,
                },
            )
            return
        raise SolverError(f"{cid}: equal needs two circles/arcs or two lines")

    def _tangent_rows(self, con, x, index, row) -> None:
        cid = con["id"]
        a, b = con["a"], con["b"]
        if a in self.lines and (b in self.circles or b in self.arcs):
            lid, cidc = a, b
        elif b in self.lines and (a in self.circles or a in self.arcs):
            lid, cidc = b, a
        elif (a in self.circles or a in self.arcs) and (b in self.circles or b in self.arcs):
            self._circle_circle_tangent(con, x, index, row)
            return
        else:
            raise SolverError(f"{cid}: tangent needs a line+circle/arc or two circles/arcs")
        p1, p2 = self.lines[lid]
        center, _ = self._curve_center_r(cidc)
        ax, ay = self._pt(x, index, p1)
        bx, by = self._pt(x, index, p2)
        cx, cy = self._pt(x, index, center)
        rval = x[index[f"{cidc}.r"]]
        ux, uy = bx - ax, by - ay
        wx, wy = cx - ax, cy - ay
        cross = _cross2(ux, uy, wx, wy)
        elen = _len2(ux, uy)
        if elen < 1e-12:
            row(cid, -rval, {f"{cidc}.r": -1.0})
            return
        dist = cross / elen
        side = 1.0 if dist >= 0 else -1.0
        inv = 1.0 / elen
        inv3 = 1.0 / (elen ** 3)
        row(
            cid,
            dist - side * rval,
            {
                f"{p1}.x": (by - cy) * inv + cross * ux * inv3,
                f"{p1}.y": (cx - bx) * inv + cross * uy * inv3,
                f"{p2}.x": (cy - ay) * inv - cross * ux * inv3,
                f"{p2}.y": (ax - cx) * inv - cross * uy * inv3,
                f"{center}.x": -(by - ay) * inv,
                f"{center}.y": (bx - ax) * inv,
                f"{cidc}.r": -side,
            },
        )

    def _circle_circle_tangent(self, con, x, index, row) -> None:
        cid = con["id"]
        c1, c2 = con["a"], con["b"]
        p1, _ = self._curve_center_r(c1)
        p2, _ = self._curve_center_r(c2)
        if p1 is None or p2 is None:
            raise SolverError(f"{cid}: tangent needs two circles/arcs")
        ax, ay = self._pt(x, index, p1)
        bx, by = self._pt(x, index, p2)
        r1 = x[index[f"{c1}.r"]]
        r2 = x[index[f"{c2}.r"]]
        dx, dy = bx - ax, by - ay
        sign = -1.0 if con.get("inner") else 1.0
        target = r1 + sign * r2
        row(
            cid,
            dx * dx + dy * dy - target * target,
            {
                f"{p1}.x": -2 * dx,
                f"{p1}.y": -2 * dy,
                f"{p2}.x": 2 * dx,
                f"{p2}.y": 2 * dy,
                f"{c1}.r": -2 * target,
                f"{c2}.r": -2 * target * sign,
            },
        )

    def solve(self) -> dict:
        x = self._pack()
        n = len(x)
        if n == 0:
            return self._result("solved", 0, [], [], "empty sketch")
        lam = 1e-4
        last_r: list[float] = []
        last_J: list[list[float]] = []
        last_labels: list[str] = []
        for _ in range(MAX_ITER):
            r, J, labels = self._residuals(x)
            last_r, last_J, last_labels = r, J, labels
            if not r:
                self._unpack(x)
                return self._result("underconstrained", n, r, labels, None)
            if max(abs(v) for v in r) < TOL:
                break
            dx = _lm_step(J, r, lam)
            if dx is None:
                lam *= 8
                continue
            accepted = False
            scale = 1.0
            while scale > 1e-4:
                trial = [x[i] + scale * dx[i] for i in range(n)]
                r2, _, _ = self._residuals(trial)
                if _norm(r2) < _norm(r) * (1.0 - 1e-4 * scale):
                    x = trial
                    lam = max(lam / 3.0, 1e-8)
                    accepted = True
                    break
                scale *= 0.5
            if not accepted:
                lam *= 8
                if lam > 1e8:
                    break
        self._unpack(x)
        r, J, labels = last_r, last_J, last_labels
        rank = _rank(J)
        dof = max(n - rank, 0)
        resid = max((abs(v) for v in r), default=0.0)
        if resid > 1e-4:
            diagnosis = self._diagnose(r, labels)
            return self._result("overconstrained", dof, r, labels, diagnosis)
        if dof > 0:
            return self._result("underconstrained", dof, r, labels, None)
        return self._result("solved", 0, r, labels, None)

    def drag(self, pid: str, u: float, v: float) -> dict:
        """Pin a point to (u, v) and re-solve. Under-constrained sketches move."""
        if pid not in self.points:
            raise SolverError(f"drag missing point {pid}")
        self.clear_pins()
        self.pin(pid, u, v)
        try:
            out = self.solve()
        finally:
            self.clear_pins()
        out["dragged"] = pid
        if out["status"] == "overconstrained":
            out["diagnosis"] = out.get("diagnosis") or f"{pid} cannot drag (over-constrained)"
        return out

    def _conflict_ids(self, residuals, labels) -> list[str]:
        worst = sorted(
            ((abs(residuals[i]), labels[i]) for i in range(len(residuals))),
            reverse=True,
        )
        names = [name for val, name in worst if val > 1e-4]
        known = {str(c.get("id") or "") for c in self.constraints if c.get("id")}
        found: list[str] = []
        for name in names:
            prefix = name.split(".")[0]
            match = None
            if prefix in known:
                match = prefix
            else:
                for cid in known:
                    if name.startswith(cid):
                        match = cid
                        break
            if match and match not in found:
                found.append(match)
        if not found:
            for name in names[:4]:
                prefix = name.split(".")[0]
                if prefix and prefix not in found:
                    found.append(prefix)
        return found[:6]

    def _diagnose(self, residuals, labels) -> str:
        culprits = self._conflict_ids(residuals, labels)
        if not culprits:
            return "over-constrained (inconsistent residuals)"
        return "over-constrained: " + ", ".join(culprits)

    def _result(self, status, dof, residuals, labels, diagnosis) -> dict:
        conflicts = self._conflict_ids(residuals, labels) if status == "overconstrained" else []
        return {
            "status": status,
            "dof": int(dof),
            "can_drag": status == "underconstrained",
            "ok": status in ("solved", "underconstrained"),
            "diagnosis": diagnosis,
            "conflicts": conflicts,
            "residual": max((abs(v) for v in residuals), default=0.0),
            "points": {pid: [float(p[0]), float(p[1])] for pid, p in self.points.items()},
            "circles": {
                cid: {
                    "center": circ["center"],
                    "r": float(circ["r"]),
                    "c": list(self.points[circ["center"]]),
                }
                for cid, circ in self.circles.items()
            },
            "arcs": {
                aid: {
                    "center": arc["center"],
                    "start": arc["start"],
                    "end": arc["end"],
                    "r": float(arc["r"]),
                    "ccw": bool(arc.get("ccw", True)),
                }
                for aid, arc in self.arcs.items()
            },
            "lines": {lid: [a, b] for lid, (a, b) in self.lines.items()},
        }


def _norm(v: list[float]) -> float:
    return math.sqrt(sum(a * a for a in v))


def _lm_step(J: list[list[float]], r: list[float], lam: float) -> list[float] | None:
    m = len(J)
    n = len(J[0]) if J else 0
    if n == 0:
        return []
    if m <= n:
        # min-norm: (J J^T + λI) μ = r,  dx = -J^T μ
        a = [[0.0] * m for _ in range(m)]
        for i in range(m):
            for k in range(m):
                a[i][k] = sum(J[i][p] * J[k][p] for p in range(n))
            a[i][i] += lam
        mu = _solve_dense(a, r[:])
        if mu is None:
            return None
        return [-sum(J[i][p] * mu[i] for i in range(m)) for p in range(n)]
    a = [[0.0] * n for _ in range(n)]
    b = [0.0] * n
    for i in range(m):
        for p in range(n):
            b[p] -= J[i][p] * r[i]
            jp = J[i][p]
            if jp == 0:
                continue
            for q in range(n):
                a[p][q] += jp * J[i][q]
    for i in range(n):
        a[i][i] += lam
    return _solve_dense(a, b)


def _solve_dense(a: list[list[float]], b: list[float]) -> list[float] | None:
    n = len(b)
    mat = [row[:] + [b[i]] for i, row in enumerate(a)]
    for col in range(n):
        pivot = col
        best = abs(mat[col][col])
        for row in range(col + 1, n):
            val = abs(mat[row][col])
            if val > best:
                best = val
                pivot = row
        if best < RANK_TOL:
            return None
        if pivot != col:
            mat[col], mat[pivot] = mat[pivot], mat[col]
        div = mat[col][col]
        for j in range(col, n + 1):
            mat[col][j] /= div
        for row in range(n):
            if row == col:
                continue
            fac = mat[row][col]
            if fac == 0:
                continue
            for j in range(col, n + 1):
                mat[row][j] -= fac * mat[col][j]
    return [mat[i][n] for i in range(n)]


def _rank(J: list[list[float]]) -> int:
    if not J:
        return 0
    m, n = len(J), len(J[0])
    a = [row[:] for row in J]
    rank = 0
    row = 0
    for col in range(n):
        pivot = None
        best = RANK_TOL
        for i in range(row, m):
            if abs(a[i][col]) > best:
                best = abs(a[i][col])
                pivot = i
        if pivot is None:
            continue
        a[row], a[pivot] = a[pivot], a[row]
        scale = a[row][col]
        for j in range(col, n):
            a[row][j] /= scale
        for i in range(m):
            if i == row:
                continue
            fac = a[i][col]
            if fac == 0:
                continue
            for j in range(col, n):
                a[i][j] -= fac * a[row][j]
        rank += 1
        row += 1
        if row == m:
            break
    return rank
