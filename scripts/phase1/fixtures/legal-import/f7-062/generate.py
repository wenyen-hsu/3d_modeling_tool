"""Author original CC0 Open fixtures without importing any workbench code."""

import hashlib
import json
import re
from importlib.metadata import version
from pathlib import Path

import ezdxf
import OCP
from ezdxf.addons.meshex import stl_dumps
from ezdxf.render import MeshBuilder
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
from OCP.IFSelect import IFSelect_RetDone
from OCP.Interface import Interface_Static
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller, STEPControl_Writer


ROOT = Path(__file__).resolve().parent
STEPControl_Controller.Init_s()
assert Interface_Static.SetCVal_s("write.step.unit", "MM")
assert Interface_Static.SetCVal_s("write.step.schema", "AP214IS")
writer = STEPControl_Writer()
assert writer.Transfer(BRepPrimAPI_MakeBox(10, 10, 10).Shape(), STEPControl_AsIs) == IFSelect_RetDone
assert writer.Write(str(ROOT / "cube-step-open.step")) == IFSelect_RetDone
step = (ROOT / "cube-step-open.step").read_bytes()
step = b"\n".join(line.rstrip() for line in step.split(b"\n"))
(ROOT / "cube-step-open.step").write_bytes(step)

vertices = ((0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0),
            (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10))
faces = ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
         (3, 7, 6, 2), (0, 4, 7, 3), (1, 2, 6, 5))
mesh = MeshBuilder()
for face in faces:
    mesh.add_face([vertices[index] for index in face])
(ROOT / "stl-open.stl").write_text(stl_dumps(mesh), encoding="ascii")

files = {
    "cube-step-open.step": {
        "writer": {"name": "standalone OCCT STEPControl_Writer", "kernel_version": OCP.__version__,
                   "binding": "cadquery-ocp-novtk", "binding_version": version("cadquery-ocp-novtk"),
                   "license": "LGPL-2.1-only WITH OCCT-exception-1.0"},
        "native_version": {"envelope": "ISO-10303-21", "implementation_level": "2;1",
                           "schema": re.search(rb"FILE_SCHEMA\s*\(\s*\(\s*'([^']+)'", step)[1].decode()},
        "units": "mm", "units_policy": "explicit SI_UNIT(.MILLI.,.METRE.)",
        "postprocess": "Trailing ASCII whitespace trimmed from each line; no geometry or record changes",
    },
    "stl-open.stl": {
        "writer": {"name": "ezdxf.addons.meshex.stl_dumps", "version": ezdxf.__version__, "license": "MIT"},
        "native_version": "ASCII STL; no standardized revision field",
        "units": "mm", "units_policy": "unitless format; fixture coordinates are mm, scale_mm_per_unit=1",
    },
    "iges-open.igs": {
        "path": "../iges-open.igs",
        "writer": {"name": "OCCT IGESControl_Writer", "version": "7.9 (embedded processor version)",
                   "source": "../generate.py; existing original fixture, not regenerated"},
        "native_version": "IGES 5.3 (global version flag 11)",
        "units": "mm", "units_policy": "explicit global MM unit",
    },
    "obj-open.obj": {
        "path": "../obj-open.obj",
        "writer": {"name": "project original Python OBJ author",
                   "version": "script-sha256:" + hashlib.sha256((ROOT.parent / "generate.py").read_bytes()).hexdigest(),
                   "source": "../generate.py; existing original fixture, not regenerated"},
        "native_version": "Wavefront OBJ; no standardized revision field",
        "units": "mm", "units_policy": "unitless format; original source comment declares mm, scale_mm_per_unit=1",
    },
}
for name, record in files.items():
    record.update(sha256=hashlib.sha256((ROOT / record.get("path", name)).read_bytes()).hexdigest(),
                  license="CC0-1.0", license_url="https://creativecommons.org/publicdomain/zero/1.0/",
                  rights="Original geometry and generated fixture bytes authored by this project; dedicated to the public domain under CC0-1.0.",
                  geometry={"kind": "cube", "origin_mm": [0, 0, 0], "size_mm": [10, 10, 10]})
(ROOT / "provenance.json").write_text(json.dumps({"files": files}, indent=2) + "\n", encoding="utf-8")
print(json.dumps(files, sort_keys=True))
