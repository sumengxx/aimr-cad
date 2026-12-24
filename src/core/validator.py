# -*- coding: utf-8 -*-
"""Geometry & Intent Validator（几何与设计意图验证器）。

优化方案的第四层（L4）：特征 API 调用成功，不代表结果符合设计意图。
这里在 rebuild 之后独立检查：

1. **实体数**是否符合 merge 声明（悬空/未合并）；
2. **包围盒**是否符合编译期估算；
3. **孔轴**是否真的出现在指令要求的位置/半径上（按圆柱面参数匹配）；
4. **圆柱碎面**：同一轴线/半径被切成多个面（方案里"圆周碎面"）；
5. **薄片面**：面积极小的 sliver face（楔形缝/近相切）；
6. **特征是否存在**：特征树里能不能找到对应名字；
7. **空操作**：执行日志显示"成功但体积没变化"的特征。

每条发现都带 `layer`（L1–L4）、`code`、`severity`。关键缺失判失败，
必要检查不可用标记 unverified，不能作为通过验收的模型交付。
"""
from __future__ import annotations

import math
import re
from . import drawing_requirements, section_checks, thread_checks, fillet_checks, edge_blend_checks

try:                                    # sys.path 指向 src/
    from bridge.sw_session import cast
    from core import api_functions as api
except ImportError:                     # 从项目根 import src...
    from src.bridge.sw_session import cast
    from src.core import api_functions as api

DEFAULT_SLIVER_AREA_MM2 = 0.01
TINY_CYLINDER_FACE_MM2 = 0.5


def _finding(severity: str, layer: str, code: str, message: str,
             feature=None, **extra) -> dict:
    out = {"severity": severity, "layer": layer, "code": code,
           "message": message, "feature": feature}
    out.update(extra)
    return out


# ---------------------------------------------------------------------------
# 1. 曲面扫描（COM）
# ---------------------------------------------------------------------------

def _canonical_axis(a) -> tuple:
    """轴方向归一化，并把符号规范到"第一个非零分量为正"。"""
    n = math.sqrt(sum(float(v) ** 2 for v in a))
    if n < 1e-12:
        return (0.0, 0.0, 1.0)
    v = [float(x) / n for x in a]
    for c in v:
        if abs(c) > 1e-9:
            if c < 0:
                v = [-x for x in v]
            break
    return tuple(0.0 if abs(x) < 1e-12 else round(x, 5) for x in v)


def _cylinder_record(surf, area_mm2: float):
    """ISurface → {origin_mm, axis, radius_mm, area_mm2}；失败返回 None。"""
    try:
        cp = [float(v) for v in surf.CylinderParams]
    except Exception:
        return None
    if (len(cp) < 7 or not all(math.isfinite(v) for v in cp[:7])
            or cp[6] <= 0 or sum(v * v for v in cp[3:6]) < 1e-12):
        return None
    origin = [cp[0] * 1000.0, cp[1] * 1000.0, cp[2] * 1000.0]
    axis = _canonical_axis(cp[3:6])
    radius = abs(cp[6]) * 1000.0
    return {"origin_mm": origin, "axis": axis,
            "radius_mm": radius, "area_mm2": area_mm2}


def _torus_record(surf):
    try:
        values = tuple(float(v) for v in surf.TorusParams)
    except Exception:
        return None
    if (len(values) != 8 or not all(math.isfinite(v) for v in values)
            or values[7] <= 0 or sum(v*v for v in values[3:6]) < 1e-12):
        return None
    return dict(center_mm=[value*1000 for value in values[:3]], axis=_canonical_axis(values[3:6]),
                major_radius_mm=values[6]*1000, minor_radius_mm=values[7]*1000)


def _perpendicular_foot(origin, axis) -> tuple:
    """轴线上离原点最近的点（用于把同轴圆柱归并）。"""
    d = sum(float(o) * float(a) for o, a in zip(origin, axis))
    return tuple(round(float(o) - d * float(a), 2)
                 for o, a in zip(origin, axis))


