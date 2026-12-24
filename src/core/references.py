# -*- coding: utf-8 -*-
"""面引用解析（Schema v2 Phase B）。

引用语法
--------
    F2.top / F2.bottom / F2.left / F2.right / F2.front / F2.back
    F2.side.left / F2.side.right / F2.side.front / F2.side.back

语义与 `plane: "front"` 拉伸建立的世界坐标一致（零件 XY 为前视面，Z 为拉伸方向）：

    top    = +Z 面      bottom = -Z 面
    right  = +X 面      left   = -X 面
    back   = +Y 面      front  = -Y 面

设计原则：不保存 SolidWorks 的指针 ID（重建后会失效），而是从**特征参数**
（轮廓包围盒 + z 范围）几何式解析出代表点与法向，再用该点选面。这与
`find_vertical_edges` 的几何式选边是同一套思路。

侧面的局部坐标（孔位置）
------------------------
    left/right 面：u = y, v = z
    front/back 面：u = x, v = z
    top/bottom 面：u = x, v = y
"""

from . import profile_geometry as paths

FACE_NORMALS = {
    "top": (0.0, 0.0, 1.0),
    "bottom": (0.0, 0.0, -1.0),
    "right": (1.0, 0.0, 0.0),
    "left": (-1.0, 0.0, 0.0),
    "back": (0.0, 1.0, 0.0),
    "front": (0.0, -1.0, 0.0),
}


class FaceRefError(ValueError):
    pass


def feature_state(profile, start_mm: float, depth_mm: float) -> dict:
    """由 extrude 参数生成面引用所需的几何状态（兼容正/反向拉伸，始终保持 z0 <= z1）。"""
    bounds = profile_uv_bounds(profile)
    z0, z1 = sorted((float(start_mm), float(start_mm) + float(depth_mm)))
    return {
        "profile": profile,
        "start": z0,
        "depth": round(z1 - z0, 6),
        "bounds": bounds,
        "z0": z0,
        "z1": z1,
    }


def datum_feature_state(profile, plane: str, start_mm: float, depth_mm: float) -> dict:
    """World bounds for the three native orthogonal sketch frames (millimetres, normalized lo <= hi)."""
    if plane == "front":
        state = feature_state(profile, start_mm, depth_mm)
        state.update(op="extrude", circle=None)
        return state
    u0, v0, u1, v1 = profile_uv_bounds(profile)
    lo, hi = sorted((float(start_mm), float(start_mm) + float(depth_mm)))
    if plane == "right":  # sketch (u,v) = (-Z,Y), extrusion +X
        bounds, z0, z1 = (lo, v0, hi, v1), -u1, -u0
    elif plane == "top":  # sketch (u,v) = (X,-Z), extrusion +Y
        bounds, z0, z1 = (u0, lo, u1, hi), -v1, -v0
    else:
        raise ValueError(f"Unsupported datum plane: {plane}")
    return {"op": "extrude", "side_plane": plane, "profile": profile, "bounds": bounds,
            "z0": z0, "z1": z1, "circle": None}


def resolve_face(ref: dict, states: dict) -> dict:
    """把 `{"target": "F2", "kind": "top"}` 解析成代表点/法向/坐标范围。

    返回：
        {"target","kind","point":(x,y,z),"normal":(nx,ny,nz),
         "bounds":(x0,y0,x1,y1),"z0","z1","is_z_normal"}
    """
    fid = ref.get("target")
    kind = ref.get("kind")
    st = states.get(fid)
    if st is None:
        raise FaceRefError(f"面引用 {fid}.{kind}：特征 {fid} 没有几何状态")
    if kind not in FACE_NORMALS:
        raise FaceRefError(f"面引用 {fid}.{kind}：不支持的面 {kind!r}")
    x0, y0, x1, y1 = st["bounds"]
    z0, z1 = st["z0"], st["z1"]
    cx, cy, cz = (x0 + x1) / 2.0, (y0 + y1) / 2.0, (z0 + z1) / 2.0
    if kind == "top":
        point = (cx, cy, z1)
    elif kind == "bottom":
        point = (cx, cy, z0)
    elif kind == "right":
        point = (x1, cy, cz)
    elif kind == "left":
        point = (x0, cy, cz)
    elif kind == "back":
        point = (cx, y1, cz)
    else:                                   # front
        point = (cx, y0, cz)
    normal = FACE_NORMALS[kind]
    uv_axes = ("x", "y") if kind in ("top", "bottom") else (("y", "z") if kind in ("left", "right") else ("x", "z"))
    return {
        "target": fid, "kind": kind, "point": point, "normal": normal,
        "bounds": (x0, y0, x1, y1), "z0": z0, "z1": z1,
        "is_z_normal": abs(abs(normal[2]) - 1.0) < 1e-9,
        "local_frame": {"u_axis": uv_axes[0], "v_axis": uv_axes[1], "normal": normal, "origin_world": point},
    }


