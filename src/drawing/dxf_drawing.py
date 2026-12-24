# -*- coding: utf-8 -*-
"""Zero-Dependency Layered AutoCAD-Editable 2D CAD DXF R12 (AC1009) Drawing Exporter (v4.6.0).

Exports genuine shop-floor 2D engineering drawings (part 3-view + A-A section OR assembly
views + balloon callouts + BOM) to standard ASCII DXF R12 format compatible with AutoCAD,
ZWCAD (中望CAD), GstarCAD (浩辰CAD), SolidWorks, LibreCAD, QCAD, and FreeCAD.

Standard GB CAD Layers:
  - BORDER        (ACI 7, CONTINUOUS) : A3 sheet border, zone ticks & GB/T 10609.1 title block
  - OUTLINE       (ACI 7, CONTINUOUS) : Projected 3D B-rep view contours & section cut profiles
  - CENTER        (ACI 1, CENTER)     : View centerlines & hole center crosshairs
  - SECTION_CUT   (ACI 4, DASHDOT)    : A-A cutting plane line, end bars & projection arrows
  - SECTION_HATCH (ACI 8, CONTINUOUS) : Exact clipped 45-deg GB/T 17453 section hatch segments
  - DIM           (ACI 5, CONTINUOUS) : Dimension extension lines, dimension arrows & callouts
  - GDT           (ACI 3, CONTINUOUS) : 3-2-1 datum tags & ISO 1101 GD&T frames
  - TEXT          (ACI 7, CONTINUOUS) : View captions, title block entries, notes & BOM table
"""

from __future__ import annotations

from hashlib import sha256
import math
from pathlib import Path
from typing import Any


STANDARD_LAYERS: dict[str, tuple[int, str]] = {
    "BORDER": (7, "CONTINUOUS"),
    "OUTLINE": (7, "CONTINUOUS"),
    "CENTER": (1, "CENTER"),
    "SECTION_CUT": (4, "DASHDOT"),
    "SECTION_HATCH": (8, "CONTINUOUS"),
    "DIM": (5, "CONTINUOUS"),
    "GDT": (3, "CONTINUOUS"),
    "TEXT": (7, "CONTINUOUS"),
}


def _clean_text(text: str) -> str:
    """Sanitize DXF TEXT value (single-line, ASCII-safe diameter/plus-minus escapes optional, no control chars)."""
    s = str(text or "").replace("\r", " ").replace("\n", " ").replace("\t", " ").strip()
    return "".join(ch if ord(ch) >= 32 else " " for ch in s)


def _finite_pair(x: float, y: float) -> tuple[float, float] | None:
    fx, fy = float(x), float(y)
    if not (math.isfinite(fx) and math.isfinite(fy)):
        return None
    return (round(fx, 4), round(fy, 4))


