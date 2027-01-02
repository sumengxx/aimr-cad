# -*- coding: utf-8 -*-
"""Feature Graph Compiler（特征图编译器）。

优化方案的第二层。输入是规范化指令（或 Design Intent IR），输出是一份
**可执行的计划**：

    执行顺序 + 层号 + 检查点 + 静态前置条件检查 + 期望包围盒/实体数/孔轴

它做四件事：

1. **依赖图**：`on` 面引用、倒角/圆角目标、阵列种子 → 有向边；
2. **稳定拓扑排序**：复用 `feature_layering.plan_execution_order`
   （主体 → 切除 → 孔 → 细节，同层自下而上，依赖优先）；
3. **静态前置检查**（L1）：引用目标不存在、依赖环、孔位落在面外、
   阵列种子缺失、倒角目标缺失——这些能在启动 SolidWorks **之前**发现，
   避免把"计划错"误当成"几何失败"；
4. **检查点**：每个层完成处打一个 checkpoint，供执行日志和恢复规划器使用。

这里所有几何都是**用特征参数估算的**（mm），不碰 COM；执行期的真实面/边
仍由 `references.py` 和 `api_functions.py` 解析。
"""
from __future__ import annotations

import math

from . import profile_geometry as paths

try:                                    # sys.path 指向 src/
    from core import feature_layering as layering
    from core import intent_ir
    from core import references as refmod
except ImportError:                     # 从项目根 import src...
    from . import feature_layering as layering
    from . import intent_ir
    from . import references as refmod

LAYER_LABELS = {1: "body_complete", 2: "cut_complete",
                3: "holes_complete", 4: "details_complete"}


def _issue(severity: str, layer: str, code: str, message: str, feature=None) -> dict:
    return {"severity": severity, "layer": layer, "code": code,
            "message": message, "feature": feature}


def _profile_bounds(profile: dict):
    return layering.profile_bounds(profile)


# ---------------------------------------------------------------------------
# 1. 静态几何状态（按指令顺序模拟，不执行）
# ---------------------------------------------------------------------------

def _static_extrude_state(f: dict, states: dict) -> dict | None:
    prof = f.get("profile") or {}
    if f.get("on"):
        try:
            info = refmod.resolve_face(f["on"], states)
        except Exception:
            return None
        st = refmod.extrude_state_from_face(info, prof, float(f.get("depth") or 0.0))
        st.update(op="extrude", circle=layering.profile_circle(prof))
        return st
    start = float(f.get("start_offset") or 0.0)
    depth = float(f.get("depth") or 0.0)
    plane = str(f.get("plane") or "front")
    st = refmod.datum_feature_state(prof, plane, start, depth)
    if plane == "front":
        st["circle"] = layering.profile_circle(prof)
    return st


def _revolve_axis_points(f: dict):
    ax = f.get("axis") or {"kind": "x"}
    pts = refmod.profile_points_mm(f.get("profile") or {})
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    if isinstance(ax, dict) and "kind" in ax:
        if ax["kind"] == "x":
            return (min(xs) - 10.0, 0.0), (max(xs) + 10.0, 0.0)
        return (0.0, min(ys) - 10.0), (0.0, max(ys) + 10.0)
    if isinstance(ax, dict) and "from" in ax:
        return tuple(ax["from"]), tuple(ax["to"])
    return (min(xs) - 10.0, 0.0), (max(xs) + 10.0, 0.0)


def _static_loft_state(f: dict) -> dict | None:
    plane = str(f.get("plane") or "front").lower()
    secs = f.get("sections") or []
    if len(secs) < 2:
        return None
    xs, ys, zs = [], [], []
    is_oriented = any(isinstance(s, dict) and "origin" in s for s in secs)
    if is_oriented:
        for sec in secs:
            u0, v0, u1, v1 = _profile_bounds(sec["profile"])
            ox, oy, oz = (float(c) for c in sec["origin"])
            nx, ny, nz = (float(c) for c in sec["normal"])
            nl = math.hypot(nx, ny, nz) or 1.0
            nx, ny, nz = nx / nl, ny / nl, nz / nl
            if sec.get("u_axis"):
                ux, uy, uz = (float(c) for c in sec["u_axis"])
            else:
                ref = (0.0, 0.0, 1.0) if abs(nz) < 0.9 else (1.0, 0.0, 0.0)
                dot = ref[0] * nx + ref[1] * ny + ref[2] * nz
                ux, uy, uz = ref[0] - dot * nx, ref[1] - dot * ny, ref[2] - dot * nz
                ul = math.hypot(ux, uy, uz) or 1.0
                ux, uy, uz = ux / ul, uy / ul, uz / ul
            vx, vy, vz = ny * uz - nz * uy, nz * ux - nx * uz, nx * uy - ny * ux
            for uu in (u0, u1):
                for vv in (v0, v1):
                    xs.append(ox + uu * ux + vv * vx)
                    ys.append(oy + uu * uy + vv * vy)
                    zs.append(oz + uu * uz + vv * vz)
    else:
        for sec in secs:
            u0, v0, u1, v1 = _profile_bounds(sec["profile"])
            off = float(sec.get("offset") or 0.0)
            if plane == "front":
                xs += [u0, u1]; ys += [v0, v1]; zs.append(off)
            elif plane == "top":
                xs += [u0, u1]; ys.append(off); zs += [-v1, -v0]
            elif plane == "right":
                xs.append(off); ys += [v0, v1]; zs += [-u1, -u0]
    if not xs:
        return None
    return {
        "op": "loft",
        "plane": plane,
        "side_plane": None if (is_oriented or plane == "front") else plane,
        "bounds": (min(xs), min(ys), max(xs), max(ys)),
        "z0": min(zs), "z1": max(zs),
        "sections": secs,
    }


