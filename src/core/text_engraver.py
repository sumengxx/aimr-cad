# -*- coding: utf-8 -*-
"""Zero-Dependency 3D Vector CAD Text Engraver & Embosser for OpenCASCADE (v1.8.0).

Builds true B-rep 3D engraved (recessed cut) or embossed (raised boss) industrial
block lettering on any planar face or datum plane using built-in CNC/ISO 3098
single-stroke vector glyph tables — 100% deterministic across Windows, Linux,
and macOS with zero external `.ttf` font dependencies.

Uses 2D planar Boolean union per character BEFORE 3D extrusion so overlapping
stroke joints fuse into crisp, zero-sliver single-face letters with minimal
B-rep entity count and sub-second OpenCASCADE Boolean speed.
"""

from __future__ import annotations

import math
from typing import Any, Callable

# Crisp CNC/ISO 3098 block stroke glyphs in [0.0, 0.62] x [0.0, 1.0].
# Designed with minimal clean segments for razor-sharp, fast OpenCASCADE B-rep!
_GLYPH_STROKES: dict[str, list[list[tuple[float, float]]]] = {
    " ": [],
    "0": [
        [(0.10, 0.0), (0.52, 0.0), (0.62, 0.14), (0.62, 0.86), (0.52, 1.0), (0.10, 1.0), (0.0, 0.86), (0.0, 0.14), (0.10, 0.0)],
        [(0.12, 0.18), (0.50, 0.82)],
    ],
    "1": [
        [(0.14, 0.80), (0.34, 1.0), (0.34, 0.0)],
        [(0.12, 0.0), (0.54, 0.0)],
    ],
    "2": [
        [(0.02, 0.82), (0.16, 1.0), (0.48, 1.0), (0.62, 0.82), (0.62, 0.62), (0.0, 0.0), (0.62, 0.0)],
    ],
    "3": [
        [(0.04, 1.0), (0.54, 1.0), (0.62, 0.86), (0.62, 0.60), (0.48, 0.50), (0.22, 0.50)],
        [(0.48, 0.50), (0.62, 0.38), (0.62, 0.14), (0.52, 0.0), (0.04, 0.0)],
    ],
    "4": [
        [(0.48, 0.0), (0.48, 1.0), (0.0, 0.34), (0.62, 0.34)],
    ],
    "5": [
        [(0.60, 1.0), (0.04, 1.0), (0.04, 0.54), (0.50, 0.54), (0.62, 0.40), (0.62, 0.14), (0.50, 0.0), (0.04, 0.0)],
    ],
    "6": [
        [(0.58, 1.0), (0.14, 1.0), (0.0, 0.84), (0.0, 0.14), (0.12, 0.0), (0.50, 0.0), (0.62, 0.14), (0.62, 0.40), (0.50, 0.52), (0.0, 0.52)],
    ],
    "7": [
        [(0.0, 1.0), (0.62, 1.0), (0.22, 0.0)],
    ],
    "8": [
        [(0.12, 0.0), (0.50, 0.0), (0.62, 0.14), (0.62, 0.86), (0.50, 1.0), (0.12, 1.0), (0.0, 0.86), (0.0, 0.14), (0.12, 0.0)],
        [(0.02, 0.52), (0.60, 0.52)],
    ],
    "9": [
        [(0.04, 0.0), (0.48, 0.0), (0.62, 0.16), (0.62, 0.86), (0.50, 1.0), (0.12, 1.0), (0.0, 0.86), (0.0, 0.60), (0.12, 0.48), (0.62, 0.48)],
    ],
    "A": [
        [(0.0, 0.0), (0.31, 1.0), (0.62, 0.0)],
        [(0.12, 0.34), (0.50, 0.34)],
    ],
    "B": [
        [(0.0, 0.0), (0.0, 1.0), (0.46, 1.0), (0.58, 0.86), (0.58, 0.64), (0.46, 0.52), (0.0, 0.52)],
        [(0.46, 0.52), (0.62, 0.38), (0.62, 0.14), (0.48, 0.0), (0.0, 0.0)],
    ],
    "C": [
        [(0.62, 0.86), (0.50, 1.0), (0.14, 1.0), (0.0, 0.84), (0.0, 0.16), (0.14, 0.0), (0.50, 0.0), (0.62, 0.14)],
    ],
    "D": [
        [(0.0, 0.0), (0.0, 1.0), (0.44, 1.0), (0.62, 0.80), (0.62, 0.20), (0.44, 0.0), (0.0, 0.0)],
    ],
    "E": [
        [(0.60, 1.0), (0.0, 1.0), (0.0, 0.0), (0.60, 0.0)],
        [(0.0, 0.52), (0.46, 0.52)],
    ],
    "F": [
        [(0.60, 1.0), (0.0, 1.0), (0.0, 0.0)],
        [(0.0, 0.52), (0.46, 0.52)],
    ],
    "G": [
        [(0.62, 0.86), (0.48, 1.0), (0.14, 1.0), (0.0, 0.84), (0.0, 0.16), (0.14, 0.0), (0.50, 0.0), (0.62, 0.14), (0.62, 0.46), (0.34, 0.46)],
    ],
    "H": [
        [(0.0, 0.0), (0.0, 1.0)],
        [(0.62, 0.0), (0.62, 1.0)],
        [(0.0, 0.52), (0.62, 0.52)],
    ],
    "I": [
        [(0.14, 1.0), (0.48, 1.0)],
        [(0.31, 1.0), (0.31, 0.0)],
        [(0.14, 0.0), (0.48, 0.0)],
    ],
    "J": [
        [(0.16, 1.0), (0.60, 1.0)],
        [(0.46, 1.0), (0.46, 0.16), (0.34, 0.0), (0.12, 0.0), (0.0, 0.16)],
    ],
    "K": [
        [(0.0, 0.0), (0.0, 1.0)],
        [(0.60, 1.0), (0.0, 0.46)],
        [(0.18, 0.62), (0.62, 0.0)],
    ],
    "L": [
        [(0.0, 1.0), (0.0, 0.0), (0.60, 0.0)],
    ],
    "M": [
        [(0.0, 0.0), (0.0, 1.0), (0.31, 0.40), (0.62, 1.0), (0.62, 0.0)],
    ],
    "N": [
        [(0.0, 0.0), (0.0, 1.0), (0.62, 0.0), (0.62, 1.0)],
    ],
    "O": [
        [(0.12, 0.0), (0.50, 0.0), (0.62, 0.16), (0.62, 0.84), (0.50, 1.0), (0.12, 1.0), (0.0, 0.84), (0.0, 0.16), (0.12, 0.0)],
    ],
    "P": [
        [(0.0, 0.0), (0.0, 1.0), (0.48, 1.0), (0.62, 0.84), (0.62, 0.62), (0.48, 0.48), (0.0, 0.48)],
    ],
    "Q": [
        [(0.12, 0.0), (0.50, 0.0), (0.62, 0.16), (0.62, 0.84), (0.50, 1.0), (0.12, 1.0), (0.0, 0.84), (0.0, 0.16), (0.12, 0.0)],
        [(0.38, 0.24), (0.64, -0.04)],
    ],
    "R": [
        [(0.0, 0.0), (0.0, 1.0), (0.48, 1.0), (0.62, 0.84), (0.62, 0.62), (0.48, 0.48), (0.0, 0.48)],
        [(0.36, 0.48), (0.62, 0.0)],
    ],
    "S": [
        [(0.60, 0.88), (0.48, 1.0), (0.12, 1.0), (0.0, 0.86), (0.0, 0.62), (0.12, 0.52), (0.50, 0.48), (0.62, 0.36), (0.62, 0.14), (0.50, 0.0), (0.12, 0.0), (0.0, 0.12)],
    ],
    "T": [
        [(0.0, 1.0), (0.62, 1.0)],
        [(0.31, 1.0), (0.31, 0.0)],
    ],
    "U": [
        [(0.0, 1.0), (0.0, 0.16), (0.14, 0.0), (0.48, 0.0), (0.62, 0.16), (0.62, 1.0)],
    ],
    "V": [
        [(0.0, 1.0), (0.31, 0.0), (0.62, 1.0)],
    ],
    "W": [
        [(0.0, 1.0), (0.14, 0.0), (0.31, 0.56), (0.48, 0.0), (0.62, 1.0)],
    ],
    "X": [
        [(0.0, 1.0), (0.62, 0.0)],
        [(0.0, 0.0), (0.62, 1.0)],
    ],
    "Y": [
        [(0.0, 1.0), (0.31, 0.48), (0.62, 1.0)],
        [(0.31, 0.48), (0.31, 0.0)],
    ],
    "Z": [
        [(0.0, 1.0), (0.62, 1.0), (0.0, 0.0), (0.62, 0.0)],
    ],
    "-": [
        [(0.10, 0.50), (0.52, 0.50)],
    ],
    "_": [
        [(0.02, 0.04), (0.60, 0.04)],
    ],
    ".": [
        [(0.26, 0.06), (0.36, 0.06)],
    ],
    "/": [
        [(0.06, 0.0), (0.56, 1.0)],
    ],
    ":": [
        [(0.26, 0.24), (0.36, 0.24)],
        [(0.26, 0.72), (0.36, 0.72)],
    ],
    "+": [
        [(0.08, 0.50), (0.54, 0.50)],
        [(0.31, 0.26), (0.31, 0.74)],
    ],
    "=": [
        [(0.08, 0.36), (0.54, 0.36)],
        [(0.08, 0.64), (0.54, 0.64)],
    ],
    "(": [
        [(0.46, 1.0), (0.26, 0.74), (0.26, 0.26), (0.46, 0.0)],
    ],
    ")": [
        [(0.16, 1.0), (0.36, 0.74), (0.36, 0.26), (0.16, 0.0)],
    ],
    "#": [
        [(0.16, 0.04), (0.24, 0.96)],
        [(0.40, 0.04), (0.48, 0.96)],
        [(0.04, 0.34), (0.58, 0.34)],
        [(0.06, 0.66), (0.60, 0.66)],
    ],
    "Ø": [
        [(0.12, 0.12), (0.50, 0.12), (0.62, 0.26), (0.62, 0.74), (0.50, 0.88), (0.12, 0.88), (0.0, 0.74), (0.0, 0.26), (0.12, 0.12)],
        [(0.04, 0.0), (0.58, 1.0)],
    ],
    "Φ": [
        [(0.12, 0.12), (0.50, 0.12), (0.62, 0.26), (0.62, 0.74), (0.50, 0.88), (0.12, 0.88), (0.0, 0.74), (0.0, 0.26), (0.12, 0.12)],
        [(0.04, 0.0), (0.58, 1.0)],
    ],
    "×": [
        [(0.08, 0.22), (0.54, 0.78)],
        [(0.08, 0.78), (0.54, 0.22)],
    ],
    "→": [
        [(0.0, 0.50), (0.62, 0.50)],
        [(0.40, 0.74), (0.62, 0.50), (0.40, 0.26)],
    ],
    "↑": [
        [(0.31, 0.0), (0.31, 1.0)],
        [(0.10, 0.72), (0.31, 1.0), (0.52, 0.72)],
    ],
}

