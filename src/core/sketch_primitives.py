# -*- coding: utf-8 -*-
"""Reusable 2D sketch, equation-curve, and reference-datum primitives consolidated from Challenges 01–05.

Key engineering lessons codified here:
- Sketch plane orientation: Top/custom planes may flip 2D Jacobian sign (`det < 0`), causing
  hardcoded `CreateArc(..., 1)` to draw 270-degree inverted reflex arcs. `sketch_orientation_sign`
  always derives the exact SolidWorks arc direction (+1 / -1) from `pt_fn`.
- Parametric offset and angled reference planes: verifies actual SolidWorks `IRefPlane.Transform`
  position/normal after insertion and automatically removes the wrong-flip candidate.
- Equation-driven curves (`CreateEquationSpline2`) for high-precision analytic profiles (e.g., cycloid).
"""

from __future__ import annotations

import math
from typing import Callable, Iterable, Sequence


def compute_orientation_det(pt_fn: Callable[[float, float], Sequence[float]]) -> float:
    """Compute the 2D Jacobian determinant of `pt_fn(u, v) -> (sx, sy, sz)` in sketch space."""
    p00 = pt_fn(0.0, 0.0)
    p10 = pt_fn(1.0, 0.0)
    p01 = pt_fn(0.0, 1.0)
    return (p10[0] - p00[0]) * (p01[1] - p00[1]) - (p10[1] - p00[1]) * (p01[0] - p00[0])


def sketch_orientation_sign(pt_fn: Callable[[float, float], Sequence[float]]) -> int:
    """Return +1 if `pt_fn` preserves CCW orientation in sketch space, else -1."""
    det = compute_orientation_det(pt_fn)
    if abs(det) < 1e-18:
        raise ValueError("Degenerate sketch coordinate mapping (det ≈ 0)")
    return 1 if det > 0 else -1


def validate_rounded_rect_params(half_w: float, half_h: float, r: float) -> None:
    if half_w <= 0 or half_h <= 0:
        raise ValueError(f"Rounded rect half dimensions must be positive: ({half_w}, {half_h})")
    if r <= 0 or r >= min(half_w, half_h):
        raise ValueError(f"Corner radius r={r} must satisfy 0 < r < min({half_w}, {half_h})")


def validate_arc_slot_params(r_pitch: float, width: float, deg_start: float, deg_end: float) -> None:
    if r_pitch <= 0 or width <= 0 or width >= 2.0 * r_pitch:
        raise ValueError(f"Invalid arc slot geometry: r_pitch={r_pitch}, width={width}")
    span = deg_end - deg_start
    if span <= 0 or span >= 360.0:
        raise ValueError(f"Arc slot angular span must be in (0, 360) deg, got {span}")


def draw_circle(sm, pt_fn: Callable[[float, float], Sequence[float]], cx: float, cy: float, r: float):
    if r <= 0:
        raise ValueError(f"Circle radius must be positive: {r}")
    seg = sm.CreateCircle(*pt_fn(cx, cy), *pt_fn(cx + r, cy))
    if seg is None:
        raise RuntimeError(f"CreateCircle failed at ({cx}, {cy}) r={r}")
    return seg


def draw_polygon(sm, pt_fn: Callable[[float, float], Sequence[float]], pts: Sequence[tuple[float, float]]):
    if len(pts) < 3:
        raise ValueError("Polygon requires at least 3 vertices")
    segs = []
    for a, b in zip(pts, list(pts[1:]) + [pts[0]]):
        seg = sm.CreateLine(*pt_fn(a[0], a[1]), *pt_fn(b[0], b[1]))
        if seg is None:
            raise RuntimeError(f"CreateLine failed: {a} -> {b}")
        segs.append(seg)
    return segs


def draw_rect(sm, pt_fn: Callable[[float, float], Sequence[float]], x0: float, y0: float, x1: float, y1: float):
    if x0 == x1 or y0 == y1:
        raise ValueError("Rectangle width and height must be non-zero")
    return draw_polygon(sm, pt_fn, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])


