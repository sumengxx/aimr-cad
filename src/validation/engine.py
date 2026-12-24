# -*- coding: utf-8 -*-
"""国标校验引擎：编排规则，输出 ComplianceReport。

入口：
    from validation.engine import validate_compliance
    report = validate_compliance(instruction_dict)
    print(report.format_text())

设计：
- 先跑“原始数据”规则（单位/有限数/正数），避免结构不完整的指令直接进 Schema；
- 再用 lenient Schema 规范化（跳过 GB 数值类拒绝），让所有问题都汇总成带条款号的
  Findings，而不是在第一个 SchemaError 处中断；
- 规则全部是纯函数，可单独测试。
"""

from __future__ import annotations

try:                                    # sys.path 指向 src/
    from core.schema import SchemaError, validate_instruction
except ImportError:                     # 从项目根 import src.validation...
    from src.core.schema import SchemaError, validate_instruction

from . import process_rules, rules
from .report import FAIL, PASS, WARN, ComplianceReport, Finding

CLAUSE_SCHEMA = "Schema v1"


def _schema_findings(exc: SchemaError) -> list[Finding]:
    out = []
    for msg in exc.errors:
        out.append(Finding("schema", FAIL, CLAUSE_SCHEMA, msg, path="",
                           suggestion="按 Schema v1 修正字段结构后重试"))
    return out