def face_axis(kind: str) -> str:
    """面的法向轴：z / x / y。"""
    n = FACE_NORMALS.get(kind, (0.0, 0.0, 1.0))
    if abs(n[0]) > 0.5:
        return "x"
    if abs(n[1]) > 0.5:
        return "y"
    return "z"


def local_uv_to_model(info: dict, u: float, v: float) -> tuple:
    """把面上的 [u,v] 转成模型坐标（mm）。

    top/bottom：u=x, v=y，第三维取面高度；
    左右面：u=y, v=z；前后面：u=x, v=z。
    """
    kind = info["kind"]
    px, py, pz = info["point"]
    if kind in ("top", "bottom"):
        return (float(u), float(v), pz)
    if kind in ("left", "right"):
        return (px, float(u), float(v))
    return (float(u), py, float(v))


def face_local_bounds(info: dict) -> tuple:
    """面内局部坐标的 (umin, vmin, umax, vmax)，用于检查孔是否落在面上。"""
    x0, y0, x1, y1 = info["bounds"]
    z0, z1 = info["z0"], info["z1"]
    if info["kind"] in ("top", "bottom"):
        return (x0, y0, x1, y1)
    if info["kind"] in ("left", "right"):
        return (y0, z0, y1, z1)
    return (x0, z0, x1, z1)


def profile_points_mm(profile: dict, circle_segments: int = 72) -> list:
    """把轮廓离散成二维点列（mm），用于绕轴回转的包围盒估算。"""
    import math
    if profile["type"] == "path":
        return paths.sample_path(profile)
    if profile["type"] == "rect":
        x, y, w, h = profile["x"], profile["y"], profile["w"], profile["h"]
        return [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
    if profile["type"] == "circle":
        cx, cy, r = float(profile["cx"]), float(profile["cy"]), float(profile["r"])
        return [(cx + r * math.cos(2 * math.pi * i / circle_segments),
                 cy + r * math.sin(2 * math.pi * i / circle_segments))
                for i in range(circle_segments)]
    return [(float(p[0]), float(p[1])) for p in profile["points"]]


def revolve_bounds_mm(profile: dict, axis_from, axis_to, angle_deg: float = 360.0):
    """绕 XY 平面内任意轴回转后的包围盒 (x0,y0,z0,x1,y1,z1)，单位 mm。

    path 整周含解析支撐點；非整周按 0.5° 及輪廓采樣估算，
    不作通用精度保證；path 回轉的最終曲面驗收仍標示待複核。
    """
    import math
    ax, ay = float(axis_from[0]), float(axis_from[1])
    bx, by = float(axis_to[0]), float(axis_to[1])
    dx, dy = bx - ax, by - ay
    length = math.hypot(dx, dy)
    if length < 1e-9:
        raise FaceRefError("回转轴的两个点重合")
    ux, uy = dx / length, dy / length
    pts = profile_points_mm(profile)

    if profile["type"] == "path" and angle_deg >= 359.999:
        # Full revolutions: coordinate envelopes are extrema of linear forms
        # in the profile. Include their exact arc support points for arbitrary axes.
        directions = [(-uy, ux)]
        for sign in (-1, 1):
            directions.extend([(ux * ux - sign * abs(uy) * uy,
                                ux * uy + sign * abs(uy) * ux),
                               (uy * ux - sign * abs(ux) * uy,
                                uy * uy + sign * abs(ux) * ux)])
        pts += paths.extrema_points(profile, directions)

    if angle_deg >= 359.999:
        # 整周：每个点绕轴扫出一个圆（轴向分量不变）
        xs, ys, zs = [], [], []
        for px, py in pts:
            vx, vy = px - ax, py - ay
            t = vx * ux + vy * uy
            rx, ry = vx - t * ux, vy - t * uy
            rho = math.hypot(rx, ry)
            cx, cy = ax + t * ux, ay + t * uy
            xs.extend([cx - abs(rho * uy), cx + abs(rho * uy)])
            ys.extend([cy - abs(rho * ux), cy + abs(rho * ux)])
            zs.extend([-rho, rho])
        return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))

    n = max(2, int(math.ceil(float(angle_deg) / 0.5)))
    xs, ys, zs = [], [], []
    for k in range(n + 1):
        th = math.radians(float(angle_deg) * k / n)
        c, s = math.cos(th), math.sin(th)
        for px, py in pts:
            vx, vy = px - ax, py - ay
            dot = vx * ux + vy * uy
            w = ux * vy - uy * vx
            x = ax + vx * c + ux * dot * (1 - c)
            y = ay + vy * c + uy * dot * (1 - c)
            z = w * s
            xs.append(x); ys.append(y); zs.append(z)
    return (min(xs), min(ys), min(zs), max(xs), max(ys), max(zs))