def _static_sweep_state(f: dict) -> dict | None:
    from . import sweep_geometry as sweeps
    prof = f.get("profile") or {}
    path = f.get("path") or {}
    plane = str(f.get("plane") or "front").lower()
    try:
        u_start, v_start = sweeps.profile_uv(plane, path["start"])
        pts_2d = layering.profile_boundary_samples(prof, per_edge=4)
        r_max = max((math.hypot(u - u_start, v - v_start) for u, v in pts_2d), default=0.0)
        xs, ys, zs = [], [], []
        for seg in sweeps.segments(path):
            if seg["type"] == "line":
                p0, p1 = seg["start"], seg["end"]
                t = seg["tangent_start"]
                rx = r_max * math.sqrt(max(0.0, 1.0 - t[0] * t[0]))
                ry = r_max * math.sqrt(max(0.0, 1.0 - t[1] * t[1]))
                rz = r_max * math.sqrt(max(0.0, 1.0 - t[2] * t[2]))
                for p in (p0, p1):
                    xs += [p[0] - rx, p[0] + rx]
                    ys += [p[1] - ry, p[1] + ry]
                    zs += [p[2] - rz, p[2] + rz]
            else:
                c, rad, n, sw = seg["center"], seg["radius"], seg["normal"], seg["sweep"]
                r0 = sweeps.unit(sweeps.sub(seg["start"], c))
                r90 = sweeps.cross(n, r0)
                steps = 24
                for k in range(steps + 1):
                    ang = sw * (k / steps)
                    ca, sa = math.cos(ang), math.sin(ang)
                    p = [c[j] + rad * (ca * r0[j] + sa * r90[j]) for j in range(3)]
                    t = sweeps.unit([-sa * r0[j] + ca * r90[j] for j in range(3)])
                    rx = r_max * math.sqrt(max(0.0, 1.0 - t[0] * t[0]))
                    ry = r_max * math.sqrt(max(0.0, 1.0 - t[1] * t[1]))
                    rz = r_max * math.sqrt(max(0.0, 1.0 - t[2] * t[2]))
                    xs += [p[0] - rx, p[0] + rx]
                    ys += [p[1] - ry, p[1] + ry]
                    zs += [p[2] - rz, p[2] + rz]
        if not xs:
            return None
        return {
            "op": "sweep",
            "plane": plane,
            "bounds": (min(xs), min(ys), max(xs), max(ys)),
            "z0": min(zs), "z1": max(zs),
        }
    except Exception:
        return None


def _static_mirror_state(f: dict, states: dict) -> dict | None:
    if f.get("mirror_body"):
        src_states = layering.body_states_of(states)
    else:
        src_states = {sid: states[sid] for sid in (f.get("source") or []) if sid in states}
    ub = union_bounds_mm(src_states)
    if not ub:
        return None
    x0, y0, z0, x1, y1, z1 = ub
    mp = f.get("mirror_plane", "right")
    off = float(f.get("plane_offset") or 0.0)
    if mp == "right":
        nx0, nx1 = sorted((2.0 * off - x1, 2.0 * off - x0))
        return {"op": "mirror", "bounds": (nx0, y0, nx1, y1), "z0": z0, "z1": z1}
    if mp == "top":
        ny0, ny1 = sorted((2.0 * off - y1, 2.0 * off - y0))
        return {"op": "mirror", "bounds": (x0, ny0, x1, ny1), "z0": z0, "z1": z1}
    if mp == "front":
        nz0, nz1 = sorted((2.0 * off - z1, 2.0 * off - z0))
        return {"op": "mirror", "bounds": (x0, y0, x1, y1), "z0": nz0, "z1": nz1}
    if isinstance(mp, dict):
        try:
            info = refmod.resolve_face(mp, states)
            pt = info["point"]
            n = info["normal"]
            if abs(n[0]) > 0.9:
                nx0, nx1 = sorted((2.0 * pt[0] - x1, 2.0 * pt[0] - x0))
                return {"op": "mirror", "bounds": (nx0, y0, nx1, y1), "z0": z0, "z1": z1}
            if abs(n[1]) > 0.9:
                ny0, ny1 = sorted((2.0 * pt[1] - y1, 2.0 * pt[1] - y0))
                return {"op": "mirror", "bounds": (x0, ny0, x1, ny1), "z0": z0, "z1": z1}
            if abs(n[2]) > 0.9:
                nz0, nz1 = sorted((2.0 * pt[2] - z1, 2.0 * pt[2] - z0))
                return {"op": "mirror", "bounds": (x0, y0, x1, y1), "z0": nz0, "z1": nz1}
        except Exception:
            return None
    return None


def _static_helix_state(f: dict) -> dict | None:
    if str(f.get("mode") or "add").lower() == "cut":
        return None
    plane = str(f.get("plane") or "front").lower()
    off = float(f.get("start_offset") or 0.0)
    cx = float(f.get("cx") or 0.0)
    cy = float(f.get("cy") or 0.0)
    diam = float(f.get("diameter") or 0.0)
    pitch = float(f.get("pitch") or 0.0)
    revs = float(f.get("revolutions") or 0.0)
    taper = math.radians(float(f.get("taper_angle") or 0.0))
    rev_dir = bool(f.get("reverse", False))
    sec = f.get("section") or {}
    if diam <= 0 or pitch <= 0 or revs <= 0:
        return None
    r0 = diam / 2.0
    h = pitch * revs
    r1 = max(0.0, r0 + h * math.tan(taper))
    r_coil = max(r0, r1)
    if sec.get("type") == "circle":
        rw = float(sec.get("diameter") or 0.0) / 2.0
        lead = math.atan2(pitch, math.pi * diam)
        r_pad = rw
        a_pad_lo = rw * math.cos(lead)
        a_pad_hi = rw * math.cos(lead)
    elif sec.get("type") == "rect":
        scx, scy = float(sec.get("cx") or 0.0), float(sec.get("cy") or 0.0)
        r_pad = max(abs(scx + float(sec["w"]) / 2.0), abs(scx - float(sec["w"]) / 2.0))
        a_pad_lo = max(0.0, -(scy - float(sec["h"]) / 2.0))
        a_pad_hi = max(0.0, scy + float(sec["h"]) / 2.0)
    elif sec.get("type") == "polygon" and sec.get("points"):
        drs = [float(p[0]) for p in sec["points"]]
        das = [float(p[1]) for p in sec["points"]]
        r_pad = max(max(drs), 0.0)
        a_pad_lo = max(0.0, -min(das))
        a_pad_hi = max(0.0, max(das))
    else:
        r_pad, a_pad_lo, a_pad_hi = 0.0, 0.0, 0.0
    r_out = r_coil + r_pad
    u0, u1 = cx - r_out, cx + r_out
    v0, v1 = cy - r_out, cy + r_out
    if rev_dir:
        w0, w1 = off - h - a_pad_hi, off + a_pad_lo
    else:
        w0, w1 = off - a_pad_lo, off + h + a_pad_hi
    if plane == "front":
        return {"op": "helix", "plane": plane, "bounds": (u0, v0, u1, v1), "z0": w0, "z1": w1}
    if plane == "top":
        return {"op": "helix", "plane": plane, "side_plane": "top",
                "bounds": (u0, w0, u1, w1), "z0": -v1, "z1": -v0}
    if plane == "right":
        return {"op": "helix", "plane": plane, "side_plane": "right",
                "bounds": (w0, v0, w1, v1), "z0": -u1, "z1": -u0}
    return None


