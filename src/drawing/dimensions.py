# -*- coding: utf-8 -*-
"""工程图尺寸：优先导入模型尺寸；本机 API 受限时退化为文字标注。

背景（2026-10-20 实测）：
- `SketchManager.AddAlongXDimension` / `ModelDoc2.AddDimension2` 在本机
  草图模式下调用会卡死（SolidWorks 等待交互），不能用；
- `CreateLinearDim4` / `InsertModelAnnotations3` 能调用但当前零件没有可导入的
  关联尺寸，结果是 0 条。
因此这里做两件事：
1. `count_dimensions()` 如实统计关联尺寸数；
2. `add_dimension_notes()` 在视图旁写“120 / 60 / Ø6.6 / 8 / R5”等文字，
   并在报告里明确 `mode="notes"`，不冒充关联尺寸。
"""

from __future__ import annotations

try:
    from core.schema import profile_bounds
except ImportError:
    from src.core.schema import profile_bounds


def count_dimensions(session) -> int:
    total = 0
    for v in session.solid_views():
        try:
            total += int(v.GetDisplayDimensionCount())
        except Exception:
            pass
    return total


def import_model_annotations(session, flag: int = 8) -> bool:
    try:
        session.drawing.InsertModelAnnotations3(flag, flag, True, False, True, True)
        return True
    except Exception:
        return False


def sheet_annotation_count(session) -> int:
    total = 0
    for v in session.views():
        try:
            total += int(v.GetAnnotationCount())
        except Exception:
            pass
    return total


def select_sheet_point(session, x_m: float, y_m: float,
                       select_type: str = "EDGE", append: bool = False) -> bool:
    """在图纸坐标 (m) 处选中几何。图纸边没有稳定名字，只能像人一样“点”。"""
    from bridge.sw_session import cast
    try:
        ext = cast(session.model.Extension, "IModelDocExtension")
        return bool(ext.SelectByID2("", select_type or "EDGE",
                                    float(x_m), float(y_m), 0.0,
                                    bool(append), 0, None, 0))
    except Exception:
        return False


def add_associative_dimension(session, entities, x_m: float, y_m: float,
                              dim_type: str = "smart") -> dict:
    """选中图纸几何后加关联尺寸；用标注数量验证是否真的加上。"""
    methods = {
        "smart": "AddDimension2",
        "horizontal": "AddHorizontalDimension2",
        "vertical": "AddVerticalDimension2",
        "radial": "AddRadialDimension2",
        "diameter": "AddDiameterDimension2",
    }
    method = methods.get(str(dim_type).lower())
    if method is None:
        return {"ok": False, "added": 0, "error": f"未知尺寸类型 {dim_type}"}
    try:
        session.model.ClearSelection2(True)
        for i, e in enumerate(entities):
            if not select_sheet_point(session, e["x"], e["y"],
                                      e.get("type", "EDGE"), append=i > 0):
                return {"ok": False, "added": 0,
                        "error": f"第 {i + 1} 个几何点选不中"}
        before = sheet_annotation_count(session)
        getattr(session.model, method)(float(x_m), float(y_m), 0.0)
        after = sheet_annotation_count(session)
        return {"ok": after > before, "added": max(0, after - before),
                "count": after}
    except Exception as exc:
        return {"ok": False, "added": 0,
                "error": f"{type(exc).__name__}: {exc}"}


def _circle_edge_point(session, sx, sy, r_m):
    """在圆/圆弧上试多个半径和 16 个角度，返回第一个能选中的 sheet 点。

    视图 outline 含中心线/边距，理论半径可能差几毫米，所以要扫描。
    """
    import math
    for scale in (1.0, 0.98, 1.02, 0.95, 1.05, 0.92, 1.08, 0.88, 1.12, 0.85, 1.15):
        for k in range(16):
            a = k * math.pi / 8.0
            px = sx + r_m * scale * math.cos(a)
            py = sy + r_m * scale * math.sin(a)
            if select_sheet_point(session, px, py, "EDGE"):
                return px, py
    return None