def datum_revolve_bounds_mm(profile, axis_from, axis_to, angle_deg, plane):
    """Map a revolve's sketch-coordinate bounds onto its datum plane in the model."""
    u0, v0, w0, u1, v1, w1 = revolve_bounds_mm(profile, axis_from, axis_to, angle_deg)
    if plane == "right":
        return (w0, v0, -u1, w1, v1, -u0)
    if plane == "top":
        return (u0, w0, -v1, u1, w1, -v0)
    return (u0, v0, w0, u1, v1, w1)


def datum_vector(plane, u, v, w=0.0):
    if plane == "right":
        return [w, v, -u]
    if plane == "top":
        return [u, w, -v]
    return [u, v, w]


def profile_uv_bounds(profile: dict) -> tuple:
    """轮廓在面局部坐标 (u,v) 下的包围盒。"""
    if profile["type"] == "path":
        return paths.path_bounds(profile)
    if profile["type"] == "rect":
        u0, v0 = float(profile["x"]), float(profile["y"])
        return (u0, v0, u0 + float(profile["w"]), v0 + float(profile["h"]))
    if profile["type"] == "circle":
        cx, cy, r = float(profile["cx"]), float(profile["cy"]), float(profile["r"])
        return (cx - r, cy - r, cx + r, cy + r)
    us = [float(p[0]) for p in profile["points"]]
    vs = [float(p[1]) for p in profile["points"]]
    return (min(us), min(vs), max(us), max(vs))


def extrude_state_from_face(info: dict, profile: dict, depth_mm: float) -> dict:
    """面引用拉伸后的几何状态（兼容正/反向跨平面拉伸，始终保证 lo <= hi）。"""
    u0, v0, u1, v1 = profile_uv_bounds(profile)
    kind = info["kind"]
    depth = float(depth_mm)
    if kind in ("top", "bottom"):
        z = float(info["z1"] if kind == "top" else info["z0"])
        x0, x1, y0, y1 = u0, u1, v0, v1
        z0, z1 = sorted((z, z + depth)) if kind == "top" else sorted((z - depth, z))
    elif kind in ("left", "right"):
        x = float(info["point"][0])
        x0, x1 = sorted((x, x + depth)) if kind == "right" else sorted((x - depth, x))
        y0, y1, z0, z1 = u0, u1, v0, v1
    else:                                   # front / back
        y = float(info["point"][1])
        y0, y1 = sorted((y, y + depth)) if kind == "back" else sorted((y - depth, y))
        x0, x1, z0, z1 = u0, u1, v0, v1
    return {
        "profile": profile,
        "start": z0,
        "depth": round(z1 - z0, 6),
        "bounds": (x0, y0, x1, y1),
        "z0": z0,
        "z1": z1,
    }


def sketch_to_model(array_data, point_mm) -> tuple:
    """IMathTransform（model→sketch）的逆变换：sketch → model。

    与 apply_math_transform 同一套列主序约定：p_s = R p_m + T，
    正交矩阵下 p_m = R^T (p_s - T)。
    """
    a = list(array_data)
    if len(a) < 12:
        raise FaceRefError(f"IMathTransform.ArrayData 长度异常: {len(a)}")
    px, py, pz = [float(v) for v in point_mm]
    tx, ty, tz = float(a[9]), float(a[10]), float(a[11])
    vx, vy, vz = px - tx, py - ty, pz - tz
    # R^T 的三行 = R 的三列 = (a0,a1,a2) / (a3,a4,a5) / (a6,a7,a8)
    mx = a[0] * vx + a[1] * vy + a[2] * vz
    my = a[3] * vx + a[4] * vy + a[5] * vz
    mz = a[6] * vx + a[7] * vy + a[8] * vz
    return (mx, my, mz)


def sketch_normal(array_data) -> tuple:
    """草图法向在模型坐标系下的方向 = R^T e_z = (a2, a5, a8)。"""
    a = list(array_data)
    return (float(a[2]), float(a[5]), float(a[8]))


def apply_math_transform(array_data, point_mm) -> tuple:
    """按 IMathTransform.ArrayData 变换点（model → sketch）。

    实测（SW2024）：ArrayData 前 9 个数是旋转矩阵的**列主序**展开，后接
    3 个平移分量、缩放、保留位。按行主序读会把侧面草图转错（2026-10-20
    用 60×40×10 板右侧面标定确认：sketch(0,0) 对应 model(60,0,0)，
    sketch(+x) 对应 model(-z)）。
    """
    a = list(array_data)
    if len(a) < 12:
        raise FaceRefError(f"IMathTransform.ArrayData 长度异常: {len(a)}")
    x, y, z = [float(v) for v in point_mm]
    rx = a[0] * x + a[3] * y + a[6] * z + a[9]
    ry = a[1] * x + a[4] * y + a[7] * z + a[10]
    rz = a[2] * x + a[5] * y + a[8] * z + a[11]
    return (rx, ry, rz)