class DxfDrawingWriter:
    """Clean, deterministic ASCII DXF R12 (AC1009) 2D engineering drawing builder."""

    def __init__(self, width_mm: float = 420.0, height_mm: float = 297.0) -> None:
        self.width_mm = float(width_mm)
        self.height_mm = float(height_mm)
        self._entities: list[str] = []
        self._layer_counts: dict[str, int] = {k: 0 for k in STANDARD_LAYERS}

    def _bump(self, layer: str) -> str:
        lyr = layer if layer in STANDARD_LAYERS else "OUTLINE"
        self._layer_counts[lyr] = self._layer_counts.get(lyr, 0) + 1
        return lyr

    def add_line(self, x1: float, y1: float, x2: float, y2: float, layer: str = "OUTLINE") -> None:
        p1 = _finite_pair(x1, y1)
        p2 = _finite_pair(x2, y2)
        if p1 is None or p2 is None:
            return
        if abs(p1[0] - p2[0]) < 1e-6 and abs(p1[1] - p2[1]) < 1e-6:
            return
        lyr = self._bump(layer)
        self._entities.append(
            f"0\nLINE\n8\n{lyr}\n"
            f"10\n{p1[0]:.4f}\n20\n{p1[1]:.4f}\n30\n0.0\n"
            f"11\n{p2[0]:.4f}\n21\n{p2[1]:.4f}\n31\n0.0"
        )

    def add_polyline(self, pts: list[tuple[float, float]], layer: str = "OUTLINE", *, closed: bool = False) -> None:
        clean = [p for pt in pts if (p := _finite_pair(pt[0], pt[1])) is not None]
        if len(clean) < 2:
            return
        for a, b in zip(clean, clean[1:]):
            self.add_line(a[0], a[1], b[0], b[1], layer=layer)
        if closed and len(clean) >= 3:
            self.add_line(clean[-1][0], clean[-1][1], clean[0][0], clean[0][1], layer=layer)

    def add_rect(self, x: float, y: float, w: float, h: float, layer: str = "BORDER") -> None:
        self.add_polyline([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], layer=layer, closed=True)

    def add_circle(self, cx: float, cy: float, radius: float, layer: str = "OUTLINE") -> None:
        cp = _finite_pair(cx, cy)
        r = float(radius)
        if cp is None or not math.isfinite(r) or r <= 1e-5:
            return
        lyr = self._bump(layer)
        self._entities.append(
            f"0\nCIRCLE\n8\n{lyr}\n"
            f"10\n{cp[0]:.4f}\n20\n{cp[1]:.4f}\n30\n0.0\n"
            f"40\n{r:.4f}"
        )

    def add_text(
        self,
        x: float,
        y: float,
        text: str,
        *,
        height: float = 2.6,
        layer: str = "TEXT",
        rotation_deg: float = 0.0,
    ) -> None:
        cp = _finite_pair(x, y)
        val = _clean_text(text)
        if cp is None or not val:
            return
        h = max(1.2, min(float(height), 20.0))
        rot = float(rotation_deg) if math.isfinite(float(rotation_deg)) else 0.0
        lyr = self._bump(layer)
        self._entities.append(
            f"0\nTEXT\n8\n{lyr}\n"
            f"10\n{cp[0]:.4f}\n20\n{cp[1]:.4f}\n30\n0.0\n"
            f"40\n{h:.3f}\n1\n{val}\n50\n{rot:.2f}"
        )

    def add_dim_h(self, x1: float, x2: float, y_ref: float, y_dim: float, text: str) -> None:
        sgn = 1.0 if y_dim >= y_ref else -1.0
        self.add_line(x1, y_ref + sgn * 0.8, x1, y_dim + sgn * 1.8, layer="DIM")
        self.add_line(x2, y_ref + sgn * 0.8, x2, y_dim + sgn * 1.8, layer="DIM")
        self.add_line(x1, y_dim, x2, y_dim, layer="DIM")
        # Architectural/ISO arrowhead ticks at ends
        a = min(1.8, max(0.8, abs(x2 - x1) * 0.12))
        lo_x, hi_x = (x1, x2) if x1 <= x2 else (x2, x1)
        self.add_line(lo_x, y_dim, lo_x + a, y_dim + 0.55, layer="DIM")
        self.add_line(lo_x, y_dim, lo_x + a, y_dim - 0.55, layer="DIM")
        self.add_line(hi_x, y_dim, hi_x - a, y_dim + 0.55, layer="DIM")
        self.add_line(hi_x, y_dim, hi_x - a, y_dim - 0.55, layer="DIM")
        self.add_text(0.5 * (x1 + x2) - min(6.0, len(text) * 0.6), y_dim + 1.2, text, height=2.3, layer="DIM")

    def add_dim_v(self, x_ref: float, x_dim: float, y1: float, y2: float, text: str) -> None:
        sgn = 1.0 if x_dim >= x_ref else -1.0
        self.add_line(x_ref + sgn * 0.8, y1, x_dim + sgn * 1.8, y1, layer="DIM")
        self.add_line(x_ref + sgn * 0.8, y2, x_dim + sgn * 1.8, y2, layer="DIM")
        self.add_line(x_dim, y1, x_dim, y2, layer="DIM")
        a = min(1.8, max(0.8, abs(y2 - y1) * 0.12))
        lo_y, hi_y = (y1, y2) if y1 <= y2 else (y2, y1)
        self.add_line(x_dim, lo_y, x_dim + 0.55, lo_y + a, layer="DIM")
        self.add_line(x_dim, lo_y, x_dim - 0.55, lo_y + a, layer="DIM")
        self.add_line(x_dim, hi_y, x_dim + 0.55, hi_y - a, layer="DIM")
        self.add_line(x_dim, hi_y, x_dim - 0.55, hi_y - a, layer="DIM")
        self.add_text(x_dim - 1.5, 0.5 * (y1 + y2) - min(5.0, len(text) * 0.5), text, height=2.3, layer="DIM", rotation_deg=90.0)

    def add_leader(self, x_pt: float, y_pt: float, x_txt: float, y_txt: float, text: str, layer: str = "DIM") -> None:
        self.add_line(x_pt, y_pt, x_txt, y_txt, layer=layer)
        bar_dx = 14.0 if x_txt >= x_pt else -14.0
        self.add_line(x_txt, y_txt, x_txt + bar_dx, y_txt, layer=layer)
        tx = x_txt + 1.0 if bar_dx > 0 else (x_txt + bar_dx + 1.0)
        self.add_text(tx, y_txt + 0.9, text, height=2.2, layer=layer)

    def add_balloon(self, x_pt: float, y_pt: float, cx: float, cy: float, item_no: int, radius: float = 3.6) -> None:
        dx, dy = cx - x_pt, cy - y_pt
        dist = math.hypot(dx, dy)
        if dist > radius + 0.5:
            ux, uy = dx / dist, dy / dist
            self.add_line(x_pt, y_pt, cx - ux * radius, cy - uy * radius, layer="DIM")
        self.add_circle(cx, cy, radius, layer="DIM")
        self.add_text(cx - (1.0 if item_no < 10 else 1.8), cy - 1.1, str(item_no), height=2.4, layer="TEXT")

    def add_a3_border(self) -> None:
        """Emit GB/T 14689 A3 (420x297 mm) outer sheet, inner border, and zone ticks."""
        self.add_rect(0.0, 0.0, self.width_mm, self.height_mm, layer="BORDER")
        self.add_rect(25.0, 10.0, 385.0, 277.0, layer="BORDER")
        for zx in (121.25, 217.5, 313.75):
            self.add_line(zx, 10.0, zx, 13.0, layer="BORDER")
            self.add_line(zx, 284.0, zx, 287.0, layer="BORDER")
        for zy in (102.3, 194.6):
            self.add_line(25.0, zy, 28.0, zy, layer="BORDER")
            self.add_line(407.0, zy, 410.0, zy, layer="BORDER")

    def add_gb_title_block(
        self,
        *,
        designer: str,
        part_name: str,
        drawing_no: str,
        scale_label: str,
        material: str,
        mass_text: str,
        general_tolerance: str,
        revision: str,
        process_label: str,
        date_str: str,
    ) -> None:
        """Emit GB/T 10609.1 title block grid & text inside x=[230, 410], y=[10, 66]."""
        self.add_rect(230.0, 10.0, 180.0, 56.0, layer="BORDER")
        for yy in (24.0, 38.0, 52.0):
            self.add_line(230.0, yy, 410.0, yy, layer="BORDER")
        for xx in (280.0, 345.0):
            self.add_line(xx, 10.0, xx, 66.0, layer="BORDER")
        cells = [
            (233.0, 61.0, "Designer", 1.9), (234.0, 55.0, designer[:20], 2.4),
            (283.0, 61.0, "Part Name", 1.9), (284.0, 55.0, part_name[:28], 2.4),
            (348.0, 61.0, "Drawing No.", 1.9), (349.0, 55.0, drawing_no[:24], 2.5),
            (233.0, 47.0, "Scale", 1.9), (244.0, 41.0, scale_label, 2.6),
            (283.0, 47.0, "Material", 1.9), (284.0, 41.0, material[:28], 2.3),
            (348.0, 47.0, "Mass", 1.9), (349.0, 41.0, mass_text[:20], 2.4),
            (233.0, 33.0, "1st-Angle", 1.9), (242.0, 27.0, "GB/T 14692", 2.1),
            (283.0, 33.0, "Gen. Tol.", 1.9), (284.0, 27.0, general_tolerance[:24], 2.2),
            (348.0, 33.0, "Rev.", 1.9), (349.0, 27.0, f"{revision} (A3)", 2.3),
            (236.0, 15.5, "AIMR Workbench v4.6", 2.3),
            (284.0, 15.5, process_label[:24], 2.2),
            (349.0, 15.5, date_str, 2.3),
        ]
        for tx, ty, txt, ht in cells:
            self.add_text(tx, ty, txt, height=ht, layer="TEXT")

    def to_dxf_string(self) -> str:
        ltype_entries = (
            "0\nLTYPE\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0.0\n"
            "0\nLTYPE\n2\nCENTER\n70\n0\n3\nCenter ____ _ ____\n72\n65\n73\n4\n40\n12.0\n"
            "49\n7.0\n49\n-1.5\n49\n2.0\n49\n-1.5\n"
            "0\nLTYPE\n2\nDASHDOT\n70\n0\n3\nDash dot __ . __\n72\n65\n73\n4\n40\n10.0\n"
            "49\n5.5\n49\n-1.5\n49\n1.5\n49\n-1.5"
        )
        layer_defs = "\n".join(
            f"0\nLAYER\n2\n{name}\n70\n0\n62\n{color}\n6\n{ltype}"
            for name, (color, ltype) in STANDARD_LAYERS.items()
        )
        header = (
            "999\nGenerated by AI Modeling Robot Workbench (AIMR v4.6.1, Zero-COM CAD DXF R12)\n"
            "0\nSECTION\n2\nHEADER\n"
            "9\n$ACADVER\n1\nAC1009\n"
            "9\n$INSUNITS\n70\n4\n"
            "9\n$MEASUREMENT\n70\n1\n"
            f"9\n$EXTMIN\n10\n0.0\n20\n0.0\n30\n0.0\n"
            f"9\n$EXTMAX\n10\n{self.width_mm:.2f}\n20\n{self.height_mm:.2f}\n30\n0.0\n"
            "0\nENDSEC"
        )
        tables = (
            "0\nSECTION\n2\nTABLES\n"
            "0\nTABLE\n2\nLTYPE\n70\n3\n"
            f"{ltype_entries}\n"
            "0\nENDTAB\n"
            f"0\nTABLE\n2\nLAYER\n70\n{len(STANDARD_LAYERS)}\n"
            f"{layer_defs}\n"
            "0\nENDTAB\n"
            "0\nENDSEC"
        )
        entities_body = "\n".join(self._entities)
        entities = f"0\nSECTION\n2\nENTITIES\n{entities_body}\n0\nENDSEC\n0\nEOF\n"
        return f"{header}\n{tables}\n{entities}"

    def save(self, path: str | Path) -> dict[str, Any]:
        out_p = Path(path).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        content = self.to_dxf_string()
        data = content.encode("utf-8")
        out_p.write_bytes(data)
        return {
            "dxf_path": str(out_p),
            "dxf_bytes": len(data),
            "dxf_sha256": sha256(data).hexdigest(),
            "entity_count": len(self._entities),
            "layer_counts": dict(self._layer_counts),
        }