def add_view_dimensions(session, profile: dict, holes=None, cuts=None) -> dict:
    """在第一个实体视图上直接加关联尺寸（移植自 SolidworksMCP 的
    add_drawing_dimension 思路：按图纸坐标点选几何 → AddDimension2）。"""
    out = {"count": 0, "ok": False, "warnings": []}
    front, _top, _right = _pick_views(session)
    if front is None or not profile:
        out["warnings"].append("没有可标注的视图/轮廓")
        return out
    try:
        pos = front.Position
        num, den = session.scale()
        f = float(num) / float(den)
        xmin, ymin, xmax, ymax = profile_bounds(profile)
        cx, cy = (xmin + xmax) / 2.0, (ymin + ymax) / 2.0

        def map_xy(mx, my):
            return (pos[0] + (float(mx) - cx) * f / 1000.0,
                    pos[1] + (float(my) - cy) * f / 1000.0)

        def try_dim(entities, place, dim_type, label):
            res = add_associative_dimension(session, entities,
                                            place[0], place[1], dim_type)
            if res.get("ok"):
                out["count"] += 1
            else:
                out["warnings"].append(f"{label}: {res.get('error')}")

        if profile.get("type") == "rect":
            # 宽度：左右两条竖边
            lx, ly = map_xy(xmin, cy)
            rx, ry = map_xy(xmax, cy)
            try_dim([{"x": lx, "y": ly, "type": "EDGE"},
                     {"x": rx, "y": ry, "type": "EDGE"}],
                    map_xy(cx, ymin - 12), "smart", "宽度")
            # 高度：上下两条横边
            bx, by = map_xy(cx, ymin)
            tx, ty = map_xy(cx, ymax)
            try_dim([{"x": bx, "y": by, "type": "EDGE"},
                     {"x": tx, "y": ty, "type": "EDGE"}],
                    map_xy(xmin - 12, cy), "smart", "高度")
        elif profile.get("type") == "circle":
            r = float(profile["r"])
            sx, sy = map_xy(cx + r, cy)
            pt = _circle_edge_point(session, sx, sy, r * f / 1000.0)
            if pt:
                try_dim([{"x": pt[0], "y": pt[1], "type": "EDGE"}],
                        map_xy(cx + r + 12, cy), "diameter", "外径")
            else:
                out["warnings"].append("外径: 圆周点选不中")

        # 圆形切除（垫圈内孔等）
        for c in cuts or []:
            cp = (c or {}).get("profile") or {}
            if cp.get("type") != "circle":
                continue
            r2 = float(cp["r"])
            sx, sy = map_xy(cp["cx"] + r2, cp["cy"])
            pt = _circle_edge_point(session, sx, sy, r2 * f / 1000.0)
            if pt:
                try_dim([{"x": pt[0], "y": pt[1], "type": "EDGE"}],
                        map_xy(cp["cx"] + r2 + 10, cp["cy"]),
                        "diameter", f"内径Ø{2 * r2:g}")
            else:
                out["warnings"].append(f"内径Ø{2 * r2:g}: 圆周点选不中")

        # 圆孔直径（每种孔径标第一个）
        seen = set()
        for h in holes or []:
            dia = h.get("diameter_mm")
            if not dia:
                continue
            key = round(float(dia), 6)
            if key in seen:
                continue
            seen.add(key)
            r = float(dia) / 2.0
            hx, hy = map_xy(h["pos"][0] + r, h["pos"][1])
            pt = _circle_edge_point(session, hx, hy, r * f / 1000.0)
            if pt:
                try_dim([{"x": pt[0], "y": pt[1], "type": "EDGE"}],
                        map_xy(h["pos"][0] + r + 10, h["pos"][1]),
                        "diameter", f"Ø{dia:g}")
            else:
                out["warnings"].append(f"Ø{dia:g}: 圆周点选不中")
    except Exception as exc:
        out["warnings"].append(f"关联尺寸失败: {type(exc).__name__}: {exc}")
    out["ok"] = out["count"] > 0
    return out


def _is_front(v) -> bool:
    try:
        if v.Type == 7:
            return True
        orient = str(v.GetOrientationName() or "")
        return "前" in orient or "ront" in orient
    except Exception:
        return False


def _pick_views(session):
    views = session.solid_views()
    front = next((v for v in views if _is_front(v)), views[0] if views else None)
    others = [v for v in views if v is not front]
    top = right = None
    if front is not None:
        try:
            fp = front.Position
            for v in others:
                p = v.Position
                if p[1] < fp[1] - 1e-6 and top is None:
                    top = v
                elif p[0] > fp[0] + 1e-6 and right is None:
                    right = v
        except Exception:
            pass
    return front, top, right