def group_cylinders(records: list) -> list:
    """把圆柱面按 (轴向, 半径, 轴线位置) 归并。

    返回每个圆柱组的：
        key / axis / radius_mm / origin_mm / faces / area_mm2 / face_areas_mm2
    同一物理圆柱被上游特征切成多个面时，faces > 1。
    """
    groups = {}
    for r in records:
        axis = _canonical_axis(r["axis"])
        key = (axis, round(r["radius_mm"], 2),
               _perpendicular_foot(r["origin_mm"], axis))
        g = groups.get(key)
        if g is None:
            g = {"axis": axis, "radius_mm": round(r["radius_mm"], 3),
                 "origin_mm": [round(v, 3) for v in r["origin_mm"]],
                 "faces": 0, "area_mm2": 0.0, "face_areas_mm2": []}
            groups[key] = g
        g["faces"] += 1
        g["area_mm2"] = round(g["area_mm2"] + r["area_mm2"], 6)
        g["face_areas_mm2"].append(round(r["area_mm2"], 6))
    return list(groups.values())


def scan_surfaces(model, sliver_area_mm2: float = DEFAULT_SLIVER_AREA_MM2) -> dict:
    """枚举实体面，统计曲面类型、薄片面和圆柱分组。"""
    out = {
        "available": False,
        "complete": False,
        "read_errors": 0,
        "threshold_mm2": float(sliver_area_mm2),
        "bodies": None,
        "faces": 0,
        "planar": 0, "cylindrical": 0, "conical": 0,
        "spherical": 0, "toroidal": 0, "other": 0,
        "sliver_faces": 0,
        "sliver_details": [],
        "min_face_area_mm2": None,
        "cylinders": [],
        "toruses": [],
        "fragmented_cylinders": 0,
    }
    try:
        part = cast(model, "IPartDoc")
        bodies = part.GetBodies2(0, False)          # swSolidBody = 0
        if bodies is None:
            out["reason"] = "GetBodies2 返回空（可能不是零件文档）"
            return out
        total = sliver = 0
        min_area = None
        cyl_records = []
        sliver_details = []
        for body in bodies:
            faces = body.GetFaces()
            if not faces:
                continue
            for face in faces:
                f2 = cast(face, "IFace2")
                area = float(f2.GetArea()) * 1e6     # m² → mm²
                total += 1
                if min_area is None or area < min_area:
                    min_area = area
                if area < float(sliver_area_mm2):
                    sliver += 1
                    if len(sliver_details) < 20:
                        item = {"area_mm2": round(area, 6)}
                        try:                    # 面片包围盒 → 中心/尺寸（mm）
                            b = [float(v) * 1000.0 for v in f2.GetBox()]
                            if len(b) >= 6:
                                item["center_mm"] = [round((b[0] + b[3]) / 2, 3),
                                                     round((b[1] + b[4]) / 2, 3),
                                                     round((b[2] + b[5]) / 2, 3)]
                                item["size_mm"] = [round(b[3] - b[0], 3),
                                                   round(b[4] - b[1], 3),
                                                   round(b[5] - b[2], 3)]
                        except Exception:
                            pass
                        sliver_details.append(item)
                try:
                    surf = cast(f2.GetSurface(), "ISurface")
                except Exception:
                    out["other"] += 1
                    out["read_errors"] += 1
                    continue
                if surf.IsPlane():
                    out["planar"] += 1
                elif surf.IsCylinder():
                    out["cylindrical"] += 1
                    rec = _cylinder_record(surf, area)
                    if rec:
                        cyl_records.append(rec)
                    else:
                        out["read_errors"] += 1
                elif surf.IsCone():
                    out["conical"] += 1
                elif surf.IsSphere():
                    out["spherical"] += 1
                elif surf.IsTorus():
                    out["toroidal"] += 1
                    record = _torus_record(surf)
                    if record is not None:
                        out["toruses"].append(record)
                else:
                    out["other"] += 1
        groups = group_cylinders(cyl_records)
        out.update(available=True, complete=not out["read_errors"], bodies=len(bodies), faces=total,
                   sliver_faces=sliver, sliver_details=sliver_details,
                   min_face_area_mm2=min_area,
                   cylinders=groups,
                   fragmented_cylinders=sum(1 for g in groups if g["faces"] > 1))
        if out["read_errors"]:
            out["reason"] = f"{out['read_errors']} 個曲面／圓柱參數讀取失敗"
    except Exception as exc:                        # noqa: BLE001 - 验证失败不拦建模
        out["reason"] = f"{type(exc).__name__}: {exc}"
    return out


