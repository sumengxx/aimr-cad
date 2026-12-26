# -*- coding: utf-8 -*-
"""Independent Post-Build STEP Geometry Measurement & Acceptance Engine (v4.6 P2 Modular Facade).

Modular architecture (100% backward-compatible public facade):
  - `occ_step_measurement.py`: Pure OpenCASCADE/Gmsh STEP B-rep geometry measurement
    (solids, bbox, bosses, holes, counterbores, pockets, fillets, chamfers, walls).
  - `occ_req_parser.py`: Natural-language & structured blueprint requirements parser
    with Constraint IR provenance.
  - `occ_completeness_audit.py`: Schema v2 feature-tree completeness & skipped-feature audit.
  - `occ_acceptance.py`: Acceptance gate evaluator (`evaluate_step_acceptance`),
    AI deviation repair formatter (`format_acceptance_feedback_for_ai`), and facade re-exports.

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
from pathlib import Path
import re
from typing import Any

try:
    from core import nl_constraint_parser, occ_builder
    from core.occ_completeness_audit import audit_instruction_completeness
    from core.occ_req_parser import (
        _CN_COUNT_MAP,
        _COUNTERBORE_EN_RE,
        _NUM,
        _PCD_DIAMETER,
        _POS_NUM,
        _extract_clause_hole_axis,
        _extract_counterbore_spec,
        _extract_disjoint_through_spans,
        _extract_entry_direction,
        _extract_hole_count,
        _find_coord_pairs,
        _parse_cn_or_int,
        _pitch_position_error,
        _without_pitch_and_outer_diameters,
        extract_geometric_requirements,
    )
    from core.occ_step_measurement import (
        _AXIS_NAMES,
        _AXIS_VECS,
        _ENTRY_SIDE_ZH,
        _PERP_AXES,
        _classify_axis,
        _cluster_1d,
        _entry_side_label,
        _merge_cylinders,
        _point_line_dist_perp,
        measure_step_geometry,
    )
except ImportError:
    from src.core import nl_constraint_parser, occ_builder
    from src.core.occ_completeness_audit import audit_instruction_completeness
    from src.core.occ_req_parser import (
        _CN_COUNT_MAP,
        _COUNTERBORE_EN_RE,
        _NUM,
        _PCD_DIAMETER,
        _POS_NUM,
        _extract_clause_hole_axis,
        _extract_counterbore_spec,
        _extract_disjoint_through_spans,
        _extract_entry_direction,
        _extract_hole_count,
        _find_coord_pairs,
        _parse_cn_or_int,
        _pitch_position_error,
        _without_pitch_and_outer_diameters,
        extract_geometric_requirements,
    )
    from src.core.occ_step_measurement import (
        _AXIS_NAMES,
        _AXIS_VECS,
        _ENTRY_SIDE_ZH,
        _PERP_AXES,
        _classify_axis,
        _cluster_1d,
        _entry_side_label,
        _merge_cylinders,
        _point_line_dist_perp,
        measure_step_geometry,
    )


def evaluate_step_acceptance(
    step_path: str | Path,
    *,
    requirements_text: str | None = None,
    requirements: dict[str, Any] | None = None,
    instruction: dict[str, Any] | None = None,
    build_warnings: list[str] | None = None,
    coord_tol_mm: float = 0.05,
    depth_tol_mm: float = 0.05,
    diameter_tol_mm: float = 0.05,
    min_wall_mm: float = 0.0,
    min_floor_mm: float = 0.0,
) -> dict[str, Any]:
    """Measure exported STEP independently and verify coordinate axis, holes, depths, and remaining walls."""
    meas = measure_step_geometry(step_path)
    req = extract_geometric_requirements(requirements_text, requirements)

    failures: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    review_items = list(req.get("review_items") or [])

    if not meas.get("ok"):
        failures.append({
            "code": "EMPTY_STEP",
            "expected": "1 solid body",
            "actual": 0,
            "delta_mm": None,
            "message": meas.get("error") or "STEP 无法读取有效 3D 实体。",
            "repair_hint": "请检查特征树是否存在有效基础拉伸/回转体，且切除未将实体完全切空。",
        })
        return {
            "ok": False,
            "passed": False,
            "status": "FAIL",
            "checks": checks,
            "failures": failures,
            "review_items": review_items,
            "measurement": meas,
            "requirements": req,
        }

    # 1. Body count check
    exp_bodies = int(req.get("expected_bodies") or 1)
    if meas["body_count"] != exp_bodies:
        failures.append({
            "code": "BODY_COUNT_MISMATCH",
            "expected": exp_bodies,
            "actual": meas["body_count"],
            "delta_mm": None,
            "message": f"实测实体数量为 {meas['body_count']}，与要求的 {exp_bodies} 个单一实体不符。",
            "repair_hint": "请检查各增材特征是否设 merge: true 且实体间无悬空断层，避免切除把零件切裂成多块。",
        })
    else:
        checks.append({"id": "body_count", "ok": True, "detail": f"单一实体 ({meas['body_count']})"})

    # 2. Coordinate axis & outer envelope checks (catches same-volume F2 axis swap!)
    exp_ax = req.get("expected_primary_axis")
    act_ax = meas.get("dominant_axis")
    if exp_ax and act_ax and act_ax != exp_ax:
        plane_hint = {"z": "plane='front'（法向 +Z）", "y": "plane='top'（法向 +Y）", "x": "plane='right'（法向 +X）"}[exp_ax]
        failures.append({
            "code": "AXIS_MISMATCH",
            "expected": exp_ax.upper(),
            "actual": act_ax.upper(),
            "delta_mm": None,
            "message": (
                f"实测主轴为全局 {act_ax.upper()} 轴（实测包络 {meas['dims_mm'][0]:.2f}×{meas['dims_mm'][1]:.2f}×{meas['dims_mm'][2]:.2f} mm），"
                f"与要求的全局 {exp_ax.upper()} 轴不符。"
            ),
            "repair_hint": (
                f"不要把基准面选错导致整体旋转 90°；要求沿全局 {exp_ax.upper()} 轴时，请改用 {plane_hint} 拉伸或绕全局 {exp_ax.upper()} 轴回转。"
            ),
        })
    elif exp_ax:
        checks.append({"id": "primary_axis", "ok": True, "detail": f"主轴符合全局 {exp_ax.upper()} 轴"})

    exp_bounds = req.get("expected_bounds_mm")
    if isinstance(exp_bounds, list) and len(exp_bounds) == 6:
        b_names = ("X_min", "Y_min", "Z_min", "X_max", "Y_max", "Z_max")
        bad_b = []
        for idx, ev in enumerate(exp_bounds):
            if ev is None:
                continue
            av = meas["bounds_mm"][idx]
            err = round(av - float(ev), 4)
            if abs(err) > coord_tol_mm:
                bad_b.append((b_names[idx], float(ev), av, err))
        if bad_b:
            desc = "，".join(f"{n} 实测 {a:g} vs 要求 {e:g} (偏差 {d:+g} mm)" for n, e, a, d in bad_b)
            failures.append({
                "code": "BOUNDS_MISMATCH",
                "expected": exp_bounds,
                "actual": meas["bounds_mm"],
                "delta_mm": max(abs(d) for _, _, _, d in bad_b),
                "message": f"外包络坐标与要求不符：{desc}。",
                "repair_hint": "请按全局坐标系核对基础拉伸基准面（front 对应 XY 草图沿 +Z 拉伸）、起点 start_offset 与矩形起点 (x, y)。",
            })
        else:
            checks.append({"id": "bounds", "ok": True, "detail": f"外包络坐标符合 {meas['bounds_mm']}"})

    exp_dims = req.get("expected_dims_mm")
    if isinstance(exp_dims, list) and len(exp_dims) == 3:
        d_names = ("X 跨度", "Y 跨度", "Z 跨度")
        bad_d = []
        for idx, ev in enumerate(exp_dims):
            if ev is None:
                continue
            av = meas["dims_mm"][idx]
            err = round(av - float(ev), 4)
            if abs(err) > coord_tol_mm:
                bad_d.append((d_names[idx], float(ev), av, err))
        if bad_d:
            desc = "，".join(f"{n} 实测 {a:g} vs 要求 {e:g} mm" for n, e, a, _ in bad_d)
            failures.append({
                "code": "DIMS_MISMATCH",
                "expected": exp_dims,
                "actual": meas["dims_mm"],
                "delta_mm": max(abs(d) for _, _, _, d in bad_d),
                "message": f"外形尺寸方向或大小与要求不符：{desc}。",
                "repair_hint": "请检查各轴向拉伸深度与轮廓长宽，勿将 X/Y/Z 轴向互换。",
            })
        else:
            checks.append({"id": "dims", "ok": True, "detail": f"三向外形尺寸符合 {meas['dims_mm']}"})

    # 3. R12.1 Outer circular step verification (1-to-1 matching: diameter, length, axial span & coaxiality!)
    used_bosses: set[int] = set()
    for step_idx, st in enumerate(req.get("expected_outer_steps") or []):
        target_d = float(st["diameter_mm"])
        target_h = float(st["height_mm"])
        target_ax = str(st.get("axis") or req.get("expected_primary_axis") or "z").lower()
        target_span = st.get("span_mm") if isinstance(st.get("span_mm"), (list, tuple)) and len(st["span_mm"]) == 2 else None
        target_ctr = st.get("center_2d_mm") if isinstance(st.get("center_2d_mm"), (list, tuple)) and len(st["center_2d_mm"]) == 2 else None
        cands = [
            (bi, b) for bi, b in enumerate(meas["bosses"])
            if bi not in used_bosses and b["axis"] == target_ax and abs(b["diameter_mm"] - target_d) <= diameter_tol_mm
        ]
        if not cands:
            actual_boss_desc = [(b["axis"], b["diameter_mm"], b["depth_mm"], b.get("span_mm")) for b in meas["bosses"]]
            failures.append({
                "code": "BOSS_STEP_MISMATCH",
                "expected": {"axis": target_ax, "diameter_mm": target_d, "height_mm": target_h, "span_mm": list(target_span) if target_span else None},
                "actual": actual_boss_desc,
                "delta_mm": None,
                "message": f"未在全局 {target_ax.upper()} 轴上找到外径 Ø{target_d:g} mm、长/高 {target_h:g} mm 的轴段/圆台（实测外圆柱：{actual_boss_desc}）。",
                "repair_hint": f"请在沿全局 {target_ax.upper()} 轴的基准面（Z 轴用 plane='front' 同轴拉伸，或 plane='right'+axis='z' 回转）上构建外径 {target_d:g} mm、长 {target_h:g} mm 的圆柱段。",
            })
        else:
            def _boss_score(pair: tuple[int, dict[str, Any]]) -> tuple[float, float]:
                b = pair[1]
                dh = abs(float(b["depth_mm"]) - target_h)
                ds = 0.0
                if target_span is not None and isinstance(b.get("span_mm"), list) and len(b["span_mm"]) == 2:
                    ds = abs(float(b["span_mm"][0]) - float(target_span[0])) + abs(float(b["span_mm"][1]) - float(target_span[1]))
                return (ds, dh)

            best_bi, best_b = min(cands, key=_boss_score)
            used_bosses.add(best_bi)
            step_ok = True
            if abs(float(best_b["depth_mm"]) - target_h) > depth_tol_mm:
                step_ok = False
                failures.append({
                    "code": "BOSS_HEIGHT_MISMATCH",
                    "expected": target_h,
                    "actual": best_b["depth_mm"],
                    "delta_mm": round(float(best_b["depth_mm"]) - target_h, 4),
                    "message": f"外径 Ø{target_d:g} mm 轴段/圆台实测长度 {best_b['depth_mm']:g} mm，与要求 {target_h:g} mm 不符。",
                    "repair_hint": f"请将外径 Ø{target_d:g} mm 圆柱段的轴向长度调整为 {target_h:g} mm。",
                })
            if target_span is not None and isinstance(best_b.get("span_mm"), list) and len(best_b["span_mm"]) == 2:
                sp_err = max(abs(float(best_b["span_mm"][0]) - float(target_span[0])), abs(float(best_b["span_mm"][1]) - float(target_span[1])))
                if sp_err > coord_tol_mm:
                    step_ok = False
                    failures.append({
                        "code": "BOSS_SPAN_MISMATCH",
                        "expected": [float(target_span[0]), float(target_span[1])],
                        "actual": best_b["span_mm"],
                        "delta_mm": round(sp_err, 4),
                        "message": f"外径 Ø{target_d:g} mm 轴段实测轴向区间 {best_b['span_mm']}，与要求 [{target_span[0]:g}, {target_span[1]:g}] 偏差 {sp_err:.3f} mm。",
                        "repair_hint": f"请核对 Ø{target_d:g} mm 轴段的 start_offset={target_span[0]:g} 与 depth={target_h:g}，确保区间为 [{target_span[0]:g}, {target_span[1]:g}]。",
                    })
            if target_ctr is not None and isinstance(best_b.get("center_2d_mm"), list) and len(best_b["center_2d_mm"]) == 2:
                c_err = math.hypot(float(best_b["center_2d_mm"][0]) - float(target_ctr[0]), float(best_b["center_2d_mm"][1]) - float(target_ctr[1]))
                if c_err > coord_tol_mm:
                    step_ok = False
                    failures.append({
                        "code": "BOSS_CONCENTRICITY_MISMATCH",
                        "expected": [float(target_ctr[0]), float(target_ctr[1])],
                        "actual": best_b["center_2d_mm"],
                        "delta_mm": round(c_err, 4),
                        "message": f"外径 Ø{target_d:g} mm 轴段实测轴心 {best_b['center_2d_mm']}，偏离要求轴线 [{target_ctr[0]:g}, {target_ctr[1]:g}] 达 {c_err:.3f} mm。",
                        "repair_hint": f"请将该轴段圆心对齐至 [{target_ctr[0]:g}, {target_ctr[1]:g}] 确保严格同轴。",
                    })
            if step_ok:
                span_txt = f" @{best_b['span_mm']}" if best_b.get("span_mm") else ""
                checks.append({"id": f"boss_{step_idx}", "ok": True, "detail": f"Ø{target_d:g}×{target_h:g}{span_txt} ({target_ax.upper()}轴)"})

    # 4. Pocket / flat keyway slot checks (bounds, depth/level, floor & side walls)
    used_pockets: set[int] = set()
    for pidx, ep in enumerate(req.get("expected_pockets") or []):
        pax = str(ep.get("axis") or req.get("expected_hole_axis") or "z").lower()
        cands = [(i, p) for i, p in enumerate(meas["pockets"]) if i not in used_pockets and p["axis"] == pax]
        if not cands:
            other_ax = sorted({p["axis"] for p in meas["pockets"] if p["axis"] != pax})
            plane_for_ax = {"z": "plane='front'", "y": "plane='top'", "x": "plane='right'"}[pax]
            failures.append({
                "code": "POCKET_MISSING",
                "expected": ep,
                "actual": meas["pockets"],
                "delta_mm": None,
                "message": (
                    f"未在 STEP 中检测到沿全局 {pax.upper()} 轴切入的矩形盲腔/平键槽"
                    + (f"（槽底 {pax.upper()}={ep['level_mm']:g} mm）" if ep.get("level_mm") is not None else f"（要求深度 {ep.get('depth_mm')} mm）")
                    + (f"（但检测到 {other_ax} 轴向槽面，疑似基准面旋转 90°）" if other_ax else "")
                    + "。"
                ),
                "repair_hint": (
                    f"请核对切槽基准面与轴向：沿全局 {pax.upper()} 轴切槽/键槽必须使用 {plane_for_ax} + from_plane=true（切勿把 Z 轴顶面槽误写成 plane='top'），"
                    + (f"使槽底精确位于 {pax.upper()}={ep['level_mm']:g} mm。" if ep.get("level_mm") is not None else f"从外表面向内切入 depth={ep.get('depth_mm')} mm。")
                ),
            })
            continue

        # Pick closest pocket by bounds_2d, level_mm, or depth
        def _pocket_score(pair):
            _, p = pair
            sc = 0.0
            if ep.get("bounds_2d_mm"):
                sc += sum(abs(p["bounds_2d_mm"][k] - ep["bounds_2d_mm"][k]) for k in range(4))
            if ep.get("level_mm") is not None:
                sc += abs(p["level_mm"] - float(ep["level_mm"])) * 5.0
            elif ep.get("depth_mm") is not None:
                sc += abs(p["depth_mm"] - float(ep["depth_mm"])) * 5.0
            return sc

        best_i, best_p = min(cands, key=_pocket_score)
        used_pockets.add(best_i)
        p_ok = True
        if ep.get("bounds_2d_mm"):
            b_err = max(abs(best_p["bounds_2d_mm"][k] - ep["bounds_2d_mm"][k]) for k in range(4))
            if b_err > coord_tol_mm:
                p_ok = False
                failures.append({
                    "code": "POCKET_BOUNDS_MISMATCH",
                    "expected": ep["bounds_2d_mm"],
                    "actual": best_p["bounds_2d_mm"],
                    "delta_mm": round(b_err, 4),
                    "message": f"盲腔/键槽平面坐标范围实测 {best_p['bounds_2d_mm']}，与要求 {ep['bounds_2d_mm']} 偏差 {b_err:.3f} mm。",
                    "repair_hint": f"请核对盲腔/键槽轮廓 rect(x={ep['bounds_2d_mm'][0]}, y={ep['bounds_2d_mm'][1]}, w={ep['bounds_2d_mm'][2]-ep['bounds_2d_mm'][0]:g}, h={ep['bounds_2d_mm'][3]-ep['bounds_2d_mm'][1]:g})。",
                })
        if ep.get("level_mm") is not None:
            l_err = round(best_p["level_mm"] - float(ep["level_mm"]), 4)
            if abs(l_err) > depth_tol_mm:
                p_ok = False
                failures.append({
                    "code": "POCKET_DEPTH_MISMATCH",
                    "expected": float(ep["level_mm"]),
                    "actual": best_p["level_mm"],
                    "delta_mm": l_err,
                    "message": f"键槽/盲槽底面实测坐标 {pax.upper()}={best_p['level_mm']:g} mm，与要求 {pax.upper()}={ep['level_mm']:g} mm 偏差 {l_err:+g} mm。",
                    "repair_hint": f"请调整切槽 start_offset 与 depth，使槽底面精确落在 {pax.upper()}={ep['level_mm']:g} mm。",
                })
        if ep.get("depth_mm") is not None and (ep.get("level_mm") is None or abs(l_err) <= depth_tol_mm):
            d_err = round(best_p["depth_mm"] - float(ep["depth_mm"]), 4)
            if abs(d_err) > depth_tol_mm:
                p_ok = False
                failures.append({
                    "code": "POCKET_DEPTH_MISMATCH",
                    "expected": float(ep["depth_mm"]),
                    "actual": best_p["depth_mm"],
                    "delta_mm": d_err,
                    "message": f"盲腔实测深度 {best_p['depth_mm']:g} mm（留底 {best_p['floor_thickness_mm']:g} mm），与要求深度 {ep['depth_mm']:g} mm 偏差 {d_err:+g} mm。",
                    "repair_hint": f"请将盲腔 cut 的 through 设为 false 且 depth 精确设为 {ep['depth_mm']:g} mm，起点置于要求加工面。",
                })
        # R10.3: Verify pocket machining entry direction (`entry_side`: max=top/+axis vs min=bottom/-axis)
        exp_p_es = str(ep.get("entry_side") or "").strip().lower()
        act_p_es = str(best_p.get("entry_side") or "").strip().lower()
        if exp_p_es in ("max", "min") and act_p_es in ("max", "min") and act_p_es != exp_p_es:
            p_ok = False
            exp_lbl = _entry_side_label(pax, exp_p_es)
            act_lbl = _entry_side_label(pax, act_p_es)
            failures.append({
                "code": "POCKET_DIRECTION_MISMATCH",
                "expected": {"axis": pax, "entry_side": exp_p_es, "face": exp_lbl},
                "actual": {"axis": pax, "entry_side": act_p_es, "face": act_lbl, "level_mm": best_p["level_mm"]},
                "delta_mm": None,
                "message": (
                    f"盲腔/型腔加工方向反了：要求从 {exp_lbl} 切入，但 STEP 实测是从 {act_lbl} 切入"
                    f"（实测腔底 {pax.upper()}={best_p['level_mm']:g} mm）。"
                ),
                "repair_hint": (
                    f"请翻转盲腔/型腔的进刀面或切除方向，确保从 {exp_lbl} 向实体内部切入"
                    f"（例如 Z 轴顶面切槽用 on='BASE.top' 或 start_offset=顶面高度 + reverse=true，底面切槽用 on='BASE.bottom' 或 start_offset=0 + reverse=false）。"
                ),
            })
        if p_ok:
            checks.append({
                "id": f"pocket_{pidx}",
                "ok": True,
                "detail": f"盲腔/槽 ({pax.upper()}轴/{_entry_side_label(pax, act_p_es)}) {best_p['bounds_2d_mm']} 槽底 {best_p['level_mm']} mm（深 {best_p['depth_mm']} mm）",
            })

    # 5. Hole position, diameter, axis, and depth checks
    def check_hole_depth(eh: dict, best_h: dict, hax: str) -> None:
        if eh.get("through") is True:
            # Through hole from pocket floor only needs to reach outer_min (lo == bounds[ai]) and top of pocket
            if eh.get("from_pocket_floor"):
                ai = _AXIS_NAMES.index(hax)
                pierces_bottom = abs(best_h["span_mm"][0] - meas["bounds_mm"][ai]) <= coord_tol_mm
                if not pierces_bottom:
                    failures.append({
                        "code": "HOLE_NOT_THROUGH",
                        "expected": f"pierces {hax}_min={meas['bounds_mm'][ai]}",
                        "actual": best_h["span_mm"],
                        "delta_mm": round(best_h["span_mm"][0] - meas["bounds_mm"][ai], 4),
                        "message": f"腔底通孔 {best_h['center_2d_mm']} 未穿到底面（实测轴向范围 {best_h['span_mm']}，底面 {meas['bounds_mm'][ai]}）。",
                        "repair_hint": "请将该腔底孔设为 through: true 或确保孔深贯通至底面 Z=0。",
                    })
            elif not best_h.get("is_through"):
                ai = _AXIS_NAMES.index(hax)
                o_lo, o_hi = meas["bounds_mm"][ai], meas["bounds_mm"][ai + 3]
                plane_name = {"z": "front", "y": "top", "x": "right"}[hax]
                if best_h["span_mm"][1] < o_hi - 0.05:
                    hint_thru = (
                        f"该孔轴向范围仅 {best_h['span_mm']}，上方仍残留实体至 {hax.upper()}={o_hi:g} mm。"
                        f"若已设 through: true，说明起始面误选在了较低台阶面（如底层 F1.top），请改把该通孔放在最高顶面（如 on='最上层凸台ID.top'），"
                        f"或保持 plane='{plane_name}'、start_offset={o_hi:g}、through=true；严禁改换基准面轴向！"
                    )
                else:
                    hint_thru = (
                        f"请将该孔的 through 设为 true，并保持沿全局 {hax.upper()} 轴（plane='{plane_name}' 或顶面 on 引用）贯通 [{o_lo:g}, {o_hi:g}]。"
                    )
                failures.append({
                    "code": "HOLE_NOT_THROUGH",
                    "expected": f"through [{o_lo:g}, {o_hi:g}] along {hax.upper()}",
                    "actual": f"blind depth={best_h['depth_mm']} mm (span={best_h['span_mm']}, floor={best_h['floor_thickness_mm']} mm)",
                    "delta_mm": best_h["floor_thickness_mm"],
                    "message": f"要求通孔 {best_h['center_2d_mm']} 实测未贯通（轴向范围 {best_h['span_mm']}，残余未切厚度 {best_h['floor_thickness_mm']} mm）。",
                    "repair_hint": hint_thru,
                })
        elif (eh.get("through") is False or eh.get("depth_mm") is not None
              or eh.get("entry_side") in ("min", "max")):
            if best_h.get("is_through") or best_h.get("floor_thickness_mm", 0.0) <= 0.01:
                failures.append({
                    "code": "BLIND_HOLE_PIERCED",
                    "expected": f"blind depth={eh.get('depth_mm')} mm",
                    "actual": f"pierced through (floor={best_h.get('floor_thickness_mm', 0.0)} mm)",
                    "delta_mm": None,
                    "message": f"要求盲孔 {best_h['center_2d_mm']} 实测被切穿底面（剩余底厚 {best_h.get('floor_thickness_mm', 0.0)} mm）。",
                    "repair_hint": f"请将盲孔 through 设为 false 且 depth 设为 {eh.get('depth_mm')} mm，确保小于板厚并留出底壁。",
                })
            elif eh.get("depth_mm") is not None:
                d_err = round(best_h["depth_mm"] - float(eh["depth_mm"]), 4)
                if abs(d_err) > depth_tol_mm:
                    failures.append({
                        "code": "HOLE_DEPTH_MISMATCH",
                        "expected": float(eh["depth_mm"]),
                        "actual": best_h["depth_mm"],
                        "delta_mm": d_err,
                        "message": (
                            f"盲孔 {best_h['center_2d_mm']} 实测深度 {best_h['depth_mm']:g} mm（留底 {best_h['floor_thickness_mm']:g} mm），"
                            f"与要求深度 {eh['depth_mm']:g} mm 偏差 {d_err:+g} mm。"
                        ),
                        "repair_hint": f"请将盲孔 {best_h['center_2d_mm']} 的起点放在要求加工面并将 depth 精确修正为 {eh['depth_mm']:g} mm。",
                    })
            # R10.3: Verify blind hole machining entry direction (`entry_side`)
            exp_h_es = str(eh.get("entry_side") or "").strip().lower()
            act_h_es = str(best_h.get("entry_side") or "").strip().lower()
            if exp_h_es in ("max", "min") and act_h_es != exp_h_es:
                exp_lbl = _entry_side_label(hax, exp_h_es)
                act_lbl = _entry_side_label(hax, act_h_es) if act_h_es in ("max", "min") else act_h_es
                failures.append({
                    "code": "BLIND_HOLE_DIRECTION_MISMATCH",
                    "expected": {"center_2d_mm": best_h.get("center_2d_mm"), "axis": hax, "entry_side": exp_h_es, "face": exp_lbl},
                    "actual": {"axis": hax, "entry_side": act_h_es, "face": act_lbl, "span_mm": best_h.get("span_mm")},
                    "delta_mm": None,
                    "message": (
                        f"盲孔 {best_h['center_2d_mm']} 加工方向错误：要求从 {exp_lbl} 钻入，"
                        f"但 STEP 实测进刀面为 {act_lbl}（轴向范围 {best_h.get('span_mm')}）。"
                    ),
                    "repair_hint": (
                        f"请将盲孔起始面修正为 {exp_lbl}（如 Z 轴顶面用 on='BASE.top'，底面用 on='BASE.bottom'；"
                        f"侧面孔用对应 on='BASE.right'/'BASE.left' 或正确 start_offset + reverse）。"
                    ),
                })

    def check_counterbore(eh: dict, hole_idx: int, best_h: dict, hax: str, used: set[int]) -> None:
        cb = eh.get("counterbore")
        if not isinstance(cb, dict):
            return
        cb_d = float(cb.get("cb_diameter_mm") or 0.0)
        cb_dep = float(cb.get("cb_depth_mm") or 0.0)
        if cb_d <= 0:
            return
        cb_cands = [
            (j, hc) for j, hc in enumerate(meas["holes"])
            if j != hole_idx
            and j not in used
            and hc["axis"] == hax
            and abs(hc["diameter_mm"] - cb_d) <= diameter_tol_mm
            and "center_2d_mm" in hc
            and "center_2d_mm" in best_h
            and math.hypot(hc["center_2d_mm"][0] - best_h["center_2d_mm"][0], hc["center_2d_mm"][1] - best_h["center_2d_mm"][1]) <= coord_tol_mm
        ]
        if not cb_cands:
            failures.append({
                "code": "COUNTERBORE_MISSING",
                "expected": {"center_2d_mm": best_h.get("center_2d_mm"), "cb_diameter_mm": cb_d, "cb_depth_mm": cb_dep},
                "actual": None,
                "delta_mm": None,
                "message": f"孔 {best_h.get('center_2d_mm')} 缺少同轴沉头阶梯（要求沉头 Ø{cb_d:g} mm、深 {cb_dep:g} mm）。",
                "repair_hint": f"请将该孔改为 type='counterbore'，设置 cb_diameter={cb_d:g}、cb_depth={cb_dep:g}，并位于要求加工面起始。",
            })
            return
        cb_j, best_cb = min(cb_cands, key=lambda pair: abs(pair[1]["depth_mm"] - cb_dep))
        used.add(cb_j)
        if cb_dep > 0:
            cb_err = round(best_cb["depth_mm"] - cb_dep, 4)
            if abs(cb_err) > depth_tol_mm:
                failures.append({
                    "code": "COUNTERBORE_DEPTH_MISMATCH",
                    "expected": cb_dep,
                    "actual": best_cb["depth_mm"],
                    "delta_mm": cb_err,
                    "message": f"沉头孔 {best_h.get('center_2d_mm')} 沉头实测深度 {best_cb['depth_mm']:g} mm，与要求 {cb_dep:g} mm 偏差 {cb_err:+g} mm。",
                    "repair_hint": f"请将沉头孔 cb_depth 修正为 {cb_dep:g} mm。",
                })
        # R10.3: Verify counterbore machining entry direction (`cb.entry_side` or `eh.entry_side`)
        exp_cb_es = str(cb.get("entry_side") or eh.get("entry_side") or "").strip().lower()
        act_cb_es = str(best_cb.get("entry_side") or "").strip().lower()
        if exp_cb_es in ("max", "min") and act_cb_es != exp_cb_es:
            exp_lbl = _entry_side_label(hax, exp_cb_es)
            act_lbl = _entry_side_label(hax, act_cb_es) if act_cb_es in ("max", "min") else act_cb_es
            failures.append({
                "code": "COUNTERBORE_DIRECTION_MISMATCH",
                "expected": {"center_2d_mm": best_h.get("center_2d_mm"), "axis": hax, "entry_side": exp_cb_es, "face": exp_lbl},
                "actual": {"axis": hax, "entry_side": act_cb_es, "face": act_lbl, "span_mm": best_cb.get("span_mm")},
                "delta_mm": None,
                "message": (
                    f"沉头孔 {best_h.get('center_2d_mm')} 沉头加工方向反了：要求沉头位于 {exp_lbl}，"
                    f"但 STEP 实测沉头开在 {act_lbl}（沉头轴向范围 {best_cb.get('span_mm')}）。"
                ),
                "repair_hint": f"请将沉头孔所在面 on 修正至 {exp_lbl}，确保沉头大孔从 {exp_lbl} 切入 {cb_dep:g} mm。",
            })

    raw_hole_specs = list(req.get("expected_holes") or [])
    if isinstance(req.get("expected_hole_groups"), list):
        raw_hole_specs.extend(g for g in req["expected_hole_groups"] if isinstance(g, dict))

    def _spec_priority(pair: tuple[int, dict[str, Any]]) -> tuple[int, int]:
        idx, spec = pair
        if spec.get("span_mm") is not None:
            return (-1, idx)
        gk = str(spec.get("group_kind") or "").lower()
        if gk == "rect_grid":
            return (2, idx)
        if gk == "linear_array":
            return (3, idx)
        if gk == "hole_group":
            return (4, idx)
        if "pcd_radius_mm" in spec:
            return (1, idx)
        if spec.get("center_2d_mm") is not None:
            return (0, idx)
        if int(spec.get("count") or 0) >= 2:
            return (4, idx)
        return (5, idx)

    def _check_expected_centers_1to1(
        expected_pts: list[Any],
        actual_pts: list[list[float]],
        label_prefix: str,
    ) -> None:
        """Verify 1-to-1 absolute 2D hole coordinate match within coord_tol_mm."""
        rem = list(actual_pts)
        mismatches: list[tuple[list[float], list[float] | None, float]] = []
        for raw_ep in expected_pts:
            if not (isinstance(raw_ep, (list, tuple)) and len(raw_ep) == 2):
                continue
            ep = [round(float(raw_ep[0]), 4), round(float(raw_ep[1]), 4)]
            if not rem:
                mismatches.append((ep, None, float("inf")))
                continue
            best_k = min(range(len(rem)), key=lambda k: math.hypot(rem[k][0] - ep[0], rem[k][1] - ep[1]))
            cand_pt = rem[best_k]
            dist = round(math.hypot(cand_pt[0] - ep[0], cand_pt[1] - ep[1]), 4)
            if dist <= coord_tol_mm:
                rem.pop(best_k)
            else:
                mismatches.append((ep, cand_pt, dist))
        if mismatches:
            finite_d = [d for _, _, d in mismatches if math.isfinite(d)]
            max_d = max(finite_d) if finite_d else None
            desc = "；".join(
                f"要求 {ep} vs 最近实测 {ap} (偏差 {d:.3f} mm)" if ap is not None else f"要求 {ep} 缺失"
                for ep, ap, d in mismatches[:4]
            )
            failures.append({
                "code": "HOLE_ARRAY_COORDS_MISMATCH",
                "expected": [[round(float(p[0]), 4), round(float(p[1]), 4)] for p in expected_pts if isinstance(p, (list, tuple)) and len(p) == 2],
                "actual": actual_pts,
                "delta_mm": max_d,
                "message": f"{label_prefix}绝对孔心坐标与要求不符：{desc}。",
                "repair_hint": f"请按全局坐标精确核对孔阵 positions：{[[round(float(p[0]), 4), round(float(p[1]), 4)] for p in expected_pts if isinstance(p, (list, tuple)) and len(p) == 2]}。",
            })

    used_holes: set[int] = set()
    for hidx, eh in sorted(enumerate(raw_hole_specs), key=_spec_priority):
        hax = str(eh.get("axis") or req.get("expected_hole_axis") or "z").lower()
        target_d = float(eh["diameter_mm"]) if eh.get("diameter_mm") is not None else None
        gkind = str(eh.get("group_kind") or "").strip().lower()
        side = str(eh.get("entry_side") or "").lower()
        candidates = [
            (i, h) for i, h in enumerate(meas["holes"])
            if i not in used_holes and h["axis"] == hax
            and (target_d is None or abs(h["diameter_mm"] - target_d) <= diameter_tol_mm)
        ]
        if side:
            sided = [(i, h) for i, h in candidates if h.get("entry_side") == side]
            # Keep a sole opposite-face array for the specific direction error.
            # Never borrow holes from another face to complete a partial group.
            if sided or side not in ("min", "max") or eh.get("through") is True:
                candidates = sided

        # Handle PCD group check (e.g., 4 holes on R=53 mm)
        if "pcd_radius_mm" in eh:
            r_pcd = float(eh["pcd_radius_mm"])
            cnt = int(eh.get("count") or 0)
            if cnt < 2 or not math.isfinite(r_pcd) or r_pcd <= 0:
                review_items.append("分度圆孔组的数量或分度圆直径不明确，请核对原始标注。")
                continue
            u_i, v_i = _PERP_AXES[hax]
            if isinstance(eh.get("center_2d_mm"), (list, tuple)) and len(eh["center_2d_mm"]) == 2:
                pcd_cx, pcd_cy = float(eh["center_2d_mm"][0]), float(eh["center_2d_mm"][1])
            elif eh.get("centered"):
                pcd_cx = 0.5 * (meas["bounds_mm"][u_i] + meas["bounds_mm"][u_i + 3])
                pcd_cy = 0.5 * (meas["bounds_mm"][v_i] + meas["bounds_mm"][v_i + 3])
            else:
                pcd_cx, pcd_cy = 0.0, 0.0
            matched_pcd = [
                (i, h) for i, h in candidates
                if abs(math.hypot(h["center_2d_mm"][0] - pcd_cx, h["center_2d_mm"][1] - pcd_cy) - r_pcd) <= coord_tol_mm
            ]
            d_label = f" Ø{target_d:g} mm" if target_d is not None else ""
            if len(matched_pcd) != cnt:
                failures.append({
                    "code": "HOLE_PCD_MISMATCH",
                    "expected": {"count": cnt, "pcd_diameter_mm": round(r_pcd * 2, 3), "center_2d_mm": [round(pcd_cx, 4), round(pcd_cy, 4)], "diameter_mm": target_d, "axis": hax},
                    "actual": len(matched_pcd),
                    "delta_mm": None,
                    "message": f"分度圆 Ø{r_pcd * 2:g} mm（中心 [{pcd_cx:g}, {pcd_cy:g}]）要求 {cnt} 个{d_label} ({hax.upper()}轴)孔，实测 {len(matched_pcd)} 个。",
                    "repair_hint": f"核对孔数、孔径、轴向、分度圆中心 [{pcd_cx:g}, {pcd_cy:g}] 与半径 {r_pcd:g} mm，移除重复孔或补齐缺孔。",
                })
                continue
            prior_failures = len(failures)
            # Legacy structured PCD groups describe an evenly spaced array.
            if eh.get("equally_spaced", True):
                rel_holes = [{"center_2d_mm": [h["center_2d_mm"][0] - pcd_cx, h["center_2d_mm"][1] - pcd_cy]} for _, h in matched_pcd]
                pitch_error = _pitch_position_error(rel_holes, r_pcd)
                if pitch_error > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_PCD_SPACING",
                        "expected": {"pitch_deg": 360.0 / cnt, "coord_tol_mm": coord_tol_mm},
                        "actual": [h["center_2d_mm"] for _, h in matched_pcd],
                        "delta_mm": round(pitch_error, 4),
                        "message": f"分度圆孔组未均布，最佳起始角下仍有 {pitch_error:.4f} mm 孔位偏差。",
                        "repair_hint": f"保持半径 {r_pcd:g} mm，将 {cnt} 个孔按 {360 / cnt:g}° 等角间隔布置。",
                    })
            if isinstance(eh.get("expected_centers_2d_mm"), list) and eh["expected_centers_2d_mm"]:
                _check_expected_centers_1to1(eh["expected_centers_2d_mm"], [h["center_2d_mm"] for _, h in matched_pcd], "分度圆孔阵")
            for i, hole in matched_pcd:
                used_holes.add(i)
                check_hole_depth(eh, hole, hax)
                check_counterbore(eh, i, hole, hax, used_holes)
            if len(failures) == prior_failures:
                checks.append({"id": f"hole_pcd_{hidx}", "ok": True, "detail": f"分度圆 Ø{r_pcd * 2:g} 上 {cnt} 个{d_label}孔符合"})
            continue

        # Handle R8.1 + R9.1 2D Rectangular / 4-corner Grid Hole Array (with start, symmetry, center & absolute coords)
        if gkind == "rect_grid":
            cnt = int(eh.get("count") or 0)
            nx = int(eh["nx"]) if eh.get("nx") else None
            ny = int(eh["ny"]) if eh.get("ny") else None
            px = float(eh["pitch_x_mm"]) if eh.get("pitch_x_mm") is not None else None
            py = float(eh["pitch_y_mm"]) if eh.get("pitch_y_mm") is not None else None
            matched_grp = candidates
            d_label = f" Ø{target_d:g} mm" if target_d is not None else ""
            if len(matched_grp) != cnt:
                failures.append({
                    "code": "HOLE_ARRAY_COUNT_MISMATCH",
                    "expected": {"group_kind": "rect_grid", "count": cnt, "nx": nx, "ny": ny, "diameter_mm": target_d, "axis": hax},
                    "actual": len(matched_grp),
                    "delta_mm": None,
                    "message": f"矩形孔阵要求 {cnt} 个{d_label} ({hax.upper()}轴)孔，实测 {len(matched_grp)} 个。",
                    "repair_hint": f"请核对孔阵总数与孔径{d_label}，补齐缺孔或删除多余/重复孔。",
                })
                continue
            prior_failures = len(failures)
            u_i, v_i = _PERP_AXES[hax]
            u_name, v_name = _AXIS_NAMES[u_i].upper(), _AXIS_NAMES[v_i].upper()
            pts2 = [h["center_2d_mm"] for _, h in matched_grp]
            xs = _cluster_1d([p[0] for p in pts2], coord_tol_mm)
            ys = _cluster_1d([p[1] for p in pts2], coord_tol_mm)
            if nx and ny:
                grid_ok = (len(xs) == nx and len(ys) == ny) or (px is None and py is None and len(xs) == ny and len(ys) == nx)
                if grid_ok and len(xs) * len(ys) == cnt:
                    # Verify full Cartesian coverage (every (x, y) intersection actually has a hole)
                    for gx in xs:
                        for gy in ys:
                            if not any(math.hypot(p[0] - gx, p[1] - gy) <= coord_tol_mm for p in pts2):
                                grid_ok = False
                                break
                        if not grid_ok:
                            break
                if not grid_ok:
                    failures.append({
                        "code": "HOLE_ARRAY_GRID_MISMATCH",
                        "expected": {"nx": nx, "ny": ny},
                        "actual": {"cols_x": len(xs), "rows_y": len(ys), "centers": pts2},
                        "delta_mm": None,
                        "message": f"矩形孔阵排列不齐：要求 {nx}×{ny} 完整矩形网格，实测 {u_name} 向 {len(xs)} 列 × {v_name} 向 {len(ys)} 行。",
                        "repair_hint": f"请确保全部 {cnt} 个孔位严格落在 {nx}×{ny} 矩形网格交叉点上。",
                    })
            if px is not None and len(xs) >= 2:
                gaps_x = [round(xs[k + 1] - xs[k], 4) for k in range(len(xs) - 1)]
                max_dx = max(abs(g - px) for g in gaps_x)
                if max_dx > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_PITCH_MISMATCH",
                        "expected": {"pitch_x_mm": px},
                        "actual": {"measured_gaps_x_mm": gaps_x},
                        "delta_mm": round(max_dx, 4),
                        "message": f"矩形孔阵横向({u_name})孔距实测 {gaps_x} mm，与要求 {px:g} mm 最大偏差 {max_dx:.3f} mm。",
                        "repair_hint": f"请将横向孔距修正为 {px:g} mm。",
                    })
            if py is not None and len(ys) >= 2:
                gaps_y = [round(ys[k + 1] - ys[k], 4) for k in range(len(ys) - 1)]
                max_dy = max(abs(g - py) for g in gaps_y)
                if max_dy > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_PITCH_MISMATCH",
                        "expected": {"pitch_y_mm": py},
                        "actual": {"measured_gaps_y_mm": gaps_y},
                        "delta_mm": round(max_dy, 4),
                        "message": f"矩形孔阵纵向({v_name})孔距实测 {gaps_y} mm，与要求 {py:g} mm 最大偏差 {max_dy:.3f} mm。",
                        "repair_hint": f"请将纵向孔距修正为 {py:g} mm。",
                    })

            # R9.1: Check explicit start coordinates (`start_2d_mm`, `start_x_mm`, `start_y_mm`) and edge margins
            exp_sx = eh.get("start_x_mm")
            exp_sy = eh.get("start_y_mm")
            if isinstance(eh.get("start_2d_mm"), (list, tuple)) and len(eh["start_2d_mm"]) == 2:
                if exp_sx is None:
                    exp_sx = float(eh["start_2d_mm"][0])
                if exp_sy is None:
                    exp_sy = float(eh["start_2d_mm"][1])
            if exp_sx is None and eh.get("margin_x_mm") is not None:
                exp_sx = round(meas["bounds_mm"][u_i] + float(eh["margin_x_mm"]), 4)
            if exp_sy is None and eh.get("margin_y_mm") is not None:
                exp_sy = round(meas["bounds_mm"][v_i] + float(eh["margin_y_mm"]), 4)
            start_bad: list[str] = []
            start_delta = 0.0
            if exp_sx is not None and xs:
                dx0 = round(xs[0] - float(exp_sx), 4)
                if abs(dx0) > coord_tol_mm:
                    start_bad.append(f"{u_name} 起点实测 {xs[0]:g} vs 要求 {float(exp_sx):g} (偏差 {dx0:+g} mm)")
                    start_delta = max(start_delta, abs(dx0))
            if exp_sy is not None and ys:
                dy0 = round(ys[0] - float(exp_sy), 4)
                if abs(dy0) > coord_tol_mm:
                    start_bad.append(f"{v_name} 起点实测 {ys[0]:g} vs 要求 {float(exp_sy):g} (偏差 {dy0:+g} mm)")
                    start_delta = max(start_delta, abs(dy0))
            if start_bad:
                failures.append({
                    "code": "HOLE_ARRAY_START_MISMATCH",
                    "expected": {"start_x_mm": exp_sx, "start_y_mm": exp_sy},
                    "actual": {"min_x_mm": xs[0] if xs else None, "min_y_mm": ys[0] if ys else None, "centers": pts2},
                    "delta_mm": round(start_delta, 4),
                    "message": f"矩形孔阵起点坐标与要求不符：{'，'.join(start_bad)}。",
                    "repair_hint": f"请保持孔距不变，将孔阵整体平移至起点 ({exp_sx if exp_sx is not None else xs[0]:g}, {exp_sy if exp_sy is not None else ys[0]:g})。",
                })

            # R9.1: Check explicit center / centered / symmetric_x / symmetric_y
            part_cu = round(0.5 * (meas["bounds_mm"][u_i] + meas["bounds_mm"][u_i + 3]), 4)
            part_cv = round(0.5 * (meas["bounds_mm"][v_i] + meas["bounds_mm"][v_i + 3]), 4)
            explicit_ctr = eh.get("center_2d_mm") if (isinstance(eh.get("center_2d_mm"), (list, tuple)) and len(eh["center_2d_mm"]) == 2) else None
            check_sym_x = bool(eh.get("symmetric_x") or eh.get("centered") or explicit_ctr is not None)
            check_sym_y = bool(eh.get("symmetric_y") or eh.get("centered") or explicit_ctr is not None)
            sym_bad: list[str] = []
            sym_delta = 0.0
            if check_sym_x and xs:
                target_cu = float(explicit_ctr[0]) if explicit_ctr is not None else part_cu
                grid_cu = round(0.5 * (xs[0] + xs[-1]), 4)
                pair_err_x = max(abs(0.5 * (xs[k] + xs[-1 - k]) - target_cu) for k in range((len(xs) + 1) // 2))
                if pair_err_x > coord_tol_mm:
                    shift_x = round(target_cu - grid_cu, 4)
                    sym_bad.append(f"{u_name} 向孔阵中心实测 {grid_cu:g} vs 要求对称中心 {target_cu:g} (偏心 {grid_cu - target_cu:+g} mm，需沿 {u_name} 平移 {shift_x:+g} mm)")
                    sym_delta = max(sym_delta, pair_err_x)
            if check_sym_y and ys:
                target_cv = float(explicit_ctr[1]) if explicit_ctr is not None else part_cv
                grid_cv = round(0.5 * (ys[0] + ys[-1]), 4)
                pair_err_y = max(abs(0.5 * (ys[k] + ys[-1 - k]) - target_cv) for k in range((len(ys) + 1) // 2))
                if pair_err_y > coord_tol_mm:
                    shift_y = round(target_cv - grid_cv, 4)
                    sym_bad.append(f"{v_name} 向孔阵中心实测 {grid_cv:g} vs 要求对称中心 {target_cv:g} (偏心 {grid_cv - target_cv:+g} mm，需沿 {v_name} 平移 {shift_y:+g} mm)")
                    sym_delta = max(sym_delta, pair_err_y)
            if sym_bad:
                failures.append({
                    "code": "HOLE_ARRAY_SYMMETRY_MISMATCH",
                    "expected": {
                        "center_x_mm": (float(explicit_ctr[0]) if explicit_ctr is not None else part_cu) if check_sym_x else None,
                        "center_y_mm": (float(explicit_ctr[1]) if explicit_ctr is not None else part_cv) if check_sym_y else None,
                    },
                    "actual": {
                        "grid_center_2d_mm": [round(0.5 * (xs[0] + xs[-1]), 4), round(0.5 * (ys[0] + ys[-1]), 4)],
                        "part_center_2d_mm": [part_cu, part_cv],
                        "centers": pts2,
                    },
                    "delta_mm": round(sym_delta, 4),
                    "message": f"矩形孔阵对称/居中关系不符：{'；'.join(sym_bad)}。",
                    "repair_hint": f"请以零件中心 [{part_cu:g}, {part_cv:g}] 对称布置矩形孔阵，确保左右及上下边距相等。",
                })

            # R9.1: Check explicit or derived absolute coordinates (only add if not already covered by start/symmetry/pitch failure or when explicit)
            exp_centers = eh.get("expected_centers_2d_mm")
            if isinstance(exp_centers, list) and exp_centers:
                _check_expected_centers_1to1(exp_centers, pts2, "矩形孔阵")

            for i, hole in matched_grp:
                used_holes.add(i)
                check_hole_depth(eh, hole, hax)
                check_counterbore(eh, i, hole, hax, used_holes)
            if len(failures) == prior_failures:
                checks.append({
                    "id": f"hole_rect_grid_{hidx}",
                    "ok": True,
                    "detail": f"矩形孔阵 {cnt}×{d_label.strip() or '孔'}（{u_name}列{len(xs)}×{v_name}行{len(ys)}）位置、对称与深度全部符合",
                })
            continue

        # Handle R8.1 + R9.1 1D Linear Hole Array (with start, centerline, symmetry & absolute coords)
        if gkind == "linear_array":
            cnt = int(eh.get("count") or 0)
            pitch = float(eh.get("pitch_mm") or 0.0)
            arr_ax = str(eh.get("array_axis") or "").lower() or None
            dir_sign = -1 if int(eh.get("direction") or 1) < 0 else 1
            matched_lin = candidates
            d_label = f" Ø{target_d:g} mm" if target_d is not None else ""
            if len(matched_lin) != cnt:
                failures.append({
                    "code": "HOLE_ARRAY_COUNT_MISMATCH",
                    "expected": {"group_kind": "linear_array", "count": cnt, "pitch_mm": pitch, "diameter_mm": target_d, "axis": hax},
                    "actual": len(matched_lin),
                    "delta_mm": None,
                    "message": f"线性孔阵要求 {cnt} 个{d_label} ({hax.upper()}轴)孔，实测 {len(matched_lin)} 个。",
                    "repair_hint": f"请核对线性阵列数量 {cnt} 与步距 {pitch:g} mm，确保未漏切或多切。",
                })
                continue
            prior_failures = len(failures)
            u_i, v_i = _PERP_AXES[hax]
            u_name, v_name = _AXIS_NAMES[u_i], _AXIS_NAMES[v_i]
            pts2 = [h["center_2d_mm"] for _, h in matched_lin]
            if arr_ax == u_name:
                along_idx, ortho_idx = 0, 1
            elif arr_ax == v_name:
                along_idx, ortho_idx = 1, 0
            else:
                cl_ax_hint = str(eh.get("centerline_axis") or "").lower()
                if cl_ax_hint == v_name:
                    along_idx, ortho_idx = 0, 1
                elif cl_ax_hint == u_name:
                    along_idx, ortho_idx = 1, 0
                else:
                    span0 = max(p[0] for p in pts2) - min(p[0] for p in pts2)
                    span1 = max(p[1] for p in pts2) - min(p[1] for p in pts2)
                    along_idx, ortho_idx = (0, 1) if span0 >= span1 else (1, 0)
            along_world_i = u_i if along_idx == 0 else v_i
            ortho_world_i = v_i if along_idx == 0 else u_i
            along_name = _AXIS_NAMES[along_world_i].upper()
            ortho_name = _AXIS_NAMES[ortho_world_i].upper()

            ortho_spread = round(max(p[ortho_idx] for p in pts2) - min(p[ortho_idx] for p in pts2), 4)
            if ortho_spread > coord_tol_mm:
                failures.append({
                    "code": "HOLE_ARRAY_PITCH_MISMATCH",
                    "expected": {"collinear_tol_mm": coord_tol_mm},
                    "actual": {"ortho_spread_mm": ortho_spread, "centers": pts2},
                    "delta_mm": ortho_spread,
                    "message": f"线性孔阵未共线，垂直({ortho_name})方向偏差 {ortho_spread:.3f} mm。",
                    "repair_hint": "请确保线性阵列所有孔心位于同一直线上。",
                })
            along_vals = sorted(p[along_idx] for p in pts2)
            if pitch > 0:
                gaps = [round(along_vals[k + 1] - along_vals[k], 4) for k in range(len(along_vals) - 1)]
                max_dp = max(abs(g - pitch) for g in gaps)
                if max_dp > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_PITCH_MISMATCH",
                        "expected": {"pitch_mm": pitch},
                        "actual": {"measured_gaps_mm": gaps},
                        "delta_mm": round(max_dp, 4),
                        "message": f"线性孔阵步距实测 {gaps} mm，与要求 {pitch:g} mm 最大偏差 {max_dp:.3f} mm。",
                        "repair_hint": f"请将线性阵列相邻孔距修正为 {pitch:g} mm。",
                    })

            # R9.1: Check orthogonal centerline coordinate (`centerline_mm` / `start_2d_mm` / `on_part_centerline`)
            exp_cl: float | None = None
            if eh.get("centerline_mm") is not None:
                exp_cl = float(eh["centerline_mm"])
            elif isinstance(eh.get("start_2d_mm"), (list, tuple)) and len(eh["start_2d_mm"]) == 2:
                exp_cl = float(eh["start_2d_mm"][ortho_idx])
            elif eh.get("on_part_centerline"):
                exp_cl = round(0.5 * (meas["bounds_mm"][ortho_world_i] + meas["bounds_mm"][ortho_world_i + 3]), 4)
            if exp_cl is not None:
                actual_cl = round(sum(p[ortho_idx] for p in pts2) / len(pts2), 4)
                cl_err = round(actual_cl - exp_cl, 4)
                max_pt_cl_err = max(abs(p[ortho_idx] - exp_cl) for p in pts2)
                if max_pt_cl_err > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_CENTERLINE_MISMATCH",
                        "expected": {f"{ortho_name.lower()}_centerline_mm": exp_cl},
                        "actual": {f"measured_{ortho_name.lower()}_mean_mm": actual_cl, "centers": pts2},
                        "delta_mm": round(max_pt_cl_err, 4),
                        "message": f"线性孔阵中心线坐标不符：实测位于 {ortho_name}={actual_cl:g} mm，与要求 {ortho_name}={exp_cl:g} mm 偏差 {cl_err:+g} mm。",
                        "repair_hint": f"请将线性阵列全部 {cnt} 个孔的 {ortho_name} 坐标严格对齐至 {ortho_name}={exp_cl:g} mm。",
                    })

            # R9.1: Check start coordinate along array axis (`start_mm` / `start_2d_mm`)
            exp_start: float | None = None
            if eh.get("start_mm") is not None:
                exp_start = float(eh["start_mm"])
            elif isinstance(eh.get("start_2d_mm"), (list, tuple)) and len(eh["start_2d_mm"]) == 2:
                exp_start = float(eh["start_2d_mm"][along_idx])
            if exp_start is not None:
                actual_start = along_vals[-1] if dir_sign < 0 else along_vals[0]
                st_err = round(actual_start - exp_start, 4)
                if abs(st_err) > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_START_MISMATCH",
                        "expected": {f"{along_name.lower()}_start_mm": exp_start, "direction": dir_sign},
                        "actual": {f"measured_{along_name.lower()}_start_mm": actual_start, "along_coords_mm": along_vals},
                        "delta_mm": round(abs(st_err), 4),
                        "message": f"线性孔阵首孔起点不符：实测 {along_name} 起点 {actual_start:g} mm，与要求 {along_name}={exp_start:g} mm 偏差 {st_err:+g} mm。",
                        "repair_hint": f"请将首孔 {along_name} 坐标修正为 {exp_start:g} mm，并按步距 {pitch:g} mm 依次排布至 {exp_start + dir_sign * (cnt - 1) * pitch:g} mm。",
                    })

            # R9.1: Check symmetry along array axis (`symmetric_along`)
            if eh.get("symmetric_along"):
                part_ca = round(0.5 * (meas["bounds_mm"][along_world_i] + meas["bounds_mm"][along_world_i + 3]), 4)
                arr_ca = round(0.5 * (along_vals[0] + along_vals[-1]), 4)
                pair_err_a = max(abs(0.5 * (along_vals[k] + along_vals[-1 - k]) - part_ca) for k in range((len(along_vals) + 1) // 2))
                if pair_err_a > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_SYMMETRY_MISMATCH",
                        "expected": {f"{along_name.lower()}_center_mm": part_ca},
                        "actual": {f"measured_{along_name.lower()}_center_mm": arr_ca, "along_coords_mm": along_vals},
                        "delta_mm": round(pair_err_a, 4),
                        "message": f"线性孔阵沿 {along_name} 向未居中对称：孔阵中心 {arr_ca:g} mm vs 零件中心 {part_ca:g} mm（偏心 {arr_ca - part_ca:+g} mm）。",
                        "repair_hint": f"请将线性孔阵整体沿 {along_name} 平移 {part_ca - arr_ca:+g} mm，使两端孔边距相等。",
                    })

            # R9.1: Check explicit / derived absolute coordinates
            exp_centers = eh.get("expected_centers_2d_mm")
            if isinstance(exp_centers, list) and exp_centers:
                _check_expected_centers_1to1(exp_centers, pts2, "线性孔阵")

            for i, hole in matched_lin:
                used_holes.add(i)
                check_hole_depth(eh, hole, hax)
                check_counterbore(eh, i, hole, hax, used_holes)
            if len(failures) == prior_failures:
                checks.append({
                    "id": f"hole_linear_{hidx}",
                    "ok": True,
                    "detail": f"线性孔阵 {cnt}×{d_label.strip() or '孔'} 步距 {pitch:g} mm 起点/中心线与深度全部符合",
                })
            continue

        # Handle R8.1 + R9.1 Counted Ordinary Hole Group (N >= 2 holes, optional centerline/symmetry/coords)
        if gkind == "hole_group" or (int(eh.get("count") or 0) >= 2 and eh.get("center_2d_mm") is None):
            cnt = int(eh.get("count") or 0)
            matched_grp = candidates
            d_label = f" Ø{target_d:g} mm" if target_d is not None else ""
            if len(matched_grp) != cnt:
                failures.append({
                    "code": "HOLE_COUNT_MISMATCH",
                    "expected": {"count": cnt, "diameter_mm": target_d, "axis": hax},
                    "actual": len(matched_grp),
                    "delta_mm": None,
                    "message": f"要求 {cnt} 个{d_label} ({hax.upper()}轴)孔，实测 {len(matched_grp)} 个。",
                    "repair_hint": f"请核对{d_label} 孔组数量，补齐缺失孔或移除多余重复孔。",
                })
                continue
            prior_failures = len(failures)
            u_i, v_i = _PERP_AXES[hax]
            u_name, v_name = _AXIS_NAMES[u_i], _AXIS_NAMES[v_i]
            pts2 = [h["center_2d_mm"] for _, h in matched_grp]
            if eh.get("centerline_mm") is not None:
                cl_ax = str(eh.get("centerline_axis") or "").lower()
                c_idx = 0 if cl_ax == u_name else (1 if cl_ax == v_name else None)
                if c_idx is not None:
                    exp_cl = float(eh["centerline_mm"])
                    max_e = max(abs(p[c_idx] - exp_cl) for p in pts2)
                    if max_e > coord_tol_mm:
                        failures.append({
                            "code": "HOLE_ARRAY_CENTERLINE_MISMATCH",
                            "expected": {f"{cl_ax}_centerline_mm": exp_cl},
                            "actual": pts2,
                            "delta_mm": round(max_e, 4),
                            "message": f"孔组未落在指定中心线 {cl_ax.upper()}={exp_cl:g} mm 上，最大偏差 {max_e:.3f} mm。",
                            "repair_hint": f"请将孔组全部孔心对齐至 {cl_ax.upper()}={exp_cl:g} mm。",
                        })
            part_cu = round(0.5 * (meas["bounds_mm"][u_i] + meas["bounds_mm"][u_i + 3]), 4)
            part_cv = round(0.5 * (meas["bounds_mm"][v_i] + meas["bounds_mm"][v_i + 3]), 4)
            if eh.get("symmetric_x") or eh.get("centered"):
                max_sx = max(min(math.hypot((2 * part_cu - p[0]) - q[0], p[1] - q[1]) for q in pts2) for p in pts2)
                if max_sx > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_SYMMETRY_MISMATCH",
                        "expected": {f"{u_name}_symmetry_center_mm": part_cu},
                        "actual": pts2,
                        "delta_mm": round(max_sx, 4),
                        "message": f"孔组关于 {u_name.upper()}={part_cu:g} mm 不对称（最大镜像偏差 {max_sx:.3f} mm）。",
                        "repair_hint": f"请将孔组按零件中心线 {u_name.upper()}={part_cu:g} mm 左右对称布置。",
                    })
            if eh.get("symmetric_y") or eh.get("centered"):
                max_sy = max(min(math.hypot(p[0] - q[0], (2 * part_cv - p[1]) - q[1]) for q in pts2) for p in pts2)
                if max_sy > coord_tol_mm:
                    failures.append({
                        "code": "HOLE_ARRAY_SYMMETRY_MISMATCH",
                        "expected": {f"{v_name}_symmetry_center_mm": part_cv},
                        "actual": pts2,
                        "delta_mm": round(max_sy, 4),
                        "message": f"孔组关于 {v_name.upper()}={part_cv:g} mm 不对称（最大镜像偏差 {max_sy:.3f} mm）。",
                        "repair_hint": f"请将孔组按零件中心线 {v_name.upper()}={part_cv:g} mm 上下对称布置。",
                    })
            if isinstance(eh.get("expected_centers_2d_mm"), list) and eh["expected_centers_2d_mm"]:
                _check_expected_centers_1to1(eh["expected_centers_2d_mm"], pts2, "孔组")
            for i, hole in matched_grp:
                used_holes.add(i)
                check_hole_depth(eh, hole, hax)
                check_counterbore(eh, i, hole, hax, used_holes)
            if len(failures) == prior_failures:
                checks.append({"id": f"hole_group_{hidx}", "ok": True, "detail": f"孔组 {hax.upper()}轴/{side or '任意面'} {cnt}×{d_label.strip() or '孔'} 数量、对称与深度全部符合"})
            continue

        # Individual hole matching
        cands = [(i, h) for i, h in enumerate(meas["holes"]) if i not in used_holes and h["axis"] == hax]
        if not cands:
            # Check if holes exist on a DIFFERENT axis so we give an ultra-specific axis hint!
            other_ax = sorted({h["axis"] for h in meas["holes"] if h["axis"] != hax})
            diameter_label = f" Ø{target_d:g} mm" if target_d is not None else ""
            failures.append({
                "code": "HOLE_MISSING",
                "expected": eh,
                "actual": [{"axis": h["axis"], "center_2d_mm": h.get("center_2d_mm"), "diameter_mm": h["diameter_mm"]} for h in meas["holes"]],
                "delta_mm": None,
                "message": (
                    f"未在全局 {hax.upper()} 轴找到要求孔{diameter_label}"
                    + (f" 位于 {eh['center_2d_mm']}" if eh.get("center_2d_mm") else "")
                    + (f"（但检测到 {other_ax} 轴向孔）" if other_ax else "")
                    + "。"
                ),
                "repair_hint": (
                    f"请检查孔特征基准面：沿全局 {hax.upper()} 轴打孔必须使用对应基准面（Z 轴用 plane='front' 或 on='BASE.top'），并核对孔心坐标与孔径{diameter_label}。"
                ),
            })
            continue

        expected_center = eh.get("center_2d_mm")
        expected_span = eh.get("span_mm")

        def _hole_errors(hole):
            pos = math.dist(hole["center_2d_mm"], expected_center) if expected_center is not None else 0.0
            dia = abs(hole["diameter_mm"] - target_d) if target_d is not None else 0.0
            span = max(abs(a - b) for a, b in zip(hole["span_mm"], expected_span)) if expected_span else 0.0
            return pos, dia, span

        def _hole_score(pair):
            pos, dia, span = _hole_errors(pair[1])
            if expected_span:
                return (pos > coord_tol_mm, dia > diameter_tol_mm, span, pos, dia)
            return (pos, dia)

        best_i, best_h = min(cands, key=_hole_score)
        pos_err, _, span_err = _hole_errors(best_h)
        pos_err = round(pos_err, 4)
        span_err = round(span_err, 4)

        used_holes.add(best_i)
        h_ok = True
        if pos_err > coord_tol_mm:
            h_ok = False
            failures.append({
                "code": "HOLE_POS_MISMATCH",
                "expected": eh["center_2d_mm"],
                "actual": best_h["center_2d_mm"],
                "delta_mm": pos_err,
                "message": f"孔心坐标实测 {best_h['center_2d_mm']}，与要求 {eh['center_2d_mm']} 偏差 {pos_err:.3f} mm。",
                "repair_hint": f"请将孔位 positions 修正为全局坐标 {eh['center_2d_mm']}（注意基准面局部坐标与全局坐标映射）。",
            })

        if target_d is not None:
            dia_err = round(best_h["diameter_mm"] - target_d, 4)
            if abs(dia_err) > diameter_tol_mm:
                h_ok = False
                failures.append({
                    "code": "HOLE_DIAMETER_MISMATCH",
                    "expected": target_d,
                    "actual": best_h["diameter_mm"],
                    "delta_mm": dia_err,
                    "message": f"孔 {best_h['center_2d_mm']} 实测直径 Ø{best_h['diameter_mm']:g} mm，与要求 Ø{target_d:g} mm 偏差 {dia_err:+g} mm。",
                    "repair_hint": f"请将该孔 diameter 修正为 {target_d:g} mm（注意不要把半径当直径或误套通孔间隙表）。",
                })

        if expected_span and span_err > coord_tol_mm:
            h_ok = False
            failures.append({
                "code": "HOLE_SPAN_MISMATCH",
                "expected": expected_span,
                "actual": best_h["span_mm"],
                "delta_mm": span_err,
                "message": f"孔 {best_h['center_2d_mm']} 沿 {hax.upper()} 轴的范围实测 {best_h['span_mm']}，要求 {expected_span} mm。",
                "repair_hint": "请核对孔的进刀面、终止面及对应壁段的轴向坐标。",
            })

        before_depth = len(failures)
        check_hole_depth(eh, best_h, hax)
        check_counterbore(eh, best_i, best_h, hax, used_holes)
        h_ok = h_ok and len(failures) == before_depth

        if h_ok:
            checks.append({
                "id": f"hole_{hidx}",
                "ok": True,
                "detail": (
                    f"孔 {best_h['center_2d_mm']} Ø{best_h['diameter_mm']:g} "
                    + ("通孔" if best_h["is_through"] else f"盲孔深 {best_h['depth_mm']:g} / 留底 {best_h['floor_thickness_mm']:g} mm")
                ),
            })

    # Optional strict total hole count check (deduplicating coaxial counterbore cylinders)
    exp_total_holes = req.get("expected_total_holes")
    if isinstance(exp_total_holes, int) and exp_total_holes >= 0:
        uniq_axes: list[tuple[str, float, float]] = []
        for h in meas["holes"]:
            cx, cy = h.get("center_2d_mm") or (0.0, 0.0)
            if not any(ax == h["axis"] and math.hypot(cx - ux, cy - uy) <= coord_tol_mm for ax, ux, uy in uniq_axes):
                uniq_axes.append((h["axis"], cx, cy))
        if len(uniq_axes) != exp_total_holes:
            failures.append({
                "code": "HOLE_COUNT_MISMATCH",
                "expected": exp_total_holes,
                "actual": len(uniq_axes),
                "delta_mm": None,
                "message": f"零件总孔数（同轴阶梯孔合并计 1 处）实测 {len(uniq_axes)} 处，与要求 {exp_total_holes} 处不符。",
                "repair_hint": f"请检查是否漏打孔或存在多余孔，使总孔数精确为 {exp_total_holes} 处。",
            })
        else:
            checks.append({"id": "total_hole_count", "ok": True, "detail": f"总孔数 {len(uniq_axes)} 处符合"})

    # 5b. R8.1 Feature Completeness Audit against Schema v2 instruction & build warnings
    completeness = audit_instruction_completeness(
        instruction,
        meas,
        build_warnings=build_warnings,
        coord_tol_mm=coord_tol_mm,
        diameter_tol_mm=diameter_tol_mm,
        depth_tol_mm=depth_tol_mm,
    )
    if completeness["checked"]:
        existing_codes = {f.get("code") for f in failures}
        for f in completeness["failures"]:
            if f.get("code") not in existing_codes or f.get("code") == "FEATURE_SKIPPED":
                failures.append(f)
        checks.extend(completeness["checks"])

    # 5c. R10.7 Unauthorized Extra Modifier Gate (forbid unrequested extra fillet/chamfer)
    allowed_mods = req.get("allowed_modifiers")
    if isinstance(allowed_mods, list) and isinstance(instruction, dict) and not req.get("allow_unrequested_modifiers"):
        allowed_set = {str(m).strip().lower() for m in allowed_mods}
        extra_by_op: dict[str, list[str]] = {"fillet": [], "chamfer": []}
        for f in (instruction.get("features") or []):
            if not isinstance(f, dict):
                continue
            fop = str(f.get("op") or "").strip().lower()
            if fop in extra_by_op and fop not in allowed_set:
                extra_by_op[fop].append(str(f.get("id") or fop))
        if "fillet" not in allowed_set and isinstance(instruction.get("fillets"), list) and instruction["fillets"]:
            extra_by_op["fillet"].extend(f"fillets[{idx}]" for idx in range(len(instruction["fillets"])))
        for mod_op, bad_fids in extra_by_op.items():
            if not bad_fids:
                continue
            mod_cn = "圆角 (fillet)" if mod_op == "fillet" else "倒角 (chamfer)"
            failures.append({
                "code": "UNREQUESTED_MODIFIER_FEATURE",
                "expected": {"allowed_modifiers": sorted(allowed_set)},
                "actual": {"op": mod_op, "feature_ids": bad_fids},
                "delta_mm": None,
                "message": (
                    f"原始需求或工程图未要求{mod_cn}，但建模指令擅自添加了 {mod_op} 特征"
                    f"（{', '.join(bad_fids)}），会导致外形缺料与真值偏差。"
                ),
                "repair_hint": (
                    f"请直接删除擅自添加的 {mod_op} 特征（{', '.join(bad_fids)}），"
                    "严禁画蛇添足，保持原始需求/工程图要求的棱边尖角与精确尺寸。"
                ),
            })

    # 5d. R10.7 Drawing Blueprint Verification & Transcribed-Mark STEP Cross-Check (always STEP-verified & repairable!)
    if req.get("drawing_blueprint_missing"):
        bp_err = str(req.get("blueprint_error") or "Stage-1 工程图蓝图未能完成提取").strip()
        failures.append({
            "code": "DRAWING_BLUEPRINT_UNVERIFIED",
            "expected": "verified Stage-1 drawing blueprint & geometry_requirements",
            "actual": {"blueprint_missing": True, "error": bp_err},
            "delta_mm": None,
            "message": f"工程图结构化蓝图缺失（{bp_err}），无法独立核验图纸特征与尺寸，禁止静默放行。",
            "repair_hint": "请重新执行完整读图蓝图提取或补充明确的几何验收要求后再验收放行。",
        })
    for cb_mark in (req.get("expected_counterbore_marks") or []):
        if not isinstance(cb_mark, dict):
            continue
        m_cbd = float(cb_mark["cb_diameter_mm"]) if isinstance(cb_mark.get("cb_diameter_mm"), (int, float)) else None
        m_cbdep = float(cb_mark["cb_depth_mm"]) if isinstance(cb_mark.get("cb_depth_mm"), (int, float)) else None
        m_cnt = int(cb_mark["count"]) if isinstance(cb_mark.get("count"), int) and cb_mark["count"] >= 1 else 1
        # Detect coaxial counterbore steps in measured STEP B-rep
        step_cbs: list[dict[str, Any]] = []
        for h_cb in meas["holes"]:
            if h_cb.get("is_through"):
                continue
            if m_cbd is not None and abs(float(h_cb.get("diameter_mm") or 0.0) - m_cbd) > diameter_tol_mm:
                continue
            # Must share axis & center with a smaller coaxial inner bore
            cx, cy = h_cb.get("center_2d_mm") or (0.0, 0.0)
            has_inner = any(
                h_in is not h_cb
                and h_in.get("axis") == h_cb.get("axis")
                and float(h_in.get("diameter_mm") or 0.0) < float(h_cb.get("diameter_mm") or 0.0) - diameter_tol_mm
                and math.hypot((h_in.get("center_2d_mm") or (0.0, 0.0))[0] - cx, (h_in.get("center_2d_mm") or (0.0, 0.0))[1] - cy) <= coord_tol_mm
                for h_in in meas["holes"]
            )
            if has_inner:
                step_cbs.append(h_cb)
        if len(step_cbs) < m_cnt:
            if not any(f.get("code") == "COUNTERBORE_MISSING" for f in failures):
                desc_cb = f"Ø{m_cbd:g}" + (f"×{m_cbdep:g}" if m_cbdep is not None else "") if m_cbd is not None else "平底沉头"
                failures.append({
                    "code": "COUNTERBORE_MISSING",
                    "expected": cb_mark,
                    "actual": len(step_cbs),
                    "delta_mm": None,
                    "message": f"工程图抄录标注包含 {m_cnt} 处沉头孔（{desc_cb}），但导出 STEP 仅实测到 {len(step_cbs)} 处同轴沉头阶梯。",
                    "repair_hint": f"请对照工程图剖视图补齐全部 {m_cnt} 处平底沉头孔（op='hole', type='counterbore', diameter, cb_diameter, cb_depth），勿仅打直通孔或遗漏内孔台阶。",
                })
        else:
            if m_cbdep is not None:
                bad_deps = [h for h in step_cbs if abs(float(h.get("depth_mm") or 0.0) - m_cbdep) > depth_tol_mm]
                if bad_deps and not any(f.get("code") == "COUNTERBORE_DEPTH_MISMATCH" for f in failures):
                    failures.append({
                        "code": "COUNTERBORE_DEPTH_MISMATCH",
                        "expected": m_cbdep,
                        "actual": [h.get("depth_mm") for h in bad_deps],
                        "delta_mm": round(max(abs(float(h.get("depth_mm") or 0.0) - m_cbdep) for h in bad_deps), 4),
                        "message": f"工程图抄录沉头深 {m_cbdep:g} mm，但 STEP 实测沉头深为 {[h.get('depth_mm') for h in bad_deps]} mm。",
                        "repair_hint": f"请将沉头孔 cb_depth 修正为 {m_cbdep:g} mm。",
                    })
            if cb_mark.get("entry_side"):
                exp_es = str(cb_mark["entry_side"])
                wrong_es = [h for h in step_cbs if h.get("entry_side") != exp_es]
                if wrong_es and not any(f.get("code") == "COUNTERBORE_DIRECTION_MISMATCH" for f in failures):
                    failures.append({
                        "code": "COUNTERBORE_DIRECTION_MISMATCH",
                        "expected": exp_es,
                        "actual": [h.get("entry_side") for h in wrong_es],
                        "delta_mm": None,
                        "message": f"工程图沉头孔进刀面应为 {exp_es}，但 STEP 实测进刀面为 {[h.get('entry_side') for h in wrong_es]}。",
                        "repair_hint": "请核对沉头孔所在的基准面与进刀方向（顶面 +Z 还是底面 -Z），勿倒打沉头。",
                    })

    # 6. Remaining floor & radial wall thickness guards (explicit or non-negative breakout guard)
    req_min_floor = max(float(min_floor_mm or 0.0), float(req.get("min_floor_thickness_mm") or 0.0))
    req_min_wall = max(float(min_wall_mm or 0.0), float(req.get("min_wall_thickness_mm") or 0.0))
    ws = meas["wall_summary"]

    if req_min_floor > 0.0 and ws["min_blind_floor_mm"] is not None:
        if ws["min_blind_floor_mm"] + 1e-4 < req_min_floor:
            failures.append({
                "code": "THIN_FLOOR",
                "expected": f">= {req_min_floor:g} mm",
                "actual": ws["min_blind_floor_mm"],
                "delta_mm": round(ws["min_blind_floor_mm"] - req_min_floor, 4),
                "message": f"实测最小盲孔/盲槽剩余底厚 {ws['min_blind_floor_mm']:g} mm，低于要求下限 {req_min_floor:g} mm。",
                "repair_hint": f"请减小盲孔/盲槽深度或增加底板厚度，保证剩余底厚至少 {req_min_floor:g} mm。",
            })
        else:
            checks.append({"id": "min_floor", "ok": True, "detail": f"最小剩余底厚 {ws['min_blind_floor_mm']:g} mm >= {req_min_floor:g} mm"})

    flush_count = sum(bool(h.get("flush_spotface")) for h in meas["holes"])
    if flush_count:
        checks.append({"id": "flush_spotfaces", "ok": True,
                       "detail": f"{flush_count} 处浅锪平与同心外圆平齐，主孔仍参与壁厚检查"})
    if meas.get("channel_junctions"):
        checks.append({"id": "channel_junctions", "ok": True,
                       "detail": f"{len(meas['channel_junctions'])} 处流道与内腔共用开口及槽底边界"})

    for label_w, val_w, code_w in (
        ("孔到外边缘最小壁厚", ws["min_hole_to_edge_mm"], "THIN_EDGE_WALL"),
        ("相邻孔间最小壁厚", ws["min_hole_to_hole_mm"], "THIN_HOLE_LIGAMENT"),
        ("盲腔最小侧壁厚", ws["min_pocket_side_wall_mm"], "THIN_POCKET_WALL"),
    ):
        if val_w is None:
            continue
        # Always flag zero/negative breakout (<= 0.01 mm) AND explicit min_wall threshold violations
        threshold = max(0.01, req_min_wall)
        if val_w < threshold - 1e-4:
            failures.append({
                "code": code_w,
                "expected": f">= {threshold:g} mm",
                "actual": val_w,
                "delta_mm": round(val_w - threshold, 4),
                "message": f"实测{label_w}为 {val_w:g} mm，低于安全下限 {threshold:g} mm（存在穿壁或薄壁风险）。",
                "repair_hint": "请检查孔心坐标、孔径或盲腔边界是否越界或过近，确保四周保留足够剩余壁厚。",
            })
        elif req_min_wall > 0.0:
            checks.append({"id": code_w.lower(), "ok": True, "detail": f"{label_w} {val_w:g} mm >= {req_min_wall:g} mm"})

    # 6b. P1 Measured Fillet (R) & Chamfer (C×45°) B-rep Size Verification
    exp_fillets = list(req.get("expected_fillets") or [])
    exp_chamfers = list(req.get("expected_chamfers") or [])
    meas_fillets = list(meas.get("fillets") or [])
    meas_chamfers = list(meas.get("chamfers") or [])

    # Also extract numeric fillet/chamfer sizes from parsed_constraints when STEP actually has measured edge finishes
    nl_fillet_r: list[float] = []
    nl_chamfer_c: list[float] = []
    for c_it in (req.get("parsed_constraints") or []):
        if c_it.get("polarity", "required") != "required":
            continue
        ck = c_it.get("kind")
        cv = str(c_it.get("value") or "")
        if ck == "fillet":
            m_r = re.search(rf"R\s*({_POS_NUM})", cv, re.I)
            if m_r:
                nl_fillet_r.append(float(m_r.group(1)))
        elif ck == "chamfer":
            m_c = re.search(rf"(?:C\s*({_POS_NUM})|({_POS_NUM})\s*[×xX]\s*45)", cv, re.I)
            if m_c:
                nl_chamfer_c.append(float(m_c.group(1) or m_c.group(2)))

    for ef in exp_fillets:
        tgt_r = float(ef.get("radius_mm") or 0.0)
        if tgt_r <= 0:
            continue
        tol_r = max(0.15, 0.08 * tgt_r)
        if not meas_fillets:
            failures.append({
                "code": "FILLET_MISSING",
                "expected": {"radius_mm": tgt_r},
                "actual": [],
                "delta_mm": None,
                "message": f"要求圆角 R{tgt_r:g} mm，但导出 STEP 中未实测到任何圆角过渡面。",
                "repair_hint": f"请检查 op='fillet' 的 target 选边是否命中有效棱边，并确认半径 R{tgt_r:g} mm 未超出局部壁厚。",
            })
        elif not any(abs(float(mf["radius_mm"]) - tgt_r) <= tol_r for mf in meas_fillets):
            best_mf = min(meas_fillets, key=lambda mf: abs(float(mf["radius_mm"]) - tgt_r))
            failures.append({
                "code": "FILLET_RADIUS_MISMATCH",
                "expected": tgt_r,
                "actual": [mf["radius_mm"] for mf in meas_fillets],
                "delta_mm": round(float(best_mf["radius_mm"]) - tgt_r, 4),
                "message": f"要求圆角 R{tgt_r:g} mm，但 STEP 实测圆角半径为 {[mf['radius_mm'] for mf in meas_fillets]} mm。",
                "repair_hint": f"请将 fillet 特征的 radius 修正为 {tgt_r:g} mm。",
            })
        else:
            checks.append({"id": f"fillet_R{tgt_r:g}", "ok": True, "detail": f"实测圆角 R{tgt_r:g} mm 匹配"})

    if not exp_fillets and nl_fillet_r and meas_fillets:
        for tgt_r in nl_fillet_r:
            tol_r = max(0.15, 0.08 * tgt_r)
            if not any(abs(float(mf["radius_mm"]) - tgt_r) <= tol_r for mf in meas_fillets):
                best_mf = min(meas_fillets, key=lambda mf: abs(float(mf["radius_mm"]) - tgt_r))
                failures.append({
                    "code": "FILLET_RADIUS_MISMATCH",
                    "expected": tgt_r,
                    "actual": [mf["radius_mm"] for mf in meas_fillets],
                    "delta_mm": round(float(best_mf["radius_mm"]) - tgt_r, 4),
                    "message": f"需求指定圆角 R{tgt_r:g} mm，但 STEP 实测圆角半径为 {[mf['radius_mm'] for mf in meas_fillets]} mm。",
                    "repair_hint": f"请将 fillet 特征的 radius 修正为 {tgt_r:g} mm。",
                })
            else:
                checks.append({"id": f"fillet_R{tgt_r:g}", "ok": True, "detail": f"实测圆角 R{tgt_r:g} mm 匹配"})

    for ec in exp_chamfers:
        tgt_c = float(ec.get("size_mm") or 0.0)
        if tgt_c <= 0:
            continue
        tol_c = max(0.15, 0.10 * tgt_c)
        if not meas_chamfers:
            failures.append({
                "code": "CHAMFER_MISSING",
                "expected": {"size_mm": tgt_c, "angle_deg": 45.0},
                "actual": [],
                "delta_mm": None,
                "message": f"要求倒角 C{tgt_c:g}（{tgt_c:g}×45°），但导出 STEP 中未实测到 45° 倒角斜面。",
                "repair_hint": f"请检查 op='chamfer' 的 target 选边是否命中有效棱边，并确认倒角值 {tgt_c:g} mm 未超界。",
            })
        elif not any(abs(float(mc["size_mm"]) - tgt_c) <= tol_c for mc in meas_chamfers):
            best_mc = min(meas_chamfers, key=lambda mc: abs(float(mc["size_mm"]) - tgt_c))
            failures.append({
                "code": "CHAMFER_SIZE_MISMATCH",
                "expected": tgt_c,
                "actual": [mc["size_mm"] for mc in meas_chamfers],
                "delta_mm": round(float(best_mc["size_mm"]) - tgt_c, 4),
                "message": f"要求倒角 C{tgt_c:g} mm，但 STEP 实测 45° 倒角为 {[mc['size_mm'] for mc in meas_chamfers]} mm。",
                "repair_hint": f"请将 chamfer 特征的 distance 修正为 {tgt_c:g} mm。",
            })
        else:
            checks.append({"id": f"chamfer_C{tgt_c:g}", "ok": True, "detail": f"实测倒角 C{tgt_c:g}×45° 匹配"})

    if not exp_chamfers and nl_chamfer_c and meas_chamfers:
        for tgt_c in nl_chamfer_c:
            tol_c = max(0.15, 0.10 * tgt_c)
            if not any(abs(float(mc["size_mm"]) - tgt_c) <= tol_c for mc in meas_chamfers):
                best_mc = min(meas_chamfers, key=lambda mc: abs(float(mc["size_mm"]) - tgt_c))
                failures.append({
                    "code": "CHAMFER_SIZE_MISMATCH",
                    "expected": tgt_c,
                    "actual": [mc["size_mm"] for mc in meas_chamfers],
                    "delta_mm": round(float(best_mc["size_mm"]) - tgt_c, 4),
                    "message": f"需求指定倒角 C{tgt_c:g} mm，但 STEP 实测 45° 倒角为 {[mc['size_mm'] for mc in meas_chamfers]} mm。",
                    "repair_hint": f"请将 chamfer 特征的 distance 修正为 {tgt_c:g} mm。",
                })
            else:
                checks.append({"id": f"chamfer_C{tgt_c:g}", "ok": True, "detail": f"实测倒角 C{tgt_c:g}×45° 匹配"})

    has_any_req = bool(
        exp_ax or exp_bounds or exp_dims or req.get("expected_outer_steps")
        or raw_hole_specs or req.get("expected_pockets")
        or exp_fillets or exp_chamfers
        or isinstance(exp_total_holes, int) or completeness["checked"]
        or req_min_floor > 0.0 or req_min_wall > 0.0
        or req.get("drawing_blueprint_missing")
        or req.get("expected_counterbore_marks")
        or isinstance(allowed_mods, list)
    )
    if failures:
        nl_constraint_parser.attach_failure_provenance(failures, req.get("parsed_constraints"))
        status = "FAIL"
        passed = False
    elif not has_any_req and review_items:
        status = "REVIEW_REQUIRED"
        passed = True
    elif not has_any_req:
        status = "NOT_APPLICABLE"
        passed = True
    elif review_items:
        status = "PASS_WITH_REVIEW"
        passed = True
    else:
        status = "PASS"
        passed = True

    return {
        "ok": True,
        "passed": passed,
        "status": status,
        "checks": checks,
        "failures": failures,
        "review_items": review_items,
        "constraint_ir": req.get("constraint_ir"),
        "constraint_coverage": req.get("constraint_coverage"),
        "feature_completeness": completeness,
        "measurement": meas,
        "requirements": req,
    }


def format_acceptance_feedback_for_ai(acceptance: dict[str, Any]) -> str:
    """Format measured STEP acceptance deviations into a concise, actionable AI repair prompt block."""
    if not isinstance(acceptance, dict):
        return ""
    failures = acceptance.get("failures") or []
    meas = acceptance.get("measurement") or {}
    if not failures:
        return ""
    lines = [
        "【独立 OpenCASCADE STEP 实测验收未通过 — 必须按以下实测几何偏差定点修模】",
        f"- 实测实体数：{meas.get('body_count')}；实测外包络 bounds_mm：{meas.get('bounds_mm')}；三向外形 dims_mm：{meas.get('dims_mm')}；实测主轴：{meas.get('dominant_axis')}",
    ]
    ws = meas.get("wall_summary") or {}
    if any(v is not None for v in ws.values()):
        lines.append(
            f"- 实测壁厚摘要：最小盲底厚={ws.get('min_blind_floor_mm')} mm，"
            f"孔到边缘={ws.get('min_hole_to_edge_mm')} mm，孔间壁厚={ws.get('min_hole_to_hole_mm')} mm，盲腔侧壁={ws.get('min_pocket_side_wall_mm')} mm"
        )
    for idx, f in enumerate(failures, 1):
        lines.append(f"{idx}. [{f.get('code')}] {f.get('message')}")
        if f.get("repair_hint"):
            lines.append(f"   → 修正指引：{f['repair_hint']}")
    return "\n".join(lines)
