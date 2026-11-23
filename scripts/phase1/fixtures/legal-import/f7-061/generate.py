"""Author the original CC0 F7-061 drawing using the MIT-licensed ezdxf library."""

import hashlib
import io
import json
from pathlib import Path

import ezdxf


ROOT = Path(__file__).resolve().parent
document = ezdxf.new("R2000")
document.units = 4
for layer in ("LINE", "CIRCLE"):
    document.layers.new(layer)
document.modelspace().add_line((0, 0), (20, 0), dxfattribs={"layer": "LINE"})
document.modelspace().add_circle((5, 5), 2, dxfattribs={"layer": "CIRCLE"})
stream = io.StringIO()
document.write(stream)
raw = stream.getvalue().encode("utf-8")
filename = "two-entities-dxf-open.dxf"
(ROOT / filename).write_bytes(raw)
manifest = {
    "filename": filename,
    "sha256": hashlib.sha256(raw).hexdigest(),
    "license": "CC0-1.0",
    "rights": "The original drawing geometry and generated fixture bytes are dedicated to the public domain under CC0-1.0.",
    "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
    "author_tool": {"name": "ezdxf", "version": ezdxf.__version__, "license": "MIT",
                    "role": "reference-library-authored original; not a commercial CAD GUI export"},
    "native_version": document.dxfversion,
    "units": "mm",
    "entities": [{"type": "LINE", "layer": "LINE", "start": [0, 0], "end": [20, 0]},
                 {"type": "CIRCLE", "layer": "CIRCLE", "center": [5, 5], "radius": 2}],
}
(ROOT / "provenance.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print(json.dumps(manifest, sort_keys=True))