def draw_rounded_rect(
    sm,
    pt_fn: Callable[[float, float], Sequence[float]],
    half_w: float,
    half_h: float,
    r: float,
    cx: float = 0.0,
    cy: float = 0.0,
):
    """Draw an orientation-safe closed rounded rectangle centered at (cx, cy)."""
    validate_rounded_rect_params(half_w, half_h, r)
    ccw = sketch_orientation_sign(pt_fn)
    sides = [
        ((cx + half_w, cy - half_h + r), (cx + half_w, cy + half_h - r)),
        ((cx + half_w - r, cy + half_h), (cx - half_w + r, cy + half_h)),
        ((cx - half_w, cy + half_h - r), (cx - half_w, cy - half_h + r)),
        ((cx - half_w + r, cy - half_h), (cx + half_w - r, cy - half_h)),
    ]
    segs = []
    for a, b in sides:
        seg = sm.CreateLine(*pt_fn(*a), *pt_fn(*b))
        if seg is None:
            raise RuntimeError(f"Rounded rect side failed: {a} -> {b}")
        segs.append(seg)
    corners = [
        (cx + half_w - r, cy + half_h - r, 0.0, 90.0),
        (cx - half_w + r, cy + half_h - r, 90.0, 180.0),
        (cx - half_w + r, cy - half_h + r, 180.0, 270.0),
        (cx + half_w - r, cy - half_h + r, 270.0, 360.0),
    ]
    for ox, oy, a0, a1 in corners:
        s0 = (ox + r * math.cos(math.radians(a0)), oy + r * math.sin(math.radians(a0)))
        s1 = (ox + r * math.cos(math.radians(a1)), oy + r * math.sin(math.radians(a1)))
        seg = sm.CreateArc(*pt_fn(ox, oy), *pt_fn(*s0), *pt_fn(*s1), ccw)
        if seg is None:
            raise RuntimeError(f"Rounded rect corner arc failed at ({ox}, {oy})")
        segs.append(seg)
    return segs


def draw_arc_slot(
    sm,
    pt_fn: Callable[[float, float], Sequence[float]],
    r_pitch: float,
    width: float,
    deg_start: float,
    deg_end: float,
):
    """Draw an orientation-safe closed kidney-shaped circular arc slot centered at origin."""
    validate_arc_slot_params(r_pitch, width, deg_start, deg_end)
    ccw = sketch_orientation_sign(pt_fn)
    r_in = r_pitch - width / 2.0
    r_out = r_pitch + width / 2.0
    a0, a1 = math.radians(deg_start), math.radians(deg_end)
    o = pt_fn(0.0, 0.0)
    p_out0 = pt_fn(r_out * math.cos(a0), r_out * math.sin(a0))
    p_out1 = pt_fn(r_out * math.cos(a1), r_out * math.sin(a1))
    p_in0 = pt_fn(r_in * math.cos(a0), r_in * math.sin(a0))
    p_in1 = pt_fn(r_in * math.cos(a1), r_in * math.sin(a1))
    c0 = pt_fn(r_pitch * math.cos(a0), r_pitch * math.sin(a0))
    c1 = pt_fn(r_pitch * math.cos(a1), r_pitch * math.sin(a1))

    segs = []
    for label, args in (
        ("outer arc", (*o, *p_out0, *p_out1, ccw)),
        ("inner arc", (*o, *p_in0, *p_in1, ccw)),
        ("end cap", (*c1, *p_out1, *p_in1, ccw)),
        ("start cap", (*c0, *p_in0, *p_out0, ccw)),
    ):
        seg = sm.CreateArc(*args)
        if seg is None:
            raise RuntimeError(f"Arc slot {label} failed")
        segs.append(seg)
    return segs


def draw_equation_curve(
    sm,
    x_expr: str,
    y_expr: str,
    t_start: float,
    t_end: float,
    *,
    lock_start: bool = False,
    lock_end: bool = False,
):
    """Create a native SolidWorks 2D parametric equation-driven curve (`CreateEquationSpline2`).

    Note (Challenge 05): SolidWorks evaluates equation expressions in active document units (mm).
    """
    if not x_expr or not y_expr:
        raise ValueError("Equation curve requires non-empty x_expr and y_expr")
    if t_end <= t_start:
        raise ValueError(f"Equation curve requires t_end > t_start, got [{t_start}, {t_end}]")
    seg = sm.CreateEquationSpline2(
        "", x_expr, y_expr, str(t_start), str(t_end),
        False, 0.0, 0.0, 0.0, lock_start, lock_end,
    )
    if seg is None:
        raise RuntimeError(f"CreateEquationSpline2 failed for [{t_start}, {t_end}]")
    return seg


def _plane_xform(model, plane_name: str) -> list[float]:
    from bridge.sw_session import cast
    feat = cast(cast(model, "IPartDoc").FeatureByName(plane_name), "IFeature")
    rp = cast(feat.GetSpecificFeature2(), "IRefPlane")
    return list(cast(rp.Transform, "IMathTransform").ArrayData)


