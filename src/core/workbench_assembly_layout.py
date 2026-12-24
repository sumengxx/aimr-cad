# -*- coding: utf-8 -*-
"""Zero-COM spatial assembly auto-layout, cross-axis coaxial mating, and Vision-AI assembly synthesis (v1.8.0).

Bridges the gap between individual parts (extruded along Z, revolved along Y or X, etc.) and
true 3D assembled mechanisms:
- Pure deterministic geometric solver (`mode="geometry"`): discovers bore<->shaft coaxial pairs,
  matching cylinder axes, and opposing shoulder/mounting planes; computes exact SolidWorks 16-float
  row-vector poses (automatically aligning cross-axis parts, e.g. Y-axis revolve into Z-axis bore!),
  world-space mates, and optional kinematic motion sweeps.
- Vision-AI guided solver (`mode="vision"`): reads an assembly drawing / section view alongside each
  part's indexed reference faces to extract symbolic kinematic relations, then hands them to the exact
  same analytical rigid-body math solver (zero hallucinated matrices, exact 0.0000 mm alignment).
"""

from __future__ import annotations

from copy import deepcopy
import json
import math
from typing import Any

from assembly.fast_face_selector import (
    IDENTITY_TRANSFORM,
    compose_transform,
    cross3,
    dot3,
    rodrigues_transform,
    transform_point,
    unit3,
)
from . import part_intake, workbench_assembly, workbench_drawings


def _clean(v: float) -> float:
    return 0.0 if abs(v) < 1e-9 else round(float(v), 6)


def _clean_vec(vec) -> list[float]:
    return [_clean(v) for v in vec]


def _clean_pose(pose) -> list[float]:
    return [0.0 if abs(v) < 1e-12 else round(float(v), 12) for v in pose]


def rotation_align_pose(vec_from, vec_to) -> list[float]:
    """Return a pure-rotation SolidWorks row-vector 16-float pose mapping unit `vec_from` -> `vec_to`."""
    a = unit3(vec_from)
    b = unit3(vec_to)
    c = max(-1.0, min(1.0, dot3(a, b)))
    if c > 1.0 - 1e-9:
        return list(IDENTITY_TRANSFORM)
    if c < -1.0 + 1e-9:
        # 180-degree rotation around any unit vector orthogonal to `a`
        basis = ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
        ortho_ref = min(basis, key=lambda e: abs(dot3(a, e)))
        ax = unit3(cross3(a, ortho_ref))
        return _clean_pose(rodrigues_transform((0.0, 0.0, 0.0), ax, 180.0))
    ax = unit3(cross3(a, b))
    angle_deg = math.degrees(math.acos(c))
    return _clean_pose(rodrigues_transform((0.0, 0.0, 0.0), ax, angle_deg))


def transform_face_world(face: dict[str, Any], pose: list[float]) -> dict[str, Any]:
    """Transform a local reference face (origin in mm, unit axis) into assembly world coordinates."""
    o_m = [float(v) / 1000.0 for v in face["origin_mm"]]
    wo_m = transform_point(o_m, pose, translate=True)
    wa = unit3(transform_point(face["axis"], pose, translate=False))
    out = {
        **face,
        "origin_mm": _clean_vec([v * 1000.0 for v in wo_m]),
        "axis": _clean_vec(wa),
    }
    return out


def transform_bounds_world(bounds_mm: list[float] | None, pose: list[float]) -> list[float] | None:
    if not bounds_mm or len(bounds_mm) != 6:
        return None
    xs, ys, zs = (bounds_mm[0], bounds_mm[3]), (bounds_mm[1], bounds_mm[4]), (bounds_mm[2], bounds_mm[5])
    corners = []
    for x in xs:
        for y in ys:
            for z in zs:
                pt = transform_point((x / 1000.0, y / 1000.0, z / 1000.0), pose, translate=True)
                corners.append([pt[0] * 1000.0, pt[1] * 1000.0, pt[2] * 1000.0])
    return [
        round(min(c[0] for c in corners), 4),
        round(min(c[1] for c in corners), 4),
        round(min(c[2] for c in corners), 4),
        round(max(c[0] for c in corners), 4),
        round(max(c[1] for c in corners), 4),
        round(max(c[2] for c in corners), 4),
    ]


