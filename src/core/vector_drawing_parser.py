"""Native 2D drawing evidence and conservative, offline Schema v2 reconstruction.

Raw DXF positions are in drawing units. PDF and IR positions use a Y-up
paper coordinate system. Model coordinates are relative to the selected
face's lower-left envelope, with the base at Z=0.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterator
import math
from pathlib import Path
import re
from statistics import median
from typing import Any

from . import schema

Point = tuple[float, float]
Box = tuple[float, float, float, float]
Record = dict[str, Any]
Groups = list[tuple[int, str]]
_PDF_MM = 25.4 / 72
_JOIN = 0.002
_CONFLICT = 0.5
_FRAME = {"BORDER", "FRAME", "TITLEBLOCK", "TITLE_BLOCK"}
_HATCH = {"SECTION_HATCH", "HATCH"}
_AUX = _FRAME | _HATCH | {"CENTER", "CENTERLINE", "DIM", "DIMENSION", "GDT",
                         "SECTION_CUT", "TEXT", "HIDDEN", "ANNOTATION"}
_UNIT_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0, 9: 0.0254,
            10: 914.4, 13: 0.001, 14: 100.0}


def _read(source: Path | str | bytes, max_bytes: int, kind: str) -> bytes:
    if not isinstance(max_bytes, int) or max_bytes <= 0:
        raise ValueError("大小上限 max_bytes 必须为正整数")
    try:
        if isinstance(source, bytes):
            data = source
        elif isinstance(source, str) and (
            not source.strip() or "\n" in source or "\r" in source or source.startswith("%PDF")
        ):
            data = source.encode("utf-8")
        else:
            with Path(source).open("rb") as stream:
                data = stream.read(max_bytes + 1)
    except (OSError, TypeError, ValueError) as exc:
        raise ValueError(f"{kind} 输入无法读取") from exc
    if not data.strip():
        raise ValueError(f"{kind} 输入为空")
    if len(data) > max_bytes:
        raise ValueError(f"{kind} 输入超过大小上限（{max_bytes} 字节）")
    return data


def _dxf_sections(data: bytes) -> dict[str, Groups]:
    if any(byte < 32 and byte not in (9, 10, 13) for byte in data):
        raise ValueError("DXF 含二进制数据，仅支持文本 DXF")
    for encoding in ("utf-8-sig", "gb18030", "cp1252"):
        try:
            lines = re.split(r"\r\n|\n|\r", data.decode(encoding))
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("DXF 文本编码无法解码")
    while lines and not lines[-1].strip():
        lines.pop()
    try:
        if len(lines) % 2:
            raise ValueError
        pairs = [(int(lines[i]), lines[i + 1].strip()) for i in range(0, len(lines), 2)]
        if any(not 0 <= code <= 1071 for code, _ in pairs):
            raise ValueError
    except ValueError as exc:
        raise ValueError("DXF 组码或组值损坏") from exc
    sections: dict[str, Groups] = {}
    name = None
    cursor = 0
    while cursor < len(pairs):
        code, value = pairs[cursor]
        cursor += 1
        if code == 999:
            continue
        if name is None:
            if (code, value) == (0, "EOF") and not any(c != 999 for c, _ in pairs[cursor:]):
                if "ENTITIES" in sections:
                    return sections
                break
            if (code, value) != (0, "SECTION") or cursor == len(pairs):
                break
            code, name = pairs[cursor]
            cursor += 1
            if code != 2 or not name or name in sections:
                break
            sections[name] = []
        elif (code, value) == (0, "ENDSEC"):
            name = None
        elif (code, value) in ((0, "SECTION"), (0, "EOF")):
            break
        else:
            sections[name].append((code, value))
    raise ValueError("DXF 段落结构损坏，需有完整 ENTITIES、ENDSEC 和 EOF")


def _records(groups: Groups) -> Iterator[tuple[str, Groups]]:
    kind, fields = "", []
    for code, value in groups:
        if code == 0:
            if kind:
                yield kind, fields
            kind, fields = value, []
        elif kind:
            fields.append((code, value))
        else:
            raise ValueError("DXF 实体缺少组码 0")
    if kind:
        yield kind, fields


def _num(value: Any) -> float:
    try:
        number = float(value)
        if math.isfinite(number) and abs(number) <= 1e12:
            return number
    except (ValueError, TypeError):
        pass
    raise ValueError(f"DXF 数值无效：{str(value)[:60]}")


def _integer(value: Any) -> int:
    number = _num(value)
    if not number.is_integer():
        raise ValueError("DXF 整数组码无效")
    return int(number)


def _point(fields: dict[int, str], code: int = 10) -> Point:
    return _num(fields.get(code)), _num(fields.get(code + 10))


def _dxf_text(value: str) -> str:
    value = re.sub(r"%%([cdp])", lambda m: {"c": "Ø", "d": "°", "p": "±"}[m[1].lower()],
                   value, flags=re.I)
    value = re.sub(r"\\U\+([0-9a-f]{4})", lambda m: "Ø" if m[1].lower() == "2205"
                   else chr(int(m[1], 16)), value, flags=re.I)
    value = re.sub(r"\\[fFcChHwWtTqQaA][^;]*;", "", value)
    value = re.sub(r"\\S([^;]*);", lambda m: re.sub(r"[#^]", "/", m[1]), value)
    value = re.sub(r"\\[LlOoKk]|%%[uUoO]", "", value)
    return value.replace(r"\P", "\n").replace(r"\~", " ").replace("{", "").replace("}", "").strip()


def _role(layer: str) -> str:
    name = layer.upper()
    if name in _FRAME:
        return "frame"
    if name in _HATCH:
        return "hatch"
    if name in {"CENTER", "CENTERLINE"}:
        return "center"
    return "annotation" if name in _AUX else "geometry"


def _line(start: Point, end: Point, layer: str = "0", **fields: Any) -> Record:
    return {"type": "LINE", "layer": layer, "start": start, "end": end, **fields}


def _arc(center: Point, radius: float, start: float, sweep: float, layer: str,
         **fields: Any) -> Record:
    return {"type": "ARC", "layer": layer, "center": center, "radius": radius,
            "start_angle_deg": start % 360, "sweep_deg": sweep,
            "end_angle_deg": (start + sweep) % 360, **fields}


def _poly_edges(vertices: list[tuple[float, float, float]], closed: bool, layer: str) -> list[Record]:
    edges = []
    for a, b in zip(vertices, vertices[1:] + (vertices[:1] if closed else [])):
        x, y, bulge = a
        dx, dy = b[0] - x, b[1] - y
        chord = math.hypot(dx, dy)
        if chord == 0:
            continue
        if abs(bulge) < 1e-12:
            edges.append(_line(a[:2], b[:2], layer))
            continue
        offset = (1 / bulge - bulge) * 0.25
        center = (x + dx / 2 - dy * offset, y + dy / 2 + dx * offset)
        start = math.degrees(math.atan2(y - center[1], x - center[0]))
        edges.append(_arc(center, chord * (abs(bulge) + 1 / abs(bulge)) / 4,
                          start, math.degrees(4 * math.atan(bulge)), layer, bulge=bulge))
    return edges


def _vertices(fields: Groups) -> list[tuple[float, float, float]]:
    points = []
    current: dict[int, str] = {}
    for code, value in fields:
        if code == 10:
            if current:
                points.append((*_point(current), _num(current.get(42, 0))))
            current = {10: value}
        elif code in (20, 42) and current:
            current[code] = value
    if current:
        points.append((*_point(current), _num(current.get(42, 0))))
    return points


def _entity(kind: str, groups: Groups, layer: str) -> Record:
    fields = dict(groups)
    entity = {"type": kind, "layer": layer}
    if kind == "LINE":
        entity.update(start=_point(fields), end=_point(fields, 11))
    elif kind in {"CIRCLE", "ARC"}:
        center, radius = _point(fields), _num(fields.get(40))
        if radius <= 0:
            raise ValueError("DXF 圆或圆弧半径必须大于零")
        if kind == "ARC":
            start, end = _num(fields.get(50)), _num(fields.get(51))
            return _arc(center, radius, start, (end - start) % 360 or 360, layer)
        entity.update(center=center, radius=radius)
    elif kind in {"LWPOLYLINE", "POLYLINE"}:
        vertices = _vertices(groups)
        closed = bool(_integer(fields.get(70, 0)) & 1)
        if len(vertices) < 2 or (90 in fields and _integer(fields[90]) != len(vertices)):
            raise ValueError("DXF 多段线顶点数量无效")
        entity.update(vertices=vertices, closed=closed, segments=_poly_edges(vertices, closed, layer))
    elif kind in {"TEXT", "MTEXT", "DIMENSION"}:
        raw = "".join(value for code, value in groups if code in (1, 3) and
                      (kind == "MTEXT" or code == 1))
        coords = {str(code): _point(fields, code) for code in range(10, 17)
                  if code in fields and code + 10 in fields}
        rotation = _num(fields.get(50, 0))
        if kind == "MTEXT" and 50 not in fields and "11" in coords:
            dx, dy = coords["11"]
            rotation = math.degrees(math.atan2(dy, dx))
        entity.update(text=_dxf_text(raw), raw_text=raw,
                      position=coords.get("11" if kind == "DIMENSION" else "10", coords.get("10")),
                      rotation_deg=rotation)
        if kind == "DIMENSION":
            entity.update(measurement=_num(fields[42]) if 42 in fields else None,
                          coordinates=coords, dimension_type=_integer(fields.get(70, 0)) & 15)
    else:
        entity["groups"] = groups
    return entity


def _block_transform(fields: dict[int, str], base: Point, column: int, row: int):
    sx, sy = _num(fields.get(41, 1)), _num(fields.get(42, 1))
    if sx == 0 or sy == 0:
        raise ValueError("DXF INSERT 缩放不可为零")
    angle = math.radians(_num(fields.get(50, 0)))
    cosine, sine = math.cos(angle), math.sin(angle)
    x, y = _point(fields)
    dx, dy = column * _num(fields.get(44, 0)), row * _num(fields.get(45, 0))

    def transform(p: Point) -> Point:
        u, v = (p[0] - base[0]) * sx + dx, (p[1] - base[1]) * sy + dy
        return x + u * cosine - v * sine, y + u * sine + v * cosine

    return transform


def _curve_point(center: Point, radius: float, angle: float) -> Point:
    return center[0] + radius * math.cos(angle), center[1] + radius * math.sin(angle)


def _transform(entity: Record, transform) -> Record:
    result = dict(entity)
    zero, ux, uy = (transform(p) for p in ((0, 0), (1, 0), (0, 1)))
    u, v = ((p[0] - zero[0], p[1] - zero[1]) for p in (ux, uy))
    sx, sy = math.hypot(*u), math.hypot(*v)
    direction = 1 if u[0] * v[1] - u[1] * v[0] > 0 else -1
    for key in ("start", "end", "center", "position"):
        if entity.get(key) is not None:
            result[key] = transform(entity[key])
    if "rotation_deg" in entity:
        angle = math.radians(entity["rotation_deg"])
        result["rotation_deg"] = math.degrees(math.atan2(
            u[1] * math.cos(angle) + v[1] * math.sin(angle),
            u[0] * math.cos(angle) + v[0] * math.sin(angle)))
    if "coordinates" in entity:
        result["coordinates"] = {k: transform(p) for k, p in entity["coordinates"].items()}
    if "segments" in entity:
        result["segments"] = [_transform(seg, transform) for seg in entity["segments"]]
        result["vertices"] = [(*transform((x, y)), bulge * direction)
                              for x, y, bulge in entity["vertices"]]
    if entity["type"] in {"CIRCLE", "ARC"}:
        start, sweep = entity.get("start_angle_deg", 0), entity.get("sweep_deg", 360)
        if not math.isclose(sx, sy, rel_tol=1e-8, abs_tol=1e-10):
            # An affine image of a circle is an ellipse, even when nested in a block.
            result.update(type="ELLIPSE", source_type=entity["type"],
                          axes=[tuple(c * entity["radius"] for c in axis) for axis in (u, v)],
                          start_angle_deg=start, sweep_deg=sweep)
            del result["radius"]
        elif entity["type"] == "ARC":
            result.update(_arc(result["center"], entity["radius"] * sx,
                               math.degrees(math.atan2(u[1], u[0])) + direction * start,
                               direction * sweep, entity["layer"]))
        else:
            result["radius"] *= sx
    elif entity["type"] == "ELLIPSE":
        result["axes"] = [(u[0] * x + v[0] * y, u[1] * x + v[1] * y)
                          for x, y in entity["axes"]]
    return result


def _expand_dxf(records: list[tuple[str, Groups]], blocks: dict, inherited: str = "0",
                stack: tuple[str, ...] = (), budget: list[int] | None = None) -> Iterator[Record]:
    if budget is None:
        budget = [500_000]
    index = 0
    while index < len(records):
        budget[0] -= 1
        if budget[0] < 0:
            raise ValueError("DXF 展开实体数超过上限")
        kind, groups = records[index]
        index += 1
        fields = dict(groups)
        layer = fields.get(8, "0")
        layer = inherited if layer == "0" else layer
        if kind == "INSERT":
            name = fields.get(2, "").casefold()
            if name in stack or len(stack) >= 32:
                raise ValueError("DXF INSERT 块循环引用或嵌套过深")
            if name not in blocks:
                raise ValueError(f"DXF INSERT 引用缺失块：{name}")
            base, children = blocks[name]
            cols, rows = _integer(fields.get(70, 1)), _integer(fields.get(71, 1))
            if min(cols, rows) < 1 or cols * rows > 10_000:
                raise ValueError("DXF INSERT 阵列数量无效或超限")
            for row in range(rows):
                for col in range(cols):
                    transform = _block_transform(fields, base, col, row)
                    for child in _expand_dxf(children, blocks, layer, (*stack, name), budget):
                        yield _transform(child, transform)
        elif kind == "POLYLINE":
            vertices = []
            while index < len(records) and records[index][0] == "VERTEX":
                vertices.extend((c, v) for c, v in records[index][1] if c in (10, 20, 42))
                index += 1
            if index >= len(records) or records[index][0] != "SEQEND":
                raise ValueError("DXF POLYLINE 缺少 SEQEND")
            index += 1
            if _integer(fields.get(70, 0)) & (8 | 16 | 64):
                yield {"type": "UNSUPPORTED_POLYLINE_3D", "layer": layer}
            else:
                yield _entity(kind, [(c, v) for c, v in groups if c not in (10, 20, 42)] + vertices, layer)
        elif kind not in {"ATTRIB", "SEQEND"}:
            if kind == "VERTEX":
                raise ValueError("DXF VERTEX 缺少 POLYLINE")
            yield _entity(kind, groups, layer)


def parse_dxf_drawing(source: Path | str | bytes, *, max_bytes: int = 20 * 1024 * 1024) -> Record:
    """Read ASCII DXF entities and expand planar INSERTs in document order."""
    sections = _dxf_sections(_read(source, max_bytes, "DXF"))
    header = sections.get("HEADER", [])
    for idx, item in enumerate(header):
        if item == (9, "$INSUNITS"):
            if idx + 1 >= len(header) or header[idx + 1][0] not in (70, 280):
                raise ValueError("DXF $INSUNITS 缺少单位代码")
            insunits = _integer(header[idx + 1][1])
            break
    else:
        insunits = None
    layers = {dict(fields)[2] for kind, fields in _records(sections.get("TABLES", []))
              if kind == "LAYER" and 2 in dict(fields)}
    blocks = {}
    current = None
    for kind, groups in _records(sections.get("BLOCKS", [])):
        fields = dict(groups)
        if kind == "BLOCK" and current is None:
            current = fields.get(2, fields.get(3, "")).casefold()
            if not current or current in blocks:
                raise ValueError("DXF BLOCK 名称缺失或重复")
            blocks[current] = (_point(fields) if 10 in fields else (0.0, 0.0), [])
        elif kind == "ENDBLK" and current is not None:
            current = None
        elif current is not None and kind != "BLOCK":
            blocks[current][1].append((kind, groups))
        else:
            raise ValueError("DXF BLOCKS 段落损坏")
    if current is not None:
        raise ValueError("DXF BLOCK 缺少 ENDBLK")
    entities = list(_expand_dxf(list(_records(sections["ENTITIES"])), blocks))
    layers.update(entity["layer"] for entity in entities)
    lines, arcs = [], []
    for entity in entities:
        entity["layer_role"] = _role(entity["layer"])
        for edge in entity.get("segments", [entity]):
            if edge["type"] == "LINE":
                lines.append(edge)
            elif edge["type"] == "ARC":
                arcs.append(edge)
    return {"file_type": "dxf", "insunits": insunits, "entities": entities,
            "layers": sorted(layers), "layer_counts": dict(Counter(e["layer"] for e in entities)),
            "lines": lines, "arcs": arcs,
            "circles": [e for e in entities if e["type"] == "CIRCLE"],
            "texts": [e for e in entities if e["type"] in {"TEXT", "MTEXT", "DIMENSION"}],
            "dimensions": [e for e in entities if e["type"] == "DIMENSION"]}

def _box(points) -> Box:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _inside(outer: Box, inner: Box, pad: float = _JOIN) -> bool:
    return (outer[0] - pad <= inner[0] and outer[1] - pad <= inner[1]
            and inner[2] <= outer[2] + pad and inner[3] <= outer[3] + pad)


def _size(box: Box) -> Point:
    return box[2] - box[0], box[3] - box[1]


def _circle_box(circle: Record) -> Box:
    x, y = circle["center"]
    r = circle["radius"]
    return x - r, y - r, x + r, y + r


def _fit_circle(points: list[Point], *, bezier: bool = False) -> Record | None:
    if len(points) < (8 if bezier else 12):
        return None
    import numpy as np

    coords = np.asarray(points)
    origin = coords.mean(axis=0)
    shifted = coords - origin
    magnitude = float(np.max(np.abs(shifted)))
    if magnitude < _JOIN:
        return None
    shifted /= magnitude
    coeff, _, rank, _ = np.linalg.lstsq(
        np.column_stack((2 * shifted, np.ones(len(points)))),
        np.sum(shifted ** 2, axis=1), rcond=None)
    if rank != 3:
        return None
    radial = shifted - coeff[:2]
    distances = np.linalg.norm(radial, axis=1)
    radius = float(distances.mean())
    if radius <= 0 or np.max(np.abs(distances - radius)) >= 0.02 * radius:
        return None
    angles = np.arctan2(radial[:, 1], radial[:, 0])
    steps = (np.diff(np.r_[angles, angles[0]]) + np.pi) % (2 * np.pi) - np.pi
    if abs(abs(steps.sum()) - 2 * np.pi) > 0.01 or np.max(np.abs(steps)) > 0.7:
        return None
    if min(abs(steps)) < 1e-6 or (min(steps) < 0 < max(steps)):
        return None
    if not bezier and np.max(np.abs(steps)) > 2.0 * np.min(np.abs(steps)):
        return None
    return {"type": "CIRCLE", "center": tuple(float(n) for n in origin + magnitude * coeff[:2]),
            "radius": radius * magnitude, "source": "bezier_fit" if bezier else "polygon_fit",
            "radial_residual": float(np.max(np.abs(distances - radius)) / radius)}


def _bezier_points(points: tuple[Point, ...]) -> Iterator[Point]:
    for index in range(1, 9):
        t = index / 8
        weights = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3)
        yield tuple(sum(w * p[axis] for w, p in zip(weights, points)) for axis in (0, 1))


def _rect_edges(box: Box, **fields: Any) -> list[Record]:
    x0, y0, x1, y1 = box
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [_line(a, b, **fields) for a, b in zip(corners, corners[1:] + corners[:1])]


def _path_geometry(path: Record, point) -> tuple[list[Record], list[Record], list[Box], list[Record]]:
    lines, circles, rectangles, curves = [], [], [], []
    style = {"stroke_rgb": path.get("color"), "stroke_width_pt": path.get("width"),
             "dashes": path.get("dashes"), "layer": path.get("layer") or "0"}
    run: list[Point] = []
    beziers: list[tuple[Point, ...]] = []

    def flush(close: bool = False) -> None:
        if not run:
            return
        if close and math.dist(run[0], run[-1]) > _JOIN:
            run.append(run[0])
        closed = len(run) > 2 and math.dist(run[0], run[-1]) <= _JOIN
        circle = _fit_circle(run[:-1], bezier=bool(beziers)) if closed else None
        if circle:
            circles.append({**circle, **style})
        else:
            lines.extend(_line(a, b, **style) for a, b in zip(run, run[1:]) if math.dist(a, b) > 1e-7)
            curves.extend({"type": "BEZIER", "control_points": c, **style} for c in beziers)
        run.clear()
        beziers.clear()

    for item in path["items"]:
        kind = item[0]
        if kind in {"l", "c"}:
            coords = tuple(point(p) for p in item[1:])
            if run and math.dist(run[-1], coords[0]) > _JOIN:
                flush()
            if not run:
                run.append(coords[0])
            if kind == "l":
                if math.dist(run[-1], coords[-1]) > 1e-7:
                    run.append(coords[-1])
            else:
                beziers.append(coords)
                run.extend(_bezier_points(coords))
        elif kind == "re":
            flush()
            rect = item[1]
            bounds = _box([point(rect.tl), point(rect.br)])
            rectangles.append(bounds)
            lines.extend(_rect_edges(bounds, **style))
        elif kind == "qu":
            flush()
            quad = item[1]
            run.extend(point(p) for p in (quad.ul, quad.ur, quad.lr, quad.ll))
            flush(True)
    flush(bool(path.get("closePath")) or path.get("type") == "f")
    return lines, circles, rectangles, curves


def _remove_hatching(lines: list[Record]) -> tuple[list[Record], int]:
    # Group by direction and perpendicular offset. A stripe may be split by a void.
    buckets: dict[tuple, list[tuple[float, float, float, int]]] = defaultdict(list)
    for index, line in enumerate(lines):
        (x0, y0), (x1, y1) = line["start"], line["end"]
        angle = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180
        if min(abs(angle - 45), abs(angle - 135)) > 0.4:
            continue
        sign = 1 if angle < 90 else -1
        projected = sorted(((x0 + sign * y0) / math.sqrt(2), (x1 + sign * y1) / math.sqrt(2)))
        offset = ((y0 + y1) - sign * (x0 + x1)) / (2 * math.sqrt(2))
        key = (sign, line.get("stroke_rgb"), line.get("stroke_width_pt"), line["layer"])
        buckets[key].append((offset, *projected, index))
    excluded = {i for i, line in enumerate(lines) if _role(line["layer"]) == "hatch"}
    for entries in buckets.values():
        entries.sort()
        stripes: list[list[tuple[float, float, float, int]]] = []
        for entry in entries:
            if stripes and abs(entry[0] - stripes[-1][0][0]) < 0.025:
                stripes[-1].append(entry)
            else:
                stripes.append([entry])
        start = 0
        while start < len(stripes) - 4:
            first, second = stripes[start:start + 2]
            gap = second[0][0] - first[0][0]
            if not 0.08 <= gap <= 4.0:
                start += 1
                continue
            end = start + 2
            while end < len(stripes):
                prev, current = stripes[end - 1:end + 1]
                if abs(current[0][0] - prev[0][0] - gap) > max(0.03, gap * 0.08):
                    break
                if not any(min(a[2], b[2]) - max(a[1], b[1]) > 0.1 for a in prev for b in current):
                    break
                end += 1
            if end - start >= 5 and any(min(a[2], b[2]) - max(a[1], b[1]) > 0.1
                                       for a in first for b in second):
                excluded.update(entry[3] for stripe in stripes[start:end] for entry in stripe)
                start = end - 1
            else:
                start += 1
    return [line for i, line in enumerate(lines) if i not in excluded], len(excluded)


def _clip_line(line: Record, box: Box) -> Record | None:
    start, end = line["start"], line["end"]
    lo, hi = 0.0, 1.0
    for axis in (0, 1):
        base, delta = start[axis], end[axis] - start[axis]
        if abs(delta) < 1e-12:
            if not box[axis] <= base <= box[axis + 2]:
                return None
        else:
            a, b = sorted(((box[axis] - base) / delta, (box[axis + 2] - base) / delta))
            lo, hi = max(lo, a), min(hi, b)
    if hi <= lo:
        return None
    return {**line, "start": tuple(a + (b - a) * lo for a, b in zip(start, end)),
            "end": tuple(a + (b - a) * hi for a, b in zip(start, end))}


def _dedup_circles(circles: list[Record]) -> list[Record]:
    result = []
    for circle in circles:
        if not any(math.dist(circle["center"], prev["center"]) <= _JOIN
                   and abs(circle["radius"] - prev["radius"]) <= _JOIN for prev in result):
            result.append(circle)
    return result


def _aimr_pdf(texts: list[Record], width: float, height: float) -> bool:
    return abs(width - 420) < 0.1 and abs(height - 297) < 0.1 and any(
        "AIMR" in t["text"] and "v4.6" in t["text"] for t in texts)


def _rgb(hex_value: str) -> tuple[float, ...]:
    return tuple(int(hex_value[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _style_matches(record: Record, color: str, width: float) -> bool:
    rgb = record.get("stroke_rgb")
    return (rgb is not None and math.dist(rgb, _rgb(color)) < 0.005
            and abs((record.get("stroke_width_pt") or 0) - width) < 0.02)


def _title_box(rectangles: list[Box], texts: list[Record], sheet: Box) -> Box | None:
    width, height = _size(sheet)
    for box in rectangles:
        w, h = _size(box)
        if not (0.16 * width <= w <= 0.66 * width and 0.035 * height <= h <= 0.26 * height
                and box[2] >= 0.78 * width and box[1] <= 0.11 * height):
            continue
        inside = [t["text"] for t in texts if t["position"] and
                  _inside(box, (*t["position"], *t["position"]))]
        if any(re.search(r"图号|零件名称|drawing\s*(?:no\.?|number)|part\s*name|材料|material|比例|scale",
                         s, re.I) for s in inside):
            return box
    return None


def parse_pdf_vector_drawing(source: Path | str | bytes, *, page: int = 1,
                             crop: dict[str, float] | None = None,
                             max_bytes: int = 30 * 1024 * 1024) -> Record:
    """Extract PDF strokes and text spans in unrotated, Y-up paper mm."""
    import pymupdf

    data = _read(source, max_bytes, "PDF")
    if not data.startswith(b"%PDF-"):
        raise ValueError("PDF 文件头无效")
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise ValueError("PDF 页码须为从 1 开始的整数")
    if crop is not None:
        try:
            x, y, w, h = (float(crop[k]) for k in ("x", "y", "w", "h"))
            if (not all(math.isfinite(v) for v in (x, y, w, h))
                    or min(x, y) < 0 or min(w, h) <= 0 or max(x + w, y + h) > 1 + 1e-12):
                raise ValueError
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("PDF 裁剪须提供页面范围内的归一化 x、y、w、h") from exc
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except (RuntimeError, ValueError) as exc:
        raise ValueError("PDF 无法打开，文件可能损坏") from exc
    with document:
        if document.is_encrypted or document.needs_pass or (document.metadata or {}).get("encryption"):
            raise ValueError("PDF 已加密，仅支持未加密 PDF")
        if page > document.page_count:
            raise ValueError(f"PDF 页码超出范围（共 {document.page_count} 页）")
        try:
            pdf_page = document[page - 1]
            width, height = pdf_page.cropbox.width * _PDF_MM, pdf_page.cropbox.height * _PDF_MM
            drawings = pdf_page.get_drawings()
            blocks = pdf_page.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)
        except (RuntimeError, ValueError) as exc:
            raise ValueError("PDF 页面解析失败，页面内容可能损坏") from exc

    def point(p) -> Point:
        return p[0] * _PDF_MM, height - p[1] * _PDF_MM

    texts = []
    for block in blocks["blocks"]:
        for row in block.get("lines", []):
            ux, uy = row["dir"]
            for span in row["spans"]:
                if span["text"].strip():
                    bounds = span["bbox"]
                    texts.append({"type": "TEXT", "layer": "TEXT", "text": span["text"].strip(),
                                  "position": point(span["origin"]), "rotation_deg": math.degrees(math.atan2(-uy, ux)),
                                  "bbox_paper_mm": _box([point(bounds[:2]), point(bounds[2:])])})
    sheet = (0.0, 0.0, width, height)
    aimr = _aimr_pdf(texts, width, height)
    lines, circles, rectangles, curves = [], [], [], []
    section_boxes = []
    for path in drawings:
        # A filled white page is a background, even if represented as a path.
        if path.get("type") == "f" and path.get("fill") == (1.0, 1.0, 1.0):
            continue
        a, b, c, d = _path_geometry(path, point)
        lines.extend(a)
        circles.extend(b)
        rectangles.extend(c)
        curves.extend(d)
        if aimr and a and _style_matches(a[0], "0e7490", 0.75):
            section_boxes.extend(c or _rectangles(a))
    rectangles = list(dict.fromkeys(rectangles + _rectangles(lines)))
    title_box = (230, 10, 410, 66) if aimr else _title_box(rectangles, texts, sheet)
    title_texts = [t for t in texts if title_box and _inside(title_box, (*t["position"], *t["position"]), 0.3)]
    frames = [box for box in rectangles if _size(box)[0] >= width * 0.84
              and _size(box)[1] >= height * 0.84 and _inside(sheet, box, 0.3)]
    ruled = frames + ([title_box] if title_box else [])
    if aimr:
        ruled += [(268, 72, 406, 174), (268, 178, 406, 282)]
        if any("孔位与制造特征" in t["text"] or "AIMR" in t["text"] for t in texts):
            ruled.append((148, 14, 225, 68))

    def frame_line(line: Record) -> bool:
        a, b = line["start"], line["end"]
        return (_role(line["layer"]) == "frame"
                or any(_inside(box, _box([a, b]), 0.01) and
                       (box not in frames or
                        any(abs(a[axis] - edge) < 0.01 and abs(b[axis] - edge) < 0.01
                            for axis in (0, 1) for edge in (box[axis], box[axis + 2]))
                        or (math.dist(a, b) <= 3.01 and
                            any(abs(p[axis] - edge) < 0.01 for p in (a, b) for axis in (0, 1)
                                for edge in (box[axis], box[axis + 2]))))
                       for box in ruled))

    lines = [line for line in lines if not frame_line(line)]
    lines, hatch_count = _remove_hatching(lines)
    circles = [c for c in circles if not any(_inside(box, _circle_box(c)) for box in ruled if box not in frames)]
    curves = [c for c in curves if not any(_inside(box, _box(c["control_points"]), 0.01)
                                           for box in ruled if box not in frames)]
    if crop is not None:
        region = (x * width, (1 - y - h) * height, (x + w) * width, (1 - y) * height)
        lines = [clipped for line in lines if (clipped := _clip_line(line, region))]
        circles = [c for c in circles if _inside(region, _circle_box(c))]
        curves = [c for c in curves if _inside(region, _box(c["control_points"]))]
        texts = [t for t in texts if (b := t["bbox_paper_mm"]) and
                 b[0] <= region[2] and b[2] >= region[0] and b[1] <= region[3] and b[3] >= region[1]]
    else:
        region = sheet
    geometry = [line for line in lines if _role(line["layer"]) == "geometry" and
                (not aimr or _style_matches(line, "0f172a", 0.75)
                 or _style_matches(line, "0f172a", 1.0))]
    geometry, fragmented_circles = _recover_line_circles(geometry)
    circles.extend(fragmented_circles)
    circles = _dedup_circles(circles)
    geometry_circles = [c for c in circles if _role(c["layer"]) == "geometry" and
                        (not aimr or _style_matches(c, "0f172a", 0.75))]
    vector = bool(geometry_circles or any(len(points) >= 3 and min(_size(_box(points))) > 0.5
                                         for _, points, _ in _line_components(_unique_lines(geometry))))
    return {"file_type": "pdf", "page": page, "page_size_mm": [width, height],
            "crop_bbox_paper_mm": region, "is_vector_drawing": vector,
            "mode": "vector" if vector else "raster_only", "aimr_export": aimr,
            "lines": lines, "geometry_lines": geometry, "circles": circles,
            "geometry_circles": geometry_circles, "curves": curves,
            "rectangles": [b for b in rectangles if b not in ruled and _inside(region, b)],
            "texts": texts, "title_block_texts": title_texts, "hatch_filtered_count": hatch_count,
            "section_boxes": section_boxes}


def _unique_lines(lines: list[Record]) -> dict[tuple[Point, Point], Record]:
    # A spatial hash assigns near-coincident endpoints to one vertex even on
    # opposite sides of a rounding-bin boundary.
    grid: dict[tuple[int, int], list[Point]] = defaultdict(list)

    def vertex(p: Point) -> Point:
        x, y = (math.floor(v / _JOIN) for v in p)
        for i in range(x - 1, x + 2):
            for j in range(y - 1, y + 2):
                for candidate in grid.get((i, j), ()):
                    if math.dist(p, candidate) <= _JOIN:
                        return candidate
        grid[x, y].append(p)
        return p

    result = {}
    for line in lines:
        a, b = vertex(line["start"]), vertex(line["end"])
        if a != b:
            result.setdefault(tuple(sorted((a, b))), line)
    return result


def _line_components(edges: dict[tuple[Point, Point], Record]):
    graph: dict[Point, list[Point]] = defaultdict(list)
    for a, b in edges:
        graph[a].append(b)
        graph[b].append(a)
    seen = set()
    for start in graph:
        if start in seen:
            continue
        component, pending = {start}, [start]
        while pending:
            for p in graph[pending.pop()]:
                if p not in component:
                    component.add(p)
                    pending.append(p)
        seen.update(component)
        yield start, component, graph


def _line_rings(edges: dict[tuple[Point, Point], Record]) -> Iterator[list[Point]]:
    for start, component, graph in _line_components(edges):
        if len(component) < 3 or any(len(graph[p]) != 2 for p in component):
            continue
        ring = [start]
        current = graph[start][0]
        while current != start:
            a, b = graph[current]
            following = b if a == ring[-1] else a
            ring.append(current)
            current = following
        yield ring


def _rectangles(lines: list[Record]) -> list[Box]:
    edges = _unique_lines(lines)
    boxes = []
    # Accept rectangles with split edges too. Compress collinear degree-two
    # vertices before looking for corners. Full edges survive view internals.
    axis_edges = {key: val for key, val in edges.items()
                  if min(abs(key[0][i] - key[1][i]) for i in (0, 1)) < _JOIN}
    for ring in _line_rings(axis_edges):
        b = _box(ring)
        w, h = _size(b)
        if min(w, h) > _JOIN and all(
            min(abs(a[i] - edge) + abs(c[i] - edge)
                for i in (0, 1) for edge in (b[i], b[i + 2])) < 2 * _JOIN
            for a, c in zip(ring, ring[1:] + ring[:1])
        ):
            boxes.append(b)
    vertical: dict[Point, list[Point]] = defaultdict(list)
    horizontal = set()
    for a, b in axis_edges:
        if abs(a[0] - b[0]) < _JOIN:
            lo, hi = sorted((a, b), key=lambda p: p[1])
            vertical[lo].append(hi)
        else:
            horizontal.add((a, b))
    for a, b in sorted(horizontal):
        for c in vertical[a]:
            for d in vertical[b]:
                if abs(c[1] - d[1]) < _JOIN and (c, d) in horizontal:
                    boxes.append(_box([a, b, c, d]))
    return list(dict.fromkeys(boxes))


def _recover_line_circles(lines: list[Record]) -> tuple[list[Record], list[Record]]:
    edges = _unique_lines(lines)
    consumed = set()
    circles = []
    for points in _line_rings(edges):
        if circle := _fit_circle(points):
            keys = [tuple(sorted((a, b))) for a, b in zip(points, points[1:] + points[:1])]
            consumed.update(keys)
            style = {k: v for k, v in edges[keys[0]].items() if k not in {"type", "start", "end"}}
            circles.append({**style, **circle})
    return ([_line(*key, **{k: v for k, v in edge.items() if k not in {"type", "start", "end"}})
             for key, edge in edges.items() if key not in consumed], circles)

def _contains_circle(outer: Record, inner: Record) -> bool:
    return math.dist(outer["center"], inner["center"]) + inner["radius"] < outer["radius"] - _JOIN


def _aimr_projection_boxes(lines: list[Record], texts: list[Record], spans: list[Record],
                           rectangles: list[Box]) -> list[Box]:
    # The STEP wireframe omits cylindrical silhouette generators in a side view.
    # Recover the envelope only where the exporter supplies both a bound overall
    # dimension and near-full edge coverage across both measured face levels.
    boxes = []
    for text in texts:
        if _view_label(text["text"]) not in {"front", "left"} or not text["position"]:
            continue
        tx, ty = text["position"]
        candidates = []
        for span in spans:
            a, b = span["references"]
            top = span["edge"]
            if span["axis"] or not a - 1 <= tx <= b + 1 or not ty + 3 < top < ty + 40:
                continue
            rows: dict[float, list[tuple[float, float]]] = defaultdict(list)
            for line in lines:
                (x0, y0), (x1, y1) = line["start"], line["end"]
                if (abs(y0 - y1) <= _JOIN and ty + 3 < y0 <= top + 0.035
                        and a - _JOIN <= min(x0, x1) <= max(x0, x1) <= b + _JOIN):
                    rows[round(y0, 3)].append(tuple(sorted((x0, x1))))
            full = []
            for y, intervals in rows.items():
                covered = 0.0
                end = a
                for lo, hi in sorted(intervals):
                    covered += max(0.0, hi - max(lo, end))
                    end = max(end, hi)
                if b - a - covered <= min(0.02 * (b - a), 1.5):
                    full.append(y)
            if len(full) >= 2 and abs(max(full) - top) < 0.035:
                candidates.append((a, min(full), b, max(full)))
        if len(candidates) == 1:
            box = candidates[0]
            if not any(all(abs(a - b) < 0.035 for a, b in zip(box, other)) for other in rectangles):
                boxes.append(box)
    return boxes


def _view_label(text: str) -> str | None:
    patterns = (
        ("section", r"^(?:剖视图|section\s+[a-z].*|[a-z]\s*[-–]\s*[a-z]$)"),
        ("detail", r"^(?:局部放大|detail\s+\w)"),
        ("front", r"^主视图|\bfront(?: view)?\b"),
        ("top", r"^俯视图|^top(?: view)?$|\(top\)"),
        ("left", r"^左视图|\bleft(?: view)?\b"),
    )
    return next((label for label, pattern in patterns if re.search(pattern, text, re.I)), None)


def _make_views(lines: list[Record], circles: list[Record], texts: list[Record],
                section_boxes: list[Box], spans: list[Record], aimr: bool) -> list[Record]:
    section_views = []
    for section in section_boxes:
        section_lines, remaining = [], []
        for line in lines:
            group = section_lines if _inside(section, _box([line["start"], line["end"]])) else remaining
            group.append(line)
        section_circles = [c for c in circles if _inside(section, _circle_box(c))]
        if section_lines or section_circles:
            outlines = [_box([l["start"], l["end"]]) for l in section_lines]
            outlines.extend(_circle_box(c) for c in section_circles)
            bounds = _box(p for b in outlines for p in (b[:2], b[2:]))
            w, h = _size(bounds)
            section_views.append({"label": "section", "label_source": "剖视图框",
                                  "bbox_paper_mm": bounds, "width_paper_mm": w, "height_paper_mm": h,
                                  "outline_kind": "other", "outer_rectangle": None, "outer_circle": None,
                                  "holes": [], "pockets": [], "interior_lines": [],
                                  "components": _make_views(section_lines, section_circles, [], [], [], False)})
            lines = remaining
            circles = [c for c in circles if c not in section_circles]
    texts = [t for t in texts if not (t["position"] and _view_label(t["text"]) == "section" and
             any(_inside(box, (*t["position"], *t["position"])) for box in section_boxes))]
    geometry_lines, fitted_circles = _recover_line_circles(lines)
    circles = _dedup_circles(circles + fitted_circles)
    rectangles = _rectangles(geometry_lines)
    if aimr:
        rectangles.extend(_aimr_projection_boxes(geometry_lines, texts, spans, rectangles))
    outer_rects = [b for b in rectangles if not any(
        other != b and _inside(other, b) for other in rectangles)]
    outside_lines = [line for line in geometry_lines if not any(
        _inside(b, _box([line["start"], line["end"]])) for b in outer_rects)]
    other_boxes = []
    for _, vertices, _ in _line_components(_unique_lines(outside_lines)):
        bounds = _box(vertices)
        if len(vertices) >= 3 and min(_size(bounds)) > 2.0:
            other_boxes.append(bounds)
    outer_circles = [c for c in circles if not any(_inside(b, _circle_box(c), -_JOIN)
                                                   for b in outer_rects + other_boxes)
                     and not any(d is not c and _contains_circle(d, c) for d in circles)]
    candidates = ([(b, None, "rectangle") for b in outer_rects] +
                  [(_circle_box(c), c, "circle") for c in outer_circles] +
                  [(b, None, "other") for b in other_boxes])
    views = []
    for bbox, outer_circle, shape in sorted(candidates, key=lambda p: (-p[0][3], p[0][0], p[0][1])):
        holes = [c for c in circles if (outer_circle and _contains_circle(outer_circle, c))
                 or (not outer_circle and _inside(bbox, _circle_box(c), -_JOIN))]
        pockets = [b for b in rectangles if b != bbox and _inside(bbox, b, -_JOIN)] if not outer_circle else []
        width, height = _size(bbox)
        unexplained = []
        for line in geometry_lines:
            a, b = line["start"], line["end"]
            if not _inside(bbox, _box([a, b])):
                continue
            if any(abs(a[axis] - v) <= _JOIN and abs(b[axis] - v) <= _JOIN
                   for axis in (0, 1) for v in (bbox[axis], bbox[axis + 2])) and not outer_circle:
                continue
            elif not any(_inside(pocket, _box([a, b])) and any(
                abs(a[axis] - v) <= _JOIN and abs(b[axis] - v) <= _JOIN
                for axis in (0, 1) for v in (pocket[axis], pocket[axis + 2])) for pocket in pockets):
                unexplained.append(line)
        views.append({"label": "detail", "label_source": None, "bbox_paper_mm": bbox,
                      "width_paper_mm": width, "height_paper_mm": height,
                      "outline_kind": shape, "outer_rectangle": bbox if shape == "rectangle" else None,
                      "outer_circle": outer_circle,
                      "holes": sorted(holes, key=lambda c: (*c["center"], c["radius"])),
                      "pockets": sorted(pockets), "interior_lines": unexplained})
    # Captions are matched to a nearby envelope, one caption per view.
    for label in ("section", "detail", "front", "top", "left"):
        options = []
        for t in texts:
            if not t["position"] or _view_label(t["text"]) != label:
                continue
            x, y = t["position"]
            for i, v in enumerate(views):
                if v["label_source"]:
                    continue
                x0, y0, x1, y1 = v["bbox_paper_mm"]
                if not x0 - 12 <= x <= x1 + 12:
                    continue
                below = y0 - y
                above = y - y1
                gap = min(abs(below), abs(above)) if label == "section" else abs(below)
                if gap <= (30 if label == "section" else 23):
                    options.append((gap + max(x0 - x, x - x1, 0), i, t["text"]))
        if options:
            _, i, caption = min(options)
            views[i].update(label=label, label_source=caption)
    _infer_views(views)
    return views + section_views


def _infer_views(views: list[Record]) -> None:
    def aligned(a: Record, b: Record, axis: int) -> bool:
        p, q = a["bbox_paper_mm"], b["bbox_paper_mm"]
        overlap = min(p[axis + 2], q[axis + 2]) - max(p[axis], q[axis])
        return overlap >= 0.6 * min(p[axis + 2] - p[axis], q[axis + 2] - q[axis])

    free = [v for v in views if v["label_source"] is None]
    front = next((v for v in views if v["label"] == "front"), None)
    top = next((v for v in views if v["label"] == "top"), None)
    if front is None:
        pairs = [(a, b) for a in free for b in free + ([top] if top else [])
                 if a is not b and a["bbox_paper_mm"][1] > b["bbox_paper_mm"][3]
                 and aligned(a, b, 0) and a["outer_rectangle"]]
        if top:
            pairs = [(a, b) for a, b in pairs if b is top]
        if len(pairs) == 1:
            front, top = pairs[0]
            front.update(label="front", label_source="第一角投影位置")
            if not top["label_source"]:
                top.update(label="top", label_source="第一角投影位置")
    if front:
        for label, axis, test in (
            ("top", 0, lambda p, q: q[3] < p[1]),
            ("left", 1, lambda p, q: q[0] > p[2]),
        ):
            if any(v["label"] == label for v in views):
                continue
            fits = [v for v in free if not v["label_source"] and aligned(front, v, axis)
                    and test(front["bbox_paper_mm"], v["bbox_paper_mm"])]
            if len(fits) == 1:
                fits[0].update(label=label, label_source="第一角投影位置")
    if len(views) == 1 and not views[0]["label_source"]:
        views[0].update(label="front", label_source="单视图")


_N = r"(?:\d{1,12}(?:\.\d{1,12})?|\.\d{1,12})(?![\d.])"
_DIA = r"[ØøΦφ⌀∅]"
_RATIO = re.compile(rf"^\s*(?:(?:比例|scale)\s*[:：]?\s*)?({_N})\s*[:：]\s*({_N})\s*$", re.I)
_LINEAR = re.compile(rf"^\s*({_N})(?:\s*(?:mm|毫米))?(?:\s*(?:±\s*{_N}|\([^)]*\)))?\s*$", re.I)
_OVERALL = re.compile(rf"(?:外形|总尺寸|overall(?:\s+dimensions?)?)\s*[:：]\s*({_N})\s*[×xX]\s*({_N})\s*[×xX]\s*({_N})", re.I)
_THICKNESS = re.compile(rf"(?:板厚|厚度|\bthickness\b|\bT\s*[:：=]|厚(?={_N}))\s*[:：=]?\s*({_N})", re.I)
_DEPTH = re.compile(rf"(?:深(?:度)?|\bdepth\b)\s*[:：=]?\s*({_N})", re.I)
_THROUGH = re.compile(r"通(?:孔|槽)?|\b(?:thru|through)\b", re.I)
_CB = re.compile(rf"(平底沉孔|沉头孔?|沉孔|\bCB(?:ORE)?(?![a-z]))\s*[:：]?\s*{_DIA}?\s*({_N})\s*(?:[×xX]|深|DEPTH)\s*({_N})", re.I)
_CB_TOKEN = re.compile(r"沉头|沉孔|\bCB(?:ORE)?(?![a-z])", re.I)
_CS = re.compile(rf"(?:锥形沉头|沉头孔?|\bCSK\b)\s*[:：]?\s*{_DIA}\s*({_N})\s*[×xX]\s*({_N})\s*°", re.I)
_PCD = re.compile(rf"(?:\bPCD|节圆|分度圆)\s*[:：=]?\s*{_DIA}?\s*({_N})", re.I)
_POCKET_TOKEN = re.compile(r"槽|腔|\bpocket\b|\bslot\b", re.I)


def _annotations(texts: list[Record]) -> list[Record]:
    annotations = []
    for text in texts:
        for value in text["text"].splitlines() or [""]:
            value = value.strip()
            data: Record = {"text": value, "position_paper_mm": text["position"],
                            "layer": text["layer"], "rotation_deg": text.get("rotation_deg", 0)}
            if "bbox_paper_mm" in text:
                data["bbox_paper_mm"] = text["bbox_paper_mm"]
            linear = _LINEAR.fullmatch(value)
            if linear:
                data["linear"] = float(linear[1])
            if text["type"] == "DIMENSION":
                data.update(coordinates=text["coordinates"], measurement=text["measurement"],
                            dimension_type=text["dimension_type"])
                if value in {"", "<>"} and text["measurement"] is not None:
                    if text["dimension_type"] in (0, 1):
                        data.update(linear=text["measurement"], measurement_only=True)
                    elif text["dimension_type"] == 3:
                        data.update(diameter=text["measurement"], count=None, measurement_only=True)
            blanked = value
            for pattern, key in ((_OVERALL, "overall"), (_THICKNESS, "thickness"), (_PCD, "pcd"),
                                 (_CS, "countersink"), (_CB, "counterbore")):
                if match := pattern.search(blanked):
                    if key == "counterbore":
                        data[key] = {"diameter": float(match[2]), "depth": float(match[3])}
                    elif key == "countersink":
                        data[key] = {"diameter": float(match[1]), "angle": float(match[2])}
                    elif key == "overall":
                        data[key] = [float(n) for n in match.groups()]
                    else:
                        data[key] = float(match[1])
                    blanked = blanked[:match.start()] + " " + blanked[match.end():]
            diameter = re.search(rf"(?:(\d+)\s*[×xX*]\s*)?{_DIA}\s*({_N})", blanked)
            if diameter:
                data.update(diameter=float(diameter[2]), count=int(diameter[1]) if diameter[1] else None)
            for pattern, key in (
                (rf"(?<!\w)R\s*({_N})", "fillet"), (rf"(?<!\w)C\s*({_N})", "chamfer"),
                (rf"({_N})\s*[×xX]\s*45\s*°", "chamfer"),
                (rf"(?<!\w)(M{_N}(?:\s*[×xX]\s*{_N})?)", "thread"),
            ):
                if match := re.search(pattern, blanked, re.I):
                    data[key] = match[1] if key == "thread" else float(match[1])
            if match := _DEPTH.search(blanked):
                data["depth"] = float(match[1])
            if _THROUGH.search(blanked):
                data["through"] = True
            if _POCKET_TOKEN.search(blanked):
                data["pocket"] = True
            if _CB_TOKEN.search(value):
                data["counterbore_text"] = True
            if set(data) - {"text", "position_paper_mm", "layer", "rotation_deg", "bbox_paper_mm"}:
                annotations.append(data)
    return annotations


def _title_metadata(texts: list[Record], *, inline_only: bool = False) -> Record:
    meta = {}
    for key, label in (("part_name", r"零件名称|part\s*name"),
                       ("drawing_no", r"图号|drawing\s*(?:no\.?|number)"),
                       ("material", r"材料|material")):
        for t in texts:
            if match := re.match(rf"^(?:{label})\s*[:：]\s*(.+)$", t["text"], re.I):
                meta[key] = match[1].strip()
                break
            if (not inline_only and t["position"] and
                    re.fullmatch(rf"(?:{label})(?:\s*/\s*(?:{label}))?", t["text"], re.I)):
                x, y = t["position"]
                options = [(abs(q["position"][0] - x), q["text"]) for q in texts if q["position"] and
                           2 <= y - q["position"][1] <= 11 and abs(q["position"][0] - x) <= 29]
                if options:
                    meta[key] = min(options)[1]
                    break
    return meta


def _dimension_spans(annotations: list[Record], strokes: list[Record]) -> list[Record]:
    spans = []
    for note in annotations:
        if "linear" not in note:
            continue
        if note["linear"] <= 0:
            continue
        refs = note.get("coordinates", {})
        if note.get("dimension_type") in (0, 1) and {"13", "14"}.issubset(refs):
            a, b = refs["13"], refs["14"]
            axis = 0 if abs(b[0] - a[0]) >= abs(b[1] - a[1]) else 1
            if abs(a[1 - axis] - b[1 - axis]) < 0.05:
                spans.append({**note, "axis": axis, "references": sorted([a[axis], b[axis]]),
                              "edge": a[1 - axis], "edge_error": 0.1})
            continue
        if not note["position_paper_mm"]:
            continue
        axis = int(abs(math.sin(math.radians(note["rotation_deg"]))) > 0.7)
        along, across = note["position_paper_mm"][axis], note["position_paper_mm"][1 - axis]
        if bounds := note.get("bbox_paper_mm"):
            along = (bounds[axis] + bounds[axis + 2]) / 2
        extensions = []
        for line in strokes:
            a, b = line["start"], line["end"]
            if abs(a[axis] - b[axis]) > 0.02 or abs(a[1 - axis] - b[1 - axis]) < 2.8:
                continue
            near, far = sorted((a[1 - axis], b[1 - axis]), key=lambda c: abs(c - across))
            if abs(near - across) <= 2.7:
                extensions.append((a[axis], near, far))
        candidates = []
        for i, (a, tip, root) in enumerate(extensions):
            for b, other_tip, other_root in extensions[i + 1:]:
                if (abs(tip - other_tip) > 0.035 or abs(root - other_root) > 0.035
                        or abs(a - b) < _JOIN):
                    continue
                # DXF places the origin left of the midpoint, PDF centers the span.
                center_error = abs((a + b) / 2 - along)
                max_error = min(6.1, len(note["text"]) * 0.6 + 0.2) if note["layer"] == "DIM" else 1.3
                if center_error <= max_error:
                    candidates.append((center_error, min(a, b), max(a, b), root, tip))
        if not candidates:
            continue
        candidates.sort()
        best = candidates[0]
        if any(abs(c[0] - best[0]) < 0.03 and c[1:] != best[1:] for c in candidates[1:]):
            continue
        _, a, b, root, tip = best
        spans.append({**note, "axis": axis, "references": [a, b],
                      "edge": root - math.copysign(0.8, tip - root), "edge_error": 0.08})
    return spans


def _bind_dimensions(views: list[Record], spans: list[Record]) -> list[Record]:
    overall = []
    for view in views:
        bbox = view["bbox_paper_mm"]
        matches = []
        for span in spans:
            axis = span["axis"]
            a, b = span["references"]
            if min(abs(span["edge"] - bbox[1 - axis]), abs(span["edge"] - bbox[3 - axis])) > span["edge_error"]:
                continue
            if a < bbox[axis] - 0.035 or b > bbox[axis + 2] + 0.035:
                continue
            matches.append(span)
            if abs(a - bbox[axis]) < 0.035 and abs(b - bbox[axis + 2]) < 0.035:
                # Native DXF measurements are in drawing units, not independent scale evidence.
                if not span.get("measurement_only"):
                    overall.append(span)
        view["dimension_spans"] = matches
    return overall


def _scale(label: str | None, spans: list[Record], aimr: bool, file_type: str,
           insunits: int | None, conflicts: list[str]) -> tuple[float | None, str | None]:
    paper_per_model = None
    if label:
        match = _RATIO.fullmatch(label)
        paper_per_model = float(match[1]) / float(match[2])
    factors = [s["linear"] / (s["references"][1] - s["references"][0]) for s in spans]
    if paper_per_model and factors:
        # AIMR 4.6 rounds the denominator when writing 0.4 paper/model as 1:2.
        if aimr and label == "1:2" and all(abs(f - 2.5) < 0.01 for f in factors):
            paper_per_model = 0.4
        for span, factor in zip(spans, factors):
            if abs(span["linear"] * (1 - factor ** -1 / paper_per_model)) > _CONFLICT:
                conflicts.append(f"比例 {label} 与总尺寸 {span['text']} 不一致")
    if paper_per_model:
        return 1 / paper_per_model, "标题栏比例及总尺寸核对" if factors else "明示比例"
    if factors:
        factor = median(factors)
        for span in spans:
            length = span["references"][1] - span["references"][0]
            if abs(length * factor - span["linear"]) > _CONFLICT:
                conflicts.append(f"总尺寸 {span['text']} 与其它标注的比例不一致")
        return factor, "总尺寸与延长线标定"
    if file_type == "dxf" and insunits not in (None, 0):
        return 1.0, "DXF 原生坐标单位"
    return None, None


def extract_vector_drawing_ir(source: Path | str | bytes, *, filename: str = "", page: int = 1,
                              crop: dict[str, float] | None = None) -> Record:
    """Normalize a DXF or PDF into the versioned, evidence-bearing drawing IR."""
    suffix = Path(filename).suffix.lower() if filename else ""
    if not suffix and isinstance(source, (str, Path)) and (
        isinstance(source, Path) or ("\n" not in source and "\r" not in source and len(source) < 260)
    ):
        suffix = Path(source).suffix.lower()
    if suffix == ".pdf":
        kind = "pdf"
    elif suffix == ".dxf":
        kind = "dxf"
    else:
        data = _read(source, 30 * 1024 * 1024, "矢量工程图")
        kind = "pdf" if data.startswith(b"%PDF-") else "dxf"
        source = data
    title, conflicts = [], []
    if kind == "pdf":
        raw = parse_pdf_vector_drawing(source, page=page, crop=crop)
        texts, title = raw["texts"], raw["title_block_texts"]
        lines, circles = raw["geometry_lines"], raw["geometry_circles"]
        strokes = [e for e in raw["lines"] if _role(e["layer"]) == "annotation" or any(
            _style_matches(e, color, 0.55) for color in ("111827", "1d4ed8", "7e22ce", "0369a1"))]
        hatch_count = raw["hatch_filtered_count"]
        section_boxes = raw["section_boxes"]
        unsupported = []
        if not raw["aimr_export"]:
            unsupported = [c["type"] for c in raw["curves"] if _role(c["layer"]) == "geometry"]
        aimr = raw["aimr_export"]
    else:
        raw = parse_dxf_drawing(source)
        conversion = _UNIT_MM.get(raw["insunits"], 1.0)
        def to_mm(p: Point) -> Point:
            return p[0] * conversion, p[1] * conversion
        if conversion != 1.0:
            for group in ("lines", "circles", "texts"):
                raw[group] = [_transform(e, to_mm) for e in raw[group]]
        texts = raw["texts"]
        lines = [e for e in raw["lines"] if _role(e["layer"]) == "geometry"]
        circles = [e for e in raw["circles"] if _role(e["layer"]) == "geometry"]
        frame_rects = _rectangles([e for e in raw["lines"] if _role(e["layer"]) == "frame"])
        aimr = any("AIMR Workbench v4.6" in t["text"] for t in texts)
        sheet = (0, 0, max((b[2] for b in frame_rects), default=0),
                 max((b[3] for b in frame_rects), default=0))
        title_bounds = (230, 10, 410, 66) if aimr else _title_box(frame_rects, texts, sheet)
        title = [t for t in texts if t["layer"].upper() in {"TITLEBLOCK", "TITLE_BLOCK"} or
                 (title_bounds and t["position"] and _inside(title_bounds, (*t["position"], *t["position"])))]
        strokes = [e for e in raw["lines"] if e["layer"].upper() in {"DIM", "DIMENSION"}]
        hatch_count = sum(_role(e["layer"]) == "hatch" for e in raw["lines"])
        section_boxes = _rectangles([e for e in raw["lines"] if e["layer"].upper() == "SECTION_CUT"])
        polyline_curves = [segment for e in raw["entities"] for segment in e.get("segments", [])
                           if segment["type"] != "LINE"]
        unsupported = [e["type"] for e in raw["entities"] + polyline_curves
                       if _role(e["layer"]) == "geometry" and
                       e["type"] not in {"LINE", "CIRCLE", "LWPOLYLINE", "POLYLINE", "TEXT", "MTEXT", "DIMENSION", "POINT"}]
    insunits = raw.get("insunits")
    all_strings = [t["text"] for t in texts + title]
    mm = insunits == 4 or any(re.search(r"(?<![a-z])mm(?![a-z])|毫米", s, re.I) for s in all_strings)
    inch = insunits == 1 or any(re.search(r"\binch(?:es)?\b|\bunit[s]?\s*[:：]?\s*in\b|"
                                        r"\d\s*in\b|^in$", s, re.I) for s in all_strings)
    if (mm and inch) or (mm and insunits not in (None, 0, 4)):
        conflicts.append("单位标注与 DXF 单位或其它标注冲突")
    unit = "mm" if mm else "inch" if inch else None
    ratios = sorted({f"{float(m[1]):g}:{float(m[2]):g}" for s in all_strings
                     if (m := _RATIO.fullmatch(s)) and float(m[1]) > 0 and float(m[2]) > 0})
    title_ratios = {f"{float(m[1]):g}:{float(m[2]):g}" for t in title
                    if (m := _RATIO.fullmatch(t["text"])) and float(m[1]) > 0 and float(m[2]) > 0}
    ratios = sorted(title_ratios) if title_ratios else ratios
    if len(ratios) > 1:
        conflicts.append("存在多种未能按视图区分的比例")
    ratio = ratios[0] if len(ratios) == 1 else None
    body_text = [t for t in texts if t not in title]
    annotations = _annotations(body_text)
    dimension_spans = _dimension_spans(annotations, strokes)
    views = _make_views(lines, circles, body_text, section_boxes, dimension_spans, aimr)
    spans = _bind_dimensions([v for v in views if v["label"] != "section"], dimension_spans)
    factor, scale_source = _scale(ratio, spans, aimr, kind, insunits, conflicts)
    for index, view in enumerate(views, 1):
        view["id"] = f"view_{index}"
        if factor is not None and view["label"] != "section":
            box = view["bbox_paper_mm"]
            view["width_mm"], view["height_mm"] = (round(n * factor, 6) for n in _size(box))
            view["bbox_world_mm"] = (0.0, 0.0, view["width_mm"], view["height_mm"])
            for hole in view["holes"]:
                hole["center_world_mm"] = tuple(round((p - origin) * factor, 6)
                                                for p, origin in zip(hole["center"], box))
                hole["diameter_mm"] = round(2 * hole["radius"] * factor, 6)
    vector = raw.get("is_vector_drawing", bool(views or lines or raw.get("arcs")))
    return {"version": "aimr.vector_drawing_ir.v1", "file_type": kind,
            "filename": Path(filename).name if filename else (source.name if isinstance(source, Path) else ""),
            "page": page if kind == "pdf" else None, "is_vector_drawing": vector,
            "mode": "vector" if vector else "raster_only", "insunits": insunits,
            "aimr_export": aimr, "unit": unit, "scale": ratio, "scale_factor": factor,
            "scale_source": scale_source, "views": views, "annotations": annotations,
            "title_block_texts": title,
            "title_block": {**_title_metadata(body_text, inline_only=True), **_title_metadata(title)},
            "hatch_filtered_count": hatch_count, "unsupported_geometry": sorted(set(unsupported)),
            "conflicts": list(dict.fromkeys(conflicts))}

def _snap(value: float, evidence: list[float], label: str, conflicts: list[str]) -> float:
    if not evidence:
        return round(value, 6)
    if any(abs(value - candidate) > _CONFLICT for candidate in evidence) or max(evidence) - min(evidence) > _CONFLICT:
        conflicts.append(f"{label}：实测 {value:g} mm，证据 {', '.join(f'{n:g}' for n in evidence)} mm")
    return min(evidence, key=lambda n: abs(n - value))


def _axis_sizes(views: dict[str, Record], factor: float, notes: list[Record],
                conflicts: list[str]) -> dict[str, float]:
    measured: dict[str, list[float]] = defaultdict(list)
    explicit: dict[str, list[float]] = defaultdict(list)
    for label, names in (("top", "XY"), ("front", "XZ"), ("left", "YZ")):
        if label not in views:
            continue
        view = views[label]
        bounds = view["bbox_paper_mm"]
        for axis, name in enumerate(names):
            length = (bounds[axis + 2] - bounds[axis]) * factor
            measured[name].append(length)
            explicit[name].extend(s["linear"] for s in view["dimension_spans"] if s["axis"] == axis
                                  and not s.get("measurement_only")
                                  and abs(s["references"][0] - bounds[axis]) < 0.035
                                  and abs(s["references"][1] - bounds[axis + 2]) < 0.035)
    for note in notes:
        if "overall" in note:
            for name, n in zip("XYZ", note["overall"]):
                explicit[name].append(n)
    sizes = {}
    for name in "XYZ":
        values, dims = measured[name], explicit[name]
        if values:
            representative = values[0]
            for candidate in values[1:]:
                if abs(candidate - representative) > _CONFLICT:
                    conflicts.append(f"跨视图 {name} 向外包络矛盾：{representative:g} / {candidate:g} mm")
            for value in values:
                _snap(value, dims, f"{name} 向总尺寸", conflicts)
        elif dims:
            representative = dims[0]
        else:
            continue
        sizes[name] = _snap(representative, dims, f"{name} 向总尺寸", conflicts)
    return sizes


def _hole_positions(view: Record, factor: float, conflicts: list[str]) -> list[Record]:
    box = view["bbox_paper_mm"]
    holes = [{**c, "position_mm": [round((v - z) * factor, 6) for v, z in zip(c["center"], box)],
              "diameter_mm": round(c["radius"] * 2 * factor, 6)} for c in view["holes"]]
    # Propagate explicit chain lengths from the view origin only along bound
    # extension lines. A dimension over a similarly sized feature is insufficient.
    for axis in (0, 1):
        values = {box[axis]: 0.0}
        spans = [s for s in view["dimension_spans"] if s["axis"] == axis and not s.get("measurement_only")]
        for _ in range(len(spans)):
            count = len(values)
            for span in spans:
                a, b = span["references"]
                anchor = next((v for k, v in values.items() if abs(k - a) <= 0.035), None)
                if anchor is not None:
                    expected = anchor + span["linear"]
                    previous = next((v for k, v in values.items() if abs(k - b) <= 0.035), None)
                    if previous is not None and abs(previous - expected) > _CONFLICT:
                        conflicts.append(f"定位尺寸链矛盾：{span['text']}")
                    elif previous is None:
                        values[b] = expected
            if len(values) == count:
                break
        for hole in holes:
            candidates = [v for k, v in values.items() if abs(hole["center"][axis] - k) <= 0.035]
            hole["position_mm"][axis] = _snap(hole["position_mm"][axis], candidates, "圆孔定位", conflicts)
    return holes


def _machining_notes(ir: Record, face: Record) -> list[Record]:
    notes = [n for n in ir["annotations"] if "diameter" in n and not n.get("measurement_only")]
    if not ir.get("aimr_export"):
        return notes
    # The drawing's manufacturing table contains duplicate hole rows. Reading
    # the actual leader callouts preserves group count and feature semantics.
    if ir["file_type"] == "dxf":
        return [n for n in notes if n["layer"] == "DIM" and not n["text"].startswith("FEAT:")]
    x0, y0, x1, y1 = face["bbox_paper_mm"]
    return [n for n in notes if (p := n["position_paper_mm"]) and
            x0 - 30 <= p[0] <= x1 + 60 and y0 - 13 <= p[1] <= y1 + 25]


def _hole_features(ir: Record, face: Record, factor: float, thickness: float, outer: Record,
                   missing: list[str], conflicts: list[str], provenance: list[Record]):
    circles = _hole_positions(face, factor, conflicts)
    notes = _machining_notes(ir, face)
    features, expected = [], []
    matched = Counter()
    used_rings = set()
    for i, circle in sorted(enumerate(circles), key=lambda item: item[1]["diameter_mm"]):
        if i in used_rings:
            continue
        x, y = circle["position_mm"]
        d = circle["diameter_mm"]
        fits = [(idx, note) for idx, note in enumerate(notes) if abs(note["diameter"] - d) <= _CONFLICT]
        machining = [(idx, n) for idx, n in fits
                     if any(k in n for k in ("through", "depth", "counterbore_text", "countersink"))
                     or "盲" in n["text"]]
        states = {(n.get("through", False), n.get("depth"),
                   tuple(sorted(n.get("counterbore", {}).items())),
                   tuple(sorted(n.get("countersink", {}).items())),
                   bool(n.get("counterbore_text")),
                   bool(re.search(r"底面|反面|\bbottom\b", n["text"], re.I))) for _, n in machining}
        if len(states) > 1:
            conflicts.append(f"Ø{d:g} 孔的深度、孔型或加工面标注冲突")
            continue
        for idx, _ in fits:
            matched[idx] += 1
        if not machining:
            missing.append(f"hole_depth：({x:g}, {y:g}) Ø{d:g} 缺通孔或盲孔深度证据")
            continue
        note = machining[0][1]
        through, depth, cb_items, cs_items, cb_text, bottom = next(iter(states))
        if through and depth is not None:
            conflicts.append(f"Ø{d:g} 同时标为通孔和盲深 {depth:g}")
            continue
        if not through and depth is None:
            missing.append(f"hole_depth：Ø{d:g} 缺盲孔深度")
            continue
        if depth is not None and not 0 < depth < thickness:
            conflicts.append(f"Ø{d:g} 盲孔深度 {depth:g} 超出厚度 {thickness:g}")
            continue
        diameter = _snap(d, [n["diameter"] for _, n in fits], "孔径", conflicts)
        position = [x, y]
        hole = {"id": f"H{len(features) + 1}", "op": "hole", "plane": "front",
                "start_offset": 0 if bottom else thickness, "reverse": bottom,
                "diameter": diameter, "positions": [position], "through": through}
        target = {"axis": "z", "diameter_mm": diameter, "center_2d_mm": position, "count": 1,
                  "through": through, "depth_mm": thickness if through else depth}
        if not through:
            hole["depth"] = depth
            target["entry_side"] = "min" if bottom else "max"
        rim_d = diameter
        form = dict(cb_items or cs_items)
        if cb_text and not form:
            missing.append(f"counterbore：Ø{diameter:g} 缺沉孔直径、深度或角度")
            continue
        if form:
            rim_d = form["diameter"]
            if cb_items:
                recess = form["depth"]
            else:
                angle = form["angle"]
                recess = ((rim_d - diameter) * 0.5 / math.tan(math.radians(angle / 2))
                          if 0 < angle < 180 else math.inf)
            if rim_d <= diameter or not 0 < recess < (thickness if through else depth):
                conflicts.append(f"Ø{diameter:g} 沉孔直径、深度或角度矛盾")
                continue
            rings = [j for j, c in enumerate(circles) if j != i and
                     math.dist(position, c["position_mm"]) <= 0.04 and
                     abs(rim_d - c["diameter_mm"]) <= _CONFLICT]
            if len(rings) != 1:
                conflicts.append(f"Ø{diameter:g} 的沉孔标注与同心外环不对应")
                continue
            used_rings.update(rings)
            if cb_items:
                hole.update(type="counterbore", cb_diameter=rim_d, cb_depth=recess)
                target.update(cb_diameter_mm=rim_d, cb_depth_mm=recess,
                              cb_entry_side="min" if bottom else "max")
                if not through:
                    # STEP observes the inner cylindrical segment below the recess.
                    target.update(depth_mm=depth - recess, total_depth_mm=depth)
            else:
                hole.update(type="countersink", cs_diameter=rim_d, cs_angle=form["angle"])
                target.update(cs_diameter_mm=rim_d, cs_angle_deg=form["angle"])
        r = rim_d / 2
        if outer["type"] == "rect":
            valid = r < min(x, y, outer["w"] - x, outer["h"] - y)
        else:
            valid = math.hypot(x - outer["cx"], y - outer["cy"]) + r < outer["r"]
        if not valid:
            conflicts.append(f"孔 ({x:g}, {y:g}) 与外轮廓相交")
        if any(math.dist(position, h["center_2d_mm"]) <=
               (rim_d + h.get("cb_diameter_mm", h.get("cs_diameter_mm", h["diameter_mm"]))) / 2
               for h in expected):
            conflicts.append(f"孔 ({x:g}, {y:g}) 与另一孔相交")
        features.append(hole)
        expected.append(target)
        provenance.append({"feature": hole["id"], "view": face["id"], "source": circle.get("source", "DXF CIRCLE"),
                           "paper_center": circle["center"], "callout": note["text"]})
    for i, note in enumerate(notes):
        count = note.get("count")
        is_hole = any(k in note for k in ("through", "depth", "counterbore_text", "countersink"))
        if (count is not None and matched[i] != count) or (is_hole and not matched[i]):
            conflicts.append(f"孔标注 {note['text']} 与圈数或直径不一致（匹配 {matched[i]}）")
    return features, expected


def _pocket_features(ir: Record, face: Record, factor: float, thickness: float, outer: Record,
                     expected_holes: list[Record], missing: list[str], conflicts: list[str],
                     provenance: list[Record]):
    features, expected = [], []
    x0, y0, _, _ = face["bbox_paper_mm"]
    notes = [n for n in ir["annotations"] if n.get("pocket") and
             (n.get("through") or "depth" in n) and "diameter" not in n]
    if not face["pockets"]:
        if notes:
            conflicts.append("有槽深或通槽标注，但未找到闭合矩形槽轮廓")
        return features, expected
    signatures = {(bool(n.get("through")), n.get("depth")) for n in notes}
    if len(face["pockets"]) != 1 or len(signatures) != 1:
        missing.append("pocket_depth：矩形槽缺少唯一对应的通槽或深度标注")
        return features, expected
    through, depth = next(iter(signatures))
    if through and depth is not None and abs(depth - thickness) > _CONFLICT:
        conflicts.append("通槽深度与板厚不一致")
    if not through and not 0 < depth < thickness:
        conflicts.append("盲腔深度超出板厚")
        return features, expected
    a, b, c, d = (round((p - origin) * factor, 6)
                  for p, origin in zip(face["pockets"][0], (x0, y0, x0, y0)))
    if outer["type"] != "rect" or not (0 < a < c < outer["w"] and 0 < b < d < outer["h"]):
        conflicts.append("矩形槽与基体外轮廓相交或基体类型不支持")
        return features, expected
    for hole in expected_holes:
        x, y = hole["center_2d_mm"]
        nearest = (min(max(x, a), c), min(max(y, b), d))
        if math.dist((x, y), nearest) <= hole.get("cb_diameter_mm", hole["diameter_mm"]) / 2:
            conflicts.append("矩形槽与孔相交，无法独立验收")
    profile = {"type": "rect", "x": a, "y": b, "w": c - a, "h": d - b}
    bottom = bool(re.search(r"底面|反面|\bbottom\b", notes[0]["text"], re.I))
    features.append({"id": "P1", "op": "cut", "plane": "front",
                     "start_offset": 0 if bottom else thickness, "from_plane": True,
                     "reverse": bottom, "profile": profile, "through": through, "depth": depth})
    expected.append({"axis": "z", "bounds_2d_mm": [a, b, c, d], "through": through,
                     "depth_mm": thickness if through else depth})
    if not through:
        expected[0]["level_mm"] = depth if bottom else thickness - depth
    provenance.append({"feature": "P1", "view": face["id"], "callout": notes[0]["text"],
                       "paper_bounds": face["pockets"][0]})
    return features, expected


def _check_flange(outer: Record, holes: list[Record], ir: Record, conflicts: list[str]) -> None:
    center = outer["cx"], outer["cy"]
    bore, ring = [], []
    for hole in holes:
        (bore if math.dist(center, hole["center_2d_mm"]) < 0.05 else ring).append(hole)
    if len(bore) != 1:
        conflicts.append("圆法兰缺唯一同心中心孔")
    if not ring:
        return
    radii = [math.dist(center, h["center_2d_mm"]) for h in ring]
    angles = sorted(math.atan2(h["center_2d_mm"][1] - center[1], h["center_2d_mm"][0] - center[0]) for h in ring)
    gaps = [b - a for a, b in zip(angles, angles[1:] + [angles[0] + math.tau])]
    radius = median(radii)
    if (len(ring) < 2 or max(radii) - min(radii) > 0.15 or
            any(abs(gap - math.tau / len(ring)) * radius > 0.2 for gap in gaps) or
            max(h["diameter_mm"] for h in ring) - min(h["diameter_mm"] for h in ring) > 0.1):
        conflicts.append("圆法兰圆周孔的同心、等角或同径证据不足")
    _snap(2 * radius, [n["pcd"] for n in ir["annotations"] if "pcd" in n], "分度圆直径", conflicts)


def reconstruct_instruction_from_vector_ir(ir: Record, *, part_name: str = "") -> Record:
    """Emit Schema v2 only when planar profile, feature depths and scale agree."""
    missing: list[str] = []
    conflicts = list(ir.get("conflicts", []))
    provenance: list[Record] = []
    result = {"ok": False, "can_reconstruct_offline": False, "archetype": None,
              "confidence": 0.0, "instruction": None, "geometry_requirements": None,
              "missing_dimensions": missing, "conflicts": conflicts, "reason": "",
              "provenance": provenance}
    if not ir.get("is_vector_drawing"):
        result["reason"] = "页面有效矢量几何不足，无法离线重建"
        return result
    unit, factor = ir.get("unit"), ir.get("scale_factor")
    if unit is None and ir.get("insunits") == 4:
        unit = "mm"
    if unit is None:
        missing.append("unit：缺少明确单位")
    elif unit != "mm":
        conflicts.append(f"单位 {unit} 超出离线重建支持范围（mm）")
    if not factor:
        missing.append("scale：缺明示比例或可绑定总尺寸")
    if ir.get("unsupported_geometry"):
        conflicts.append("存在未闭合或超出重建范围的几何：" + "、".join(ir["unsupported_geometry"]))
    views = {v["label"]: v for v in ir["views"] if v["label"] in {"top", "front", "left"}}
    if any(v["label"] == "detail" and not v["label_source"] for v in ir["views"]):
        conflicts.append("有无法归属的独立矢量轮廓")
    if any(v.get("outline_kind") == "other" for v in views.values()):
        conflicts.append("正交视图存在未支持的外轮廓")
    faces = [v for v in views.values() if v["holes"] or v["pockets"] or v["outer_circle"]]
    if len(faces) != 1 or faces[0]["label"] == "left":
        if len(faces) > 1:
            conflicts.append("多个正交视图存在独立加工轮廓，超出单面加工范围")
        missing.append("profile：缺唯一主加工面外轮廓与内部孔槽")
        face = None
    else:
        face = faces[0]
    notes = ir["annotations"]
    if any("thread" in n or "fillet" in n or "chamfer" in n for n in notes if
           n["layer"].upper() not in {"GDT"} and re.match(
               r"^\s*(?:\d+\s*[×xX]\s*)?(?:M\d|R\d|C\d|\d+(?:\.\d+)?\s*[×xX]\s*45\s*°)", n["text"], re.I)):
        conflicts.append("存在螺纹、圆角或倒角标注，超出 M1 几何类型")
    if face is not None and factor:
        dimensions = _axis_sizes(views, factor, notes, conflicts)
        thickness_axis = "Z" if face["label"] == "top" else "Y"
        dims = [n["thickness"] for n in notes if "thickness" in n]
        thickness = dimensions.get(thickness_axis)
        if thickness is None and dims:
            thickness = dims[0]
        elif thickness is None and face["label_source"] == "单视图":
            # Without a view caption a sole outline is the machining face.
            thickness = next((n["overall"][2] for n in notes if "overall" in n), None)
        if thickness is None:
            missing.append("thickness：缺正交视图或明示板厚")
        elif thickness <= 0:
            conflicts.append("板厚必须大于零")
        else:
            thickness = _snap(thickness, dims, "板厚", conflicts)
            w = dimensions["X"]
            h = dimensions["Y" if face["label"] == "top" else "Z"]
            if face["outer_circle"]:
                dia = _snap(face["outer_circle"]["radius"] * 2 * factor, [w, h], "外圆直径", conflicts)
                outer = {"type": "circle", "cx": dia / 2, "cy": dia / 2, "r": dia / 2}
                w = h = dia
                result["archetype"] = "round_flange_disc"
            else:
                outer = {"type": "rect", "x": 0.0, "y": 0.0, "w": w, "h": h}
                result["archetype"] = ("prismatic_plate_with_pocket" if face["pockets"]
                                       else "prismatic_plate_with_holes")
            if face["interior_lines"]:
                conflicts.append("主加工面存在无法归属的内部线段")
            provenance.append({"feature": "Base", "view": face["id"], "source": ir.get("scale_source"),
                               "paper_bounds": face["bbox_paper_mm"], "dims_mm": [w, h, thickness],
                               "orthogonal_views": [v["id"] for v in views.values() if v is not face],
                               "thickness_callouts": [n["text"] for n in notes if "thickness" in n]})
            hole_ops, holes = _hole_features(ir, face, factor, thickness, outer, missing, conflicts, provenance)
            pocket_ops, pockets = _pocket_features(
                ir, face, factor, thickness, outer, holes, missing, conflicts, provenance)
            if face["outer_circle"]:
                _check_flange(outer, holes, ir, conflicts)
            if not (missing or conflicts):
                instruction = {"version": "2.0", "unit": "mm",
                               "name": part_name or ir.get("title_block", {}).get("part_name") or "矢量图重建件",
                               "features": [{"id": "Base", "op": "extrude", "plane": "front",
                                             "profile": outer, "depth": thickness},
                                            *hole_ops, *pocket_ops]}
                try:
                    schema.validate_instruction(instruction)
                except schema.SchemaError as exc:
                    conflicts.append(str(exc))
                else:
                    requirements = {"expected_bodies": 1, "expected_dims_mm": [w, h, thickness],
                                    "expected_bounds_mm": [0.0, 0.0, 0.0, w, h, thickness],
                                    "expected_total_holes": len(holes),
                                    "expected_holes": holes,
                                    "expected_pockets": [p for p in pockets if not p["through"]]}
                    if any(p["through"] for p in pockets):
                        # The existing STEP acceptance pocket observer requires a floor.
                        requirements["expected_through_slots"] = [p for p in pockets if p["through"]]
                    result.update(ok=True, can_reconstruct_offline=True, confidence=1.0,
                                  instruction=instruction, geometry_requirements=requirements,
                                  reason="轮廓、比例、板厚及加工深度证据闭合")
                    return result
    elif face is not None and len(views) == 1 and not any("thickness" in n for n in notes):
        missing.append("thickness：缺正交视图或明示板厚")
    result["reason"] = "；".join(dict.fromkeys(missing + conflicts)) or "证据不足"
    result["missing_dimensions"] = list(dict.fromkeys(missing))
    result["conflicts"] = list(dict.fromkeys(conflicts))
    return result


def format_vector_ir_for_planner(ir: Record, *, max_chars: int = 3500) -> str:
    """Summarize vector evidence, limiting total Unicode characters."""
    if max_chars <= 0:
        return ""

    def coords(values) -> str:
        return ", ".join(f"{n:.6f}".rstrip("0").rstrip(".") or "0" for n in values)

    ratio = ir.get("scale") or "未确认"
    factor = ir.get("scale_factor")
    scale = f"{ratio}（纸面→模型 ×{factor:g}）" if factor else ratio
    lines = [f"矢量工程图 {str(ir.get('file_type', '')).upper()} · {ir.get('mode', '未知')}",
             f"单位 {ir.get('unit') or '未确认'} · 比例 {scale}"]
    for key, label in (("part_name", "零件"), ("drawing_no", "图号"), ("material", "材料")):
        if value := ir.get("title_block", {}).get(key):
            lines.append(f"{label} {value}")
    for view in ir.get("views", ()):
        box = view["bbox_paper_mm"]
        size = f"模型 {coords((view['width_mm'], view['height_mm']))} mm" if "width_mm" in view else "模型尺寸待定"
        shape = {"circle": "外圆", "rectangle": "外矩形"}.get(view["outline_kind"], "其它轮廓")
        lines.append(f"{view['label']} {shape} · 纸面 [{coords(box)}] mm · {size}")
        for hole in view["holes"]:
            if "center_world_mm" in hole:
                lines.append(f"  圆孔 Ø{coords([hole['diameter_mm']])}，模型中心 ({coords(hole['center_world_mm'])})")
            else:
                lines.append(f"  圆环纸面 Ø{coords([2 * hole['radius']])}，中心 ({coords(hole['center'])})")
        for pocket in view["pockets"]:
            lines.append(f"  矩形槽纸面 [{coords(pocket)}] mm")
    if ir.get("conflicts"):
        lines.extend(f"冲突 {item}" for item in ir["conflicts"])
    callouts = list(dict.fromkeys(n["text"] for n in ir.get("annotations", ()) if n["text"]))
    if callouts:
        lines.append("标注转录")
        lines.extend(f"  {text}" for text in callouts)
    output = "\n".join(lines)
    if len(output) > max_chars:
        return output[:max_chars - 1] + "…"
    return output
