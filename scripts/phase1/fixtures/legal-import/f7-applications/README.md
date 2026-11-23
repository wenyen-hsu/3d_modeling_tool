# Real-application Open row samples

`maya-cube.fbx` is the unmodified ufbx `data/maya_cube_7500_ascii.fbx` sample at
the commit in `provenance.json`, under the repository's MIT OR Unlicense grant
(both original alternatives are preserved in `LICENSE-ufbx.txt`; no data-folder
licence override was found). Its own Original/LastSaved Application fields name
Autodesk Maya 201900; Creator is `FBX SDK/FBX Plugins version 2019.2`. This is not
the earlier Assimp-authored sample. No authoring application is installed or
claimed locally. The native source has six quads, eight vertices, one identity
mesh node, cm units, bounds -5..5 mm on every axis and volume 1000 mm³.

The product's existing Assimp subprocess now requests triangulation (`-tri`).
This fixes rejection of this valid simple quad cube. The complete-ASCII-7.x,
positive finite units, identity-node, indexed-triangle, conversion-size, timeout,
finite-coordinate, triangle-limit and closed-manifold guards are retained.
ufbx independently parses the original source quads; analytic face-fan triangles
are checked outward and used to measure positive signed volume. The FBX is
marked binary in this folder's attributes solely to preserve upstream bytes and
hashes, not because its native syntax is binary.

The Rhino row now uses the already-vendored genuine McNeel Rhino 8.18 Commercial
sample `../../open-formats/rhino-native-extrusion.3dm`, not a substituted cube.
Its existing source attribution and `LICENSE-McNeel.txt` are retained there.
The row records its embedded full application build and actual rectangular
extrusion bounds. The existing cadmpeg test independently checks the eight swept
corners and signed divergence volume using 12 watertight triangles reconstructed
from its CADIR caps and lateral surface. cadmpeg's standalone-cap
`volume.shell-open` diagnostic remains explicit. The row's invalid upload is a
truncated copy of this same genuine file.

`authoring-search.json` records the checked upstream commits and all candidate
admission results, including remaining SAT authorship/licensing limitations.
The original reference-library Rhino, Assimp FBX and ezdxf SAT fixtures remain
unchanged as regression cases; they are not relabelled as commercial GUI output.
