# -*- coding: utf-8 -*-
"""装配指令 Schema v1 校验 + 装配合规规则（纯函数，离线可测）。

指令结构：
{
  "version": "1.0", "unit": "mm", "name": "装配名",
  "components": [ {"part": "output/xxx.sldprt", "at": [0,0,0], "fixed": true, "role": "底座"}, ... ],
  "mates": [ {"type": "coincident|concentric|distance", "a": [x,y,z], "b": [x,y,z], "distance_mm": 5} ],
  "explode": false,
  "drawing": {"paper": "A3", "bom": true, "material": "Q235", "designer": "AI"}
}
配合参考点 a/b 为装配坐标下的面选取点（mm）——由几何已知性保证可计算。
"""

from __future__ import annotations

from pathlib import Path
from .geom import PLANAR_FACE_DIRECTIONS

try:
    from core.errors import InstructionError
except ImportError:
    from src.core.errors import InstructionError

from validation.report import FAIL, WARN, ComplianceReport, Finding

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MATE_TYPES = {"coincident", "concentric", "distance"}
_CLAUSE_BOM = "GB/T 10609.2-2008（明细栏）"
_CLAUSE_ASM = "装配设计约束完整性"


def _num3(v, field, errors):
    if not isinstance(v, (list, tuple)) or len(v) != 3:
        errors.append(f"{field} 必须是 [x, y, z]")
        return None
    try:
        return [float(x) for x in v]
    except Exception:
        errors.append(f"{field} 必须是数值")
        return None


def validate_assembly_instruction(instr) -> dict:
    """校验装配指令；失败抛 InstructionError（含全部错误），成功返回规范化 dict。"""
    errors: list[str] = []
    if not isinstance(instr, dict):
        raise InstructionError("装配指令必须是 JSON 对象")
    if str(instr.get("version", "")) != "1.0":
        errors.append("version 必须为 '1.0'")
    if str(instr.get("unit", "")).lower() != "mm":
        errors.append("unit 必须为 'mm'")
    name = str(instr.get("name") or "").strip()
    if not name:
        errors.append("name 不能为空")

    comps = instr.get("components")
    if not isinstance(comps, list) or len(comps) < 2:
        errors.append("components 至少需要 2 个零件")
        comps = []
    ncomps = []
    for i, c in enumerate(comps):
        if not isinstance(c, dict):
            errors.append(f"components[{i}] 必须是对象")
            continue
        part = str(c.get("part") or "").strip()
        if not part:
            errors.append(f"components[{i}].part 不能为空")
            continue
        p = Path(part)
        if not p.is_absolute():
            p = PROJECT_ROOT / part
        if not p.exists():
            errors.append(f"components[{i}].part 不存在: {part}")
            continue
        at = _num3(c.get("at", [0, 0, 0]), f"components[{i}].at", errors)
        if at is None:
            continue
        ncomps.append({"part": str(p), "at": at,
                       "fixed": bool(c.get("fixed", False)),
                       "role": str(c.get("role") or Path(part).stem)})

    mates = instr.get("mates") or []
    if not isinstance(mates, list):
        errors.append("mates 必须是数组")
        mates = []
    nmates = []
    for i, m in enumerate(mates):
        if not isinstance(m, dict):
            errors.append(f"mates[{i}] 必须是对象")
            continue
        kind = str(m.get("type", "")).lower()
        if kind not in MATE_TYPES:
            errors.append(f"mates[{i}].type 仅支持 {sorted(MATE_TYPES)}")
            continue
        refs = {}
        okm = True
        for side in ("a", "b"):
            ref = m.get(side)
            if not isinstance(ref, dict) or "component" not in ref:
                errors.append(f"mates[{i}].{side} 必须是 {{component, face|hole}}")
                okm = False
                continue
            ci = ref.get("component")
            if not isinstance(ci, int) or isinstance(ci, bool) or ci < 0:
                errors.append(f"mates[{i}].{side}.component 必须是非负整数")
                okm = False
                continue
            if "face" in ref:
                face = str(ref["face"]).lower()
                if face not in PLANAR_FACE_DIRECTIONS:
                    errors.append(f"mates[{i}].{side}.face 仅支持 {', '.join(PLANAR_FACE_DIRECTIONS)}")
                    okm = False
                else:
                    refs[side] = {"component": ci, "face": face}
            elif "hole" in ref:
                hi = ref.get("hole")
                if not isinstance(hi, int) or isinstance(hi, bool) or hi < 0:
                    errors.append(f"mates[{i}].{side}.hole 必须是非负整数")
                    okm = False
                else:
                    refs[side] = {"component": ci, "hole": hi}
            else:
                errors.append(f"mates[{i}].{side} 需要 face 或 hole")
                okm = False
        if kind == "distance" and not (0 < float(m.get("distance_mm") or 0) <= 1000):
            errors.append(f"mates[{i}] distance 类型需要有效 distance_mm")
            okm = False
        if okm:
            nmates.append({"type": kind, "a": refs["a"], "b": refs["b"],
                           "distance_mm": float(m.get("distance_mm") or 0)})

    if errors:
        raise InstructionError("；".join(errors))

    return {"version": "1.0", "unit": "mm", "name": name,
            "components": ncomps, "mates": nmates,
            "explode": bool(instr.get("explode", False)),
            "drawing": instr.get("drawing") or {}}