# ---------------------------------------------------------------------------
# 2. 孔轴匹配
# ---------------------------------------------------------------------------

def match_hole(expected: dict, groups: list, *,
               radius_tol_mm: float = 0.15,
               position_tol_mm: float = 0.3) -> dict | None:
    """在圆柱组里找与期望孔同轴、同半径的一条。"""
    ea = _canonical_axis(expected.get("axis") or (0, 0, 1))
    ec = [float(v) for v in expected.get("center_mm") or (0, 0, 0)]
    radii = [float(r) for r in expected.get("radii_mm") or []]
    best = None
    for g in groups:
        dot = abs(sum(a * b for a, b in zip(ea, g["axis"])))
        if dot < 0.999:
            continue
        if radii and min(abs(g["radius_mm"] - r) for r in radii) > radius_tol_mm:
            continue
        o = g["origin_mm"]
        ax = g["axis"]
        v = [ec[i] - o[i] for i in range(3)]
        proj = sum(v[i] * ax[i] for i in range(3))
        dist = math.sqrt(sum((v[i] - proj * ax[i]) ** 2 for i in range(3)))
        if dist > position_tol_mm:
            continue
        if best is None or dist < best[0]:
            best = (dist, g)
    return best[1] if best else None


# ---------------------------------------------------------------------------
# 3. 总体验证
# ---------------------------------------------------------------------------

