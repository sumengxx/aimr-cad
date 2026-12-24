"""Deterministic, zero-COM L1 autofix engine for Schema v2 feature trees.

Repairs common LLM schema-shape mistakes, path zero-length/collinear/arc-center
drifts, revolve axis mismatches, multi-plane datum cut dispatch errors, and
reversed datum-cut directions while preserving every explicit drawing dimension
and logging every change in an auditable list.
"""

from __future__ import annotations

from copy import deepcopy
import math
from typing import Any

from core import compiler, profile_geometry as paths, references as refmod, schema
from core.schema import SchemaError
from validation.engine import validate_compliance


def _is_num(val: Any) -> bool:
    return type(val) in (int, float) and math.isfinite(val)


def _rotate_profile_rz_to_right_uv(profile: dict[str, Any]) -> dict[str, Any]:
    """R12.1 Exact +90° isometric rotation (r, z) -> (u=-z, v=r) for revolving around global Z on right plane.

    On plane='right', `_plane_uv_to_world('right', u, v, 0) = (0, v, -u)`.
    Mapping (r, z) -> (-z, r) places the half-section at exact world (X=0, Y=r, Z=z) with det=+1
    (preserving arc `clockwise` orientation identically!).
    """
    p = deepcopy(profile)
    ptype = str(p.get("type") or "").lower()
    if ptype == "rect" and all(_is_num(p.get(k)) for k in ("x", "y", "w", "h")):
        r0, z0, rw, zh = float(p["x"]), float(p["y"]), float(p["w"]), float(p["h"])
        p["x"] = round(-(z0 + zh), 6)
        p["y"] = round(r0, 6)
        p["w"] = round(zh, 6)
        p["h"] = round(rw, 6)
    elif ptype == "circle" and _is_num(p.get("cx")) and _is_num(p.get("cy")):
        r_c, z_c = float(p["cx"]), float(p["cy"])
        p["cx"] = round(-z_c, 6)
        p["cy"] = round(r_c, 6)
    elif ptype == "polygon" and isinstance(p.get("points"), list):
        p["points"] = [
            [round(-float(pt[1]), 6), round(float(pt[0]), 6)]
            for pt in p["points"]
            if isinstance(pt, (list, tuple)) and len(pt) == 2 and all(_is_num(v) for v in pt)
        ]
    elif ptype == "path" and isinstance(p.get("start"), (list, tuple)) and len(p["start"]) == 2:
        p["start"] = [round(-float(p["start"][1]), 6), round(float(p["start"][0]), 6)]
        for seg in p.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            if isinstance(seg.get("to"), (list, tuple)) and len(seg["to"]) == 2:
                seg["to"] = [round(-float(seg["to"][1]), 6), round(float(seg["to"][0]), 6)]
            if seg.get("type") == "arc" and isinstance(seg.get("center"), (list, tuple)) and len(seg["center"]) == 2:
                seg["center"] = [round(-float(seg["center"][1]), 6), round(float(seg["center"][0]), 6)]
    return p


def _negate_v_in_profile(profile: dict[str, Any]) -> dict[str, Any]:
    """Negate the second (v) coordinate of a 2D profile (e.g. top-plane extrude -> from_plane cut)."""
    p = deepcopy(profile)
    ptype = p.get("type")
    if ptype == "circle" and _is_num(p.get("cy")):
        p["cy"] = round(-float(p["cy"]), 6)
    elif ptype == "rect" and _is_num(p.get("y")) and _is_num(p.get("h")):
        p["y"] = round(-(float(p["y"]) + float(p["h"])), 6)
    elif ptype == "polygon" and isinstance(p.get("points"), list):
        p["points"] = [[pt[0], round(-float(pt[1]), 6)] for pt in p["points"] if isinstance(pt, (list, tuple)) and len(pt) == 2]
    elif ptype == "path" and isinstance(p.get("start"), (list, tuple)) and len(p["start"]) == 2:
        p["start"] = [p["start"][0], round(-float(p["start"][1]), 6)]
        for seg in p.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            if isinstance(seg.get("to"), (list, tuple)) and len(seg["to"]) == 2:
                seg["to"] = [seg["to"][0], round(-float(seg["to"][1]), 6)]
            if seg.get("type") == "arc":
                if isinstance(seg.get("center"), (list, tuple)) and len(seg["center"]) == 2:
                    seg["center"] = [seg["center"][0], round(-float(seg["center"][1]), 6)]
                if isinstance(seg.get("clockwise"), bool):
                    seg["clockwise"] = not seg["clockwise"]
    return p


def _project_arc_center(start: tuple[float, float], end: tuple[float, float],
                        center: tuple[float, float]) -> tuple[tuple[float, float] | None, float]:
    """Project a slightly drifted arc center orthogonally onto the chord perpendicular bisector."""
    chord = math.dist(start, end)
    if chord <= 1e-6:
        return None, float("inf")
    r1 = math.dist(start, center)
    r2 = math.dist(end, center)
    r_avg = 0.5 * (r1 + r2)
    if r_avg <= 1e-6:
        return None, float("inf")
    mx = 0.5 * (start[0] + end[0])
    my = 0.5 * (start[1] + end[1])
    ux = (end[0] - start[0]) / chord
    uy = (end[1] - start[1]) / chord
    nx, ny = -uy, ux
    h = (center[0] - mx) * nx + (center[1] - my) * ny
    cx = mx + h * nx
    cy = my + h * ny
    shift = math.dist(center, (cx, cy))
    r_new = math.dist(start, (cx, cy))
    if r_new <= 1e-4:
        return None, float("inf")
    # Only snap small/moderate center drift; large topology errors must stay visible for AI repair.
    if shift <= max(1.0, 0.25 * r_avg):
        return (round(cx, 10), round(cy, 10)), shift
    return None, shift


