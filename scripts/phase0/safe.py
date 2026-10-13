"""User-facing script solids. usd-brep stays pinned where it is correct.

Broken usd-brep paths (scale-mirror union, public oblique linear_sweep,
cross-brep fillet, remove_fillet) are not called. Those ops use a 180°
rotate union, non_manifold_linear_sweep, own-body edges, or a pre-fillet
copy — or OCCT, then convert back when usd-brep can read .brep.

No viewport, sketch, or feature tree.
"""

from __future__ import annotations

import math
import tempfile
from pathlib import Path
from typing import Any, Sequence

PINNED_KERNEL = "1.0.0"
VOLUME_ACCURACY = 1e-6
ORTHOGONAL_DOT_MIN = 0.999


class RefusedProductApi(RuntimeError):
    """Kernel path that must not be sold as a product API."""


class KernelAssertError(RuntimeError):
    """Destructive call returned a body that failed geometry asserts."""


def usd_brep_available() -> bool:
    try:
        import usd_brep as sm
    except ImportError:
        return False
    version = getattr(sm, "__version__", None)
    return version is None or version == PINNED_KERNEL


def occt_available() -> bool:
    try:
        import OCP.BRepPrimAPI  # noqa: F401
    except ImportError:
        return False
    return True


def require_kernel():
    if not usd_brep_available():
        raise RuntimeError("usd-brep==1.0.0 is not loaded")
    import usd_brep as sm

    return sm


class Solid:
    """Backend-neutral solid with manifold/volume asserts."""

    def __init__(self, backend: str, raw: Any):
        self.backend = backend
        self.raw = raw

    def copy(self) -> "Solid":
        if self.backend == "usd-brep":
            return Solid("usd-brep", self.raw.copy())
        from OCP.BRepBuilderAPI import BRepBuilderAPI_Copy

        return Solid("occt", BRepBuilderAPI_Copy(self.raw).Shape())

    def is_manifold_solid(self) -> bool:
        if self.backend == "usd-brep":
            return bool(self.raw.is_manifold_solid())
        from OCP.BRepCheck import BRepCheck_Analyzer

        return bool(BRepCheck_Analyzer(self.raw).IsValid())

    def volume(self, relative_accuracy: float = VOLUME_ACCURACY) -> float:
        if self.backend == "usd-brep":
            import usd_brep as sm

            return float(sm.compute_volume(self.raw, relative_accuracy))
        from OCP.BRepGProp import BRepGProp
        from OCP.GProp import GProp_GProps

        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(self.raw, props)
        return float(props.Mass())

    def bounding_box(self, tight: bool = True):
        if self.backend == "usd-brep":
            return self.raw.bounding_box(tight)
        from OCP.BRepBndLib import BRepBndLib
        from OCP.Bnd import Bnd_Box

        box = Bnd_Box()
        BRepBndLib.Add_s(self.raw, box)
        xmin, ymin, zmin, xmax, ymax, zmax = box.Get()
        return (xmin, ymin, zmin), (xmax, ymax, zmax)

    def face_count(self) -> int:
        if self.backend == "usd-brep":
            return int(self.raw.face_count())
        from OCP.TopAbs import TopAbs_FACE
        from OCP.TopExp import TopExp_Explorer

        exp = TopExp_Explorer(self.raw, TopAbs_FACE)
        n = 0
        while exp.More():
            n += 1
            exp.Next()
        return n

    def to_usd_brep(self) -> "Solid":
        if self.backend == "usd-brep":
            return self
        if not usd_brep_available():
            return self
        from OCP.BRepTools import BRepTools

        sm = require_kernel()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "part.brep"
            BRepTools.Write_s(self.raw, str(path))
            # usd-brep OCCT bridge is file-level; try public readers.
            for reader in (
                lambda p: sm.Brep.read_from_file(str(p)),
                lambda p: getattr(sm, "read_brep", None) and sm.read_brep(str(p)),
            ):
                try:
                    raw = reader(path)
                    if raw:
                        return Solid("usd-brep", raw)
                except Exception:
                    continue
        return self