def create_offset_plane(
    model,
    base_plane: str,
    offset_mm: float,
    name: str,
    *,
    axis_idx: int = 2,
    target_mm: float | None = None,
    tol_mm: float = 1e-3,
) -> str:
    """Insert a verified offset reference plane along `axis_idx`, auto-selecting the right flip."""
    from bridge.sw_session import cast
    from core import api_functions as api

    if target_mm is None:
        target_mm = offset_mm
    ext = cast(model.Extension, "IModelDocExtension")
    fm = cast(model.FeatureManager, "IFeatureManager")
    for constraint in (8, 8 + 256):
        api.clear_selection(model)
        if not ext.SelectByID2(base_plane, "PLANE", 0.0, 0.0, 0.0, False, 0, None, 0):
            raise RuntimeError(f"Base plane selection failed: {base_plane}")
        prev = api.last_plane_name(model)
        pl = fm.InsertRefPlane(constraint, abs(offset_mm) / 1000.0, 0, 0.0, 0, 0.0)
        cur = api.last_plane_name(model)
        if pl is None or cur == prev:
            continue
        actual = _plane_xform(model, cur)[9 + axis_idx] * 1000.0
        if abs(actual - target_mm) < tol_mm:
            feat = cast(cast(model, "IPartDoc").FeatureByName(cur), "IFeature")
            if not api.set_feature_name(feat, name):
                raise RuntimeError(f"Plane rename failed: {name}")
            return name
        api.clear_selection(model)
        ext.SelectByID2(cur, "PLANE", 0.0, 0.0, 0.0, False, 0, None, 0)
        ext.DeleteSelection2(0)
    raise RuntimeError(f"Offset plane {name} did not reach target {target_mm} mm on axis {axis_idx}")


def create_axis_from_planes(model, plane_a: str, plane_b: str, name: str) -> str:
    """Create a named reference axis at the intersection of two planes."""
    from bridge.sw_session import cast
    from core import api_functions as api

    ext = cast(model.Extension, "IModelDocExtension")
    api.clear_selection(model)
    if not ext.SelectByID2(plane_a, "PLANE", 0.0, 0.0, 0.0, False, 0, None, 0):
        raise RuntimeError(f"Plane selection failed: {plane_a}")
    if not ext.SelectByID2(plane_b, "PLANE", 0.0, 0.0, 0.0, True, 0, None, 0):
        raise RuntimeError(f"Plane selection failed: {plane_b}")
    if not model.InsertAxis2(True):
        raise RuntimeError(f"InsertAxis2 failed for {name}")
    cur = api.last_axis_name(model)
    feat = cast(cast(model, "IPartDoc").FeatureByName(cur), "IFeature")
    if not api.set_feature_name(feat, name):
        raise RuntimeError(f"Axis rename failed: {name}")
    return name


def create_angled_plane(
    model,
    base_plane: str,
    axis_name: str,
    angle_deg: float,
    expected_normal: Sequence[float],
    name: str,
    *,
    normal_tol: float = 1e-4,
) -> tuple[str, list[float]]:
    """Insert a verified parametric angled reference plane (e.g., swashplate plane) around `axis_name`."""
    from bridge.sw_session import cast
    from core import api_functions as api

    n_exp = list(expected_normal)
    norm = math.hypot(*n_exp)
    if norm < 1e-12:
        raise ValueError("expected_normal must be non-zero")
    n_exp = [v / norm for v in n_exp]

    ext = cast(model.Extension, "IModelDocExtension")
    fm = cast(model.FeatureManager, "IFeatureManager")
    rad = math.radians(angle_deg)
    for c1 in (16, 16 + 256):
        api.clear_selection(model)
        if not ext.SelectByID2(base_plane, "PLANE", 0.0, 0.0, 0.0, False, 0, None, 0):
            raise RuntimeError(f"Plane selection failed: {base_plane}")
        if not ext.SelectByID2(axis_name, "AXIS", 0.0, 0.0, 0.0, True, 1, None, 0):
            raise RuntimeError(f"Axis selection failed: {axis_name}")
        prev = api.last_plane_name(model)
        pl = fm.InsertRefPlane(c1, rad, 4, 0.0, 0, 0.0)
        cur = api.last_plane_name(model)
        if pl is None or cur == prev:
            continue
        actual_n = _plane_xform(model, cur)[6:9]
        dot_val = sum(a * b for a, b in zip(actual_n, n_exp))
        if abs(abs(dot_val) - 1.0) < normal_tol:
            feat = cast(cast(model, "IPartDoc").FeatureByName(cur), "IFeature")
            if not api.set_feature_name(feat, name):
                raise RuntimeError(f"Angled plane rename failed: {name}")
            return name, actual_n
        api.clear_selection(model)
        ext.SelectByID2(cur, "PLANE", 0.0, 0.0, 0.0, False, 0, None, 0)
        ext.DeleteSelection2(0)
    raise RuntimeError(f"Angled plane {name} failed at {angle_deg} deg")
