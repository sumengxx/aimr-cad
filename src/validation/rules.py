# -*- coding: utf-8 -*-
"""确定性国标规则。每个函数返回 list[Finding]，不调用 LLM、不执行建模。"""

from __future__ import annotations

import math

from . import gb_data
from .geometry import circle_inside
from .report import FAIL, PASS, WARN, Finding

CLAUSE_4458_1 = "GB/T 4458.4-2003 3.1"
CLAUSE_4458_2 = "GB/T 4458.4-2003 3.2"
CLAUSE_4458_34 = "GB/T 4458.4-2003 3.4、5.4"
CLAUSE_5277 = "GB/T 5277-1985 通孔直径表"
CLAUSE_6403 = "GB/T 6403.4-2008 3 及表 1"
CLAUSE_1800 = "GB/T 1800.2-2020 表 1"


def _fmt_mm(v: float) -> str:
    """保留 0.0001 mm 精度并去掉无意义的尾零（JS7 的 ±0.0105 不会被四舍五入）。"""
    text = f"{float(v):+.4f}".rstrip("0").rstrip(".")
    return text if text not in ("+", "-") else "+0"


def _positive_num(v):
    try:
        f = float(v)
    except Exception:
        return None
    return f if math.isfinite(f) else None


# ---------------------------------------------------------------- 单位 / 数值
def check_units(instr: dict) -> list[Finding]:
    out: list[Finding] = []
    unit = str(instr.get("unit", "")).strip().lower()
    if unit != "mm":
        out.append(Finding(
            "GB4458.4-3.2", FAIL, CLAUSE_4458_2,
            f"单位必须为 mm，收到 {instr.get('unit')!r}", path="unit",
            expected="mm", actual=instr.get("unit"),
            suggestion="把 unit 改为 \"mm\"，并按毫米重写所有尺寸"))

    # 有限数检查（递归；NaN/inf 会让后续几何计算失效）
    def walk(v, path):
        if isinstance(v, bool):
            return
        if isinstance(v, (int, float)):
            if not math.isfinite(float(v)):
                out.append(Finding("GB4458.4-3.1", FAIL, CLAUSE_4458_1,
                                   "数值必须是有限数", path=path, actual=str(v)))
        elif isinstance(v, dict):
            for k, x in v.items():
                walk(x, f"{path}.{k}" if path else str(k))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, f"{path}[{i}]")

    walk(instr, "")

    # 必须为正的尺寸字段（坐标、公差上下偏差允许为负）
    base = instr.get("base_feature")
    positives = []
    if isinstance(base, dict):
        positives.append(("base_feature.depth", base.get("depth")))
        prof = base.get("profile")
        if isinstance(prof, dict) and prof.get("type") == "rect":
            positives += [("base_feature.profile.w", prof.get("w")),
                          ("base_feature.profile.h", prof.get("h"))]
        for i, h in enumerate(base.get("holes") or []):
            if isinstance(h, dict) and h.get("declared_diameter_mm") is not None:
                positives.append((f"base_feature.holes[{i}].declared_diameter_mm",
                                  h.get("declared_diameter_mm")))
    for i, c in enumerate(instr.get("cuts") or []):
        if isinstance(c, dict) and not c.get("through_all"):
            positives.append((f"cuts[{i}].depth", c.get("depth")))
    for i, f in enumerate(instr.get("fillets") or []):
        if isinstance(f, dict):
            positives.append((f"fillets[{i}].radius", f.get("radius")))
    for i, t in enumerate(instr.get("tolerances") or []):
        if isinstance(t, dict):
            positives.append((f"tolerances[{i}].nominal_mm", t.get("nominal_mm")))
    for i, d in enumerate(instr.get("dimensions") or []):
        if isinstance(d, dict):
            positives.append((f"dimensions[{i}].value", d.get("value")))

    for path, v in positives:
        if v is None:
            continue
        f = _positive_num(v)
        if f is not None and f <= 0:
            out.append(Finding("GB4458.4-3.1", FAIL, CLAUSE_4458_1,
                               "尺寸必须大于 0", path=path, actual=f,
                               suggestion="改为实际的完工尺寸（mm）"))
    return out