def _validate_v2_compliance(instr: dict) -> ComplianceReport:
    """Schema v2 特征树的合规检查（Phase A：extrude/cut/hole/fillet）。"""
    import math

    findings: list[Finding] = []
    if str(instr.get("unit", "")).lower() != "mm":
        findings.append(Finding("GB4458.4-3.2", FAIL, rules.CLAUSE_4458_2,
                                f"单位必须为 mm，收到 {instr.get('unit')!r}",
                                path="unit", expected="mm", actual=instr.get("unit")))
        return ComplianceReport(findings)
    try:
        norm = validate_instruction(instr, strict=False)
    except SchemaError as exc:
        for msg in exc.errors:
            findings.append(Finding("schema", FAIL, "Schema v2", msg))
        return ComplianceReport(findings)

    for i, f in enumerate(norm.get("features") or []):
        path = f"features[{i}]/{f.get('id')}"
        op = f.get("op")
        if op in ("extrude", "cut"):
            depth = f.get("depth")
            if op == "extrude" and (depth is None or depth <= 0):
                findings.append(Finding("GB4458.4-3.1", FAIL, rules.CLAUSE_4458_1,
                                        "拉伸深度必须大于 0", path=path))
            if op == "cut" and not f.get("through") and (depth is None or depth <= 0):
                findings.append(Finding("GB4458.4-3.1", FAIL, rules.CLAUSE_4458_1,
                                        "切除深度必须大于 0", path=path))
        elif op == "hole":
            spec = f.get("spec")
            htype = f.get("type", "simple")
            if spec and htype != "threaded":
                ok, msg, dia = rules.gb_data.check_hole_spec(spec, f.get("fit", "medium"))
                if not ok:
                    findings.append(Finding("GB5277-01", FAIL, rules.CLAUSE_5277, msg,
                                            path=path, actual=spec))
            else:
                dia = f.get("diameter")
                if dia is None or dia <= 0:
                    findings.append(Finding("PLAIN-01", FAIL, "图示直径（非螺纹孔）",
                                            "光孔直径必须大于 0", path=path))
            if htype == "threaded":
                nominal = f.get("nominal_diameter")
                if nominal is None and f.get("spec"):
                    import re as _re
                    m = _re.match(r"^M(\d+(?:\.\d+)?)$", str(f["spec"]).upper())
                    nominal = float(m.group(1)) if m else None
                if nominal is None:
                    findings.append(Finding("GB196-THREAD", WARN, "GB/T 196-2003 表 1",
                                            "螺纹规格未识别，仅按底孔建模",
                                            path=path, actual=f.get("spec")))
                elif dia is not None and not (0.7 * nominal <= dia <= nominal):
                    findings.append(Finding("GB196-THREAD", WARN, "GB/T 196-2003 表 1",
                                            f"底孔 Ø{dia:g} 与公称 M{nominal:g} 不匹配，"
                                            "请复核", path=path, actual=dia))
            if htype == "counterbore":
                cb_d = f.get("cb_diameter")
                cb_depth = f.get("cb_depth")
                if cb_d is None or cb_depth is None or cb_d <= (f.get("diameter") or 0):
                    findings.append(Finding("HOLE-CB", FAIL, "沉孔几何",
                                            "沉孔直径必须大于孔直径且沉孔深度大于 0",
                                            path=path))
        elif op == "fillet":
            ok, msg = rules.gb_data.check_fillet_radius(f.get("radius", 0))
            if not ok:
                findings.append(Finding("GB6403.4-3", FAIL, rules.CLAUSE_6403, msg,
                                        path=path, actual=f.get("radius")))
        elif op == "chamfer":
            ok, msg = rules.gb_data.check_chamfer_size(f.get("distance", 0))
            if not ok:
                findings.append(Finding("GB6403.4-3", FAIL, rules.CLAUSE_6403, msg,
                                        path=path, actual=f.get("distance")))
        elif op == "pattern":
            sources = f.get("source") or []
            known = {g.get("id") for g in (norm.get("features") or [])}
            missing = [s for s in sources if s not in known]
            if missing:
                findings.append(Finding("PAT-01", FAIL, "特征树",
                                        f"阵列种子 {missing!r} 不存在", path=path))
            if f.get("type") == "linear" and (f.get("spacing") or 0) <= 0:
                findings.append(Finding("PAT-02", FAIL, "特征树",
                                        "线性阵列间距必须大于 0", path=path))
        elif op == "shell":
            if (f.get("thickness") or 0) <= 0:
                findings.append(Finding("SHELL-01", FAIL, "抽壳几何",
                                        "抽壳壁厚必须大于 0", path=path))
        elif op == "mirror":
            known = {g.get("id") for g in (norm.get("features") or [])}
            missing = [s for s in (f.get("source") or []) if s not in known]
            if missing:
                findings.append(Finding("MIRROR-01", FAIL, "特征树",
                                        f"镜像源特征 {missing!r} 不存在", path=path))
        elif op == "loft":
            if len(f.get("sections") or []) < 2:
                findings.append(Finding("LOFT-01", FAIL, "放样几何",
                                        "放样至少需要 2 个平行截面", path=path))
            if f.get("wall_thickness") is not None and f["wall_thickness"] <= 0:
                findings.append(Finding("LOFT-02", FAIL, "放样几何",
                                        "薄壁放样壁厚必须大于 0", path=path))
        elif op == "sweep":
            if f.get("wall_thickness") is not None and f["wall_thickness"] <= 0:
                findings.append(Finding("SWEEP-01", FAIL, "扫描几何",
                                        "薄壁扫描壁厚必须大于 0", path=path))
        elif op == "rib":
            if (f.get("thickness") or 0) <= 0:
                findings.append(Finding("RIB-01", FAIL, "加强筋几何",
                                        "加强筋厚度必须大于 0", path=path))
        elif op == "helix":
            sec = f.get("section") or {}
            pitch = float(f.get("pitch") or 0.0)
            if sec.get("type") == "circle":
                sec_h = float(sec.get("diameter") or 0.0)
            elif sec.get("type") == "rect":
                sec_h = float(sec.get("h") or 0.0)
            elif sec.get("type") == "polygon" and sec.get("points"):
                as_vals = [float(p[1]) for p in sec["points"]]
                sec_h = max(as_vals) - min(as_vals)
            else:
                sec_h = 0.0
            if pitch > 0 and sec_h >= pitch - 1e-4:
                findings.append(Finding(
                    "HELIX-01", FAIL, "螺旋几何",
                    f"螺旋截面轴向高度 {sec_h:g} mm ≥ 螺距 {pitch:g} mm，相邻圈将自交失败",
                    path=path,
                ))
        elif op == "angled":
            if not f.get("through") and (f.get("depth") or 0) <= 0:
                findings.append(Finding("ANGLED-01", FAIL, "斜基准面几何",
                                        "斜基准面特征深度必须大于 0", path=path))

    # 近相切拦截（工艺经验，WARN 级）：圆截面特征水平近相切易产生薄片面/破面
    circles = []
    for i, f in enumerate(norm.get("features") or []):
        op = f.get("op")
        prof = f.get("profile") or {}
        if op in ("extrude", "cut") and prof.get("type") == "circle" \
                and not f.get("tilt_angle"):
            z0 = float(f.get("start_offset") or 0.0)
            d = f.get("depth")
            z1 = z0 + (float(d) if d is not None else 1e9)   # 贯穿切除按很长处理
            z0, z1 = min(z0, z1), max(z0, z1)
            circles.append((f"features[{i}]/{f.get('id')}",
                            float(prof["cx"]), float(prof["cy"]), float(prof["r"]),
                            z0, z1))
        elif op == "sphere":
            cc = f.get("center") or [0.0, 0.0]
            r = float(f.get("diameter") or 0.0) / 2.0
            circles.append((f"features[{i}]/{f.get('id')}",
                            float(cc[0]), float(cc[1]), r, -r, r))
    _TOL = 0.1
    for a in range(len(circles)):
        for b in range(a + 1, len(circles)):
            pa, pb = circles[a], circles[b]
            if min(pa[5], pb[5]) - max(pa[4], pb[4]) <= 1e-9:
                continue
            dist = math.hypot(pa[1] - pb[1], pa[2] - pb[2])
            which = None
            if abs(dist - (pa[3] + pb[3])) <= _TOL:
                which = "外切"
            elif dist > _TOL and abs(dist - abs(pa[3] - pb[3])) <= _TOL:
                which = "内切"
            if which:
                findings.append(Finding(
                    "GEO-TANGENT", WARN, "工艺经验（近相切拦截）",
                    f"两圆截面{which}（圆心距 {dist:.3f} ≈ 半径组合），"
                    "易产生薄片面/破面",
                    path=f"{pa[0]} × {pb[0]}",
                    suggestion="偏移 ≥0.2mm 错开，或用 embed 埋入消除薄片面"))

    if not any(f.status == FAIL for f in findings):
        findings.append(Finding("V2-OK", PASS, "", "v2 特征树检查通过"))
    return ComplianceReport(findings)


