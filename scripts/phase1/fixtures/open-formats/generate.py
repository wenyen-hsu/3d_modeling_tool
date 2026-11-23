"""Author the Open-format fixtures. The archived bytes are listed in SHA256SUMS."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path

import rhino3dm as rhino
from ezdxf.acis.api import body_from_mesh, export_sat
from ezdxf.render import MeshBuilder


HERE = Path(__file__).resolve().parent
POINTS = (
    (0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
    (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10),
)
QUADS = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
         (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))
TRIANGLES = tuple(triangle for a, b, c, d in QUADS for triangle in ((a, b, c), (a, c, d)))


def write_rhino(filename, units, geometry):
    assert geometry.IsValid
    model = rhino.File3dm()
    model.ApplicationName = "CAD Workbench Open fixtures (rhino3dm 8.35.0)"
    model.Settings.ModelUnitSystem = units
    model.Objects.Add(geometry)
    assert model.Write(str(HERE / filename), 8)
    return filename


def rhino_fixtures():
    mm = rhino.UnitSystem.Millimeters
    box = rhino.Brep.CreateFromBoundingBox(rhino.BoundingBox(0, 0, 0, 10, 10, 10))
    yield write_rhino("rhino-open.3dm", mm, box)

    cylinder = rhino.Cylinder(rhino.Circle(rhino.Point3d(4, -2, 5), 3), 8)
    yield write_rhino("rhino-cylinder.3dm", mm, rhino.Brep.CreateFromCylinder(cylinder, True, True))

    cylinder = rhino.Cylinder(rhino.Circle(0.25), 0.5)
    extrusion = rhino.Extrusion.CreatePipeExtrusion(cylinder, 0.125, True, True)
    yield write_rhino("rhino-extrusion.3dm", rhino.UnitSystem.Inches, extrusion)

    mesh = rhino.Mesh()
    for point in POINTS:
        mesh.Vertices.Add(*point)
    for triangle in TRIANGLES:
        mesh.Faces.AddFace(*triangle)
    assert mesh.IsClosed
    yield write_rhino("rhino-mesh.3dm", mm, mesh)


def sat_fixture():
    mesh = MeshBuilder()
    for face in QUADS:
        mesh.add_face([POINTS[i] for i in face])
    lines = export_sat([body_from_mesh(mesh)], version=700)
    target = HERE / "sat-open.sat"
    target.write_text("\n".join(line.rstrip() for line in lines) + "\n", encoding="ascii")
    return target.name


def fbx_fixture():
    # The FBX writer emits a centimetre scene; 0..1 authoring coordinates give a 10 mm cube.
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / "Cube.ply"
        lines = ["ply", "format ascii 1.0", "element vertex 8",
                 "property float x", "property float y", "property float z",
                 "element face 12", "property list uchar int vertex_indices", "end_header"]
        lines += [" ".join(str(v // 10) for v in point) for point in POINTS]
        lines += ["3 %d %d %d" % indices for indices in TRIANGLES]
        source.write_text("\n".join(lines) + "\n", encoding="ascii")
        target = HERE / "fbx-open.fbx"
        subprocess.run([os.environ["CAD_WORKBENCH_ASSIMP"], "export", str(source),
                        str(target), "-ffbxa", "-jiv"], check=True)
        target.write_text("\n".join(line.rstrip() for line in target.read_text().splitlines()) + "\n")
    return target.name


if __name__ == "__main__":
    names = sorted((*rhino_fixtures(), "rhino-native-extrusion.3dm", sat_fixture(), fbx_fixture()))
    (HERE / "SHA256SUMS").write_text(
        "".join(f"{hashlib.sha256((HERE / name).read_bytes()).hexdigest()}  {name}\n" for name in names)
    )