def verify_dxf_drawing(dxf_path: str | Path) -> dict[str, Any]:
    """Deterministically re-open and verify an exported ASCII DXF R12 engineering drawing."""
    p = Path(dxf_path).resolve()
    if not p.is_file():
        return {"ok": False, "error": f"DXF 文件不存在：{p}"}
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    has_header = False
    has_tables = False
    has_entities = False
    has_eof = False
    layers_declared: set[str] = set()
    entity_counts: dict[str, int] = {}
    layer_entity_counts: dict[str, int] = {}
    xs: list[float] = []
    ys: list[float] = []
    non_finite = 0

    section = ""
    cur_ent = ""
    cur_layer = ""
    in_layer_table = False
    i = 0
    while i + 1 < len(lines):
        code = lines[i].strip()
        val = lines[i + 1].strip()
        i += 2
        if code == "0" and val == "EOF":
            has_eof = True
            break
        if code == "0" and val == "SECTION":
            section = "PENDING"
            continue
        if section == "PENDING" and code == "2":
            section = val
            if val == "HEADER":
                has_header = True
            elif val == "TABLES":
                has_tables = True
            elif val == "ENTITIES":
                has_entities = True
            continue
        if code == "0" and val == "ENDSEC":
            if section == "ENTITIES" and cur_ent:
                entity_counts[cur_ent] = entity_counts.get(cur_ent, 0) + 1
                if cur_layer:
                    layer_entity_counts[cur_layer] = layer_entity_counts.get(cur_layer, 0) + 1
                cur_ent = ""
                cur_layer = ""
            section = ""
            in_layer_table = False
            continue
        if section == "TABLES":
            if code == "0" and val == "LAYER":
                in_layer_table = True
                continue
            if in_layer_table and code == "2":
                layers_declared.add(val)
                in_layer_table = False
        elif section == "ENTITIES":
            if code == "0":
                if cur_ent:
                    entity_counts[cur_ent] = entity_counts.get(cur_ent, 0) + 1
                    if cur_layer:
                        layer_entity_counts[cur_layer] = layer_entity_counts.get(cur_layer, 0) + 1
                cur_ent = val
                cur_layer = ""
            elif code == "8":
                cur_layer = val
            elif code in ("10", "11"):
                try:
                    fv = float(val)
                    if math.isfinite(fv):
                        xs.append(fv)
                    else:
                        non_finite += 1
                except ValueError:
                    non_finite += 1
            elif code in ("20", "21"):
                try:
                    fv = float(val)
                    if math.isfinite(fv):
                        ys.append(fv)
                    else:
                        non_finite += 1
                except ValueError:
                    non_finite += 1

    total_entities = sum(entity_counts.values())
    ok = bool(has_header and has_tables and has_entities and has_eof and total_entities > 0 and non_finite == 0)
    bbox = [round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2)] if xs and ys else None
    return {
        "ok": ok,
        "has_header": has_header,
        "has_tables": has_tables,
        "has_entities": has_entities,
        "has_eof": has_eof,
        "declared_layers": sorted(layers_declared),
        "total_entities": total_entities,
        "entity_counts": entity_counts,
        "layer_entity_counts": layer_entity_counts,
        "non_finite_coords": non_finite,
        "bbox_mm": bbox,
    }