def validate_compliance(instr: dict) -> ComplianceReport:
    """对原始建模指令做完整国标校验，返回报告（不抛 SchemaError）。"""
    if isinstance(instr, dict) and str(instr.get("version")) == "2.0":
        return _validate_v2_compliance(instr)
    findings: list[Finding] = []

    # ① 原始数据规则（不依赖 Schema 规范化）
    raw = rules.check_units(instr)
    findings.extend(raw)
    if any(f.status == FAIL for f in raw):
        return ComplianceReport(findings)
    if not raw:
        findings.append(Finding("GB4458.4-3.2", PASS, rules.CLAUSE_4458_2,
                                "单位与数值检查通过"))

    # ② lenient Schema（结构错误仍是硬错误）
    try:
        norm = validate_instruction(instr, strict=False)
    except SchemaError as exc:
        findings.extend(_schema_findings(exc))
        return ComplianceReport(findings)

    # ③ 各规则
    base = norm.get("base_feature") or {}
    groups = [
        ("GB5277", bool(base.get("holes")), rules.check_holes(norm),
         "孔规格、通孔直径与整圆包容检查通过"),
        ("GB6403.4", bool(norm.get("fillets")), rules.check_fillets(norm),
         "圆角半径检查通过"),
        ("GB1800.2", bool(norm.get("tolerances")), rules.check_tolerances(norm),
         "公差带检查通过"),
        ("GB4458.4-3.4", bool(norm.get("dimensions")), rules.check_dimensions(norm),
         "尺寸链检查通过（无封闭尺寸链）"),
        # 工艺可行性（Wave 1 / A1）：WARN 级不阻断；阈值来自原始指令的可选 process 对象
        ("PROC", True, process_rules.check_process(norm, instr.get("process")),
         "工艺可行性检查通过（无预警）"),
    ]
    for _name, has_data, items, pass_msg in groups:
        findings.extend(items)
        if has_data and not items:
            findings.append(Finding(_name, PASS, "", pass_msg))

    return ComplianceReport(findings)


def is_compliant(instr: dict) -> bool:
    return validate_compliance(instr).ok
