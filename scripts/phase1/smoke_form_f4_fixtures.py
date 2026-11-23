"""Analytic trimmed BRep fixtures unavailable in the Form creation panel."""
import math

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.GeomAbs import GeomAbs_Cylinder, GeomAbs_Plane
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

from scripts.phase0 import safe


def trimmed_solid(kind):
    shape = BRepPrimAPI_MakeCylinder(10., 10.).Shape()
    if kind == "annulus":
        hole = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(0, 0, -1), gp_Dir(0, 0, 1)), 3., 12.).Shape()
        shape = BRepAlgoAPI_Cut(shape, hole).Shape()
    elif kind == "cylinder":
        tool = BRepPrimAPI_MakeBox(gp_Pnt(-20, -20, 5), 40., 40., 30.).Shape()
        transform = gp_Trsf()
        transform.SetRotation(gp_Ax1(gp_Pnt(0, 0, 5), gp_Dir(1, 0, 0)), .4)
        shape = BRepAlgoAPI_Cut(shape, BRepBuilderAPI_Transform(tool, transform, True).Shape()).Shape()
    elif kind != "disk":
        raise ValueError(kind)
    if shape.ShapeType() != TopAbs_SOLID:
        solids = TopExp_Explorer(shape, TopAbs_SOLID)
        shape = solids.Current()
        solids.Next()
        assert not solids.More()
    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    index = 0
    while explorer.More():
        face = TopoDS.Face_s(explorer.Current())
        surface = BRepAdaptor_Surface(face)
        if (kind == "cylinder" and surface.GetType() == GeomAbs_Cylinder) or (
                kind != "cylinder" and surface.GetType() == GeomAbs_Plane and
                abs(surface.Plane().Location().Z()-10) < 1e-9):
            return safe.Solid("occt", shape), index
        index += 1
        explorer.Next()
    raise AssertionError("Missing analytic trim face")


def trim_reference(kind, loop, angle):
    radius = 3. if kind == "annulus" and loop else 10.
    x, y = radius*math.cos(angle), radius*math.sin(angle)
    z = 5+math.tan(.4)*y if kind == "cylinder" and loop else 0. if kind == "cylinder" else 10.
    return [x, y, z]


def trim_boundary_errors(mesh, kind):
    vertices = [mesh["positions"][i:i+3] for i in range(0, len(mesh["positions"]), 3)]
    uses = {}
    for i in range(0, len(mesh["indices"]), 3):
        a, b, c = mesh["indices"][i:i+3]
        for edge in ((a, b), (b, c), (c, a)):
            edge = tuple(sorted(edge))
            uses[edge] = uses.get(edge, 0)+1
    assert max(uses.values()) == 2
    adjacency = {}
    for (a, b), count in uses.items():
        if count == 1:
            adjacency.setdefault(a, []).append(b)
            adjacency.setdefault(b, []).append(a)
    assert adjacency and all(len(ns) == 2 for ns in adjacency.values())
    pending, loops = set(adjacency), []
    while pending:
        start = current = next(iter(pending))
        previous, loop = None, []
        while not loop or current != start:
            loop.append(vertices[current])
            pending.remove(current)
            nxt = next(v for v in adjacency[current] if v != previous)
            previous, current = current, nxt
        loops.append(loop)
    if kind == "annulus":
        loops.sort(key=lambda loop: -sum(math.hypot(*p[:2]) for p in loop)/len(loop))
    if kind == "cylinder":
        loops.sort(key=lambda loop: sum(p[2] for p in loop)/len(loop))

    def segment_distance(p, a, b):
        edge = [y-x for x, y in zip(a, b)]
        t = max(0., min(1., sum((x-y)*z for x, y, z in zip(p, a, edge))/sum(x*x for x in edge)))
        return math.dist(p, [x+t*y for x, y in zip(a, edge)])

    forward = reverse = 0.
    for index, loop in enumerate(loops):
        forward = max(forward, max(math.dist(p, trim_reference(kind, index, math.atan2(p[1], p[0]))) for p in loop))
        segments = list(zip(loop, loop[1:]+loop[:1]))
        reverse = max(reverse, max(min(segment_distance(trim_reference(kind, index, 2*math.pi*i/128), a, b)
                                       for a, b in segments) for i in range(128)))
    return {"loops": len(loops), "to_trim": forward, "from_trim": reverse,
            "min_radius": min(math.hypot(*p[:2]) for p in vertices)}


LIMIT_CROSSING_VERTICES = [
    [4.7067160158763475, 8.605417219961145, 2.1789408780533956],
    [6.858381649071406, 21.136798942998, -19.92409242838399],
    [-2.5438486303524375, 2.4980812425084924, 10.274203603989891],
    [12.593583356753989, -7.337818269384966, 13.232994709112198],
    [5.734918938577439, 18.567598343373547, -8.840896551199089],
    [11.195137717427043, 3.4866983039968567, -1.3166736421889877],
    [7.092920925890843, 21.58547228344882, 3.276165867764485],
    [8.712237986632285, 5.864599919618031, 5.275919087249682],
]
