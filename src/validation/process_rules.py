# -*- coding: utf-8 -*-
"""工艺可行性前置规则（Wave 1 / 优化项 A1）。

与国标合规规则（rules.py）的分工：
- rules.py 检查「是否违反现行国标」，FAIL 级会拦截建模；
- 本模块检查「能不能经济地加工出来」，全部输出 **WARN** 级（不阻断），
  依据标注为工艺经验值，**不编造国标条款号**；真正会被卡死的几何
  （孔越界、圆角不成形）由 GB 规则与 SolidWorks 兜底。

规则清单（阈值可用指令里的可选 `process` 对象覆盖）：
- PROC-THIN    板厚过薄：base_feature.depth < min_thickness_mm（默认 1）
- PROC-BULK    厚度 ≥ 外形较短边：零件呈方柱状，提示确认是否板类
- PROC-WALL    最小壁厚：孔边到轮廓边净距 < min_wall_mm（默认 1.5）
- PROC-HOLEW   孔径占边比：孔径 > max_hole_width_ratio×较短边（默认 0.5）
- PROC-DRATIO  盲孔深径比：非贯穿切除 depth/有效宽 > max_drill_ratio（默认 5D）
- PROC-RAD     圆角过大：R ≥ 外形较短边一半（可能与对边干涉）
"""

from __future__ import annotations

try:                                    # sys.path 指向 src/
    from core.schema import profile_bounds
except ImportError:
    from src.core.schema import profile_bounds

from .geometry import distance_to_boundary
from .report import WARN, Finding

DEFAULTS = {
    "min_wall_mm": 1.5,
    "max_drill_ratio": 5.0,
    "max_hole_width_ratio": 0.5,
    "min_thickness_mm": 1.0,
}


def _thresholds(cfg: dict | None) -> dict:
    cfg = cfg if isinstance(cfg, dict) else {}
    out = dict(DEFAULTS)
    for k in out:
        try:
            v = float(cfg[k])
            if v > 0:
                out[k] = v
        except (KeyError, TypeError, ValueError):
            pass
    return out


def check_process(norm: dict, cfg: dict | None = None) -> list[Finding]:
    """输入为规范化后的指令（schema.validate_instruction 的产物），返回 WARN 级 findings。"""
    out: list[Finding] = []
    th = _thresholds(cfg)
    base = norm.get("base_feature") or {}
    profile = base.get("profile")
    depth = base.get("depth")
    if not profile:
        return out

    xmin, ymin, xmax, ymax = profile_bounds(profile)
    short_side = min(xmax - xmin, ymax - ymin)

    # ---- 板厚 ----
    if depth is not None:
        d = float(depth)
        if d < th["min_thickness_mm"]:
            out.append(Finding(
                "PROC-THIN", WARN, f"工艺经验值（最小板厚 {th['min_thickness_mm']:g} mm）",
                f"板厚 {d:g} mm 过薄，加工易变形/振刀", path="base_feature.depth",
                actual=f"{d:g}", suggestion=f"加厚到 ≥{th['min_thickness_mm']:g} mm，或确认这是垫片类零件"))
        if short_side > 0 and d >= short_side:
            out.append(Finding(
                "PROC-BULK", WARN, "工艺经验值",
                f"厚度 {d:g} mm ≥ 外形较短边 {short_side:g} mm，零件接近方柱而非板类",
                path="base_feature.depth",
                suggestion="如为板类零件请减小厚度或加大外形"))

    # ---- 孔：壁厚 / 占边比 ----
    for i, hole in enumerate(base.get("holes") or []):
        path = f"base_feature.holes[{i}]"
        try:
            px, py = float(hole["pos"][0]), float(hole["pos"][1])
            dia = float(hole.get("diameter_mm") or 0.0)
        except (KeyError, TypeError, ValueError, IndexError):
            continue
        if dia <= 0:
            continue
        wall = distance_to_boundary(profile, px, py) - dia / 2.0
        if wall < th["min_wall_mm"]:
            out.append(Finding(
                "PROC-WALL", WARN, f"工艺经验值（最小壁厚 {th['min_wall_mm']:g} mm）",
                f"孔 Ø{dia:g} 边到轮廓边净距 {wall:.2f} mm，壁厚偏薄", path=path,
                actual=f"{wall:.2f} mm", suggestion="移开孔位、减小孔径或加大轮廓"))
        if short_side > 0 and dia / short_side > th["max_hole_width_ratio"]:
            out.append(Finding(
                "PROC-HOLEW", WARN, f"工艺经验值（孔径 ≤ {th['max_hole_width_ratio']:g}×较短边）",
                f"孔径 {dia:g} mm 占外形较短边 {short_side:g} mm 的 {dia / short_side:.0%}，局部过弱",
                path=path, suggestion="分散孔位或加大外形"))

    # ---- 盲孔深径比 ----
    for i, c in enumerate(norm.get("cuts") or []):
        if c.get("through_all") or not c.get("depth"):
            continue
        cp = c.get("profile") or {}
        cxmin, cymin, cxmax, cymax = profile_bounds(cp)
        eff = min(cxmax - cxmin, cymax - cymin)
        if eff <= 0:
            continue
        ratio = float(c["depth"]) / eff
        if ratio > th["max_drill_ratio"]:
            out.append(Finding(
                "PROC-DRATIO", WARN, f"工艺经验值（钻深径比 ≤ {th['max_drill_ratio']:g}D）",
                f"盲孔深 {float(c['depth']):g} mm / 有效宽 {eff:g} mm ≈ {ratio:.1f}D，排屑冷却困难",
                path=f"cuts[{i}]", actual=f"{ratio:.1f}D",
                suggestion="改为贯穿、分段钻或加大槽宽"))

    # ---- 圆角 vs 短边 ----
    for i, f in enumerate(norm.get("fillets") or []):
        r = float(f["radius"])
        if short_side > 0 and r >= short_side / 2.0:
            out.append(Finding(
                "PROC-RAD", WARN, "几何/工艺经验值（R < 短边一半）",
                f"圆角 R{r:g} ≥ 外形较短边一半（{short_side / 2:g} mm），可能与对边干涉",
                path=f"fillets[{i}]", actual=f"R{r:g}", suggestion="减小圆角半径"))
    return out
