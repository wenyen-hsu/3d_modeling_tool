"""Bounded SVG/DXF and image readers for replayable insertion."""

import base64
import hashlib
import math
import re
import struct
import zlib
from xml.etree import ElementTree as ET

from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.GeomAbs import GeomAbs_Plane
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS


VECTOR_LIMIT = 4 * 1024 * 1024
IMAGE_LIMIT = 8 * 1024 * 1024
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
UNITS = {"mm": 1, "cm": 10, "in": 25.4, "pt": 25.4 / 72, "px": 25.4 / 96}


def finite(value):
    if isinstance(value, bool):
        raise ValueError("coordinate must be finite")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("coordinate must be finite")
    return result


def positive(value):
    result = finite(value)
    if result <= 0:
        raise ValueError("distance/scale must be positive")
    return result


def vector(value, size):
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError(f"expected {size} coordinates")
    return [finite(x) for x in value]


def encode_source(raw, limit):
    if not isinstance(raw, bytes) or not raw or len(raw) > limit:
        raise ValueError(f"missing source or source exceeds {limit} byte limit")
    return base64.b64encode(raw).decode("ascii")


def decode_source(encoded, limit):
    if not isinstance(encoded, str) or len(encoded) > 4 * ((limit + 2) // 3):
        raise ValueError("source exceeds byte limit")
    raw = base64.b64decode(encoded, validate=True)
    encode_source(raw, limit)
    return raw


def _numbers(text):
    tokens = re.findall(NUMBER, text)
    if re.sub(NUMBER, "", text).strip(" ,\t\r\n"):
        raise ValueError("invalid or non-finite coordinates")
    return [finite(x) for x in tokens]


def _path(text):
    tokens = re.findall(r"[A-Za-z]|" + NUMBER, text)
    if re.sub(r"[A-Za-z]|" + NUMBER, "", text).strip(" ,\t\r\n"):
        raise ValueError("invalid SVG path")
    result, current, start = [], [0, 0], None
    command, index = None, 0
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
            if command.upper() not in {"M", "L", "H", "V", "Z"}:
                raise ValueError(f"unsupported SVG path command {command}")
            if command.upper() == "Z":
                if start is None:
                    raise ValueError("path close without move")
                if current != start:
                    result.append(("line", current[:], start[:]))
                current, command = start[:], None
                continue
        if command is None:
            raise ValueError("SVG path requires command")
        kind = command.upper()
        count = 2 if kind in {"M", "L"} else 1
        if index + count > len(tokens) or any(x.isalpha() for x in tokens[index:index + count]):
            raise ValueError("truncated SVG path command")
        values = [finite(x) for x in tokens[index:index + count]]
        index += count
        if kind in {"M", "L"}:
            point = values
            if command.islower():
                point = [current[i] + values[i] for i in range(2)]
        elif kind == "H":
            point = [values[0] + (current[0] if command.islower() else 0), current[1]]
        else:
            point = [current[0], values[0] + (current[1] if command.islower() else 0)]
        if kind == "M":
            start = point[:]
            command = "l" if command.islower() else "L"
        else:
            if start is None:
                raise ValueError("path must begin with move")
            result.append(("line", current[:], point[:]))
        current = point
    if command is not None and tokens and tokens[-1].isalpha():
        raise ValueError("truncated SVG path")
    return result


def svg_curves(raw, scale=None):
    encode_source(raw, VECTOR_LIMIT)
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise ValueError("SVG declarations/entities are unsupported")
    root = ET.fromstring(raw)
    if root.tag.split("}")[-1] != "svg":
        raise ValueError("expected SVG root")
    def dimension(name):
        value = root.get(name)
        if value is None:
            return None
        match = re.fullmatch(r"\s*(" + NUMBER + r")\s*(mm|cm|in|pt|px)?\s*", value)
        if not match:
            raise ValueError("invalid SVG dimensions")
        return positive(match[1]) * UNITS[match[2]] if match[2] else None
    width, height = dimension("width"), dimension("height")
    view = _numbers(root.get("viewBox", "")) if root.get("viewBox") else None
    offset = [0, 0]
    if view is not None:
        if len(view) != 4 or view[2] <= 0 or view[3] <= 0:
            raise ValueError("invalid SVG viewBox")
        offset = view[:2]
    if scale is not None:
        sx = sy = positive(scale)
    elif width is not None and height is not None:
        sx, sy = (width / view[2], height / view[3]) if view else (1, 1)
    else:
        raise ValueError("scale required for unitless SVG")
    if not math.isclose(sx, sy, rel_tol=1e-10):
        raise ValueError("non-uniform SVG scaling is unsupported")
    def point(p):
        return [(p[0] - offset[0]) * sx, -(p[1] - offset[1]) * sy]
    digest, curves = hashlib.sha256(raw).hexdigest(), []
    for index, element in enumerate(root.iter()):
        tag = element.tag.split("}")[-1]
        if element.get("transform"):
            raise ValueError("SVG transforms are unsupported")
        if tag in {"svg", "g", "title", "desc", "metadata"}:
            continue
        source = {"file_sha256": digest, "element": element.get("id", index), "tag": tag}
        get = lambda name, default=0: finite(element.get(name, default))
        rows = []
        if tag == "rect":
            if get("rx") or get("ry"):
                raise ValueError("rounded SVG rectangles are unsupported")
            x, y, w, h = get("x"), get("y"), positive(get("width")), positive(get("height"))
            pts = [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
            rows = [("line", pts[i], pts[(i + 1) % 4]) for i in range(4)]
        elif tag == "circle":
            rows = [("circle", [get("cx"), get("cy")], positive(get("r")))]
        elif tag == "line":
            rows = [("line", [get("x1"), get("y1")], [get("x2"), get("y2")])]
        elif tag in {"polyline", "polygon"}:
            numbers = _numbers(element.get("points", ""))
            if len(numbers) < 4 or len(numbers) % 2:
                raise ValueError("invalid SVG polyline")
            pts = [numbers[i:i + 2] for i in range(0, len(numbers), 2)]
            if tag == "polygon" and pts[-1] != pts[0]:
                pts.append(pts[0])
            rows = [("line", a, b) for a, b in zip(pts, pts[1:])]
        elif tag == "path":
            rows = _path(element.get("d", ""))
        else:
            raise ValueError(f"unsupported SVG element {tag}")
        for kind, a, b in rows:
            curves.append((kind, point(a), positive(b) * sx if kind == "circle" else point(b), "0", source))
    if not curves:
        raise ValueError("SVG contains no supported curves")
    return curves


def dxf_curves(raw, scale=None):
    encode_source(raw, VECTOR_LIMIT)
    if scale is not None:
        positive(scale)
    lines = raw.decode("utf-8-sig").splitlines()
    if len(lines) % 2:
        raise ValueError("corrupt DXF group codes")
    pairs = []
    for index in range(0, len(lines), 2):
        if not re.fullmatch(r"\s*\d+\s*", lines[index]):
            raise ValueError("corrupt DXF group codes")
        code = int(lines[index])
        if not 0 <= code <= 1071:
            raise ValueError("corrupt DXF group codes")
        if 10 <= code <= 59 or 110 <= code <= 149 or 210 <= code <= 239:
            finite(lines[index + 1])
        pairs.append((code, lines[index + 1].strip()))
    if not pairs or pairs[-1] != (0, "EOF"):
        raise ValueError("truncated DXF")
    unit, section, entities = 0, None, []
    for index, pair in enumerate(pairs):
        if pair == (9, "$INSUNITS"):
            if index + 1 >= len(pairs) or pairs[index + 1][0] != 70:
                raise ValueError("invalid DXF units")
            unit = int(pairs[index + 1][1])
        if pair == (0, "SECTION"):
            if index + 1 >= len(pairs) or pairs[index + 1][0] != 2:
                raise ValueError("invalid DXF section")
            section = pairs[index + 1][1]
        elif pair == (0, "ENDSEC"):
            section = None
        elif section == "ENTITIES" and pair[0] == 0:
            entities.append([pair[1], []])
        elif section == "ENTITIES" and entities:
            entities[-1][1].append(pair)
    if unit in (1, 4):
        factor = 25.4 if unit == 1 else 1
    elif unit == 0:
        if scale is None:
            raise ValueError("scale required for unitless DXF")
        factor = positive(scale)
    else:
        raise ValueError(f"unsupported DXF INSUNITS {unit}")
    curves, digest = [], hashlib.sha256(raw).hexdigest()
    for index, (kind, fields) in enumerate(entities):
        values = dict(fields)
        get = lambda code, default=None: finite(values[code] if code in values else default)
        point = lambda x, y: [get(x) * factor, get(y) * factor]
        source = {"file_sha256": digest, "element": values.get(5, index), "tag": kind}
        layer = values.get(8, "0")
        if kind == "LINE":
            rows = [("line", point(10, 20), point(11, 21))]
        elif kind == "CIRCLE":
            rows = [("circle", point(10, 20), positive(get(40)) * factor)]
        elif kind == "LWPOLYLINE":
            if any(code == 42 and finite(value) != 0 for code, value in fields):
                raise ValueError("DXF bulge arcs are unsupported")
            pts, x = [], None
            for code, value in fields:
                if code == 10:
                    if x is not None:
                        raise ValueError("invalid DXF polyline")
                    x = finite(value) * factor
                elif code == 20:
                    if x is None:
                        raise ValueError("invalid DXF polyline")
                    pts.append([x, finite(value) * factor])
                    x = None
            if x is not None or len(pts) < 2 or int(values.get(90, -1)) != len(pts):
                raise ValueError("invalid DXF polyline")
            if int(values.get(70, 0)) & 1 and pts[-1] != pts[0]:
                pts.append(pts[0])
            rows = [("line", a, b) for a, b in zip(pts, pts[1:])]
        else:
            raise ValueError(f"unsupported DXF entity {kind}")
        curves.extend((kind, a, b, layer, source) for kind, a, b in rows)
    if not curves:
        raise ValueError("DXF contains no supported curves")
    return curves


def imported_sketch(params, kind, plane, skmod):
    raw = decode_source(params["source_base64"], VECTOR_LIMIT)
    curves = (svg_curves if kind == "insert_svg" else dxf_curves)(raw, params.get("scale_mm_per_unit"))
    sketch = skmod.empty_sketch(plane)
    points = {}
    def point(xy):
        key = tuple(vector(xy, 2))
        if key not in points:
            points[key] = skmod.add_point(sketch, *key)
        return points[key]
    ids = []
    for kind, a, b, layer, source in curves:
        skmod.validate_layer(layer)
        if kind == "line":
            eid = skmod.add_line(sketch, point(a), point(b), layer=layer)
            line = sketch["lines"][eid]
            sketch["lines"][eid] = {"points": skmod.line_points(line), "layer": layer, "source": source}
        else:
            eid = skmod.add_circle(sketch, point(a), b, layer=layer)
            sketch["circles"][eid].update(layer=layer, source=source)
        ids.append(eid)
    for eid in ids:
        skmod.add_constraint(sketch, "fix", a=eid)
    return sketch


def image_dimensions(raw):
    encode_source(raw, IMAGE_LIMIT)
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        offset, chunks, compressed = 8, [], bytearray()
        width = height = depth = color = interlace = None
        while offset < len(raw):
            if offset + 12 > len(raw):
                raise ValueError("truncated PNG")
            size = struct.unpack_from(">I", raw, offset)[0]
            tag = raw[offset + 4:offset + 8]
            end = offset + 12 + size
            if end > len(raw):
                raise ValueError("truncated PNG chunk")
            data = raw[offset + 8:end - 4]
            if zlib.crc32(tag + data) & 0xffffffff != struct.unpack_from(">I", raw, end - 4)[0]:
                raise ValueError("invalid PNG CRC")
            if tag == b"IHDR":
                if chunks or size != 13:
                    raise ValueError("invalid PNG header")
                width, height, depth, color, compression, filtering, interlace = struct.unpack(">IIBBBBB", data)
                if compression or filtering or interlace not in (0, 1) or color not in (0, 2, 3, 4, 6):
                    raise ValueError("unsupported PNG encoding")
                allowed = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
                if depth not in allowed[color]:
                    raise ValueError("invalid PNG depth")
            elif tag == b"IDAT":
                compressed.extend(data)
            elif tag == b"IEND":
                if size or end != len(raw):
                    raise ValueError("invalid PNG end")
                chunks.append(tag)
                break
            chunks.append(tag)
            offset = end
        if not chunks or chunks[0] != b"IHDR" or chunks[-1] != b"IEND" or not width or not height or not compressed:
            raise ValueError("undecodable PNG")
        if color == 3 and b"PLTE" not in chunks:
            raise ValueError("PNG palette is missing")
        passes = [(0, 0, 1, 1)] if interlace == 0 else [
            (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
            (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
        ]
        rows = []
        for x, y, dx, dy in passes:
            columns = max(0, (width - x + dx - 1) // dx)
            count = max(0, (height - y + dy - 1) // dy)
            if columns and count:
                stride = (columns * {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color] * depth + 7) // 8 + 1
                rows.append((stride, count))
        expected = sum(stride * count for stride, count in rows)
        if expected > 128 * 1024 * 1024:
            raise ValueError("decoded image exceeds limit")
        decoder = zlib.decompressobj()
        pixels = decoder.decompress(compressed, expected + 1)
        if len(pixels) != expected or not decoder.eof or decoder.unused_data:
            raise ValueError("undecodable PNG pixels")
        offset = 0
        for stride, count in rows:
            if any(pixels[i] > 4 for i in range(offset, offset + stride * count, stride)):
                raise ValueError("invalid PNG scanline filter")
            offset += stride * count
        return "image/png", width, height
    if raw.startswith(b"\xff\xd8"):
        offset, dimensions, scan = 2, None, False
        while offset < len(raw):
            if raw[offset] != 255:
                raise ValueError("invalid JPEG marker")
            while offset < len(raw) and raw[offset] == 255:
                offset += 1
            if offset == len(raw):
                break
            marker = raw[offset]
            offset += 1
            if marker == 0xd9:
                if dimensions and scan and offset == len(raw):
                    return "image/jpeg", *dimensions
                break
            if offset + 2 > len(raw):
                break
            size = struct.unpack_from(">H", raw, offset)[0]
            end = offset + size
            if size < 2 or end > len(raw):
                break
            if marker in (0xc0, 0xc1, 0xc2):
                if size < 8:
                    break
                height, width = struct.unpack_from(">HH", raw, offset + 3)
                if not width or not height:
                    break
                dimensions = width, height
            offset = end
            if marker == 0xda:
                scan = True
                while offset < len(raw):
                    if raw[offset] == 255:
                        if offset + 1 < len(raw) and (raw[offset + 1] == 0 or 0xd0 <= raw[offset + 1] <= 0xd7):
                            offset += 2
                            continue
                        break
                    offset += 1
        raise ValueError("undecodable JPEG")
    raise ValueError("missing or undecodable PNG/JPEG image")


def attachment_plane(target, works, bodies, safe):
    if not isinstance(target, dict):
        raise ValueError("invalid canvas attachment target")
    if target.get("kind") == "plane":
        name = target.get("name", "world-xy")
        if not isinstance(name, str):
            raise ValueError("attachment must name a work plane")
        return works.resolve_plane(name)
    if target.get("kind") != "face":
        raise ValueError("attachment must be a work plane or planar body face")
    body = bodies.get(target.get("body_id"))
    face_id = target.get("face_id")
    if body is None or body.backend != "occt" or type(face_id) is not int or face_id < 0:
        raise ValueError("missing canvas body face")
    explorer = TopExp_Explorer(body.raw, TopAbs_FACE)
    for _ in range(face_id):
        if not explorer.More():
            raise ValueError("missing canvas body face")
        explorer.Next()
    if not explorer.More():
        raise ValueError("missing canvas body face")
    if BRepAdaptor_Surface(TopoDS.Face_s(explorer.Current())).GetType() != GeomAbs_Plane:
        raise ValueError("canvas face must be planar")
    return safe.face_work_plane(body.copy(), face_id)


def canvas(params, works, bodies, safe):
    raw = decode_source(params["image_base64"], IMAGE_LIMIT)
    mime, width, height = image_dimensions(raw)
    name = params.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 120:
        raise ValueError("canvas name must contain 1–120 characters")
    plane = attachment_plane(params["attachment"], works, bodies, safe)
    origin = params.get("origin")
    if origin is None:
        origin = list(plane["origin"])
    elif isinstance(origin, (list, tuple)) and len(origin) == 2:
        origin = list(safe.plane_point_uv(plane, *vector(origin, 2)))
    else:
        origin = vector(origin, 3)
    if abs(sum((origin[i] - plane["origin"][i]) * plane["normal"][i] for i in range(3))) > 1e-7:
        raise ValueError("canvas origin must lie on attachment plane")
    return {
        "name": name, "image_sha256": hashlib.sha256(raw).hexdigest(), "mime": mime,
        "width_px": width, "height_px": height,
        "scale_mm_per_px": positive(params["scale_mm_per_px"]),
        "origin": origin,
        "attachment": params["attachment"], "plane": plane,
        "image_base64": params["image_base64"],
    }


def calibration(params, canvases):
    ident = params.get("canvas_id")
    if ident not in canvases:
        raise ValueError("missing canvas")
    a, b = vector(params["point_a"], 2), vector(params["point_b"], 2)
    width, height = canvases[ident]["width_px"], canvases[ident]["height_px"]
    if any(not (0 <= p[0] <= width and 0 <= p[1] <= height) for p in (a, b)):
        raise ValueError("calibration points lie outside image")
    distance = math.dist(a, b)
    if distance <= 0:
        raise ValueError("calibration points must be distinct")
    return positive(positive(params["distance_mm"]) / distance)