def assert_solid(body: Solid, *, label: str, min_volume: float = 1e-9) -> float:
    manifold = body.is_manifold_solid()
    volume = body.volume(VOLUME_ACCURACY)
    if not manifold or volume <= min_volume:
        raise KernelAssertError(
            f"{label}: manifold={manifold} volume={volume:.6f} "
            "(API success is not a pass)"
        )
    return volume


def is_oblique_direction(
    direction: Sequence[float], profile_normal: Sequence[float]
) -> bool:
    dx, dy, dz = direction
    nx, ny, nz = profile_normal
    dlen = math.sqrt(dx * dx + dy * dy + dz * dz)
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if dlen == 0 or nlen == 0:
        return True
    dot = abs((dx * nx + dy * ny + dz * nz) / (dlen * nlen))
    return dot < ORTHOGONAL_DOT_MIN


def refuse_cross_brep_fillet() -> None:
    raise RefusedProductApi(
        "cross-brep fillet_edges is not a product API; "
        "every edge must belong to the target body"
    )


def refuse_remove_fillet() -> None:
    raise RefusedProductApi("remove_fillet is not a product API")


def refuse_mirror_union() -> None:
    raise RefusedProductApi(
        "mirror-union (boolean after a reflecting scale) is not a product API"
    )


def _prefer_usd() -> bool:
    return usd_brep_available()


def _require_occt():
    if not occt_available():
        raise RuntimeError("OCP/OCCT is required when usd-brep cannot do this op")


def official_symmetric_part() -> Solid:
    """Issue #1 official box+cylinder (volume 2559.77, x=[-8, 30])."""
    if _prefer_usd():
        sm = require_kernel()
        part = sm.boolean_union(
            sm.create_box((0, -5, 0), 30, 10, 6).copy(),
            sm.create_cylinder((0, 0, 0), 8, 6).copy(),
        )
        out = Solid("usd-brep", part)
        assert_solid(out, label="official_symmetric_part")
        return out
    _require_occt()
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

    box = BRepPrimAPI_MakeBox(gp_Pnt(0, -5, 0), 30, 10, 6).Shape()
    cyl = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), 8, 6).Shape()
    out = Solid("occt", BRepAlgoAPI_Fuse(box, cyl).Shape())
    assert_solid(out, label="official_symmetric_part")
    return out


def box(origin=(0.0, 0.0, 0.0), length=10.0, width=10.0, height=10.0) -> Solid:
    if _prefer_usd():
        sm = require_kernel()
        out = Solid("usd-brep", sm.create_box(tuple(origin), length, width, height))
        assert_solid(out, label="box")
        return out
    _require_occt()
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.gp import gp_Pnt

    out = Solid(
        "occt",
        BRepPrimAPI_MakeBox(gp_Pnt(*origin), length, width, height).Shape(),
    )
    assert_solid(out, label="box")
    return out


def _occt_rotate_z180(shape):
    from math import pi

    from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
    from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

    tr = gp_Trsf()
    tr.SetRotation(gp_Ax1(gp_Pnt(0, 0, 0), gp_Dir(0, 0, 1)), pi)
    return BRepBuilderAPI_Transform(shape, tr, True).Shape()


def symmetric_union(body: Solid | None = None) -> Solid:
    """Union with a 180° rotate. Never boolean_union(a, scale-mirror(a))."""
    if body is None:
        body = official_symmetric_part()
    if body.backend == "usd-brep":
        sm = require_kernel()
        a = body.raw.copy()
        rotated = sm.rotate(a.copy(), (0, 0, 0), (0, 0, 1), 180.0)
        assert_solid(Solid("usd-brep", rotated), label="symmetric_union.rotate")
        out = Solid("usd-brep", sm.boolean_union(a.copy(), rotated.copy()))
        assert_solid(out, label="symmetric_union")
        return out
    _require_occt()
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse

    a = body.copy().raw
    rotated = _occt_rotate_z180(a)
    fused = BRepAlgoAPI_Fuse(a, rotated).Shape()
    out = Solid("occt", fused).to_usd_brep()
    assert_solid(out, label="symmetric_union")
    return out