def _static_angled_state(f: dict) -> dict | None:
    if str(f.get("mode") or "extrude").lower() == "cut":
        return None
    prof = f.get("profile") or {}
    depth = float(f.get("depth") or 0.0)
    if depth <= 0:
        return None
    bp = str(f.get("base_plane") or f.get("plane") or "front").lower()
    off = float(f.get("plane_offset") or 0.0)
    taxis = str(f.get("tilt_axis") or "x").lower()
    ang = math.radians(float(f.get("tilt_angle") or 0.0))
    rev = bool(f.get("reverse", False))
    try:
        pts_2d = layering.profile_boundary_samples(prof, per_edge=8)
    except Exception:
        return None
    if not pts_2d:
        return None
    # Map base plane (u,v,w) -> 3D (x,y,z), pivot on axis, unit rotation axis k, base normal n
    if bp == "front":
        pivot = (0.0, 0.0, off)
        n0 = (0.0, 0.0, 1.0)
        to3 = lambda u, v: (u, v, off)
    elif bp == "top":
        pivot = (0.0, off, 0.0)
        n0 = (0.0, 1.0, 0.0)
        to3 = lambda u, v: (u, off, -v)
    else:  # right
        pivot = (off, 0.0, 0.0)
        n0 = (1.0, 0.0, 0.0)
        to3 = lambda u, v: (off, v, -u)
    kvec = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}[taxis]
    ca, sa = math.cos(ang), math.sin(ang)

    def rot(vec):
        vx, vy, vz = vec
        kx, ky, kz = kvec
        dot = kx * vx + ky * vy + kz * vz
        cx = ky * vz - kz * vy
        cy = kz * vx - kx * vz
        cz = kx * vy - ky * vx
        return (
            vx * ca + cx * sa + kx * dot * (1.0 - ca),
            vy * ca + cy * sa + ky * dot * (1.0 - ca),
            vz * ca + cz * sa + kz * dot * (1.0 - ca),
        )

    nr = rot(n0)
    raw_origin = f.get("origin")
    if isinstance(raw_origin, (list, tuple)) and len(raw_origin) == 3:
        ox, oy, oz = float(raw_origin[0]), float(raw_origin[1]), float(raw_origin[2])
        origin_eff = (ox + nr[0] * off, oy + nr[1] * off, oz + nr[2] * off)
    else:
        origin_eff = pivot
    sgn = -1.0 if rev else 1.0
    xs, ys, zs = [], [], []
    for u, v in pts_2d:
        p = to3(u, v)
        rel = (p[0] - pivot[0], p[1] - pivot[1], p[2] - pivot[2])
        pr = rot(rel)
        base_pt = (origin_eff[0] + pr[0], origin_eff[1] + pr[1], origin_eff[2] + pr[2])
        for step in (0.0, sgn * depth):
            xs.append(base_pt[0] + nr[0] * step)
            ys.append(base_pt[1] + nr[1] * step)
            zs.append(base_pt[2] + nr[2] * step)
    return {
        "op": "angled",
        "plane": bp,
        "bounds": (min(xs), min(ys), max(xs), max(ys)),
        "z0": min(zs),
        "z1": max(zs),
    }


def static_states(features: list) -> dict:
    """按指令顺序估算每个实体特征的几何状态（mm），供引用/孔位检查。"""
    states = {}
    for f in features:
        op = f.get("op")
        fid = str(f.get("id"))
        if op == "extrude":
            st = _static_extrude_state(f, states)
            if st is not None:
                states[fid] = st
        elif op == "revolve":
            a_from, a_to = _revolve_axis_points(f)
            try:
                b = refmod.datum_revolve_bounds_mm(f.get("profile") or {}, a_from, a_to,
                                                   float(f.get("angle") or 360.0), f["plane"])
            except Exception:
                continue
            states[fid] = {
                "op": "revolve", "profile": f.get("profile"),
                "profile_points": refmod.profile_points_mm(f.get("profile") or {}),
                "revolve_axis": f.get("axis") or {"kind": "x"},
                "revolve_angle": float(f.get("angle") or 360.0),
                "side_plane": f["plane"] if f["plane"] != "front" else None,
                "bounds": (b[0], b[1], b[3], b[4]),
                "z0": b[2], "z1": b[5],
            }
        elif op == "sphere":
            r = float(f.get("diameter") or 0.0) / 2.0
            cx, cy = (f.get("center") or [0.0, 0.0])[:2]
            pl = str(f.get("plane") or "front").lower()
            w_off = float(f.get("start_offset") or 0.0)
            if pl == "right":
                wx, wy, wz = w_off, float(cy), -float(cx)
            elif pl == "top":
                wx, wy, wz = float(cx), w_off, -float(cy)
            else:
                wx, wy, wz = float(cx), float(cy), w_off
            states[fid] = {"op": "sphere", "center_x": wx,
                           "center_y": wy, "center_z": wz,
                           "radius": r, "bounds": (wx - r, wy - r, wx + r, wy + r),
                           "z0": wz - r, "z1": wz + r}
        elif op == "loft":
            st = _static_loft_state(f)
            if st is not None:
                states[fid] = st
        elif op == "sweep":
            st = _static_sweep_state(f)
            if st is not None:
                states[fid] = st
        elif op == "mirror":
            st = _static_mirror_state(f, states)
            if st is not None:
                states[fid] = st
        elif op == "helix":
            st = _static_helix_state(f)
            if st is not None:
                states[fid] = st
        elif op == "angled":
            st = _static_angled_state(f)
            if st is not None:
                states[fid] = st
        elif op == "sheet_metal_base" and f.get("profile"):
            if isinstance(f.get("box_flanges"), dict) and f["box_flanges"]:
                t_eff = max(float(v) for v in f["box_flanges"].values())
            else:
                t_eff = -float(f.get("thickness") or 0.0) if f.get("reverse_thickness") else float(f.get("thickness") or 0.0)
            st = refmod.datum_feature_state(f["profile"], f.get("plane", "front"), 0.0, t_eff)
            st["op"] = "sheet_metal_base"
            states[fid] = st
    return states


