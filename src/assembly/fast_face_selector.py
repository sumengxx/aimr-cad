# -*- coding: utf-8 -*-
"""Fast geometry-based face selection and row-vector transform utilities (Challenges 02–05).

Lessons codified here:
- Bounding-box body culling before iterating faces eliminates multi-minute COM scans on
  100-body imported motors (e.g., hightorque6056 / HTDW-4530-02-CNE in Challenge 02).
- Supports plane, cylinder, AND sphere matching (spherical ball joints from Challenge 03).
- Pure-Python SolidWorks row-vector 16-float transform algebra (compose, invert, Rodrigues)
  for zero-duplication, offline-testable kinematics.
"""

from __future__ import annotations

import math
from typing import Sequence

IDENTITY_TRANSFORM: list[float] = [
    1.0, 0.0, 0.0,
    0.0, 1.0, 0.0,
    0.0, 0.0, 1.0,
    0.0, 0.0, 0.0,
    1.0, 0.0, 0.0, 0.0,
]


def dot3(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross3(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def unit3(v: Sequence[float]) -> list[float]:
    n = math.hypot(v[0], v[1], v[2])
    if n < 1e-12:
        raise ValueError(f"Zero-length 3D vector: {v}")
    return [v[0] / n, v[1] / n, v[2] / n]


def transform_point(point: Sequence[float], pose: Sequence[float], translate: bool = True) -> list[float]:
    """Apply SolidWorks row-vector 16-float transform: p' = p * R + t."""
    return [
        point[0] * pose[0 + j] + point[1] * pose[3 + j] + point[2] * pose[6 + j]
        + (pose[9 + j] if translate else 0.0)
        for j in range(3)
    ]


def compose_transform(local: Sequence[float], parent: Sequence[float]) -> list[float]:
    """Compose two row-vector transforms: applies `local` first, then `parent`."""
    rot = [
        val
        for i in range(3)
        for val in transform_point(local[i * 3 : i * 3 + 3], parent, translate=False)
    ]
    shift = transform_point(local[9:12], parent, translate=True)
    return rot + shift + [1.0, 0.0, 0.0, 0.0]


def invert_transform(pose: Sequence[float]) -> list[float]:
    """Invert a rigid orthonormal row-vector 16-float transform."""
    rot_t = [pose[3 * j + i] for i in range(3) for j in range(3)]
    shift = transform_point([-pose[9], -pose[10], -pose[11]], rot_t, translate=False)
    return rot_t + shift + [1.0, 0.0, 0.0, 0.0]


def rodrigues_transform(origin_m: Sequence[float], axis: Sequence[float], angle_deg: float) -> list[float]:
    """Build SolidWorks row-vector 16-float rotation about `axis` passing through `origin_m`."""
    u = unit3(axis)
    rad = math.radians(angle_deg)
    c, s = math.cos(rad), math.sin(rad)

    def rot_v(v: Sequence[float]) -> list[float]:
        uv = dot3(u, v)
        axv = cross3(u, v)
        return [v[i] * c + axv[i] * s + u[i] * uv * (1.0 - c) for i in range(3)]

    r0 = rot_v((1.0, 0.0, 0.0))
    r1 = rot_v((0.0, 1.0, 0.0))
    r2 = rot_v((0.0, 0.0, 1.0))
    rot_o = rot_v(origin_m)
    t = [origin_m[i] - rot_o[i] for i in range(3)]
    return r0 + r1 + r2 + t + [1.0, 0.0, 0.0, 0.0]


def point_near_bbox_mm(point_mm: Sequence[float], bbox_mm: Sequence[float], pad_mm: float = 2.0) -> bool:
    """Return True if `point_mm` lies within `bbox_mm = [xmin, ymin, zmin, xmax, ymax, zmax]` expanded by `pad_mm`."""
    return all(bbox_mm[i] - pad_mm <= point_mm[i] <= bbox_mm[i + 3] + pad_mm for i in range(3))


def match_cylinder_spec(
    world_orig_mm: Sequence[float],
    world_axis: Sequence[float],
    radius_mm: float,
    *,
    origin_mm: Sequence[float] | None = None,
    axis: Sequence[float] | None = None,
    expected_radius_mm: float | None = None,
    tol_mm: float = 0.02,
    angle_tol: float = 1e-4,
) -> bool:
    wa = unit3(world_axis)
    if axis is not None:
        u = unit3(axis)
        if abs(abs(dot3(wa, u)) - 1.0) > angle_tol:
            return False
    if expected_radius_mm is not None and abs(radius_mm - expected_radius_mm) > tol_mm:
        return False
    if origin_mm is not None:
        d = [world_orig_mm[i] - origin_mm[i] for i in range(3)]
        axial = dot3(d, wa)
        radial = math.hypot(*(d[i] - axial * wa[i] for i in range(3)))
        if radial > tol_mm:
            return False
    return True


def match_plane_spec(
    world_orig_mm: Sequence[float],
    world_normal: Sequence[float],
    *,
    origin_mm: Sequence[float] | None = None,
    axis: Sequence[float] | None = None,
    tol_mm: float = 0.02,
    angle_tol: float = 1e-4,
) -> bool:
    wn = unit3(world_normal)
    ref_n = wn
    if axis is not None:
        ref_n = unit3(axis)
        if abs(abs(dot3(wn, ref_n)) - 1.0) > angle_tol:
            return False
    if origin_mm is not None:
        d = [world_orig_mm[i] - origin_mm[i] for i in range(3)]
        if abs(dot3(d, ref_n)) > tol_mm:
            return False
    return True


def match_sphere_spec(
    world_center_mm: Sequence[float],
    radius_mm: float,
    *,
    origin_mm: Sequence[float] | None = None,
    expected_radius_mm: float | None = None,
    tol_mm: float = 0.02,
) -> bool:
    if expected_radius_mm is not None and abs(radius_mm - expected_radius_mm) > tol_mm:
        return False
    if origin_mm is not None:
        if math.dist(world_center_mm, origin_mm) > tol_mm:
            return False
    return True


def _body_world_bbox_mm(body, tf: Sequence[float]) -> list[float] | None:
    try:
        raw = list(body.GetBodyBox())
        if len(raw) != 6:
            return None
        corners = [
            transform_point((raw[ix], raw[iy], raw[iz]), tf, translate=True)
            for ix in (0, 3) for iy in (1, 4) for iz in (2, 5)
        ]
        xs = [c[0] * 1000.0 for c in corners]
        ys = [c[1] * 1000.0 for c in corners]
        zs = [c[2] * 1000.0 for c in corners]
        return [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]
    except Exception:
        return None


def select_face_fast(
    component,
    kind: str,
    *,
    origin_mm: Sequence[float] | None = None,
    axis: Sequence[float] | None = None,
    radius_mm: float | None = None,
    body_name: str | None = None,
    tol_mm: float = 0.02,
    early_exit: bool = True,
    bbox_pad_mm: float = 2.0,
):
    """Fast assembly-context face selector supporting plane, cylinder, and sphere with bbox culling.

    When `early_exit=True`, returns immediately upon the first verified geometric hit (critical
    for 100-body imported motors). Set `early_exit=False` to pick the largest-area matching face.
    """
    from bridge.sw_session import cast

    if kind not in ("plane", "cylinder", "sphere"):
        raise ValueError(f"Unsupported face kind: {kind!r}")
    tf = list(cast(component.Transform2, "IMathTransform").ArrayData)
    ref = cast(component.GetModelDoc2(), "IModelDoc2")
    choices = []
    for raw_b in cast(ref, "IPartDoc").GetBodies2(0, False) or ():
        body = cast(raw_b, "IBody2")
        if body_name and body.Name != body_name:
            continue
        # Fast body-level bounding-box culling for point-localized queries (sphere / localized cylinder)
        if origin_mm is not None and kind == "sphere":
            wb = _body_world_bbox_mm(body, tf)
            if wb is not None and not point_near_bbox_mm(origin_mm, wb, pad_mm=bbox_pad_mm + (radius_mm or 0.0)):
                continue
        for raw_f in body.GetFaces() or ():
            face = cast(raw_f, "IFace2")
            surf = cast(face.GetSurface(), "ISurface")
            matched = False
            if kind == "cylinder" and surf.IsCylinder():
                p = list(surf.CylinderParams)
                wo = [v * 1000.0 for v in transform_point(p[:3], tf)]
                wa = transform_point(p[3:6], tf, False)
                matched = match_cylinder_spec(
                    wo, wa, p[6] * 1000.0,
                    origin_mm=origin_mm, axis=axis, expected_radius_mm=radius_mm, tol_mm=tol_mm,
                )
            elif kind == "plane" and surf.IsPlane():
                vals = list(surf.PlaneParams)
                wo = [v * 1000.0 for v in transform_point(vals[3:6], tf)]
                wn = transform_point(list(face.Normal), tf, False)
                matched = match_plane_spec(wo, wn, origin_mm=origin_mm, axis=axis, tol_mm=tol_mm)
            elif kind == "sphere" and surf.IsSphere():
                p = list(surf.SphereParams)
                wo = [v * 1000.0 for v in transform_point(p[:3], tf)]
                matched = match_sphere_spec(
                    wo, p[3] * 1000.0, origin_mm=origin_mm, expected_radius_mm=radius_mm, tol_mm=tol_mm,
                )
            if not matched:
                continue
            if early_exit:
                ent = cast(component.GetCorrespondingEntity(cast(face, "IEntity")), "IEntity")
                if ent is not None:
                    return ent
            else:
                choices.append((face.GetArea() * 1e6, face))
    if not choices:
        raise RuntimeError(
            f"Face not found on {component.Name2}: kind={kind}, origin_mm={origin_mm}, axis={axis}, r={radius_mm}"
        )
    _, best = max(choices, key=lambda row: row[0])
    ent = cast(component.GetCorrespondingEntity(cast(best, "IEntity")), "IEntity")
    if ent is None:
        raise RuntimeError(f"Corresponding assembly entity failed on {component.Name2}")
    return ent