SUPPORTED_GLYPHS = sorted(_GLYPH_STROKES.keys())


def layout_text_strokes(
    text: str,
    *,
    font_height_mm: float = 8.0,
    cx: float = 0.0,
    cy: float = 0.0,
    align: str = "center",
    angle_deg: float = 0.0,
    char_spacing_ratio: float = 0.26,
) -> dict[str, Any]:
    """Convert string into per-character positioned 2D stroke polylines in local sketch (u, v) mm."""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("文字内容 text 不能为空")
    h = float(font_height_mm)
    if h <= 0.5:
        raise ValueError(f"字高 font_height 必须 > 0.5 mm，收到 {h}")

    char_w = 0.62 * h
    step_x = (0.62 + float(char_spacing_ratio)) * h
    n_chars = len(raw)
    total_w = char_w + max(0, n_chars - 1) * step_x

    al = str(align or "center").strip().lower()
    if al == "left":
        x_offset = 0.0
    elif al == "right":
        x_offset = -total_w
    else:
        x_offset = -0.5 * total_w
    y_offset = -0.5 * h

    rad = math.radians(float(angle_deg or 0.0))
    ca, sa = math.cos(rad), math.sin(rad)

    def _xform(lx: float, ly: float) -> tuple[float, float]:
        rx = lx * ca - ly * sa
        ry = lx * sa + ly * ca
        return (float(cx) + rx, float(cy) + ry)

    char_groups: list[list[list[tuple[float, float]]]] = []
    skipped_chars: list[str] = []
    for i, ch in enumerate(raw):
        key = ch.upper() if ch.isascii() else ch
        strokes = _GLYPH_STROKES.get(key)
        if strokes is None:
            skipped_chars.append(ch)
            continue
        base_x = x_offset + i * step_x
        if strokes:
            char_groups.append([[_xform(base_x + px * h, y_offset + py * h) for px, py in pl] for pl in strokes])

    return {
        "text": raw,
        "char_count": n_chars,
        "total_width_mm": round(total_w, 3),
        "font_height_mm": h,
        "char_groups": char_groups,
        "skipped_chars": skipped_chars,
    }