def add_dimension_notes(session, profile: dict, holes: list, depth_mm=None,
                        fillets=None, cuts=None) -> dict:
    """在视图旁加文字尺寸（降级方案）。返回 count/mode/warnings。"""
    out = {"count": 0, "mode": "notes", "warnings": []}
    front, top, right = _pick_views(session)
    if front is None:
        out["warnings"].append("没有可用视图，无法加尺寸文字")
        return out
    try:
        xmin, ymin, xmax, ymax = profile_bounds(profile)
        fx1, fy1, fx2, fy2 = front.GetOutline()[:4]

        def map_xy(mx, my):
            sx = fx1 + (float(mx) - xmin) / max(xmax - xmin, 1e-9) * (fx2 - fx1)
            sy = fy1 + (float(my) - ymin) / max(ymax - ymin, 1e-9) * (fy2 - fy1)
            return sx, sy

        def put(text, x, y):
            if session.add_text(text, x, y):
                out["count"] += 1
            else:
                out["warnings"].append(f"文字尺寸 {text} 写入失败")

        if profile.get("type") == "circle":
            put(f"Ø{2 * float(profile['r']):g}", (fx1 + fx2) / 2, fy1 - 0.010)
        else:
            put(f"{xmax - xmin:g}", (fx1 + fx2) / 2, fy1 - 0.010)
            put(f"{ymax - ymin:g}", fx1 - 0.012, (fy1 + fy2) / 2)
        # 圆形切除（如垫圈内孔）也标一个直径
        for c in cuts or []:
            cp = (c or {}).get("profile") or {}
            if cp.get("type") == "circle":
                sx, sy = map_xy(cp["cx"], cp["cy"])
                put(f"Ø{2 * float(cp['r']):g}", sx + 0.012, sy + 0.004)
        if holes:
            h = holes[0]
            dia = h.get("diameter_mm")
            if dia is None:
                try:
                    from validation.gb_data import clearance_hole_diameter
                except ImportError:
                    from src.validation.gb_data import clearance_hole_diameter
                dia = clearance_hole_diameter(h.get("spec", ""),
                                              h.get("fit", "medium"))
            sx, sy = map_xy(h["pos"][0], h["pos"][1])
            if dia is not None:
                put(f"Ø{float(dia):g}", sx + 0.012, sy + 0.004)
        if fillets:
            put(f"R{fillets[0]['radius']:g}", fx2 - 0.016, fy2 - 0.006)
        if top is not None and depth_mm is not None:
            tx1, ty1, tx2, ty2 = top.GetOutline()[:4]
            put(f"{float(depth_mm):g}", tx2 + 0.008, (ty1 + ty2) / 2)
    except Exception as exc:
        out["warnings"].append(f"尺寸文字失败: {type(exc).__name__}: {exc}")
    return out


def add_callout_notes(session, callouts, anchor=None) -> dict:
    """把 v2 特征树里的沉孔/螺纹/倒角/阵列/回转/球等文字标注排到图纸左上角。

    与 `add_dimension_notes` 的区别：这里不依赖模型→图纸视图映射，
    直接按图纸坐标排一列技术要求式的标注，避免多视图/非矩形件映射失败。
    """
    out = {"count": 0, "mode": "callouts", "warnings": []}
    if not callouts:
        return out
    try:
        props = session.sheet_props()
        sheet_w = float(props[5]) if len(props) >= 7 else 0.297
        sheet_h = float(props[6]) if len(props) >= 7 else 0.210
        x, y = anchor or (0.015, sheet_h - 0.015)
        for c in callouts:
            text = str((c or {}).get("text") or "")
            if not text:
                continue
            if session.add_text(text, x, y, height=0.004):
                out["count"] += 1
            else:
                out["warnings"].append(f"标注 {text} 写入失败")
            y -= 0.007
    except Exception as exc:                   # noqa: BLE001
        out["warnings"].append(f"标注排版失败: {type(exc).__name__}: {exc}")
    return out


def choose_dim_strategy(mode: str, associative_count: int) -> dict:
    """工程图尺寸策略（Wave 1 / 优化项 A4 的三模式开关）。

    mode: auto | native | notes | step（step 的文件导出在 builder，尺寸策略同 auto）。
    在统计完关联尺寸数后调用；返回实际采用的策略：
      {"mode": "associative" | "notes", "downgraded": bool, "warnings": [..]}
    """
    mode = str(mode or "auto").lower()
    if mode == "notes":
        return {"mode": "notes", "downgraded": False,
                "warnings": ["按 drawing.mode=notes 直接使用文字标注（跳过关联尺寸导入）"]}
    if mode == "native":
        if associative_count > 0:
            return {"mode": "associative", "downgraded": False, "warnings": []}
        return {"mode": "notes", "downgraded": True,
                "warnings": ["请求 native 关联尺寸，但模型无可导入的关联尺寸；"
                             "降级为文字标注（本机草图尺寸 API 卡死，见 docs/阶段5-验收.md §5）"]}
    # auto / step：能用就用关联尺寸，否则文字（阶段 5 既有行为）
    if associative_count > 0:
        return {"mode": "associative", "downgraded": False, "warnings": []}
    return {"mode": "notes", "downgraded": False, "warnings": []}