def place_coaxial_seat(
    target_cyl_w: dict[str, Any],
    target_plane_w: dict[str, Any] | None,
    child_cyl_local: dict[str, Any],
    child_plane_local: dict[str, Any] | None,
    *,
    axial_offset_mm: float = 0.0,
    flip_axis: bool = False,
) -> list[float]:
    """Compute exact 16-float pose placing child coaxial with target cylinder and flush on seat plane."""
    p_ax = unit3(target_cyl_w["axis"])
    p_orig = [float(v) for v in target_cyl_w["origin_mm"]]

    if target_plane_w is not None and child_plane_local is not None:
        p_norm = unit3(target_plane_w["axis"])
        c_norm = unit3(child_plane_local["axis"])
        # Face-to-face opposite normal (flip=True): align child normal to -target_norm
        desired_c_norm = [-v for v in p_norm] if not flip_axis else list(p_norm)
        rot_pose = rotation_align_pose(c_norm, desired_c_norm)
        c_pl_rot = transform_point(child_plane_local["origin_mm"], rot_pose, translate=False)
        c_cyl_rot = transform_point(child_cyl_local["origin_mm"], rot_pose, translate=False)
        p_pl_orig = [float(v) for v in target_plane_w["origin_mm"]]

        # Axial translation along p_norm so child plane sits at target plane + axial_offset_mm * p_norm
        cur_gap = dot3([c_pl_rot[i] - p_pl_orig[i] for i in range(3)], p_norm)
        axial_shift = float(axial_offset_mm) - cur_gap
        t_axial = [axial_shift * p_norm[i] for i in range(3)]

        # Radial translation perpendicular to p_ax so child cylinder axis coincides with target cylinder axis
        diff = [p_orig[i] - c_cyl_rot[i] for i in range(3)]
        proj = dot3(diff, p_ax)
        t_radial = [diff[i] - proj * p_ax[i] for i in range(3)]
        t_mm = [t_axial[i] + t_radial[i] for i in range(3)]
    else:
        c_ax = unit3(child_cyl_local["axis"])
        desired_ax = [-v for v in p_ax] if flip_axis else list(p_ax)
        rot_pose = rotation_align_pose(c_ax, desired_ax)
        c_cyl_rot = transform_point(child_cyl_local["origin_mm"], rot_pose, translate=False)
        t_mm = [p_orig[i] - c_cyl_rot[i] + float(axial_offset_mm) * p_ax[i] for i in range(3)]

    pose = list(rot_pose)
    pose[9] = t_mm[0] / 1000.0
    pose[10] = t_mm[1] / 1000.0
    pose[11] = t_mm[2] / 1000.0
    return _clean_pose(pose)


def place_face_mount(
    target_plane_w: dict[str, Any],
    child_plane_local: dict[str, Any],
    *,
    axial_offset_mm: float = 0.0,
) -> list[float]:
    """Compute exact 16-float pose seating child plane face-to-face onto target plane."""
    p_norm = unit3(target_plane_w["axis"])
    c_norm = unit3(child_plane_local["axis"])
    rot_pose = rotation_align_pose(c_norm, [-v for v in p_norm])
    c_rot = transform_point(child_plane_local["origin_mm"], rot_pose, translate=False)
    p_orig = [float(v) for v in target_plane_w["origin_mm"]]
    t_mm = [p_orig[i] - c_rot[i] + float(axial_offset_mm) * p_norm[i] for i in range(3)]
    pose = list(rot_pose)
    pose[9] = t_mm[0] / 1000.0
    pose[10] = t_mm[1] / 1000.0
    pose[11] = t_mm[2] / 1000.0
    return _clean_pose(pose)


def _is_bore_face(face: dict[str, Any]) -> bool:
    if face.get("kind") != "cylinder":
        return False
    label = str(face.get("label") or "")
    return any(tok in label for tok in ("孔", "内孔", "切除", "bore", "hole"))


def _is_outer_cyl_face(face: dict[str, Any]) -> bool:
    return face.get("kind") == "cylinder" and not _is_bore_face(face)