# ---------------------------------------------------------------- GB/T 5277
def check_holes(norm: dict) -> list[Finding]:
    out: list[Finding] = []
    base = norm.get("base_feature") or {}
    profile = base.get("profile")
    for i, h in enumerate(base.get("holes") or []):
        path = f"base_feature.holes[{i}]"
        if h.get("kind") == "plain" or (h.get("diameter_mm") is not None and not h.get("spec")):
            # v1.1 显式直径孔：不做 GB/T 5277 判定，只做几何包容/壁厚检查
            try:
                dia = float(h["diameter_mm"])
                px, py = float(h["pos"][0]), float(h["pos"][1])
            except (KeyError, TypeError, ValueError):
                continue
            if profile:
                inside, dist = circle_inside(profile, px, py, dia / 2.0)
                if not inside:
                    out.append(Finding("PLAIN-01", FAIL, "图示直径（非螺纹孔）",
                                       f"孔 Ø{dia:g} 未完整落在零件轮廓内（孔心到边界 {dist:.2f} mm）",
                                       path=path,
                                       suggestion="移开孔位或加大轮廓"))
                    continue
                if dist - dia / 2.0 < 1.0:
                    out.append(Finding("PLAIN-02", WARN, "图示直径（非螺纹孔）",
                                       f"孔边到轮廓边净距 {dist - dia / 2.0:.2f} mm < 1 mm",
                                       path=path, suggestion="增大边距或减小孔径"))
            continue
        spec, fit = h.get("spec"), h.get("fit", "medium")
        ok, msg, dia = gb_data.check_hole_spec(spec, fit)
        if not ok:
            out.append(Finding("GB5277-01", FAIL, CLAUSE_5277, msg, path=path,
                               actual=f"{spec}/{fit}",
                               suggestion="改用 GB/T 5277 表内的 M 规格与 fine/medium/coarse"))
            continue
        declared = h.get("declared_diameter_mm")
        if declared is not None and abs(float(declared) - float(dia)) > 1e-6:
            out.append(Finding("GB5277-01", FAIL, CLAUSE_5277,
                               f"{spec}（{fit}）通孔应为 Ø{dia:g}，指令写了 Ø{declared:g}",
                               path=path, expected=f"{dia:g}", actual=f"{declared:g}",
                               suggestion=f"把 declared_diameter_mm 改为 {dia:g}，或删除该字段由系统查表"))
        if profile and dia is not None:
            px, py = h["pos"]
            inside, dist = circle_inside(profile, px, py, float(dia) / 2.0)
            if not inside:
                out.append(Finding("GB5277-02", FAIL, CLAUSE_5277,
                                   f"孔 Ø{dia:g} 未完整落在零件轮廓内（孔心到边界 {dist:.2f} mm）",
                                   path=path, expected=f">= {dia / 2.0:g}", actual=f"{dist:.2f}",
                                   suggestion="移开孔位或加大轮廓，保证孔壁完整"))
            elif dist - float(dia) / 2.0 < 1.0:
                out.append(Finding("GB5277-03", WARN, CLAUSE_5277,
                                   f"孔边到轮廓边净距 {dist - dia / 2.0:.2f} mm < 1 mm，请注意壁厚",
                                   path=path, suggestion="增大边距或减小孔径"))
    return out


# ---------------------------------------------------------------- GB/T 6403.4
def check_fillets(norm: dict) -> list[Finding]:
    out: list[Finding] = []
    seen = {}
    for i, f in enumerate(norm.get("fillets") or []):
        path = f"fillets[{i}]"
        r = float(f["radius"])
        if not gb_data.is_valid_fillet_radius(r):
            out.append(Finding("GB6403.4-3", FAIL, CLAUSE_6403,
                               f"R{r:g} 不在 GB/T 6403.4 表 1 推荐系列内", path=path,
                               actual=f"R{r:g}",
                               suggestion="改用 0.1/0.2/0.3/0.4/0.5/0.6/0.8/1/1.2/1.6/2/2.5/3/4/5/6/8"))
        key = (f.get("edges"), r)
        if key in seen:
            out.append(Finding("GB6403.4-dup", WARN, CLAUSE_6403,
                               f"与 fillets[{seen[key]}] 重复", path=path,
                               suggestion="删除重复项"))
        else:
            seen[key] = i
    return out