def _rect_stroke_2d(
    p0: tuple[float, float],
    p1: tuple[float, float],
    half_w: float,
) -> list[tuple[float, float]]:
    """Build a crisp 4-vertex rectangular stroke bar with square end-caps (half_w extension for clean miter overlaps)."""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    L = math.hypot(dx, dy)
    r = float(half_w)
    if L <= 1e-6:
        return [(p0[0] - r, p0[1] - r), (p0[0] + r, p0[1] - r), (p0[0] + r, p0[1] + r), (p0[0] - r, p0[1] + r)]
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux
    ext = r * 0.75
    return [
        (p0[0] - ux * ext - nx * r, p0[1] - uy * ext - ny * r),
        (p1[0] + ux * ext - nx * r, p1[1] + uy * ext - ny * r),
        (p1[0] + ux * ext + nx * r, p1[1] + uy * ext + ny * r),
        (p0[0] - ux * ext + nx * r, p0[1] - uy * ext + ny * r),
    ]


def build_text_solids_occ(
    occ: Any,
    *,
    text: str,
    mapper: Callable[[float, float, float], tuple[float, float, float]],
    normal: tuple[float, float, float],
    font_height_mm: float = 8.0,
    depth_mm: float = 0.6,
    mode: str = "engrave",
    stroke_width_mm: float | None = None,
    cx: float = 0.0,
    cy: float = 0.0,
    align: str = "center",
    angle_deg: float = 0.0,
) -> tuple[list[tuple[int, int]], dict[str, Any]]:
    """Generate clean, 2D-unioned 3D OpenCASCADE solids for engraved or embossed vector text."""
    layout = layout_text_strokes(
        text,
        font_height_mm=font_height_mm,
        cx=cx,
        cy=cy,
        align=align,
        angle_deg=angle_deg,
    )
    sw = float(stroke_width_mm) if stroke_width_mm is not None else max(0.35, 0.14 * float(font_height_mm))
    half_w = 0.5 * sw
    d_mm = float(depth_mm)
    m_key = str(mode or "engrave").strip().lower()
    is_cut = m_key in ("engrave", "cut")

    # Small lead-in / embed margin prevents coplanar Boolean grazing artifacts in OCC!
    lead = min(0.25, max(0.08, 0.25 * d_mm))
    nx, ny, nz = (float(normal[0]), float(normal[1]), float(normal[2]))
    if is_cut:
        w_start = lead
        ext_dx, ext_dy, ext_dz = -nx * (d_mm + lead), -ny * (d_mm + lead), -nz * (d_mm + lead)
    else:
        w_start = -lead
        ext_dx, ext_dy, ext_dz = nx * (d_mm + lead), ny * (d_mm + lead), nz * (d_mm + lead)

    vols: list[tuple[int, int]] = []
    seg_count = 0
    for grp in layout["char_groups"]:
        char_surfs: list[tuple[int, int]] = []
        for pl in grp:
            pairs = [(pl[0], pl[0])] if len(pl) == 1 else list(zip(pl[:-1], pl[1:]))
            for p0, p1 in pairs:
                poly = _rect_stroke_2d(p0, p1, half_w)
                pt_tags = [occ.addPoint(*mapper(u, v, w_start)) for u, v in poly]
                ln_tags = [occ.addLine(pt_tags[k], pt_tags[(k + 1) % 4]) for k in range(4)]
                cl = occ.addCurveLoop(ln_tags)
                sf = occ.addPlaneSurface([cl])
                char_surfs.append((2, sf))
                seg_count += 1
        if not char_surfs:
            continue
        # Key speedup: fuse all overlapping 2D strokes of this single letter into ONE clean planar face BEFORE extruding!
        if len(char_surfs) > 1:
            try:
                fused_2d, _ = occ.fuse([char_surfs[0]], char_surfs[1:], removeObject=True, removeTool=True)
                surfs_to_ext = [(d, t) for d, t in fused_2d if d == 2] or char_surfs
            except Exception:
                surfs_to_ext = char_surfs
        else:
            surfs_to_ext = char_surfs

        out = occ.extrude(surfs_to_ext, ext_dx, ext_dy, ext_dz)
        vols.extend((d, t) for d, t in out if d == 3)

    meta = {
        **{k: v for k, v in layout.items() if k != "char_groups"},
        "mode": "engrave" if is_cut else "emboss",
        "depth_mm": d_mm,
        "stroke_width_mm": round(sw, 3),
        "segment_count": seg_count,
        "solid_count": len(vols),
    }
    return vols, meta