def extrude(
    size_xy: tuple[float, float] = (2.0, 2.0),
    direction: Sequence[float] = (0.0, 0.0, 1.0),
    distance: float = 3.0,
    *,
    profile_normal: Sequence[float] = (0.0, 0.0, 1.0),
    curves=None,
) -> Solid:
    """Orthogonal: usd-brep linear_sweep. Oblique: non_manifold sweep or OCCT prism."""
    direction = tuple(direction)
    oblique = is_oblique_direction(direction, profile_normal)
    if _prefer_usd() and not oblique:
        sm = require_kernel()
        profile = curves if curves is not None else sm.create_rectangle((0, 0, 0), *size_xy)
        out = Solid("usd-brep", sm.linear_sweep(profile, direction, distance))
        assert_solid(out, label="extrude.ortho")
        return out
    if _prefer_usd() and oblique:
        sm = require_kernel()
        profile = curves if curves is not None else sm.create_rectangle((0, 0, 0), *size_xy)
        faces = sm.create_planar_faces(profile)
        raw = sm.non_manifold_linear_sweep(
            faces, direction, distance, faces=faces.faces()
        )
        out = Solid("usd-brep", raw)
        try:
            assert_solid(out, label="extrude.oblique")
            return out
        except KernelAssertError:
            pass  # fall through to OCCT
    _require_occt()
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeFace, BRepBuilderAPI_MakePolygon
    from OCP.BRepPrimAPI import BRepPrimAPI_MakePrism
    from OCP.gp import gp_Pnt, gp_Vec

    lx, ly = size_xy
    hx, hy = lx / 2.0, ly / 2.0
    poly = BRepBuilderAPI_MakePolygon()
    for pt in ((-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0)):
        poly.Add(gp_Pnt(*pt))
    poly.Close()
    face = BRepBuilderAPI_MakeFace(poly.Wire()).Face()
    vec = gp_Vec(*direction)
    if vec.Magnitude() == 0:
        raise KernelAssertError("extrude: zero direction")
    vec.Normalize()
    vec.Scale(distance)
    out = Solid("occt", BRepPrimAPI_MakePrism(face, vec).Shape()).to_usd_brep()
    assert_solid(out, label="extrude")
    return out


def _occt_vertical_edges(shape):
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_EDGE, TopAbs_VERTEX
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopoDS import TopoDS

    edges = []
    exp = TopExp_Explorer(shape, TopAbs_EDGE)
    while exp.More():
        edge = TopoDS.Edge_s(exp.Current())
        verts = TopExp_Explorer(edge, TopAbs_VERTEX)
        pts = []
        while verts.More():
            pnt = BRep_Tool.Pnt_s(TopoDS.Vertex_s(verts.Current()))
            pts.append((pnt.X(), pnt.Y(), pnt.Z()))
            verts.Next()
        if len(pts) >= 2 and abs(pts[0][2] - pts[1][2]) > 1:
            edges.append(edge)
        exp.Next()
    return edges


def fillet_own_edges(body: Solid | None = None, *, radius: float = 1.0) -> Solid:
    """Fillet vertical edges of the target body only. Never foreign edges."""
    if body is None:
        body = box((0, 0, 0), 10, 10, 10)
    if body.backend == "usd-brep":
        sm = require_kernel()

        def vertical(b):
            return [
                e
                for e in b.edges()
                if abs(e.start_vertex().point()[2] - e.end_vertex().point()[2]) > 1
            ]

        edges = vertical(body.raw)
        for edge in edges:
            if edge.brep() is not body.raw and edge.brep() != body.raw:
                refuse_cross_brep_fillet()
        out = Solid("usd-brep", sm.fillet_edges(body.raw, edges, radius=radius))
        assert_solid(out, label="fillet_own_edges")
        return out
    _require_occt()
    from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet

    mk = BRepFilletAPI_MakeFillet(body.raw)
    for edge in _occt_vertical_edges(body.raw):
        mk.Add(radius, edge)
    out = Solid("occt", mk.Shape()).to_usd_brep()
    assert_solid(out, label="fillet_own_edges")
    return out


def replay_unfillet(pre_fillet_copy: Solid | None) -> Solid:
    """Do not call remove_fillet. Return the pre-fillet copy."""
    if pre_fillet_copy is None:
        refuse_remove_fillet()
    out = pre_fillet_copy.copy()
    assert_solid(out, label="replay_unfillet")
    return out