def _heal_cusp_arcs(p: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Flip accidental 180° inward ears or 270° Pac-Man corner arcs whose entry & exit both form sharp reversals."""
    if p.get("tangent_joins"):
        return p, 0
    try:
        norm = paths.normalize_path(p)
    except Exception:
        return p, 0
    parts = list(paths.segments(norm))
    n = len(parts)
    if n < 3:
        return p, 0

    cand = deepcopy(p)
    flipped = 0
    for i, seg in enumerate(parts):
        if seg["type"] != "arc":
            continue
        if abs(seg["sweep"]) < math.pi - 1e-4:
            continue
        prev_seg = parts[(i - 1) % n]
        next_seg = parts[(i + 1) % n]
        t_prev = paths._tangent(prev_seg, at_end=True)
        t_in = paths._tangent(seg, at_end=False)
        t_out = paths._tangent(seg, at_end=True)
        t_next = paths._tangent(next_seg, at_end=False)
        dot_in = t_prev[0] * t_in[0] + t_prev[1] * t_in[1]
        dot_out = t_out[0] * t_next[0] + t_out[1] * t_next[1]
        # Both junctions bend sharply backwards (>120° cusp) -> flipping clockwise flips both tangents forward (>+0.5)
        if dot_in < -0.5 and dot_out < -0.5:
            trial = deepcopy(cand)
            trial["segments"][i]["clockwise"] = not trial["segments"][i]["clockwise"]
            try:
                tnorm = paths.normalize_path(trial)
                tparts = list(paths.segments(tnorm))
                t_in2 = paths._tangent(tparts[i], at_end=False)
                t_out2 = paths._tangent(tparts[i], at_end=True)
                dot_in2 = t_prev[0] * t_in2[0] + t_prev[1] * t_in2[1]
                dot_out2 = t_out2[0] * t_next[0] + t_out2[1] * t_next[1]
                if dot_in2 > 0.5 and dot_out2 > 0.5:
                    cand = trial
                    flipped += 1
            except Exception:
                pass
    return cand, flipped


def _rescue_flipped_arcs(p: dict[str, Any]) -> tuple[dict[str, Any] | None, int]:
    """If a path self-intersects, try flipping arc clockwise flags (min flips, max area)."""
    if p.get("tangent_joins"):
        return None, 0
    start = p.get("start")
    segs = p.get("segments")
    if not (isinstance(start, (list, tuple)) and len(start) == 2 and all(_is_num(v) for v in start)):
        return None, 0
    if not isinstance(segs, list) or len(segs) < 2:
        return None, 0

    arc_indices = [
        i for i, seg in enumerate(segs)
        if isinstance(seg, dict) and seg.get("type") == "arc" and isinstance(seg.get("clockwise"), bool)
    ]
    if not arc_indices or len(arc_indices) > 5:
        return None, 0

    # Try flipping 1 arc, then 2 arcs, ... up to min(len(arc_indices), 3); pick largest valid area per flip count.
    from itertools import combinations
    for k in range(1, min(len(arc_indices), 3) + 1):
        best_cand = None
        best_area = -1.0
        for combo in combinations(arc_indices, k):
            cand = deepcopy(p)
            for idx in combo:
                cand["segments"][idx]["clockwise"] = not cand["segments"][idx]["clockwise"]
            valid = None
            try:
                norm = paths.normalize_path(cand)
                valid = (cand, abs(paths.signed_area(norm)))
            except Exception:
                collapsed, ok = _collapse_collinear_loop(cand)
                if ok and collapsed is not None:
                    try:
                        norm = paths.normalize_path(collapsed)
                        valid = (collapsed, abs(paths.signed_area(norm)))
                    except Exception:
                        valid = None
            if valid is not None and valid[1] > best_area:
                best_cand, best_area = valid
        if best_cand is not None:
            return best_cand, k
    return None, 0


def _collapse_collinear_loop(p: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Eliminate zero-length, forward-collinear, and backtracking overlap line pairs in a closed path."""
    if p.get("tangent_joins"):
        return None, False
    start = p.get("start")
    segs = p.get("segments")
    if not (isinstance(start, (list, tuple)) and len(start) == 2 and all(_is_num(v) for v in start)):
        return None, False
    if not isinstance(segs, list) or len(segs) < 2:
        return None, False

    loop: list[dict[str, Any]] = []
    cur = [float(start[0]), float(start[1])]
    for raw in segs:
        if not isinstance(raw, dict):
            return None, False
        stype = raw.get("type")
        to = raw.get("to")
        if stype not in ("line", "arc") or not (isinstance(to, (list, tuple)) and len(to) == 2 and all(_is_num(v) for v in to)):
            return None, False
        end = [float(to[0]), float(to[1])]
        item: dict[str, Any] = {"type": stype, "start": cur, "end": end}
        if stype == "arc":
            item["center"] = raw.get("center")
            item["clockwise"] = raw.get("clockwise")
        loop.append(item)
        cur = end

    if math.dist(cur, loop[0]["start"]) > 1e-4:
        return None, False

    changed = False
    for _ in range(len(loop) * 3 + 4):
        did_step = False
        # 1. Remove zero-length segments
        for i, seg in enumerate(loop):
            if math.dist(seg["start"], seg["end"]) <= 1e-5:
                nxt = loop[(i + 1) % len(loop)]
                nxt["start"] = seg["start"]
                loop.pop(i)
                changed = True
                did_step = True
                break
        if did_step:
            if len(loop) < 2:
                return None, False
            continue

        # 2. Merge adjacent forward-collinear or backtracking-collinear line segments (including wrap-around)
        n = len(loop)
        for i in range(n):
            j = (i + 1) % n
            a, b = loop[i], loop[j]
            if a["type"] != "line" or b["type"] != "line":
                continue
            la = math.dist(a["start"], a["end"])
            lb = math.dist(b["start"], b["end"])
            if la <= 1e-6 or lb <= 1e-6:
                continue
            ux1, uy1 = (a["end"][0] - a["start"][0]) / la, (a["end"][1] - a["start"][1]) / la
            ux2, uy2 = (b["end"][0] - b["start"][0]) / lb, (b["end"][1] - b["start"][1]) / lb
            dot = ux1 * ux2 + uy1 * uy2
            if abs(dot) >= 1.0 - 1e-6:
                new_start = a["start"]
                new_end = b["end"]
                if math.dist(new_start, new_end) <= 1e-5:
                    # Exact cancellation (A -> P -> A)
                    hi, lo = max(i, j), min(i, j)
                    loop.pop(hi)
                    loop.pop(lo)
                else:
                    merged = {"type": "line", "start": new_start, "end": new_end}
                    if j == 0:
                        loop[i] = merged
                        loop.pop(0)
                    else:
                        loop[i] = merged
                        loop.pop(j)
                changed = True
                did_step = True
                break
        if not did_step or len(loop) < 2:
            break

    if not changed or len(loop) < 2:
        return None, False

    candidate: dict[str, Any] = {
        "type": "path",
        "start": [round(loop[0]["start"][0], 6), round(loop[0]["start"][1], 6)],
        "segments": [],
    }
    for seg in loop:
        out_seg: dict[str, Any] = {
            "type": seg["type"],
            "to": [round(seg["end"][0], 6), round(seg["end"][1], 6)],
        }
        if seg["type"] == "arc":
            out_seg["center"] = seg["center"]
            out_seg["clockwise"] = seg["clockwise"]
        candidate["segments"].append(out_seg)
    try:
        paths.normalize_path(candidate)
    except Exception:
        return None, False
    return candidate, True


def _normalize_profile_shape(profile: Any, fid: str, fixes: list[str]) -> Any:
    if not isinstance(profile, dict):
        return profile
    p = profile
    ptype = p.get("type")
    if ptype == "rounded_polygon":
        try:
            compiled = paths.rounded_polygon_to_path(p)
            fixes.append(f"{fid}: 解析 rounded_polygon 轮廓并自动求解精确圆角切点与圆心")
            return compiled
        except Exception:
            return p
    if ptype == "tangent_hull":
        try:
            compiled = paths.tangent_hull_to_path(p)
            fixes.append(f"{fid}: 解析 tangent_hull 双圆外公切轮廓并生成闭合 path")
            return compiled
        except Exception:
            return p
    if ptype == "rect" and {"x1", "y1", "x2", "y2"} <= p.keys() and "w" not in p:
        if all(_is_num(p[k]) for k in ("x1", "y1", "x2", "y2")):
            x1, y1, x2, y2 = float(p.pop("x1")), float(p.pop("y1")), float(p.pop("x2")), float(p.pop("y2"))
            p["x"], p["y"] = min(x1, x2), min(y1, y2)
            p["w"], p["h"] = round(abs(x2 - x1), 6), round(abs(y2 - y1), 6)
            fixes.append(f"{fid}: 将 v1 风格矩形 (x1,y1,x2,y2) 规范化为 v2 (x,y,w,h)")
    elif ptype == "rect" and {"x0", "y0", "x1", "y1"} <= p.keys() and "w" not in p:
        if all(_is_num(p[k]) for k in ("x0", "y0", "x1", "y1")):
            x0, y0, x1, y1 = float(p.pop("x0")), float(p.pop("y0")), float(p.pop("x1")), float(p.pop("y1"))
            p["x"], p["y"] = min(x0, x1), min(y0, y1)
            p["w"], p["h"] = round(abs(x1 - x0), 6), round(abs(y1 - y0), 6)
            fixes.append(f"{fid}: 将矩形 (x0,y0,x1,y1) 规范化为 v2 (x,y,w,h)")
    elif ptype == "circle":
        if "cx" not in p and _is_num(p.get("x")):
            p["cx"] = float(p.pop("x"))
            fixes.append(f"{fid}: circle 字段 x 规范化为 cx")
        if "cy" not in p and _is_num(p.get("y")):
            p["cy"] = float(p.pop("y"))
            fixes.append(f"{fid}: circle 字段 y 规范化为 cy")
        if "cx" not in p and "cy" not in p and isinstance(p.get("center"), (list, tuple)) and len(p["center"]) == 2 and all(_is_num(v) for v in p["center"]):
            c = p.pop("center")
            p["cx"], p["cy"] = float(c[0]), float(c[1])
            fixes.append(f"{fid}: circle 字段 center 规范化为 cx/cy")
        if "r" not in p:
            if _is_num(p.get("radius")):
                p["r"] = float(p.pop("radius"))
                fixes.append(f"{fid}: circle 字段 radius 规范化为 r")
            elif _is_num(p.get("diameter")):
                p["r"] = round(float(p.pop("diameter")) / 2.0, 6)
                fixes.append(f"{fid}: circle 字段 diameter 规范化为 r={p['r']}")
            elif _is_num(p.get("d")):
                p["r"] = round(float(p.pop("d")) / 2.0, 6)
                fixes.append(f"{fid}: circle 字段 d 规范化为 r={p['r']}")
    elif ptype == "path" and isinstance(p.get("segments"), list) and p["segments"]:
        segs = p["segments"]
        if "start" not in p and isinstance(segs[0], dict) and isinstance(segs[0].get("from"), (list, tuple)):
            p["start"] = list(segs[0]["from"])
            for seg in segs:
                if isinstance(seg, dict) and "from" in seg:
                    seg.pop("from", None)
            fixes.append(f"{fid}: 将 path 段内 from 提升为顶层 start")
        ccw_fixed = False
        kind_fixed = False
        for seg in segs:
            if isinstance(seg, dict):
                if "type" not in seg and "kind" in seg:
                    seg["type"] = seg.pop("kind")
                    kind_fixed = True
                if seg.get("type") == "arc" and "ccw" in seg and "clockwise" not in seg:
                    seg["clockwise"] = not bool(seg.pop("ccw"))
                    ccw_fixed = True
        if kind_fixed:
            fixes.append(f"{fid}: 将 path 段字段 kind 规范化为 type")
        if ccw_fixed:
            fixes.append(f"{fid}: 将 path 圆弧字段 ccw 转换为 clockwise")

        # Drop zero-length consecutive segments, solve radius-only arcs, & snap near-miss arc centers
        start = p.get("start")
        if isinstance(start, (list, tuple)) and len(start) == 2 and all(_is_num(v) for v in start):
            cur = (float(start[0]), float(start[1]))
            cleaned: list[Any] = []
            dropped_zero = 0
            snapped_arcs = 0
            solved_radius_arcs = 0
            for seg in segs:
                if not isinstance(seg, dict):
                    cleaned.append(seg)
                    continue
                to = seg.get("to")
                if not (isinstance(to, (list, tuple)) and len(to) == 2 and all(_is_num(v) for v in to)):
                    cleaned.append(seg)
                    continue
                end = (float(to[0]), float(to[1]))
                if math.dist(cur, end) <= 1e-5:
                    dropped_zero += 1
                    continue
                if seg.get("type") == "arc":
                    center = seg.get("center")
                    has_radius = _is_num(seg.get("radius")) and float(seg["radius"]) > 0
                    cw_val = seg.get("clockwise")
                    if not isinstance(cw_val, bool):
                        side = str(seg.get("side") or "").strip().lower()
                        if side == "left":
                            cw_val = True
                        elif side == "right":
                            cw_val = False
                    if isinstance(center, (list, tuple)) and len(center) == 2 and all(_is_num(v) for v in center):
                        c_pt = (float(center[0]), float(center[1]))
                        r1 = math.dist(cur, c_pt)
                        r2 = math.dist(end, c_pt)
                        if r1 <= 1e-6 or abs(r1 - r2) > max(1e-6, r1 * 1e-9):
                            if has_radius and isinstance(cw_val, bool):
                                try:
                                    solved = paths._solve_arc_center_from_radius(
                                        [cur[0], cur[1]], [end[0], end[1]], float(seg["radius"]),
                                        cw_val, bool(seg.get("large_arc", False)),
                                    )
                                    seg["center"] = [round(solved[0], 10), round(solved[1], 10)]
                                    seg["clockwise"] = cw_val
                                    solved_radius_arcs += 1
                                except Exception:
                                    snapped, _shift = _project_arc_center(cur, end, c_pt)
                                    if snapped is not None:
                                        seg["center"] = [snapped[0], snapped[1]]
                                        snapped_arcs += 1
                            else:
                                snapped, _shift = _project_arc_center(cur, end, c_pt)
                                if snapped is not None:
                                    seg["center"] = [snapped[0], snapped[1]]
                                    snapped_arcs += 1
                    elif has_radius and isinstance(cw_val, bool):
                        try:
                            solved = paths._solve_arc_center_from_radius(
                                [cur[0], cur[1]], [end[0], end[1]], float(seg["radius"]),
                                cw_val, bool(seg.get("large_arc", False)),
                            )
                            seg["center"] = [round(solved[0], 10), round(solved[1], 10)]
                            seg["clockwise"] = cw_val
                            solved_radius_arcs += 1
                        except Exception:
                            pass
                cleaned.append(seg)
                cur = end
            if dropped_zero and not p.get("tangent_joins"):
                p["segments"] = cleaned
                segs = cleaned
                fixes.append(f"{fid}: 删除 {dropped_zero} 条零长度 path 段")
            if solved_radius_arcs:
                fixes.append(f"{fid}: 按半径 radius 解析求解 {solved_radius_arcs} 处圆弧精确圆心")
            if snapped_arcs:
                fixes.append(f"{fid}: 将 {snapped_arcs} 处轻微偏差圆弧圆心正交投影至弦中垂线（端点等半径）")

        last_to = segs[-1].get("to") if segs and isinstance(segs[-1], dict) else None
        if (isinstance(start, (list, tuple)) and len(start) == 2
                and isinstance(last_to, (list, tuple)) and len(last_to) == 2
                and all(_is_num(v) for v in (*start, *last_to))):
            if math.hypot(float(last_to[0]) - float(start[0]), float(last_to[1]) - float(start[1])) > 1e-4:
                segs.append({"type": "line", "to": [float(start[0]), float(start[1])]})
                fixes.append(f"{fid}: 闭合未首尾相连的 path 轮廓")

        # If path still fails normalization (e.g. collinear retracing or inverted arc clockwise), try geometric rescues
        try:
            paths.normalize_path(p)
        except Exception:
            collapsed, ok = _collapse_collinear_loop(p)
            if ok and collapsed is not None:
                p = collapsed
                fixes.append(f"{fid}: 消除 path 轮廓共线折返重叠段并重建闭合回路")
            else:
                healed = paths.heal_inverted_path_arcs(p)
                if healed is not None:
                    p = healed
                    fixes.append(f"{fid}: 自动翻转反向优弧(>180°)的 clockwise 方向并重建无自交闭合回路")
                else:
                    rescued, n_flip = _rescue_flipped_arcs(p)
                    if rescued is not None and n_flip > 0:
                        p = rescued
                        fixes.append(f"{fid}: 翻转 {n_flip} 处导致自交的圆弧方向(clockwise)并重建无自交闭合回路")

        # Even if valid without self-intersection, heal 270° Pac-Man corner arcs that form 180° cusps at both ends
        p, n_cusp = _heal_cusp_arcs(p)
        if n_cusp > 0:
            fixes.append(f"{fid}: 修正 {n_cusp} 处反向尖角/内凹优弧为平滑外凸圆弧(clockwise)")
    return p


def _axis_contact_lengths(profile: dict[str, Any]) -> tuple[float, float]:
    """Return total straight boundary length lying on y=0 (x-axis) vs x=0 (y-axis)."""
    on_x = 0.0
    on_y = 0.0
    pts: list[tuple[float, float]] = []
    ptype = profile.get("type")
    if ptype == "rect" and all(_is_num(profile.get(k)) for k in ("x", "y", "w", "h")):
        x, y, w, h = float(profile["x"]), float(profile["y"]), float(profile["w"]), float(profile["h"])
        pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
        edges = list(zip(pts, pts[1:] + pts[:1]))
    elif ptype == "polygon" and isinstance(profile.get("points"), list):
        pts = [(float(p[0]), float(p[1])) for p in profile["points"]
               if isinstance(p, (list, tuple)) and len(p) == 2 and all(_is_num(v) for v in p)]
        edges = list(zip(pts, pts[1:] + pts[:1])) if len(pts) >= 2 else []
    elif ptype == "path" and isinstance(profile.get("start"), (list, tuple)) and len(profile["start"]) == 2:
        cur = (float(profile["start"][0]), float(profile["start"][1]))
        edges = []
        for seg in profile.get("segments") or []:
            if not isinstance(seg, dict):
                continue
            to = seg.get("to")
            if not (isinstance(to, (list, tuple)) and len(to) == 2 and all(_is_num(v) for v in to)):
                continue
            nxt = (float(to[0]), float(to[1]))
            if seg.get("type") == "line":
                edges.append((cur, nxt))
            cur = nxt
    else:
        edges = []

    for (ax, ay), (bx, by) in edges:
        if abs(ay) <= 1e-4 and abs(by) <= 1e-4:
            on_x += abs(bx - ax)
        if abs(ax) <= 1e-4 and abs(bx) <= 1e-4:
            on_y += abs(by - ay)
    return on_x, on_y


def _axis_side_ok(profile: dict[str, Any], axis_kind: str) -> bool:
    """Return True if all profile points lie strictly on one side of the x or y axis (non-crossing, non-degenerate)."""
    try:
        norm_p = paths.normalize_path(profile) if profile.get("type") == "path" else profile
        pts = (paths.extrema_points(norm_p, [(0.0, 1.0)] if axis_kind == "x" else [(-1.0, 0.0)])
               if norm_p.get("type") == "path" else refmod.profile_points_mm(norm_p))
    except Exception:
        return False
    if not pts:
        return False
    vals = [p[1] for p in pts] if axis_kind == "x" else [p[0] for p in pts]
    if max(abs(v) for v in vals) < 1e-4:
        return False
    return not (min(vals) < -1e-4 and max(vals) > 1e-4)


def _normalize_feature_shapes(instr: dict[str, Any], fixes: list[str]) -> None:
    feats = instr.get("features")
    if not isinstance(feats, list):
        return
    # Strip unsupported decorative/annotation-only thread ops (nominal diameter is already in parent revolve/extrude)
    decorative_ops = {"cosmetic_thread", "external_thread", "internal_thread", "thread", "thread_cosmetic", "annotation"}
    cleaned: list[Any] = []
    for ft in feats:
        if isinstance(ft, dict) and str(ft.get("op") or "").strip().lower() in decorative_ops:
            fid = str(ft.get("id") or "T")
            fixes.append(f"{fid}: 移除 Schema v2 不支持的装饰性特征 op={ft.get('op')}（螺纹名义圆柱已由主特征保留）")
            continue
        cleaned.append(ft)
    if len(cleaned) != len(feats):
        instr["features"] = cleaned
        feats = cleaned
    used_ids: set[str] = set()
    prefix_map = {"extrude": "F", "cut": "C", "hole": "H", "fillet": "R", "chamfer": "CH",
                  "pattern": "P", "revolve": "REV", "sphere": "S",
                  "shell": "SH", "mirror": "M", "sweep": "SW", "loft": "LF",
                  "rib": "RB", "helix": "HX", "angled": "AG"}
    for idx, ft in enumerate(feats):
        if not isinstance(ft, dict):
            continue
        op = str(ft.get("op") or "")
        fid = str(ft.get("id") or "").strip()
        if not fid or fid in used_ids:
            pref = prefix_map.get(op, "X")
            n = idx + 1
            while f"{pref}{n}" in used_ids:
                n += 1
            new_id = f"{pref}{n}"
            fixes.append(f"features[{idx}]: 补全/去重特征 ID → {new_id}")
            ft["id"] = new_id
            fid = new_id
        used_ids.add(fid)

        if "profile" not in ft and isinstance(ft.get("sketch"), dict):
            ft["profile"] = ft.pop("sketch")
            fixes.append(f"{fid}: 字段 sketch 规范化为 profile")
        if "profile" in ft:
            ft["profile"] = _normalize_profile_shape(ft["profile"], fid, fixes)

        if isinstance(ft.get("plane"), str):
            p_map = {"xy": "front", "xz": "top", "yz": "right", "前视基准面": "front", "上视基准面": "top", "右视基准面": "right"}
            pk = ft["plane"].strip().lower()
            if pk in p_map and ft["plane"] != p_map[pk]:
                old_p = ft["plane"]
                ft["plane"] = p_map[pk]
                fixes.append(f"{fid}: plane '{old_p}' 规范化为 '{ft['plane']}'")

        if op == "hole":
            if "diameter_mm" in ft and "diameter" not in ft:
                ft["diameter"] = ft.pop("diameter_mm")
                fixes.append(f"{fid}: 字段 diameter_mm 规范化为 diameter")
            if "diameter" not in ft and "spec" not in ft:
                for r_key in ("radius", "r"):
                    if _is_num(ft.get(r_key)) and float(ft[r_key]) > 0:
                        ft["diameter"] = round(float(ft.pop(r_key)) * 2.0, 6)
                        fixes.append(f"{fid}: hole 字段 {r_key} 规范化为 diameter={ft['diameter']}")
                        break
            for p_alias in ("pos", "position", "center"):
                if p_alias in ft and "positions" not in ft and isinstance(ft[p_alias], (list, tuple)):
                    pos = ft.pop(p_alias)
                    if len(pos) == 2 and all(_is_num(v) for v in pos):
                        ft["positions"] = [list(pos)]
                        fixes.append(f"{fid}: 单孔 {p_alias} 规范化为 positions")
                        break
            if isinstance(ft.get("positions"), (list, tuple)) and len(ft["positions"]) == 2 and all(_is_num(v) for v in ft["positions"]):
                ft["positions"] = [[float(ft["positions"][0]), float(ft["positions"][1])]]
                fixes.append(f"{fid}: 单点数组 positions=[x,y] 规范化为二维数组 [[x,y]]")
            if "through_all" in ft and "through" not in ft:
                ft["through"] = bool(ft.pop("through_all"))
                fixes.append(f"{fid}: through_all 规范化为 through")
            if bool(ft.get("through")) and not ft.get("on") and _is_num(ft.get("start_offset")) and float(ft["start_offset"]) < 0:
                ft["start_offset"] = 0
                fixes.append(f"{fid}: 贯穿通孔 start_offset 负值自动归零")
        elif op == "cut":
            if "through_all" in ft and "through" not in ft:
                ft["through"] = bool(ft.pop("through_all"))
                fixes.append(f"{fid}: through_all 规范化为 through")
            if "merge" in ft:
                ft.pop("merge", None)
                fixes.append(f"{fid}: 移除 cut 特征上无效字段 merge")
        elif op == "shell":
            if "thickness" not in ft:
                for alias in ("wall_thickness", "wall", "t"):
                    if alias in ft:
                        ft["thickness"] = ft.pop(alias)
                        fixes.append(f"{fid}: 字段 {alias} 规范化为 thickness")
                        break
            if "open_faces" not in ft:
                for alias in ("faces", "remove_faces", "faces_to_remove"):
                    if alias in ft:
                        ft["open_faces"] = ft.pop(alias)
                        fixes.append(f"{fid}: 字段 {alias} 规范化为 open_faces")
                        break
            if isinstance(ft.get("open_faces"), (str, dict)):
                ft["open_faces"] = [ft["open_faces"]]
                fixes.append(f"{fid}: 单项 open_faces 规范化为数组")
        elif op == "mirror":
            if "mirror_plane" not in ft and "plane" in ft:
                ft["mirror_plane"] = ft.pop("plane")
                fixes.append(f"{fid}: mirror 的 plane 字段规范化为 mirror_plane")
            if "plane_offset" not in ft and "offset" in ft:
                ft["plane_offset"] = ft.pop("offset")
                fixes.append(f"{fid}: mirror 的 offset 字段规范化为 plane_offset")
            if "mirror_body" not in ft and "body" in ft:
                ft["mirror_body"] = bool(ft.pop("body"))
                fixes.append(f"{fid}: mirror 的 body 字段规范化为 mirror_body")
            if isinstance(ft.get("source"), str) and ft["source"].strip():
                ft["source"] = [ft["source"].strip()]
                fixes.append(f"{fid}: 单项 source 规范化为数组")
        elif op == "loft":
            if isinstance(ft.get("sections"), list):
                for s_idx, sec in enumerate(ft["sections"]):
                    if not isinstance(sec, dict):
                        continue
                    if "offset" not in sec:
                        for alias in ("z", "y", "x", "height", "dist"):
                            if alias in sec and _is_num(sec[alias]):
                                sec["offset"] = sec.pop(alias)
                                fixes.append(f"{fid}.sections[{s_idx}]: {alias} 规范化为 offset")
                                break
                    if "profile" not in sec and isinstance(sec.get("sketch"), dict):
                        sec["profile"] = sec.pop("sketch")
                        fixes.append(f"{fid}.sections[{s_idx}]: sketch 规范化为 profile")
                    if "profile" in sec:
                        sec["profile"] = _normalize_profile_shape(sec["profile"], f"{fid}.sections[{s_idx}]", fixes)
        elif op == "rib":
            if "thickness" not in ft:
                for alias in ("thickness_mm", "width", "t"):
                    if alias in ft:
                        ft["thickness"] = ft.pop(alias)
                        fixes.append(f"{fid}: rib 的 {alias} 字段规范化为 thickness")
                        break
            if "draft_angle" not in ft and "draft_deg" in ft:
                ft["draft_angle"] = ft.pop("draft_deg")
                fixes.append(f"{fid}: rib 的 draft_deg 字段规范化为 draft_angle")
            if "points" not in ft and isinstance(ft.get("profile"), dict) and isinstance(ft["profile"].get("points"), list):
                ft["points"] = ft.pop("profile")["points"]
                fixes.append(f"{fid}: rib 的 profile.points 规范化为 points")
        elif op == "helix":
            if "diameter" not in ft:
                for alias in ("coil_diameter", "mean_diameter", "pitch_diameter", "diameter_mm"):
                    if alias in ft:
                        ft["diameter"] = ft.pop(alias)
                        fixes.append(f"{fid}: helix 的 {alias} 规范化为 diameter")
                        break
                else:
                    if "radius" in ft and _is_num(ft["radius"]):
                        ft["diameter"] = float(ft.pop("radius")) * 2.0
                        fixes.append(f"{fid}: helix 的 radius 换算为 diameter")
            if "pitch" not in ft and "pitch_mm" in ft:
                ft["pitch"] = ft.pop("pitch_mm")
                fixes.append(f"{fid}: helix 的 pitch_mm 规范化为 pitch")
            if "revolutions" not in ft:
                for alias in ("turns", "num_turns", "coils"):
                    if alias in ft:
                        ft["revolutions"] = ft.pop(alias)
                        fixes.append(f"{fid}: helix 的 {alias} 规范化为 revolutions")
                        break
                else:
                    if _is_num(ft.get("height")) and _is_num(ft.get("pitch")) and float(ft["pitch"]) > 0:
                        ft["revolutions"] = round(float(ft.pop("height")) / float(ft["pitch"]), 4)
                        fixes.append(f"{fid}: helix 由 height/pitch 推算 revolutions={ft['revolutions']}")
            if "start_angle" not in ft and "start_angle_deg" in ft:
                ft["start_angle"] = ft.pop("start_angle_deg")
                fixes.append(f"{fid}: helix 的 start_angle_deg 规范化为 start_angle")
            if "taper_angle" not in ft and "taper_deg" in ft:
                ft["taper_angle"] = ft.pop("taper_deg")
                fixes.append(f"{fid}: helix 的 taper_deg 规范化为 taper_angle")
            if "section" not in ft:
                for alias in ("wire_diameter", "wire_d", "section_diameter"):
                    if alias in ft and _is_num(ft[alias]):
                        ft["section"] = {"type": "circle", "diameter": float(ft.pop(alias))}
                        fixes.append(f"{fid}: helix 的 {alias} 规范化为圆形截面 section")
                        break
        elif op == "angled":
            if "base_plane" not in ft and "plane" in ft:
                ft["base_plane"] = ft["plane"]
            if "plane_offset" not in ft and "offset" in ft:
                ft["plane_offset"] = ft.pop("offset")
                fixes.append(f"{fid}: angled 的 offset 规范化为 plane_offset")
            if "tilt_angle" not in ft:
                for alias in ("angle", "angle_deg", "tilt_deg"):
                    if alias in ft:
                        ft["tilt_angle"] = ft.pop(alias)
                        fixes.append(f"{fid}: angled 的 {alias} 规范化为 tilt_angle")
                        break
            if "through_all" in ft and "through" not in ft:
                ft["through"] = bool(ft.pop("through_all"))
                fixes.append(f"{fid}: angled 的 through_all 规范化为 through")
        elif op in ("sweep", "cut_sweep"):
            if op == "cut_sweep" and "merge" in ft:
                ft.pop("merge", None)
                fixes.append(f"{fid}: cut_sweep 移除非法 merge 字段")
            path = ft.get("path")
            if isinstance(path, dict) and isinstance(path.get("start"), (list, tuple)) and len(path["start"]) == 3:
                segs = path.get("segments")
                if isinstance(segs, list) and segs and isinstance(segs[0], dict) and segs[0].get("type") == "line":
                    to0 = segs[0].get("to")
                    if isinstance(to0, (list, tuple)) and len(to0) == 3 and all(_is_num(v) for v in (*path["start"], *to0)):
                        sx, sy, sz = (float(v) for v in path["start"])
                        dx, dy, dz = float(to0[0]) - sx, float(to0[1]) - sy, float(to0[2]) - sz
                        dlen = math.sqrt(dx * dx + dy * dy + dz * dz)
                        if dlen > 1e-6:
                            ux, uy, uz = abs(dx) / dlen, abs(dy) / dlen, abs(dz) / dlen
                            req_plane, ax_coord = None, None
                            if ux > 0.999:
                                req_plane, ax_coord = "right", sx
                            elif uy > 0.999:
                                req_plane, ax_coord = "top", sy
                            elif uz > 0.999:
                                req_plane, ax_coord = "front", sz
                            if req_plane is not None and abs(ax_coord) <= 1e-4:
                                cur_plane = str(ft.get("plane") or "front").casefold()
                                if cur_plane != req_plane:
                                    ft["plane"] = req_plane
                                    fixes.append(f"{fid}: {op} 路径首段垂直于 {req_plane} 基准面且起点在该面上，自动修正 plane → {req_plane}")
                                prof = ft.get("profile")
                                if isinstance(prof, dict) and prof.get("type") == "circle":
                                    # Map world start point onto datum plane sketch UV
                                    if req_plane == "front":
                                        u_exp, v_exp = sx, sy
                                    elif req_plane == "top":
                                        u_exp, v_exp = sx, -sz
                                    else:
                                        u_exp, v_exp = -sz, sy
                                    if _is_num(prof.get("cx")) and _is_num(prof.get("cy")):
                                        if abs(float(prof["cx"]) - u_exp) > 1e-3 or abs(float(prof["cy"]) - v_exp) > 1e-3:
                                            prof["cx"] = round(u_exp, 6)
                                            prof["cy"] = round(v_exp, 6)
                                            fixes.append(f"{fid}: {op} 圆截面圆心自动对齐至 {req_plane} 平面起点 ({u_exp:g}, {v_exp:g})")
        elif op in ("revolve", "cut_revolve"):
            if "plane" not in ft and not ft.get("on"):
                ft["plane"] = "front"
            if _is_num(ft.get("start_offset")) and float(ft["start_offset"]) != 0.0:
                ft["start_offset"] = 0
                fixes.append(f"{fid}: 回转特征轴线在基准面内，start_offset 归零")
            ax = ft.get("axis")
            ax_raw_kind = None
            if isinstance(ax, str):
                ax_raw_kind = ax.strip().lower()
            elif isinstance(ax, dict) and isinstance(ax.get("kind"), str):
                ax_raw_kind = ax["kind"].strip().lower()

            # R12.1: Support global Z-axis revolution cleanly across front/right/top planes!
            cur_pl = str(ft.get("plane") or "front").strip().lower()
            if ax_raw_kind == "z":
                if cur_pl == "right":
                    ft["axis"] = "x" if isinstance(ax, str) else {"kind": "x"}
                    ft["world_axis"] = "z"
                    fixes.append(f"{fid}: right 基准面全局 Z 回转轴规范化为草图轴 axis='x'")
                    ax = ft["axis"]
                elif cur_pl == "top":
                    ft["axis"] = "y" if isinstance(ax, str) else {"kind": "y"}
                    ft["world_axis"] = "z"
                    fixes.append(f"{fid}: top 基准面全局 Z 回转轴规范化为草图轴 axis='y'")
                    ax = ft["axis"]
                elif cur_pl == "front" and isinstance(ft.get("profile"), dict):
                    # Half-section written in (r, z) on front plane -> isometric +90° rotation onto right plane (u=-z, v=r) around Z!
                    cand_prof = _rotate_profile_rz_to_right_uv(ft["profile"])
                    if _axis_side_ok(cand_prof, "x"):
                        ft["plane"] = "right"
                        ft["profile"] = cand_prof
                        ft["axis"] = "x" if isinstance(ax, str) else {"kind": "x"}
                        ft["world_axis"] = "z"
                        fixes.append(f"{fid}: 全局 Z 轴回转半剖面 (r,z) 自动映射至 right 基准面 (u=-z,v=r) 绕 Z 轴回转")
                        ax = ft["axis"]

            ax_kind = None
            if isinstance(ax, str) and ax.strip().lower() in ("x", "y"):
                ax_kind = ax.strip().lower()
                if ax != ax_kind:
                    ft["axis"] = ax_kind
            elif isinstance(ax, dict) and str(ax.get("kind") or "").strip().lower() in ("x", "y"):
                ax_kind = str(ax["kind"]).strip().lower()
            if ax_kind and not ft.get("world_axis") and isinstance(ft.get("profile"), dict):
                other = "y" if ax_kind == "x" else "x"
                if not _axis_side_ok(ft["profile"], ax_kind) and _axis_side_ok(ft["profile"], other):
                    ft["axis"] = other if isinstance(ax, str) else {"kind": other}
                    fixes.append(f"{fid}: 回转轮廓跨越 {ax_kind} 轴但完全位于 {other} 轴一侧，自动修正 axis → {other}")
                elif _axis_side_ok(ft["profile"], other):
                    on_x, on_y = _axis_contact_lengths(ft["profile"])
                    try:
                        _pnorm = paths.normalize_path(ft["profile"]) if ft["profile"].get("type") == "path" else ft["profile"]
                        _ppts = refmod.profile_points_mm(_pnorm)
                    except Exception:
                        _ppts = []
                    min_abs_x = min((abs(pt[0]) for pt in _ppts), default=0.0)
                    min_abs_y = min((abs(pt[1]) for pt in _ppts), default=0.0)
                    x_span = (max(pt[0] for pt in _ppts) - min(pt[0] for pt in _ppts)) if _ppts else 0.0
                    y_span = (max(pt[1] for pt in _ppts) - min(pt[1] for pt in _ppts)) if _ppts else 0.0
                    # Do NOT flip a hollow vertical sleeve/ring standing on y=0 (min_abs_x > 1 and y_span >= x_span)!
                    if (ax_kind == "y" and on_y <= 1e-4 and on_x > 1.0
                            and on_x >= 0.8 * x_span and (min_abs_x <= 1.0 or x_span > y_span)):
                        ft["axis"] = "x" if isinstance(ax, str) else {"kind": "x"}
                        fixes.append(f"{fid}: 回转轮廓底边落在 y=0(X轴) 且未接触 Y轴，自动修正 axis → x")
                    elif (ax_kind == "x" and on_x <= 1e-4 and on_y > 1.0
                            and on_y >= 0.8 * y_span and (min_abs_y <= 1.0 or y_span > x_span)):
                        ft["axis"] = "y" if isinstance(ax, str) else {"kind": "y"}
                        fixes.append(f"{fid}: 回转轮廓底边落在 x=0(Y轴) 且未接触 X轴，自动修正 axis → y")

    # Convert unsupported top/right-plane `hole` (without `on`) into `from_plane: true` circle `cut`(s)
    # for BOTH simple and threaded holes (resolving tap drill diameter from spec when omitted).
    from validation.gb_data import tap_drill_diameter as _tap_drill
    expanded: list[dict[str, Any]] = []
    for ft in feats:
        hole_plane = str(ft.get("plane") or "").casefold() if isinstance(ft, dict) else ""
        if (isinstance(ft, dict) and ft.get("op") == "hole" and not ft.get("on")
                and hole_plane in ("top", "right")
                and str(ft.get("type") or "simple").casefold() in ("simple", "threaded")
                and isinstance(ft.get("positions"), list) and ft["positions"]):
            htype = str(ft.get("type") or "simple").casefold()
            dia = None
            if _is_num(ft.get("tap_drill")) and float(ft["tap_drill"]) > 0:
                dia = float(ft["tap_drill"])
            elif _is_num(ft.get("diameter")) and float(ft["diameter"]) > 0:
                dia = float(ft["diameter"])
            elif htype == "threaded" and isinstance(ft.get("spec"), str):
                td, _ = _tap_drill(ft["spec"])
                if td is not None:
                    dia = float(td)
            if dia is not None and dia > 0:
                fid = str(ft.get("id") or "H")
                radius = round(dia / 2.0, 4)
                through = bool(ft.get("through"))
                depth = ft.get("depth")
                start_off = float(ft.get("start_offset") or 0.0) if _is_num(ft.get("start_offset")) else 0.0
                valid_pts = [p for p in ft["positions"] if isinstance(p, (list, tuple)) and len(p) == 2 and all(_is_num(v) for v in p)]
                if valid_pts:
                    for k, (pu, pv) in enumerate(valid_pts, 1):
                        cid = fid if len(valid_pts) == 1 else f"{fid}_{k}"
                        while cid in used_ids and cid != fid:
                            k += 1
                            cid = f"{fid}_{k}"
                        used_ids.add(cid)
                        cut_ft: dict[str, Any] = {
                            "id": cid, "op": "cut", "plane": hole_plane,
                            "from_plane": True, "start_offset": start_off,
                            "profile": {"type": "circle", "cx": float(pu), "cy": float(pv), "r": radius},
                        }
                        if ft.get("reverse") is not None:
                            cut_ft["reverse"] = bool(ft["reverse"])
                        if through or not _is_num(depth):
                            cut_ft["through"] = True
                        else:
                            cut_ft["depth"] = float(depth)
                        expanded.append(cut_ft)
                    tag = "螺纹底孔" if htype == "threaded" else "通/盲孔"
                    fixes.append(f"{fid}: plane={hole_plane} 无面引用{tag}（Ø{dia:g}）自动转为 {len(valid_pts)} 个 {hole_plane} 基准面圆切除")
                    continue
        expanded.append(ft)
    instr["features"] = expanded


def _l1_feature_errors(instr: dict[str, Any], fid: str, upto_idx: int | None = None) -> list[dict[str, Any]]:
    try:
        norm = schema.validate_instruction(instr, strict=False)
    except SchemaError:
        if upto_idx is None:
            raise
        prefix = {**instr, "features": list((instr.get("features") or [])[:upto_idx + 1])}
        norm = schema.validate_instruction(prefix, strict=False)
    plan = compiler.compile_plan(norm)
    return [
        issue for issue in (plan.get("issues") or [])
        if issue.get("feature") == fid and issue.get("severity") == "error"
    ]


def _heal_datum_cuts(instr: dict[str, Any], fixes: list[str]) -> None:
    feats = instr.get("features")
    if not isinstance(feats, list):
        return
    for idx, ft in enumerate(feats):
        if not isinstance(ft, dict) or ft.get("op") != "cut":
            continue
        if ft.get("on") or ft.get("tilt_angle"):
            continue
        fid = str(ft.get("id") or f"C{idx + 1}")
        plane = str(ft.get("plane") or "front").casefold()
        start_off = float(ft.get("start_offset") or 0.0) if _is_num(ft.get("start_offset")) else 0.0
        already_datum = bool(ft.get("from_plane"))

        needs_datum_upgrade = (
            (not already_datum and plane in ("top", "right"))
            or (not already_datum and plane == "front" and (start_off > 0.0 or bool(ft.get("reverse"))))
        )
        has_datum_error = False
        if already_datum:
            try:
                has_datum_error = any(
                    err.get("code") == "DATUM_CUT_NO_INTERSECTION"
                    for err in _l1_feature_errors(instr, fid, idx)
                )
            except SchemaError:
                continue

        if not needs_datum_upgrade and not has_datum_error:
            continue

        orig = deepcopy(ft)
        orig_rev = bool(ft.get("reverse", False))
        # In cut_profile_from_plane, reverse=False cuts in -axis while front extrudes in +Z.
        # So upgrading a legacy front StartOffset cut preserves its +Z span by trying reverse=not orig_rev first.
        if needs_datum_upgrade and plane == "front" and start_off > 0.0:
            candidates: list[tuple[bool, bool, str]] = [
                (False, not orig_rev, "基准面直切（保持 +Z 切除区间）"),
                (False, orig_rev, "基准面直切"),
            ]
        else:
            candidates = [
                (False, orig_rev, "基准面直切"),
                (False, not orig_rev, "基准面直切并调整切除方向"),
            ]
        if plane == "top":
            candidates.extend([
                (True, orig_rev, "基准面直切并统一 top 平面 Z 坐标符号"),
                (True, not orig_rev, "基准面直切、统一 top 平面 Z 符号并调整方向"),
            ])

        chosen = None
        for flip_v, rev, desc in candidates:
            trial = deepcopy(orig)
            trial["from_plane"] = True
            trial["reverse"] = rev
            if flip_v and isinstance(trial.get("profile"), dict):
                trial["profile"] = _negate_v_in_profile(trial["profile"])
            feats[idx] = trial
            try:
                errs = _l1_feature_errors(instr, fid, idx)
            except SchemaError:
                continue
            if not any(e.get("code") == "DATUM_CUT_NO_INTERSECTION" for e in errs):
                chosen = (trial, desc)
                break

        if chosen is not None:
            feats[idx] = chosen[0]
            reason = (
                f"{fid}: {plane} 面切除自动转为 {chosen[1]}（避免选面/StartOffset 失败）"
                if needs_datum_upgrade
                else f"{fid}: 修复基准面切除未与实体相交（{chosen[1]}）"
            )
            fixes.append(reason)
        else:
            feats[idx] = orig

    # Also auto-heal air-cutting datum-plane THROUGH holes (e.g., plane='front', start_offset=0, reverse=False on Z>=0 plate).
    # Only auto-flip when through=True (upward from Z=0 is geometrically identical to downward from Z=top);
    # blind holes cutting air stay as hard L1 DATUM_HOLE_NO_INTERSECTION errors so top/bottom intent is never guessed!
    for idx, ft in enumerate(feats):
        if not isinstance(ft, dict) or ft.get("op") != "hole" or ft.get("on"):
            continue
        if not bool(ft.get("through", ft.get("depth") is None)):
            continue
        fid = str(ft.get("id") or f"H{idx + 1}")
        try:
            has_hole_err = any(
                err.get("code") == "DATUM_HOLE_NO_INTERSECTION"
                for err in _l1_feature_errors(instr, fid, idx)
            )
        except SchemaError:
            continue
        if not has_hole_err:
            continue
        orig = deepcopy(ft)
        trial = deepcopy(orig)
        trial["reverse"] = not bool(orig.get("reverse", False))
        feats[idx] = trial
        try:
            errs = _l1_feature_errors(instr, fid, idx)
        except SchemaError:
            feats[idx] = orig
            continue
        if not any(e.get("code") == "DATUM_HOLE_NO_INTERSECTION" for e in errs):
            fixes.append(f"{fid}: 无面引用通孔原方向朝实体外空切，已自动翻转 reverse={trial['reverse']}")
        else:
            feats[idx] = orig


def _feature_world_box_3d(ft: dict[str, Any]) -> tuple[float, float, float, float, float, float] | None:
    """Compute exact 3D world AABB (x0, y0, z0, x1, y1, z1) in mm for a datum-plane extrude or cut."""
    if not isinstance(ft, dict) or ft.get("on") or ft.get("tilt_angle"):
        return None
    op = str(ft.get("op") or "").casefold()
    if op not in ("extrude", "cut"):
        return None
    prof = ft.get("profile")
    if not isinstance(prof, dict):
        return None
    plane = str(ft.get("plane") or "front").casefold()
    if plane not in ("front", "top", "right"):
        return None
    try:
        norm_p = paths.normalize_path(prof) if prof.get("type") == "path" else prof
        u0, v0, u1, v1 = refmod.profile_uv_bounds(norm_p)
    except Exception:
        return None
    start = float(ft.get("start_offset") or 0.0) if _is_num(ft.get("start_offset")) else 0.0
    rev = bool(ft.get("reverse", False))

    if op == "extrude":
        if not _is_num(ft.get("depth")) or float(ft["depth"]) <= 0:
            return None
        depth = float(ft["depth"])
        end = start - depth if rev else start + depth
        lo, hi = sorted((start, end))
        if plane == "front":
            return (u0, v0, lo, u1, v1, hi)
        if plane == "top":
            return (u0, lo, -v1, u1, hi, -v0)
        return (lo, v0, -u1, hi, v1, -u0)

    # op == "cut"
    from_plane = bool(ft.get("from_plane"))
    through = bool(ft.get("through"))
    if through:
        if from_plane:
            lo, hi = (start, 1e9) if rev else (-1e9, start)
        else:
            lo, hi = (-1e9, 1e9)
    else:
        if not _is_num(ft.get("depth")) or float(ft["depth"]) <= 0:
            return None
        depth = float(ft["depth"])
        if from_plane:
            end = start + (1.0 if rev else -1.0) * depth
        else:
            end = start - depth if rev else start + depth
        lo, hi = sorted((start, end))

    if from_plane:
        if plane == "front":
            return (u0, v0, lo, u1, v1, hi)
        if plane == "right":
            return (lo, u0, v0, hi, u1, v1)
        return (u0, lo, v0, u1, hi, v1)
    if plane == "front":
        return (u0, v0, lo, u1, v1, hi)
    if plane == "right":
        return (lo, v0, -u1, hi, v1, -u0)
    return (u0, lo, -v1, u1, hi, -v0)


def _boxes_strictly_overlap_3d(
    a: tuple[float, float, float, float, float, float],
    b: tuple[float, float, float, float, float, float],
    tol: float = 1e-4,
) -> bool:
    return all(min(a[i + 3], b[i + 3]) > max(a[i], b[i]) + tol for i in range(3))


def _boxes_touch_or_overlap_3d(
    a: tuple[float, float, float, float, float, float],
    b: tuple[float, float, float, float, float, float],
    tol: float = 0.25,
) -> bool:
    return all(min(a[i + 3], b[i + 3]) >= max(a[i], b[i]) - tol for i in range(3))


def _preserve_extrude_after_cut(instr: dict[str, Any], fixes: list[str]) -> None:
    """Preserve extrude-after-cut ordering ONLY when their 3D volumes truly overlap, and strip
    spurious `after` links to 3D-disjoint cuts so layering finishes all additive bodies first."""
    feats = instr.get("features")
    if not isinstance(feats, list):
        return
    prior_cuts: list[tuple[str, str, tuple[float, float, float, float], tuple[float, float, float, float, float, float] | None]] = []
    cut_box_by_id: dict[str, tuple[float, float, float, float, float, float] | None] = {}
    for ft in feats:
        if not isinstance(ft, dict):
            continue
        op = str(ft.get("op") or "")
        fid = str(ft.get("id") or "")
        prof = ft.get("profile")
        if not isinstance(prof, dict):
            continue
        try:
            norm_p = paths.normalize_path(prof) if prof.get("type") == "path" else prof
            u0, v0, u1, v1 = refmod.profile_uv_bounds(norm_p)
        except Exception:
            continue
        plane = str(ft.get("plane") or "front").casefold()
        box3d = _feature_world_box_3d(ft)
        if op == "cut" and not ft.get("on"):
            prior_cuts.append((fid, plane, (u0, v0, u1, v1), box3d))
            cut_box_by_id[fid] = box3d
        elif op == "extrude" and prior_cuts:
            # First strip any existing `after` dependency pointing to a 3D-disjoint cut
            # (lets feature_layering finish additive bosses before cuts, avoiding zero-thickness tangent merges).
            existing = list(ft.get("after") or []) if isinstance(ft.get("after"), list) else []
            if existing and box3d is not None and not ft.get("on"):
                kept: list[str] = []
                removed: list[str] = []
                for dep_id in existing:
                    dep_s = str(dep_id)
                    cbox = cut_box_by_id.get(dep_s)
                    if dep_s in cut_box_by_id and cbox is not None and not _boxes_strictly_overlap_3d(box3d, cbox):
                        removed.append(dep_s)
                    else:
                        kept.append(dep_id)
                if removed:
                    if kept:
                        ft["after"] = kept
                    else:
                        ft.pop("after", None)
                    existing = kept
                    fixes.append(
                        f"{fid}: 移除与增材体三维不相交的切除依赖 {','.join(removed)}，"
                        "交由分层器先完成主体增材再统一切除（避免零厚度相切报错）"
                    )

            deps: list[str] = []
            for cid, cplane, (cu0, cv0, cu1, cv1), cbox in prior_cuts:
                if box3d is not None and cbox is not None:
                    # Exact 3D volume overlap check (works across all datum planes and elevation tiers)
                    if _boxes_strictly_overlap_3d(box3d, cbox):
                        deps.append(cid)
                else:
                    # Conservative 2D UV fallback for `on`-referenced extrudes whose 3D box isn't resolved here
                    if cplane != plane and not ft.get("on"):
                        continue
                    if min(u1, cu1) > max(u0, cu0) + 1e-4 and min(v1, cv1) > max(v0, cv0) + 1e-4:
                        deps.append(cid)
            if deps:
                added = [d for d in deps if d not in existing]
                if added:
                    ft["after"] = existing + added
                    fixes.append(f"{fid}: 在切除 {','.join(added)} 之后添加重叠加料，自动补全 after 依赖以防分层重排误切内部凸台")


def _detect_multitier_geometry_risks(
    features: list[dict[str, Any]],
    states: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Detect floating disconnected merge extrudes, tangent cut-extrude merges, and full-erasure cuts."""
    hints: list[str] = []
    additive_boxes: list[tuple[str, dict[str, Any], tuple[float, float, float, float, float, float]]] = []
    cut_boxes: dict[str, tuple[dict[str, Any], tuple[float, float, float, float, float, float]]] = {}
    body_ops = ("extrude", "revolve", "sphere", "sweep", "loft", "mirror", "helix", "angled")

    def _state_box(fid: str) -> tuple[float, float, float, float, float, float] | None:
        st = (states or {}).get(fid)
        if st and st.get("bounds") and _is_num(st.get("z0")) and _is_num(st.get("z1")):
            b = st["bounds"]
            return (float(b[0]), float(b[1]), float(st["z0"]), float(b[2]), float(b[3]), float(st["z1"]))
        return None

    for ft in features:
        if not isinstance(ft, dict):
            continue
        fid = str(ft.get("id") or "")
        op = str(ft.get("op") or "").casefold()
        box = _feature_world_box_3d(ft)
        if op == "cut" and box is not None:
            cut_boxes[fid] = (ft, box)
            # Check if this cut completely obliterates any earlier same-plane datum extrude
            cplane = str(ft.get("plane") or "front").casefold()
            cprof = ft.get("profile") if isinstance(ft.get("profile"), dict) else {}
            ctype = str(cprof.get("type") or "").casefold()
            for eid, eft, ebox in additive_boxes:
                if str(eft.get("op") or "").casefold() != "extrude" or eft.get("on"):
                    continue
                eplane = str(eft.get("plane") or "front").casefold()
                if eplane != cplane:
                    continue
                if not all(box[i] <= ebox[i] + 1e-3 and box[i + 3] >= ebox[i + 3] - 1e-3 for i in range(3)):
                    continue
                eprof = eft.get("profile") if isinstance(eft.get("profile"), dict) else {}
                etype = str(eprof.get("type") or "").casefold()
                obliterated = False
                if ctype == "rect":
                    obliterated = True
                elif ctype == "circle" and etype == "circle":
                    try:
                        # Map top extrude cy -> -Z if cut uses from_plane (+Z)
                        ecx = float(eprof["cx"])
                        ecy = -float(eprof["cy"]) if (cplane == "top" and bool(ft.get("from_plane"))) else float(eprof["cy"])
                        er = float(eprof["r"])
                        ccx, ccy, cr = float(cprof["cx"]), float(cprof["cy"]), float(cprof["r"])
                        obliterated = math.hypot(ecx - ccx, ecy - ccy) + er <= cr + 1e-3
                    except (KeyError, TypeError, ValueError):
                        obliterated = False
                if obliterated:
                    hints.append(
                        f"{fid}: 该切除区域在三维空间中完全覆盖并吞没了增材实体 {eid}（内孔半径≥外壁半径或轮廓全包），"
                        "会将其彻底切光或切穿筒壁！请核对内外径与切除深度。"
                    )
        elif op in body_ops:
            body_box = box if box is not None else _state_box(fid)
            if op == "extrude" and box is not None:
                if additive_boxes and bool(ft.get("merge", True)) and not ft.get("on"):
                    touches_any = any(_boxes_touch_or_overlap_3d(box, prev_box, tol=0.25) for _, _, prev_box in additive_boxes)
                    if not touches_any:
                        hints.append(
                            f"{fid}: 合并拉伸（plane={ft.get('plane','front')}, start_offset={ft.get('start_offset',0)}）"
                            "与前面所有实体包围盒均不接触（悬空），SolidWorks 合并拉伸将失败！请核对阶梯层高与相邻层重叠。"
                        )
                after_list = [str(x) for x in (ft.get("after") or [])] if isinstance(ft.get("after"), list) else []
                if after_list and bool(ft.get("merge", True)):
                    for cid in after_list:
                        if cid not in cut_boxes:
                            continue
                        _, cbox = cut_boxes[cid]
                        tangent_axes = [
                            ax for ax in range(3)
                            if (abs(box[ax] - cbox[ax]) <= 0.25 or abs(box[ax + 3] - cbox[ax + 3]) <= 0.25
                                or abs(box[ax] - cbox[ax + 3]) <= 0.25 or abs(box[ax + 3] - cbox[ax]) <= 0.25)
                        ]
                        if len(tangent_axes) >= 2:
                            hints.append(
                                f"{fid}: 在切除 {cid} 之后执行合并拉伸且多个边界重合/相切，存在 SolidWorks 零厚度失败风险；"
                                "若非空腔内部独立凸台，请把全部增材拉伸排在切除之前。"
                            )
                            break
            if body_box is not None:
                additive_boxes.append((fid, ft, body_box))
    return hints


def _revolve_axis_kind(axis: Any) -> str | None:
    if not isinstance(axis, dict):
        return None
    kind = str(axis.get("kind") or "").casefold()
    if kind in ("x", "y"):
        return kind
    p0 = axis.get("from")
    p1 = axis.get("to")
    if isinstance(p0, (list, tuple)) and isinstance(p1, (list, tuple)) and len(p0) == 2 and len(p1) == 2:
        try:
            x0, y0 = float(p0[0]), float(p0[1])
            x1, y1 = float(p1[0]), float(p1[1])
        except (TypeError, ValueError):
            return None
        if abs(y0) < 1e-3 and abs(y1) < 1e-3 and abs(x1 - x0) > 1e-3:
            return "x"
        if abs(x0) < 1e-3 and abs(x1) < 1e-3 and abs(y1 - y0) > 1e-3:
            return "y"
    return None


def _revolve_profile_polyline(profile: Any, axis_kind: str) -> list[tuple[float, float]]:
    """Sample closed 2D revolve profile into dense (axial, radial>=0) polygon vertices."""
    if not isinstance(profile, dict):
        return []
    raw: list[tuple[float, float]] = []
    ptype = str(profile.get("type") or "").casefold()
    if ptype == "rect":
        try:
            x, y = float(profile["x"]), float(profile["y"])
            w, h = float(profile["w"]), float(profile["h"])
        except (KeyError, TypeError, ValueError):
            return []
        raw = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    elif ptype == "polygon":
        pts = profile.get("points") or []
        for p in pts:
            if isinstance(p, (list, tuple)) and len(p) == 2:
                raw.append((float(p[0]), float(p[1])))
        if len(raw) >= 3 and _dist(raw[0], raw[-1]) > 1e-6:
            raw.append(raw[0])
    elif ptype == "path":
        start = profile.get("start")
        segs = profile.get("segments") or []
        if not (isinstance(start, (list, tuple)) and len(start) == 2 and isinstance(segs, list) and segs):
            return []
        cur = (float(start[0]), float(start[1]))
        raw.append(cur)
        for seg in segs:
            if not isinstance(seg, dict):
                continue
            to = seg.get("to")
            if not (isinstance(to, (list, tuple)) and len(to) == 2):
                continue
            end = (float(to[0]), float(to[1]))
            stype = str(seg.get("type") or "line").casefold()
            if stype == "arc" and isinstance(seg.get("center"), (list, tuple)) and len(seg["center"]) == 2:
                cx, cy = float(seg["center"][0]), float(seg["center"][1])
                r = math.hypot(cur[0] - cx, cur[1] - cy)
                if r > 1e-6:
                    a0 = math.atan2(cur[1] - cy, cur[0] - cx)
                    a1 = math.atan2(end[1] - cy, end[0] - cx)
                    cw = bool(seg.get("cw", False))
                    if cw:
                        da = (a1 - a0) % (2.0 * math.pi)
                        if da > 0:
                            da -= 2.0 * math.pi
                    else:
                        da = (a1 - a0) % (2.0 * math.pi)
                    if abs(da) < 1e-6:
                        da = -2.0 * math.pi if cw else 2.0 * math.pi
                    steps = max(8, int(abs(da) / (math.pi / 16.0)) + 1)
                    for k in range(1, steps + 1):
                        ang = a0 + da * (k / steps)
                        raw.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
                    cur = end
                    continue
            raw.append(end)
            cur = end
    if len(raw) < 4:
        return []
    if axis_kind == "x":
        return [(u, abs(v)) for u, v in raw]
    return [(v, abs(u)) for u, v in raw]


def _scanline_intervals(poly: list[tuple[float, float]], axial_val: float) -> list[tuple[float, float]]:
    """Compute sorted radial [r_lo, r_hi] intervals of a closed (axial, radial) polygon at axial_val."""
    xs: list[float] = []
    for i in range(len(poly) - 1):
        a0, r0 = poly[i]
        a1, r1 = poly[i + 1]
        if (a0 <= axial_val < a1) or (a1 <= axial_val < a0):
            t = (axial_val - a0) / (a1 - a0)
            xs.append(r0 + t * (r1 - r0))
    if len(xs) < 2:
        return []
    xs.sort()
    out: list[tuple[float, float]] = []
    for i in range(0, len(xs) - 1, 2):
        lo, hi = xs[i], xs[i + 1]
        if hi - lo > 1e-4:
            out.append((lo, hi))
    return out


def _union_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals)
    merged = [ordered[0]]
    for lo, hi in ordered[1:]:
        p_lo, p_hi = merged[-1]
        if lo <= p_hi + 1e-4:
            merged[-1] = (p_lo, max(p_hi, hi))
        else:
            merged.append((lo, hi))
    return merged


def _subtract_intervals(
    solids: list[tuple[float, float]],
    cuts: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    rem = _union_intervals(solids)
    for c_lo, c_hi in _union_intervals(cuts):
        nxt: list[tuple[float, float]] = []
        for s_lo, s_hi in rem:
            if c_hi <= s_lo + 1e-4 or c_lo >= s_hi - 1e-4:
                nxt.append((s_lo, s_hi))
            else:
                if c_lo > s_lo + 0.05:
                    nxt.append((s_lo, c_lo))
                if c_hi < s_hi - 0.05:
                    nxt.append((c_hi, s_hi))
        rem = nxt
    return [(lo, hi) for lo, hi in rem if hi - lo > 0.05]


def _detect_revolve_wall_breach(features: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect cut_revolve features whose radial span >= prior revolve outer wall, severing the body."""
    findings: list[dict[str, Any]] = []
    solid_polys: dict[tuple[str, str], list[tuple[str, list[tuple[float, float]]]]] = {}

    for f in features:
        if not isinstance(f, dict):
            continue
        fid = str(f.get("id") or "")
        op = str(f.get("op") or "").casefold()
        if op not in ("revolve", "cut_revolve"):
            continue
        plane = str(f.get("plane") or "front").casefold()
        axis_kind = _revolve_axis_kind(f.get("axis"))
        if not axis_kind:
            continue
        poly = _revolve_profile_polyline(f.get("profile"), axis_kind)
        if not poly:
            continue
        key = (plane, axis_kind)
        if op == "revolve":
            solid_polys.setdefault(key, []).append((fid, poly))
            continue

        prior = solid_polys.get(key) or []
        if not prior:
            continue
        solid_ax = [p[0] for _, pl in prior for p in pl]
        s_min, s_max = min(solid_ax), max(solid_ax)
        span = s_max - s_min
        if span <= 0.5:
            continue

        samples = 240
        step = span / samples
        state: list[tuple[float, bool, bool, float, float]] = []
        # (a, has_solid_before, severed, solid_outer_r, cut_outer_r)
        for idx in range(samples):
            a = s_min + (idx + 0.5) * step
            s_iv: list[tuple[float, float]] = []
            for _, pl in prior:
                s_iv.extend(_scanline_intervals(pl, a))
            s_iv = _union_intervals(s_iv)
            if not s_iv:
                state.append((a, False, False, 0.0, 0.0))
                continue
            c_iv = _union_intervals(_scanline_intervals(poly, a))
            if not c_iv:
                state.append((a, True, False, s_iv[-1][1], 0.0))
                continue
            rem = _subtract_intervals(s_iv, c_iv)
            severed = not rem
            state.append((a, True, severed, s_iv[-1][1], c_iv[-1][1]))

        # Group contiguous severed bands
        bands: list[tuple[int, int]] = []
        i = 0
        while i < len(state):
            if state[i][2]:
                j = i
                while j + 1 < len(state) and state[j + 1][2]:
                    j += 1
                bands.append((i, j))
                i = j + 1
            else:
                i += 1

        for bi, bj in bands:
            band_len = (bj - bi + 1) * step
            if band_len < 0.5:
                continue
            has_left = any(st[1] and not st[2] for st in state[:bi])
            has_right = any(st[1] and not st[2] for st in state[bj + 1:])
            splits_body = has_left and has_right
            if not splits_body and band_len < 0.30 * span:
                continue
            a_lo = round(state[bi][0] - 0.5 * step, 1)
            a_hi = round(state[bj][0] + 0.5 * step, 1)
            solid_r_min = round(min(st[3] for st in state[bi:bj + 1]), 1)
            solid_r_max = round(max(st[3] for st in state[bi:bj + 1]), 1)
            cut_r_max = round(max(st[4] for st in state[bi:bj + 1]), 1)
            parent_ids = "/".join(pid for pid, _ in prior)
            ax_label = "X" if axis_kind == "x" else "Y"
            msg = (
                f"{fid} (cut_revolve) 在 {ax_label}∈[{a_lo:g}, {a_hi:g}] mm 区间切穿外壁："
                f"切除最大半径 R={cut_r_max:g} mm ≥ {parent_ids} 外壁半径 R={solid_r_min:g}~{solid_r_max:g} mm，"
                f"会把筒壁切至 0 mm 并断开成悬空多实体！"
                f"请核对图纸内外径与壁厚 t：若该处标的是内径且壁厚为 t，须将 {parent_ids} 外半径增大至 R_内 + t，或减小 {fid} 切除半径保留壁厚。"
            )
            findings.append({
                "code": "REVOLVE_CUT_WALL_BREACH",
                "severity": "error",
                "feature": fid,
                "message": msg,
            })
            break
    return findings


def _detect_side_cut_wall_breach(features: list[dict[str, Any]], states: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect asymmetric T-branch hollow castings where a through=true side bore punches out the back wall."""
    findings: list[dict[str, Any]] = []
    if not states:
        return findings
    # Find symmetric main vertical/horizontal bodies and asymmetric one-sided branches
    body_boxes = []
    for f in features:
        if not isinstance(f, dict):
            continue
        fid = str(f.get("id") or "")
        st = states.get(fid)
        if not st or not st.get("bounds"):
            continue
        b = st["bounds"]
        body_boxes.append((fid, f, (float(b[0]), float(b[1]), float(st["z0"]), float(b[2]), float(b[3]), float(st["z1"]))))
    if len(body_boxes) < 2:
        return findings

    for f in features:
        if not isinstance(f, dict) or f.get("op") != "cut" or not f.get("through"):
            continue
        plane = str(f.get("plane") or "front").casefold()
        if plane not in ("right", "top"):
            continue
        fid = str(f.get("id") or "")
        prof = f.get("profile") or {}
        if prof.get("type") != "circle":
            continue
        # Only inspect large bore cuts (diameter >= 15 mm) — bolt holes are legitimately through
        cut_r = float(prof.get("r") or 0.0)
        if cut_r < 7.5:
            continue
        ax_idx = 0 if plane == "right" else 1
        ax_name = "X" if ax_idx == 0 else "Y"
        # Look for a main body roughly symmetric around its center AND a branch protruding strongly on ONE side only
        main_bodies = [row for row in body_boxes if str(row[1].get("plane") or "front").casefold() != plane]
        side_branches = [row for row in body_boxes if str(row[1].get("plane") or "front").casefold() == plane]
        if not main_bodies or not side_branches:
            continue
        m_lo = min(row[2][ax_idx] for row in main_bodies)
        m_hi = max(row[2][ax_idx + 3] for row in main_bodies)
        m_mid = (m_lo + m_hi) / 2.0
        s_lo = min(row[2][ax_idx] for row in side_branches)
        s_hi = max(row[2][ax_idx + 3] for row in side_branches)
        protrudes_pos = (s_hi - m_hi) >= 10.0
        protrudes_neg = (m_lo - s_lo) >= 10.0
        if protrudes_pos ^ protrudes_neg:
            end_coord = s_hi if protrudes_pos else s_lo
            suggested_depth = round(abs(end_coord - m_mid), 1)
            msg = (
                f"{fid} (plane={plane}, Ø{2 * cut_r:g} mm) 设置了 through=true，但该件为单侧支管结构"
                f"（主壳 {ax_name}∈[{m_lo:g}, {m_hi:g}]，单侧支管伸出至 {ax_name}={end_coord:g}），"
                f"贯穿切除会直接打穿主壳对面实体外壁！请改为盲切（去掉 through:true，设 from_plane=true、"
                f"start_offset={end_coord:g}、depth≈{suggested_depth:g} mm 止于中心主腔）。"
            )
            findings.append({
                "code": "SIDE_CUT_WALL_BREACH",
                "severity": "error",
                "feature": fid,
                "message": msg,
            })
    return findings


def _collect_actionable_hints(fixed: dict[str, Any], schema_errors: list[str],
                              l1_issues: list[dict[str, Any]], comp,
                              datum_cut_envelopes: list[dict[str, Any]] | None = None,
                              norm_states: dict[str, dict[str, Any]] | None = None) -> list[str]:
    hints: list[str] = []
    feats = fixed.get("features") if isinstance(fixed.get("features"), list) else []
    op_by_id = {str(f.get("id")): str(f.get("op")) for f in feats if isinstance(f, dict)}
    plane_by_id = {
        str(f.get("id")): str(f.get("plane") or "front").casefold()
        for f in feats if isinstance(f, dict) and not f.get("on")
    }

    for f in feats:
        if not isinstance(f, dict):
            continue
        op = str(f.get("op") or "")
        fid = str(f.get("id") or "")
        if op == "fillet":
            if _is_num(f.get("radius")) and float(f["radius"]) > 8.0:
                hints.append(
                    f"{fid}: R{float(f['radius']):g} 超过 GB/T 6403.4 表 1 倒圆上限(8mm)，属于结构轮廓圆弧；"
                    "请删除该 fillet 特征并将圆弧直接画进对应 extrude/cut 的草图 path(arc) 或 rect+circle 中。"
                )
            tid, _, face = str(f.get("target") or "").partition(".")
            if (face in ("", "vertical_corners", "vertical")
                    and plane_by_id.get(tid) in ("top", "right")):
                hints.append(
                    f"{fid}: 目标 {tid} 为 {plane_by_id[tid]} 基准面拉伸，vertical_corners 仅支持 front 基准面竖棱；"
                    "请删除该 fillet 并直接把圆角画进该特征草图 path(arc) 中。"
                )
        if op == "chamfer":
            tid = str(f.get("target") or "").split(".", 1)[0]
            if op_by_id.get(tid) == "revolve":
                hints.append(
                    f"{fid}: 目标 {tid} 为 revolve 回转体，端面不在 Z 轴方向，op=chamfer 无法通过 Z 坐标选边；"
                    "请删除该 chamfer 特征并把 45° 端面倒角线段直接画入 revolve 的闭合半剖面 path 中。"
                )
        if op == "rib":
            pts = f.get("points")
            if isinstance(pts, list) and len(pts) == 3:
                try:
                    p0, p1, p2 = [(float(p[0]), float(p[1])) for p in pts]
                    v1 = (p0[0] - p1[0], p0[1] - p1[1])
                    v2 = (p2[0] - p1[0], p2[1] - p1[1])
                    n1, n2 = math.hypot(*v1), math.hypot(*v2)
                    if n1 > 1e-4 and n2 > 1e-4 and abs(v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2) < 0.15:
                        t_mm = float(f.get("thickness") or 2.0)
                        hints.append(
                            f"{fid}: op='rib' 的 points 写成了 3 点直角边而非 2 点开放斜边，SolidWorks InsertRib 会失败！"
                            f"请改用仅含斜边两端点的 2 点折线，或（连接圆管/曲面时）直接改用闭合三角形 polygon 的 op='extrude'（start_offset={-t_mm / 2:g}, depth={t_mm:g}, merge=true，底边略埋入管壁 2 mm）。"
                        )
                except Exception:
                    pass
        ref = f.get("on")
        if ref:
            tid = ref.get("target") if isinstance(ref, dict) else str(ref).split(".", 1)[0]
            if op_by_id.get(tid) == "revolve":
                hints.append(
                    f"{fid}: 面引用 on 不能指向 revolve 回转体 {tid}；请在基准面上改用 plane='top'/'front', from_plane=true 切除或切槽。"
                )

    for err in schema_errors:
        if "圓弧端點半徑不一致" in err or "圆弧端点半径不一致" in err:
            detailed_arc_hints: list[str] = []
            for f in feats:
                if not isinstance(f, dict):
                    continue
                prof = f.get("profile")
                if not isinstance(prof, dict) or prof.get("type") != "path":
                    continue
                st_pt = prof.get("start")
                segs = prof.get("segments")
                if not (isinstance(st_pt, (list, tuple)) and len(st_pt) == 2 and all(_is_num(v) for v in st_pt) and isinstance(segs, list)):
                    continue
                cur_pt = (float(st_pt[0]), float(st_pt[1]))
                for k_seg, seg in enumerate(segs):
                    if not isinstance(seg, dict):
                        continue
                    to_pt = seg.get("to")
                    if not (isinstance(to_pt, (list, tuple)) and len(to_pt) == 2 and all(_is_num(v) for v in to_pt)):
                        continue
                    end_pt = (float(to_pt[0]), float(to_pt[1]))
                    if seg.get("type") == "arc":
                        ctr = seg.get("center")
                        if isinstance(ctr, (list, tuple)) and len(ctr) == 2 and all(_is_num(v) for v in ctr):
                            c_pt = (float(ctr[0]), float(ctr[1]))
                            r1 = math.dist(cur_pt, c_pt)
                            r2 = math.dist(end_pt, c_pt)
                            if r1 <= 1e-6 or r2 <= 1e-6 or abs(r1 - r2) > 1e-2:
                                detailed_arc_hints.append(
                                    f"{f.get('id')}.profile segments[{k_seg}]: 圆弧起点 [{cur_pt[0]:g},{cur_pt[1]:g}] 到圆心 [{c_pt[0]:g},{c_pt[1]:g}] "
                                    f"距离 r1={r1:.2f} mm ≠ 终点 [{end_pt[0]:g},{end_pt[1]:g}] 到圆心距离 r2={r2:.2f} mm！"
                                    "请直接省略手算 center，改用 {\"type\":\"arc\",\"to\":[x,y],\"radius\":R,\"clockwise\":true/false} 由系统精确解析圆心，"
                                    "或改用 {\"type\":\"rounded_polygon\",\"points\":[[x,y,r],...]} / {\"type\":\"tangent_hull\",\"circles\":[...]}。"
                                )
                    cur_pt = end_pt
            if detailed_arc_hints:
                hints.extend(detailed_arc_hints[:4])
            else:
                hints.append(
                    "检测到圆弧端点到圆心距离不一致：请省略手算 center，直接给 arc 写 radius + clockwise 由系统解析精确圆心，"
                    "或多圆角外轮廓直接改用 rounded_polygon / tangent_hull。"
                )
            break
    for err in schema_errors:
        if "Sweep" in err and ("perpendicular" in err or "start on" in err or "contain" in err):
            for f in feats:
                if not isinstance(f, dict) or str(f.get("op") or "").casefold() not in ("sweep", "cut_sweep"):
                    continue
                path = f.get("path")
                if not (isinstance(path, dict) and isinstance(path.get("start"), (list, tuple)) and len(path["start"]) == 3):
                    continue
                segs = path.get("segments")
                if not (isinstance(segs, list) and segs and isinstance(segs[0], dict)):
                    continue
                to0 = segs[0].get("to")
                if not (isinstance(to0, (list, tuple)) and len(to0) == 3 and all(_is_num(v) for v in (*path["start"], *to0))):
                    continue
                sx, sy, sz = (float(v) for v in path["start"])
                dx, dy, dz = float(to0[0]) - sx, float(to0[1]) - sy, float(to0[2]) - sz
                dlen = math.sqrt(dx * dx + dy * dy + dz * dz)
                if dlen > 1e-6:
                    ux, uy, uz = abs(dx) / dlen, abs(dy) / dlen, abs(dz) / dlen
                    if ux > 0.99:
                        rp, ax_n, sc, uv_hint = "right", "X", sx, f"(-Z={-sz:g}, Y={sy:g})"
                    elif uy > 0.99:
                        rp, ax_n, sc, uv_hint = "top", "Y", sy, f"(X={sx:g}, -Z={-sz:g})"
                    elif uz > 0.99:
                        rp, ax_n, sc, uv_hint = "front", "Z", sz, f"(X={sx:g}, Y={sy:g})"
                    else:
                        rp, ax_n, sc, uv_hint = "top/right/front", "法向", 0.0, "(0, 0)"
                    shift_tip = (
                        f"且当前起点 {ax_n}={sc:g}≠0，请把整个零件所有特征沿 {ax_n} 轴平移 {-sc:g} 使路径从 {ax_n}=0 起步"
                        if abs(sc) > 1e-4 else "起点已在该基准面上"
                    )
                    hints.append(
                        f"{f.get('id')}: {f.get('op')} 路径首段沿 {ax_n} 轴方向，必须使用无偏置 plane='{rp}'（{shift_tip}），"
                        f"并将截面圆心设为 {uv_hint}；空心弯管可直接给 sweep 设 wall_thickness（无需单独 cut_sweep）！"
                    )
            break
    for err in schema_errors:
        if "自交或重疊" in err or "自交或重叠" in err:
            hints.append(
                f"检测到 path 自交或边重叠（{err}）：请检查各圆弧 clockwise 方向是否反转成 >180° 优弧，"
                "多圆角轮廓建议直接改用 {\"type\":\"rounded_polygon\",\"points\":[[x,y,r],...]} 或 {\"type\":\"tangent_hull\",\"circles\":[...]}（系统自动算切点与方向），"
                "或拆成「简单外轮廓拉伸 + cut 切槽」；回转体端面倒角顶点须沿轴向单调推进。"
            )
            break
    for item in l1_issues:
        if item.get("code") in ("HOLE_OUTSIDE_FACE", "HOLE_OUTSIDE_BODY"):
            hints.append(
                f"{item.get('feature')}: {item.get('message')}；请核对孔所在面坐标系（front 为 X-Y，right 为 Y-Z，top 基准面直切用 X-+Z）。"
            )
        elif item.get("code") in ("DATUM_HOLE_NO_INTERSECTION", "THROUGH_HOLE_BURIED_BY_UPPER_BOSS"):
            hints.append(str(item.get("message") or ""))
    if not comp.ok:
        for finding in getattr(comp, "findings", []) or []:
            rule = getattr(finding, "rule_id", "") or ""
            msg = getattr(finding, "message", "") or ""
            if "GB6403.4" in rule and "不在 GB/T 6403.4" in msg and not any("GB/T 6403.4" in h for h in hints):
                hints.append(
                    "op=fillet / op=chamfer 仅允许 GB/T 6403.4 表 1 系列值（0.1~8.0）；非系列或结构轮廓圆弧请直接画进草图 path(arc)。"
                )
    feat_by_id = {str(f.get("id")): f for f in feats if isinstance(f, dict)}
    body_ops_for_span = ("extrude", "revolve", "sphere", "sweep", "loft", "mirror", "helix", "angled")
    body_boxes_all: list[tuple[float, float, float, float, float, float]] = []
    for f in feats:
        if not isinstance(f, dict) or str(f.get("op") or "").casefold() not in body_ops_for_span:
            continue
        fid_b = str(f.get("id") or "")
        st = (norm_states or {}).get(fid_b)
        if st and st.get("bounds") and _is_num(st.get("z0")) and _is_num(st.get("z1")):
            bb = st["bounds"]
            body_boxes_all.append((float(bb[0]), float(bb[1]), float(st["z0"]), float(bb[2]), float(bb[3]), float(st["z1"])))
        else:
            b3 = _feature_world_box_3d(f)
            if b3 is not None:
                body_boxes_all.append(b3)

    for env in datum_cut_envelopes or []:
        if env.get("status") != "not_proven_disjoint":
            continue
        cid = str(env.get("feature") or "")
        cf = feat_by_id.get(cid)
        if not cf or cf.get("through"):
            continue
        body = env.get("body_bounds_mm")
        cut = env.get("cut_bounds_mm")
        plane = str(cf.get("plane") or "front").casefold()
        ax_idx = {"front": 2, "right": 0, "top": 1}.get(plane)
        if body and cut and ax_idx is not None and len(body) == 6 and len(cut) == 6:
            other_axes = [a for a in range(3) if a != ax_idx]
            local_bodies = [
                bb for bb in body_boxes_all
                if all(min(bb[a + 3], float(cut[a + 3])) > max(bb[a], float(cut[a])) + 1e-3 for a in other_axes)
            ]
            if local_bodies:
                b_lo = min(bb[ax_idx] for bb in local_bodies)
                b_hi = max(bb[ax_idx + 3] for bb in local_bodies)
            else:
                b_lo, b_hi = float(body[ax_idx]), float(body[ax_idx + 3])
            c_lo, c_hi = float(cut[ax_idx]), float(cut[ax_idx + 3])
            if c_lo > b_lo + 0.5 and c_hi < b_hi - 0.5:
                ax_name = ("X", "Y", "Z")[ax_idx]
                hints.append(
                    f"{cid}: 该盲切槽沿 {ax_name} 轴区间 [{c_lo:g}, {c_hi:g}] 完全埋藏在实体 [{b_lo:g}, {b_hi:g}] 内部未开口至表面！"
                    f"若要在外表面（如 {ax_name}={b_hi:g}）开槽/键槽，请将 start_offset 设为 {b_hi:g}、reverse 设为 false（向内切入 depth）。"
                )
    return hints


def autofix_instruction(instruction: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic Schema v2 + L1 self-healing without altering explicit dimensions."""
    fixed = deepcopy(instruction) if isinstance(instruction, dict) else {}
    fixes: list[str] = []
    if str(fixed.get("version") or "") == "2.0" and isinstance(fixed.get("features"), list):
        _normalize_feature_shapes(fixed, fixes)
        _heal_datum_cuts(fixed, fixes)
        _preserve_extrude_after_cut(fixed, fixes)

    schema_errors: list[str] = []
    l1_issues: list[dict[str, Any]] = []
    expected_dims_mm = None
    expected_bodies = None
    feature_spans: list[dict[str, Any]] = []
    datum_cut_envelopes: list[dict[str, Any]] = []
    norm_states: dict[str, dict[str, Any]] = {}
    try:
        norm = schema.validate_instruction(fixed, strict=False)
        if norm.get("version") == "2.0":
            plan = compiler.compile_plan(norm)
            l1_issues = list(plan.get("issues") or [])
            expected_dims_mm = plan.get("expected_dims_mm")
            expected_bodies = plan.get("expected_bodies")
            datum_cut_envelopes = list(plan.get("datum_cut_envelopes") or [])
            norm_states = compiler.static_states(norm.get("features") or [])
            for f in norm.get("features") or []:
                fid = str(f.get("id") or "")
                st = norm_states.get(fid)
                if st and st.get("bounds"):
                    b = st["bounds"]
                    feature_spans.append({
                        "id": fid,
                        "op": st.get("op") or f.get("op"),
                        "x": [round(float(b[0]), 2), round(float(b[2]), 2)],
                        "y": [round(float(b[1]), 2), round(float(b[3]), 2)],
                        "z": [round(float(st["z0"]), 2), round(float(st["z1"]), 2)],
                    })
    except SchemaError as exc:
        schema_errors = list(exc.errors)

    comp = validate_compliance(fixed)
    if str(fixed.get("version") or "") == "2.0" and isinstance(fixed.get("features"), list):
        breaches = _detect_revolve_wall_breach(fixed["features"])
        if breaches:
            l1_issues.extend(breaches)
        _st_for_side = norm_states
        if not _st_for_side:
            try:
                _st_for_side = compiler.static_states(fixed["features"])
            except Exception:
                _st_for_side = {}
        side_breaches = _detect_side_cut_wall_breach(fixed["features"], _st_for_side)
        if side_breaches:
            l1_issues.extend(side_breaches)
        # Never silently ignore explicit cs_depth / cb_depth placed on a conical `countersink` hole!
        for _ft in fixed["features"]:
            if not isinstance(_ft, dict) or str(_ft.get("op") or "").casefold() != "hole":
                continue
            if str(_ft.get("type") or "").casefold() != "countersink":
                continue
            _extra_dep = _ft.get("cs_depth") if _is_num(_ft.get("cs_depth")) else _ft.get("cb_depth")
            if _is_num(_extra_dep) and float(_extra_dep) > 0:
                _d = float(_ft.get("diameter") or 0.0)
                _csd = float(_ft.get("cs_diameter") or (_d * 2.0))
                _ang = float(_ft.get("cs_angle") or 90.0)
                _cone_h = max(0.0, (_csd - _d) * 0.5 / math.tan(math.radians(_ang * 0.5))) if 0 < _ang < 180 else 0.0
                if abs(float(_extra_dep) - _cone_h) > 1.0:
                    _fid = str(_ft.get("id") or "H")
                    l1_issues.append({
                        "severity": "error",
                        "layer": "L1",
                        "code": "COUNTERSINK_DEPTH_CONFLICT",
                        "feature": _fid,
                        "message": (
                            f"{_fid}: 锥形沉孔 countersink 不支持沉深参数 cs_depth={float(_extra_dep):g} mm"
                            f"（按 Ø{_csd:g}/Ø{_d:g}/{_ang:g}° 计算理论锥深仅 {_cone_h:.2f} mm）；"
                            f"若为圆柱平底阶梯沉头孔，请改用 type='counterbore'、cb_diameter={_csd:g}、cb_depth={float(_extra_dep):g}。"
                        ),
                    })
    l1_errors = [item for item in l1_issues if item.get("severity") == "error"]
    hints = _collect_actionable_hints(fixed, schema_errors, l1_issues, comp, datum_cut_envelopes, norm_states)
    if str(fixed.get("version") or "") == "2.0" and isinstance(fixed.get("features"), list):
        hints.extend(_detect_multitier_geometry_risks(fixed["features"], norm_states))
    for item in l1_issues:
        if item.get("code") in ("REVOLVE_CUT_WALL_BREACH", "SIDE_CUT_WALL_BREACH", "HELIX_SELF_INTERSECTION", "COUNTERSINK_DEPTH_CONFLICT"):
            hints.append(item["message"])
    return {
        "instruction": fixed,
        "fixes": fixes,
        "schema_errors": schema_errors,
        "l1_issues": l1_issues,
        "l1_ok": not schema_errors and not l1_errors,
        "compliance_ok": comp.ok,
        "compliance_text": comp.format_text(),
        "expected_dims_mm": expected_dims_mm,
        "expected_bodies": expected_bodies,
        "feature_spans": feature_spans,
        "datum_cut_envelopes": datum_cut_envelopes,
        "actionable_hints": hints,
    }