def union_bounds_mm(states: dict):
    """所有实体特征包围盒的并集 (x0,y0,z0,x1,y1,z1)；无实体时 None。"""
    boxes = []
    for st in layering.body_states_of(states).values():
        b = st.get("bounds")
        if not b:
            continue
        boxes.append((b[0], b[1], float(st["z0"]), b[2], b[3], float(st["z1"])))
    if not boxes:
        return None
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            min(b[2] for b in boxes), max(b[3] for b in boxes),
            max(b[4] for b in boxes), max(b[5] for b in boxes))


def datum_cut_envelopes(ordered: list, issues: list) -> list:
    """Reject only provably disjoint datum cuts against a conservative body box.

    Overlap is not proof of a valid cut. Unknown growth (patterns, tilted or
    reversed extrusions, draft and partial revolutions) disables this rejection.
    Cuts do not shrink the box: retaining removed material makes it conservative.
    """
    all_states = static_states(ordered)
    available = {}
    unknown_growth = False
    checks = []
    for feature in ordered:
        op, fid = feature['op'], feature['id']
        if op in ('extrude', 'revolve', 'sphere', 'sweep', 'loft', 'mirror', 'sheet_metal_base', 'import_step'):
            if (fid not in all_states or feature.get('reverse') or feature.get('tilt_angle')
                    or feature.get('draft_angle') or op in ('sweep', 'loft', 'mirror', 'sheet_metal_base', 'import_step')
                    or (op == 'revolve' and (feature.get('plane', 'front') != 'front'
                        or float(feature.get('angle', 360)) != 360))):
                unknown_growth = True
            if fid in all_states:
                available[fid] = all_states[fid]
        elif op == 'pattern':
            unknown_growth = True
        elif op == 'cut' and feature.get('from_plane'):
            body = union_bounds_mm(available)
            body_boxes = [
                (b[0], b[1], float(st['z0']), b[2], b[3], float(st['z1']))
                for st in layering.body_states_of(available).values()
                if (b := st.get('bounds'))
            ]
            row = dict(feature=fid, status='not_evaluated')
            checks.append(row)
            if unknown_growth or body is None or not body_boxes or feature.get('draft_angle'):
                row['reason'] = 'UNCERTAIN_BODY_OR_CUT_ENVELOPE'
                continue
            plane = feature['plane']
            axis = {'front': 2, 'right': 0, 'top': 1}[plane]
            u0, v0, u1, v1 = _profile_bounds(feature['profile'])
            start = float(feature.get('start_offset', 0))
            if feature.get('through'):
                end = max(start, body[axis+3]) + 1 if feature.get('reverse') else min(start, body[axis]) - 1
            else:
                end = start + (1 if feature.get('reverse') else -1) * feature['depth']
            lo, hi = sorted((start, end))
            cut = {'front': (u0, v0, lo, u1, v1, hi),
                   'right': (lo, u0, v0, hi, u1, v1),
                   'top': (u0, lo, v0, u1, hi, v1)}[plane]
            disjoint = all(
                any(min(bb[i+3], cut[i+3]) <= max(bb[i], cut[i]) for i in range(3))
                for bb in body_boxes
            )
            row.update(status='disjoint' if disjoint else 'not_proven_disjoint',
                       body_bounds_mm=list(body), cut_bounds_mm=list(cut))
            if disjoint:
                issues.append(_issue('error', 'L1', 'DATUM_CUT_NO_INTERSECTION',
                    f'{fid}: 基准面切削范围与所有已知实体包围盒均不相交（含 U/L 型空槽区）；核对基准面 plane、世界坐标、起点和 reverse 方向', fid))
        elif op == 'hole' and not feature.get('on'):
            body = union_bounds_mm(available)
            body_boxes = [
                (b[0], b[1], float(st['z0']), b[2], b[3], float(st['z1']))
                for st in layering.body_states_of(available).values()
                if (b := st.get('bounds'))
            ]
            if unknown_growth or body is None or not body_boxes:
                continue
            plane = str(feature.get('plane') or 'front').lower()
            axis = {'front': 2, 'right': 0, 'top': 1}.get(plane)
            if axis is None:
                continue
            start = float(feature.get('start_offset', 0.0))
            rev = bool(feature.get('reverse', False))
            if feature.get('through'):
                end = max(start, body[axis + 3]) + 1.0 if rev else min(start, body[axis]) - 1.0
            else:
                depth_h = float(feature.get('depth') or 0.0)
                end = start + (1.0 if rev else -1.0) * depth_h
            lo, hi = sorted((start, end))
            rad = float(feature.get('diameter') or 0.0) * 0.5
            positions = feature.get('positions') or []
            if not positions or rad <= 0:
                continue
            all_disjoint = True
            last_cut = None
            for pt in positions:
                u, v = float(pt[0]), float(pt[1])
                if plane == 'front':
                    h_cut = (u - rad, v - rad, lo, u + rad, v + rad, hi)
                elif plane == 'right':
                    # R12.2: Datum-plane right hole uses world (Y, Z) matching occ_builder._make_mapper_for_feature
                    h_cut = (lo, u - rad, v - rad, hi, u + rad, v + rad)
                else:
                    # R12.2: Datum-plane top hole uses world (X, Z) matching occ_builder._make_mapper_for_feature
                    h_cut = (u - rad, lo, v - rad, u + rad, hi, v + rad)
                last_cut = h_cut
                if any(
                    not any(min(bb[i + 3], h_cut[i + 3]) <= max(bb[i], h_cut[i]) for i in range(3))
                    for bb in body_boxes
                ):
                    all_disjoint = False
                    break
            checks.append(dict(
                feature=fid,
                status='disjoint' if all_disjoint else 'not_proven_disjoint',
                body_bounds_mm=list(body),
                cut_bounds_mm=list(last_cut) if last_cut else None,
            ))
            if all_disjoint:
                issues.append(_issue(
                    'error', 'L1', 'DATUM_HOLE_NO_INTERSECTION',
                    f'{fid}: 无面引用孔（plane={plane}, start_offset={start:g}, reverse={rev}）切削范围与实体包围盒不相交（朝实体外空切）；请改用顶面引用 on 或调整 start_offset / reverse',
                    fid,
                ))
            elif plane == 'front' and feature.get('through') and not rev:
                # Datum-plane front through-hole cutting downward from start_offset may still be buried under an upper boss
                buried_by = None
                buried_pt = None
                for other_id, ost in all_states.items():
                    if ost.get('side_plane'):
                        continue
                    oz0, oz1 = float(ost['z0']), float(ost['z1'])
                    if start - 0.5 <= oz0 <= start + 0.05 and oz1 > start + 0.5:
                        bx0, by0, bx1, by1 = ost['bounds']
                        for pt in positions:
                            px, py = float(pt[0]), float(pt[1])
                            if bx0 + 0.05 < px < bx1 - 0.05 and by0 + 0.05 < py < by1 - 0.05:
                                prof_o = next((ff.get('profile') for ff in ordered if str(ff.get('id')) == other_id), None)
                                if isinstance(prof_o, dict) and prof_o.get('type') == 'circle':
                                    if math.hypot(px - float(prof_o['cx']), py - float(prof_o['cy'])) >= float(prof_o['r']) - 0.05:
                                        continue
                                buried_by = (other_id, oz1)
                                buried_pt = [px, py]
                                break
                    if buried_by is not None:
                        break
                if buried_by is not None:
                    issues.append(_issue(
                        'error', 'L1', 'THROUGH_HOLE_BURIED_BY_UPPER_BOSS',
                        f'{fid}: 通孔 {buried_pt} 从 Z={start:g} 向下切除，上方被凸台 {buried_by[0]} (Z={start:g}..{buried_by[1]:g}) 覆盖无法钻穿顶面；请改用最高顶面 on="{buried_by[0]}.top" 或将 start_offset 设为 {buried_by[1]:g}',
                        fid,
                    ))
        elif op == 'hole' and feature.get('on') and feature.get('through'):
            # Detect coaxial/through holes placed on a lower stepped face buried beneath an upper additive boss!
            ref = feature['on']
            if isinstance(ref, str) and '.' in ref:
                t_part, k_part = ref.split('.', 1)
                ref = {'target': t_part, 'kind': k_part}
            if isinstance(ref, dict) and ref.get('kind') == 'top':
                tgt_id = str(ref.get('target') or '')
                tgt_st = all_states.get(tgt_id)
                if tgt_st and not tgt_st.get('side_plane'):
                    z_face = float(tgt_st['z1'])
                    positions = feature.get('positions') or []
                    buried_by = None
                    buried_pt = None
                    for other_id, ost in all_states.items():
                        if other_id == tgt_id or ost.get('side_plane'):
                            continue
                        oz0, oz1 = float(ost['z0']), float(ost['z1'])
                        if oz0 <= z_face + 0.05 and oz1 > z_face + 0.5:
                            bx0, by0, bx1, by1 = ost['bounds']
                            for pt in positions:
                                px, py = float(pt[0]), float(pt[1])
                                if bx0 + 0.05 < px < bx1 - 0.05 and by0 + 0.05 < py < by1 - 0.05:
                                    # Extra circular check when upper boss is a circle
                                    prof_o = next((ff.get('profile') for ff in ordered if str(ff.get('id')) == other_id), None)
                                    if isinstance(prof_o, dict) and prof_o.get('type') == 'circle':
                                        if math.hypot(px - float(prof_o['cx']), py - float(prof_o['cy'])) >= float(prof_o['r']) - 0.05:
                                            continue
                                    buried_by = (other_id, oz1)
                                    buried_pt = [px, py]
                                    break
                        if buried_by is not None:
                            break
                    if buried_by is not None:
                        issues.append(_issue(
                            'error', 'L1', 'THROUGH_HOLE_BURIED_BY_UPPER_BOSS',
                            f'{fid}: 通孔 {buried_pt} 放在较低台阶面 {tgt_id}.top (Z={z_face:g})，上方被凸台 {buried_by[0]} (Z={z_face:g}..{buried_by[1]:g}) 覆盖无法钻穿顶面；请改用最高顶面 on="{buried_by[0]}.top"',
                            fid,
                        ))
    return checks


