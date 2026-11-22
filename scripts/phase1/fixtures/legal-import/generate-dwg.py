"""Generate original analytic mm geometry using ezdxf and ODA File Converter."""

import hashlib
import importlib.util
import tempfile
from pathlib import Path

import ezdxf


root = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("dwg_exchange", root / "scripts/phase7/exchange.py")
exchange = importlib.util.module_from_spec(spec)
spec.loader.exec_module(exchange)
document = ezdxf.new("R2018")
document.units = 4
for name in ("LINE", "CIRCLE"):
    document.layers.new(name)
model = document.modelspace()
model.add_line((0, 0), (20, 0), dxfattribs={"layer": "LINE"})
model.add_circle((5, 5), 2, dxfattribs={"layer": "CIRCLE"})
with tempfile.TemporaryDirectory() as directory:
    source = Path(directory) / "original.dxf"
    document.saveas(source)
    content = exchange.convert_dwg(source.read_bytes(), "DWG")
target = Path(__file__).with_name("autocad_dwg-open.dwg")
target.write_bytes(content)
print(hashlib.sha256(content).hexdigest(), target.name)