# ---------------------------------------------------------------- 装配合规
def check_assembly(facts: dict) -> ComplianceReport:
    """装配事实 → 合规报告。facts 由 builder 收集（纯数据）。"""
    f: list[Finding] = []

    n = facts.get("component_count", 0)
    if n < 2:
        f.append(Finding("ASM-COMP-01", FAIL, _CLAUSE_ASM,
                         f"装配体仅 {n} 个零件（至少 2 个）"))
    else:
        f.append(Finding("ASM-COMP-01", "pass", _CLAUSE_ASM,
                         f"零件数 {n}"))

    req, got = facts.get("mates_requested", 0), facts.get("mates_applied", 0)
    if got != req:
        f.append(Finding("ASM-MATE-01", FAIL, _CLAUSE_ASM,
                         f"配合不完整：要求 {req}，实际 {got}",
                         suggestion="检查配合参考点是否落在有效面上"))
    else:
        f.append(Finding("ASM-MATE-01", "pass", _CLAUSE_ASM,
                         f"配合 {got}/{req} 全部应用"))

    if not facts.get("saved"):
        f.append(Finding("ASM-SAVE-01", FAIL, _CLAUSE_ASM, "装配体未保存"))
    else:
        f.append(Finding("ASM-SAVE-01", "pass", _CLAUSE_ASM, "装配体已保存"))

    if facts.get("explode_requested") and not facts.get("exploded"):
        f.append(Finding("ASM-EXPLODE-01", WARN, _CLAUSE_ASM,
                         "请求了爆炸视图但未生成（本机 CreateExplodedView 实测有假死风险，已跳过）"))

    drawing = facts.get("drawing") or {}
    if drawing:
        bom = drawing.get("bom") or {}
        if not bom.get("inserted"):
            f.append(Finding("ASM-BOM-01", WARN, _CLAUSE_BOM,
                             f"装配图未生成明细栏：{bom.get('reason', '未请求或失败')}"))
        elif bom.get("mode") == "text":
            f.append(Finding("ASM-BOM-03", WARN, _CLAUSE_BOM,
                             f"明细栏为文字降级版：{bom.get('reason', '')}"))
        elif bom.get("rows", 0) < n:
            f.append(Finding("ASM-BOM-02", FAIL, _CLAUSE_BOM,
                             f"明细栏行数 {bom.get('rows')} 少于零件数 {n}"))
        else:
            f.append(Finding("ASM-BOM-02", "pass", _CLAUSE_BOM,
                             f"明细栏 {bom.get('rows')} 行 / {bom.get('cols')} 列"))
    return ComplianceReport(f)