# ---------------------------------------------------------------------------
# 2. 静态前置检查（L1）
# ---------------------------------------------------------------------------

def _dep_graph(features: list):
    by_id = {str(f.get("id")): f for f in features}
    deps = {}
    for f in features:
        fid = str(f.get("id"))
        deps[fid] = [d for d in intent_ir.feature_dependencies(f, by_id)
                     if d in by_id]
    return by_id, deps


def _find_cycle(deps: dict):
    """Kahn 拓扑；返回仍无法排序的节点（依赖环）或空列表。"""
    indeg = {k: 0 for k in deps}
    for k, ds in deps.items():              # 边 d → k：k 的入度 +1
        for d in ds:
            if d in indeg:
                indeg[k] += 1
    ready = [k for k, v in indeg.items() if v == 0]
    seen = 0
    while ready:
        k = ready.pop()
        seen += 1
        for other, ds in deps.items():
            if k in ds:
                indeg[other] -= 1
                if indeg[other] == 0:
                    ready.append(other)
    if seen == len(deps):
        return []
    return [k for k, v in indeg.items() if v > 0]


def _check_hole_positions(f: dict, states: dict, issues: list) -> None:
    fid = f.get("id")
    positions = f.get("positions") or []
    if f.get("on"):
        try:
            info = refmod.resolve_face(f["on"], states)
        except Exception as exc:
            issues.append(_issue("error", "L1", "REF_UNRESOLVED",
                                 f"{fid}: 面引用无法解析（{exc}）", fid))
            return
        u0, v0, u1, v1 = refmod.face_local_bounds(info)
        for k, (u, v) in enumerate(positions):
            if not (u0 - 1e-6 <= float(u) <= u1 + 1e-6
                    and v0 - 1e-6 <= float(v) <= v1 + 1e-6):
                issues.append(_issue(
                    "warning", "L1", "HOLE_OUTSIDE_FACE",
                    f"{fid}: 孔位[{k}] ({u:g},{v:g}) 落在 {f['on']['target']}."
                    f"{f['on']['kind']} 面范围 "
                    f"({u0:g},{v0:g})~({u1:g},{v1:g}) 之外，选面/切除可能失败",
                    fid))
        return

    # 无面引用：孔在基准面上，按全局包围盒粗判（front=XY，right=YZ，top=XZ）
    ub = union_bounds_mm(states)
    if not ub:
        return
    x0, y0, _z0, x1, y1, _z1 = ub
    pl = str(f.get("plane") or "front").lower()
    for k, (u, v) in enumerate(positions):
        if pl == "right":
            ok = y0 - 1e-6 <= float(u) <= y1 + 1e-6 and \
                _z0 - 1e-6 <= float(v) <= _z1 + 1e-6
        elif pl == "top":
            ok = x0 - 1e-6 <= float(u) <= x1 + 1e-6 and \
                _z0 - 1e-6 <= float(v) <= _z1 + 1e-6
        else:
            ok = x0 - 1e-6 <= float(u) <= x1 + 1e-6 and \
                y0 - 1e-6 <= float(v) <= y1 + 1e-6
        if not ok:
            issues.append(_issue(
                "warning", "L1", "HOLE_OUTSIDE_BODY",
                f"{fid}: 孔位[{k}] ({u:g},{v:g}) 在实体包围盒之外，可能钻空", fid))


