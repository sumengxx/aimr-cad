# -*- coding: utf-8 -*-
"""轮廓几何：点在多边形内、点到边界距离、整圆包容。

只依赖标准库；坐标单位与指令一致（mm）。
"""

from __future__ import annotations

import math
try:
    from core import profile_geometry as paths
except ImportError:
    from src.core import profile_geometry as paths


def vertices(profile: dict) -> list[tuple[float, float]]:
    """把 rect / polygon / circle 统一成顶点列表（circle 离散为 16 边形）。"""
    if profile["type"] == "path":
        return paths.sample_path(profile)
    if profile["type"] == "rect":
        x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    if profile["type"] == "circle":
        import math
        cx, cy, r = profile["cx"], profile["cy"], profile["r"]
        return [(cx + r * math.cos(i * math.pi / 8),
                 cy + r * math.sin(i * math.pi / 8)) for i in range(16)]
    return [(float(p[0]), float(p[1])) for p in profile["points"]]


def point_in_polygon(profile: dict, px: float, py: float) -> bool:
    """射线法；边界上的点按“在内部”处理（是否满足圆角半径由距离另判）。"""
    if profile["type"] == "path":
        return paths.contains_point(profile, px, py)
    pts = vertices(profile)
    if profile["type"] == "rect":
        x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
        return x <= px <= x + w and y <= py <= y + h
    inside = False
    n = len(pts)
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        # 点在边上视为内部
        if _dist_point_segment(px, py, ax, ay, bx, by) < 1e-9:
            return True
        if (ay > py) != (by > py):
            x_cross = ax + (py - ay) * (bx - ax) / (by - ay)
            if px < x_cross:
                inside = not inside
    return inside


def _dist_point_segment(px, py, ax, ay, bx, by) -> float:
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def distance_to_boundary(profile: dict, px: float, py: float) -> float:
    """点到轮廓边界的最短距离（mm）。"""
    if profile["type"] == "path":
        return paths.distance_to_path(profile, px, py)
    pts = vertices(profile)
    n = len(pts)
    return min(_dist_point_segment(px, py, pts[i][0], pts[i][1],
                                   pts[(i + 1) % n][0], pts[(i + 1) % n][1])
               for i in range(n))


def circle_inside(profile: dict, cx: float, cy: float, r: float) -> tuple[bool, float]:
    """整圆是否完全落在轮廓内。返回 (ok, 圆心到边界距离)。"""
    if not point_in_polygon(profile, cx, cy):
        return False, -distance_to_boundary(profile, cx, cy)
    d = distance_to_boundary(profile, cx, cy)
    return d >= r - 1e-9, d