def _parallel_planes_for_cyl(faces: list[dict[str, Any]], cyl: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    ax = unit3(cyl["axis"])
    out = []
    for idx, f in enumerate(faces):
        if f.get("kind") != "plane":
            continue
        if abs(dot3(unit3(f["axis"]), ax)) >= 0.99:
            out.append((idx, f))
    return out


def _pick_seat_planes(
    parent_faces: list[dict[str, Any]],
    parent_cyl: dict[str, Any],
    parent_bounds: list[float] | None,
    child_faces: list[dict[str, Any]],
    child_cyl: dict[str, Any],
    child_bounds: list[float] | None,
    *,
    child_is_shaft: bool,
) -> tuple[int | None, int | None]:
    """Select opposing axial seating planes so shaft/collar inserts cleanly into bore without collision."""
    p_planes = _parallel_planes_for_cyl(parent_faces, parent_cyl)
    c_planes = _parallel_planes_for_cyl(child_faces, child_cyl)
    if not p_planes or not c_planes:
        return None, None

    p_ax = unit3(parent_cyl["axis"])
    c_ax = unit3(child_cyl["axis"])

    def axial_coord(face, ax):
        return dot3(face["origin_mm"], ax)

    # Prefer parent's top/front mounting face (positive normal along cylinder axis, highest coord)
    p_pos = [item for item in p_planes if dot3(unit3(item[1]["axis"]), p_ax) > 0.5]
    p_choice = max(p_pos, key=lambda x: axial_coord(x[1], p_ax)) if p_pos else max(p_planes, key=lambda x: axial_coord(x[1], p_ax))

    # On child: if child has an interior shoulder plane ("台阶端面" or bottom of collar), prefer it so
    # the journal extends into the bore and the collar seats flush on parent's face!
    c_shoulders = [
        item for item in c_planes
        if ("台阶" in str(item[1].get("label") or ""))
        or (child_is_shaft and child_bounds is not None and _is_interior_plane(item[1], c_ax, child_bounds))
    ]
    if c_shoulders:
        # Prefer shoulder whose normal opposes the larger end (faces toward the journal)
        c_neg_sh = [item for item in c_shoulders if dot3(unit3(item[1]["axis"]), c_ax) < -0.5]
        c_choice = c_neg_sh[0] if c_neg_sh else c_shoulders[0]
    else:
        # Otherwise pick child's bottom face (lowest coord with negative normal along c_ax)
        c_neg = [item for item in c_planes if dot3(unit3(item[1]["axis"]), c_ax) < -0.5]
        c_choice = min(c_neg, key=lambda x: axial_coord(x[1], c_ax)) if c_neg else min(c_planes, key=lambda x: axial_coord(x[1], c_ax))

    return p_choice[0], c_choice[0]


def _is_interior_plane(face: dict[str, Any], axis: list[float], bounds_mm: list[float]) -> bool:
    corners = [
        (x, y, z)
        for x in (bounds_mm[0], bounds_mm[3])
        for y in (bounds_mm[1], bounds_mm[4])
        for z in (bounds_mm[2], bounds_mm[5])
    ]
    projs = [dot3(c, axis) for c in corners]
    lo, hi = min(projs), max(projs)
    val = dot3(face["origin_mm"], axis)
    return (lo + 0.5) < val < (hi - 0.5)


def _source_lookup(plan: dict[str, Any], sources: dict[str, Any]) -> dict[str, dict[str, Any]]:
    by_file: dict[str, dict[str, Any]] = {}
    native_by_key = {(r.get("path"), r.get("sha256")): r for r in (sources.get("native_parts") or [])}
    task_by_key = {(r.get("task_id"), r.get("version")): r for r in (sources.get("tasks") or [])}
    for row in plan.get("parts") or []:
        fname = row.get("file")
        if not fname:
            continue
        meta = None
        if row.get("path") and row.get("sha256"):
            meta = native_by_key.get((row["path"], row["sha256"]))
        elif row.get("task_id"):
            meta = task_by_key.get((row["task_id"], row.get("version", 1)))
        if meta:
            by_file[fname] = meta
    return by_file


def _bbox_volume(bounds_mm: list[float] | None) -> float:
    if not bounds_mm or len(bounds_mm) != 6:
        return 0.0
    return max(0.0, bounds_mm[3] - bounds_mm[0]) * max(0.0, bounds_mm[4] - bounds_mm[1]) * max(0.0, bounds_mm[5] - bounds_mm[2])


def _infer_geometric_relations(
    top_parts: list[dict[str, Any]],
    meta_by_alias: dict[str, dict[str, Any]],
    *,
    enable_motion: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    """Deterministically discover a spanning assembly tree from bore<->shaft & face metadata."""
    aliases = [tp["alias"] for tp in top_parts]
    fixed_aliases = [tp["alias"] for tp in top_parts if tp.get("fixed") is True]
    candidates_base = fixed_aliases or aliases
    base_alias = max(
        candidates_base,
        key=lambda a: (
            1 if any(_is_bore_face(f) for f in (meta_by_alias[a].get("reference_faces") or [])) else 0,
            _bbox_volume(meta_by_alias[a].get("bounds_mm")),
        ),
    )

    placed = [base_alias]
    remaining = [a for a in aliases if a != base_alias]
    relations: list[dict[str, Any]] = []

    while remaining:
        best = None
        for child in remaining:
            c_faces = meta_by_alias[child].get("reference_faces") or []
            c_bounds = meta_by_alias[child].get("bounds_mm")
            for parent in placed:
                p_faces = meta_by_alias[parent].get("reference_faces") or []
                p_bounds = meta_by_alias[parent].get("bounds_mm")
                # 1) Bore <-> Shaft match (prefer tight positive clearance 0..2.5 mm)
                for pi, pf in enumerate(p_faces):
                    if pf.get("kind") != "cylinder" or not pf.get("radius_mm"):
                        continue
                    pr = float(pf["radius_mm"])
                    p_is_bore = _is_bore_face(pf)
                    for ci, cf in enumerate(c_faces):
                        if cf.get("kind") != "cylinder" or not cf.get("radius_mm"):
                            continue
                        cr = float(cf["radius_mm"])
                        c_is_bore = _is_bore_face(cf)
                        if p_is_bore and not c_is_bore:
                            clearance = pr - cr
                            if -0.02 <= clearance <= 2.5:
                                p_pl, c_pl = _pick_seat_planes(
                                    p_faces, pf, p_bounds, c_faces, cf, c_bounds, child_is_shaft=True,
                                )
                                score = (0, abs(clearance - 0.15) if clearance >= 0 else 1.0 + abs(clearance))
                                cand = {
                                    "score": score,
                                    "part": child,
                                    "target": parent,
                                    "relation": "coaxial_seat" if (p_pl is not None and c_pl is not None) else "coaxial_insert",
                                    "part_cyl_face": ci,
                                    "target_cyl_face": pi,
                                    "part_plane_face": c_pl,
                                    "target_plane_face": p_pl,
                                    "axial_offset_mm": 0.0,
                                    "movable": bool(enable_motion),
                                    "motion": "rotate" if enable_motion else "fixed",
                                    "notes": f"轴径 Ø{2*cr:g} 装配入孔径 Ø{2*pr:g}（单边间隙 {clearance:+.2f} mm）",
                                }
                                if best is None or cand["score"] < best["score"]:
                                    best = cand
                        elif (not p_is_bore) and c_is_bore:
                            clearance = cr - pr
                            if -0.02 <= clearance <= 2.5:
                                p_pl, c_pl = _pick_seat_planes(
                                    p_faces, pf, p_bounds, c_faces, cf, c_bounds, child_is_shaft=False,
                                )
                                score = (1, abs(clearance - 0.15) if clearance >= 0 else 1.0 + abs(clearance))
                                cand = {
                                    "score": score,
                                    "part": child,
                                    "target": parent,
                                    "relation": "coaxial_seat" if (p_pl is not None and c_pl is not None) else "coaxial_insert",
                                    "part_cyl_face": ci,
                                    "target_cyl_face": pi,
                                    "part_plane_face": c_pl,
                                    "target_plane_face": p_pl,
                                    "axial_offset_mm": 0.0,
                                    "movable": bool(enable_motion),
                                    "motion": "rotate" if enable_motion else "fixed",
                                    "notes": f"孔径 Ø{2*cr:g} 套装到外圆 Ø{2*pr:g}（单边间隙 {clearance:+.2f} mm）",
                                }
                                if best is None or cand["score"] < best["score"]:
                                    best = cand
                        elif p_is_bore and c_is_bore and abs(pr - cr) <= 0.5:
                            # Matching flange bolt/center holes -> coaxial flush stack
                            p_pl, c_pl = _pick_seat_planes(
                                p_faces, pf, p_bounds, c_faces, cf, c_bounds, child_is_shaft=False,
                            )
                            if p_pl is not None and c_pl is not None:
                                score = (2, abs(pr - cr))
                                cand = {
                                    "score": score,
                                    "part": child,
                                    "target": parent,
                                    "relation": "coaxial_seat",
                                    "part_cyl_face": ci,
                                    "target_cyl_face": pi,
                                    "part_plane_face": c_pl,
                                    "target_plane_face": p_pl,
                                    "axial_offset_mm": 0.0,
                                    "movable": False,
                                    "motion": "fixed",
                                    "notes": f"共轴对齐孔 Ø{2*cr:g} ↔ Ø{2*pr:g} 并端面贴合",
                                }
                                if best is None or cand["score"] < best["score"]:
                                    best = cand
        if best is None:
            # Remaining parts have no coaxial match -> stack flush along +X (placed later)
            for child in remaining:
                relations.append({
                    "part": child,
                    "target": base_alias,
                    "relation": "adjacent_stack",
                    "axial_offset_mm": 0.0,
                    "movable": False,
                    "motion": "fixed",
                    "notes": "未检出同轴孔轴匹配，按无重叠相邻排位",
                })
            break
        best.pop("score", None)
        relations.append(best)
        placed.append(best["part"])
        remaining.remove(best["part"])

    return base_alias, relations


_VISION_LAYOUT_PROMPT = """你是机械装配工程图空间关系解析助手。用户提供了一张整机总装图（含剖视或零件件号）以及当前待装配零件的局部参考面索引清单。
你的任务：根据总装图确定哪一个零件作为固定基座（base_alias），以及其余每个零件相对已定位目标零件的装配关系（只输出符号关系与参考面序号，不要手算 16 项变换矩阵）。
可选 relation 类型：
- coaxial_seat：同轴心 + 端面贴合（如轴装入孔并靠止推肩定位、法兰对齐端面贴合）
- coaxial_insert：仅同轴心可轴向滑动（如阀杆/活塞滑套）
- face_mount：两平面面对面贴合安装
- adjacent_stack：无法从图中确认贴合面时按无干涉相邻排位
字段说明：
- part_cyl_face / target_cyl_face：对应零件 reference_faces 数组中圆柱面的整数下标（无则 null）
- part_plane_face / target_plane_face：对应零件 reference_faces 数组中平面的整数下标（无则 null）
- axial_offset_mm：沿目标端面法向的附加轴向偏移毫米值（贴合填 0）
- movable：是否为运动件（true/false）；motion：rotate / translate / fixed
只返回严格 JSON：
{"base_alias":"P01","relations":[{"part":"P02","target":"P01","relation":"coaxial_seat","part_cyl_face":2,"target_cyl_face":3,"part_plane_face":0,"target_plane_face":1,"axial_offset_mm":0,"movable":false,"motion":"fixed","notes":"简述装配位置"}]}"""


def _infer_vision_relations(
    store,
    read_id: str,
    page: int,
    top_parts: list[dict[str, Any]],
    meta_by_alias: dict[str, dict[str, Any]],
    *,
    provider: str,
    model: str,
    authorization: str,
    notes: str = "",
    base_url: str | None = None,
    fallback_models: list[str] | tuple[str, ...] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    img_bytes = workbench_drawings.preview_page(store, read_id, max(1, int(page or 1)))
    key = part_intake.provider_key(provider, model, authorization, base_url=base_url)
    inventory = []
    for tp in top_parts:
        alias = tp["alias"]
        meta = meta_by_alias.get(alias) or {}
        faces = [
            {
                "index": i,
                "label": f.get("label"),
                "kind": f.get("kind"),
                "radius_mm": f.get("radius_mm"),
                "origin_mm": f.get("origin_mm"),
                "axis": f.get("axis"),
            }
            for i, f in enumerate(meta.get("reference_faces") or [])
        ]
        inventory.append({
            "alias": alias,
            "file": tp.get("file"),
            "dims_mm": meta.get("dims_mm") or [],
            "reference_faces": faces,
        })
    prompt_parts = [
        {"type": "text", "text": "待装配零件与局部参考面索引清单：\n" + json.dumps(inventory, ensure_ascii=False)},
    ]
    if notes.strip():
        prompt_parts.append({"type": "text", "text": "补充装配说明：" + notes.strip()[:500]})
    messages = workbench_drawings._image_message([img_bytes], "整机总装图", [max(1, int(page or 1))]) + prompt_parts
    workbench_drawings.compact_vision_images(messages)
    call_kw: dict[str, Any] = {"timeout": workbench_drawings.DEFAULT_READ_TIMEOUT, "stream": True}
    if base_url:
        call_kw["base_url"] = base_url
    if fallback_models:
        call_kw["fallback_models"] = fallback_models
    raw = part_intake._complete(provider, model, key, _VISION_LAYOUT_PROMPT, messages, **call_kw)
    if not isinstance(raw, dict):
        raise part_intake.ProviderError("视觉 AI 未返回有效的空间装配关系。")
    aliases = {tp["alias"] for tp in top_parts}
    base_alias = raw.get("base_alias") if raw.get("base_alias") in aliases else top_parts[0]["alias"]
    cleaned = []
    seen_parts = {base_alias}
    for rel in (raw.get("relations") if isinstance(raw.get("relations"), list) else []):
        if not isinstance(rel, dict):
            continue
        p = rel.get("part")
        t = rel.get("target")
        if p not in aliases or t not in aliases or p == t or p in seen_parts:
            continue
        rtype = str(rel.get("relation") or "adjacent_stack")
        if rtype not in ("coaxial_seat", "coaxial_insert", "face_mount", "adjacent_stack"):
            rtype = "adjacent_stack"
        off = rel.get("axial_offset_mm", 0.0)
        off = float(off) if isinstance(off, (int, float)) and math.isfinite(off) and abs(off) <= 5000 else 0.0
        motion = str(rel.get("motion") or "fixed")
        if motion not in ("rotate", "translate", "fixed"):
            motion = "fixed"
        movable = bool(rel.get("movable")) and motion in ("rotate", "translate")
        cleaned.append({
            "part": p,
            "target": t,
            "relation": rtype,
            "part_cyl_face": rel.get("part_cyl_face") if isinstance(rel.get("part_cyl_face"), int) else None,
            "target_cyl_face": rel.get("target_cyl_face") if isinstance(rel.get("target_cyl_face"), int) else None,
            "part_plane_face": rel.get("part_plane_face") if isinstance(rel.get("part_plane_face"), int) else None,
            "target_plane_face": rel.get("target_plane_face") if isinstance(rel.get("target_plane_face"), int) else None,
            "axial_offset_mm": off,
            "movable": movable,
            "motion": motion if movable else "fixed",
            "notes": str(rel.get("notes") or "")[:120],
        })
        seen_parts.add(p)
    # Any remaining aliases get appended via geometric fallback
    for tp in top_parts:
        if tp["alias"] not in seen_parts:
            cleaned.append({
                "part": tp["alias"],
                "target": base_alias,
                "relation": "adjacent_stack",
                "axial_offset_mm": 0.0,
                "movable": False,
                "motion": "fixed",
                "notes": "图中未单独指定约束，自动无重叠排位",
            })
            seen_parts.add(tp["alias"])
    return base_alias, cleaned


def _face_at(faces: list[dict[str, Any]], idx: int | None, expected_kind: str) -> dict[str, Any] | None:
    if isinstance(idx, int) and 0 <= idx < len(faces) and faces[idx].get("kind") == expected_kind:
        return faces[idx]
    return None


def _to_mate_ref(alias: str, world_face: dict[str, Any]) -> dict[str, Any]:
    ref: dict[str, Any] = {
        "component": alias,
        "kind": world_face["kind"],
        "origin_mm": list(world_face["origin_mm"]),
        "axis": list(world_face["axis"]),
    }
    if world_face["kind"] == "cylinder" and world_face.get("radius_mm"):
        ref["radius_mm"] = round(float(world_face["radius_mm"]), 4)
    return ref


def _apply_relations_analytically(
    plan: dict[str, Any],
    meta_by_alias: dict[str, dict[str, Any]],
    base_alias: str,
    relations: list[dict[str, Any]],
    *,
    generate_motion: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Solve exact 16-float poses, world-space mates, and kinematic motion poses for all relations."""
    out = deepcopy(plan)
    asm = out["assembly"]
    top_parts = asm.get("top_parts") or []
    tp_by_alias = {tp["alias"]: tp for tp in top_parts}

    poses: dict[str, list[float]] = {base_alias: list(IDENTITY_TRANSFORM)}
    tp_by_alias[base_alias]["pose"] = list(IDENTITY_TRANSFORM)
    tp_by_alias[base_alias]["fixed"] = True

    world_bounds: list[list[float]] = []
    b0 = transform_bounds_world(meta_by_alias[base_alias].get("bounds_mm"), poses[base_alias])
    if b0:
        world_bounds.append(b0)

    mates: list[dict[str, Any]] = []
    movable_joints: list[dict[str, Any]] = []
    applied_relations: list[dict[str, Any]] = []

    pending = list(relations)
    # Resolve in dependency order (topological passes)
    for _pass in range(len(pending) + 2):
        if not pending:
            break
        next_pending = []
        progressed = False
        for rel in pending:
            child = rel["part"]
            target = rel["target"]
            if target not in poses:
                next_pending.append(rel)
                continue
            progressed = True
            p_pose = poses[target]
            p_faces = meta_by_alias[target].get("reference_faces") or []
            c_faces = meta_by_alias[child].get("reference_faces") or []
            rtype = rel["relation"]
            off = float(rel.get("axial_offset_mm") or 0.0)

            p_cyl = _face_at(p_faces, rel.get("target_cyl_face"), "cylinder")
            c_cyl = _face_at(c_faces, rel.get("part_cyl_face"), "cylinder")
            p_pl = _face_at(p_faces, rel.get("target_plane_face"), "plane")
            c_pl = _face_at(c_faces, rel.get("part_plane_face"), "plane")

            child_pose = list(IDENTITY_TRANSFORM)
            added_mates: list[dict[str, Any]] = []
            actual_rel = rtype

            if rtype in ("coaxial_seat", "coaxial_insert") and p_cyl and c_cyl:
                p_cyl_w = transform_face_world(p_cyl, p_pose)
                p_pl_w = transform_face_world(p_pl, p_pose) if (rtype == "coaxial_seat" and p_pl and c_pl) else None
                child_pose = place_coaxial_seat(
                    p_cyl_w, p_pl_w, c_cyl, c_pl if p_pl_w else None, axial_offset_mm=off,
                )
                c_cyl_w = transform_face_world(c_cyl, child_pose)
                added_mates.append({
                    "type": "concentric",
                    "a": _to_mate_ref(target, p_cyl_w),
                    "b": _to_mate_ref(child, c_cyl_w),
                })
                if p_pl_w and c_pl and abs(off) <= 0.01:
                    c_pl_w = transform_face_world(c_pl, child_pose)
                    added_mates.append({
                        "type": "coincident",
                        "flip": True,
                        "a": _to_mate_ref(target, p_pl_w),
                        "b": _to_mate_ref(child, c_pl_w),
                    })
                elif p_pl_w and c_pl and abs(off) > 0.01:
                    c_pl_w = transform_face_world(c_pl, child_pose)
                    added_mates.append({
                        "type": "distance",
                        "flip": True,
                        "distance_mm": round(abs(off), 4),
                        "a": _to_mate_ref(target, p_pl_w),
                        "b": _to_mate_ref(child, c_pl_w),
                    })
                if rel.get("movable"):
                    movable_joints.append({
                        "driver": child,
                        "motion": rel.get("motion") or ("rotate" if p_pl_w else "translate"),
                        "origin_mm": list(c_cyl_w["origin_mm"]),
                        "axis": list(c_cyl_w["axis"]),
                    })
            elif rtype == "face_mount" and p_pl and c_pl:
                p_pl_w = transform_face_world(p_pl, p_pose)
                child_pose = place_face_mount(p_pl_w, c_pl, axial_offset_mm=off)
                c_pl_w = transform_face_world(c_pl, child_pose)
                planar_mate = {
                    "type": "coincident", "flip": True,
                    "a": _to_mate_ref(target, p_pl_w), "b": _to_mate_ref(child, c_pl_w),
                }
                if abs(off) > 0.01:
                    planar_mate.update(type="distance", distance_mm=round(abs(off), 4))
                added_mates.append(planar_mate)
            else:
                actual_rel = "adjacent_stack"
                c_b = meta_by_alias[child].get("bounds_mm") or [0.0, 0.0, 0.0, 50.0, 50.0, 20.0]
                max_x = max((wb[3] for wb in world_bounds), default=0.0)
                tx = (max_x - c_b[0]) + 5.0
                child_pose = list(IDENTITY_TRANSFORM)
                child_pose[9] = tx / 1000.0
                child_pose = _clean_pose(child_pose)

            poses[child] = child_pose
            tp_by_alias[child]["pose"] = child_pose
            # Fixed belongs to the base. Motion sampling is independent of editable mates.
            tp_by_alias[child]["fixed"] = False
            mates.extend(added_mates)
            cb_w = transform_bounds_world(meta_by_alias[child].get("bounds_mm"), child_pose)
            if cb_w:
                world_bounds.append(cb_w)
            applied_relations.append({
                **rel,
                "relation": actual_rel,
                "fixed": False,
                "mates_added": len(added_mates),
            })
        pending = next_pending
        if not progressed:
            # Break any cycle cleanly via adjacent stack
            for rel in pending:
                rel["target"] = base_alias
                rel["relation"] = "adjacent_stack"
                rel["movable"] = False

    asm["mates"] = mates

    movable_aliases = [tp["alias"] for tp in top_parts if tp.get("fixed") is not True]
    motion_poses: list[dict[str, Any]] = []
    # A retained follower mate can move another component when the driver moves.
    # The single-driver estimate below only has target poses for an isolated joint.
    targets_with_followers = {r["target"] for r in applied_relations if r["mates_added"]}
    if movable_aliases and generate_motion and movable_joints and movable_joints[0]["driver"] not in targets_with_followers:
        primary = movable_joints[0]
        drv = primary["driver"]
        motion = primary["motion"]
        steps = 9 if motion == "rotate" else 5
        end_val = 360.0 if motion == "rotate" else 16.0
        origin_m = [v / 1000.0 for v in primary["origin_mm"]]
        axis = unit3(primary["axis"])
        for k in range(steps):
            val = round(end_val * k / (steps - 1), 4)
            if motion == "rotate":
                delta = rodrigues_transform(origin_m, axis, val)
                label = f"{drv} {val:g}°"
            else:
                delta = list(IDENTITY_TRANSFORM)
                delta[9] = axis[0] * (val / 1000.0)
                delta[10] = axis[1] * (val / 1000.0)
                delta[11] = axis[2] * (val / 1000.0)
                label = f"{drv} {('+' if val > 0 else '')}{val:g} mm"
            # compose_transform(local, parent) applies local first, then parent -> apply driver base first, then world delta!
            drv_pose = _clean_pose(compose_transform(poses[drv], delta))
            targets = {al: (drv_pose if al == drv else list(poses[al])) for al in movable_aliases}
            motion_poses.append({
                "label": label,
                "driver": drv,
                "targets": targets,
                "check_interference": True,
                "position_tol_mm": 0.05,
                "pose_tol": 0.0005,
            })
    asm["motion_poses"] = motion_poses
    return out, applied_relations


def auto_layout_assembly(
    store,
    plan: dict[str, Any],
    *,
    mode: str = "geometry",
    read_id: str | None = None,
    page: int = 1,
    provider: str | None = None,
    model: str | None = None,
    authorization: str | None = None,
    notes: str = "",
    enable_motion: bool = False,
    base_url: str | None = None,
    fallback_models: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Compute exact spatial poses, mates, and optional motion poses for an assembly plan."""
    if not isinstance(plan, dict) or not isinstance(plan.get("assembly"), dict):
        raise ValueError("请提供有效的装配方案（含 parts 与 assembly）。")
    top_parts = plan["assembly"].get("top_parts")
    if not isinstance(top_parts, list) or len(top_parts) < 2:
        raise ValueError("空间自动装配至少需要 2 个顶层零件实例。")

    sources = workbench_assembly.list_assembly_sources(store)
    by_file = _source_lookup(plan, sources)
    meta_by_alias: dict[str, dict[str, Any]] = {}
    for tp in top_parts:
        alias = tp.get("alias")
        if not alias:
            raise ValueError("所有顶层实例均须填写实例名（alias）。")
        meta_by_alias[alias] = by_file.get(tp.get("file") or "", {"reference_faces": [], "bounds_mm": None, "dims_mm": []})

    used_vision = False
    if mode == "vision" and read_id and provider and model and authorization is not None:
        base_alias, relations = _infer_vision_relations(
            store, read_id, page, top_parts, meta_by_alias,
            provider=provider, model=model, authorization=authorization, notes=notes,
            base_url=base_url, fallback_models=fallback_models,
        )
        used_vision = True
    else:
        base_alias, relations = _infer_geometric_relations(
            top_parts, meta_by_alias, enable_motion=enable_motion,
        )

    laid_out, applied = _apply_relations_analytically(
        plan, meta_by_alias, base_alias, relations, generate_motion=True,
    )
    coaxial_count = sum(1 for r in applied if r["relation"] in ("coaxial_seat", "coaxial_insert"))
    mate_count = len(laid_out["assembly"].get("mates") or [])
    motion_count = len(laid_out["assembly"].get("motion_poses") or [])
    unmatched = [r["part"] for r in applied if not r["mates_added"]]
    summary = (
        f"{'视觉 AI 总装图' if used_vision else '纯几何同轴'}空间自动装配完成：基座 {base_alias}，"
        f"对齐 {len(applied)} 个子件（含 {coaxial_count} 组同轴套合、{mate_count} 条原生配合"
        + (f"、{motion_count} 处待核验运动采样" if motion_count else "，静态配合待核验")
        + "）。"
    )
    if unmatched:
        summary += "以下实例仅完成排位，请补选配合面：" + "、".join(unmatched) + "。"
    if not motion_count and any(r.get("movable") and r["mates_added"] for r in applied):
        summary += "运动核验请另行确认各驱动件及从动件的目标位姿。"
    return {
        "plan": laid_out,
        "base_alias": base_alias,
        "relations": applied,
        "used_vision": used_vision,
        "summary": summary,
    }