def _expected_holes(features: list, states: dict) -> list:
    """静态期望孔轴：位置、轴向、半径。validator 用它核对真实圆柱面（支持 front/top/right 与 6 向面引用）。"""
    z_top = 0.0
    ub = union_bounds_mm(states)
    if ub:
        z_top = ub[5]
    out = []
    for f in features:
        if f.get("op") != "hole":
            continue
        fid = f.get("id")
        info = None
        if f.get("on"):
            try:
                info = refmod.resolve_face(f["on"], states)
            except Exception:
                info = None
        radii = [float(f.get("diameter") or 0.0) / 2.0]
        if f.get("type") == "counterbore" and f.get("cb_diameter"):
            radii.append(float(f["cb_diameter"]) / 2.0)
        elif f.get("type") == "countersink" and f.get("cs_diameter"):
            radii.append(float(f["cs_diameter"]) / 2.0)
        pl = str(f.get("plane") or "front").lower()
        for k, (u, v) in enumerate(f.get("positions") or []):
            if info is not None:
                cx, cy, cz = refmod.local_uv_to_model(info, u, v)
                axis = info.get("normal") or (0.0, 0.0, 1.0)
            elif pl == "right":
                cx, cy, cz = float(f.get("start_offset") or 0.0), float(u), float(v)
                axis = (1.0, 0.0, 0.0)
            elif pl == "top":
                cx, cy, cz = float(u), float(f.get("start_offset") or 0.0), float(v)
                axis = (0.0, 1.0, 0.0)
            else:
                cx, cy, cz = float(u), float(v), z_top
                axis = (0.0, 0.0, 1.0)
            out.append({
                "feature": fid, "index": k,
                "center_mm": [round(cx, 6), round(cy, 6), round(cz, 6)],
                "axis": [float(a) for a in axis],
                "radii_mm": [round(r, 6) for r in radii],
                "kind": f.get("type") or "simple",
                "through": bool(f.get("through", True)),
            })
    return out


# ---------------------------------------------------------------------------
# 3. 编译入口
# ---------------------------------------------------------------------------

def expected_profile_curves(features: list, states: dict) -> tuple:
    """Analytic surface requirements for surviving cylindrical and toroidal arcs.

    Unsupported orientation/operation must remain unverified, never silently pass.
    These requirements check surface type, axis and radius; not trim coverage.
    """
    expected, unverified = [], []
    for feature in features:
        if feature.get('op') in ('cut_sweep', 'cut_revolve', 'sweep', 'loft', 'shell', 'mirror', 'sheet_metal_base', 'shaft_undercut'):
            continue  # Complex sweep/loft/shell/mirror surfaces use explicit geometry checks.
        profile = feature.get("profile") or {}
        if profile.get("type") != "path" or not any(s["type"] == "arc" for s in profile["segments"]):
            continue
        fid = feature["id"]
        if feature["op"] == "revolve" and float(feature.get("angle", 360)) == 360 and not feature.get("on"):
            a, b = _revolve_axis_points(feature)
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = math.hypot(dx, dy)
            nx, ny = dx / length, dy / length
            plane = feature.get("plane", "front")
            for index, arc in enumerate(paths.segments(profile)):
                if arc["type"] != "arc":
                    continue
                u, v = arc["center"]
                along = (u-a[0])*nx + (v-a[1])*ny
                major = abs((u-a[0])*ny - (v-a[1])*nx)
                minor = arc["radius"]
                if major <= minor:
                    if fid not in unverified:
                        unverified.append(fid)
                    continue
                center = refmod.datum_vector(plane, a[0]+along*nx, a[1]+along*ny)
                expected.append(dict(feature=fid, index=index, surface="torus", center_mm=center,
                                     axis=refmod.datum_vector(plane, nx, ny), major_radius_mm=major,
                                     minor_radius_mm=minor))
            continue
        if (feature["op"] not in ("extrude", "cut") or feature.get("draft_angle")
                or feature.get("tilt_angle") or (not feature.get("on")
                and (feature.get("plane", "front") not in ("front", "right", "top")
                     or (feature.get("plane") == "top" and feature["op"] != "extrude"
                         and not feature.get("from_plane"))))):
            unverified.append(fid)
            continue
        try:
            info = refmod.resolve_face(feature["on"], states) if feature.get("on") else None
        except (ValueError, KeyError):
            unverified.append(fid)
            continue
        for index, arc in enumerate(paths.segments(profile)):
            if arc["type"] != "arc":
                continue
            u, v = arc["center"]
            if info:
                center, axis = refmod.local_uv_to_model(info, u, v), info["normal"]
            elif feature.get("plane") == "right":
                offset = float(feature.get("start_offset") or 0)
                center = [offset, u, v] if feature.get("from_plane") else [offset, v, -u]
                axis = [1, 0, 0]
            elif feature.get("plane") == "top":
                center = [u, float(feature.get("start_offset") or 0),
                          v if feature.get("from_plane") else -v]
                axis = [0, 1, 0]
            else:
                center, axis = [u, v, float(feature.get("start_offset") or 0)], [0, 0, 1]
            expected.append({"feature": fid, "index": index, "center_mm": list(center),
                             "axis": list(axis), "radii_mm": [arc["radius"]]})
    return expected, unverified


