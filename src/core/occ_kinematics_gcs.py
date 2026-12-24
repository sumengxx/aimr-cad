# -*- coding: utf-8 -*-
"""3D Rigid-Body Closed-Loop Geometric Constraint Solver (3D GCS) via SciPy (Breakthrough 4).

Solves arbitrary 3D multi-body closed-loop mechanisms in SE(3) (position + Rodrigues rotation vector,
zero gimbal lock, zero SolidWorks COM):
  - Supported constraints:
      * `fixed`            : Locks a rigid body to ground at a specified pose.
      * `revolute`         : 3D hinge (coincident anchor points + aligned rotation axes + optional driver angle).
      * `prismatic`        : 3D linear slide (anchor on rail line + aligned orientation + optional driver stroke).
      * `spherical`        : 3D ball-and-socket joint (3D coincident anchor points, spatial linkages).
      * `point_distance`   : Fixed 3D distance between two body-local anchor points.
      * `plane_coincident` : Point on plane + aligned plane normals.
      * `gear_ratio`       : Coupled rotation phase/ratio between two shafts (supports non-integer & negative ratios).
  - Branch-continuous homotopy continuation with linear predictor prevents mirror-branch flipping
    over full 360° cycles and honestly reports unreachable / dead-center stations (`converged=False`).
  - Outputs exact world poses (`pos_mm`, `rotvec_rad`, `mat4_col` for WebGL, `mat4_row` for OCC)
    plus relative delta transforms `rel_mat4_col` relative to station 0.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

_ANG_WEIGHT = 50.0  # 1 rad angular error weighted equivalent to 50 mm translation


# ---------------------------------------------------------------------------
# SE(3) Rodrigues & Homogeneous Matrix Math (Zero Gimbal Lock)
# ---------------------------------------------------------------------------

def _unit_vec(v: Any, default: tuple[float, float, float] = (0.0, 0.0, 1.0)) -> np.ndarray:
    arr = np.asarray(v if v is not None else default, dtype=np.float64).reshape(3)
    n = float(np.linalg.norm(arr))
    if not math.isfinite(n) or n < 1e-12:
        return np.asarray(default, dtype=np.float64)
    return arr / n


def _ortho_basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    u = _unit_vec(axis)
    ref = np.array([1.0, 0.0, 0.0], dtype=np.float64) if abs(u[0]) < 0.85 else np.array([0.0, 1.0, 0.0], dtype=np.float64)
    v1 = np.cross(u, ref)
    v1 /= float(np.linalg.norm(v1))
    v2 = np.cross(u, v1)
    return v1, v2, u


def rodrigues_to_mat3(rotvec: np.ndarray) -> np.ndarray:
    """Convert 3D Rodrigues rotation vector (rad) to exact 3x3 rotation matrix in SO(3)."""
    w = np.asarray(rotvec, dtype=np.float64).reshape(3)
    theta = float(np.linalg.norm(w))
    if theta < 1e-10:
        wx, wy, wz = w
        return np.array([
            [1.0, -wz, wy],
            [wz, 1.0, -wx],
            [-wy, wx, 1.0],
        ], dtype=np.float64)
    k = w / theta
    kx, ky, kz = k
    K = np.array([
        [0.0, -kz, ky],
        [kz, 0.0, -kx],
        [-ky, kx, 0.0],
    ], dtype=np.float64)
    return np.eye(3, dtype=np.float64) + math.sin(theta) * K + (1.0 - math.cos(theta)) * (K @ K)


def euler_deg_to_rotvec(rot_deg: list[float] | tuple[float, float, float]) -> np.ndarray:
    """Convert XYZ intrinsic/extrinsic Euler angles (deg) matching OCC Rz @ Ry @ Rx into Rodrigues vector."""
    rx, ry, rz = [math.radians(float(a)) for a in rot_deg]
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    Rx = np.array([[1, 0, 0], [0, cx, -sx], [0, sx, cx]], dtype=np.float64)
    Ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]], dtype=np.float64)
    Rz = np.array([[cz, -sz, 0], [sz, cz, 0], [0, 0, 1]], dtype=np.float64)
    return mat3_to_rodrigues(Rz @ Ry @ Rx)


def mat3_to_rodrigues(R: np.ndarray) -> np.ndarray:
    """Convert 3x3 rotation matrix in SO(3) to Rodrigues vector (rad)."""
    tr = float(np.trace(R))
    cos_t = max(-1.0, min(1.0, 0.5 * (tr - 1.0)))
    theta = math.acos(cos_t)
    if theta < 1e-9:
        return np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64) * 0.5
    if abs(math.pi - theta) < 1e-5:
        # Near pi: extract unit axis from diagonal
        diag = np.maximum(0.0, (np.diag(R) + 1.0) * 0.5)
        ax = np.sqrt(diag)
        if ax[0] >= ax[1] and ax[0] >= ax[2]:
            ax[1] = math.copysign(ax[1], R[0, 1] + R[1, 0])
            ax[2] = math.copysign(ax[2], R[0, 2] + R[2, 0])
        elif ax[1] >= ax[0] and ax[1] >= ax[2]:
            ax[0] = math.copysign(ax[0], R[0, 1] + R[1, 0])
            ax[2] = math.copysign(ax[2], R[1, 2] + R[2, 1])
        else:
            ax[0] = math.copysign(ax[0], R[0, 2] + R[2, 0])
            ax[1] = math.copysign(ax[1], R[1, 2] + R[2, 1])
        n = float(np.linalg.norm(ax)) or 1.0
        return (ax / n) * theta
    s = 0.5 / math.sin(theta)
    return np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]], dtype=np.float64) * (s * theta)


def pose_to_mat4(pos: np.ndarray, R: np.ndarray) -> np.ndarray:
    T = np.eye(4, dtype=np.float64)
    T[:3, :3] = R
    T[:3, 3] = pos
    return T


def mat4_inv(T: np.ndarray) -> np.ndarray:
    R = T[:3, :3]
    p = T[:3, 3]
    inv = np.eye(4, dtype=np.float64)
    inv[:3, :3] = R.T
    inv[:3, 3] = -(R.T @ p)
    return inv


def mat4_to_col_major_list(T: np.ndarray) -> list[float]:
    """Column-major 16-float list matching WebGL / OpenGL mat4 layout."""
    return [round(float(v), 6) for v in T.T.ravel()]


# ---------------------------------------------------------------------------
# Constraint Compilation & Residual Evaluation
# ---------------------------------------------------------------------------

def _normalize_bodies(bodies: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if not isinstance(bodies, list) or len(bodies) < 1:
        raise ValueError("机构定义至少需要 1 个刚体（bodies）。")
    norm: list[dict[str, Any]] = []
    idx_map: dict[str, int] = {}
    for i, raw in enumerate(bodies):
        if not isinstance(raw, dict):
            raise ValueError(f"bodies[{i}] 必须是对象。")
        bid = str(raw.get("id") or f"B{i + 1}").strip()
        if not bid or bid in idx_map:
            raise ValueError(f"刚体 id 重复或为空：{bid!r}")
        pos = np.asarray(raw.get("pos_mm") or [0.0, 0.0, 0.0], dtype=np.float64).reshape(3)
        if raw.get("rotvec_rad") is not None:
            rv = np.asarray(raw["rotvec_rad"], dtype=np.float64).reshape(3)
        elif raw.get("rot_deg") is not None:
            rv = euler_deg_to_rotvec(raw["rot_deg"])
        else:
            rv = np.zeros(3, dtype=np.float64)
        idx_map[bid] = len(norm)
        norm.append({
            "id": bid,
            "name": str(raw.get("name") or bid).strip(),
            "fixed": bool(raw.get("fixed", False)),
            "pos0": pos,
            "rv0": rv,
        })
    return norm, idx_map


def _normalize_constraints(
    constraints: list[dict[str, Any]],
    body_map: dict[str, int],
    bodies: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    valid_types = {"fixed", "revolute", "prismatic", "spherical", "point_distance", "plane_coincident", "gear_ratio"}
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(constraints or []):
        if not isinstance(raw, dict):
            raise ValueError(f"constraints[{i}] 必须是对象。")
        ctype = str(raw.get("type") or "").strip().lower()
        if ctype not in valid_types:
            raise ValueError(f"不支持的约束类型 {ctype!r}（可选：{', '.join(sorted(valid_types))}）")
        cid = str(raw.get("id") or f"C{i + 1}").strip()

        if ctype == "fixed":
            ba = str(raw.get("body") or raw.get("body_a") or "").strip()
            if ba not in body_map:
                raise ValueError(f"fixed 约束 {cid} 引用了未知刚体：{ba!r}")
            bodies[body_map[ba]]["fixed"] = True
            if raw.get("pos_mm") is not None:
                bodies[body_map[ba]]["pos0"] = np.asarray(raw["pos_mm"], dtype=np.float64).reshape(3)
            if raw.get("rot_deg") is not None:
                bodies[body_map[ba]]["rv0"] = euler_deg_to_rotvec(raw["rot_deg"])
            continue

        ba = str(raw.get("body_a") or "").strip()
        bb = str(raw.get("body_b") or "").strip()
        if ba not in body_map or bb not in body_map:
            raise ValueError(f"约束 {cid} ({ctype}) 引用了未知刚体：body_a={ba!r}, body_b={bb!r}")
        if ba == bb:
            raise ValueError(f"约束 {cid} 的 body_a 与 body_b 不能相同：{ba!r}")

        rec: dict[str, Any] = {
            "id": cid,
            "type": ctype,
            "ia": body_map[ba],
            "ib": body_map[bb],
            "body_a": ba,
            "body_b": bb,
        }
        if ctype == "revolute":
            ax_a = _unit_vec(raw.get("axis_a") or raw.get("axis") or [0, 0, 1])
            ax_b = _unit_vec(raw.get("axis_b") or raw.get("axis") or [0, 0, 1])
            v1_b, v2_b, _ = _ortho_basis(ax_b)
            ref_a = _unit_vec(raw.get("ref_a"), tuple(_ortho_basis(ax_a)[0]))
            # Ensure ref_a is orthogonal to ax_a
            ref_a = ref_a - float(np.dot(ref_a, ax_a)) * ax_a
            ref_a = _unit_vec(ref_a, tuple(_ortho_basis(ax_a)[0]))
            ref_b = _unit_vec(raw.get("ref_b"), tuple(v1_b))
            ref_b = ref_b - float(np.dot(ref_b, ax_b)) * ax_b
            ref_b = _unit_vec(ref_b, tuple(v1_b))
            rec.update({
                "anchor_a": np.asarray(raw.get("anchor_a") or [0, 0, 0], dtype=np.float64).reshape(3),
                "anchor_b": np.asarray(raw.get("anchor_b") or [0, 0, 0], dtype=np.float64).reshape(3),
                "axis_a": ax_a,
                "axis_b": ax_b,
                "v1_b": v1_b,
                "v2_b": v2_b,
                "ref_a": ref_a,
                "ref_b": ref_b,
                "driver_angle_deg": float(raw["driver_angle_deg"]) if raw.get("driver_angle_deg") is not None else None,
            })
        elif ctype == "prismatic":
            ax_a = _unit_vec(raw.get("axis_a") or raw.get("axis") or [1, 0, 0])
            ax_b = _unit_vec(raw.get("axis_b") or raw.get("axis") or [1, 0, 0])
            v1_a, v2_a, _ = _ortho_basis(ax_a)
            ref_a = _unit_vec(raw.get("ref_a"), tuple(v1_a))
            ref_a = _unit_vec(ref_a - float(np.dot(ref_a, ax_a)) * ax_a, tuple(v1_a))
            v1_b, _, _ = _ortho_basis(ax_b)
            ref_b = _unit_vec(raw.get("ref_b"), tuple(v1_b))
            ref_b = _unit_vec(ref_b - float(np.dot(ref_b, ax_b)) * ax_b, tuple(v1_b))
            rec.update({
                "anchor_a": np.asarray(raw.get("anchor_a") or [0, 0, 0], dtype=np.float64).reshape(3),
                "anchor_b": np.asarray(raw.get("anchor_b") or [0, 0, 0], dtype=np.float64).reshape(3),
                "axis_a": ax_a,
                "axis_b": ax_b,
                "v1_a": v1_a,
                "v2_a": v2_a,
                "ref_a": ref_a,
                "ref_b": ref_b,
                "driver_stroke_mm": float(raw["driver_stroke_mm"]) if raw.get("driver_stroke_mm") is not None else None,
            })
        elif ctype == "spherical":
            rec.update({
                "anchor_a": np.asarray(raw.get("anchor_a") or [0, 0, 0], dtype=np.float64).reshape(3),
                "anchor_b": np.asarray(raw.get("anchor_b") or [0, 0, 0], dtype=np.float64).reshape(3),
            })
        elif ctype == "point_distance":
            dist = float(raw.get("distance_mm", 0.0))
            if not math.isfinite(dist) or dist <= 0.0:
                raise ValueError(f"point_distance 约束 {cid} 的 distance_mm 必须为正数：{dist!r}")
            rec.update({
                "anchor_a": np.asarray(raw.get("anchor_a") or [0, 0, 0], dtype=np.float64).reshape(3),
                "anchor_b": np.asarray(raw.get("anchor_b") or [0, 0, 0], dtype=np.float64).reshape(3),
                "distance_mm": dist,
            })
        elif ctype == "plane_coincident":
            na = _unit_vec(raw.get("normal_a") or raw.get("normal") or [0, 0, 1])
            nb = _unit_vec(raw.get("normal_b") or raw.get("normal") or [0, 0, 1])
            v1_a, v2_a, _ = _ortho_basis(na)
            rec.update({
                "anchor_a": np.asarray(raw.get("anchor_a") or [0, 0, 0], dtype=np.float64).reshape(3),
                "anchor_b": np.asarray(raw.get("anchor_b") or [0, 0, 0], dtype=np.float64).reshape(3),
                "normal_a": na,
                "normal_b": nb,
                "v1_a": v1_a,
                "v2_a": v2_a,
                "offset_mm": float(raw.get("offset_mm") or 0.0),
            })
        elif ctype == "gear_ratio":
            ax_a = _unit_vec(raw.get("axis_a") or raw.get("axis") or [0, 0, 1])
            ax_b = _unit_vec(raw.get("axis_b") or raw.get("axis") or [0, 0, 1])
            ref_a = _unit_vec(raw.get("ref_a"), tuple(_ortho_basis(ax_a)[0]))
            ref_a = _unit_vec(ref_a - float(np.dot(ref_a, ax_a)) * ax_a, tuple(_ortho_basis(ax_a)[0]))
            ref_b = _unit_vec(raw.get("ref_b"), tuple(_ortho_basis(ax_b)[0]))
            ref_b = _unit_vec(ref_b - float(np.dot(ref_b, ax_b)) * ax_b, tuple(_ortho_basis(ax_b)[0]))
            ratio = float(raw.get("ratio", -1.0))
            if not math.isfinite(ratio) or abs(ratio) < 1e-6:
                raise ValueError(f"gear_ratio 约束 {cid} 的 ratio 不能为零：{ratio!r}")
            rec.update({
                "axis_a": ax_a,
                "axis_b": ax_b,
                "ref_a": ref_a,
                "ref_b": ref_b,
                "ratio": ratio,
                "phase_deg": float(raw.get("phase_deg") or 0.0),
                # Reference world axes & initial zero-directions computed from carrier/ground
                "world_axis_a": ax_a,
                "world_axis_b": ax_b,
                "world_ref_a0": ref_a,
                "world_ref_b0": ref_b,
            })
        out.append(rec)
    return out


def _unpack_poses(
    q: np.ndarray,
    bodies: list[dict[str, Any]],
    free_slots: dict[int, int],
) -> tuple[list[np.ndarray], list[np.ndarray], list[np.ndarray]]:
    positions: list[np.ndarray] = []
    rotmats: list[np.ndarray] = []
    rotvecs: list[np.ndarray] = []
    for idx, b in enumerate(bodies):
        slot = free_slots.get(idx)
        if slot is None:
            p = b["pos0"]
            rv = b["rv0"]
        else:
            p = q[slot:slot + 3]
            rv = q[slot + 3:slot + 6]
        positions.append(p)
        rotvecs.append(rv)
        rotmats.append(rodrigues_to_mat3(rv))
    return positions, rotmats, rotvecs


def _measure_signed_angle_rad(u_cur: np.ndarray, u_ref0: np.ndarray, axis_w: np.ndarray) -> float:
    u_perp = np.cross(axis_w, u_ref0)
    return math.atan2(float(np.dot(u_cur, u_perp)), float(np.dot(u_cur, u_ref0)))


def _unwrap_angle(raw_rad: float, prev_unwrapped: float | None) -> float:
    if prev_unwrapped is None:
        return raw_rad
    diff = raw_rad - prev_unwrapped
    while diff > math.pi:
        diff -= 2.0 * math.pi
    while diff < -math.pi:
        diff += 2.0 * math.pi
    return prev_unwrapped + diff


def _evaluate_residuals(
    q: np.ndarray,
    bodies: list[dict[str, Any]],
    free_slots: dict[int, int],
    constraints: list[dict[str, Any]],
    driver_override: dict[str, float] | None = None,
    gear_angle_hints: dict[str, float] | None = None,
) -> tuple[np.ndarray, float, float]:
    """Compute weighted residual vector plus physical (max_pos_err_mm, max_ang_err_deg)."""
    positions, rotmats, _ = _unpack_poses(q, bodies, free_slots)
    res: list[float] = []
    max_pos_err = 0.0
    max_ang_err_deg = 0.0
    drv = driver_override or {}
    hints = gear_angle_hints or {}

    for c in constraints:
        ctype = c["type"]
        ia, ib = c["ia"], c["ib"]
        pa, Ra = positions[ia], rotmats[ia]
        pb, Rb = positions[ib], rotmats[ib]

        if ctype == "revolute":
            wa = pa + Ra @ c["anchor_a"]
            wb = pb + Rb @ c["anchor_b"]
            dp = wa - wb
            res.extend([dp[0], dp[1], dp[2]])
            max_pos_err = max(max_pos_err, float(np.linalg.norm(dp)))

            ua = Ra @ c["axis_a"]
            v1b = Rb @ c["v1_b"]
            v2b = Rb @ c["v2_b"]
            ub = Rb @ c["axis_b"]
            e1 = float(np.dot(ua, v1b))
            e2 = float(np.dot(ua, v2b))
            res.extend([_ANG_WEIGHT * e1, _ANG_WEIGHT * e2])
            ang_rad = math.acos(max(-1.0, min(1.0, float(np.dot(ua, ub)))))
            max_ang_err_deg = max(max_ang_err_deg, math.degrees(ang_rad))

            ang_deg = drv.get(c["id"], c["driver_angle_deg"])
            if ang_deg is not None:
                th = math.radians(float(ang_deg))
                ra_w = Ra @ c["ref_a"]
                target_b = math.cos(th) * ra_w + math.sin(th) * np.cross(ua, ra_w)
                rb_w = Rb @ c["ref_b"]
                diff_v = rb_w - target_b
                res.extend([_ANG_WEIGHT * diff_v[0], _ANG_WEIGHT * diff_v[1], _ANG_WEIGHT * diff_v[2]])
                d_ang = math.acos(max(-1.0, min(1.0, float(np.dot(rb_w, target_b)))))
                max_ang_err_deg = max(max_ang_err_deg, math.degrees(d_ang))

        elif ctype == "prismatic":
            wa = pa + Ra @ c["anchor_a"]
            wb = pb + Rb @ c["anchor_b"]
            dp = wb - wa
            v1a = Ra @ c["v1_a"]
            v2a = Ra @ c["v2_a"]
            ua = Ra @ c["axis_a"]
            e_p1 = float(np.dot(dp, v1a))
            e_p2 = float(np.dot(dp, v2a))
            res.extend([e_p1, e_p2])
            max_pos_err = max(max_pos_err, math.hypot(e_p1, e_p2))

            # Full parallel orientation lock (axis + ref_a)
            ub = Rb @ c["axis_b"]
            ra_w = Ra @ c["ref_a"]
            rb_w = Rb @ c["ref_b"]
            du = ub - ua
            dr = rb_w - ra_w
            res.extend([_ANG_WEIGHT * du[0], _ANG_WEIGHT * du[1], _ANG_WEIGHT * du[2]])
            res.extend([_ANG_WEIGHT * dr[0], _ANG_WEIGHT * dr[1], _ANG_WEIGHT * dr[2]])
            a1 = math.acos(max(-1.0, min(1.0, float(np.dot(ua, ub)))))
            a2 = math.acos(max(-1.0, min(1.0, float(np.dot(ra_w, rb_w)))))
            max_ang_err_deg = max(max_ang_err_deg, math.degrees(max(a1, a2)))

            stroke = drv.get(c["id"], c["driver_stroke_mm"])
            if stroke is not None:
                e_s = float(np.dot(dp, ua)) - float(stroke)
                res.append(e_s)
                max_pos_err = max(max_pos_err, abs(e_s))

        elif ctype == "spherical":
            wa = pa + Ra @ c["anchor_a"]
            wb = pb + Rb @ c["anchor_b"]
            dp = wa - wb
            res.extend([dp[0], dp[1], dp[2]])
            max_pos_err = max(max_pos_err, float(np.linalg.norm(dp)))

        elif ctype == "point_distance":
            wa = pa + Ra @ c["anchor_a"]
            wb = pb + Rb @ c["anchor_b"]
            d = float(np.linalg.norm(wa - wb))
            e_d = d - c["distance_mm"]
            res.append(e_d)
            max_pos_err = max(max_pos_err, abs(e_d))

        elif ctype == "plane_coincident":
            wa = pa + Ra @ c["anchor_a"]
            wb = pb + Rb @ c["anchor_b"]
            na = Ra @ c["normal_a"]
            nb = Rb @ c["normal_b"]
            v1a = Ra @ c["v1_a"]
            v2a = Ra @ c["v2_a"]
            e_n = float(np.dot(wb - wa, na)) - c["offset_mm"]
            res.append(e_n)
            max_pos_err = max(max_pos_err, abs(e_n))
            e_a1 = float(np.dot(nb, v1a))
            e_a2 = float(np.dot(nb, v2a))
            res.extend([_ANG_WEIGHT * e_a1, _ANG_WEIGHT * e_a2])
            a_err = math.acos(max(-1.0, min(1.0, float(np.dot(na, nb)))))
            max_ang_err_deg = max(max_ang_err_deg, math.degrees(a_err))

        elif ctype == "gear_ratio":
            ra_w = Ra @ c["ref_a"]
            ax_a = c["world_axis_a"]
            raw_th_a = _measure_signed_angle_rad(ra_w, c["world_ref_a0"], ax_a)
            th_a = _unwrap_angle(raw_th_a, hints.get(c["id"]))
            th_b_target = math.radians(c["phase_deg"]) + c["ratio"] * th_a
            ax_b = c["world_axis_b"]
            r0_b = c["world_ref_b0"]
            target_b = math.cos(th_b_target) * r0_b + math.sin(th_b_target) * np.cross(ax_b, r0_b)
            rb_w = Rb @ c["ref_b"]
            diff_g = rb_w - target_b
            res.extend([_ANG_WEIGHT * diff_g[0], _ANG_WEIGHT * diff_g[1], _ANG_WEIGHT * diff_g[2]])
            g_err = math.acos(max(-1.0, min(1.0, float(np.dot(rb_w, target_b)))))
            max_ang_err_deg = max(max_ang_err_deg, math.degrees(g_err))

    return np.asarray(res, dtype=np.float64), max_pos_err, max_ang_err_deg


def solve_mechanism_trajectory(
    bodies: list[dict[str, Any]],
    constraints: list[dict[str, Any]],
    *,
    driver: dict[str, Any] | None = None,
    pos_tol_mm: float = 0.02,
    ang_tol_deg: float = 0.05,
) -> dict[str, Any]:
    """Solve a 3D closed-loop mechanism over a single pose or a full continuous driver sweep.

    Args:
        bodies: List of `{id, name?, fixed?, pos_mm?, rot_deg?}`.
        constraints: List of 3D constraints (`fixed`/`revolute`/`prismatic`/`spherical`/`point_distance`/`plane_coincident`/`gear_ratio`).
        driver: Optional sweep spec `{constraint_id, start, end, steps}` (angle in deg for revolute, stroke in mm for prismatic).
    """
    from scipy.optimize import least_squares  # type: ignore

    norm_bodies, body_map = _normalize_bodies(bodies)
    norm_cons = _normalize_constraints(constraints, body_map, norm_bodies)

    free_indices = [i for i, b in enumerate(norm_bodies) if not b["fixed"]]
    free_slots = {b_idx: 6 * k for k, b_idx in enumerate(free_indices)}
    q0 = np.zeros(6 * len(free_indices), dtype=np.float64)
    for b_idx, slot in free_slots.items():
        q0[slot:slot + 3] = norm_bodies[b_idx]["pos0"]
        q0[slot + 3:slot + 6] = norm_bodies[b_idx]["rv0"]

    # Build sweep values
    driver_cid = None
    driver_unit = "deg"
    sweep_vals: list[float | None] = [None]
    if isinstance(driver, dict) and driver.get("constraint_id"):
        driver_cid = str(driver["constraint_id"]).strip()
        target_c = next((c for c in norm_cons if c["id"] == driver_cid), None)
        if target_c is None:
            raise ValueError(f"驱动约束 {driver_cid!r} 不存在于 constraints 中。")
        if target_c["type"] not in ("revolute", "prismatic"):
            raise ValueError(f"驱动约束仅支持 revolute 或 prismatic，收到 {target_c['type']!r}。")
        driver_unit = "deg" if target_c["type"] == "revolute" else "mm"
        start_v = float(driver.get("start", 0.0))
        end_v = float(driver.get("end", 360.0 if driver_unit == "deg" else 50.0))
        steps = max(2, min(73, int(driver.get("steps", 25))))
        sweep_vals = [start_v + (end_v - start_v) * (k / (steps - 1)) for k in range(steps)]

    stations: list[dict[str, Any]] = []
    q_prev: np.ndarray | None = None
    q_prev2: np.ndarray | None = None
    gear_hints: dict[str, float] = {}
    ref_mats: dict[str, np.ndarray] | None = None

    for s_idx, drv_val in enumerate(sweep_vals):
        drv_override = {driver_cid: drv_val} if (driver_cid is not None and drv_val is not None) else {}
        if len(free_indices) == 0:
            q_sol = q0.copy()
            _, p_err, a_err = _evaluate_residuals(q_sol, norm_bodies, free_slots, norm_cons, drv_override, gear_hints)
        else:
            if q_prev is None:
                q_init = q0.copy()
            elif q_prev2 is not None:
                # Linear predictor keeps closed-loop solver locked on the continuous kinematic branch!
                q_init = q_prev + 0.85 * (q_prev - q_prev2)
            else:
                q_init = q_prev.copy()

            def _fun(qv: np.ndarray) -> np.ndarray:
                r, _, _ = _evaluate_residuals(qv, norm_bodies, free_slots, norm_cons, drv_override, gear_hints)
                return r

            opt = least_squares(_fun, q_init, method="lm" if len(_fun(q_init)) >= len(q_init) else "trf", xtol=1e-10, ftol=1e-10, gtol=1e-10, max_nfev=400)
            q_sol = opt.x
            _, p_err, a_err = _evaluate_residuals(q_sol, norm_bodies, free_slots, norm_cons, drv_override, gear_hints)

            # If linear predictor didn't converge, retry from un-extrapolated q_prev & gentle perturbation
            if (p_err > pos_tol_mm or a_err > ang_tol_deg) and q_prev is not None:
                opt2 = least_squares(_fun, q_prev, method="trf", xtol=1e-10, ftol=1e-10, gtol=1e-10, max_nfev=500)
                _, p2, a2 = _evaluate_residuals(opt2.x, norm_bodies, free_slots, norm_cons, drv_override, gear_hints)
                if (p2 + a2) < (p_err + a_err):
                    q_sol, p_err, a_err = opt2.x, p2, a2

        converged = (p_err <= pos_tol_mm) and (a_err <= ang_tol_deg)
        positions, rotmats, rotvecs = _unpack_poses(q_sol, norm_bodies, free_slots)

        if converged:
            q_prev2 = q_prev.copy() if q_prev is not None else None
            q_prev = q_sol.copy()
            # Update continuous unwrapped gear input angles for smooth multi-revolution coupling
            for c in norm_cons:
                if c["type"] == "gear_ratio":
                    ra_w = rotmats[c["ia"]] @ c["ref_a"]
                    raw_th = _measure_signed_angle_rad(ra_w, c["world_ref_a0"], c["world_axis_a"])
                    gear_hints[c["id"]] = _unwrap_angle(raw_th, gear_hints.get(c["id"]))

        world_mats: dict[str, np.ndarray] = {}
        body_poses: dict[str, dict[str, Any]] = {}
        for idx, b in enumerate(norm_bodies):
            T = pose_to_mat4(positions[idx], rotmats[idx])
            world_mats[b["id"]] = T
        if ref_mats is None:
            ref_mats = {bid: T.copy() for bid, T in world_mats.items()}

        for idx, b in enumerate(norm_bodies):
            bid = b["id"]
            T = world_mats[bid]
            T_rel = T @ mat4_inv(ref_mats[bid])
            rv = rotvecs[idx]
            ang_deg = math.degrees(float(np.linalg.norm(rv)))
            body_poses[bid] = {
                "pos_mm": [round(float(v), 4) for v in positions[idx]],
                "rotvec_rad": [round(float(v), 6) for v in rv],
                "angle_deg": round(ang_deg, 4),
                "mat4_col": mat4_to_col_major_list(T),
                "rel_mat4_col": mat4_to_col_major_list(T_rel),
            }

        frac = s_idx / max(1, len(sweep_vals) - 1) if len(sweep_vals) > 1 else 0.0
        stations.append({
            "station": s_idx,
            "fraction": round(frac, 4),
            "driver_value": round(float(drv_val), 4) if drv_val is not None else 0.0,
            "driver_unit": driver_unit,
            "converged": converged,
            "max_pos_err_mm": round(p_err, 6),
            "max_ang_err_deg": round(a_err, 6),
            "poses": body_poses,
        })

    unreachable = [st["station"] for st in stations if not st["converged"]]
    all_conv = len(unreachable) == 0
    return {
        "ok": True,
        "engine": "aimr_3d_gcs_scipy_v4.8",
        "sw_solver_calls": 0,
        "body_count": len(norm_bodies),
        "free_body_count": len(free_indices),
        "constraint_count": len(norm_cons),
        "driver_constraint_id": driver_cid,
        "driver_unit": driver_unit,
        "station_count": len(stations),
        "all_converged": all_conv,
        "converged_count": len(stations) - len(unreachable),
        "unreachable_stations": unreachable,
        "max_pos_err_mm": round(max(st["max_pos_err_mm"] for st in stations), 6),
        "max_ang_err_deg": round(max(st["max_ang_err_deg"] for st in stations), 6),
        "status": "SOLVED_ALL_STATIONS" if all_conv else "KINEMATIC_UNREACHABLE",
        "stations": stations,
    }
