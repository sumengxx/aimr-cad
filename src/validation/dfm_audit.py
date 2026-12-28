# -*- coding: utf-8 -*-
"""Industrial Multi-Process DFM (Design for Manufacturability) Audit Engine (v3.6.0).

Provides genuine, factory-aligned manufacturability inspection in two complementary modes:

  1. Instruction / Parametric Spec DFM Audit (`audit_instruction_dfm`):
     Zero-COM, millisecond pre-build verification of Schema v1/v2 instructions and
     design specs against five authoritative industrial process rulebooks:
       - `cnc_machining`   (Xometry / Protolabs / GB CNC milling & turning + RMS tree order)
       - `shaft_bearing`   (SKF / GB/T 276 / GB/T 297 / GB/T 6403.4 fillets, shoulders, fits)
       - `sheet_metal`     (Laser/punch + press-brake bend radius, 2.5t+R hole clearance, relief)
       - `casting_molding` (Sand/die casting & injection molding draft, uniform wall, rib ratio)
       - `fdm_3d_print`    (FDM/SLA minimum wall, functional clearance >= 0.30 mm, min hole)

  2. Real 3D STEP B-rep Geometric DFM Scanner (`audit_step_brep_dfm`):
     In-memory OpenCASCADE B-rep inspection via Gmsh (zero SolidWorks COM, zero scratch
     files) measuring real solid volume, bounding box, Buy-to-Fly material utilization,
     internal cylindrical holes (diameter & L/D depth ratio), concave sharp 90-deg
     internal corners (unmachinable CNC pockets), minimum fillet radii, and zero-draft
     vertical faces along the mold pull axis.

Engineering honesty:
  - Distinguishes `FAIL` (unmanufacturable / high defect risk), `WARN` (cost driver /
    process advisory), and `INFO` (shop-floor drawing/GD&T reminder).
  - Never fabricates non-existent GB clause numbers; cites real standards (GB/T 1800,
    GB/T 6403.4, GB/T 276, GB/T 297, GB/T 1804, ISO 2768) and industrial DFM baselines
    (SKF, Xometry, Protolabs, Resilient Modeling Strategy).
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import threading
from typing import Any

import numpy as np

try:
    from core import engineering_materials as matlib
    from core import gb_data
    from core.schema import profile_bounds
except ImportError:
    from src.core import engineering_materials as matlib
    from src.core import gb_data
    from src.core.schema import profile_bounds

from .geometry import distance_to_boundary

_OCC_LOCK = threading.Lock()

PROCESS_CATALOG: dict[str, dict[str, Any]] = {
    "cnc_machining": {
        "id": "cnc_machining",
        "label": "CNC 机加工（车/铣）",
        "standards": ["Xometry/Protolabs CNC DFM", "GB/T 1804-m / ISO 2768-mK", "RMS 韧性特征树"],
        "description": "检查薄壁、90°不可铣内腔尖角、深腔/盲孔深径比、螺纹孔工艺与 RMS 特征树顺序。",
    },
    "shaft_bearing": {
        "id": "shaft_bearing",
        "label": "轴类与轴承安装（SKF / GB）",
        "standards": ["SKF Bearing Mounting Guidelines", "GB/T 276 / GB/T 297", "GB/T 6403.4-2008"],
        "description": "检查轴承位轴肩圆角 ra ≤ rs_min、轴肩支承高度与拉马空间、磨削越程槽与配合公差建议。",
    },
    "sheet_metal": {
        "id": "sheet_metal",
        "label": "钣金冲折与激光下料",
        "standards": ["Protolabs/Xometry Sheet Metal DFM", "GB/T 708 标准板厚"],
        "description": "检查标准板厚、最小折弯内半径 R≥t、孔边到折弯线安全距 ≥2.5t+R、折弯边高与释放槽。",
    },
    "casting_molding": {
        "id": "casting_molding",
        "label": "铸造 / 注塑成型",
        "standards": ["工业铸造/注塑模具 DFM", "GB/T 6414 铸件尺寸公差"],
        "description": "检查起模拔模斜度（铸造 1~3°/注塑 0.5~2°）、最小壁厚与壁厚均匀性、加强筋比例与铸造圆角。",
    },
    "fdm_3d_print": {
        "id": "fdm_3d_print",
        "label": "3D 打印原型（FDM / SLA）",
        "standards": ["桌面/工业级 FDM & SLA 打印规范"],
        "description": "检查最小可打印壁厚、最小通孔直径及装配活动配合间隙（防止 0.04 mm 机加工间隙粘死）。",
    },
}

PROCESS_ALIASES: dict[str, str] = {
    "cnc": "cnc_machining",
    "cnc_milling": "cnc_machining",
    "milling": "cnc_machining",
    "machining": "cnc_machining",
    "cnc_turning": "cnc_machining",
    "turning": "shaft_bearing",
    "lathe": "shaft_bearing",
    "shaft": "shaft_bearing",
    "shaft_turning": "shaft_bearing",
    "bearing": "shaft_bearing",
    "sheet": "sheet_metal",
    "bending": "sheet_metal",
    "stamping": "sheet_metal",
    "casting": "casting_molding",
    "molding": "casting_molding",
    "injection_molding": "casting_molding",
    "injection": "casting_molding",
    "die_casting": "casting_molding",
    "sand_casting": "casting_molding",
    "additive_3dp": "fdm_3d_print",
    "3d_print": "fdm_3d_print",
    "3d_printing": "fdm_3d_print",
    "additive": "fdm_3d_print",
    "fdm": "fdm_3d_print",
    "sla": "fdm_3d_print",
    "sls": "fdm_3d_print",
}


def normalize_process_name(process: str | None) -> str:
    """Resolve canonical DFM process key from official IDs or common industrial aliases."""
    raw = str(process or "cnc_machining").strip().lower().replace("-", "_").replace(" ", "_")
    if not raw:
        return "cnc_machining"
    if raw in PROCESS_CATALOG:
        return raw
    return PROCESS_ALIASES.get(raw, raw)

# Authoritative SKF / GB/T 276 & GB/T 297 bearing mounting reference table
# (d_mm, D_mm, B_mm, rs_min_mm, ra_max_mm, h_shoulder_min_mm, h_shoulder_max_mm, type)
SKF_BEARING_MOUNTING_TABLE: dict[str, dict[str, Any]] = {
    "6204": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 20.0, "D_mm": 47.0, "B_mm": 14.0, "rs_min_mm": 1.0, "ra_max_mm": 1.0, "shoulder_d_min_mm": 25.6, "shoulder_d_max_mm": 28.0, "shaft_fit": "k5 / k6", "housing_fit": "H7"},
    "6205": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 25.0, "D_mm": 52.0, "B_mm": 15.0, "rs_min_mm": 1.0, "ra_max_mm": 1.0, "shoulder_d_min_mm": 30.6, "shoulder_d_max_mm": 33.5, "shaft_fit": "k5 / k6", "housing_fit": "H7"},
    "6206": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 30.0, "D_mm": 62.0, "B_mm": 16.0, "rs_min_mm": 1.0, "ra_max_mm": 1.0, "shoulder_d_min_mm": 35.6, "shoulder_d_max_mm": 40.0, "shaft_fit": "k5 / k6", "housing_fit": "H7"},
    "6207": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 35.0, "D_mm": 72.0, "B_mm": 17.0, "rs_min_mm": 1.1, "ra_max_mm": 1.0, "shoulder_d_min_mm": 42.0, "shoulder_d_max_mm": 46.5, "shaft_fit": "k5 / k6", "housing_fit": "H7"},
    "6208": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 40.0, "D_mm": 80.0, "B_mm": 18.0, "rs_min_mm": 1.1, "ra_max_mm": 1.0, "shoulder_d_min_mm": 47.0, "shoulder_d_max_mm": 52.0, "shaft_fit": "k5 / k6", "housing_fit": "H7"},
    "6210": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 50.0, "D_mm": 90.0, "B_mm": 20.0, "rs_min_mm": 1.1, "ra_max_mm": 1.0, "shoulder_d_min_mm": 57.0, "shoulder_d_max_mm": 62.0, "shaft_fit": "k5 / k6", "housing_fit": "H7"},
    "6310": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 50.0, "D_mm": 110.0, "B_mm": 27.0, "rs_min_mm": 2.0, "ra_max_mm": 2.0, "shoulder_d_min_mm": 61.0, "shoulder_d_max_mm": 68.5, "shaft_fit": "k6 / m5", "housing_fit": "H7"},
    "6312": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 60.0, "D_mm": 130.0, "B_mm": 31.0, "rs_min_mm": 2.1, "ra_max_mm": 2.0, "shoulder_d_min_mm": 72.0, "shoulder_d_max_mm": 81.5, "shaft_fit": "m5 / m6", "housing_fit": "H7"},
    "6314": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 70.0, "D_mm": 150.0, "B_mm": 35.0, "rs_min_mm": 2.1, "ra_max_mm": 2.0, "shoulder_d_min_mm": 82.0, "shoulder_d_max_mm": 94.0, "shaft_fit": "m5 / m6", "housing_fit": "H7"},
    "6316": {"type": "深沟球轴承 (GB/T 276)", "d_mm": 80.0, "D_mm": 170.0, "B_mm": 39.0, "rs_min_mm": 2.1, "ra_max_mm": 2.0, "shoulder_d_min_mm": 92.0, "shoulder_d_max_mm": 108.0, "shaft_fit": "m5 / m6", "housing_fit": "H7"},
    "30206": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 30.0, "D_mm": 62.0, "B_mm": 17.25, "rs_min_mm": 1.0, "ra_max_mm": 1.0, "shoulder_d_min_mm": 37.5, "shoulder_d_max_mm": 42.0, "shaft_fit": "k6 / m6", "housing_fit": "H7 / J7"},
    "30207": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 35.0, "D_mm": 72.0, "B_mm": 18.25, "rs_min_mm": 1.5, "ra_max_mm": 1.5, "shoulder_d_min_mm": 43.5, "shoulder_d_max_mm": 49.0, "shaft_fit": "k6 / m6", "housing_fit": "H7 / J7"},
    "30208": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 40.0, "D_mm": 80.0, "B_mm": 19.75, "rs_min_mm": 1.5, "ra_max_mm": 1.5, "shoulder_d_min_mm": 48.5, "shoulder_d_max_mm": 55.0, "shaft_fit": "k6 / m6", "housing_fit": "H7 / J7"},
    "30209": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 45.0, "D_mm": 85.0, "B_mm": 20.75, "rs_min_mm": 1.5, "ra_max_mm": 1.5, "shoulder_d_min_mm": 53.5, "shoulder_d_max_mm": 60.0, "shaft_fit": "k6 / m6", "housing_fit": "H7 / J7"},
    "30210": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 50.0, "D_mm": 90.0, "B_mm": 21.75, "rs_min_mm": 1.5, "ra_max_mm": 1.5, "shoulder_d_min_mm": 58.5, "shoulder_d_max_mm": 65.0, "shaft_fit": "k6 / m6", "housing_fit": "H7 / J7"},
    "30211": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 55.0, "D_mm": 100.0, "B_mm": 22.75, "rs_min_mm": 2.0, "ra_max_mm": 1.5, "shoulder_d_min_mm": 64.5, "shoulder_d_max_mm": 72.0, "shaft_fit": "m6", "housing_fit": "H7 / J7"},
    "30212": {"type": "圆锥滚子轴承 (GB/T 297)", "d_mm": 60.0, "D_mm": 110.0, "B_mm": 23.75, "rs_min_mm": 2.0, "ra_max_mm": 1.5, "shoulder_d_min_mm": 70.0, "shoulder_d_max_mm": 79.0, "shaft_fit": "m6", "housing_fit": "H7 / J7"},
}

STANDARD_SHEET_THICKNESSES_MM = (0.5, 0.8, 1.0, 1.2, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 12.0)

# Coarse metric pitches for blind tapped hole lead-in allowance (3*P minimum)
_METRIC_PITCH_MM: dict[str, float] = {
    "M3": 0.5, "M4": 0.7, "M5": 0.8, "M6": 1.0, "M8": 1.25, "M10": 1.5,
    "M12": 1.75, "M14": 2.0, "M16": 2.0, "M18": 2.5, "M20": 2.5, "M24": 3.0,
}

_MATERIAL_DENSITY_KG_M3: dict[str, float] = {
    "45": 7850.0, "40cr": 7850.0, "q235": 7850.0, "q355": 7850.0, "304": 7930.0,
    "ht200": 7200.0, "ht250": 7250.0, "6061": 2700.0, "7075": 2810.0,
    "abs": 1050.0, "pla": 1240.0, "pa6": 1140.0, "pom": 1410.0,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_density_and_class(material: str | None) -> tuple[float, str, str]:
    """Return (density_kg_m3, family: 'metal'|'cast_iron'|'plastic', display_name)."""
    raw = str(material or "Q235").strip()
    low = raw.lower()
    # Try project authoritative material library first
    try:
        m = matlib.resolve_material(raw)
        dens = float(m.get("density_kg_m3") or 7850.0)
        name = str(m.get("name") or raw)
        if "ht" in low or "铸铁" in name:
            return dens, "cast_iron", name
        if any(tok in low for tok in ("abs", "pla", "petg", "pa6", "nylon", "pom", "pc", "塑料", "尼龙")):
            return dens, "plastic", name
        return dens, "metal", name
    except Exception:
        pass
    for key, dens in _MATERIAL_DENSITY_KG_M3.items():
        if key in low:
            if key.startswith("ht"):
                return dens, "cast_iron", raw
            if key in ("abs", "pla", "pa6", "pom"):
                return dens, "plastic", raw
            return dens, "metal", raw
    if any(tok in low for tok in ("abs", "pla", "petg", "尼龙", "塑料", "树脂")):
        return 1150.0, "plastic", raw
    if "铸铁" in raw or "ht" in low:
        return 7200.0, "cast_iron", raw
    return 7850.0, "metal", raw


def _make_finding(
    code: str,
    severity: str,
    process: str,
    title: str,
    message: str,
    *,
    standard_ref: str = "",
    path: str = "",
    actual: str = "",
    limit: str = "",
    fix_suggestion: str = "",
    cost_impact: str = "medium",
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,  # FAIL | WARN | INFO
        "process": process,
        "title": title,
        "message": message,
        "standard_ref": standard_ref,
        "path": path,
        "actual": actual,
        "limit": limit,
        "fix_suggestion": fix_suggestion,
        "cost_impact": cost_impact,
    }


def _score_and_grade(findings: list[dict[str, Any]]) -> dict[str, Any]:
    fails = sum(1 for f in findings if f["severity"] == "FAIL")
    warns = sum(1 for f in findings if f["severity"] == "WARN")
    infos = sum(1 for f in findings if f["severity"] == "INFO")
    score = max(0, 100 - fails * 22 - warns * 7 - infos * 1)
    if fails > 0:
        grade = "BLOCKED_UNMANUFACTURABLE"
        grade_label = "存在不可加工/高风险项（须先整改）"
        ready = False
    elif warns >= 3 or score < 75:
        grade = "NEEDS_DFM_POLISH"
        grade_label = "可制造但存在显著工艺/成本风险（建议优化）"
        ready = False
    else:
        grade = "READY_FOR_QUOTE"
        grade_label = "工艺可行，满足下发报价/试制基线"
        ready = True
    return {
        "score": int(score),
        "grade": grade,
        "grade_label": grade_label,
        "manufacturing_ready": bool(ready),
        "fail_count": fails,
        "warn_count": warns,
        "info_count": infos,
    }


def get_dfm_rules_catalog() -> dict[str, Any]:
    """Return full DFM rulebook metadata & SKF bearing mounting reference table."""
    return {
        "engine_version": "3.6.0",
        "processes": list(PROCESS_CATALOG.values()),
        "skf_bearing_table": SKF_BEARING_MOUNTING_TABLE,
        "standard_sheet_thicknesses_mm": list(STANDARD_SHEET_THICKNESSES_MM),
    }


# ===========================================================================
# 1. Instruction / Parametric Design Spec DFM Audit (Pre-Build, Zero-COM)
# ===========================================================================
def _collect_instruction_geometry(instr: dict[str, Any]) -> dict[str, Any]:
    """Extract normalized geometric features from either Schema v1 or Schema v2 instructions."""
    is_v2 = str(instr.get("schema_version") or "").startswith("2") or isinstance(instr.get("features"), list)
    extrudes: list[dict[str, Any]] = []
    cuts: list[dict[str, Any]] = []
    holes: list[dict[str, Any]] = []
    fillets: list[dict[str, Any]] = []
    chamfers: list[dict[str, Any]] = []
    shells: list[dict[str, Any]] = []
    ribs: list[dict[str, Any]] = []
    sheet_metals: list[dict[str, Any]] = []
    shaft_undercuts: list[dict[str, Any]] = []
    drafts: list[float] = []
    feature_sequence: list[tuple[int, str, str]] = []  # (idx, kind, id)

    if is_v2:
        for idx, feat in enumerate(instr.get("features") or []):
            if not isinstance(feat, dict):
                continue
            kind = str(feat.get("op") or feat.get("type") or "").strip().lower()
            fid = str(feat.get("id") or f"feat_{idx}")
            feature_sequence.append((idx, kind, fid))
            if float(feat.get("draft_angle") or feat.get("draft_deg") or 0.0) > 0:
                drafts.append(float(feat.get("draft_angle") or feat.get("draft_deg")))
            if kind in ("extrude", "boss_extrude", "revolve"):
                extrudes.append({**feat, "_idx": idx, "_id": fid})
            elif kind == "sheet_metal_base":
                sheet_metals.append({**feat, "_idx": idx, "_id": fid})
                extrudes.append({**feat, "_idx": idx, "_id": fid})
            elif kind == "shaft_undercut":
                shaft_undercuts.append({**feat, "_idx": idx, "_id": fid})
                cuts.append({**feat, "_idx": idx, "_id": fid})
            elif kind in ("cut", "extrude_cut", "pocket", "cut_revolve"):
                cuts.append({**feat, "_idx": idx, "_id": fid})
            elif kind in ("hole", "hole_wizard", "tapped_hole", "threaded_hole"):
                holes.append({**feat, "_idx": idx, "_id": fid})
            elif kind == "fillet":
                fillets.append({**feat, "_idx": idx, "_id": fid})
            elif kind == "chamfer":
                chamfers.append({**feat, "_idx": idx, "_id": fid})
            elif kind == "shell":
                shells.append({**feat, "_idx": idx, "_id": fid})
            elif kind == "rib":
                ribs.append({**feat, "_idx": idx, "_id": fid})
    else:
        base = instr.get("base_feature") or {}
        if base:
            extrudes.append({**base, "_idx": 0, "_id": "base_feature"})
            feature_sequence.append((0, "extrude", "base_feature"))
            for hi, h in enumerate(base.get("holes") or []):
                holes.append({**h, "_idx": 0, "_id": f"base_hole_{hi}"})
        for ci, c in enumerate(instr.get("cuts") or []):
            cuts.append({**c, "_idx": 1 + ci, "_id": f"cut_{ci}"})
            feature_sequence.append((1 + ci, "cut", f"cut_{ci}"))
        for fi, f in enumerate(instr.get("fillets") or []):
            fillets.append({**f, "_idx": 100 + fi, "_id": f"fillet_{fi}"})
            feature_sequence.append((100 + fi, "fillet", f"fillet_{fi}"))
        for chi, ch in enumerate(instr.get("chamfers") or []):
            chamfers.append({**ch, "_idx": 200 + chi, "_id": f"chamfer_{chi}"})
            feature_sequence.append((200 + chi, "chamfer", f"chamfer_{chi}"))

    # Base bounding estimate
    base_profile = None
    base_depth = None
    short_side = None
    for ex in extrudes:
        prof = ex.get("profile")
        if isinstance(prof, dict) and prof.get("type"):
            try:
                x0, y0, x1, y1 = profile_bounds(prof)
                base_profile = prof
                short_side = min(abs(x1 - x0), abs(y1 - y0))
                base_depth = float(ex.get("depth") or ex.get("depth_mm") or 0.0) or None
                break
            except Exception:
                pass

    return {
        "is_v2": is_v2,
        "extrudes": extrudes,
        "cuts": cuts,
        "holes": holes,
        "fillets": fillets,
        "chamfers": chamfers,
        "shells": shells,
        "ribs": ribs,
        "sheet_metals": sheet_metals,
        "shaft_undercuts": shaft_undercuts,
        "drafts": drafts,
        "feature_sequence": feature_sequence,
        "base_profile": base_profile,
        "base_depth_mm": base_depth,
        "short_side_mm": short_side,
    }


def _audit_rms_feature_tree(g: dict[str, Any], process: str, findings: list[dict[str, Any]]) -> None:
    """Resilient Modeling Strategy (RMS): fillets/chamfers must appear AFTER core cuts/holes."""
    seq = g["feature_sequence"]
    if not seq:
        return
    last_core_idx = -1
    last_core_id = ""
    for idx, kind, fid in seq:
        if kind in ("extrude", "boss_extrude", "revolve", "sheet_metal_base", "cut", "extrude_cut", "pocket", "shaft_undercut", "hole", "hole_wizard", "tapped_hole", "shell", "rib"):
            last_core_idx = idx
            last_core_id = fid
    early_cosmetics = [
        fid for idx, kind, fid in seq
        if kind in ("fillet", "chamfer") and idx < last_core_idx
    ]
    if early_cosmetics:
        findings.append(_make_finding(
            "DFM-RMS-ORDER", "WARN", process,
            "RMS 韧性特征树顺序违规：圆角/倒角早于主体切除或孔特征",
            f"修饰特征 {', '.join(early_cosmetics)} 位于核心特征 {last_core_id} 之前，修改上游尺寸时易引发拓扑面 ID 漂移报错。",
            standard_ref="Resilient Modeling Strategy (RMS)",
            path="features",
            actual=f"前置修饰特征 {len(early_cosmetics)} 个",
            limit="圆角/倒角置于特征树末尾",
            fix_suggestion="将所有非工艺必须的 fillet / chamfer 移至 extrude / cut / hole 之后。",
            cost_impact="low",
        ))


def audit_instruction_dfm(
    instruction: dict[str, Any],
    *,
    process: str = "cnc_machining",
    material: str | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run authoritative pre-build DFM audit on a Schema v1/v2 modeling instruction or spec."""
    proc = normalize_process_name(process)
    if proc not in PROCESS_CATALOG:
        raise ValueError(f"不支持的 DFM 工艺类型：{process!r}（可选：{', '.join(PROCESS_CATALOG)}）")
    opts = dict(options or {})
    mfg_meta = instruction.get("manufacturing") if isinstance(instruction.get("manufacturing"), dict) else {}
    dens, mat_family, mat_name = _resolve_density_and_class(
        material or mfg_meta.get("material") or instruction.get("material")
    )
    g = _collect_instruction_geometry(instruction)
    findings: list[dict[str, Any]] = []

    # Always check RMS feature ordering across all processes
    _audit_rms_feature_tree(g, proc, findings)

    # ---- 1. CNC MACHINING RULES (Xometry / Protolabs / GB) ----
    if proc == "cnc_machining":
        min_wall_fail = 1.5 if mat_family == "plastic" else 0.8
        min_wall_warn = 2.0 if mat_family == "plastic" else 1.5

        # 1a. Thin base/shell wall check
        for sh in g["shells"]:
            wt = float(sh.get("thickness") or sh.get("thickness_mm") or 0.0)
            if wt > 0 and wt < min_wall_fail:
                findings.append(_make_finding(
                    "DFM-CNC-WALL", "FAIL", proc, "CNC 抽壳薄壁低于加工极限",
                    f"抽壳壁厚 {wt:g} mm < {min_wall_fail:g} mm（{mat_name}），铣削易振刀、穿孔或严重翘曲。",
                    standard_ref="Xometry / Protolabs CNC DFM", path=sh["_id"],
                    actual=f"{wt:g} mm", limit=f"≥ {min_wall_fail:g} mm",
                    fix_suggestion=f"将壁厚增至 ≥ {min_wall_warn:g} mm。", cost_impact="high",
                ))
            elif wt > 0 and wt < min_wall_warn:
                findings.append(_make_finding(
                    "DFM-CNC-WALL", "WARN", proc, "CNC 薄壁偏薄（需轻切降速）",
                    f"抽壳壁厚 {wt:g} mm 偏薄（建议 ≥ {min_wall_warn:g} mm），加工成本与变形风险上升。",
                    standard_ref="Xometry / Protolabs CNC DFM", path=sh["_id"],
                    actual=f"{wt:g} mm", limit=f"建议 ≥ {min_wall_warn:g} mm",
                    fix_suggestion=f"增厚至 ≥ {min_wall_warn:g} mm 或增设工艺加强筋。", cost_impact="medium",
                ))
        if g["base_depth_mm"] is not None and g["base_depth_mm"] < min_wall_fail:
            findings.append(_make_finding(
                "DFM-CNC-THIN", "FAIL", proc, "主体板厚低于 CNC 装夹极限",
                f"基础厚度 {g['base_depth_mm']:g} mm < {min_wall_fail:g} mm，常规虎钳/夹具加工易变形。",
                standard_ref="Xometry CNC DFM", path="base",
                actual=f"{g['base_depth_mm']:g} mm", limit=f"≥ {min_wall_fail:g} mm",
                fix_suggestion="改用钣金激光切割，或将 CNC 板厚增至 ≥ 2.0 mm。", cost_impact="high",
            ))

        # 1b. Internal pocket 90-degree sharp corners & deep narrow pockets
        fillet_radii = [float(f.get("radius") or f.get("radius_mm") or 0.0) for f in g["fillets"]]
        has_any_fillet = any(r > 0.2 for r in fillet_radii)
        for c in g["cuts"]:
            cp = c.get("profile") or {}
            ctype = str(cp.get("type") or "").lower()
            cdepth = float(c.get("depth") or c.get("depth_mm") or 0.0)
            through = bool(c.get("through_all"))
            eff_w = None
            if ctype in ("rect", "polygon"):
                try:
                    x0, y0, x1, y1 = profile_bounds(cp)
                    eff_w = min(abs(x1 - x0), abs(y1 - y0))
                except Exception:
                    eff_w = None
                # Sharp 90-deg internal pocket check!
                corner_r = float(cp.get("corner_radius") or cp.get("fillet_r") or c.get("corner_radius") or 0.0)
                if corner_r <= 0.0 and not has_any_fillet:
                    rec_r = round(max(2.0, (cdepth / 3.0) if cdepth > 0 else 3.0), 1)
                    sev = "FAIL" if (not through and cdepth > 2.0) else "WARN"
                    findings.append(_make_finding(
                        "DFM-CNC-CORNER", sev, proc, "内腔存在 90° 尖角（标准立铣刀无法清角）",
                        f"切除特征 {c['_id']} 采用直角轮廓（{ctype}）且未配置内圆角；圆柄立铣刀无法加工绝对直角内腔，被迫上电火花（EDM）将使成本翻倍。",
                        standard_ref="Xometry / Protolabs CNC Internal Corner Rule", path=c["_id"],
                        actual="R = 0 mm（尖角）", limit=f"建议内角 R ≥ {rec_r:g} mm（> 腔深/3）",
                        fix_suggestion=f"在型腔四角加设标准立铣刀圆角 R{rec_r:g} mm（或增设避空狗骨角）。",
                        cost_impact="high",
                    ))
            elif ctype == "circle":
                eff_w = float(cp.get("r") or 0.0) * 2.0 or float(cp.get("d") or 0.0)

            if not through and cdepth > 0 and eff_w and eff_w > 0:
                ratio = cdepth / eff_w
                if ratio > 10.0:
                    findings.append(_make_finding(
                        "DFM-CNC-POCKET", "FAIL", proc, "盲腔/深孔深宽比超过常规刀具极限 (>10D)",
                        f"特征 {c['_id']} 深 {cdepth:g} mm / 宽 {eff_w:g} mm = {ratio:.1f}D，远超常规钻铣极限。",
                        standard_ref="Protolabs CNC Pocket Depth Rule", path=c["_id"],
                        actual=f"{ratio:.1f}D", limit="≤ 6D（极限 ≤ 10D）",
                        fix_suggestion="改为通孔、双面加工或增大槽宽/孔径。", cost_impact="high",
                    ))
                elif ratio > 5.0:
                    findings.append(_make_finding(
                        "DFM-CNC-POCKET", "WARN", proc, "盲腔/盲孔偏深 (>5D)，排屑与让刀风险高",
                        f"特征 {c['_id']} 深宽比达 {ratio:.1f}D（建议 ≤ 4~5D）。",
                        standard_ref="Xometry CNC Pocket Depth Rule", path=c["_id"],
                        actual=f"{ratio:.1f}D", limit="≤ 5.0D",
                        fix_suggestion="减浅盲深、改为贯通孔或加大刀具可进入宽度。", cost_impact="medium",
                    ))

        # 1c. Hole wall distance & tapped hole lead-in verification
        for h in g["holes"]:
            dia = float(h.get("diameter_mm") or h.get("diameter") or 0.0)
            depth = float(h.get("depth") or h.get("depth_mm") or 0.0)
            through = bool(h.get("through_all") or h.get("through"))
            h_kind = str(h.get("op") or h.get("type") or "").strip().lower()
            is_thread = bool(h.get("thread") or h.get("thread_spec") or h_kind in ("tapped_hole", "threaded_hole") or h.get("hole_wizard") or (h_kind == "hole_wizard" and h.get("size")))
            spec_str = str(h.get("thread_spec") or h.get("size") or "").upper().strip()
            # Check hole edge wall against base profile
            if g["base_profile"] is not None and dia > 0:
                pos_list = h.get("positions") or ([h["pos"]] if "pos" in h else [])
                for pt in pos_list:
                    try:
                        wall = distance_to_boundary(g["base_profile"], float(pt[0]), float(pt[1])) - dia * 0.5
                        if wall < min_wall_fail:
                            findings.append(_make_finding(
                                "DFM-CNC-EDGE", "FAIL", proc, "孔边到轮廓边净壁厚过薄（钻孔易破边）",
                                f"孔 {h['_id']} (Ø{dia:g}) 在 ({pt[0]:g}, {pt[1]:g}) 距轮廓边仅 {wall:.2f} mm。",
                                standard_ref="Xometry CNC Hole Wall Rule", path=h["_id"],
                                actual=f"{wall:.2f} mm", limit=f"≥ {min_wall_warn:g} mm",
                                fix_suggestion="内移孔位或局部加宽安装耳座。", cost_impact="high",
                            ))
                        elif wall < max(min_wall_warn, 0.4 * dia):
                            findings.append(_make_finding(
                                "DFM-CNC-EDGE", "WARN", proc, "孔边距偏紧，钻削易变形",
                                f"孔 {h['_id']} (Ø{dia:g}) 净边距 {wall:.2f} mm（建议 ≥ max({min_wall_warn:g}, 0.4D)）。",
                                standard_ref="Xometry CNC Hole Wall Rule", path=h["_id"],
                                actual=f"{wall:.2f} mm", limit=f"≥ {max(min_wall_warn, 0.4 * dia):.2f} mm",
                                fix_suggestion="适当增大边距以保证钻孔刚度与螺纹承载。", cost_impact="medium",
                            ))
                    except Exception:
                        pass
            # Check blind hole depth & tapped hole lead-in
            if not through and dia > 0 and depth > 0:
                dratio = depth / dia
                if dratio > 6.0:
                    findings.append(_make_finding(
                        "DFM-CNC-DRILL", "WARN", proc, "钻孔深径比偏大 (>6D)",
                        f"孔 {h['_id']} Ø{dia:g} × 深 {depth:g} mm（{dratio:.1f}D），建议控制 ≤ 5~6D。",
                        standard_ref="Xometry CNC Drilling Guide", path=h["_id"],
                        actual=f"{dratio:.1f}D", limit="≤ 6.0D",
                        fix_suggestion="改为通孔或减小孔深。", cost_impact="medium",
                    ))
                if is_thread:
                    pitch = _METRIC_PITCH_MM.get(spec_str.split("X")[0], 1.5)
                    eff_t = float(h.get("thread_depth_mm") or depth)
                    drill_d = float(h.get("drill_depth_mm") or depth)
                    if drill_d - eff_t < 3.0 * pitch - 1e-6:
                        findings.append(_make_finding(
                            "DFM-CNC-THREAD", "WARN", proc, "盲螺纹孔未留足 3P 丝锥底孔退刀余量",
                            f"螺纹孔 {h['_id']}（{spec_str or f'Ø{dia:g}'}）底孔深 {drill_d:g} mm 与有效螺纹深 {eff_t:g} mm 差值不足 3P（{3*pitch:.2f} mm），攻丝易断锥。",
                            standard_ref="GB/T 196 / Xometry Tapped Hole Rule", path=h["_id"],
                            actual=f"余量 {max(0.0, drill_d - eff_t):.2f} mm", limit=f"≥ {3*pitch:.2f} mm (3P)",
                            fix_suggestion=f"采用 SolidWorks 异型孔向导（Hole Wizard）并将钻孔深度设至 ≥ {eff_t + 3.5*pitch:.1f} mm。",
                            cost_impact="medium",
                        ))
            if is_thread and not h.get("hole_wizard") and h_kind != "hole_wizard":
                findings.append(_make_finding(
                    "DFM-CNC-HW", "INFO", proc, "建议采用 SolidWorks 原生异型孔向导（Hole Wizard）",
                    f"孔 {h['_id']} 为螺纹孔但未标记原生 Hole Wizard，工程图自动孔标注与下游 CAM 自动识孔可能丢失螺纹规格元数据。",
                    standard_ref="SolidWorks Production CAD Best Practices", path=h["_id"],
                    actual="普通圆孔/自定义特征", limit="原生 Hole Wizard",
                    fix_suggestion="切换为原生 Hole Wizard 生成标准攻丝底孔与装饰螺纹线。", cost_impact="low",
                ))

        # General shop-floor drawing reminder
        if not instruction.get("general_tolerance") and not mfg_meta.get("general_tolerance"):
            findings.append(_make_finding(
                "DFM-CNC-GDT", "INFO", proc, "未声明未注公差与表面粗糙度基线",
                "生产下发时须在工程图技术要求中明确未注公差（如 GB/T 1804-m / ISO 2768-mK）及默认表面粗糙度（如 Ra 3.2）。",
                standard_ref="GB/T 1804-2000 / ISO 2768", path="metadata",
                actual="未填写", limit="GB/T 1804-m",
                fix_suggestion="在自定义属性与工程图技术要求中补充材料牌号、未注公差与去毛刺要求。", cost_impact="low",
            ))

    # ---- 2. SHAFT & ROLLING BEARING MOUNTING RULES (SKF / GB/T 6403.4) ----
    elif proc == "shaft_bearing":
        uc0 = g["shaft_undercuts"][0] if g.get("shaft_undercuts") else {}
        bearing_code = str(opts.get("bearing_code") or uc0.get("bearing_code") or instruction.get("bearing_code") or "").strip().upper()
        brg = SKF_BEARING_MOUNTING_TABLE.get(bearing_code)
        shoulder_r = opts.get("shoulder_fillet_r_mm")
        if shoulder_r is None and g["fillets"]:
            shoulder_r = min(float(f.get("radius") or f.get("radius_mm") or 0.0) for f in g["fillets"])
        shoulder_d = opts.get("shoulder_d_mm") if opts.get("shoulder_d_mm") is not None else uc0.get("shoulder_diameter")
        has_undercut = bool(opts.get("has_grinding_undercut") or instruction.get("has_grinding_undercut") or g.get("shaft_undercuts"))

        if brg is not None:
            ra_max = float(brg["ra_max_mm"])
            if (shoulder_r is None or float(shoulder_r) <= 0.0) and not has_undercut:
                findings.append(_make_finding(
                    "DFM-SKF-NOFILLET", "FAIL", proc, "轴承位轴肩缺少过渡圆角（疲劳应力集中高风险）",
                    f"轴承 {bearing_code}（Ø{brg['d_mm']:g}）相邻轴肩未设置过渡圆角，旋转弯曲载荷下易在直角根部萌生疲劳裂纹。",
                    standard_ref="SKF Bearing Mounting / GB/T 6403.4", path="shaft.shoulder",
                    actual="ra = 0 mm", limit=f"0.5 mm ≤ ra ≤ {ra_max:g} mm",
                    fix_suggestion=f"增设 GB/T 6403.4 轴肩过渡圆角 R{min(ra_max, max(0.8, ra_max * 0.8)):g} mm 或磨削越程槽。",
                    cost_impact="high",
                ))
            elif shoulder_r is not None and float(shoulder_r) > ra_max + 1e-6:
                findings.append(_make_finding(
                    "DFM-SKF-FILLET", "FAIL", proc, "轴肩过渡圆角大于轴承倒角（必然顶歪轴承内圈！）",
                    f"轴肩圆角 ra = {float(shoulder_r):g} mm > 轴承 {bearing_code} 最大许用圆角 ra_max = {ra_max:g} mm（rs_min = {brg['rs_min_mm']:g} mm），内圈无法贴紧轴肩端面，将造成严重偏载早衰。",
                    standard_ref="SKF Bearing Mounting Guidelines", path="shaft.shoulder",
                    actual=f"ra = {float(shoulder_r):g} mm", limit=f"ra ≤ {ra_max:g} mm",
                    fix_suggestion=f"将轴肩圆角减小至 ≤ {ra_max:g} mm，或改用标准磨削退刀槽（GB/T 6403.5）。",
                    cost_impact="high",
                ))
            if shoulder_d is not None:
                sd = float(shoulder_d)
                if sd < brg["shoulder_d_min_mm"]:
                    findings.append(_make_finding(
                        "DFM-SKF-SHOULDER", "FAIL", proc, "轴肩直径偏小，轴向支承接触面不足",
                        f"轴肩 Ø{sd:g} mm < {bearing_code} 最小推荐支承直径 Ø{brg['shoulder_d_min_mm']:g} mm。",
                        standard_ref="SKF Bearing Abutment Dimensions", path="shaft.shoulder_d",
                        actual=f"Ø{sd:g} mm", limit=f"Ø{brg['shoulder_d_min_mm']:g} ~ Ø{brg['shoulder_d_max_mm']:g} mm",
                        fix_suggestion=f"加大轴肩直径至 Ø{round(0.5*(brg['shoulder_d_min_mm']+brg['shoulder_d_max_mm']), 1):g} mm。",
                        cost_impact="high",
                    ))
                elif sd > brg["shoulder_d_max_mm"]:
                    findings.append(_make_finding(
                        "DFM-SKF-PULLER", "WARN", proc, "轴肩过高，遮挡轴承内圈端面导致拉马无法拆卸",
                        f"轴肩 Ø{sd:g} mm > {bearing_code} 拆卸推荐上限 Ø{brg['shoulder_d_max_mm']:g} mm，维修时拉马钩抓不到内圈。",
                        standard_ref="SKF Bearing Dismounting Guidelines", path="shaft.shoulder_d",
                        actual=f"Ø{sd:g} mm", limit=f"≤ Ø{brg['shoulder_d_max_mm']:g} mm",
                        fix_suggestion=f"降低轴肩至 Ø{brg['shoulder_d_max_mm']:g} mm 以下，或在轴肩开对称拆卸缺口。",
                        cost_impact="medium",
                    ))
            findings.append(_make_finding(
                "DFM-SKF-FIT", "INFO", proc, f"SKF/GB 轴承 {bearing_code} 推荐配合与粗糙度基线",
                f"旋转内圈轴颈推荐 {brg['shaft_fit']}（Ra ≤ 0.8~1.6 μm，圆柱度 ≤ IT5/2）；固定外圈箱孔推荐 {brg['housing_fit']}（Ra ≤ 1.6~3.2 μm）；轴肩端面跳动控制 IT5~IT6。",
                standard_ref="SKF / ISO 286-2 / GB/T 1800", path="shaft.tolerance",
                actual="工程图待标注", limit=f"轴 {brg['shaft_fit']} / 孔 {brg['housing_fit']}",
                fix_suggestion="将推荐配合与端面垂直度写入零件工程图与技术要求。", cost_impact="low",
            ))
        if not has_undercut:
            findings.append(_make_finding(
                "DFM-SKF-UNDERCUT", "WARN", proc, "磨削轴承轴颈建议增设标准砂轮越程槽",
                "未检测到磨削退刀槽/越程槽声明；精磨 IT6/Ra0.8 轴承位时无越程槽将导致砂轮无法磨到根部。",
                standard_ref="GB/T 6403.5 / SKF Shaft Reliefs", path="shaft.undercut",
                actual="未配置越程槽", limit="建议配置砂轮越程槽",
                fix_suggestion="在轴承精磨轴颈根部按 GB/T 6403.5 增设宽 2~3 mm、深 0.3~0.5 mm 圆弧过渡越程槽。",
                cost_impact="low",
            ))

    # ---- 3. SHEET METAL RULES (Protolabs / Xometry / GB/T 708) ----
    elif proc == "sheet_metal":
        sm0 = g["sheet_metals"][0] if g.get("sheet_metals") else {}
        t = float(opts.get("thickness_mm") or sm0.get("thickness") or g["base_depth_mm"] or 0.0)
        bend_r = float(opts.get("bend_radius_mm") or sm0.get("bend_radius") or (g["fillets"][0].get("radius", 0.0) if g["fillets"] else 0.0))
        hole_to_bend = opts.get("hole_to_bend_mm")
        flange_h = opts.get("min_flange_height_mm")
        if flange_h is None and isinstance(sm0.get("bend_points"), list) and len(sm0["bend_points"]) >= 2:
            bpts = sm0["bend_points"]
            seg_lens = [math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1])) for a, b in zip(bpts[:-1], bpts[1:])]
            if seg_lens:
                flange_h = min(seg_lens)
        has_relief = bool(opts.get("has_bend_relief", True))

        if t <= 0:
            findings.append(_make_finding(
                "DFM-SM-THICK", "FAIL", proc, "未识别有效钣金板厚",
                "钣金件必须指定恒定板厚 t（mm）。",
                standard_ref="GB/T 708 / Xometry Sheet Metal", path="thickness_mm",
                actual="0 mm", limit="0.5 ~ 12.0 mm 标准板厚",
                fix_suggestion="指定标准板厚（如 1.5 / 2.0 / 3.0 mm）。", cost_impact="high",
            ))
        else:
            if not any(abs(t - st) < 0.06 for st in STANDARD_SHEET_THICKNESSES_MM):
                nearest = min(STANDARD_SHEET_THICKNESSES_MM, key=lambda s: abs(s - t))
                findings.append(_make_finding(
                    "DFM-SM-STDTHICK", "WARN", proc, "非国标常用板厚，采购周期与板材成本上升",
                    f"板厚 {t:g} mm 不在常用冷轧/不锈钢标准厚度系列内。",
                    standard_ref="GB/T 708", path="thickness_mm",
                    actual=f"{t:g} mm", limit=f"最接近国标 {nearest:g} mm",
                    fix_suggestion=f"改为标准板厚 {nearest:g} mm。", cost_impact="medium",
                ))
            if bend_r > 0 and bend_r < t - 1e-6:
                findings.append(_make_finding(
                    "DFM-SM-BENDR", "FAIL", proc, "折弯内半径小于板厚（外侧必然拉裂）",
                    f"折弯内半径 R = {bend_r:g} mm < 板厚 t = {t:g} mm，碳钢/铝合金冷弯易产生微裂纹。",
                    standard_ref="Protolabs Sheet Metal Bend Rule", path="bend_radius_mm",
                    actual=f"R{bend_r:g} mm", limit=f"R ≥ {t:g} mm",
                    fix_suggestion=f"增大折弯内半径至 ≥ {t:g} mm（常用 R = 1.0t~1.5t）。", cost_impact="high",
                ))
            r_eff = max(bend_r, t)
            min_h2b = 2.5 * t + r_eff
            if hole_to_bend is not None and float(hole_to_bend) < min_h2b - 1e-6:
                findings.append(_make_finding(
                    "DFM-SM-HOLEBEND", "FAIL", proc, "孔/槽边缘距折弯线过近（折弯拉孔变形！）",
                    f"孔边到折弯线距离 {float(hole_to_bend):g} mm < 安全下限 2.5t + R = {min_h2b:.2f} mm，折弯时孔将拉成椭圆无法穿螺栓。",
                    standard_ref="Protolabs / Xometry Sheet Metal Rule", path="hole_to_bend_mm",
                    actual=f"{float(hole_to_bend):g} mm", limit=f"≥ {min_h2b:.2f} mm (2.5t+R)",
                    fix_suggestion=f"将孔位远离折弯线至 ≥ {min_h2b + 0.5:.1f} mm，或在折弯线处开工艺释放槽。",
                    cost_impact="high",
                ))
            min_flange = 4.0 * t + r_eff
            if flange_h is not None and float(flange_h) < min_flange - 1e-6:
                findings.append(_make_finding(
                    "DFM-SM-FLANGE", "FAIL", proc, "折弯边高不足，折弯机下模 V 槽无法架稳",
                    f"最小折弯边高 {float(flange_h):g} mm < 推荐下限 4t + R = {min_flange:.2f} mm。",
                    standard_ref="Xometry Press-Brake Guideline", path="min_flange_height_mm",
                    actual=f"{float(flange_h):g} mm", limit=f"≥ {min_flange:.2f} mm",
                    fix_suggestion=f"将折弯翻边加高至 ≥ {min_flange:.1f} mm。", cost_impact="high",
                ))
            if not has_relief:
                findings.append(_make_finding(
                    "DFM-SM-RELIEF", "WARN", proc, "折弯转角缺少止裂释放槽",
                    "翻边与主平面交界处未设置折弯释放槽，折弯时根部易撕裂或起鼓。",
                    standard_ref="Sheet Metal DFM", path="bend_relief",
                    actual="无释放槽", limit=f"宽 ≥ {t:g} mm，深 ≥ {t + r_eff:g} mm",
                    fix_suggestion=f"在折弯根部添加宽 ≥ {t:g} mm、深 ≥ {t + r_eff:g} mm 的矩形/圆弧释放槽。",
                    cost_impact="medium",
                ))

    # ---- 4. CASTING & INJECTION MOLDING RULES ----
    elif proc == "casting_molding":
        is_molding = (mat_family == "plastic") or bool(opts.get("injection_molding"))
        min_draft = 0.5 if is_molding else 1.0
        rec_draft = 1.5 if is_molding else 2.0
        draft_val = float(opts.get("draft_deg") if opts.get("draft_deg") is not None else (min(g["drafts"]) if g["drafts"] else 0.0))
        if draft_val < min_draft - 1e-6:
            findings.append(_make_finding(
                "DFM-CAST-DRAFT", "FAIL", proc, "垂直面缺少起模拔模斜度（脱模拉伤/卡模！）",
                f"当前拔模斜度 {draft_val:g}° < {'注塑' if is_molding else '铸造'}最低要求 {min_draft:g}°，顶出/起模将划伤型腔或拉裂零件。",
                standard_ref="Protolabs Molding / Casting DFM", path="draft_deg",
                actual=f"{draft_val:g}°", limit=f"≥ {min_draft:g}°（推荐 {rec_draft:g}°）",
                fix_suggestion=f"对所有平行于开模方向的直壁增加 {rec_draft:g}° 拔模斜度。", cost_impact="high",
            ))
        wall_mm = float(opts.get("wall_thickness_mm") or (g["shells"][0].get("thickness", 0.0) if g["shells"] else 0.0) or (g["base_depth_mm"] or 0.0))
        min_cast_wall = 1.2 if is_molding else (6.0 if mat_family == "cast_iron" else 2.0)
        if wall_mm > 0 and wall_mm < min_cast_wall:
            findings.append(_make_finding(
                "DFM-CAST-WALL", "FAIL", proc, "最小成型壁厚不足（充型不满/冷隔风险）",
                f"{mat_name} 壁厚 {wall_mm:g} mm < 工艺下限 {min_cast_wall:g} mm。",
                standard_ref="GB/T 6414 / Protolabs Casting-Molding DFM", path="wall_thickness_mm",
                actual=f"{wall_mm:g} mm", limit=f"≥ {min_cast_wall:g} mm",
                fix_suggestion=f"将壁厚加厚至 ≥ {min_cast_wall:g} mm 并保持全件壁厚均匀。", cost_impact="high",
            ))
        rib_t = opts.get("rib_thickness_mm")
        if rib_t is not None and wall_mm > 0:
            ratio = float(rib_t) / wall_mm
            max_rib_r = 0.65 if is_molding else 0.90
            if ratio > max_rib_r:
                findings.append(_make_finding(
                    "DFM-CAST-RIB", "WARN", proc, "加强筋厚度占比过大（背面缩痕/热节缩松！）",
                    f"筋厚 {float(rib_t):g} mm / 壁厚 {wall_mm:g} mm = {ratio:.0%} > 推荐上限 {max_rib_r:.0%}。",
                    standard_ref="Protolabs Injection / Casting Rib Rule", path="rib_thickness_mm",
                    actual=f"{ratio:.0%}", limit=f"40% ~ {max_rib_r:.0%}",
                    fix_suggestion=f"将加强筋厚减至 {wall_mm * 0.55:.1f} mm 左右以消除热节缩痕。", cost_impact="medium",
                ))
        if not g["fillets"] and not opts.get("cast_fillet_r_mm"):
            findings.append(_make_finding(
                "DFM-CAST-FILLET", "WARN", proc, "缺少铸造/模塑过渡圆角",
                "未检测到过渡圆角；尖角易导致熔体流动紊流、模角应力集中与铸件热裂。",
                standard_ref="Casting / Molding DFM", path="fillets",
                actual="无圆角", limit="R ≥ 0.5×壁厚（灰铸铁 R3~R8）",
                fix_suggestion="在特征树末尾对所有内外壁交线添加光滑过渡圆角。", cost_impact="medium",
            ))

    # ---- 5. 3D PRINTING PROTOTYPE RULES (FDM / SLA) ----
    elif proc == "fdm_3d_print":
        min_w = float(opts.get("min_wall_mm") or 1.2)
        wt = float(opts.get("wall_thickness_mm") or (g["shells"][0].get("thickness", 0.0) if g["shells"] else 0.0) or (g["base_depth_mm"] or 0.0))
        if wt > 0 and wt < min_w:
            findings.append(_make_finding(
                "DFM-3DP-WALL", "FAIL", proc, "壁厚小于 FDM 3D 打印极限（切片漏壁/一捏即碎）",
                f"壁厚 {wt:g} mm < {min_w:g} mm（0.4 mm 喷嘴至少需 3 圈外壁）。",
                standard_ref="FDM 3D Printing DFM", path="wall_thickness_mm",
                actual=f"{wt:g} mm", limit=f"≥ {min_w:g} mm",
                fix_suggestion="将壁厚增至 ≥ 1.6 mm（受力结构件 ≥ 2.4 mm）。", cost_impact="high",
            ))
        clr_mm = opts.get("assembly_clearance_mm")
        if clr_mm is not None and float(clr_mm) < 0.25:
            findings.append(_make_finding(
                "DFM-3DP-CLEARANCE", "FAIL", proc, "装配间隙过小，3D 打印件必然粘连/装不进去！",
                f"当前单边/直径配合间隙 {float(clr_mm):g} mm < 0.25 mm（机加工 0.04 mm 间隙绝不可直接用于 FDM 打印）。",
                standard_ref="FDM Functional Assembly Guideline", path="assembly_clearance_mm",
                actual=f"{float(clr_mm):g} mm", limit="≥ 0.30 mm（活动副 0.35~0.45 mm）",
                fix_suggestion="将打印版活动配合间隙放宽至 0.30~0.40 mm，紧配压入留 0.15~0.20 mm。",
                cost_impact="high",
            ))
        for h in g["holes"]:
            dia = float(h.get("diameter_mm") or h.get("diameter") or 0.0)
            if 0 < dia < 2.0:
                findings.append(_make_finding(
                    "DFM-3DP-HOLE", "WARN", proc, "微孔直径小于 FDM 直接成型稳定阈值 (<Ø2.0 mm)",
                    f"孔 {h['_id']} Ø{dia:g} mm 在 FDM 打印中易收缩堵孔。",
                    standard_ref="FDM Design Rules", path=h["_id"],
                    actual=f"Ø{dia:g} mm", limit="≥ Ø2.0 mm",
                    fix_suggestion="扩大至 ≥ Ø2.2 mm 或打印后手钻扩孔。", cost_impact="low",
                ))

    summary = _score_and_grade(findings)
    return {
        "mode": "instruction_dfm",
        "audited_at": _utc_now(),
        "process": proc,
        "process_label": PROCESS_CATALOG[proc]["label"],
        "material": mat_name,
        "material_family": mat_family,
        "density_kg_m3": dens,
        **summary,
        "findings": findings,
        "sw_solver_calls": 0,
    }