def compile_plan(norm: dict, *, intent: dict | None = None) -> dict:
    """规范化指令 → 执行计划（含 L1 检查结果）。

    返回字段：
        order / meta / layers / seq / checkpoints / checkpoint_by_id
        issues / expected_bodies / expected_dims_mm / expected_holes
        ordered_features（仅供 builder 使用，报告里应剔除）
    """
    features = list(norm.get("features") or [])
    by_id, deps = _dep_graph(features)
    issues = []

    for key, ds in deps.items():
        for d in ds:
            if d not in by_id:
                issues.append(_issue("error", "L1", "DEP_MISSING",
                                     f"{key}: 依赖的特征 {d} 不存在", key))
    cycle = _find_cycle(deps)
    if cycle:
        issues.append(_issue("error", "L1", "DEP_CYCLE",
                             "特征依赖成环：" + " → ".join(cycle), cycle[0]))

    # 结构检查
    for f in features:
        fid = f.get("id")
        if f.get("on") and f["on"].get("target") not in by_id:
            issues.append(_issue("error", "L1", "REF_TARGET_MISSING",
                                 f"{fid}: 面引用目标 {f['on'].get('target')} 不存在",
                                 fid))
        if f.get("op") == "pattern":
            for sid in f.get("source") or []:
                if sid not in by_id:
                    issues.append(_issue("error", "L1", "PATTERN_SOURCE_MISSING",
                                         f"{fid}: 阵列种子 {sid} 不存在", fid))
        if f.get("op") in ("fillet", "chamfer"):
            tid = str(f.get("target") or "").split(".", 1)[0]
            if tid and tid not in by_id and tid != "base":
                issues.append(_issue(
                    "warning", "L1", "DETAIL_TARGET_MISSING",
                    f"{fid}: 目标特征 {tid} 不存在，执行时将回退到第一个实体",
                    fid))

    states = static_states(features)
    ub_all = union_bounds_mm(states)
    for f in features:
        fid = f.get("id")
        op = f.get("op")
        if op == "hole":
            _check_hole_positions(f, states, issues)
        elif op == "shell":
            for rf in f.get("open_faces") or []:
                try:
                    refmod.resolve_face(rf, states)
                except Exception as exc:
                    issues.append(_issue("error", "L1", "REF_UNRESOLVED",
                                         f"{fid}: 抽壳开口面无法解析（{exc}）", fid))
            for ft in f.get("face_thicknesses") or []:
                try:
                    refmod.resolve_face(ft["face"], states)
                except Exception as exc:
                    issues.append(_issue("error", "L1", "REF_UNRESOLVED",
                                         f"{fid}: 抽壳多厚度面无法解析（{exc}）", fid))
            if not f.get("outward") and ub_all:
                min_dim = min(ub_all[3] - ub_all[0], ub_all[4] - ub_all[1], ub_all[5] - ub_all[2])
                t = float(f.get("thickness") or 0.0)
                if min_dim > 0 and 2.0 * t >= min_dim - 1e-6:
                    issues.append(_issue(
                        "error", "L1", "SHELL_THICKNESS_EXCEEDS_BODY",
                        f"{fid}: 向内抽壳壁厚 {t:g} mm 过大（2×{t:g} ≥ 实体最小尺寸 {min_dim:.2f} mm），将导致自交失败",
                        fid,
                    ))
                for ft in f.get("face_thicknesses") or []:
                    tf = float(ft.get("thickness") or 0.0)
                    if min_dim > 0 and tf >= min_dim - 1e-6:
                        issues.append(_issue(
                            "error", "L1", "SHELL_THICKNESS_EXCEEDS_BODY",
                            f"{fid}: 多厚度面壁厚 {tf:g} mm 过大（≥ 实体最小尺寸 {min_dim:.2f} mm）",
                            fid,
                        ))
        elif op == "mirror":
            for sid in f.get("source") or []:
                if sid not in by_id:
                    issues.append(_issue("error", "L1", "MIRROR_SOURCE_MISSING",
                                         f"{fid}: 镜像源特征 {sid} 不存在", fid))
            mp = f.get("mirror_plane")
            if isinstance(mp, dict):
                try:
                    refmod.resolve_face(mp, states)
                except Exception as exc:
                    issues.append(_issue("error", "L1", "REF_UNRESOLVED",
                                         f"{fid}: 镜像基准面引用无法解析（{exc}）", fid))
        elif op == "rib":
            if not layering.body_states_of(states):
                issues.append(_issue("error", "L1", "RIB_NO_BASE_BODY",
                                     f"{fid}: 加强筋需要依附在已有实体壁面上，请先建立主体特征", fid))
        elif op == "helix":
            sec = f.get("section") or {}
            pitch = float(f.get("pitch") or 0.0)
            revs_h = float(f.get("revolutions") or 0.0)
            diam_h = float(f.get("diameter") or 0.0)
            taper_h = float(f.get("taper_angle") or 0.0)
            if sec.get("type") == "circle":
                sec_h = float(sec.get("diameter") or 0.0)
                sec_min_dr = -sec_h * 0.5
            elif sec.get("type") == "rect":
                sec_h = float(sec.get("h") or 0.0)
                sec_min_dr = float(sec.get("cx") or 0.0) - float(sec.get("w") or 0.0) * 0.5
            elif sec.get("type") == "polygon" and sec.get("points"):
                as_vals = [float(p[1]) for p in sec["points"]]
                sec_h = max(as_vals) - min(as_vals)
                sec_min_dr = min(float(p[0]) for p in sec["points"])
            else:
                sec_h = 0.0
                sec_min_dr = 0.0
            if pitch > 0 and sec_h >= pitch - 1e-4:
                issues.append(_issue(
                    "error", "L1", "HELIX_SELF_INTERSECTION",
                    f"{fid}: 螺旋截面轴向高度 {sec_h:g} mm ≥ 螺距 {pitch:g} mm，相邻圈自交，无法扫掠",
                    fid,
                ))
            # S10 taper end-radius & axis-crossing L1 guard
            r_start_h = diam_h * 0.5
            r_end_h = r_start_h + (pitch * revs_h) * math.tan(math.radians(taper_h))
            if r_end_h <= 0.2 or (min(r_start_h, r_end_h) + sec_min_dr) <= 0.05:
                issues.append(_issue(
                    "error", "L1", "HELIX_TAPER_AXIS_CROSSING",
                    f"{fid}: 螺旋末端半径 {r_end_h:.3f} mm 或截面内侧 {min(r_start_h, r_end_h) + sec_min_dr:.3f} mm 越过旋转轴心（请减小负锥角或截面内伸量）",
                    fid,
                ))
            if str(f.get("mode") or "add").lower() == "cut" and not layering.body_states_of(states):
                issues.append(_issue("error", "L1", "HELIX_NO_BASE_BODY",
                                     f"{fid}: 螺旋切除需要先建立被切削的圆柱/实体主体", fid))
        elif op == "angled":
            if str(f.get("mode") or "extrude").lower() == "cut" and not layering.body_states_of(states):
                issues.append(_issue("error", "L1", "ANGLED_CUT_NO_BASE_BODY",
                                     f"{fid}: 斜基准面切除需要先建立主体实体", fid))
    curves, unverified_curves = expected_profile_curves(features, states)

    ordered, meta = layering.plan_execution_order(features)
    cut_envelopes = datum_cut_envelopes(ordered, issues)

    # R12.2 + v1.7.1: L1 multi-body merge continuity audit via complete connected-component graph!
    # Evaluates full graph connectivity across ALL additive features so bridging features declared after
    # two end bosses (e.g., BIG_END + SMALL_END + SHANK_BEAM) never trigger false DISJOINT_MERGED_BODY,
    # while genuinely floating/disconnected `merge: true` solids are still caught deterministically.
    additive_ops = {"extrude", "revolve", "sphere", "sweep", "loft", "mirror", "angled", "sheet_metal_base", "import_step"}
    additive_nodes: list[dict[str, Any]] = []
    for f in ordered:
        op_m = str(f.get("op") or "").lower()
        if op_m not in additive_ops:
            continue
        if op_m == "angled" and str(f.get("mode") or "extrude").lower() == "cut":
            continue
        if op_m == "import_step" and str(f.get("mode") or "add").lower() != "add":
            continue
        fid_m = str(f.get("id") or "")
        st_m = states.get(fid_m)
        if not st_m or not st_m.get("bounds"):
            continue
        b_m = st_m["bounds"]
        box_m = (float(b_m[0]), float(b_m[1]), float(st_m["z0"]), float(b_m[2]), float(b_m[3]), float(st_m["z1"]))
        on_ref = f.get("on")
        on_target = str(on_ref.get("target") or "") if isinstance(on_ref, dict) else (str(on_ref).split(".", 1)[0] if isinstance(on_ref, str) else "")
        additive_nodes.append({
            "id": fid_m,
            "box": box_m,
            "merge": bool(f.get("merge", True)),
            "has_on": bool(on_ref),
            "on_target": on_target,
        })

    if len(additive_nodes) >= 2:
        n_nodes = len(additive_nodes)
        parent = list(range(n_nodes))

        def _uf_find(x: int) -> int:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def _uf_union(a: int, b: int) -> None:
            ra, rb = _uf_find(a), _uf_find(b)
            if ra != rb:
                parent[rb] = ra

        idx_by_id = {nd["id"]: idx for idx, nd in enumerate(additive_nodes)}
        for i in range(n_nodes):
            bi = additive_nodes[i]["box"]
            tgt = additive_nodes[i]["on_target"]
            if tgt and tgt in idx_by_id:
                _uf_union(i, idx_by_id[tgt])
            for j in range(i + 1, n_nodes):
                bj = additive_nodes[j]["box"]
                if all(min(bi[k + 3], bj[k + 3]) >= max(bi[k], bj[k]) - 0.15 for k in range(3)):
                    _uf_union(i, j)

        for idx in range(1, n_nodes):
            nd = additive_nodes[idx]
            if not nd["merge"] or nd["has_on"]:
                continue
            r_cur = _uf_find(idx)
            connected_to_earlier = any(_uf_find(prev_i) == r_cur for prev_i in range(idx))
            if not connected_to_earlier:
                box_m = nd["box"]
                prev_ids = [additive_nodes[p]["id"] for p in range(idx)]
                issues.append(_issue(
                    "error", "L1", "DISJOINT_MERGED_BODY",
                    f"{nd['id']}: 声明了 merge=true（期望合并为单实体），但其世界包围盒 "
                    f"X=[{box_m[0]:g},{box_m[3]:g}], Y=[{box_m[1]:g},{box_m[4]:g}], Z=[{box_m[2]:g},{box_m[5]:g}] "
                    f"与前置实体 {prev_ids} 在完整特征连通图中存在悬空断层互不接触；请修正 start_offset、草图轮廓坐标或增加桥接特征使两者真实贴合/重合。",
                    nd["id"],
                ))

    order = [str(f.get("id")) for f in ordered]
    seq = {fid: i for i, fid in enumerate(order)}
    layers = {str(f.get("id")): layering.feature_layer(f, by_id) for f in features}

    checkpoints = []
    for layer, label in LAYER_LABELS.items():
        ids = [fid for fid in order if layers.get(fid) == layer]
        if ids:
            checkpoints.append({"label": label, "layer": layer, "after": ids[-1]})
    if order:
        checkpoints.append({"label": "final", "layer": 5, "after": order[-1]})
    # A pattern may share its seed's layer. Preserve the successful prefix before
    # risky detail operations as well as ordinary layer boundaries.
    for index,feature in enumerate(ordered):
        if index and feature['op'] in ('pattern','fillet','chamfer','shell','mirror','rib','helix','angled'):
            previous=order[index-1]
            if not any(cp['after']==previous for cp in checkpoints):
                checkpoints.append({'label':'before_'+feature['id'],'layer':layers[previous],'after':previous})
    checkpoint_by_id = {}
    for cp in checkpoints:
        checkpoint_by_id.setdefault(cp["after"], cp)

    ub = union_bounds_mm(states)
    expected_dims = None
    if ub:
        expected_dims = (round(ub[3] - ub[0], 6), round(ub[4] - ub[1], 6),
                         round(ub[5] - ub[2], 6))

    plan = {
        "order": order,
        "meta": meta,
        "layers": layers,
        "seq": seq,
        "checkpoints": checkpoints,
        "checkpoint_by_id": checkpoint_by_id,
        "issues": issues,
        "datum_cut_envelopes": cut_envelopes,
        "expected_bodies": intent_ir.expected_body_count(features),
        "expected_dims_mm": list(expected_dims) if expected_dims else None,
        "expected_holes": _expected_holes(features, states),
        "expected_curves": curves,
        "expected_sweep_checks": {f['id']:f['verification_checks'] for f in features if f['op']=='cut_sweep'},
        "expected_revolve_cut_checks": {f['id']:f['verification_checks'] for f in features if f['op']=='cut_revolve'},
        "expected_tilted_cut_checks": {f['id']:f['verification_checks'] for f in features if f['op']=='cut' and f.get('tilt_angle')},
        "requirements_id": norm.get("requirements_id"),
        "unverified_curve_features": unverified_curves,
        "ordered_features": ordered,
    }
    return plan


def plan_errors(plan: dict) -> list:
    return [i for i in plan.get("issues") or [] if i.get("severity") == "error"]


def public_plan(plan: dict) -> dict:
    """去掉不可序列化/过大的执行期字段，供报告与落盘。"""
    return {k: v for k, v in plan.items() if k != "ordered_features"}
