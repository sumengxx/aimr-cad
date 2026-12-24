# -*- coding: utf-8 -*-
"""Schema v2 Feature-Tree vs STEP B-rep Completeness Audit Gate.

Extracted from `occ_acceptance.py` (P2 modular architecture):
  - Audits declared Schema v2 features (`hole`, `pattern`, `mirror`, counterbore
    depths & entry directions) and build warnings against independent STEP B-rep
    measurements to catch silently skipped cuts or dropped array instances.

Zero SolidWorks COM calls (`sw_solver_calls = 0`).
"""

from __future__ import annotations

import math
import re
from typing import Any

try:
    from core.occ_step_measurement import _entry_side_label
except ImportError:
    from src.core.occ_step_measurement import _entry_side_label


def audit_instruction_completeness(
    instruction: dict[str, Any] | None,
    meas: dict[str, Any],
    *,
    build_warnings: list[str] | None = None,
    coord_tol_mm: float = 0.05,
    diameter_tol_mm: float = 0.05,
    depth_tol_mm: float = 0.05,
) -> dict[str, Any]:
    """R8.1 Feature Completeness Audit: compare intended Schema v2 feature tree vs independent STEP B-rep.

    Detects silently skipped features, dropped pattern/array instances, missing holes, and missing
    counterbores without generating false positives on outer arc notches or cosmetic modifiers.
    """
    failures: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    skipped_warns: list[str] = []

    for w in build_warnings or []:
        ws = str(w or "").strip()
        if not ws:
            continue
        if re.search(r"跳过|未产生有效切除|skipped|empty\s+cut|cut\s+missed|failed\s+to\s+cut|未切到", ws, re.I):
            skipped_warns.append(ws)
    if skipped_warns:
        failures.append({
            "code": "FEATURE_SKIPPED",
            "expected": "all declared features executed cleanly",
            "actual": skipped_warns,
            "delta_mm": None,
            "message": f"建模过程存在被跳过或未生效的特征告警（{len(skipped_warns)} 项）：{'；'.join(skipped_warns[:3])}",
            "repair_hint": "请检查被跳过特征的基准面、草图轮廓或引用面 on 是否有效，确保全部声明特征真实参与实体构建。",
        })

    if not isinstance(instruction, dict) or not isinstance(instruction.get("features"), list):
        return {
            "checked": bool(skipped_warns),
            "ok": not failures,
            "intended_hole_count": 0,
            "measured_hole_count": len(meas.get("holes") or []),
            "intended_counterbores": 0,
            "measured_counterbores": 0,
            "skipped_warnings": skipped_warns,
            "checks": checks,
            "failures": failures,
        }

    feats = [f for f in instruction["features"] if isinstance(f, dict)]
    feat_map = {str(f.get("id") or f"F{i+1}"): f for i, f in enumerate(feats)}
    bounds = meas.get("bounds_mm") if isinstance(meas.get("bounds_mm"), list) and len(meas.get("bounds_mm")) == 6 else None

    # Base per-feature hole records: fid -> {"count": int, "diameter": float, "counterbore": dict|None}
    feat_holes: dict[str, dict[str, Any]] = {}
    for idx, f in enumerate(feats):
        fid = str(f.get("id") or f"F{idx+1}")
        op = str(f.get("op") or "").strip().lower()
        if op == "hole":
            dia = f.get("diameter")
            if isinstance(dia, (int, float)) and float(dia) > 0:
                pos = f.get("positions")
                cnt = len(pos) if isinstance(pos, list) and len(pos) > 0 else 1
                cb = None
                if str(f.get("type") or "").strip().lower() == "counterbore":
                    cbd = f.get("cb_diameter")
                    cbdep = f.get("cb_depth")
                    if isinstance(cbd, (int, float)) and isinstance(cbdep, (int, float)) and float(cbd) > float(dia):
                        cb = {"cb_diameter_mm": round(float(cbd), 4), "cb_depth_mm": round(float(cbdep), 4)}
                feat_holes[fid] = {
                    "count": cnt,
                    "diameter": round(float(dia), 4),
                    "counterbore": cb,
                    "op": "hole",
                }
        elif op == "cut":
            prof = f.get("profile") if isinstance(f.get("profile"), dict) else {}
            if str(prof.get("type") or "").strip().lower() == "circle":
                r = prof.get("r")
                if isinstance(r, (int, float)) and float(r) > 0:
                    cx = float(prof.get("cx") or 0.0)
                    cy = float(prof.get("cy") or 0.0)
                    rf = float(r)
                    # Only count circular cuts whose entire circle lies strictly inside the outer solid
                    # (so outer edge arc notches are never falsely flagged as missing full circular holes)
                    plane = str(f.get("plane") or "front").strip().lower()
                    inside_solid = True
                    if bounds is not None and not f.get("on"):
                        u_i, v_i = {"front": (0, 1), "top": (0, 2), "right": (1, 2)}.get(plane, (0, 1))
                        if (cx - rf < bounds[u_i] + 0.05 or cx + rf > bounds[u_i + 3] - 0.05
                                or cy - rf < bounds[v_i] + 0.05 or cy + rf > bounds[v_i + 3] - 0.05):
                            inside_solid = False
                    if inside_solid:
                        feat_holes[fid] = {
                            "count": 1,
                            "diameter": round(2.0 * rf, 4),
                            "counterbore": None,
                            "op": "cut_circle",
                        }

    # Expand pattern & mirror multipliers referencing hole/cut features
    expanded_by_fid: dict[str, dict[str, Any]] = {k: dict(v) for k, v in feat_holes.items()}
    for f in feats:
        op = str(f.get("op") or "").strip().lower()
        if op == "pattern":
            target = str(f.get("target") or f.get("source") or "").strip()
            if target in expanded_by_fid:
                ptype = str(f.get("type") or "linear").strip().lower()
                if ptype == "circular":
                    mult = int(f.get("count") or 1)
                else:
                    cx_n = int(f.get("count_x") or f.get("count") or 1)
                    cy_n = int(f.get("count_y") or 1)
                    mult = max(1, cx_n) * max(1, cy_n)
                if mult > 1:
                    base_cnt = feat_holes[target]["count"]
                    expanded_by_fid[target]["count"] = max(expanded_by_fid[target]["count"], base_cnt * mult)
        elif op == "mirror":
            target = str(f.get("target") or f.get("source") or "").strip()
            targets = [target] if target else [str(t) for t in (f.get("targets") or []) if str(t).strip()]
            for t in targets:
                if t in expanded_by_fid:
                    expanded_by_fid[t]["count"] *= 2

    # Group intended hole counts by diameter bucket (ignoring coaxial counterbore outer steps)
    intended_by_d: dict[float, int] = {}
    intended_cbs: list[tuple[float, float, float, int]] = []  # (in_d, cb_d, cb_dep, cnt)
    for rec in expanded_by_fid.values():
        d_key = round(rec["diameter"], 2)
        intended_by_d[d_key] = intended_by_d.get(d_key, 0) + int(rec["count"])
        if rec.get("counterbore"):
            cb = rec["counterbore"]
            intended_cbs.append((rec["diameter"], cb["cb_diameter_mm"], cb["cb_depth_mm"], int(rec["count"])))

    meas_holes = meas.get("holes") or []
    intended_total = sum(intended_by_d.values())
    intended_cb_total = sum(x[3] for x in intended_cbs)
    measured_cb_total = 0

    for d_key, exp_cnt in sorted(intended_by_d.items()):
        actual_cnt = sum(1 for h in meas_holes if abs(float(h.get("diameter_mm") or 0.0) - d_key) <= diameter_tol_mm)
        if actual_cnt < exp_cnt:
            failures.append({
                "code": "FEATURE_COMPLETENESS_MISMATCH",
                "expected": {"diameter_mm": d_key, "intended_count": exp_cnt},
                "actual": actual_cnt,
                "delta_mm": None,
                "message": (
                    f"特征完整性核验未通过：特征树声明 Ø{d_key:g} mm 孔共 {exp_cnt} 个，"
                    f"但导出 STEP 中仅实测到 {actual_cnt} 个（存在阵列/孔位漏切、切空或被后续实体覆盖）。"
                ),
                "repair_hint": (
                    f"请检查 Ø{d_key:g} mm 孔及对应 pattern/mirror 特征的起点面、阵列步距与方向，"
                    f"确保全部 {exp_cnt} 个孔真实切入实体且未被后续增材凸台封堵。"
                ),
            })

    # Verify declared counterbore outer steps exist coaxially in STEP
    for in_d, cb_d, cb_dep, exp_cnt in intended_cbs:
        cb_matches = 0
        for h_in in meas_holes:
            if abs(float(h_in.get("diameter_mm") or 0.0) - in_d) > diameter_tol_mm:
                continue
            for h_cb in meas_holes:
                if h_cb is h_in or h_cb.get("axis") != h_in.get("axis"):
                    continue
                if abs(float(h_cb.get("diameter_mm") or 0.0) - cb_d) > diameter_tol_mm:
                    continue
                if "center_2d_mm" in h_in and "center_2d_mm" in h_cb:
                    if math.hypot(h_in["center_2d_mm"][0] - h_cb["center_2d_mm"][0], h_in["center_2d_mm"][1] - h_cb["center_2d_mm"][1]) <= coord_tol_mm:
                        cb_matches += 1
                        break
        measured_cb_total += cb_matches
        if cb_matches < exp_cnt:
            failures.append({
                "code": "COUNTERBORE_MISSING",
                "expected": {"cb_diameter_mm": cb_d, "cb_depth_mm": cb_dep, "inner_diameter_mm": in_d, "count": exp_cnt},
                "actual": cb_matches,
                "delta_mm": None,
                "message": f"特征树声明 {exp_cnt} 处沉头孔（Ø{cb_d:g} 深 {cb_dep:g} 配 Ø{in_d:g}），STEP 实测仅 {cb_matches} 处。",
                "repair_hint": f"请检查 counterbore 特征的 cb_diameter={cb_d:g}、cb_depth={cb_dep:g} 及阵列展开是否完整。",
            })

    # R10.3: Cross-check declared machining entry face (`on='BASE.top'/'.bottom'/'.right'/'.left'`) vs measured STEP entry_side
    _front_face_to_dir = {
        "top": ("z", "max"),
        "bottom": ("z", "min"),
        "right": ("x", "max"),
        "left": ("x", "min"),
        "back": ("y", "max"),
        "front": ("y", "min"),
    }
    for f in feats:
        op = str(f.get("op") or "").strip().lower()
        if op != "hole":
            continue
        on_spec = f.get("on")
        if isinstance(on_spec, str) and "." in on_spec:
            tgt_id, face_kind = on_spec.rsplit(".", 1)
        elif isinstance(on_spec, dict):
            tgt_id, face_kind = str(on_spec.get("target") or ""), str(on_spec.get("kind") or "")
        else:
            continue
        tgt_feat = feat_map.get(tgt_id)
        if not isinstance(tgt_feat, dict) or str(tgt_feat.get("plane") or "front").lower() != "front":
            continue
        dir_pair = _front_face_to_dir.get(face_kind.lower())
        if not dir_pair:
            continue
        exp_ax_i, exp_es_i = dir_pair
        is_cb_f = str(f.get("type") or "").strip().lower() == "counterbore" and isinstance(f.get("cb_diameter"), (int, float))
        is_blind_f = (f.get("through") is False) and isinstance(f.get("depth"), (int, float)) and float(f["depth"]) > 0
        if not (is_cb_f or is_blind_f):
            continue
        check_dia = float(f["cb_diameter"]) if is_cb_f else float(f.get("diameter") or 0.0)
        if check_dia <= 0:
            continue
        matching_ax_d = [
            h for h in meas_holes
            if h.get("axis") == exp_ax_i and abs(float(h.get("diameter_mm") or 0.0) - check_dia) <= diameter_tol_mm
        ]
        if matching_ax_d and not any(h.get("entry_side") == exp_es_i for h in matching_ax_d):
            actual_sides = sorted({str(h.get("entry_side") or "") for h in matching_ax_d})
            code_dir = "COUNTERBORE_DIRECTION_MISMATCH" if is_cb_f else "BLIND_HOLE_DIRECTION_MISMATCH"
            failures.append({
                "code": code_dir,
                "expected": {"feature": f.get("id"), "axis": exp_ax_i, "entry_side": exp_es_i, "face": _entry_side_label(exp_ax_i, exp_es_i)},
                "actual": {"entry_sides": actual_sides},
                "delta_mm": None,
                "message": (
                    f"特征 {f.get('id')} 声明从 {_entry_side_label(exp_ax_i, exp_es_i)} 加工 Ø{check_dia:g} "
                    f"{'沉头' if is_cb_f else '盲孔'}，但导出 STEP 实测进刀面为 {actual_sides}。"
                ),
                "repair_hint": f"请检查特征 {f.get('id')} 的 on 面引用与 reverse 方向，确保从 {_entry_side_label(exp_ax_i, exp_es_i)} 切入实体。",
            })

    checked = bool(skipped_warns or intended_total > 0 or intended_cb_total > 0)
    if checked and not failures:
        checks.append({
            "id": "feature_completeness",
            "ok": True,
            "detail": f"特征完整性通过（声明孔数 {intended_total}、沉头 {intended_cb_total} 与 STEP 实体一致，无跳过特征）",
        })

    return {
        "checked": checked,
        "ok": not failures,
        "intended_hole_count": intended_total,
        "measured_hole_count": len(meas_holes),
        "intended_counterbores": intended_cb_total,
        "measured_counterbores": measured_cb_total,
        "skipped_warnings": skipped_warns,
        "checks": checks,
        "failures": failures,
    }
