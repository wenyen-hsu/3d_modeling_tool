import hashlib
from pathlib import Path

import rhino3dm


mesh = rhino3dm.Mesh()
for point in ((0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
              (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)):
    mesh.Vertices.Add(*point)
for face in ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
    mesh.Faces.AddFace(*face)
assert mesh.IsValid and mesh.IsClosed
document = rhino3dm.File3dm()
document.Settings.ModelUnitSystem = rhino3dm.UnitSystem.Millimeters
document.Objects.AddMesh(mesh)
target = Path(__file__).with_name("rhino-mesh-reject.3dm")
assert document.Write(str(target), 8)
print(hashlib.sha256(target.read_bytes()).hexdigest(), target.name)
