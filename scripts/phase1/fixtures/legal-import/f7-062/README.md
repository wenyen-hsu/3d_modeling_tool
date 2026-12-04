# F7-062 Open fixtures

`generate.py` authors an original origin-aligned 10 mm cube using standalone
`OCP.STEPControl.STEPControl_Writer` (AP214IS, explicit mm) and authors an ASCII
STL using `ezdxf.addons.meshex.stl_dumps`. It does not import or call product
export code. Run it using the repository's pinned development environment.
`provenance.json` records author versions, units, format/schema and the committed
bytes' SHA-256. STEP timestamps can change on regeneration.
Trailing whitespace from OCCT's STEP lines is trimmed before archiving; records
and geometry are unchanged, and this postprocess is recorded in provenance.
The STEP `kernel_version` records the OCP-reported version (`OCP.__version__`);
the binding distribution version is recorded separately. The embedded STEP
processor string itself reports only OCCT 7.9.

The original geometry and fixture bytes are dedicated to the public domain
under [CC0-1.0](https://creativecommons.org/publicdomain/zero/1.0/). Authoring
library licences are recorded separately; they are not content licences.

The manifest also describes the existing original `../iges-open.igs` and
`../obj-open.obj` without modifying or regenerating them. The IGES processor
version is recorded only to its embedded precision (7.9); the original Python
OBJ author's version is identified by its generator source hash, not an invented
historical Python runtime version. Both original fixtures are also dedicated to
CC0-1.0 here. OBJ/STL are unitless: their numeric coordinates are interpreted as
mm at scale 1; no encoded unit or formal revision field is claimed.

Independent checks use the handwritten analytic Part21/IGES readers and trimesh
(different from ezdxf and the product's OCCT STL parser). The checksum-verified
official cadmpeg 0.6.12 release additionally reads and measures the STEP B-Rep
without OCCT, as well as the existing Rhino fixture. Its STEP diagnostics about
global pcurve fidelity and preserved opaque metadata are logged, not suppressed.

Rhino/SAT originals remain in `../../open-formats/`, with their existing
licence/provenance and hash pins. The cube is McNeel rhino3dm reference-library
output, not Rhino GUI output. SAT is ezdxf ACIS Builder output, not a commercial
ACIS CAD export. Those commercial-authoring requirements remain missing. The
cq-acis SAT parser is independent of ezdxf but shares OCCT for measurements.