def validate_model(model, norm: dict, plan: dict | None = None, *,
                   dims_expected_mm=None, tree=None,
                   sliver_area_mm2: float = DEFAULT_SLIVER_AREA_MM2,
                   execution=None) -> dict:
    """rebuild 之后的设计意图验证。

    `plan` 来自 `compiler.compile_plan`；`execution` 是 ExecutionLog.summary()。
    """
    plan = plan or {}
    findings: list[dict] = []
    scan = scan_surfaces(model, sliver_area_mm2=sliver_area_mm2)
    surfaces_verified = bool(scan.get("available") and scan.get("complete", True))
    verified = surfaces_verified
    if not verified:
        findings.append(_finding(
            "warning", "L4", "SURFACE_SCAN_UNAVAILABLE",
            f"曲面扫描未完成，模型尚未验证: {scan.get('reason') or '未知原因'}"))

    # --- 实体数 -----------------------------------------------------------
    expected_bodies = plan.get("expected_bodies")
    actual_bodies = scan.get("bodies")
    if expected_bodies is not None and actual_bodies is None:
        verified = False
        findings.append(_finding(
            "warning", "L4", "BODY_COUNT_UNAVAILABLE", "無法讀取實體數，尚未完成實體驗證"))
    if expected_bodies is not None and actual_bodies is not None \
            and actual_bodies != expected_bodies:
        findings.append(_finding(
            "error", "L4", "BODY_COUNT_MISMATCH",
            f"实体数 {actual_bodies}，按 merge 声明应为 {expected_bodies}"
            + ("（有特征未生成）" if actual_bodies < expected_bodies
               else "（可能有未合并/悬空特征）"),
            bodies=actual_bodies, expected=expected_bodies))

    # --- 包围盒 -----------------------------------------------------------
    if dims_expected_mm is None:
        dims_expected_mm = plan.get("expected_dims_mm")
    dims_actual = None
    try:
        dims_m, _box = api.read_part_box_m(model)
        dims_actual = [round(float(d) * 1000.0, 3) for d in dims_m]
    except Exception:
        pass
    if dims_expected_mm and (not dims_actual or len(dims_actual) != 3
                             or not all(math.isfinite(d) for d in dims_actual)):
        verified = False
        dims_actual = None
        findings.append(_finding(
            "warning", "L4", "DIM_UNAVAILABLE", "无法读取完整的模型尺寸，尚未完成尺寸验证"))
    if dims_expected_mm and dims_actual:
        exp = [float(v) for v in dims_expected_mm]
        tol = 0.2
        curved = int(scan.get("cylindrical") or 0) + int(scan.get("conical") or 0)
        if curved:
            tol = max(tol, 0.02 * max(exp) if exp else 0.0)
        worst = max(abs(a - e) for a, e in zip(dims_actual, exp))
        if worst > tol:
            findings.append(_finding(
                "error", "L4", "DIM_MISMATCH",
                f"包围盒 {tuple(dims_actual)}mm 与编译期期望 {tuple(exp)}mm "
                f"相差 {worst:.3f}mm（容差 {tol:.3f}mm）",
                actual=dims_actual, expected=exp, worst_mm=round(worst, 3)))

    # --- 薄片面 / 碎面 -----------------------------------------------------
    if surfaces_verified:
        if scan.get("sliver_faces"):
            locs = [d.get("center_mm") for d in scan.get("sliver_details") or []
                    if d.get("center_mm")]
            loc_txt = ""
            if locs:
                shown = "、".join("(" + ",".join(f"{v:g}" for v in c) + ")"
                                  for c in locs[:3])
                loc_txt = f"；位置示例 {shown} mm" + (" …" if len(locs) > 3 else "")
            findings.append(_finding(
                "warning", "L4", "SLIVER_FACE",
                f"检出 {scan['sliver_faces']} 个薄片面"
                f"（面积 < {scan['threshold_mm2']:g} mm²），存在破面/缝风险{loc_txt}",
                count=scan["sliver_faces"],
                locations=locs[:10]))
        for g in scan.get("cylinders") or []:
            if g["faces"] <= 1:
                continue
            tiny = min(g.get("face_areas_mm2") or [999])
            sev = "warning" if tiny < TINY_CYLINDER_FACE_MM2 else "info"
            findings.append(_finding(
                sev, "L4", "CYLINDER_FRAGMENTED",
                f"圆柱面 R{g['radius_mm']:g} 被切成 {g['faces']} 个面"
                f"（轴向 {g['axis']}，最小面 {tiny:g} mm²）",
                radius_mm=g["radius_mm"], faces=g["faces"], axis=list(g["axis"]),
                face_areas_mm2=g.get("face_areas_mm2")))

    # --- 孔轴 -------------------------------------------------------------
    groups = scan.get("cylinders") or []
    if surfaces_verified:
        for h in plan.get("expected_holes") or []:
            # 沉孔的内/外径都是要求，不能只匹配其中任意一个。
            radii = h.get("radii_mm") or []
            matches = [match_hole({**h, "radii_mm": [r]}, groups) for r in radii]
            if not radii or any(g is None for g in matches):
                findings.append(_finding(
                    "error", "L4", "HOLE_AXIS_MISSING",
                    f"{h['feature']} 孔位[{h['index']}] 期望在 "
                    f"{tuple(h['center_mm'])}、半径 {h['radii_mm']}，"
                    "没有找到全部要求的圆柱面",
                    h["feature"], expected=h))
            else:
                findings.append(_finding(
                    "info", "L4", "HOLE_AXIS_OK",
                    f"{h['feature']} 孔位[{h['index']}] 已匹配半径 {radii}",
                    h["feature"], expected=h, actual=matches))

    # A faceted polygon can have zero tiny faces and still violate an arc contract.
    if plan.get("unverified_curve_features"):
        verified = False
        findings.append(_finding(
            "warning", "L4", "CURVE_VERIFICATION_UNAVAILABLE",
            f"以下曲線特徵的最終曲面驗證尚未支援: {plan['unverified_curve_features']}"))
    if surfaces_verified:
        available_toruses = list(scan.get("toruses", ()))
        for curve in plan.get("expected_curves") or []:
            if curve.get("surface") == "torus":
                axis = _canonical_axis(curve["axis"])
                actual = next((record for record in available_toruses if record["axis"] == axis
                               and math.dist(record["center_mm"], curve["center_mm"]) <= .01
                               and abs(record["major_radius_mm"] - curve["major_radius_mm"]) <= .001
                               and abs(record["minor_radius_mm"] - curve["minor_radius_mm"]) <= .001), None)
                if actual is None:
                    findings.append(_finding("error", "L4", "ANALYTIC_TORUS_MISSING", "未找到指定中心和半径的圆环面",
                                             curve["feature"], expected=curve))
                else:
                    available_toruses.remove(actual)
                    findings.append(_finding("info", "L4", "ANALYTIC_TORUS_OK", "圆环面中心、轴向与两半径符合要求",
                                             curve["feature"], expected=curve, actual=actual))
                continue
            actual = match_hole(curve, groups, radius_tol_mm=0.001, position_tol_mm=0.01)
            if actual is None:
                findings.append(_finding(
                    "error", "L4", "ANALYTIC_CURVE_MISSING",
                    f"{curve['feature']} 段[{curve['index']}] 未找到要求的解析圓柱面，"
                    "可能被折線替代、位置不符或已被後續特徵移除",
                    curve["feature"], expected=curve))
            else:
                findings.append(_finding(
                    "info", "L4", "ANALYTIC_CURVE_OK", "解析圓柱面軸線與半徑符合要求",
                    curve["feature"], expected=curve, actual=actual))

    # Cosmetic threads are native subfeatures of their owning geometry.
    cosmetic = {f["id"]: f for f in norm.get("features", ()) if f["op"] == "cosmetic_thread"}
    if cosmetic:
        observed_threads = thread_checks.scan(model)
        if not observed_threads["complete"]:
            verified = False
            findings.append(_finding("warning", "L4", "COSMETIC_THREADS_UNAVAILABLE", "无法读取原生装饰螺纹"))
        else:
            named = {row["name"]: row for row in observed_threads["threads"]}
            for fid, feature in cosmetic.items():
                expected = dict(spec=feature["thread_callout"], center_mm=feature["center_mm"], axis=feature["axis"],
                                diameter_mm=feature["thread_diameter"], depth_mm=feature["depth"],
                                edge_radius_mm=feature["edge_diameter"]/2, apply_thread=0)
                actual = [named[fid]] if fid in named else []
                matches = thread_checks.evaluate(dict(threads=[expected], tolerance_mm=.01),
                                                 dict(complete=True, threads=actual, scope=observed_threads["scope"]))
                if matches["status"] != "passed":
                    findings.append(_finding("error", "L4", "COSMETIC_THREAD_MISMATCH", "原生装饰螺纹与指定圆边或标注不符",
                                             fid, expected=expected, actual=actual))

    # --- 特征存在性 -------------------------------------------------------
    if tree is None:
        try:
            tree = api.feature_tree(model)
        except Exception as exc:
            if plan.get("order"):
                verified = False
                findings.append(_finding(
                    "warning", "L4", "FEATURE_TREE_UNAVAILABLE",
                    f"特征树读取失败，尚未完成特征验证: {exc}"))
    if tree is not None:
        # feature_tree 返回 "F1[Extrusion]" 这类带类型后缀的名字
        names = [re.sub(r"\[[^\]]*\]$", "", str(t)).strip() for t in tree]
        for fid in plan.get("order") or []:
            if fid in cosmetic:
                continue  # Independently checked through the native subfeature above.
            if not any(n == fid or n.startswith(fid + "_") for n in names):
                findings.append(_finding(
                    "error", "L4", "FEATURE_MISSING",
                    f"特征树里找不到 {fid}（可能被跳过或改名）", fid))

    # --- 空操作 -----------------------------------------------------------
    fillet_edge_checks=[]
    if execution:
        for fr in execution.get("features") or []:
            evidence=(fr.get('detail') or {}).get('fillet_evidence')
            if evidence is not None:
                try:
                    measured=fillet_checks.measure(model,evidence['targets'])
                    fillet_edge_checks.append({'feature':fr.get('id'),**measured})
                    if not measured['ok']:
                        findings.append(_finding('error','L4','FILLET_EDGE_COVERAGE_FAILED',
                            f"{fr.get('id')} 实际圆角逐边采样覆盖不足：{measured['covered_edges']}/{measured['requested_edges']}",fr.get('id')))
                except Exception as exc:
                    verified=False
                    findings.append(_finding('warning','L4','FILLET_EDGE_COVERAGE_UNAVAILABLE',
                        f"{fr.get('id')} 逐边圆角检查不可用：{exc}",fr.get('id')))
            if fr.get("ok") is False or fr.get("rebuild_error"):
                findings.append(_finding(
                    "error", "L4", "FEATURE_EXECUTION_FAILED",
                    f"{fr.get('id')} 执行或重建失败", fr.get("id"),
                    error=fr.get("error"), rebuild_error=fr.get("rebuild_error")))
            if fr.get("no_effect"):
                findings.append(_finding(
                    "error", "L4", "FEATURE_NO_EFFECT",
                    f"{fr.get('id')}（{fr.get('op')}）执行成功但体积没有变化，"
                    "可能选错了对象或参数无效",
                    fr.get("id")))

    requirements_result = None
    requirements_id = norm.get("requirements_id") or plan.get("requirements_id")
    if requirements_id:
        try:
            requirements_result = drawing_requirements.evaluate(
                requirements_id, dims_mm=dims_actual, cylinders=groups,
                surfaces_verified=surfaces_verified,
                section_observer=section_checks.observer(model),
                thread_observer=lambda:thread_checks.scan(model),
                blend_observer=lambda check:edge_blend_checks.measure(model,check),
                volume_observer=lambda:api.volume_m3(model)*1e9,
                maximum_volume_observer=lambda:api.volume_m3(model,accuracy=2)*1e9,
                body_count=scan.get('bodies'),surface_counts=scan)
            drawing_requirements.apply_findings(requirements_result, findings)
            verified = verified and requirements_result["verified"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            verified = False
            findings.append(_finding("warning", "L4", "DRAWING_REQUIREMENTS_UNAVAILABLE",
                                     f"独立图纸需求表无法验证: {exc}"))

    cut_checks={'sweep_checks':[], 'revolve_cut_checks':[], 'tilted_cut_checks':[]}
    by_id={c['id']:c for c in (requirements_result or {}).get('checks',[])}
    for plan_key,result_key,code,label in [
            ('expected_sweep_checks','sweep_checks','SWEEP_GEOMETRY_UNVERIFIED','扫掠切除'),
            ('expected_revolve_cut_checks','revolve_cut_checks','REVOLVE_CUT_GEOMETRY_UNVERIFIED','回转切除'),
            ('expected_tilted_cut_checks','tilted_cut_checks','TILTED_CUT_GEOMETRY_UNVERIFIED','斜孔切除')]:
        for fid,keys in (plan.get(plan_key) or {}).items():
            rows=[by_id.get(key) for key in keys]
            passed=(bool(rows) and all(c is not None and c['critical'] and c['status']=='passed'
                    and c['expected']['metric'] in ('ray_group','volume','cylinder') for c in rows)
                    and any(c and c['expected']['metric']=='ray_group' for c in rows))
            cut_checks[result_key].append(dict(feature=fid,checks=keys,passed=passed))
            if not passed:
                verified=False
                findings.append(_finding('warning','L4',code,
                    f'{fid} {label}尚未通过绑定的独立关键截面检查',fid))
    counts = {}
    for f in findings:
        counts[f["severity"]] = counts.get(f["severity"], 0) + 1
    failed = any(f["severity"] == "error" for f in findings)
    return {
        "ok": bool(verified and not failed),
        "verified": verified,
        **cut_checks,
        "status": "failed" if failed else ("passed" if verified else "unverified"),
        "findings": findings,
        "summary": counts,
        "surface": scan,
        "drawing_requirements": requirements_result,
        "fillet_edge_checks":fillet_edge_checks,
        "dims_mm": dims_actual,
        "expected_dims_mm": list(dims_expected_mm) if dims_expected_mm else None,
    }


def finding_messages(result: dict, *, include_info: bool = False) -> list:
    out = []
    for f in result.get("findings") or []:
        if f["severity"] == "info" and not include_info:
            continue
        out.append(f"[{f['code']}] {f['message']}")
    return out