# ===========================================================================
# 2. Real 3D STEP B-rep Geometric DFM Scanner (OpenCASCADE via Gmsh, Zero-COM)
# ===========================================================================
def _eval_face_point_and_normal(gmsh_mod, surf_tag: int, u: float, v: float, sign: float) -> tuple[np.ndarray, np.ndarray]:
    pt = np.asarray(gmsh_mod.model.getValue(2, surf_tag, [u, v]), dtype=np.float64)
    nrm = np.asarray(gmsh_mod.model.getNormal(surf_tag, [u, v]), dtype=np.float64)
    nlen = float(np.linalg.norm(nrm))
    if nlen > 1e-12:
        nrm = (nrm / nlen) * sign
    return pt, nrm


def audit_step_brep_dfm(
    step_path: str | Path,
    *,
    process: str = "cnc_machining",
    material: str | None = "Q235",
    pull_axis: str = "Z",
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect a real 3D STEP B-rep solid in RAM via Gmsh OpenCASCADE for physical DFM defects.

    Measures real volume, bounding stock envelope, Buy-to-Fly ratio, internal cylindrical
    holes (diameter & L/D depth ratio), concave 90-deg internal sharp corners, minimum
    fillet radius, and zero-draft vertical walls — zero SolidWorks COM, zero scratch files.
    """
    import gmsh  # type: ignore

    proc = normalize_process_name(process)
    if proc not in PROCESS_CATALOG:
        raise ValueError(f"不支持的 DFM 工艺类型：{process!r}（可选：{', '.join(PROCESS_CATALOG)}）")
    p = Path(step_path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{p}")
    opts = dict(options or {})
    dens, mat_family, mat_name = _resolve_density_and_class(material)
    ax_map = {"X": np.array([1.0, 0.0, 0.0]), "Y": np.array([0.0, 1.0, 0.0]), "Z": np.array([0.0, 0.0, 1.0])}
    pull_vec = ax_map.get(str(pull_axis or "Z").upper(), ax_map["Z"])

    with _OCC_LOCK:
        try:
            if not gmsh.isInitialized():
                gmsh.initialize(interruptible=False)
            else:
                gmsh.clear()
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("General.Verbosity", 1)
            gmsh.model.add("dfm_brep")
            gmsh.model.occ.importShapes(str(p))
            gmsh.model.occ.synchronize()

            vols = gmsh.model.getEntities(3)
            if not vols:
                raise RuntimeError("STEP 文件中未识别到有效 3D 实体（Volume）")

            total_vol_mm3 = float(sum(gmsh.model.occ.getMass(d, t) for d, t in vols))
            # Global bounding box across all volumes
            bbs = [gmsh.model.getBoundingBox(d, t) for d, t in vols]
            xmin = min(b[0] for b in bbs)
            ymin = min(b[1] for b in bbs)
            zmin = min(b[2] for b in bbs)
            xmax = max(b[3] for b in bbs)
            ymax = max(b[4] for b in bbs)
            zmax = max(b[5] for b in bbs)
            lx, ly, lz = xmax - xmin, ymax - ymin, zmax - zmin
            bbox_vol_mm3 = max(lx * ly * lz, 1e-6)
            buy_to_fly = bbox_vol_mm3 / max(total_vol_mm3, 1e-6)
            mass_kg = (total_vol_mm3 * 1e-9) * dens

            # Determine exact outward normal orientation for every boundary surface via isInside(3, vol)
            vol_tags = [int(vt) for _, vt in vols]
            eps_probe = max(min(lx, ly, lz) * 1e-4, 1e-3)
            eps_probe = min(eps_probe, 0.05)

            def _point_inside_any_vol(pt_xyz: np.ndarray) -> bool:
                coords = pt_xyz.tolist()
                for vt in vol_tags:
                    try:
                        if int(gmsh.model.isInside(3, vt, coords)) == 1:
                            return True
                    except Exception:
                        pass
                return False

            surfs = gmsh.model.getEntities(2)
            face_info: dict[int, dict[str, Any]] = {}
            internal_holes: list[dict[str, Any]] = []
            external_cyls: list[dict[str, Any]] = []
            fillet_radii_mm: list[float] = []
            total_area_mm2 = 0.0
            zero_draft_area_mm2 = 0.0
            zero_draft_faces = 0
            side_wall_area_mm2 = 0.0
            a_side_draft_faces = 0
            b_side_draft_faces = 0
            side_draft_angles_deg: list[float] = []
            undercut_faces: list[dict[str, Any]] = []
            undercut_area_mm2 = 0.0

            for _, st in surfs:
                ftype = str(gmsh.model.getType(2, st))
                area = float(gmsh.model.occ.getMass(2, st))
                total_area_mm2 += area
                fbb = gmsh.model.getBoundingBox(2, st)
                bmin, bmax = gmsh.model.getParametrizationBounds(2, st)
                u_mid, v_mid = 0.5 * (bmin[0] + bmax[0]), 0.5 * (bmin[1] + bmax[1])
                pt_mid, n_raw = _eval_face_point_and_normal(gmsh, st, u_mid, v_mid, 1.0)
                in_plus = _point_inside_any_vol(pt_mid + eps_probe * n_raw)
                in_minus = _point_inside_any_vol(pt_mid - eps_probe * n_raw)
                if in_plus and not in_minus:
                    sign = -1.0
                elif in_minus and not in_plus:
                    sign = 1.0
                else:
                    # Fallback for ultra-thin features: try smaller step
                    in_p2 = _point_inside_any_vol(pt_mid + (eps_probe * 0.1) * n_raw)
                    in_m2 = _point_inside_any_vol(pt_mid - (eps_probe * 0.1) * n_raw)
                    sign = -1.0 if (in_p2 and not in_m2) else 1.0
                nrm_mid = n_raw * sign
                curv = abs(float(gmsh.model.getCurvature(2, st, [u_mid, v_mid])[0]))
                rad_est = (1.0 / curv) if curv > 1e-6 else None

                signed_dot = float(np.clip(np.dot(nrm_mid, pull_vec), -1.0, 1.0))
                signed_draft_deg = math.degrees(math.asin(signed_dot))
                face_info[st] = {
                    "type": ftype,
                    "area": area,
                    "bb": fbb,
                    "bmin": bmin,
                    "bmax": bmax,
                    "pt_mid": pt_mid,
                    "nrm_mid": nrm_mid,
                    "sign": sign,
                    "radius_mm": rad_est,
                    "signed_dot": signed_dot,
                    "signed_draft_deg": signed_draft_deg,
                }

                # Draft angle check on side walls (exclude faces nearly perpendicular to pull_axis)
                ndot = abs(signed_dot)
                if ndot < 0.707:  # steeper than 45° -> side wall relative to pull direction
                    side_wall_area_mm2 += area
                    draft_deg_est = abs(signed_draft_deg)
                    side_draft_angles_deg.append(draft_deg_est)
                    draft_thresh = 0.5 if mat_family == "plastic" else 1.0
                    if draft_deg_est < draft_thresh - 1e-3:
                        zero_draft_faces += 1
                        zero_draft_area_mm2 += area
                    elif signed_draft_deg > 0.0:
                        a_side_draft_faces += 1
                    else:
                        b_side_draft_faces += 1

                # Classify cylindrical surfaces: internal hole vs external shaft vs small fillet blend
                if ftype == "Cylinder" and rad_est is not None and 0.1 < rad_est < 500.0:
                    # Estimate cylinder center from bounding box & angular span from (u_max - u_min)
                    span_u = abs(float(bmax[0] - bmin[0]))
                    span_v = abs(float(bmax[1] - bmin[1]))
                    # In OCC Cylinder parameterization, u is angle (rad, 0..2pi) and v is axial height (mm)!
                    # Check whether cylinder normal points TOWARD or AWAY from cylinder center:
                    # Sample 2 points along u separated by min(0.5 rad, span_u/3) to compute center of curvature!
                    du = min(0.35, max(span_u * 0.25, 0.05))
                    p_a = np.asarray(gmsh.model.getValue(2, st, [u_mid - du, v_mid]), dtype=np.float64)
                    p_b = np.asarray(gmsh.model.getValue(2, st, [u_mid + du, v_mid]), dtype=np.float64)
                    chord_mid = 0.5 * (p_a + p_b)
                    # Vector from surface point pt_mid toward center of curvature = chord_mid - pt_mid!
                    to_center = chord_mid - pt_mid
                    # If outward solid normal aligns with to_center -> concave (internal hole or internal fillet)!
                    is_concave_cyl = float(np.dot(nrm_mid, to_center)) > 0.0
                    if span_u > 4.2:  # > 240 deg -> full circular bore or external shaft
                        entry = {
                            "face_tag": st,
                            "diameter_mm": round(2.0 * rad_est, 3),
                            "length_mm": round(span_v, 3),
                            "l_over_d": round(span_v / max(2.0 * rad_est, 1e-6), 2),
                        }
                        if is_concave_cyl:
                            internal_holes.append(entry)
                        else:
                            external_cyls.append(entry)
                    elif rad_est <= 30.0:
                        fillet_radii_mm.append(round(rad_est, 3))
                elif ftype == "Torus" and rad_est is not None and 0.1 < rad_est <= 30.0:
                    fillet_radii_mm.append(round(rad_est, 3))

            # Concave sharp 90-deg edge detection across all B-rep curves!
            curves = gmsh.model.getEntities(1)
            concave_sharp_edges: list[dict[str, Any]] = []
            for _, ct in curves:
                up, _ = gmsh.model.getAdjacencies(1, ct)
                if len(up) != 2:
                    continue
                s1, s2 = int(up[0]), int(up[1])
                if s1 not in face_info or s2 not in face_info:
                    continue
                f1, f2 = face_info[s1], face_info[s2]
                # Focus on sharp plane-plane or plane-cylinder intersections (not smooth tangent blends)
                if f1["type"] not in ("Plane", "Cylinder") or f2["type"] not in ("Plane", "Cylinder"):
                    continue
                try:
                    cmin, cmax = gmsh.model.getParametrizationBounds(1, ct)
                    t_mid = 0.5 * (cmin[0] + cmax[0])
                    p_edge = np.asarray(gmsh.model.getValue(1, ct, [t_mid]), dtype=np.float64)
                    clen = float(gmsh.model.occ.getMass(1, ct))
                    if clen < 0.8:
                        continue
                    # Evaluate normals of both adjacent faces at p_edge via closest-point parametrization
                    uv1 = gmsh.model.getParametrization(2, s1, p_edge.tolist())
                    uv2 = gmsh.model.getParametrization(2, s2, p_edge.tolist())
                    _, n1 = _eval_face_point_and_normal(gmsh, s1, uv1[0], uv1[1], f1["sign"])
                    _, n2 = _eval_face_point_and_normal(gmsh, s2, uv2[0], uv2[1], f2["sign"])
                    cos_ang = float(np.clip(np.dot(n1, n2), -1.0, 1.0))
                    # Smooth tangent transition (fillet!) has cos_ang > 0.92 -> skip
                    if cos_ang > 0.88:
                        continue
                    # Edge tangent vector
                    dt = max((cmax[0] - cmin[0]) * 1e-3, 1e-5)
                    p_e2 = np.asarray(gmsh.model.getValue(1, ct, [min(cmax[0], t_mid + dt)]), dtype=np.float64)
                    # Determine concavity using face midpoint displacement v1 = (f1.pt_mid - p_edge)
                    v1 = f1["pt_mid"] - p_edge
                    v2 = f2["pt_mid"] - p_edge
                    v1_len, v2_len = float(np.linalg.norm(v1)), float(np.linalg.norm(v2))
                    if v1_len < 1e-6 or v2_len < 1e-6:
                        continue
                    # If moving into face 1 goes IN the direction of outward normal n2 -> CONCAVE!
                    conc1 = float(np.dot(v1 / v1_len, n2))
                    conc2 = float(np.dot(v2 / v2_len, n1))
                    if conc1 > 0.12 and conc2 > 0.12:
                        dihedral_deg = round(180.0 - math.degrees(math.acos(cos_ang)), 1)
                        # Classify whether both adjacent planes are vertical side walls (unmachinable pocket corner!)
                        is_vertical_wall_corner = (
                            f1["type"] == "Plane"
                            and f2["type"] == "Plane"
                            and abs(float(np.dot(n1, pull_vec))) < 0.25
                            and abs(float(np.dot(n2, pull_vec))) < 0.25
                        )
                        concave_sharp_edges.append({
                            "curve_tag": ct,
                            "curve_type": str(gmsh.model.getType(1, ct)),
                            "length_mm": round(clen, 2),
                            "faces": [f1["type"], f2["type"]],
                            "dihedral_deg": dihedral_deg,
                            "vertical_wall_corner": is_vertical_wall_corner,
                        })
                except Exception:
                    continue

            # S13: Exact 3D B-rep die-lock undercut detection along ±pull_axis for casting/molding!
            # Classifies each face to A-side (+pull if n·pull > 0) or B-side (-pull if n·pull < 0),
            # then fires vectorized Möller-Trumbore visibility rays from its real exposed surface
            # triangles along that half's mold opening direction. Any solid hit => true die-lock undercut!
            if proc == "casting_molding":
                try:
                    diag_len = max(math.sqrt(lx * lx + ly * ly + lz * lz), 10.0)
                    gmsh.option.setNumber("Mesh.CharacteristicLengthMin", max(0.5, diag_len / 60.0))
                    gmsh.option.setNumber("Mesh.CharacteristicLengthMax", max(2.0, diag_len / 14.0))
                    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 10)
                    gmsh.model.mesh.generate(2)
                    node_tags, node_coords, _ = gmsh.model.mesh.getNodes()
                    if len(node_tags) >= 3:
                        xyz = np.asarray(node_coords, dtype=np.float64).reshape(-1, 3)
                        tag_idx = {int(t): idx for idx, t in enumerate(node_tags)}
                        tri_v0_list, tri_v1_list, tri_v2_list, tri_st_list = [], [], [], []
                        face_tris: dict[int, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
                        for _, st in surfs:
                            etypes, _, enodes = gmsh.model.mesh.getElements(2, st)
                            st_v0, st_v1, st_v2 = [], [], []
                            for et, nds in zip(etypes, enodes):
                                if et != 2:
                                    continue
                                arr = np.asarray([tag_idx[int(n)] for n in nds], dtype=np.int64).reshape(-1, 3)
                                st_v0.append(xyz[arr[:, 0]])
                                st_v1.append(xyz[arr[:, 1]])
                                st_v2.append(xyz[arr[:, 2]])
                            if st_v0:
                                v0s = np.vstack(st_v0)
                                v1s = np.vstack(st_v1)
                                v2s = np.vstack(st_v2)
                                face_tris[st] = (v0s, v1s, v2s)
                                tri_v0_list.append(v0s)
                                tri_v1_list.append(v1s)
                                tri_v2_list.append(v2s)
                                tri_st_list.append(np.full(len(v0s), st, dtype=np.int64))
                        if tri_v0_list:
                            all_v0 = np.vstack(tri_v0_list)
                            all_v1 = np.vstack(tri_v1_list)
                            all_v2 = np.vstack(tri_v2_list)
                            all_st = np.concatenate(tri_st_list)
                            edge1 = all_v1 - all_v0
                            edge2 = all_v2 - all_v0
                            draft_thresh = 0.5 if mat_family == "plastic" else 1.0
                            sin_thresh = math.sin(math.radians(draft_thresh))

                            def _ray_hits_other_face(orig: np.ndarray, ray_dir: np.ndarray, skip_st: int) -> bool:
                                h = np.cross(np.broadcast_to(ray_dir, edge2.shape), edge2)
                                a = np.einsum("ij,ij->i", edge1, h)
                                valid = (np.abs(a) > 1e-9) & (all_st != skip_st)
                                if not np.any(valid):
                                    return False
                                f_inv = np.zeros_like(a)
                                f_inv[valid] = 1.0 / a[valid]
                                s = orig[None, :] - all_v0
                                u = f_inv * np.einsum("ij,ij->i", s, h)
                                valid &= (u >= -1e-6) & (u <= 1.0 + 1e-6)
                                if not np.any(valid):
                                    return False
                                q = np.cross(s[valid], edge1[valid])
                                v = f_inv[valid] * np.einsum("ij,ij->i", np.broadcast_to(ray_dir, q.shape), q)
                                sub_ok = (v >= -1e-6) & (u[valid] + v <= 1.0 + 1e-6)
                                if not np.any(sub_ok):
                                    return False
                                t_hit = f_inv[valid][sub_ok] * np.einsum("ij,ij->i", edge2[valid][sub_ok], q[sub_ok])
                                return bool(np.any(t_hit > 0.15))

                            for st, fi in face_info.items():
                                if fi["area"] < 0.5 or st not in face_tris:
                                    continue
                                sdot = fi["signed_dot"]
                                # Only test faces assigned to A-side (+pull) or B-side (-pull);
                                # vertical zero-draft walls are already caught by DFM-BREP-ZERODRAFT!
                                if abs(sdot) < sin_thresh * 0.85:
                                    continue
                                ray_dir = pull_vec if sdot > 0.0 else -pull_vec
                                v0s, v1s, v2s = face_tris[st]
                                # Pick up to 3 well-spaced triangles (largest areas) on this face
                                areas_t = 0.5 * np.linalg.norm(np.cross(v1s - v0s, v2s - v0s), axis=1)
                                order = np.argsort(areas_t)[::-1]
                                sample_idxs = order[: min(3, len(order))]
                                blocked_cnt = 0
                                tested_cnt = 0
                                for ti in sample_idxs:
                                    if areas_t[ti] < 1e-4:
                                        continue
                                    cent = (v0s[ti] + v1s[ti] + v2s[ti]) / 3.0
                                    # Evaluate true outward face normal at centroid
                                    try:
                                        uv_c = gmsh.model.getParametrization(2, st, cent.tolist())
                                        _, n_c = _eval_face_point_and_normal(gmsh, st, uv_c[0], uv_c[1], fi["sign"])
                                    except Exception:
                                        n_c = fi["nrm_mid"]
                                    # Check signed dot locally on curved faces (e.g., torus/cylinder/cone)
                                    local_dot = float(np.dot(n_c, pull_vec))
                                    if abs(local_dot) < sin_thresh * 0.5:
                                        continue
                                    local_dir = pull_vec if local_dot > 0.0 else -pull_vec
                                    orig = cent + 0.06 * n_c
                                    tested_cnt += 1
                                    if _ray_hits_other_face(orig, local_dir, st):
                                        blocked_cnt += 1
                                if tested_cnt > 0 and blocked_cnt >= max(1, (tested_cnt + 1) // 2):
                                    undercut_faces.append({
                                        "face_tag": st,
                                        "type": fi["type"],
                                        "area_mm2": round(fi["area"], 2),
                                        "signed_draft_deg": round(fi["signed_draft_deg"], 2),
                                        "mold_half": "A_side(+pull)" if sdot > 0.0 else "B_side(-pull)",
                                    })
                                    undercut_area_mm2 += fi["area"]
                except Exception:
                    pass
        finally:
            try:
                gmsh.clear()
            except Exception:
                pass

    # Build engineering findings from exact B-rep measurements
    findings: list[dict[str, Any]] = []
    min_fillet_r = min(fillet_radii_mm) if fillet_radii_mm else None
    max_hole_ld = max((h["l_over_d"] for h in internal_holes), default=0.0)
    min_hole_d = min((h["diameter_mm"] for h in internal_holes), default=None)
    zero_draft_pct = (zero_draft_area_mm2 / side_wall_area_mm2 * 100.0) if side_wall_area_mm2 > 1e-6 else 0.0
    sharp_wall_corners = [e for e in concave_sharp_edges if e.get("vertical_wall_corner") and e["dihedral_deg"] <= 115.0]
    sharp_plane_plane = [e for e in concave_sharp_edges if e["faces"] == ["Plane", "Plane"] and e["dihedral_deg"] <= 115.0]

    if proc == "cnc_machining":
        if sharp_wall_corners:
            tot_len = round(sum(e["length_mm"] for e in sharp_wall_corners), 1)
            findings.append(_make_finding(
                "DFM-BREP-SHARP-CORNER", "FAIL", proc,
                f"B-rep 实测检出 {len(sharp_wall_corners)} 条竖直内腔 90° 尖角棱（标准立铣刀无法清角）",
                f"实体侧壁存在 {len(sharp_wall_corners)} 条无圆角过渡的内凹侧壁交角（总长 {tot_len} mm，最小内角 {min(e['dihedral_deg'] for e in sharp_wall_corners):.0f}°），常规立铣刀无法加工。",
                standard_ref="OpenCASCADE B-rep / Xometry CNC DFM", path="brep.concave_wall_corners",
                actual=f"{len(sharp_wall_corners)} 条尖角侧壁内棱", limit="0 条（须加 R≥2~3 mm 立铣刀圆角）",
                fix_suggestion="对内腔竖直交角添加标准立铣刀圆角（R ≥ 腔深/3），避免高价 EDM 电火花清角。",
                cost_impact="high",
            ))
        elif sharp_plane_plane:
            findings.append(_make_finding(
                "DFM-BREP-FLOOR-CORNER", "INFO", proc,
                f"B-rep 实测检出 {len(sharp_plane_plane)} 条底面-侧壁内凹直角棱",
                "平底立铣刀可直接加工底面-侧壁 90° 直角；若为重载受力件，建议加 R1~R2 过渡圆角以降低应力集中与刀具磨损。",
                standard_ref="Xometry CNC Milling Guide", path="brep.concave_floor_edges",
                actual=f"{len(sharp_plane_plane)} 条底壁交线", limit="平底刀可加工（建议小圆角）",
                fix_suggestion="如结构允许，底角加 R1~R2 圆角可延长刀具寿命并提升疲劳强度。",
                cost_impact="low",
            ))
        for h in internal_holes:
            if h["l_over_d"] > 10.0:
                findings.append(_make_finding(
                    "DFM-BREP-DEEPHOLE", "FAIL", proc, "B-rep 实测深孔超极限 (>10D)",
                    f"圆柱内孔 Ø{h['diameter_mm']:g} × 长 {h['length_mm']:g} mm（深径比 {h['l_over_d']:.1f}D），超常规麻花钻极限。",
                    standard_ref="Protolabs CNC Drilling Limit", path=f"brep.face_{h['face_tag']}",
                    actual=f"{h['l_over_d']:.1f}D", limit="≤ 6D（极限 ≤ 10D）",
                    fix_suggestion="缩短孔深、双头对钻或改为特种枪钻工艺。", cost_impact="high",
                ))
            elif h["l_over_d"] > 5.0:
                findings.append(_make_finding(
                    "DFM-BREP-DEEPHOLE", "WARN", proc, "B-rep 实测偏深孔 (>5D)",
                    f"圆柱内孔 Ø{h['diameter_mm']:g} × 长 {h['length_mm']:g} mm（深径比 {h['l_over_d']:.1f}D），排屑冷却需分层啄钻。",
                    standard_ref="Xometry CNC Drilling Guide", path=f"brep.face_{h['face_tag']}",
                    actual=f"{h['l_over_d']:.1f}D", limit="≤ 5.0D",
                    fix_suggestion="尽量缩短孔深或适当放大孔径。", cost_impact="medium",
                ))
        if buy_to_fly > 5.0:
            findings.append(_make_finding(
                "DFM-BREP-BTF", "WARN", proc, f"毛坯去除率偏高（Buy-to-Fly = {buy_to_fly:.1f}:1）",
                f"外接包络毛坯体积与零件净体积比达 {buy_to_fly:.1f}:1（材料利用率 {100.0/buy_to_fly:.1f}%），整块掏空机加工耗时耗料显著。",
                standard_ref="CNC Cost & Material Utilization DFM", path="brep.stock",
                actual=f"{buy_to_fly:.1f}:1", limit="推荐 ≤ 4.0:1",
                fix_suggestion="考虑改用铸造/锻造近净毛坯、焊接分体拼装或钣金折弯以降低 50%+ 材料与机时成本。",
                cost_impact="high",
            ))

    elif proc == "casting_molding":
        if undercut_faces:
            uc_pct = (undercut_area_mm2 / max(total_area_mm2, 1e-6)) * 100.0
            findings.append(_make_finding(
                "DFM-BREP-UNDERCUT", "FAIL", proc,
                f"B-rep 实测检出 {len(undercut_faces)} 处开模倒扣 / 死锁面（面积 {undercut_area_mm2:.1f} mm²）",
                f"沿 ±{pull_axis} 开模方向做 3D 射线遮挡检测，发现 {len(undercut_faces)} 个面（占比 {uc_pct:.1f}%）在脱模路径上被实体遮挡（反向拔模或侧向悬挑），常规两板模无法直脱。",
                standard_ref="OpenCASCADE B-rep Parting & Die-Lock Ray Audit", path="brep.undercut",
                actual=f"{len(undercut_faces)} 处倒扣（{undercut_area_mm2:.1f} mm²）", limit="0 处（无倒扣直脱，或增设侧抽芯滑块/斜顶）",
                fix_suggestion=f"修正反向拔模斜度方向（确保 A 侧沿 +{pull_axis}、B 侧沿 -{pull_axis} 畅通无遮挡），或为侧向特征增设滑块/斜顶并调整分型面。",
                cost_impact="high",
            ))
        if zero_draft_faces > 0 and zero_draft_pct > 5.0:
            findings.append(_make_finding(
                "DFM-BREP-ZERODRAFT", "FAIL", proc,
                f"B-rep 实测 {zero_draft_faces} 个侧壁面零拔模（占侧壁面积 {zero_draft_pct:.1f}%）",
                f"沿开模方向 {pull_axis} 检测到 {zero_draft_faces} 个近垂直无拔模面（倾角 < {'0.5°' if mat_family == 'plastic' else '1.0°'}），模具无法顺利脱模。",
                standard_ref="OpenCASCADE B-rep Draft Analysis", path="brep.draft",
                actual=f"{zero_draft_pct:.1f}% 零拔模面积", limit="0%（全侧壁拔模 ≥ 1~2°）",
                fix_suggestion=f"沿 {pull_axis} 开模方向对所有垂直侧壁施加 {'1.0~2.0°' if mat_family == 'plastic' else '1.5~3.0°'} 拔模斜度。",
                cost_impact="high",
            ))
        if concave_sharp_edges:
            findings.append(_make_finding(
                "DFM-BREP-CASTFILLET", "WARN", proc,
                f"B-rep 实测 {len(concave_sharp_edges)} 处无圆角内凹棱（铸造/注塑热节风险）",
                "内凹转角未倒圆角易造成铸件缩松裂纹或注塑充模滞流。",
                standard_ref="Casting / Molding Fillet Rule", path="brep.fillets",
                actual=f"{len(concave_sharp_edges)} 处尖角", limit="全内角倒圆角",
                fix_suggestion="对内腔壁交线施加光滑过渡圆角。", cost_impact="medium",
            ))

    elif proc == "shaft_bearing":
        bearing_code = str(opts.get("bearing_code") or "").strip().upper()
        brg = SKF_BEARING_MOUNTING_TABLE.get(bearing_code)
        sharp_cyl_plane = [e for e in concave_sharp_edges if set(e["faces"]) == {"Plane", "Cylinder"}]
        if sharp_cyl_plane:
            findings.append(_make_finding(
                "DFM-BREP-SHAFT-SHARP", "FAIL", proc,
                f"B-rep 实测阶梯轴存在 {len(sharp_cyl_plane)} 处无过渡圆角/倒角的 90° 尖角轴肩",
                "阶梯轴圆柱面与轴肩端面直接 90° 相交，疲劳应力集中严重且易与轴承内圈干涉。",
                standard_ref="SKF Bearing Mounting / GB/T 6403.4", path="brep.shaft_steps",
                actual=f"{len(sharp_cyl_plane)} 处直角轴肩", limit="0 处直角轴肩（须加圆角或越程槽）",
                fix_suggestion="在各阶梯轴肩根部添加 GB/T 6403.4 过渡圆角（且 ra ≤ rs_min）或标准磨削越程槽。",
                cost_impact="high",
            ))
        if brg and min_fillet_r is not None and min_fillet_r > brg["ra_max_mm"] + 0.05:
            findings.append(_make_finding(
                "DFM-BREP-SKF-FILLET", "FAIL", proc,
                f"B-rep 实测轴肩圆角 R{min_fillet_r:g} 超出轴承 {bearing_code} 许用上限 ra_max={brg['ra_max_mm']:g}",
                f"轴承 {bearing_code} 倒角最小值 rs_min = {brg['rs_min_mm']:g} mm，轴肩圆角过大将顶歪轴承内圈。",
                standard_ref="SKF Bearing Mounting Guidelines", path="brep.fillets",
                actual=f"R{min_fillet_r:g} mm", limit=f"≤ R{brg['ra_max_mm']:g} mm",
                fix_suggestion=f"将轴承位轴肩圆角收小至 ≤ R{brg['ra_max_mm']:g} mm。", cost_impact="high",
            ))

    elif proc == "fdm_3d_print":
        if min_hole_d is not None and min_hole_d < 2.0:
            findings.append(_make_finding(
                "DFM-BREP-3DP-HOLE", "WARN", proc, f"B-rep 实测最小孔径 Ø{min_hole_d:g} mm 小于 FDM 推荐下限",
                "小于 Ø2.0 mm 的孔在 FDM 3D 打印中易因挤出膨胀堵孔。",
                standard_ref="FDM 3D Printing DFM", path="brep.holes",
                actual=f"Ø{min_hole_d:g} mm", limit="≥ Ø2.0 mm",
                fix_suggestion="扩孔至 ≥ Ø2.2 mm 或改为打印后钻孔。", cost_impact="low",
            ))
        if max(lx, ly, lz) > 250.0:
            findings.append(_make_finding(
                "DFM-BREP-3DP-ENVELOPE", "WARN", proc, f"实体最大尺寸 {max(lx, ly, lz):.1f} mm 超出常见桌面打印机幅面 (250 mm)",
                "当前零件尺寸大于主流 250×250×250 mm 桌面打印平台，需拆分拼接或送工业级大尺寸设备打印。",
                standard_ref="Desktop 3D Printer Envelope", path="brep.bbox",
                actual=f"{lx:.1f} × {ly:.1f} × {lz:.1f} mm", limit="≤ 250 mm（桌面级）",
                fix_suggestion="按比例缩放（如 1:2 教学样机）或增加燕尾榫分体拼装接口。", cost_impact="medium",
            ))

    elif proc == "sheet_metal":
        min_dim = min(lx, ly, lz)
        if min_dim > 12.0:
            findings.append(_make_finding(
                "DFM-BREP-SM-SOLID", "WARN", proc, f"实体最小外形厚度 {min_dim:.1f} mm，非薄板直坯（如为折弯件请核验展开板厚恒定）",
                "请确认该实体由等厚板料折弯而成，并导出 1:1 钣金展开 DXF 供激光切割。",
                standard_ref="Sheet Metal Fabrication DFM", path="brep.bbox",
                actual=f"{lx:.1f} × {ly:.1f} × {lz:.1f} mm", limit="等厚板料 (0.5~12 mm)",
                fix_suggestion="在 SolidWorks 钣金模块中执行“展平”验证并导出 DXF。", cost_impact="medium",
            ))

    summary = _score_and_grade(findings)
    return {
        "mode": "step_brep_dfm",
        "audited_at": _utc_now(),
        "step_file": str(p),
        "process": proc,
        "process_label": PROCESS_CATALOG[proc]["label"],
        "pull_axis": str(pull_axis or "Z").upper(),
        "material": mat_name,
        "material_family": mat_family,
        "density_kg_m3": dens,
        "geometry_metrics": {
            "volumes": len(vols),
            "faces": len(surfs),
            "edges": len(curves),
            "bbox_mm": [round(lx, 2), round(ly, 2), round(lz, 2)],
            "volume_mm3": round(total_vol_mm3, 2),
            "estimated_mass_kg": round(mass_kg, 4),
            "stock_bbox_volume_mm3": round(bbox_vol_mm3, 2),
            "buy_to_fly_ratio": round(buy_to_fly, 2),
            "material_utilization_pct": round(100.0 / buy_to_fly, 1),
            "internal_hole_count": len(internal_holes),
            "internal_holes": internal_holes[:16],
            "external_cylinder_count": len(external_cyls),
            "min_hole_diameter_mm": min_hole_d,
            "max_hole_l_over_d": max_hole_ld,
            "min_detected_fillet_r_mm": min_fillet_r,
            "concave_sharp_edge_count": len(concave_sharp_edges),
            "concave_sharp_plane_corners": len(sharp_plane_plane),
            "zero_draft_face_count": zero_draft_faces,
            "zero_draft_wall_pct": round(zero_draft_pct, 1),
            "a_side_draft_face_count": a_side_draft_faces,
            "b_side_draft_face_count": b_side_draft_faces,
            "min_side_draft_deg": round(min(side_draft_angles_deg), 2) if side_draft_angles_deg else None,
            "undercut_face_count": len(undercut_faces),
            "undercut_area_mm2": round(undercut_area_mm2, 2),
            "undercut_faces": undercut_faces[:12],
        },
        **summary,
        "findings": findings,
        "sw_solver_calls": 0,
        "scratch_files_created": 0,
    }


def format_dfm_markdown(report: dict[str, Any]) -> str:
    """Format an instruction or STEP B-rep DFM audit report into crisp Chinese Markdown."""
    lines = [
        f"### 工业级 DFM 可制造性体检报告（{report['process_label']}）",
        f"- **综合可制造性评分**：**`{report['score']} / 100`** · 等级：`{report['grade_label']}`",
        f"- **统计**：`FAIL = {report['fail_count']}` · `WARN = {report['warn_count']}` · `INFO = {report['info_count']}` · 材料：`{report['material']}`",
    ]
    gm = report.get("geometry_metrics")
    if gm:
        bx, by, bz = gm["bbox_mm"]
        lines.append(
            f"- **3D B-rep 实测**：外包络 `{bx} × {by} × {bz} mm`，净体积 `{gm['volume_mm3']:,.1f} mm³`，"
            f"估算净重 **`{gm['estimated_mass_kg']:.3f} kg`**，毛坯利用率 `{gm['material_utilization_pct']}%`（Buy-to-Fly `{gm['buy_to_fly_ratio']}:1`），"
            f"内孔 `{gm['internal_hole_count']}` 个，锐利内凹棱 `{gm['concave_sharp_edge_count']}` 条，零拔模侧壁 `{gm['zero_draft_wall_pct']}%`。"
        )
    if report["findings"]:
        lines.append("")
        lines.append("| 级别 | 规则码 | 问题描述 | 实测 / 要求 | 整改建议 |")
        lines.append("| :---: | :--- | :--- | :--- | :--- |")
        for f in report["findings"]:
            lines.append(
                f"| **{f['severity']}** | `{f['code']}` | {f['title']}：{f['message']} | {f['actual']} / {f['limit']} | {f['fix_suggestion']} |"
            )
    else:
        lines.append("")
        lines.append("> 未检出工艺缺陷或成本风险项，满足当前工艺 DFM 基线。")
    return "\n".join(lines)