# ---------------------------------------------------------------- GB/T 1800.2
def check_tolerances(norm: dict) -> list[Finding]:
    out: list[Finding] = []
    for i, t in enumerate(norm.get("tolerances") or []):
        path = f"tolerances[{i}]"
        nominal = float(t["nominal_mm"])
        band = t["band"]
        kind = t["kind"]
        if nominal <= 0 or nominal > 3150:
            out.append(Finding("GB1800.2-T1", FAIL, CLAUSE_1800,
                               f"公称尺寸 {nominal:g} mm 超出表 1 的 0~3150 mm", path=path,
                               expected="0 < d ≤ 3150", actual=nominal))
            continue
        parsed = gb_data.parse_band(band)
        if parsed is None:
            # 能不能解析出“字母+等级”？能解析但字母不支持 → 数据未入库；否则 → 代号非法
            import re
            m = re.fullmatch(r"\s*([A-Za-z]{1,2})\s*(\d{1,2})\s*", str(band))
            if not m:
                out.append(Finding("GB1800.2-BAND", FAIL, CLAUSE_1800,
                                   f"公差带代号 {band!r} 无法解析", path=path,
                                   suggestion="使用 H7、h6、JS7、js6 这类代号"))
                continue
            letter, grade = m.group(1), int(m.group(2))
            if grade < 1 or grade > 18:
                out.append(Finding("GB1800.2-GRADE", FAIL, CLAUSE_1800,
                                   f"公差等级 IT{grade} 超出 1~18", path=path,
                                   expected="IT1~IT18", actual=f"IT{grade}"))
                continue
            out.append(Finding("GB1800.2-DATA", WARN, CLAUSE_1800,
                               f"公差带 {band} 的极限偏差表尚未入库，未做数值判断（不臆造数值）",
                               path=path, expected="H/h/JS/js 可计算",
                               actual=band, data_status="not_ingested",
                               suggestion="保留该公差带；待 GB/T 1800.2 表 8 等数据入库后再校验"))
            continue
        letter, grade, parsed_kind = parsed
        if grade < 1 or grade > 18:
            out.append(Finding("GB1800.2-GRADE", FAIL, CLAUSE_1800,
                               f"公差等级 IT{grade} 超出 1~18", path=path,
                               expected="IT1~IT18", actual=f"IT{grade}"))
            continue
        if parsed_kind != kind:
            out.append(Finding("GB1800.2-CASE", FAIL, CLAUSE_1800,
                               f"公差带 {band} 表示{'孔' if parsed_kind == 'hole' else '轴'}，"
                               f"但 kind 写成了 {kind}", path=path,
                               expected=parsed_kind, actual=kind,
                               suggestion="孔用大写（H7/JS7），轴用小写（h6/js6）"))
            continue
        try:
            dev = gb_data.limit_deviations_um(nominal, band)
        except ValueError as exc:
            out.append(Finding("GB1800.2-GRADE", FAIL, CLAUSE_1800, str(exc), path=path))
            continue
        if dev is None:
            out.append(Finding("GB1800.2-DATA", WARN, CLAUSE_1800,
                               f"{band} 在 {nominal:g} mm 段无可用 IT 值，未做判断", path=path,
                               data_status="not_ingested"))
            continue
        lo_um, hi_um = dev
        lo_mm, hi_mm = lo_um / 1000.0, hi_um / 1000.0
        limits = t.get("limits")
        if limits:
            if abs(float(limits["lower"]) - lo_mm) > 1e-9 or \
                    abs(float(limits["upper"]) - hi_mm) > 1e-9:
                out.append(Finding("GB1800.2-DEV", FAIL, CLAUSE_1800,
                                   f"Ø{nominal:g} {band} 的极限偏差与表 1 计算值不符",
                                   path=path,
                                   expected=f"[{_fmt_mm(lo_mm)}, {_fmt_mm(hi_mm)}] mm",
                                   actual=f"[{_fmt_mm(limits['lower'])}, "
                                          f"{_fmt_mm(limits['upper'])}] mm",
                                   suggestion=f"改为 {_fmt_mm(lo_mm)}/{_fmt_mm(hi_mm)} mm，或删除 limits 由系统计算"))
        out.append(Finding("GB1800.2-OK", PASS, CLAUSE_1800,
                           f"Ø{nominal:g} {band}: {_fmt_mm(lo_mm)}/{_fmt_mm(hi_mm)} mm",
                           path=path, expected=f"[{_fmt_mm(lo_mm)}, {_fmt_mm(hi_mm)}]",
                           actual=f"[{_fmt_mm(lo_mm)}, {_fmt_mm(hi_mm)}]"))
    return out


# ---------------------------------------------------------------- 封闭尺寸链
def check_dimensions(norm: dict) -> list[Finding]:
    out: list[Finding] = []
    dims = norm.get("dimensions") or []
    if not dims:
        return out
    ids = {}
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i, d in enumerate(dims):
        path = f"dimensions[{i}]"
        if d["id"] in ids:
            out.append(Finding("GB4458.4-3.4", FAIL, CLAUSE_4458_34,
                               f"尺寸 id {d['id']!r} 重复", path=path,
                               suggestion="给每个尺寸唯一 id"))
        ids[d["id"]] = i
        if d["kind"] == "reference":
            continue                     # 参考尺寸（加圆括号）不参与闭环
        a, b = d["from"], d["to"]
        if a == b:
            out.append(Finding("GB4458.4-3.4", FAIL, CLAUSE_4458_34,
                               f"尺寸 {d['id']!r} 的起点与终点相同", path=path))
            continue
        if find(a) == find(b):
            out.append(Finding("GB4458.4-3.4", FAIL, CLAUSE_4458_34,
                               f"尺寸 {d['id']!r}（{a}→{b}）形成封闭尺寸链", path=path,
                               suggestion="删除其中一条，或把它改为参考尺寸（数字加圆括号）"))
        else:
            union(a, b)
    return out
