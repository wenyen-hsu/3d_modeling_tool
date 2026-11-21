"""Create the original fixtures. The manifest hashes the committed bytes."""

import os
import re
import subprocess
from pathlib import Path
from struct import pack

import ezdxf
import rhino3dm
from ezdxf.acis.api import body_from_mesh, export_sat
from ezdxf.render import MeshBuilder
from OCP.BRepAlgoAPI import BRepAlgoAPI_Fuse
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.IGESControl import IGESControl_Writer
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt

HERE = Path(__file__).resolve().parent
VERTICES = ((0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
            (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10))
TRIANGLES = ((0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7),
             (0, 1, 5), (0, 5, 4), (3, 7, 6), (3, 6, 2),
             (0, 4, 7), (0, 7, 3), (1, 2, 6), (1, 6, 5))
NORMALS = ((0, 0, -1), (0, 0, 1), (0, -1, 0), (0, 1, 0), (-1, 0, 0), (1, 0, 0))


def iges(name, shape):
    writer = IGESControl_Writer("MM", 1)
    assert writer.AddShape(shape)
    assert writer.Write(str(HERE / name))


def main():
    iges("iges-open.igs", BRepPrimAPI_MakeBox(10, 10, 10).Shape())

    obj = ["# Original fixture: coordinates in mm", "o Cube"]
    obj += ["v %d %d %d" % point for point in VERTICES]
    obj += ["f %d %d %d" % tuple(i + 1 for i in face) for face in TRIANGLES]
    (HERE / "obj-open.obj").write_text("\n".join(obj) + "\n", encoding="ascii")

    stl = b"Original fixture: coordinates in mm".ljust(80) + pack("<I", len(TRIANGLES))
    for i, face in enumerate(TRIANGLES):
        stl += pack("<12fH", *NORMALS[i // 2], *(v for j in face for v in VERTICES[j]), 0)
    (HERE / "stl-open.stl").write_bytes(stl)

    drawing = ezdxf.new("R2000", units=4)
    drawing.layers.new("SEGMENT")
    drawing.layers.new("BORE")
    drawing.modelspace().add_line((0, 0), (20, 0), dxfattribs={"layer": "SEGMENT"})
    drawing.modelspace().add_circle((5, 5), 2, dxfattribs={"layer": "BORE"})
    drawing.saveas(HERE / "two-entities-dxf-open.dxf")


def supplemental():
    rhino = rhino3dm.File3dm()
    rhino.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Millimeters
    box = rhino3dm.Box(rhino3dm.BoundingBox(0, 0, 0, 10, 10, 10))
    rhino.Objects.AddBrep(rhino3dm.Brep.CreateFromBox(box))
    assert rhino.Write(str(HERE / "rhino-open.3dm"), 8)

    mesh = MeshBuilder()
    for first, second in zip(TRIANGLES[::2], TRIANGLES[1::2]):
        boundary = list(first)
        for index in second:
            if index not in boundary:
                # The pairs share the diagonal; keep the first triangle's winding.
                shared_edge = next(i for i in range(3)
                                   if boundary[i] in second and boundary[(i + 1) % 3] in second)
                boundary.insert(shared_edge + 1, index)
                break
        mesh.add_face([VERTICES[i] for i in boundary])
    lines = export_sat([body_from_mesh(mesh)], version=700)
    (HERE / "sat-open.sat").write_text("\n".join(line.rstrip() for line in lines) + "\n", encoding="ascii")

    # Not an ISO-compliance claim: smooth cylindrical shaft and simplified head.
    head_axis = gp_Ax2(gp_Pnt(0, 0, 20), gp_Dir(0, 0, 1))
    shaft = BRepPrimAPI_MakeCylinder(3, 20).Shape()
    head = BRepPrimAPI_MakeCylinder(head_axis, 5, 4).Shape()
    iges("mock-M6x20-fastener.igs", BRepAlgoAPI_Fuse(shaft, head).Shape())
    iges("mock-SUP-PLATE-001.igs", BRepPrimAPI_MakeBox(30, 20, 3).Shape())


def fbx():
    target = HERE / "fbx-open.fbx"
    subprocess.run([os.environ["CAD_WORKBENCH_ASSIMP"], "export",
                    str(HERE / "obj-open.obj"), str(target), "-ffbxa"], check=True)
    text = target.read_text(encoding="ascii")
    text, count = re.subn(
        r'(P: "(?:Original)?UnitScaleFactor", "double", "Number", "", )1\b',
        r"\g<1>0.1", text,
    )
    assert count == 2
    for name, values in (
        ("Vertices", [v for vertex in VERTICES for v in vertex]),
        ("PolygonVertexIndex", [v for a, b, c in TRIANGLES for v in (a, b, -c - 1)]),
    ):
        replacement = f"{name}: *{len(values)} {{\n\t\t\ta: " + ",".join(map(str, values)) + "\n\t\t}"
        text, count = re.subn(rf"{name}: \*\d+\s*\{{[^}}]+\}}", lambda _: replacement, text)
        assert count == 1
    target.write_text("\n".join(line.rstrip() for line in text.splitlines()) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
    supplemental()
    fbx()
