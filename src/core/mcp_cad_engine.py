# -*- coding: utf-8 -*-
"""Pure Open-Source CAD + CAE MCP v2 Engine (v2.0.0).

Exposes AIMR's full zero-SolidWorks-COM (`sw_solver_calls = 0`) engineering kernel
over Model Context Protocol (MCP 2024-11-05):
  - Schema v2 auto-fix, strict validation & GB compliance audit
  - Parametric 3D OpenCASCADE B-rep build (.STEP/.STL/.mesh.json + sheet-metal DXF)
  - Independent B-rep geometry metrology & acceptance verification
  - Multi-part 3D assembly, mate solving, Boolean interference & motion sweep
  - Deterministic 0-LLM native vector DXF / PDF drawing reader (aimr.vector_drawing_ir.v1)
  - GB/T 14689 A3 2D production PDF + 8-layer AutoCAD DXF drawing generator
  - B-rep & instruction DFM manufacturability auditor
  - External STEP importer & B-rep inspector
  - GB/ISO COTS standard hardware generator (optional 3D STEP build)
  - Factory release ZIP packager with SHA-256 manifest verification
  - Pure open-source 3D quadratic C3D10 static + modal FEA solver (Gmsh + SciPy)
  - 100% backward-compatible Wave-3 legacy tools (`check_instruction`, `build_part`, `edit_model`, `ask_gb`)
  - Structured MCP Resources (`aimr://...`) and Engineering Workflow Prompts
"""

from __future__ import annotations

import base64
import copy
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

try:
    from core import (
        app_paths,
        assembly_fea_engine,
        cnc_cost_planner,
        cots_standard_parts,
        drivetrain_and_fatigue_calc,
        engineering_materials,
        factory_release_pack,
        instruction_autofix,
        mass_properties_urdf,
        occ_acceptance,
        occ_assembly,
        occ_audit_reconstruct,
        occ_builder,
        occ_direct_edit,
        occ_html_viewer,
        occ_kinematics_gcs,
        occ_mechanism_sim,
        occ_section_slice,
        occ_step_diff,
        occ_step_preview,
        occ_topology_opt,
        parametric_equations,
        schema,
        step_feature_recognizer,
        step_importer,
        step_pmi_gdt,
        tolerance_and_joint_calc,
        vector_drawing_parser,
        wall_thickness_analyzer,
        workbench_fea_engine,
    )
    from drawing import gdt_engine, production_drawing
    from validation import dfm_audit
    from validation.engine import validate_compliance
except ImportError:
    from src.core import (
        app_paths,
        assembly_fea_engine,
        cnc_cost_planner,
        cots_standard_parts,
        drivetrain_and_fatigue_calc,
        engineering_materials,
        factory_release_pack,
        instruction_autofix,
        mass_properties_urdf,
        occ_acceptance,
        occ_assembly,
        occ_audit_reconstruct,
        occ_builder,
        occ_direct_edit,
        occ_html_viewer,
        occ_kinematics_gcs,
        occ_mechanism_sim,
        occ_section_slice,
        occ_step_diff,
        occ_step_preview,
        occ_topology_opt,
        parametric_equations,
        schema,
        step_feature_recognizer,
        step_importer,
        step_pmi_gdt,
        tolerance_and_joint_calc,
        vector_drawing_parser,
        wall_thickness_analyzer,
        workbench_fea_engine,
    )
    from src.drawing import gdt_engine, production_drawing
    from src.validation import dfm_audit
    from src.validation.engine import validate_compliance


PROJECT_ROOT = Path(__file__).resolve().parents[2]
MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_SERVER_NAME = "ai-modeling-robot"
MCP_SERVER_VERSION = "2.0.0"

_FORBIDDEN_FILENAMES = {".env", "settings.bin"}
_FORBIDDEN_SUFFIXES = {".key", ".pem", ".pfx", ".p12", ".bin"}
_PROTECTED_REPO_TOP_DIRS = {
    "deliverables", "src", "tools", "web", "tests", "docs", "config", "installer", "assets", ".git",
}
_MAX_B64_BYTES = 50 * 1024 * 1024  # 50 MB hard cap
_MAX_FEA_DOFS_HARD_CAP = 60000
_VALID_FEA_FACES = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")

_MATERIAL_ALIASES: dict[str, str] = {
    "q235": "Q235B",
    "q235a": "Q235B",
    "q235b": "Q235B",
    "q235钢": "Q235B",
    "碳钢": "Q235B",
    "45": "45_QT",
    "45#": "45_QT",
    "45钢": "45_QT",
    "45号钢": "45_QT",
    "45_qt": "45_QT",
    "45调质": "45_QT",
    "s45c": "45_QT",
    "40cr": "40Cr_QT",
    "40cr_qt": "40Cr_QT",
    "40cr调质": "40Cr_QT",
    "304": "304",
    "sus304": "304",
    "304不锈钢": "304",
    "06cr19ni10": "304",
    "6061": "6061_T6",
    "6061-t6": "6061_T6",
    "6061_t6": "6061_T6",
    "al6061": "6061_T6",
    "铝合金": "6061_T6",
    "ht250": "HT250",
    "灰铸铁": "HT250",
}


# ---------------------------------------------------------------------------
# Response & Sandboxing Helpers
# ---------------------------------------------------------------------------

def make_text_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {"content": [{"type": "text", "text": str(text)}]}
    if is_error:
        out["isError"] = True
    return out


def make_json_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return make_text_result(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        is_error=is_error,
    )


def _check_not_sensitive_path(path: Path) -> None:
    name = path.name.casefold()
    if name in _FORBIDDEN_FILENAMES or (name.startswith(".env.") and name != ".env.example"):
        raise PermissionError(f"安全策略禁止访问敏感文件：{path.name}")
    if path.suffix.casefold() in _FORBIDDEN_SUFFIXES:
        raise PermissionError(f"安全策略禁止访问密钥/二进制凭据文件：{path.name}")


def resolve_safe_read_path(
    raw_path: str | Path,
    *,
    project_root: Path | None = None,
    allow_examples: bool = True,
    must_exist: bool = True,
) -> Path:
    """Resolve an input artifact path strictly inside allowed sandbox roots (`output/`, `deliverables/`, optional `examples/`)."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    raw_str = str(raw_path or "").strip()
    if not raw_str:
        raise ValueError("文件路径不能为空")
    p_raw = Path(raw_str)
    _check_not_sensitive_path(p_raw)

    try:
        resolved = factory_release_pack.resolve_safe_artifact(
            raw_str, project_root=root, must_exist=must_exist
        )
        _check_not_sensitive_path(resolved)
        return resolved
    except Exception as primary_exc:
        if allow_examples:
            ex_root = (root / "examples").resolve()
            if ex_root.is_dir():
                cands = [p_raw] if p_raw.is_absolute() else [root / p_raw, ex_root / p_raw]
                for cand in cands:
                    try:
                        res = cand.resolve()
                    except OSError:
                        continue
                    if res.is_relative_to(ex_root):
                        _check_not_sensitive_path(res)
                        if must_exist and not res.exists():
                            raise FileNotFoundError(f"示例文件不存在：{raw_str}") from primary_exc
                        return res
        raise PermissionError(
            f"路径越界或文件不可访问（仅允许 output/、deliverables/ 或 examples/ 内的受控文件）：{raw_str}"
        ) from primary_exc


def resolve_safe_out_dir(
    raw_out_dir: str | Path | None,
    *,
    project_root: Path | None = None,
    default_subdir: str = "mcp_runs",
) -> Path:
    """Resolve an output directory strictly inside writable `output/` or authorized `AIMR_USER_WORKSPACE`."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    out_root = app_paths.get_output_root(root, create=True).resolve()
    repo_out_root = (root / "output").resolve()
    user_ws = app_paths.get_user_workspace(root)
    allowed_list: list[Path] = [out_root]
    if repo_out_root not in allowed_list:
        allowed_list.append(repo_out_root)
    if user_ws is not None and user_ws not in allowed_list:
        allowed_list.append(user_ws)
    allowed_write_roots = tuple(allowed_list)

    if raw_out_dir is None or not str(raw_out_dir).strip():
        base_default = user_ws if user_ws is not None else out_root
        target = (base_default / default_subdir).resolve()
        target.mkdir(parents=True, exist_ok=True)
        return target

    p_raw = Path(str(raw_out_dir).strip())
    if ".." in p_raw.parts:
        raise PermissionError(f"输出目录禁止包含路径穿越段 '..'：{raw_out_dir}")
    if p_raw.is_absolute():
        cand = p_raw.resolve()
    else:
        parts = p_raw.parts
        if parts and parts[0].casefold() in _PROTECTED_REPO_TOP_DIRS:
            raise PermissionError(f"输出目录禁止指向受保护项目目录：{raw_out_dir}")
        if parts and parts[0].casefold() == "output":
            cand = (root / p_raw).resolve()
        elif user_ws is not None:
            cand = (user_ws / p_raw).resolve()
        else:
            cand = (out_root / p_raw).resolve()

    if not any(cand == wr or cand.is_relative_to(wr) for wr in allowed_write_roots):
        raise PermissionError(f"输出目录越界（仅允许写入 output/ 或授权工程工作区目录）：{raw_out_dir}")
    cand.mkdir(parents=True, exist_ok=True)
    return cand


_MATERIAL_CTE_PER_C: dict[str, float] = {
    "Q235B": 1.20e-5,
    "45_QT": 1.15e-5,
    "40Cr_QT": 1.18e-5,
    "304": 1.73e-5,
    "6061_T6": 2.36e-5,
    "HT250": 1.05e-5,
}


def _resolve_fea_material(
    material: str | None,
    *,
    e_mpa: float | None = None,
    nu: float | None = None,
    yield_mpa: float | None = None,
    density_kg_m3: float | None = None,
    cte_per_c: float | None = None,
) -> dict[str, Any]:
    raw = str(material or "45_QT").strip()
    key_norm = raw.casefold().replace(" ", "")
    mat_id = _MATERIAL_ALIASES.get(key_norm)
    if mat_id is None:
        for existing in engineering_materials.MATERIALS:
            if existing.casefold() == key_norm:
                mat_id = existing
                break

    if mat_id is not None:
        base = engineering_materials.get_material(mat_id)
        e_val = float(e_mpa) if e_mpa is not None else float(base["E_gpa"]) * 1000.0
        nu_val = float(nu) if nu is not None else float(base["nu"])
        y_val = float(yield_mpa) if yield_mpa is not None else float(base["yield_mpa"])
        rho_val = float(density_kg_m3) if density_kg_m3 is not None else float(base["density_kg_m3"])
        cte_val = float(cte_per_c) if cte_per_c is not None else float(_MATERIAL_CTE_PER_C.get(base["id"], 1.2e-5))
        return {
            "material_id": base["id"],
            "name": base["name"],
            "standard": base.get("standard", ""),
            "E_mpa": e_val,
            "nu": nu_val,
            "yield_mpa": y_val,
            "density_kg_m3": rho_val,
            "cte_per_c": cte_val,
            "source": "aimr_handbook_override" if any(v is not None for v in (e_mpa, nu, yield_mpa, density_kg_m3, cte_per_c)) else "aimr_handbook",
        }

    if e_mpa is not None and nu is not None:
        return {
            "material_id": raw or "CUSTOM",
            "name": raw or "Custom Material",
            "standard": "user_custom",
            "E_mpa": float(e_mpa),
            "nu": float(nu),
            "yield_mpa": float(yield_mpa) if yield_mpa is not None else 235.0,
            "density_kg_m3": float(density_kg_m3) if density_kg_m3 is not None else 7850.0,
            "cte_per_c": float(cte_per_c) if cte_per_c is not None else 1.2e-5,
            "source": "user_custom",
        }

    supported = ", ".join(engineering_materials.MATERIALS.keys())
    raise ValueError(
        f"未知材料牌号：{raw!r}（内置支持：{supported}，以及常见别名如 45钢 / Q235 / 6061-T6 / SUS304 / 40Cr / HT250；"
        "或直接提供 e_mpa + nu 自定义材料参数）"
    )


def _summarize_mesh_report(report: dict[str, Any]) -> dict[str, Any]:
    """Strip bulky raw triangle/vertex buffers while keeping full engineering metrics & file paths."""
    compact: dict[str, Any] = {}
    skip_keys = {"mesh", "mesh_data", "vertices", "indices", "normals", "triangles", "_node_vm", "_u_xyz"}
    for k, v in report.items():
        if k in skip_keys:
            continue
        if isinstance(v, dict) and ("vertices" in v and "indices" in v):
            compact[k] = {
                "vertex_count": len(v.get("vertices") or []) // 3,
                "triangle_count": len(v.get("indices") or []) // 3,
            }
            continue
        compact[k] = v
    return compact


# ---------------------------------------------------------------------------
# Tool Definitions (11 Pure-OSS CAD/CAE Tools + 4 Legacy Wave-3 Tools)
# ---------------------------------------------------------------------------

def get_tool_definitions() -> list[dict[str, Any]]:
    return [
        # --- Pure Open-Source Zero-COM CAD & CAE Tools (v2.0) ---
        {
            "name": "occ_validate_and_autofix",
            "description": (
                "离线自动修复并校验 AIMR Schema v2 参数化建模指令：执行语义自动纠错、严格 Schema v2 校验与国标合规检查"
                "（GB/T 5277 通孔、6403.4 圆角系列、1800.2 公差、封闭尺寸链）。纯开源零 COM，不启动 SolidWorks。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["instruction"],
                "properties": {
                    "instruction": {"type": "object", "description": "AIMR Schema v2（或 v1）建模指令 JSON 对象"},
                    "strict": {"type": "boolean", "description": "是否启用严格 Schema 校验（默认 true）"},
                },
            },
        },
        {
            "name": "occ_build_part",
            "description": (
                "使用纯开源 OpenCASCADE (Gmsh OCC) 内核直接从 Schema v2 指令构建 3D 实体，产出 .STEP / .STL / .mesh.json"
                "（钣金件同步导出 1:1 展开 .DXF），可选同步执行独立 B-rep 几何验收并返回可修复反馈。零 SolidWorks COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["instruction"],
                "properties": {
                    "instruction": {"type": "object", "description": "AIMR Schema v2 建模指令 JSON 对象（支持全局 params 方程）"},
                    "param_overrides": {"type": "object", "description": "可选：覆盖 instruction.params 中的关键变量值触发参数联动再生"},
                    "autofix": {"type": "boolean", "description": "建模前是否先自动修复指令（默认 true）"},
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                    "requirements_text": {"type": "string", "description": "可选：原始工程需求文本，用于自动独立几何验收"},
                    "requirements": {"type": "object", "description": "可选：结构化几何验收要求字典"},
                    "min_wall_mm": {"type": "number", "description": "可选：最小壁厚检查阈值（mm，默认 0 关闭）"},
                    "min_floor_mm": {"type": "number", "description": "可选：盲孔/盲槽最小底厚检查阈值（mm，默认 0 关闭）"},
                },
            },
        },
        {
            "name": "occ_measure_and_accept_step",
            "description": (
                "对已有 .STEP 实体执行独立 B-rep 几何量测（包围盒、体积、实体数、柱面孔组、孔心坐标、深度、方向），"
                "若提供 requirements_text / requirements / instruction 则同时执行独立验收并给出结构化修模建议。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的 .STEP/.STP 文件路径"},
                    "requirements_text": {"type": "string", "description": "可选：自然语言工程要求（尺寸/孔径/孔位/深度）"},
                    "requirements": {"type": "object", "description": "可选：结构化几何验收要求"},
                    "instruction": {"type": "object", "description": "可选：对照用 Schema v2 指令"},
                    "min_wall_mm": {"type": "number", "description": "最小壁厚检查阈值（mm）"},
                    "min_floor_mm": {"type": "number", "description": "最小底厚检查阈值（mm）"},
                },
            },
        },
        {
            "name": "occ_assemble_and_check_clash",
            "description": (
                "纯开源 OpenCASCADE 多零件 3D 装配引擎：支持 STEP 或内联 Schema v2 零件装配、自动配合约束求解"
                "（face_coincident / axis_align / bolt_circle_align / on_top 等）、精确 3D B-rep 布尔干涉体积检测、"
                "螺纹配合分类以及旋转/平动运动包络扫掠干涉检查。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["assembly_name", "parts"],
                "properties": {
                    "assembly_name": {"type": "string", "description": "装配体名称"},
                    "parts": {
                        "type": "array",
                        "description": "零件数组，每项包含 name 以及 step_path 或 instruction，及可选 pos_mm / rot_deg / mate / material",
                        "items": {"type": "object"},
                    },
                    "check_interference": {"type": "boolean", "description": "是否执行 3D 布尔干涉检测（默认 true）"},
                    "auto_classify_threads": {"type": "boolean", "description": "是否自动识别螺纹副配合（默认 true）"},
                    "threaded_mates": {"type": "array", "items": {"type": "object"}, "description": "可选：显式螺纹配合声明"},
                    "motion_joints": {"type": "array", "items": {"type": "object"}, "description": "可选：旋转/平动运动副扫掠干涉定义"},
                    "params": {"type": "object", "description": "可选：装配级共享全局参数方程（驱动全部成员零件与配合尺寸联动）"},
                    "param_overrides": {"type": "object", "description": "可选：覆盖装配级参数触发跨件自动再生"},
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                },
            },
        },
        {
            "name": "vector_read_drawing",
            "description": (
                "零 LLM 确定性矢量图纸读取引擎：直接解析原生 ASCII/GBK .DXF 或矢量 .PDF 工程图，"
                "提取完整圆/弧/线段/尺寸标注/图层/标题栏为结构化 IR（aimr.vector_drawing_ir.v1），"
                "并在满足条件时离线 0 幻觉重建 Schema v2 建模指令。支持 file_path 或 content_base64 输入。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "file_path": {"type": "string", "description": "受控目录内的 .dxf 或 .pdf 路径（与 content_base64 二选一）"},
                    "content_base64": {"type": "string", "description": "Base64 编码的 .dxf 或 .pdf 字节内容（与 file_path 二选一）"},
                    "filename": {"type": "string", "description": "文件名（使用 content_base64 时必填，须以 .dxf 或 .pdf 结尾）"},
                    "page": {"type": "integer", "description": "PDF 页码（1-based，默认 1）"},
                    "crop": {"type": "object", "description": "可选：归一化裁剪区域 {x0, y0, x1, y1}"},
                    "reconstruct": {"type": "boolean", "description": "是否尝试离线确定性重建 Schema v2 指令（默认 true）"},
                    "part_name": {"type": "string", "description": "可选：重建零件名覆盖"},
                },
            },
        },
        {
            "name": "render_gb_drawing",
            "description": (
                "生成国标 GB/T 14689 A3 生产级 2D 工程图（矢量 PDF + 8 图层 AutoCAD DXF + 预览 PNG），"
                "支持零件图（mode='part'，自动三视图+全剖视图+孔组制造尺寸+防重叠布局校验）与装配图（mode='assembly'，含爆炸图/明细表/序号球标）。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["part", "assembly"], "description": "出图模式：part（零件图，默认）或 assembly（装配图）"},
                    "part_name": {"type": "string", "description": "零件名或装配体名"},
                    "drawing_no": {"type": "string", "description": "图号（可选，默认自动生成）"},
                    "step_path": {"type": "string", "description": "零件图或装配体的 .STEP 路径"},
                    "flat_dxf_path": {"type": "string", "description": "可选：钣金展开 .DXF 路径"},
                    "instruction": {"type": "object", "description": "可选：零件 Schema v2 指令（增强制造特征识别）"},
                    "assembly_id": {"type": "string", "description": "mode='assembly' 时可传入 occ_assemble_and_check_clash 返回的 assembly_id（支持自定义 out_dir 自动发现）"},
                    "assembly_report_path": {"type": "string", "description": "可选：mode='assembly' 时直接传入 assembly_report.json 路径"},
                    "parts": {"type": "array", "items": {"type": "object"}, "description": "mode='assembly' 时的零件清单（未传 assembly_id 时使用）"},
                    "material": {"type": "string", "description": "材料牌号（若未确认请留空，禁止猜测）"},
                    "material_source": {"type": "string", "description": "材料来源：user_explicit / handbook_confirmed / unconfirmed"},
                    "confirmed_by": {"type": "string", "description": "工艺参数确认人（可选）"},
                    "include_section_view": {"type": "boolean", "description": "零件图是否自动生成剖视图（默认 true）"},
                    "export_dxf": {"type": "boolean", "description": "是否同步导出 8 图层 AutoCAD DXF（默认 true）"},
                    "render_png_preview": {"type": "boolean", "description": "是否渲染 PNG 预览图（默认 false 以提速）"},
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                },
            },
        },
        {
            "name": "dfm_audit_part",
            "description": (
                "对 3D B-rep .STEP 实体和/或 Schema v2 建模指令执行可制造性（DFM）审查，"
                "覆盖 CNC 铣削/车削（深径比、薄壁、尖角内槽）、钣金折弯、注塑拔模与 3D 打印工艺规则。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的 .STEP 路径（与 instruction 至少提供一个）"},
                    "instruction": {"type": "object", "description": "Schema v2 建模指令（与 step_path 至少提供一个）"},
                    "process": {
                        "type": "string",
                        "description": (
                            "加工工艺（规范名）：cnc_machining（默认）/ shaft_bearing / sheet_metal / casting_molding / fdm_3d_print；"
                            "兼容别名：turning→shaft_bearing、injection_molding/casting→casting_molding、additive_3dp→fdm_3d_print、cnc_milling→cnc_machining"
                        ),
                    },
                    "material": {"type": "string", "description": "材料牌号（如 6061-T6 / 45钢 / Q235B）"},
                    "pull_axis": {"type": "string", "description": "注塑/机加工主轴向：X / Y / Z（默认 Z）"},
                },
            },
        },
        {
            "name": "import_external_step",
            "description": (
                "导入外部 .STEP/.STP 文件并执行纯开源 B-rep 几何体检（包围盒、体积、面/实体数、圆柱孔特征），"
                "规范化存入 output/ 沙箱供后续量测、DFM、装配、出图或 FEA 使用。支持 content_base64 / step_text / source_path。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["filename"],
                "properties": {
                    "filename": {"type": "string", "description": "目标文件名（须以 .step 或 .stp 结尾）"},
                    "content_base64": {"type": "string", "description": "Base64 编码的 STEP 文件字节"},
                    "step_text": {"type": "string", "description": "ASCII STEP 文件原文（ISO-10303-21）"},
                    "source_path": {"type": "string", "description": "受控目录内已有 .STEP 路径"},
                },
            },
        },
        {
            "name": "generate_cots_standard_part",
            "description": (
                "按国标/ISO 标准生成 16 类标准与传动件（内六角螺钉、六角螺栓、六角螺母、平垫圈、平键、滚动轴承、轴用挡圈、"
                "渐开线直齿轮、双头螺柱、圆柱定位销、孔用弹性挡圈、O形密封圈、3D 螺旋斜齿轮 helical_gear、90° 直齿圆锥齿轮 bevel_gear、"
                "工业同步带轮 timing_pulley[GT2/3M/5M/8M]、梅花弹性与刚性凸缘联轴器 shaft_coupling）完整工程参数与 Schema v2 指令，"
                "可选 build_step=true 立即生成 3D .STEP 实体。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["family", "spec"],
                "properties": {
                    "family": {
                        "type": "string",
                        "enum": [
                            "socket_head_cap_screw",
                            "hex_bolt",
                            "hex_nut",
                            "flat_washer",
                            "parallel_key",
                            "rolling_bearing",
                            "shaft_circlip",
                            "spur_gear",
                            "double_end_stud",
                            "dowel_pin",
                            "bore_circlip",
                            "o_ring",
                            "helical_gear",
                            "bevel_gear",
                            "timing_pulley",
                            "shaft_coupling",
                        ],
                        "description": "标准/传动件类别（16 类国标/ISO 族）",
                    },
                    "spec": {"type": "string", "description": "规格（如 M10 / 6204 / 8x7 / m2z20 / m2z20b15 / m2z20:20 / 5M-20T / D40-10x12 / FLANGE-D80-20 / 25x2.65 等）"},
                    "length_mm": {"type": "number", "description": "螺栓/螺钉/螺柱/销/键/齿宽/联轴器总长（mm，可选）"},
                    "grade": {"type": "string", "description": "性能等级（如 8.8 / 10.9 / 12.9，可选）"},
                    "key_form": {"type": "string", "description": "平键型式：A / B / C（默认 A）"},
                    "shaft_d_mm": {"type": "number", "description": "平键/挡圈/齿轮/带轮/联轴器配套轴径（mm，可选）"},
                    "module_mm": {"type": "number", "description": "直齿轮/斜齿轮/锥齿轮模数 m（mm，可选）"},
                    "teeth": {"type": "integer", "description": "齿轮/同步带轮齿数 z（可选）"},
                    "face_width_mm": {"type": "number", "description": "齿轮/带轮齿宽 b（mm，可选）"},
                    "bore_d_mm": {"type": "number", "description": "齿轮/带轮/联轴器中心孔径（mm，可选）"},
                    "pressure_angle_deg": {"type": "number", "description": "齿轮压力角（默认 20°）"},
                    "keyway": {"type": "boolean", "description": "是否自动切配 GB/T 1096 键槽（默认 false）"},
                    "helix_angle_deg": {"type": "number", "description": "斜齿轮螺旋角 β（5..35°，默认 15°）"},
                    "hand": {"type": "string", "enum": ["right", "left"], "description": "斜齿轮旋向：right（右旋，默认）或 left（左旋）"},
                    "mate_teeth": {"type": "integer", "description": "圆锥齿轮配对齿数（默认等于 teeth 即 45° 等比 90° 伞齿）"},
                    "coupling_type": {"type": "string", "enum": ["jaw", "flange"], "description": "联轴器型式：jaw（梅花弹性，默认）或 flange（刚性凸缘）"},
                    "build_step": {"type": "boolean", "description": "是否直接编译生成 3D .STEP 实体（默认 false）"},
                    "out_dir": {"type": "string", "description": "build_step=true 时的输出子目录（output/ 或授权工程工作区）"},
                },
            },
        },
        {
            "name": "build_factory_release_pack",
            "description": (
                "一键打包工厂交付归档 ZIP（STEP + DXF + GB PDF 工程图 + 可选 3D 交互 HTML/PNG/GLB/3MF 视觉质检包 + "
                "BOM + 自制件 DFM 审查[自动豁免多体装配 STEP 与 COTS 标准件] + SHA-256 清单），并自动执行 ZIP 完整性与 SHA-256 独立验包。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["project_name"],
                "properties": {
                    "project_name": {"type": "string", "description": "交付项目名称"},
                    "artifact_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要归档的受控产物路径列表（.step / .dxf / .pdf 及可选 .html / .png / .glb / .3mf 视觉质检与交互 3D 附件）",
                    },
                    "custom_parts": {"type": "array", "items": {"type": "object"}, "description": "可选：自定义零件清单元数据"},
                    "revision": {"type": "string", "description": "版本号（默认 Rev.A）"},
                    "designer": {"type": "string", "description": "设计者署名（默认 AIMR-MCP-v2）"},
                    "dfm_process": {"type": "string", "description": "DFM 工艺类型（默认 cnc_machining）"},
                    "auto_generate_drawings": {"type": "boolean", "description": "是否自动为 STEP 零件补齐 GB PDF 工程图（默认 true）"},
                    "include_drawing_dxf": {"type": "boolean", "description": "自动出图时是否同步包含 AutoCAD DXF（默认 true）"},
                    "include_assembly_drawing": {"type": "boolean", "description": "是否自动生成装配图（默认 false）"},
                },
            },
        },
        {
            "name": "run_fea_c3d10",
            "description": (
                "纯开源 3D 二阶十节点四面体（C3D10，Gmsh + SciPy 稀疏直接求解器 + 一致质量模态特征值 + 热弹耦合）多物理场有限元分析："
                "支持单/多固定面（fixed_face / fixed_faces）与真实圆柱安装孔壁固支（fixed_bores），"
                "支持分布力（load_vector_n）、纯扭矩（torque_nm）、均布表面/内腔液压/孔壁径向压（pressure_mpa）与温升热应力（delta_temp_c），"
                "可选两级网格收敛验证（verify_convergence）并一键输出 2×2 高清 Von Mises 应力云图与放大变形图 PNG（render_stress_png）。纯开源零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的 .STEP/.STP/.STL 几何文件路径"},
                    "fixed_face": {
                        "type": "string",
                        "enum": list(_VALID_FEA_FACES),
                        "description": "固定约束面（默认 x_min；若指定 fixed_faces 或 fixed_bores 且未传 fixed_face 则按指定约束生效）",
                    },
                    "fixed_faces": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(_VALID_FEA_FACES)},
                        "description": "可选：同时固支多个包围盒外表面（如 ['x_min', 'x_max'] 用于两端固支受热膨胀或桥架梁分析）",
                    },
                    "fixed_bores": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["axis", "center", "radius_mm"],
                            "properties": {
                                "axis": {"type": "string", "enum": ["x", "y", "z"]},
                                "center": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                                "radius_mm": {"type": "number"},
                                "tol_mm": {"type": "number"},
                                "axial_range_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
                            },
                        },
                        "description": "可选：在真实圆柱安装孔/销孔/轴承孔内壁施加固定约束（可传多个孔，替代或叠加外表面固支）",
                    },
                    "load_face": {
                        "type": "string",
                        "enum": list(_VALID_FEA_FACES),
                        "description": "施加载荷面（施加面力或扭矩时须与固定面不同，默认 x_max）",
                    },
                    "load_vector_n": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "施加总力向量 [Fx, Fy, Fz]（单位 N；未传 pressure_mpa/torque_nm/delta_temp_c 时默认 [0, 0, -500]，否则默认 [0, 0, 0]）",
                    },
                    "torque_nm": {
                        "type": "number",
                        "description": "可选：在 load_face 上施加零净漂移面积加权纯扭矩（N·m，右手定则绕 torque_axis）",
                    },
                    "torque_axis": {
                        "type": "string",
                        "enum": ["x", "y", "z"],
                        "description": "torque_nm 旋转轴方向（默认按 load_face 法向自动推断，如 x_max -> x）",
                    },
                    "torque_origin": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "可选：扭矩作用轴中心点 [x, y, z]（省略时默认取 load_face 节点质心）",
                    },
                    "delta_temp_c": {
                        "type": "number",
                        "description": "可选：均匀温升 ΔT（°C，正值升温膨胀、负值降温收缩；精确热弹耦合 F_th=∫B^T D ε_0 dV 且应力恢复 σ=D(ε-ε_0)）",
                    },
                    "cte_per_c": {
                        "type": "number",
                        "description": "可选：自定义线膨胀系数 α（1/°C，省略时按材料牌号自动查国标默认值）",
                    },
                    "pressure_mpa": {
                        "type": "number",
                        "description": "可选：均匀表面法向压力/内腔液压（MPa = N/mm²；正值向实体内部受压/内腔向外胀压，负值为抽真空吸附）",
                    },
                    "pressure_region": {
                        "type": "string",
                        "enum": ["face", "internal_cavities", "radial_bore"],
                        "description": "pressure_mpa 作用区域：face（指定平面，默认）、internal_cavities（射线包围自动识别内腔/阀腔/通孔）、radial_bore（按轴向与半径选圆柱内孔壁）",
                    },
                    "pressure_face": {
                        "type": "string",
                        "enum": list(_VALID_FEA_FACES),
                        "description": "pressure_region='face' 时的受压面（省略时默认与 load_face 相同）",
                    },
                    "bore_axis": {
                        "type": "string",
                        "enum": ["x", "y", "z"],
                        "description": "pressure_region='radial_bore' 时的圆柱孔轴线方向（默认 z）",
                    },
                    "bore_center": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "pressure_region='radial_bore' 时的圆柱孔中心点 [x, y, z]（省略时默认包围盒中心）",
                    },
                    "bore_radius_mm": {
                        "type": "number",
                        "description": "pressure_region='radial_bore' 时的目标圆柱孔半径（mm，省略时选同轴所有向内圆柱孔壁）",
                    },
                    "material": {"type": "string", "description": "材料牌号或别名（如 45钢 / Q235B / 6061-T6 / 40Cr / 304 / HT250，默认 45_QT）"},
                    "e_mpa": {"type": "number", "description": "可选：自定义弹性模量 E（MPa）"},
                    "nu": {"type": "number", "description": "可选：自定义泊松比 nu"},
                    "yield_mpa": {"type": "number", "description": "可选：自定义屈服强度（MPa）"},
                    "density_kg_m3": {"type": "number", "description": "可选：自定义密度（kg/m³）"},
                    "h_max_mm": {"type": "number", "description": "可选：最大单元尺寸（mm），省略时按包围盒自动选择安全网格"},
                    "n_modes": {"type": "integer", "description": "计算前 k 阶固有频率（0~5，默认 1）"},
                    "max_dofs": {"type": "integer", "description": "自由度内存保护上限（默认 24000，硬顶 60000）"},
                    "verify_convergence": {"type": "boolean", "description": "是否自动运行粗/细两级网格收敛验证（默认 false）"},
                    "render_stress_png": {"type": "boolean", "description": "是否渲染 2×2 高清 Von Mises 应力云图 + 放大变形视图 PNG（默认 false）"},
                    "render_interactive_html": {"type": "boolean", "description": "是否导出单文件零 CDN 3D WebGL 交互式有限元应力云图与动态变形 HTML（默认 false）"},
                    "out_dir": {"type": "string", "description": "输出目录（render_stress_png 或 render_interactive_html 为 true 时生效，仅限 output/ 或授权工作区）"},
                    "deform_scale": {"type": "number", "description": "可选：变形图人工放大倍数（省略时自动按模型对角线缩放）"},
                },
            },
        },
        {
            "name": "occ_inspect_step_topology",
            "description": (
                "提取任意受控 .STEP/.STP 实体（含外部导入 STEP）的精确 B-rep 面/边拓扑清单："
                "face_id (F1..Fn, 含法向量/面积/圆柱孔径与轴线) 与 edge_id (E1..Em, 含长度/邻接面/圆弧半径)。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的 .STEP/.STP 路径"},
                },
            },
        },
        {
            "name": "occ_direct_edit_step",
            "description": (
                "基于 B-rep face_id / edge_id 对任意 .STEP 实体（含外部导入 STEP）直接执行 3D 交互建模："
                "hole_on_face（选面打孔）、extrude_on_face（选面拉伸凸台/挖槽）、fillet_edges（选边圆角）、"
                "chamfer_edges（选边倒角）、resize_cylindrical_hole（直接扩大或缩小圆柱孔径）。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path", "operation"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的 .STEP/.STP 路径"},
                    "operation": {
                        "type": "object",
                        "description": "直接建模操作，例如 {'op':'hole_on_face','face_id':'F3','diameter_mm':10,'through':true} 或 {'op':'fillet_edges','edge_ids':['E1'],'radius_mm':2}",
                    },
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                },
            },
        },
        {
            "name": "solve_mechanism_gcs",
            "description": (
                "纯开源 SciPy 3D 刚体闭环几何约束求解器（SE(3) 零万向锁）：支持 fixed / revolute / prismatic / "
                "spherical / point_distance / plane_coincident / gear_ratio 约束与全周期分支连续求解，返回各工位精确位姿、闭合残差与死点/不可达诊断。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["bodies", "constraints"],
                "properties": {
                    "bodies": {"type": "array", "items": {"type": "object"}, "description": "刚体列表 [{id, fixed?, pos_mm?, rot_deg?}]"},
                    "constraints": {"type": "array", "items": {"type": "object"}, "description": "3D 运动副与耦合约束数组"},
                    "driver": {"type": "object", "description": "可选：主动件扫描配置 {constraint_id, start, end, steps}"},
                    "pos_tol_mm": {"type": "number", "description": "位置闭合容差（mm，默认 0.02）"},
                    "ang_tol_deg": {"type": "number", "description": "角度闭合容差（deg，默认 0.05）"},
                },
            },
        },
        {
            "name": "build_mechanism_simulation",
            "description": (
                "纯开源 OpenCASCADE 闭环机构 3D 装配、全周期耦合碰撞布尔扫掠与 6-DOF 动画导出引擎："
                "支持内置演示（demo_preset: slider_crank / four_bar / gear_train）或自定义零件+约束，输出多体 STEP、全周期碰撞红区与动画 mesh.json。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "demo_preset": {"type": "string", "enum": ["slider_crank", "four_bar", "gear_train"], "description": "可选：内置闭环机构预设"},
                    "mechanism_name": {"type": "string", "description": "自定义机构名称"},
                    "parts": {"type": "array", "items": {"type": "object"}, "description": "自定义刚体零件数组（含 step_path 或 instruction）"},
                    "constraints": {"type": "array", "items": {"type": "object"}, "description": "自定义 3D GCS 约束数组"},
                    "driver": {"type": "object", "description": "主动件扫描配置 {constraint_id, start, end, steps}"},
                    "check_collision": {"type": "boolean", "description": "是否执行全周期 3D OpenCASCADE 布尔碰撞扫掠（默认 true）"},
                    "collision_samples": {"type": "integer", "description": "碰撞采样工位数（默认 12）"},
                    "ignored_pairs": {"type": "array", "items": {"type": "array"}, "description": "可选：豁免碰撞检测的零件对"},
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                },
            },
        },
        {
            "name": "list_topology_presets",
            "description": "列出纯开源 3D SIMP 轻量拓扑优化内置工业预设（悬臂梁桁架、MBB 简支拱桥、航空 L 型支座），零 COM、零云端额度。",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "run_topology_optimization_3d",
            "description": (
                "纯开源 3D HEX8 SIMP 轻量拓扑优化 + OpenCASCADE 水密 STEP 重构与 0/1 二值物理复核引擎："
                "支持内置工业预设（preset: cantilever_beam / mbb_bridge / l_bracket）、自定义长方体设计域或受控目录内任意外部 .STEP 实体体素化，"
                "带锥形灵敏度滤波、非设计保形区（passive_boxes）、6 邻域连通性检查、精确静态平衡残差验证与减重比刚度增益统计。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "preset": {"type": "string", "enum": ["cantilever_beam", "mbb_bridge", "l_bracket"], "description": "可选：内置工业拓扑优化预设"},
                    "name": {"type": "string", "description": "优化结构名称（可选）"},
                    "step_path": {"type": "string", "description": "可选：待轻量化的 .STEP 路径（仅限工作区/output/ 受控目录）"},
                    "domain_mm": {"type": "array", "items": {"type": "number"}, "description": "设计域尺寸 [Lx, Ly, Lz] mm"},
                    "grid": {"type": "array", "items": {"type": "integer"}, "description": "体素网格分段 [nx, ny, nz]"},
                    "material": {"type": "string", "description": "材料牌号（如 6061-T6 / 45# / 7075-T6 / TC4）"},
                    "volume_fraction": {"type": "number", "description": "目标体积保留率（0.12–0.90，默认 0.45）"},
                    "max_iterations": {"type": "integer", "description": "最大 SIMP 迭代步数（默认 32）"},
                    "symmetry": {"type": "string", "enum": ["x", "y", "z", ""], "description": "可选对称面轴"},
                    "supports": {"type": "array", "items": {"type": "object"}, "description": "固定/支承边界条件列表"},
                    "loads": {"type": "array", "items": {"type": "object"}, "description": "载荷工况列表"},
                    "passive_boxes": {"type": "array", "items": {"type": "array"}, "description": "非设计保形实体区域列表"},
                    "void_boxes": {"type": "array", "items": {"type": "array"}, "description": "挖空排除区域列表"},
                    "export_step": {"type": "boolean", "description": "是否导出 OpenCASCADE 水密 STEP（默认 true）"},
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                },
            },
        },
        {
            "name": "occ_slice_section",
            "description": "纯开源零 COM B-rep 任意平面纵剖/横剖切片与筋根连续性/流道避空验收工具：自动检出 RIB_BACK_VOID（筋背悬空暗腔）、UNINTENDED_THROUGH_GAP（意外透空）与 CAVITY_INTRUSION（流道侵入），并输出剖面 PNG 图与实测 JSON。",
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "待剖切的 .STEP/.STP 路径（仅限 output/、deliverables/、examples/ 或授权工作区）"},
                    "rib_spec": {
                        "type": "object",
                        "description": "可选：按筋起止点一键生成「纵剖 + 横剖」双剖面并自动检验筋背实心连续性（start_point, end_point, depth_axis, depth_range, transverse_half_span_mm, max_allowed_gap_mm 等）",
                    },
                    "slices": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "可选：自定义剖面数组（每项含 id, label, origin, u_axis, v_axis, u_range, v_range, u_step_mm 及可选 continuity_zones / must_be_solid_zones / must_be_void_zones）",
                    },
                    "render_png": {"type": "boolean", "description": "是否渲染多联剖面标注 PNG（默认 true）"},
                    "out_dir": {"type": "string", "description": "输出子目录（仅限 output/ 下，可选）"},
                },
            },
        },
        {
            "name": "occ_render_step_preview",
            "description": "纯开源零 COM 3D 工作室渲染自检与多格式交付工具：对任意单件或多件装配体 .STEP 渲染带像素级 Z-Buffer 遮挡、3 点光照、棱线描边与可选 3D 剖切（含交替 45°/135° 剖面线）的高清多视角预览 PNG，并可选一键导出标准二进制 glTF 2.0 (.glb) 与 3D 打印切片 (.3mf)。",
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "待渲染的 .STEP/.STP 路径（仅限 output/、deliverables/、examples/ 或授权工作区）"},
                    "views": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "视角数组（最多 6 个）：iso / iso_back / iso_left / iso_bottom / front / back / top / bottom / right / left / section_iso / section_front",
                    },
                    "section_plane": {"type": "string", "enum": ["x", "y", "z"], "description": "可选：3D 实体剖切法向轴（x / y / z）"},
                    "section_offset_mm": {"type": "number", "description": "可选：剖切面坐标（mm；留空则取包围盒中点）"},
                    "title": {"type": "string", "description": "可选：预览图标题"},
                    "part_names": {"type": "array", "items": {"type": "string"}, "description": "可选：装配体各实体名称（用于 .glb/.3mf 节点命名）"},
                    "export_glb": {"type": "boolean", "description": "是否同步导出标准二进制 glTF 2.0 (.glb)，默认 false"},
                    "export_3mf": {"type": "boolean", "description": "是否同步导出 3D 打印切片包 (.3mf)，默认 false"},
                    "output_name": {"type": "string", "description": "输出文件前缀（可选）"},
                    "out_dir": {"type": "string", "description": "输出目录（仅限 output/ 或授权工作区，可选）"},
                },
            },
        },
        {
            "name": "occ_build_and_audit_reconstruction",
            "description": "跨平台零 COM「防瞎猜尺寸闭合审计 → OpenCASCADE 3D 建模 → 只读重开独立 B-rep 实测（含射线区间）→ 3D 视觉预览」全闭环工具：支持直接读取 v3 batch.json 或内联传入 drawing_audit + instruction + requirements；预检未闭合则严格阻断，不建假模型。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "batch_path": {"type": "string", "description": "可选：v2/v3 batch.json 路径（仅限 output/、examples/ 或授权工作区）"},
                    "drawing_audit": {"type": "object", "description": "可选：内联 drawing_audit 对象（与 instruction、requirements 同时传入）"},
                    "instruction": {"type": "object", "description": "可选：内联 Schema v2 建模指令对象"},
                    "requirements": {"type": "object", "description": "可选：内联独立 drawing_requirements 验收规范对象"},
                    "out_dir": {"type": "string", "description": "输出目录（仅限 output/ 或授权工作区，可选）"},
                    "render_preview": {"type": "boolean", "description": "建模验收后是否自动渲染 3D 多视角自检图（默认 true）"},
                    "section_plane": {"type": "string", "enum": ["x", "y", "z"], "description": "可选：3D 预览自动附带指定轴剖切面"},
                    "section_offset_mm": {"type": "number", "description": "可选：3D 预览剖切面坐标（mm）"},
                    "export_glb": {"type": "boolean", "description": "是否同步导出 .glb（默认 false）"},
                    "export_3mf": {"type": "boolean", "description": "是否同步导出 .3mf（默认 false）"},
                },
            },
        },
        {
            "name": "occ_compare_steps",
            "description": (
                "纯开源 3D B-rep 几何差异比对引擎（3D CAD 版 Git Diff）：对任意两份 .STEP/.STP 实体（如 Rev A vs Rev B 工程变更 ECO、"
                "SolidWorks vs OpenCASCADE 跨内核一致度核查、供应商来图复核）执行精确 OpenCASCADE 3D 布尔差集（新增 B\\A、切除 A\\B、公共 A∩B 体积与 3D IoU）、"
                "精确双向曲面 Hausdorff / P99 / RMS 偏差测量，并一键渲染红/绿/灰 4 视角 3D 差异对比图 PNG。纯开源零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_a", "step_b"],
                "properties": {
                    "step_a": {"type": "string", "description": "基准/旧版 .STEP/.STP 路径（Rev A）"},
                    "step_b": {"type": "string", "description": "目标/新版 .STEP/.STP 路径（Rev B）"},
                    "align_centroids": {"type": "boolean", "description": "比对前是否将两件质心平移对齐（默认 false，按绝对世界坐标比对）"},
                    "render_diff_png": {"type": "boolean", "description": "是否渲染 4 视角红（切除）/绿（新增）/灰（不变）3D 差异对比 PNG（默认 true）"},
                    "out_dir": {"type": "string", "description": "输出目录（仅限 output/ 或授权工作区，可选）"},
                    "output_name": {"type": "string", "description": "输出 PNG 文件前缀（可选）"},
                    "tol_mm": {"type": "number", "description": "几何等效判定公差阈值（mm，默认 0.05）"},
                },
            },
        },
        {
            "name": "analyze_tolerance_and_joint",
            "description": (
                "机械设计标准计算引擎（纯开源零 COM）：支持三大工程模式 — "
                "(1) mode='iso_fit'：ISO 286-2 / GB/T 1800.2-2020 孔轴公差带与配合查询（如 Ø45 H7/k6，返回上下偏差 µm、最大最小间隙/过盈及配合性质）；"
                "(2) mode='tolerance_stackup'：混合对称/非对称/ISO公差带一维与向量尺寸链公差叠加分析（极值法 Worst-Case + 方和根 RSS 3σ + 10万次蒙特卡洛 Cp/Cpk/DPMO + 方差灵敏度排名）；"
                "(3) mode='bolted_joint'：VDI 2230 / ISO 898-1 螺栓联接预紧力、拧紧力矩、拉扭复合屈服安全系数、结合面防分离与防滑移校核及支承面压应力校核。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["mode"],
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["iso_fit", "tolerance_stackup", "bolted_joint"],
                        "description": "计算模式：iso_fit / tolerance_stackup / bolted_joint",
                    },
                    "nominal_mm": {"type": "number", "description": "mode='iso_fit' 时的公称直径/尺寸（mm，1..500）"},
                    "fit_code": {"type": "string", "description": "mode='iso_fit' 时的配合代号（如 'H7/g6', 'H7/k6', 'H7/p6'）或单个公差带（如 'H7'）"},
                    "stack_name": {"type": "string", "description": "mode='tolerance_stackup' 时的尺寸链名称（可选）"},
                    "contributors": {
                        "type": "array",
                        "items": {"type": "object"},
                        "description": "mode='tolerance_stackup' 时的组成环数组 [{name, nominal_mm, sign(+1/-1)或coeff, tol_mm 或 plus_mm/minus_mm 或 iso_code, distribution?}]",
                    },
                    "target_min_mm": {"type": "number", "description": "mode='tolerance_stackup' 时的封闭环下限要求（mm，可选）"},
                    "target_max_mm": {"type": "number", "description": "mode='tolerance_stackup' 时的封闭环上限要求（mm，可选）"},
                    "n_samples": {"type": "integer", "description": "蒙特卡洛抽样次数（默认 100000）"},
                    "bolt_size": {"type": "string", "description": "mode='bolted_joint' 时的公制粗牙规格（M3~M36，如 'M10'）"},
                    "property_class": {"type": "string", "description": "螺栓性能等级（4.8/5.8/6.8/8.8/10.9/12.9/A2-70/A4-80，默认 '8.8'）"},
                    "n_bolts": {"type": "integer", "description": "联接螺栓总数（默认 1）"},
                    "axial_load_n": {"type": "number", "description": "总工作轴向拉力（N，默认 0）"},
                    "shear_load_n": {"type": "number", "description": "总工作横向剪力（N，默认 0）"},
                    "tightening_torque_nm": {"type": "number", "description": "可选：显式指定拧紧力矩（N·m，省略时按 utilization 自动计算推荐力矩）"},
                    "utilization": {"type": "number", "description": "屈服利用率（0.1~0.95，默认 0.70，未指定 tightening_torque_nm 时生效）"},
                    "mu_thread": {"type": "number", "description": "螺纹副摩擦系数 μ_G（默认 0.14）"},
                    "mu_bearing": {"type": "number", "description": "螺头支承面摩擦系数 μ_K（默认 0.14）"},
                    "mu_joint": {"type": "number", "description": "被联接件结合面摩擦系数 μ_T（默认 0.15）"},
                    "n_interfaces": {"type": "integer", "description": "抗滑移结合面数量（默认 1）"},
                    "alpha_a": {"type": "number", "description": "拧紧力矩分散系数 α_A（默认 1.4 扭矩扳手）"},
                    "load_factor_phi": {"type": "number", "description": "外载分配系数 Φ（默认 0.25）"},
                    "clamped_bearing_limit_mpa": {"type": "number", "description": "被联接件支承面许用压应力（MPa，默认 280）"},
                },
            },
        },
        {
            "name": "export_interactive_3d_html",
            "description": (
                "单文件 100% 离线零 CDN WebGL 交互式 3D 工程浏览器导出（零 SolidWorks COM）："
                "支持任意 .STEP/.STP（单零件或多体装配体）、.assembly.mesh.json 或 .mechanism.mesh.json（含 6-DOF 机构运动动画播放/暂停/来回/帧拖动）；"
                "内置 60FPS 3D 旋转缩放、金属三点光 + B-rep 边线、X/Y/Z 实时片元着色器剖切面、装配体爆炸图滑块、零件树显隐与一键 PNG 截图。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["source_path"],
                "properties": {
                    "source_path": {"type": "string", "description": "受控目录内的 .step/.stp、.assembly.mesh.json 或 .mechanism.mesh.json 路径"},
                    "out_dir": {"type": "string", "description": "输出目录（默认 output/mcp_runs/html_viewers/）"},
                    "output_name": {"type": "string", "description": "输出 HTML 文件名（不含 .html 后缀，可选）"},
                    "title": {"type": "string", "description": "网页与标题栏显示名称（可选）"},
                    "part_names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "可选：多体 STEP 的零件名称列表（按实体顺序覆盖默认 Body_01 等名称）",
                    },
                },
            },
        },
        {
            "name": "estimate_cnc_manufacturing",
            "description": (
                "基于真实 OpenCASCADE B-rep 几何的 CNC 工艺规划、装夹分类、切削工时与多批量成本核算器（零 SolidWorks COM）："
                "自动统计平面/圆柱/圆锥/自由曲面占比、斜孔轴向与最小内圆角，自动判定 2 轴车削 / 车铣复合 / 3 轴铣 / 3+2 定轴 / 5 轴联动，"
                "给出毛坯规格、材料去除率 Buy-to-Fly、粗/精/钻孔工时拆分、1/10/100/1000 件阶梯预估单价（USD/CNY）及面向成本设计（DFC）降本建议。"
                "注：输出为工程规划级估算，不作为加工厂正式约束报价。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的待核算 .step/.stp 零件路径"},
                    "material": {"type": "string", "description": "材料牌号（6061_T6 / 45_QT / Q235B / 40Cr_QT / 304 / HT250 / Ti6Al4V / C360_Brass / POM 等，默认 6061_T6）"},
                    "quantities": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "批量阶梯数组（默认 [1, 10, 100, 1000]）",
                    },
                    "tolerance_tier": {"type": "string", "description": "公差等级档位：standard (±0.10mm) / precision (±0.025mm) / tight (±0.010mm)，默认 standard"},
                    "hourly_rate_usd": {"type": "number", "description": "可选：自定义机时费率（USD/小时），省略则按设备类别自动选用参考费率"},
                    "currency": {"type": "string", "description": "币种：USD 或 CNY（默认 USD）"},
                    "fx_cny_per_usd": {"type": "number", "description": "汇率 CNY/USD（currency='CNY' 时生效，默认 7.2）"},
                    "stock_allowance_mm": {"type": "number", "description": "单边毛坯余量（mm，默认 5.0）"},
                },
            },
        },
        {
            "name": "analyze_drivetrain_and_fatigue",
            "description": (
                "权威机械传动与疲劳寿命工程计算器（零 SolidWorks COM），支持 4 种计算模式："
                "(1) mode='gear_iso6336'（ISO 6336 / GB/T 3480 外啮合直/斜齿轮齿面接触 σ_H 与齿根弯曲 σ_F 校核及根切预警）；"
                "(2) mode='bearing_iso281'（ISO 281 / GB/T 6391 滚动轴承等效动载 P、静安全系数 S0 与 L10/L10h 额定小时寿命，内置 60/62/63/72/302 系列目录）；"
                "(3) mode='fatigue_goodman'（高周疲劳 Marin 系数 ka~ke + Neuber 缺口敏感度 Kf + 修正 Goodman/Gerber/Soderberg 安全系数与 Basquin 有限寿命）；"
                "(4) mode='helical_spring'（圆柱螺旋压缩弹簧刚度 k、Wahl 切应力、并紧高度、失稳屈曲与一阶固有颤振频率）。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["mode"],
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["gear_iso6336", "bearing_iso281", "fatigue_goodman", "helical_spring"],
                        "description": "计算模式：gear_iso6336 / bearing_iso281 / fatigue_goodman / helical_spring",
                    },
                    "module_mm": {"type": "number", "description": "gear_iso6336: 法向模数 mn (mm)"},
                    "z1": {"type": "integer", "description": "gear_iso6336: 小齿轮齿数"},
                    "z2": {"type": "integer", "description": "gear_iso6336: 大齿轮齿数"},
                    "face_width_mm": {"type": "number", "description": "gear_iso6336: 有效齿宽 b (mm)"},
                    "torque_nm": {"type": "number", "description": "gear_iso6336: 小齿轮输入扭矩 (N·m)"},
                    "power_kw": {"type": "number", "description": "gear_iso6336: 传递功率 (kW，未传 torque_nm 时配合 rpm1 使用)"},
                    "rpm1": {"type": "number", "description": "gear_iso6336: 小齿轮转速 (rpm，默认 1500)"},
                    "helix_angle_deg": {"type": "number", "description": "gear_iso6336: 螺旋角 beta (°，直齿默认 0)"},
                    "material_pinion": {"type": "string", "description": "gear_iso6336: 小齿轮材料（45_QT / 40Cr_QT / 42CrMo_QT / 20CrMnTi_Carb / HT250 / C360_Brass / POM）"},
                    "material_wheel": {"type": "string", "description": "gear_iso6336: 大齿轮材料（省略同小齿轮）"},
                    "bearing_code": {"type": "string", "description": "bearing_iso281: 轴承代号（如 6002 / 6003 / 6205 / 7205 / 30205 或 custom）"},
                    "radial_load_n": {"type": "number", "description": "bearing_iso281: 径向载荷 Fr (N)"},
                    "axial_load_n": {"type": "number", "description": "bearing_iso281: 轴向载荷 Fa (N，默认 0)"},
                    "rpm": {"type": "number", "description": "bearing_iso281: 转速 (rpm，默认 1500)"},
                    "target_hours": {"type": "number", "description": "bearing_iso281: 目标寿命小时数（默认 20000）"},
                    "reliability_pct": {"type": "number", "description": "bearing_iso281 / fatigue_goodman: 可靠度百分比（如 90 / 95 / 99）"},
                    "c_kn": {"type": "number", "description": "bearing_iso281: 可选自定义额定动载荷 C (kN)"},
                    "c0_kn": {"type": "number", "description": "bearing_iso281: 可选自定义额定静载荷 C0 (kN)"},
                    "sigma_max_mpa": {"type": "number", "description": "fatigue_goodman: 循环最大应力 (MPa)"},
                    "sigma_min_mpa": {"type": "number", "description": "fatigue_goodman: 循环最小应力 (MPa)"},
                    "sigma_a_mpa": {"type": "number", "description": "fatigue_goodman: 应力幅值 σ_a (MPa)"},
                    "sigma_m_mpa": {"type": "number", "description": "fatigue_goodman: 平均应力 σ_m (MPa)"},
                    "material": {"type": "string", "description": "fatigue_goodman / helical_spring: 材料牌号"},
                    "surface_finish": {"type": "string", "description": "fatigue_goodman: 表面工艺（ground / machined / hot_rolled / forged）"},
                    "diameter_mm": {"type": "number", "description": "fatigue_goodman: 截面等效直径 (mm，默认 20)"},
                    "load_type": {"type": "string", "description": "fatigue_goodman: 载荷类型（bending / axial / torsion）"},
                    "kt": {"type": "number", "description": "fatigue_goodman: 理论应力集中系数 Kt（默认 1.0）"},
                    "notch_radius_mm": {"type": "number", "description": "fatigue_goodman: 缺口/圆角半径 r (mm，用于 Neuber 系数 Kf)"},
                    "wire_d_mm": {"type": "number", "description": "helical_spring: 弹簧钢丝直径 d (mm)"},
                    "mean_d_mm": {"type": "number", "description": "helical_spring: 弹簧中径 D (mm)"},
                    "active_coils": {"type": "number", "description": "helical_spring: 有效圈数 Na"},
                    "free_length_mm": {"type": "number", "description": "helical_spring: 自由高度 L0 (mm)"},
                    "working_force_n": {"type": "number", "description": "helical_spring: 工作载荷 F (N)"},
                    "deflection_mm": {"type": "number", "description": "helical_spring: 工作压缩量 y (mm)"},
                },
            },
        },
        {
            "name": "analyze_wall_thickness",
            "description": (
                "纯开源零 COM 3D 射线全表面壁厚分析与 2×2 彩色热力图工具：对任意 .STEP/.STP 实体提取严格外法向三角网，"
                "执行向量化内射 Möller–Trumbore 壁厚采样与直角棱边过滤，精准定位前 5 处最薄壁 (x, y, z) 风险点与过厚热节占比，"
                "按 CNC / 注塑 / 压铸 / 3D 打印 / 钣金规范自动判定，并可输出高对比度 2×2 3D 壁厚热力图 PNG（红色=薄壁风险）。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的待分析 .step/.stp 路径"},
                    "process": {
                        "type": "string",
                        "enum": ["cnc_machining", "injection_molding", "die_casting", "fdm_3d_print", "sheet_metal"],
                        "description": "目标制造工艺（默认 cnc_machining）",
                    },
                    "min_wall_mm": {"type": "number", "description": "可选：自定义最小允许壁厚 (mm)"},
                    "max_wall_mm": {"type": "number", "description": "可选：自定义最大允许壁厚 (mm，用于注塑/压铸缩痕预警)"},
                    "render_heatmap_png": {"type": "boolean", "description": "是否渲染 2×2 彩色壁厚热力图 PNG（默认 true）"},
                    "out_dir": {"type": "string", "description": "可选：热力图输出目录（仅限 output/ 或授权工作区）"},
                },
            },
        },
        {
            "name": "run_assembly_fea_c3d10",
            "description": (
                "纯开源零 COM 多材料共形绑定装配体 3D C3D10 二阶有限元求解器：对 2~12 个贴合接触的 .STEP 组件执行 OpenCASCADE "
                "`occ.fragment` 生成共节点多区域 C3D10 网格（真实 C0 绑定接触，零罚刚度失真）+ 负雅可比保协调清零，"
                "支持不同零件分配独立材料（如 40Cr 钢轴 + 6061 铝座 + C360 黄铜衬套）、异种材料热膨胀失配热应力（delta_temp_c）、"
                "孔壁固支（fixed_bores）/多面固支/分布力/扭矩/压力与多材料一致质量模态，输出各零件独立应力与安全系数、最薄弱环节与 2×2 装配体云图 PNG。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["parts"],
                "properties": {
                    "assembly_name": {"type": "string", "description": "装配体仿真名称"},
                    "parts": {
                        "type": "array",
                        "description": "2~12 个贴合接触组件列表，每项含 id、step_path、material 及可选 pos_mm/rot_deg/e_mpa/nu/yield_mpa/cte_per_c",
                        "items": {
                            "type": "object",
                            "required": ["step_path"],
                            "properties": {
                                "id": {"type": "string"},
                                "step_path": {"type": "string"},
                                "material": {"type": "string"},
                                "pos_mm": {"type": "array", "items": {"type": "number"}},
                                "rot_deg": {"type": "array", "items": {"type": "number"}},
                                "e_mpa": {"type": "number"},
                                "nu": {"type": "number"},
                                "yield_mpa": {"type": "number"},
                                "density_kg_m3": {"type": "number"},
                                "cte_per_c": {"type": "number"},
                            },
                        },
                    },
                    "fixed_face": {"type": "string", "enum": ["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"]},
                    "fixed_faces": {"type": "array", "items": {"type": "string", "enum": ["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"]}},
                    "fixed_bores": {"type": "array", "items": {"type": "object"}},
                    "load_face": {"type": "string", "enum": ["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"]},
                    "load_vector_n": {"type": "array", "items": {"type": "number"}},
                    "torque_nm": {"type": "number"},
                    "torque_axis": {"type": "string", "enum": ["x", "y", "z"]},
                    "pressure_mpa": {"type": "number"},
                    "pressure_face": {"type": "string", "enum": ["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"]},
                    "pressure_region": {"type": "string", "enum": ["face", "internal_cavities", "radial_bore"]},
                    "delta_temp_c": {"type": "number", "description": "均匀温升 ΔT (°C)，自动按各组件不同 α_p 产生异种材料热失配应力"},
                    "n_modes": {"type": "integer", "description": "可选：计算前 k 阶装配体固有频率（0~5，默认 0）"},
                    "h_max_mm": {"type": "number"},
                    "max_dofs": {"type": "integer"},
                    "render_stress_png": {"type": "boolean"},
                    "render_interactive_html": {"type": "boolean", "description": "是否导出零 CDN 3D WebGL 交互式装配有限元应力与动态变形 HTML（默认 false）"},
                    "deform_scale": {"type": "number"},
                    "out_dir": {"type": "string"},
                },
            },
        },
        {
            "name": "recognize_step_features",
            "description": (
                "零 COM 外部 .STEP/.STP 自动特征识别（AFR）与多体装配体自动拆解器：对任意外来单件或多体装配体 STEP 执行解析 B-rep 拓扑扫描，"
                "自动识别并配对沉头孔（counterbore）、锪锥孔（countersink）、通孔/盲孔、自动聚类螺栓孔圆周阵列（PCD 分度圆直径/孔数/均布角）与直线孔阵、"
                "识别阶梯轴同轴外圆轴段尺寸表与圆角半径列表；多体 STEP 自动输出逐体尺寸/质心/两两接触与干涉矩阵，开启 split_bodies=true 时一键拆解导出各零件独立 .STEP 文件。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的待识别单件或多体 .step/.stp 路径"},
                    "split_bodies": {"type": "boolean", "description": "是否将多体 STEP 拆解导出为逐个独立 .step 文件（默认 false）"},
                    "contact_tol_mm": {"type": "number", "description": "多体贴合/近距判定容差 (mm，默认 0.25)"},
                    "out_dir": {"type": "string", "description": "可选：split_bodies=true 时的独立 STEP 输出目录（仅限 output/ 或授权工作区）"},
                },
            },
        },
        {
            "name": "analyze_mass_properties_and_urdf",
            "description": (
                "基于 OpenCASCADE 解析 B-rep（零三角网格误差）精确计算单件或多材料装配体的物理质量属性、完整 3×3 转动惯量张量（质心系与世界原点系）、"
                "主转动惯量 (I1/I2/I3)、右手主惯性轴四元数与回转半径，自动校验物理引擎正定性与三角不等式，并一键导出即粘即用的 ROS/Gazebo URDF <inertial>/<link> 与 MuJoCo MJCF <inertial> XML。纯开源零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "step_path": {"type": "string", "description": "单件/多体 .STEP/.STP 路径（与 components 二选一）"},
                    "material": {"type": "string", "description": "材料牌号（如 45 / 40Cr / Q235B / 304 / 6061 / 7075 / HT250 / C360 / POM / Ti6Al4V / PLA，默认 45）"},
                    "density_kg_m3": {"type": "number", "description": "可选：显式指定材料密度（kg/m³，覆盖材料牌号查表）"},
                    "components": {
                        "type": "array",
                        "description": "可选：多材料装配体组件列表（用 3D 平行轴定理精确合成总质心与总惯量张量）",
                        "items": {
                            "type": "object",
                            "required": ["step_path"],
                            "properties": {
                                "name": {"type": "string"},
                                "step_path": {"type": "string"},
                                "material": {"type": "string"},
                                "density_kg_m3": {"type": "number"},
                            },
                        },
                    },
                    "link_name": {"type": "string", "description": "URDF <link name='...'> 名称（可选）"},
                    "scale_to_meters": {"type": "number", "description": "长度换算到 SI 米的比例因子（默认 0.001 即 mm->m）"},
                },
            },
        },
        {
            "name": "annotate_step_pmi_gdt",
            "description": (
                "STEP AP242 语义 PMI 与 ISO 1101 / GB/T 1182 形位公差（GD&T）工程标注引擎：将 A/B/C 基准体系（DRF）与 12 类形位公差框格"
                "（平面度/圆度/圆柱度/垂直度/平行度/位置度/同轴度/跳动等）绑定至真实 .STEP B-rep 面，自动校验 ISO 1101 基准合规性与 MMC/LMC 补偿公差和实效边界（Virtual Condition），"
                "一键输出升级为 AP242 Schema 的带语义 PMI .step 文件、CMM 三坐标检测计划 JSON 与 3D PMI 工程标注图 PNG。纯开源零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的源 .STEP/.STP 路径"},
                    "datums": {
                        "type": "array",
                        "description": "基准体系列表，如 [{\"label\":\"A\",\"selector\":\"z_min\"},{\"label\":\"B\",\"selector\":\"largest_bore\"}]",
                        "items": {
                            "type": "object",
                            "required": ["label"],
                            "properties": {
                                "label": {"type": "string"},
                                "selector": {"type": "string"},
                                "face_tag": {"type": "integer"},
                            },
                        },
                    },
                    "callouts": {
                        "type": "array",
                        "description": "GD&T 公差框格列表（characteristic, tolerance_mm, selector/face_tag, datums, modifier=MMC|LMC|RFS, size_nominal_mm, size_plus_mm, size_minus_mm, feature_type=hole|shaft）",
                        "items": {"type": "object"},
                    },
                    "part_title": {"type": "string", "description": "零件标题（可选）"},
                    "render_pmi_png": {"type": "boolean", "description": "是否渲染 3D PMI 工程标注单 PNG（默认 true）"},
                    "out_dir": {"type": "string", "description": "输出目录（仅限 output/ 或授权工作区）"},
                },
            },
        },
        # --- Legacy Wave-3 Tools (100% Backward-Compatible) ---
        {
            "name": "check_instruction",
            "description": "对建模指令 JSON 做国标合规校验（GB/T 5277 通孔、6403.4 圆角系列、1800.2 公差、封闭尺寸链、工艺可行性），离线、不启动 SolidWorks。",
            "inputSchema": {
                "type": "object",
                "required": ["instruction"],
                "properties": {"instruction": {"type": "object", "description": "Schema v1/v2 建模指令"}},
            },
        },
        {
            "name": "build_part",
            "description": "按建模指令启动 SolidWorks 参数化建模，产出带特征树的原生 sldprt（重操作：需本机 SolidWorks；纯开源零 COM 请改用 occ_build_part）。",
            "inputSchema": {
                "type": "object",
                "required": ["instruction"],
                "properties": {
                    "instruction": {"type": "object", "description": "Schema v1/v2 建模指令"},
                    "out_dir": {"type": "string", "description": "输出目录（默认 output/）"},
                    "visible": {"type": "boolean", "description": "是否显示 SolidWorks 窗口（默认 true）"},
                },
            },
        },
        {
            "name": "edit_model",
            "description": "对已有 sldprt 做参数化增量编辑：读模型定义→应用 ops→国标校验→整树重建。dry_run=true 只预览校验结果。",
            "inputSchema": {
                "type": "object",
                "required": ["part_path", "ops"],
                "properties": {
                    "part_path": {"type": "string", "description": "已有 .sldprt 路径"},
                    "ops": {
                        "type": "array",
                        "description": "编辑操作数组（set/set_profile/set_hole/add_hole/remove_hole/set_fillet/add_fillet/remove_fillet/set_cut/add_cut/remove_cut）",
                    },
                    "dry_run": {"type": "boolean", "description": "只应用并校验，不重建（默认 false）"},
                },
            },
        },
        {
            "name": "ask_gb",
            "description": "国标知识库检索（GB/T 4458.4、6403.4、10609.1、1182、1800.2 及踩坑案例），返回条款级切片。",
            "inputSchema": {
                "type": "object",
                "required": ["question"],
                "properties": {
                    "question": {"type": "string"},
                    "top_k": {"type": "integer", "description": "返回条数（默认 3）"},
                },
            },
        },
    ]


# ---------------------------------------------------------------------------
# Pure Open-Source CAD / CAE Tool Implementations
# ---------------------------------------------------------------------------

def _tool_occ_validate_and_autofix(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_instr = args.get("instruction")
    if not isinstance(raw_instr, dict):
        return make_json_result({"ok": False, "error": "参数 instruction 必须是建模指令 JSON 对象"}, is_error=True)

    strict = bool(args.get("strict", True))
    fix_res = instruction_autofix.autofix_instruction(copy.deepcopy(raw_instr))
    fixed_instr = fix_res.get("instruction") if isinstance(fix_res, dict) and isinstance(fix_res.get("instruction"), dict) else copy.deepcopy(raw_instr)
    fixes = list(fix_res.get("fixes") or []) if isinstance(fix_res, dict) else []

    schema_ok = True
    schema_error = None
    try:
        schema.validate_instruction(fixed_instr, strict=strict)
    except Exception as exc:  # noqa: BLE001
        schema_ok = False
        schema_error = f"{type(exc).__name__}: {exc}"

    comp_ok = False
    comp_text = ""
    comp_issues: list[dict[str, Any]] = []
    try:
        comp = validate_compliance(fixed_instr)
        comp_ok = bool(comp.ok)
        comp_text = comp.format_text()
        for item in getattr(comp, "items", []) or []:
            comp_issues.append({
                "severity": getattr(item, "severity", "info"),
                "code": getattr(item, "code", ""),
                "message": getattr(item, "message", str(item)),
            })
    except Exception as exc:  # noqa: BLE001
        comp_text = f"国标合规校验跳过或失败：{exc}"

    overall_ok = schema_ok and comp_ok
    return make_json_result(
        {
            "ok": overall_ok,
            "engine": "aimr_occ_pure_oss",
            "sw_solver_calls": 0,
            "schema_ok": schema_ok,
            "schema_error": schema_error,
            "compliance_ok": comp_ok,
            "compliance_text": comp_text,
            "compliance_issues": comp_issues,
            "autofix_count": len(fixes),
            "autofix_log": fixes,
            "instruction": fixed_instr,
        },
        is_error=not schema_ok,
    )


def _tool_occ_build_part(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_instr = args.get("instruction")
    if not isinstance(raw_instr, dict):
        return make_json_result({"ok": False, "error": "参数 instruction 必须是建模指令 JSON 对象"}, is_error=True)

    autofix_enabled = bool(args.get("autofix", True))
    autofix_log: list[Any] = []
    instr = copy.deepcopy(raw_instr)
    if autofix_enabled:
        fix_res = instruction_autofix.autofix_instruction(instr)
        if isinstance(fix_res, dict) and isinstance(fix_res.get("instruction"), dict):
            instr = fix_res["instruction"]
            autofix_log = list(fix_res.get("fixes") or [])

    # Sandbox-resolve any op=='import_step' external STEP paths before invoking OpenCASCADE
    for feat in instr.get("features") or []:
        if isinstance(feat, dict) and str(feat.get("op") or "").strip().lower() == "import_step":
            raw_sp = str(feat.get("step_path") or "").strip()
            if raw_sp:
                safe_sp = resolve_safe_read_path(raw_sp, project_root=project_root, must_exist=True)
                feat["step_path"] = str(safe_sp)

    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/parts")
    report = occ_builder.build_part_occ(
        instr,
        out_dir=safe_out,
        project_root=project_root,
        requirements_text=args.get("requirements_text") or None,
        geometry_requirements=args.get("requirements") if isinstance(args.get("requirements"), dict) else None,
        min_wall_mm=float(args.get("min_wall_mm") or 0.0),
        min_floor_mm=float(args.get("min_floor_mm") or 0.0),
        param_overrides=args.get("param_overrides") if isinstance(args.get("param_overrides"), dict) else None,
    )

    compact = _summarize_mesh_report(report)
    if report.get("step") and not compact.get("step_path"):
        compact["step_path"] = report.get("step")
    if report.get("stl") and not compact.get("stl_path"):
        compact["stl_path"] = report.get("stl")
    if report.get("mesh_json") and not compact.get("mesh_path"):
        compact["mesh_path"] = report.get("mesh_json")
    if report.get("flat_dxf") and not compact.get("flat_dxf_path"):
        compact["flat_dxf_path"] = report.get("flat_dxf")
    compact["engine"] = "aimr_occ_pure_oss"
    compact["sw_solver_calls"] = 0
    compact["autofix_log"] = autofix_log
    acc = compact.get("acceptance")
    if isinstance(acc, dict) and not acc.get("passed", True):
        try:
            compact["acceptance_feedback"] = occ_acceptance.format_acceptance_feedback_for_ai(acc)
        except Exception:  # noqa: BLE001
            pass

    return make_json_result(compact, is_error=not bool(report.get("ok", True)))


def _tool_occ_measure_and_accept_step(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    step_path = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    if step_path.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{step_path.name}"}, is_error=True)

    has_req = any(
        args.get(k) is not None
        for k in ("requirements_text", "requirements", "instruction")
    ) or float(args.get("min_wall_mm") or 0.0) > 0 or float(args.get("min_floor_mm") or 0.0) > 0

    if has_req:
        acc = occ_acceptance.evaluate_step_acceptance(
            step_path,
            requirements_text=args.get("requirements_text") or None,
            requirements=args.get("requirements") if isinstance(args.get("requirements"), dict) else None,
            instruction=args.get("instruction") if isinstance(args.get("instruction"), dict) else None,
            min_wall_mm=float(args.get("min_wall_mm") or 0.0),
            min_floor_mm=float(args.get("min_floor_mm") or 0.0),
        )
        feedback = occ_acceptance.format_acceptance_feedback_for_ai(acc)
        return make_json_result(
            {
                "ok": bool(acc.get("passed")),
                "engine": "aimr_occ_pure_oss",
                "sw_solver_calls": 0,
                "step_path": str(step_path),
                "acceptance": acc,
                "feedback": feedback,
            },
            is_error=False,
        )

    measured = occ_acceptance.measure_step_geometry(step_path)
    return make_json_result(
        {
            "ok": True,
            "engine": "aimr_occ_pure_oss",
            "sw_solver_calls": 0,
            "step_path": str(step_path),
            "measured": measured,
        }
    )


def _tool_occ_assemble_and_check_clash(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    assembly_name = str(args.get("assembly_name") or "").strip()
    parts_raw = args.get("parts")
    if not assembly_name:
        return make_json_result({"ok": False, "error": "assembly_name 不能为空"}, is_error=True)
    if not isinstance(parts_raw, list) or len(parts_raw) < 1:
        return make_json_result({"ok": False, "error": "parts 必须是非空零件数组"}, is_error=True)

    sanitized_parts: list[dict[str, Any]] = []
    for item in parts_raw:
        if not isinstance(item, dict):
            return make_json_result({"ok": False, "error": "parts 数组元素必须是对象"}, is_error=True)
        entry = copy.deepcopy(item)
        if entry.get("step_path"):
            safe_p = resolve_safe_read_path(entry["step_path"], project_root=project_root, must_exist=True)
            entry["step_path"] = str(safe_p)
        sanitized_parts.append(entry)

    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/assemblies")
    report = occ_assembly.build_occ_assembly(
        assembly_name,
        sanitized_parts,
        check_interference=bool(args.get("check_interference", True)),
        auto_classify_threads=bool(args.get("auto_classify_threads", True)),
        threaded_mates=args.get("threaded_mates") if isinstance(args.get("threaded_mates"), list) else None,
        motion_joints=args.get("motion_joints") if isinstance(args.get("motion_joints"), list) else None,
        params=args.get("params") if isinstance(args.get("params"), dict) else None,
        param_overrides=args.get("param_overrides") if isinstance(args.get("param_overrides"), dict) else None,
        out_dir=safe_out,
        project_root=project_root,
    )

    compact = _summarize_mesh_report(report)
    if report.get("step") and not compact.get("step_path"):
        compact["step_path"] = report.get("step")
    if report.get("mesh_json") and not compact.get("mesh_path"):
        compact["mesh_path"] = report.get("mesh_json")
    compact["ok"] = bool(report.get("ok", True))
    compact["engine"] = "aimr_occ_pure_oss"
    compact["sw_solver_calls"] = 0
    return make_json_result(compact, is_error=not compact["ok"])


def _tool_vector_read_drawing(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    file_path_raw = args.get("file_path")
    content_b64 = args.get("content_base64")
    filename = str(args.get("filename") or "").strip()

    source: Path | bytes
    if file_path_raw:
        p = resolve_safe_read_path(file_path_raw, project_root=project_root, must_exist=True)
        if p.suffix.casefold() not in {".dxf", ".pdf"}:
            return make_json_result({"ok": False, "error": f"仅支持 .dxf 或 .pdf 矢量图纸：{p.name}"}, is_error=True)
        source = p
        if not filename:
            filename = p.name
    elif content_b64:
        if not filename:
            return make_json_result({"ok": False, "error": "使用 content_base64 时必须提供 filename（如 part.dxf 或 drawing.pdf）"}, is_error=True)
        if Path(filename).suffix.casefold() not in {".dxf", ".pdf"}:
            return make_json_result({"ok": False, "error": f"filename 须以 .dxf 或 .pdf 结尾：{filename}"}, is_error=True)
        raw_bytes = base64.b64decode(str(content_b64), validate=True)
        if len(raw_bytes) > _MAX_B64_BYTES:
            return make_json_result({"ok": False, "error": "文件体积超出 50 MB 上限"}, is_error=True)
        source = raw_bytes
    else:
        return make_json_result({"ok": False, "error": "必须提供 file_path 或 content_base64"}, is_error=True)

    page = max(1, int(args.get("page") or 1))
    crop = args.get("crop") if isinstance(args.get("crop"), dict) else None
    ir = vector_drawing_parser.extract_vector_drawing_ir(source, filename=filename, page=page, crop=crop)
    planner_text = vector_drawing_parser.format_vector_ir_for_planner(ir, max_chars=3500)

    reconstructed = None
    if bool(args.get("reconstruct", True)):
        reconstructed = vector_drawing_parser.reconstruct_instruction_from_vector_ir(
            ir,
            part_name=str(args.get("part_name") or "").strip(),
        )

    views = list(ir.get("views") or [])
    annotations = list(ir.get("annotations") or [])
    total_holes = sum(len(v.get("holes") or []) for v in views if isinstance(v, dict))
    total_pockets = sum(len(v.get("pockets") or []) for v in views if isinstance(v, dict))
    is_vec = bool(ir.get("is_vector_drawing"))

    return make_json_result(
        {
            "ok": True,
            "engine": str(ir.get("version") or "aimr.vector_drawing_ir.v1"),
            "sw_solver_calls": 0,
            "source_filename": filename,
            "ir_schema": ir.get("version"),
            "file_type": ir.get("file_type"),
            "is_vector_drawing": is_vec,
            "has_vector_geometry": is_vec,
            "unit": ir.get("unit"),
            "scale": ir.get("scale"),
            "scale_factor": ir.get("scale_factor"),
            "scale_source": ir.get("scale_source"),
            "aimr_export": bool(ir.get("aimr_export")),
            "counts": {
                "views": len(views),
                "holes": total_holes,
                "pockets": total_pockets,
                "annotations": len(annotations),
                "conflicts": len(ir.get("conflicts") or []),
            },
            "views": views,
            "annotations": annotations[:60],
            "title_block": ir.get("title_block"),
            "conflicts": ir.get("conflicts") or [],
            "planner_text": planner_text,
            "reconstructed": reconstructed,
        }
    )


def _tool_render_gb_drawing(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    mode = str(args.get("mode") or "part").strip().lower()
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/drawings")
    export_dxf = bool(args.get("export_dxf", True))
    render_png = bool(args.get("render_png_preview", False))

    if mode == "assembly":
        asm_name = str(args.get("part_name") or args.get("assembly_name") or "AIMR_Assembly").strip()
        asm_step = None
        if args.get("step_path"):
            asm_step = resolve_safe_read_path(args["step_path"], project_root=project_root, must_exist=True)
        asm_report = None
        if args.get("assembly_report_path"):
            asm_report = resolve_safe_read_path(args["assembly_report_path"], project_root=project_root, must_exist=True)
        receipt = production_drawing.render_assembly_drawing_pdf(
            assembly_name=asm_name,
            drawing_no=str(args.get("drawing_no") or "").strip(),
            assembly_id=str(args.get("assembly_id") or "").strip() or None,
            assembly_report_path=asm_report,
            assembly_step_path=asm_step,
            parts=args.get("parts") if isinstance(args.get("parts"), list) else None,
            export_dxf=export_dxf,
            out_dir=safe_out,
            render_png_preview=render_png,
            project_root=project_root,
        )
        return make_json_result(
            {
                "ok": True,
                "mode": "assembly",
                "engine": receipt.get("engine"),
                "sw_solver_calls": int(receipt.get("sw_solver_calls", 0)),
                "drawing_id": receipt.get("drawing_id"),
                "pdf_path": receipt.get("pdf_path"),
                "pdf_bytes": receipt.get("pdf_bytes"),
                "dxf_path": receipt.get("dxf_path"),
                "dxf_bytes": receipt.get("dxf_bytes"),
                "dxf_verification": receipt.get("dxf_verification"),
                "png_path": receipt.get("png_path"),
                "bom_count": int(
                    receipt.get("bom_row_count")
                    or len(receipt.get("bom_rows") or receipt.get("bom") or [])
                ),
                "total_part_instances": receipt.get("total_part_instances"),
                "balloon_count": receipt.get("balloon_count"),
                "layout": receipt.get("layout"),
            }
        )

    if mode != "part":
        return make_json_result({"ok": False, "error": f"不支持的 mode：{mode!r}（仅支持 part 或 assembly）"}, is_error=True)

    step_path = None
    if args.get("step_path"):
        step_path = resolve_safe_read_path(args["step_path"], project_root=project_root, must_exist=True)
    flat_dxf = None
    if args.get("flat_dxf_path"):
        flat_dxf = resolve_safe_read_path(args["flat_dxf_path"], project_root=project_root, must_exist=True)

    part_name = str(args.get("part_name") or (step_path.stem if step_path else "AIMR_Part")).strip()
    receipt = production_drawing.render_production_drawing_pdf(
        part_name=part_name,
        drawing_no=str(args.get("drawing_no") or "").strip(),
        material=str(args.get("material") or "").strip(),
        material_source=str(args.get("material_source") or "").strip(),
        confirmed_by=str(args.get("confirmed_by") or "").strip(),
        step_path=step_path,
        flat_dxf_path=flat_dxf,
        instruction=args.get("instruction") if isinstance(args.get("instruction"), dict) else None,
        include_section_view=bool(args.get("include_section_view", True)),
        export_dxf=export_dxf,
        out_dir=safe_out,
        render_png_preview=render_png,
        project_root=project_root,
    )
    return make_json_result(
        {
            "ok": True,
            "mode": "part",
            "engine": receipt.get("engine"),
            "sw_solver_calls": int(receipt.get("sw_solver_calls", 0)),
            "drawing_id": receipt.get("drawing_id"),
            "pdf_path": receipt.get("pdf_path"),
            "pdf_bytes": receipt.get("pdf_bytes"),
            "dxf_path": receipt.get("dxf_path"),
            "dxf_bytes": receipt.get("dxf_bytes"),
            "dxf_verification": receipt.get("dxf_verification"),
            "section_view": receipt.get("section_view"),
            "png_path": receipt.get("png_path"),
            "layout": receipt.get("layout"),
            "page_count": receipt.get("page_count", 1),
            "png_pages": receipt.get("png_pages", []),
            "manufacturing_confirmation": receipt.get("manufacturing_confirmation"),
            "drawing_completeness": receipt.get("drawing_completeness"),
        }
    )


def _tool_dfm_audit_part(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    step_raw = args.get("step_path")
    instr = args.get("instruction") if isinstance(args.get("instruction"), dict) else None
    if not step_raw and not instr:
        return make_json_result({"ok": False, "error": "至少需要提供 step_path 或 instruction 之一"}, is_error=True)

    raw_process = str(args.get("process") or "cnc_machining").strip()
    process = dfm_audit.normalize_process_name(raw_process)
    if process not in dfm_audit.PROCESS_CATALOG:
        return make_json_result(
            {
                "ok": False,
                "error": f"不支持的 DFM 工艺类型：{raw_process!r}",
                "supported_processes": list(dfm_audit.PROCESS_CATALOG.keys()),
                "supported_aliases": sorted(dfm_audit.PROCESS_ALIASES.keys()),
            },
            is_error=True,
        )
    material = str(args.get("material") or "").strip() or None
    pull_axis = str(args.get("pull_axis") or "Z").strip().upper()

    result: dict[str, Any] = {
        "ok": True,
        "engine": "aimr_dfm_pure_oss",
        "sw_solver_calls": 0,
        "process": process,
        "material": material,
    }
    if raw_process.strip().lower() != process:
        result["requested_process"] = raw_process
    if step_raw:
        sp = resolve_safe_read_path(step_raw, project_root=project_root, must_exist=True)
        brep_res = dfm_audit.audit_step_brep_dfm(sp, process=process, material=material or "Q235", pull_axis=pull_axis)
        result["step_path"] = str(sp)
        result["brep_dfm"] = brep_res
    if instr:
        instr_res = dfm_audit.audit_instruction_dfm(instr, process=process, material=material)
        result["instruction_dfm"] = instr_res

    return make_json_result(result)


def _tool_import_external_step(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    filename = str(args.get("filename") or "").strip()
    if not filename:
        return make_json_result({"ok": False, "error": "filename 不能为空（需以 .step 或 .stp 结尾）"}, is_error=True)

    data: bytes
    if args.get("content_base64"):
        data = base64.b64decode(str(args["content_base64"]), validate=True)
    elif args.get("step_text") is not None:
        data = str(args["step_text"]).encode("utf-8")
    elif args.get("source_path"):
        src = resolve_safe_read_path(args["source_path"], project_root=project_root, must_exist=True)
        data = src.read_bytes()
    else:
        return make_json_result({"ok": False, "error": "必须提供 content_base64、step_text 或 source_path 之一"}, is_error=True)

    if len(data) > _MAX_B64_BYTES:
        return make_json_result({"ok": False, "error": "STEP 文件体积超出 50 MB 上限"}, is_error=True)

    imported = step_importer.import_external_step_bytes(filename, data, project_root=project_root)
    compact = _summarize_mesh_report(imported)
    if isinstance(imported.get("mesh"), dict):
        compact["mesh_summary"] = {
            k: v
            for k, v in imported["mesh"].items()
            if k in ("bounds_mm", "bbox_mm", "triangle_count", "edge_segment_count")
        }
    compact["ok"] = True
    compact["engine"] = "aimr_occ_pure_oss"
    compact["sw_solver_calls"] = 0
    return make_json_result(compact)


def _tool_generate_cots_standard_part(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    family = str(args.get("family") or "").strip()
    spec = str(args.get("spec") or "").strip()
    if not spec and family.lower() in {"spur_gear", "gear", "helical_gear", "bevel_gear"} and args.get("module_mm") is not None and args.get("teeth") is not None:
        spec = f"m{float(args['module_mm']):g}z{int(args['teeth'])}"
    if not family or not spec:
        return make_json_result({"ok": False, "error": "family 和 spec 均为必填项"}, is_error=True)

    generated = cots_standard_parts.generate_cots_part(
        family,
        spec,
        length_mm=float(args["length_mm"]) if args.get("length_mm") is not None else None,
        grade=str(args["grade"]).strip() if args.get("grade") else None,
        key_form=str(args.get("key_form") or "A").strip().upper(),
        shaft_d_mm=float(args["shaft_d_mm"]) if args.get("shaft_d_mm") is not None else None,
        module_mm=float(args["module_mm"]) if args.get("module_mm") is not None else None,
        teeth=int(args["teeth"]) if args.get("teeth") is not None else None,
        face_width_mm=float(args["face_width_mm"]) if args.get("face_width_mm") is not None else None,
        bore_d_mm=float(args["bore_d_mm"]) if args.get("bore_d_mm") is not None else None,
        pressure_angle_deg=float(args.get("pressure_angle_deg") or 20.0),
        keyway=bool(args.get("keyway", False)),
        helix_angle_deg=float(args["helix_angle_deg"]) if args.get("helix_angle_deg") is not None else None,
        hand=str(args["hand"]).strip() if args.get("hand") else None,
        mate_teeth=int(args["mate_teeth"]) if args.get("mate_teeth") is not None else None,
        coupling_type=str(args["coupling_type"]).strip() if args.get("coupling_type") else None,
    )

    out: dict[str, Any] = {
        "ok": True,
        "engine": "aimr_cots_pure_oss",
        "sw_solver_calls": 0,
        "part": generated,
    }
    if bool(args.get("build_step", False)):
        instr = generated.get("instruction_v2") or generated.get("instruction")
        if not isinstance(instr, dict):
            return make_json_result({"ok": False, "error": "该标准件记录未包含可构建指令"}, is_error=True)
        safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/cots")
        built = occ_builder.build_part_occ(instr, out_dir=safe_out, project_root=project_root)
        b_compact = _summarize_mesh_report(built)
        if built.get("step") and not b_compact.get("step_path"):
            b_compact["step_path"] = built.get("step")
        if built.get("stl") and not b_compact.get("stl_path"):
            b_compact["stl_path"] = built.get("stl")
        if built.get("mesh_json") and not b_compact.get("mesh_path"):
            b_compact["mesh_path"] = built.get("mesh_json")
        out["build"] = b_compact

    return make_json_result(out)


def _tool_build_factory_release_pack(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    project_name = str(args.get("project_name") or "").strip()
    if not project_name:
        return make_json_result({"ok": False, "error": "project_name 不能为空"}, is_error=True)

    artifact_paths_in = args.get("artifact_paths") or []
    if not isinstance(artifact_paths_in, list):
        return make_json_result({"ok": False, "error": "artifact_paths 必须是路径数组"}, is_error=True)
    safe_artifacts = [
        resolve_safe_read_path(p, project_root=project_root, must_exist=True)
        for p in artifact_paths_in
    ]

    custom_parts_in = args.get("custom_parts")
    safe_custom_parts = None
    if isinstance(custom_parts_in, list):
        safe_custom_parts = []
        for item in custom_parts_in:
            if not isinstance(item, dict):
                continue
            row = copy.deepcopy(item)
            for pk in ("step_path", "dxf_path", "pdf_path"):
                if row.get(pk):
                    row[pk] = str(resolve_safe_read_path(row[pk], project_root=project_root, must_exist=True))
            safe_custom_parts.append(row)

    dfm_process = str(args.get("dfm_process") or "cnc_machining").strip()
    if dfm_process == "cnc_milling":
        dfm_process = "cnc_machining"

    pkg = factory_release_pack.build_factory_release_package(
        project_name=project_name,
        revision=str(args.get("revision") or "Rev.A").strip(),
        designer=str(args.get("designer") or "AIMR-MCP-v2").strip(),
        custom_parts=safe_custom_parts,
        artifact_paths=safe_artifacts or None,
        dfm_process=dfm_process,
        auto_generate_drawings=bool(args.get("auto_generate_drawings", True)),
        include_drawing_dxf=bool(args.get("include_drawing_dxf", True)),
        include_assembly_drawing=bool(args.get("include_assembly_drawing", False)),
        project_root=project_root,
    )
    zip_path = pkg.get("zip_path")
    verification = (
        factory_release_pack.verify_release_package_zip(zip_path, project_root=project_root)
        if zip_path
        else None
    )
    return make_json_result(
        {
            "ok": bool(zip_path) and bool((verification or {}).get("ok", False)),
            "engine": "aimr_factory_release_pack",
            "sw_solver_calls": 0,
            "package_id": pkg.get("package_id"),
            "zip_path": zip_path,
            "zip_bytes": pkg.get("zip_bytes"),
            "zip_sha256": pkg.get("zip_sha256"),
            "file_count": pkg.get("file_count"),
            "bom_count": len(pkg.get("bom") or []),
            "verification": verification,
        }
    )


def _select_face_nodes(nodes, face: str, *, exclude_indices=None):
    import numpy as np

    axis_map = {"x": 0, "y": 1, "z": 2}
    axis = axis_map[face[0]]
    is_min = face.endswith("_min")
    coords = nodes[:, axis]
    c_min = float(np.min(coords))
    c_max = float(np.max(coords))
    span = max(c_max - c_min, 1e-6)
    target = c_min if is_min else c_max
    tol = max(0.02 * span, 0.25)

    mask = np.abs(coords - target) <= tol
    if exclude_indices is not None and len(exclude_indices) > 0:
        excl_mask = np.zeros(len(nodes), dtype=bool)
        excl_mask[exclude_indices] = True
        mask = mask & (~excl_mask)

    idx = np.flatnonzero(mask)
    if len(idx) < 4:
        score = np.abs(coords - target)
        if exclude_indices is not None and len(exclude_indices) > 0:
            score = score.copy()
            score[exclude_indices] = np.inf
        order = np.argsort(score)
        valid_order = order[np.isfinite(score[order])]
        idx = valid_order[: max(4, min(12, len(valid_order)))]
    return idx


def _tool_run_fea_c3d10(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    rt = workbench_fea_engine.check_fea_runtime()
    if not rt.get("available"):
        return make_json_result(
            {
                "ok": False,
                "engine": "aimr_fea_c3d10_pure_oss",
                "sw_solver_calls": 0,
                "error": "纯开源 3D FEA 运行时未就绪（需要 numpy / scipy / gmsh）",
                "runtime": rt,
            },
            is_error=True,
        )

    import numpy as np

    geom_path = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    if geom_path.suffix.casefold() not in {".step", ".stp", ".stl"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP/.STL 几何文件：{geom_path.name}"}, is_error=True)

    fixed_faces_raw = args.get("fixed_faces")
    fixed_bores_raw = args.get("fixed_bores")
    has_fixed_faces_list = isinstance(fixed_faces_raw, list) and len(fixed_faces_raw) > 0
    has_fixed_bores = isinstance(fixed_bores_raw, list) and len(fixed_bores_raw) > 0

    fixed_face_explicit = args.get("fixed_face") is not None
    fixed_face = str(args.get("fixed_face") or "x_min").strip().lower()
    load_face = str(args.get("load_face") or "x_max").strip().lower()
    if fixed_face not in _VALID_FEA_FACES:
        return make_json_result({"ok": False, "error": f"无效 fixed_face：{fixed_face!r}"}, is_error=True)
    if load_face not in _VALID_FEA_FACES:
        return make_json_result({"ok": False, "error": f"无效 load_face：{load_face!r}"}, is_error=True)

    fixed_faces: list[str] = []
    if has_fixed_faces_list:
        for ff in fixed_faces_raw:
            ff_s = str(ff).strip().lower()
            if ff_s not in _VALID_FEA_FACES:
                return make_json_result({"ok": False, "error": f"fixed_faces 包含无效面：{ff!r}"}, is_error=True)
            if ff_s not in fixed_faces:
                fixed_faces.append(ff_s)
    if fixed_face_explicit or (not has_fixed_faces_list and not has_fixed_bores):
        if fixed_face not in fixed_faces:
            fixed_faces.append(fixed_face)

    fixed_bores: list[dict[str, Any]] = []
    if has_fixed_bores:
        for bi, bspec in enumerate(fixed_bores_raw):
            if not isinstance(bspec, dict):
                return make_json_result({"ok": False, "error": f"fixed_bores[{bi}] 必须为对象"}, is_error=True)
            b_ax = str(bspec.get("axis") or "z").strip().lower()
            if b_ax not in {"x", "y", "z"}:
                return make_json_result({"ok": False, "error": f"fixed_bores[{bi}].axis 仅支持 x/y/z"}, is_error=True)
            b_ctr = bspec.get("center")
            if not isinstance(b_ctr, (list, tuple)) or len(b_ctr) != 3:
                return make_json_result({"ok": False, "error": f"fixed_bores[{bi}].center 必须为 [x, y, z]"}, is_error=True)
            b_rad = float(bspec.get("radius_mm") or 0.0)
            if not math.isfinite(b_rad) or b_rad <= 0.0:
                return make_json_result({"ok": False, "error": f"fixed_bores[{bi}].radius_mm 必须为正数"}, is_error=True)
            fixed_bores.append({
                "axis": b_ax,
                "center": [float(v) for v in b_ctr],
                "radius_mm": b_rad,
                "tol_mm": float(bspec["tol_mm"]) if bspec.get("tol_mm") is not None else None,
                "axial_range_mm": tuple(float(v) for v in bspec["axial_range_mm"]) if isinstance(bspec.get("axial_range_mm"), (list, tuple)) and len(bspec["axial_range_mm"]) == 2 else None,
            })

    pressure_raw = args.get("pressure_mpa")
    pressure_mpa = float(pressure_raw) if pressure_raw is not None else 0.0
    if not math.isfinite(pressure_mpa):
        return make_json_result({"ok": False, "error": "pressure_mpa 必须为有限数值"}, is_error=True)
    has_pressure = abs(pressure_mpa) > 1e-12

    torque_raw = args.get("torque_nm")
    torque_nm = float(torque_raw) if torque_raw is not None else 0.0
    if not math.isfinite(torque_nm):
        return make_json_result({"ok": False, "error": "torque_nm 必须为有限数值"}, is_error=True)
    has_torque = abs(torque_nm) > 1e-12
    torque_axis_str = str(args.get("torque_axis") or load_face.split("_")[0]).strip().lower()
    if torque_axis_str not in {"x", "y", "z"}:
        return make_json_result({"ok": False, "error": f"无效 torque_axis：{torque_axis_str!r}（仅支持 x / y / z）"}, is_error=True)
    torque_origin_raw = args.get("torque_origin")
    torque_origin: list[float] | None = None
    if torque_origin_raw is not None:
        if not isinstance(torque_origin_raw, (list, tuple)) or len(torque_origin_raw) != 3:
            return make_json_result({"ok": False, "error": "torque_origin 必须为长度 3 的数组 [x, y, z]"}, is_error=True)
        torque_origin = [float(v) for v in torque_origin_raw]

    delta_temp_raw = args.get("delta_temp_c")
    delta_temp_c = float(delta_temp_raw) if delta_temp_raw is not None else 0.0
    if not math.isfinite(delta_temp_c):
        return make_json_result({"ok": False, "error": "delta_temp_c 必须为有限数值"}, is_error=True)
    has_thermal = abs(delta_temp_c) > 1e-12

    pressure_region = str(args.get("pressure_region") or "face").strip().lower()
    if pressure_region not in {"face", "internal_cavities", "radial_bore"}:
        return make_json_result(
            {"ok": False, "error": f"无效 pressure_region：{pressure_region!r}（支持 face / internal_cavities / radial_bore）"},
            is_error=True,
        )
    pressure_face = str(args.get("pressure_face") or load_face).strip().lower()
    if pressure_face not in _VALID_FEA_FACES:
        return make_json_result({"ok": False, "error": f"无效 pressure_face：{pressure_face!r}"}, is_error=True)
    bore_axis = str(args.get("bore_axis") or "z").strip().lower()
    if bore_axis not in {"x", "y", "z"}:
        return make_json_result({"ok": False, "error": f"无效 bore_axis：{bore_axis!r}（仅支持 x / y / z）"}, is_error=True)
    bore_center_raw = args.get("bore_center")
    bore_center: list[float] | None = None
    if bore_center_raw is not None:
        if not isinstance(bore_center_raw, (list, tuple)) or len(bore_center_raw) != 3:
            return make_json_result({"ok": False, "error": "bore_center 必须是长度为 3 的数值数组 [x, y, z]"}, is_error=True)
        bore_center = [float(v) for v in bore_center_raw]
        if not all(math.isfinite(v) for v in bore_center):
            return make_json_result({"ok": False, "error": "bore_center 包含非有限数值"}, is_error=True)
    bore_radius_mm = float(args["bore_radius_mm"]) if args.get("bore_radius_mm") is not None else None
    if bore_radius_mm is not None and (not math.isfinite(bore_radius_mm) or bore_radius_mm <= 0.0):
        return make_json_result({"ok": False, "error": "bore_radius_mm 必须为正数"}, is_error=True)

    has_alt_load = has_pressure or has_torque or has_thermal
    if "load_vector_n" in args and args["load_vector_n"] is not None:
        load_raw = args["load_vector_n"]
    else:
        load_raw = [0.0, 0.0, 0.0] if has_alt_load else [0.0, 0.0, -500.0]
    if not isinstance(load_raw, (list, tuple)) or len(load_raw) != 3:
        return make_json_result({"ok": False, "error": "load_vector_n 必须是长度为 3 的数值数组 [Fx, Fy, Fz]"}, is_error=True)
    load_vec = np.array([float(load_raw[0]), float(load_raw[1]), float(load_raw[2])], dtype=np.float64)
    if not np.all(np.isfinite(load_vec)):
        return make_json_result({"ok": False, "error": "load_vector_n 包含非有限数值"}, is_error=True)
    has_force_vec = float(np.linalg.norm(load_vec)) > 1e-9

    if (has_force_vec or has_torque or (not has_alt_load)) and (load_face in fixed_faces):
        return make_json_result({"ok": False, "error": "fixed_face/fixed_faces 与 load_face 不能为同一个面"}, is_error=True)
    if has_pressure and pressure_region == "face" and (pressure_face in fixed_faces):
        return make_json_result({"ok": False, "error": "pressure_face 与 fixed_face/fixed_faces 不能为同一个面"}, is_error=True)

    n_modes = max(0, min(5, int(args.get("n_modes", 1))))
    if not has_force_vec and not has_alt_load and n_modes == 0:
        return make_json_result(
            {"ok": False, "error": "静力学载荷为零时，请设置非零 load_vector_n、torque_nm、pressure_mpa、delta_temp_c 或 n_modes >= 1"},
            is_error=True,
        )

    mat = _resolve_fea_material(
        args.get("material"),
        e_mpa=float(args["e_mpa"]) if args.get("e_mpa") is not None else None,
        nu=float(args["nu"]) if args.get("nu") is not None else None,
        yield_mpa=float(args["yield_mpa"]) if args.get("yield_mpa") is not None else None,
        density_kg_m3=float(args["density_kg_m3"]) if args.get("density_kg_m3") is not None else None,
        cte_per_c=float(args["cte_per_c"]) if args.get("cte_per_c") is not None else None,
    )

    render_stress_png = bool(args.get("render_stress_png", False))
    verify_convergence = bool(args.get("verify_convergence", False))
    deform_scale = float(args["deform_scale"]) if args.get("deform_scale") is not None else None

    max_dofs = max(3000, min(_MAX_FEA_DOFS_HARD_CAP, int(args.get("max_dofs") or 24000)))
    if args.get("h_max_mm") is not None:
        h_max = max(0.5, float(args["h_max_mm"]))
    else:
        if geom_path.suffix.casefold() in {".step", ".stp"}:
            m = occ_acceptance.measure_step_geometry(geom_path)
            dims = [float(x) for x in (m.get("dims_mm") or m.get("size_mm") or [40.0, 40.0, 40.0])]
        else:
            dims = [40.0, 40.0, 40.0]
        diag = math.sqrt(sum(d * d for d in dims))
        min_d = max(min(dims), 1.0)
        h_max = round(max(min_d / 2.2, diag / 12.0, 2.0), 3)

    def _mesh_and_solve(h_target: float, *, want_surf: bool, run_modes: int) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None, np.ndarray, np.ndarray, float]:
        mesh_loc = None
        h_cur = float(h_target)
        curvature_schedule = (12, 10, 8, 0)
        last_err: Exception | None = None
        for attempt, curv_pts in enumerate(curvature_schedule):
            try:
                mesh_loc = workbench_fea_engine.mesh_geometry_in_memory(
                    geom_path,
                    h_max_mm=h_cur,
                    extract_surface_tris=want_surf,
                    curvature_pts=curv_pts,
                )
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                if attempt < len(curvature_schedule) - 1:
                    h_cur = round(h_cur * 1.15, 3)
                    continue
                raise
            dofs_est = 3 * int(mesh_loc["nodes"].shape[0])
            if dofs_est <= max_dofs:
                break
            scale = ((dofs_est / float(max_dofs)) ** (1.0 / 3.0)) * 1.18
            h_cur = round(h_cur * max(scale, 1.25), 3)
            if attempt == len(curvature_schedule) - 1:
                raise RuntimeError(f"网格自由度 {dofs_est} 仍超出保护上限 {max_dofs}，请增大 h_max_mm 或 max_dofs")
        if mesh_loc is None and last_err is not None:
            raise last_err
        assert mesh_loc is not None
        nodes_l = mesh_loc["nodes"]
        tets_l = mesh_loc["tets"]
        surf_l = mesh_loc.get("surface_tris")

        fixed_parts: list[np.ndarray] = []
        for ff_name in fixed_faces:
            fixed_parts.append(_select_face_nodes(nodes_l, ff_name))
        for bspec in fixed_bores:
            bn = workbench_fea_engine.select_bore_wall_nodes(
                nodes_l,
                tets_l,
                axis=bspec["axis"],
                center=bspec["center"],
                radius_mm=bspec["radius_mm"],
                tol_mm=bspec["tol_mm"],
                axial_range_mm=bspec["axial_range_mm"],
            )
            if len(bn) < 3:
                raise ValueError(
                    f"fixed_bores 未匹配到足够孔壁节点（axis={bspec['axis']}, center={bspec['center']}, R={bspec['radius_mm']} mm，仅命中 {len(bn)} 个节点）"
                )
            fixed_parts.append(bn)
        fixed_l = np.unique(np.concatenate(fixed_parts)) if fixed_parts else np.array([], dtype=np.int64)

        need_load_face = has_force_vec or has_torque or (not has_alt_load)
        load_l = _select_face_nodes(nodes_l, load_face, exclude_indices=fixed_l) if need_load_face else np.array([], dtype=np.int64)

        fvec_l = np.zeros(3 * len(nodes_l), dtype=np.float64)
        if len(load_l) > 0 and has_force_vec:
            fvec_l = fvec_l + workbench_fea_engine._apply_distributed_force(
                nodes_l,
                load_l,
                (float(load_vec[0]), float(load_vec[1]), float(load_vec[2])),
                surface_tris=surf_l,
            )
        if len(load_l) > 0 and has_torque:
            t_orig = tuple(torque_origin) if torque_origin is not None else tuple(float(v) for v in np.mean(nodes_l[load_l], axis=0))
            t_ax_map = {"x": (1.0, 0.0, 0.0), "y": (0.0, 1.0, 0.0), "z": (0.0, 0.0, 1.0)}
            fvec_l = fvec_l + workbench_fea_engine._apply_distributed_torque(
                nodes_l,
                load_l,
                torque_nm,
                t_orig,
                t_ax_map[torque_axis_str],
                surface_tris=surf_l,
            )

        p_meta_l: dict[str, Any] | None = None
        if has_pressure:
            p_fvec, p_meta_l = workbench_fea_engine.apply_surface_pressure(
                nodes_l,
                tets_l,
                pressure_mpa,
                pressure_region=pressure_region,
                pressure_face=pressure_face,
                bore_axis=bore_axis,
                bore_center=bore_center,
                bore_radius_mm=bore_radius_mm,
                fixed_nodes=fixed_l,
            )
            fvec_l = fvec_l + p_fvec

        solved_l = workbench_fea_engine.solve_tet10_elasticity(
            nodes_l,
            tets_l,
            e_mpa=float(mat["E_mpa"]),
            nu=float(mat["nu"]),
            fixed_nodes=fixed_l,
            force_vec=fvec_l,
            density_kg_m3=float(mat["density_kg_m3"]) if run_modes > 0 else None,
            n_modes=run_modes,
            delta_temp_c=delta_temp_c,
            cte_per_c=float(mat["cte_per_c"]),
        )
        return mesh_loc, solved_l, p_meta_l, fixed_l, load_l, h_cur

    try:
        mesh, solved, pressure_meta, fixed_nodes, load_nodes, h_max = _mesh_and_solve(
            h_max, want_surf=(render_stress_png or has_torque or has_force_vec), run_modes=n_modes
        )
    except (ValueError, RuntimeError) as exc:
        return make_json_result(
            {
                "ok": False,
                "engine": "aimr_fea_c3d10_pure_oss",
                "sw_solver_calls": 0,
                "error": str(exc),
            },
            is_error=True,
        )

    convergence_meta: dict[str, Any] | None = None
    if verify_convergence:
        try:
            h_coarse = round(h_max * 1.38, 3)
            _m_c, s_c, _pm_c, _fn_c, _ln_c, h_c_used = _mesh_and_solve(h_coarse, want_surf=False, run_modes=0)
            d_fine = float(solved.get("max_displacement_exact_mm") or 0.0)
            d_coarse = float(s_c.get("max_displacement_exact_mm") or 0.0)
            vm_fine = float(solved.get("engineering_vm_exact_mpa") or 0.0)
            vm_coarse = float(s_c.get("engineering_vm_exact_mpa") or 0.0)
            d_pct = abs(d_fine - d_coarse) / max(abs(d_fine), 1e-9) * 100.0 if max(abs(d_fine), abs(d_coarse)) > 1e-9 else 0.0
            vm_pct = abs(vm_fine - vm_coarse) / max(abs(vm_fine), 1e-6) * 100.0 if max(abs(vm_fine), abs(vm_coarse)) > 1e-6 else 0.0
            eq_ok = float(solved.get("equilibrium_rel_err") or 1.0) <= workbench_fea_engine.EQUILIBRIUM_TOL
            conv_ok = (d_pct <= 2.0) and (vm_pct <= 2.0) and eq_ok and int(solved["dofs"]) > int(s_c["dofs"])
            convergence_meta = {
                "coarse_h_max_mm": h_c_used,
                "coarse_dofs": int(s_c["dofs"]),
                "coarse_max_disp_mm": round(d_coarse, 5),
                "coarse_eng_vm_mpa": round(vm_coarse, 3),
                "fine_h_max_mm": h_max,
                "fine_dofs": int(solved["dofs"]),
                "disp_delta_pct": round(d_pct, 2),
                "vm_delta_pct": round(vm_pct, 2),
                "mesh_converged": bool(conv_ok),
            }
        except Exception as exc:  # noqa: BLE001
            convergence_meta = {"mesh_converged": False, "error": str(exc)}

    eng_vm = float(solved.get("engineering_vm_mpa") or 0.0)
    yield_mpa = float(mat["yield_mpa"])
    safety_factor = round(yield_mpa / eng_vm, 3) if eng_vm > 1e-6 else None

    stress_png_path: str | None = None
    interactive_html_path: str | None = None
    render_interactive_html = bool(args.get("render_interactive_html", False))
    if (render_stress_png or render_interactive_html) and mesh.get("surface_tris") is not None and len(mesh["surface_tris"]) > 0:
        if args.get("out_dir"):
            out_dir_p = resolve_safe_out_dir(args["out_dir"], project_root=project_root, default_subdir="mcp_runs/fea_reports")
        else:
            out_dir_p = geom_path.parent
        f1_hz = None
        if isinstance(solved.get("modal_analysis"), dict):
            f1_hz = solved["modal_analysis"].get("first_natural_freq_hz")
        load_tags: list[str] = []
        if has_force_vec:
            load_tags.append(f"F={np.linalg.norm(load_vec):.0f}N")
        if has_torque:
            load_tags.append(f"T={torque_nm:g}N·m")
        if has_pressure:
            load_tags.append(f"P={pressure_mpa:g}MPa")
        if has_thermal:
            load_tags.append(f"ΔT={delta_temp_c:+g}°C")
        title_str = f"{geom_path.stem} — C3D10 FEA ({mat['material_id']} · {' + '.join(load_tags) or 'Modal'})"
        if render_stress_png:
            out_png = out_dir_p / f"{geom_path.stem}_fea_stress_3d.png"
            workbench_fea_engine.render_fea_stress_views(
                mesh["nodes"],
                mesh["surface_tris"],
                solved["_node_vm"],
                out_png,
                title=title_str,
                yield_mpa=yield_mpa,
                eng_vm_mpa=eng_vm,
                max_disp_mm=float(solved.get("max_displacement_exact_mm") or 0.0),
                safety_factor=float(safety_factor or 0.0),
                mesh_converged=(convergence_meta["mesh_converged"] if convergence_meta is not None else None),
                first_freq_hz=f1_hz,
                u_xyz=solved.get("_u_xyz"),
                deform_scale=deform_scale,
            )
            stress_png_path = str(out_png)
        if render_interactive_html:
            out_html = out_dir_p / f"{geom_path.stem}_fea_3d_interactive.html"
            occ_html_viewer.export_fea_interactive_html(
                mesh["nodes"],
                mesh["surface_tris"],
                solved["_node_vm"],
                out_html,
                u_xyz=solved.get("_u_xyz"),
                title=title_str,
                yield_mpa=yield_mpa,
                eng_vm_mpa=eng_vm,
                max_disp_mm=float(solved.get("max_displacement_exact_mm") or 0.0),
                safety_factor=float(safety_factor or 0.0),
                first_freq_hz=f1_hz,
                deform_scale=deform_scale,
            )
            interactive_html_path = str(out_html)

    compact = {k: v for k, v in solved.items() if not k.startswith("_")}
    bc_payload: dict[str, Any] = {
        "fixed_face": fixed_faces[0] if len(fixed_faces) == 1 and not fixed_bores else None,
        "fixed_faces": fixed_faces,
        "fixed_bores": fixed_bores,
        "fixed_node_count": int(len(fixed_nodes)),
        "load_face": load_face if (has_force_vec or has_torque or not has_alt_load) else None,
        "load_node_count": int(len(load_nodes)),
        "load_vector_n": [round(float(x), 3) for x in load_vec],
    }
    if has_torque:
        bc_payload["torque_load"] = {
            "torque_nm": round(torque_nm, 3),
            "torque_axis": torque_axis_str,
            "torque_origin": torque_origin,
        }
    if has_thermal:
        bc_payload["thermal_load"] = {
            "delta_temp_c": round(delta_temp_c, 3),
            "cte_per_c": float(mat["cte_per_c"]),
        }
    if pressure_meta is not None:
        bc_payload["pressure_load"] = pressure_meta
    return make_json_result(
        {
            "ok": True,
            "engine": "aimr_fea_c3d10_pure_oss",
            "sw_solver_calls": 0,
            "step_path": str(geom_path),
            "h_max_mm": h_max,
            "material": mat,
            "boundary_conditions": bc_payload,
            "pressure_load": pressure_meta,
            "safety_factor": safety_factor,
            "yield_mpa": yield_mpa,
            "strength_pass": (safety_factor is None) or (safety_factor >= 1.5),
            "high_order_untangle": mesh.get("high_order_untangle"),
            "convergence": convergence_meta,
            "stress_png_path": stress_png_path,
            "interactive_html_path": interactive_html_path,
            "results": compact,
        }
    )


def _tool_occ_inspect_step_topology(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    sp = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    topo = occ_direct_edit.inspect_step_topology(sp, project_root=project_root)
    return make_json_result(topo)


def _tool_occ_direct_edit_step(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    sp = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    op = args.get("operation")
    if not isinstance(op, dict):
        return make_json_result({"ok": False, "error": "operation 必须是操作参数对象"}, is_error=True)
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/direct_edits")
    res = occ_direct_edit.apply_direct_step_edit(sp, op, project_root=project_root, out_dir=safe_out)
    compact = _summarize_mesh_report(res)
    compact["engine"] = "aimr_occ_direct_edit_pure_oss"
    compact["sw_solver_calls"] = 0
    return make_json_result(compact)


def _tool_solve_mechanism_gcs(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    bodies = args.get("bodies")
    constraints = args.get("constraints")
    if not isinstance(bodies, list) or not isinstance(constraints, list):
        return make_json_result({"ok": False, "error": "bodies 与 constraints 均为必填数组"}, is_error=True)
    res = occ_kinematics_gcs.solve_mechanism_trajectory(
        bodies,
        constraints,
        driver=args.get("driver") if isinstance(args.get("driver"), dict) else None,
        pos_tol_mm=float(args.get("pos_tol_mm") or 0.02),
        ang_tol_deg=float(args.get("ang_tol_deg") or 0.05),
    )
    return make_json_result(res)


def _tool_build_mechanism_simulation(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/mechanisms")
    check_col = bool(args.get("check_collision", True))
    samples = max(2, min(36, int(args.get("collision_samples") or 12)))
    preset = str(args.get("demo_preset") or "").strip()
    if preset:
        res = occ_mechanism_sim.build_demo_mechanism(
            preset,
            check_collision=check_col,
            collision_samples=samples,
            out_dir=safe_out,
            project_root=project_root,
        )
    else:
        parts_raw = args.get("parts") or []
        sanitized = []
        for p in parts_raw:
            row = copy.deepcopy(p)
            if isinstance(row, dict) and row.get("step_path"):
                row["step_path"] = str(resolve_safe_read_path(row["step_path"], project_root=project_root, must_exist=True))
            sanitized.append(row)
        res = occ_mechanism_sim.build_occ_mechanism_assembly(
            str(args.get("mechanism_name") or "AIMR_MCP_Mechanism").strip(),
            sanitized,
            args.get("constraints") or [],
            driver=args.get("driver") if isinstance(args.get("driver"), dict) else None,
            check_collision=check_col,
            collision_samples=samples,
            ignored_pairs=args.get("ignored_pairs") if isinstance(args.get("ignored_pairs"), list) else None,
            out_dir=safe_out,
            project_root=project_root,
        )
    compact = _summarize_mesh_report(res)
    compact["sw_solver_calls"] = 0
    return make_json_result(compact)


def _tool_list_topology_presets(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    return make_json_result({
        "ok": True,
        "sw_solver_calls": 0,
        "presets": occ_topology_opt.get_topology_presets_catalog(),
    })


def _tool_run_topology_optimization_3d(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/topology")
    safe_step = None
    if args.get("step_path"):
        sp = resolve_safe_read_path(args["step_path"], project_root=project_root, must_exist=True)
        if sp.suffix.casefold() not in {".step", ".stp"}:
            return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{sp.name}"}, is_error=True)
        safe_step = sp
    res = occ_topology_opt.run_topology_optimization_3d(
        preset=str(args.get("preset") or "").strip() or None,
        name=args.get("name") or None,
        origin_mm=args.get("origin_mm") if isinstance(args.get("origin_mm"), list) else None,
        domain_mm=args.get("domain_mm") if isinstance(args.get("domain_mm"), list) else None,
        grid=args.get("grid") if isinstance(args.get("grid"), list) else None,
        step_path=safe_step,
        material=args.get("material") or None,
        E_mpa=args.get("E_mpa"),
        nu=args.get("nu"),
        density_kg_m3=args.get("density_kg_m3"),
        volume_fraction=args.get("volume_fraction"),
        penalty=float(args.get("penalty") or 3.0),
        filter_radius_voxels=float(args.get("filter_radius_voxels") or 1.5),
        max_iterations=int(args.get("max_iterations") or 32),
        symmetry=args.get("symmetry"),
        supports=args.get("supports") if isinstance(args.get("supports"), list) else None,
        loads=args.get("loads") if isinstance(args.get("loads"), list) else None,
        passive_boxes=args.get("passive_boxes") if isinstance(args.get("passive_boxes"), list) else None,
        void_boxes=args.get("void_boxes") if isinstance(args.get("void_boxes"), list) else None,
        export_step=bool(args.get("export_step", True)),
        out_dir=safe_out,
        project_root=project_root,
    )
    compact = _summarize_mesh_report(res)
    compact["sw_solver_calls"] = 0
    return make_json_result(compact)


def _tool_occ_slice_section(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_step = str(args.get("step_path") or "").strip()
    if not raw_step:
        return make_json_result({"ok": False, "error": "参数 step_path 不能为空"}, is_error=True)
    safe_step = resolve_safe_read_path(raw_step, project_root=project_root, must_exist=True)
    if safe_step.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{safe_step.name}"}, is_error=True)
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/sections")
    slices = args.get("slices") if isinstance(args.get("slices"), list) else None
    rib_spec = args.get("rib_spec") if isinstance(args.get("rib_spec"), dict) else None
    res = occ_section_slice.slice_step_sections(
        safe_step,
        slices=slices,
        rib_spec=rib_spec,
        out_dir=safe_out,
        render_png=bool(args.get("render_png", True)),
        project_root=project_root,
    )
    res["ok"] = res.get("status") == "PASS"
    return make_json_result(res)


def _tool_occ_render_step_preview(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_step = str(args.get("step_path") or "").strip()
    if not raw_step:
        return make_json_result({"ok": False, "error": "参数 step_path 不能为空"}, is_error=True)
    safe_step = resolve_safe_read_path(raw_step, project_root=project_root, must_exist=True)
    if safe_step.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{safe_step.name}"}, is_error=True)
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/previews")
    views = args.get("views") if isinstance(args.get("views"), list) else None
    part_names = args.get("part_names") if isinstance(args.get("part_names"), list) else None
    sec_plane = str(args.get("section_plane") or "").strip().lower() or None
    sec_off = float(args["section_offset_mm"]) if args.get("section_offset_mm") is not None else None
    res = occ_step_preview.render_step_preview(
        safe_step,
        out_dir=safe_out,
        output_name=str(args.get("output_name") or "").strip() or None,
        views=views,
        section_plane=sec_plane,
        section_offset_mm=sec_off,
        title=str(args.get("title") or "").strip() or None,
        part_names=part_names,
        export_glb=bool(args.get("export_glb", False)),
        export_3mf=bool(args.get("export_3mf", False)),
    )
    return make_json_result(res)


def _tool_occ_build_and_audit_reconstruction(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_batch = str(args.get("batch_path") or "").strip()
    safe_batch: Path | None = None
    if raw_batch:
        safe_batch = resolve_safe_read_path(raw_batch, project_root=project_root, must_exist=True)
        if safe_batch.suffix.casefold() != ".json":
            return make_json_result({"ok": False, "error": f"batch_path 仅支持 .json 文件：{safe_batch.name}"}, is_error=True)
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/occ_audit")
    sec_plane = str(args.get("section_plane") or "").strip().lower() or None
    sec_off = float(args["section_offset_mm"]) if args.get("section_offset_mm") is not None else None
    res = occ_audit_reconstruct.build_and_audit_reconstruction_occ(
        batch_path=safe_batch,
        drawing_audit_doc=args.get("drawing_audit") if isinstance(args.get("drawing_audit"), dict) else None,
        instruction=args.get("instruction") if isinstance(args.get("instruction"), dict) else None,
        requirements=args.get("requirements") if isinstance(args.get("requirements"), dict) else None,
        out_dir=safe_out,
        render_preview=bool(args.get("render_preview", True)),
        section_plane=sec_plane,
        section_offset_mm=sec_off,
        export_glb=bool(args.get("export_glb", False)),
        export_3mf=bool(args.get("export_3mf", False)),
    )
    return make_json_result(res)


# ---------------------------------------------------------------------------
# Legacy Wave-3 Tool Implementations (100% Backward-Compatible Text Output)
# ---------------------------------------------------------------------------

def _tool_legacy_check_instruction(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    instr = args.get("instruction")
    if not isinstance(instr, dict):
        return make_text_result("参数 instruction 必须是建模指令对象", is_error=True)
    return make_text_result(validate_compliance(instr).format_text())


def _tool_legacy_build_part(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    try:
        from core.builder import build
    except ImportError:
        from src.core.builder import build
    report = build(
        args.get("instruction") or {},
        out_dir=args.get("out_dir") or None,
        visible=bool(args.get("visible", True)),
    )
    lines = [
        f"建模{'成功' if report.get('ok') else '未通过'}：{report.get('name')}",
        f"保存: {report.get('saved')}",
        f"尺寸: {' x '.join(f'{d:g}' for d in (report.get('dims_mm') or ()))} mm",
    ]
    if report.get("history"):
        lines.append(f"版本快照: {report['history']}")
    for w in report.get("warnings") or []:
        lines.append(f"⚠ {w}")
    return make_text_result("\n".join(lines), is_error=not report.get("ok"))


def _tool_legacy_edit_model(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    try:
        from core.editor import apply_ops
        from core.model_reader import load_instruction_for
    except ImportError:
        from src.core.editor import apply_ops
        from src.core.model_reader import load_instruction_for

    instr0 = load_instruction_for(args.get("part_path", ""))
    instr1, log = apply_ops(instr0, args.get("ops") or [])
    comp = validate_compliance(instr1)
    head = [f"模型: {instr0.get('name')} → 编辑 {len(log)} 处："] + [f"· {x}" for x in log]
    if not comp.ok:
        return make_text_result(
            "\n".join(head) + "\n\n❌ 编辑后违反国标，已取消：\n" + comp.format_text(),
            is_error=True,
        )
    if args.get("dry_run"):
        return make_text_result("\n".join(head) + "\n\n✅ dry_run 通过国标校验（未重建）")
    try:
        from core.builder import build
    except ImportError:
        from src.core.builder import build
    report = build(
        instr1,
        out_dir=args.get("out_dir") or None,
        visible=bool(args.get("visible", True)),
    )
    lines = head + [
        "",
        f"重建{'成功' if report.get('ok') else '失败'}：{report.get('saved')}",
        f"尺寸: {' x '.join(f'{d:g}' for d in (report.get('dims_mm') or ()))} mm",
    ]
    if report.get("history"):
        lines.append(f"版本快照: {report['history']}")
    return make_text_result("\n".join(lines), is_error=not report.get("ok"))


def _tool_legacy_ask_gb(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    try:
        from core.llm_client import retrieve_context
    except ImportError:
        from src.core.llm_client import retrieve_context
    q = str(args.get("question", "")).strip()
    if not q:
        return make_text_result("参数 question 不能为空", is_error=True)
    ctx = retrieve_context(q, top_k=int(args.get("top_k", 3)))
    return make_text_result(ctx or "（知识库无命中）")


def _tool_occ_compare_steps(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_a = str(args.get("step_a") or "").strip()
    raw_b = str(args.get("step_b") or "").strip()
    if not raw_a or not raw_b:
        return make_json_result({"ok": False, "error": "参数 step_a 和 step_b 均不能为空"}, is_error=True)
    pa = resolve_safe_read_path(raw_a, project_root=project_root, must_exist=True)
    pb = resolve_safe_read_path(raw_b, project_root=project_root, must_exist=True)
    for pp in (pa, pb):
        if pp.suffix.casefold() not in {".step", ".stp"}:
            return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{pp.name}"}, is_error=True)
    safe_out = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/step_diffs") if args.get("out_dir") else pb.parent
    res = occ_step_diff.compare_step_files(
        pa,
        pb,
        align_centroids=bool(args.get("align_centroids", False)),
        render_diff_png=bool(args.get("render_diff_png", True)),
        out_dir=safe_out,
        output_name=str(args.get("output_name") or "").strip() or None,
        tol_mm=float(args.get("tol_mm") or 0.05),
    )
    return make_json_result(res)


def _tool_analyze_tolerance_and_joint(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    mode = str(args.get("mode") or "").strip().lower()
    try:
        if mode == "iso_fit":
            nom = float(args["nominal_mm"])
            code = str(args.get("fit_code") or "").strip()
            if "/" in code:
                res = tolerance_and_joint_calc.lookup_iso286_fit(nom, code)
            else:
                res = tolerance_and_joint_calc.lookup_iso286_zone(nom, code)
            res["ok"] = True
            return make_json_result(res)
        if mode == "tolerance_stackup":
            res = tolerance_and_joint_calc.analyze_tolerance_stackup(
                args.get("contributors") or [],
                target_min_mm=float(args["target_min_mm"]) if args.get("target_min_mm") is not None else None,
                target_max_mm=float(args["target_max_mm"]) if args.get("target_max_mm") is not None else None,
                n_samples=int(args.get("n_samples") or 100_000),
                stack_name=str(args.get("stack_name") or "Tolerance Stack-Up"),
            )
            return make_json_result(res)
        if mode == "bolted_joint":
            res = tolerance_and_joint_calc.analyze_bolted_joint(
                bolt_size=str(args.get("bolt_size") or ""),
                property_class=str(args.get("property_class") or "8.8"),
                n_bolts=int(args.get("n_bolts") or 1),
                axial_load_n=float(args.get("axial_load_n") or 0.0),
                shear_load_n=float(args.get("shear_load_n") or 0.0),
                mu_thread=float(args.get("mu_thread") or 0.14),
                mu_bearing=float(args.get("mu_bearing") or 0.14),
                mu_joint=float(args.get("mu_joint") or 0.15),
                n_interfaces=int(args.get("n_interfaces") or 1),
                tightening_torque_nm=float(args["tightening_torque_nm"]) if args.get("tightening_torque_nm") is not None else None,
                utilization=float(args.get("utilization") or 0.70),
                alpha_a=float(args.get("alpha_a") or 1.4),
                load_factor_phi=float(args.get("load_factor_phi") or 0.25),
                clamped_bearing_limit_mpa=float(args.get("clamped_bearing_limit_mpa") or 280.0),
            )
            return make_json_result(res)
        return make_json_result({"ok": False, "error": f"不支持的 mode：{mode!r}（仅支持 iso_fit / tolerance_stackup / bolted_joint）"}, is_error=True)
    except (KeyError, TypeError, ValueError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_export_interactive_3d_html(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    src_path = resolve_safe_read_path(args.get("source_path", ""), project_root=project_root, must_exist=True)
    if src_path.suffix.casefold() not in {".step", ".stp", ".json"}:
        return make_json_result(
            {"ok": False, "error": f"仅支持 .step/.stp 或 .mesh.json 输入，收到：{src_path.name}"},
            is_error=True,
        )
    safe_out = resolve_safe_out_dir(
        args.get("out_dir"),
        project_root=project_root,
        default_subdir="mcp_runs/html_viewers",
    )
    raw_names = args.get("part_names")
    part_names = [str(x) for x in raw_names] if isinstance(raw_names, list) else None
    try:
        res = occ_html_viewer.export_interactive_3d_html(
            src_path,
            out_dir=safe_out,
            output_name=str(args.get("output_name") or "").strip() or None,
            title=str(args.get("title") or "").strip() or None,
            part_names=part_names,
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_estimate_cnc_manufacturing(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    step_path = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    if step_path.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{step_path.name}"}, is_error=True)
    raw_qtys = args.get("quantities")
    quantities = [int(q) for q in raw_qtys] if isinstance(raw_qtys, list) and raw_qtys else None
    try:
        res = cnc_cost_planner.estimate_cnc_manufacturing(
            step_path,
            material=str(args.get("material") or "6061_T6"),
            quantities=quantities,
            tolerance_tier=str(args.get("tolerance_tier") or "standard"),
            hourly_rate_usd=float(args["hourly_rate_usd"]) if args.get("hourly_rate_usd") is not None else None,
            currency=str(args.get("currency") or "USD"),
            fx_cny_per_usd=float(args.get("fx_cny_per_usd") or 7.2),
            stock_allowance_mm=float(args.get("stock_allowance_mm") or 5.0),
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_analyze_drivetrain_and_fatigue(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    _ = project_root
    mode = str(args.get("mode") or "").strip().lower()
    try:
        if mode == "gear_iso6336":
            res = drivetrain_and_fatigue_calc.calculate_gear_iso6336(
                module_mm=float(args["module_mm"]),
                z1=int(args["z1"]),
                z2=int(args["z2"]),
                face_width_mm=float(args["face_width_mm"]),
                torque_nm=float(args["torque_nm"]) if args.get("torque_nm") is not None else None,
                power_kw=float(args["power_kw"]) if args.get("power_kw") is not None else None,
                rpm1=float(args.get("rpm1") or 1500.0),
                helix_angle_deg=float(args.get("helix_angle_deg") or 0.0),
                pressure_angle_deg=float(args.get("pressure_angle_deg") or 20.0),
                material_pinion=str(args.get("material_pinion") or "40Cr_QT"),
                material_wheel=str(args["material_wheel"]) if args.get("material_wheel") else None,
                sigma_hlim_mpa=float(args["sigma_hlim_mpa"]) if args.get("sigma_hlim_mpa") is not None else None,
                sigma_flim_mpa=float(args["sigma_flim_mpa"]) if args.get("sigma_flim_mpa") is not None else None,
                k_a=float(args.get("k_a") or 1.25),
                k_v=float(args.get("k_v") or 1.10),
                k_h_beta=float(args.get("k_h_beta") or 1.15),
                k_f_beta=float(args.get("k_f_beta") or 1.15),
                min_sf_h=float(args.get("min_sf_h") or 1.10),
                min_sf_f=float(args.get("min_sf_f") or 1.40),
            )
        elif mode == "bearing_iso281":
            res = drivetrain_and_fatigue_calc.calculate_bearing_iso281(
                bearing_code=str(args.get("bearing_code") or "6002"),
                radial_load_n=float(args.get("radial_load_n") or 0.0),
                axial_load_n=float(args.get("axial_load_n") or 0.0),
                rpm=float(args.get("rpm") or 1500.0),
                target_hours=float(args.get("target_hours") or 20000.0),
                reliability_pct=float(args.get("reliability_pct") or 90.0),
                c_kn=float(args["c_kn"]) if args.get("c_kn") is not None else None,
                c0_kn=float(args["c0_kn"]) if args.get("c0_kn") is not None else None,
                bearing_type=str(args["bearing_type"]) if args.get("bearing_type") else None,
            )
        elif mode == "fatigue_goodman":
            res = drivetrain_and_fatigue_calc.calculate_fatigue_goodman(
                sigma_max_mpa=float(args["sigma_max_mpa"]) if args.get("sigma_max_mpa") is not None else None,
                sigma_min_mpa=float(args["sigma_min_mpa"]) if args.get("sigma_min_mpa") is not None else None,
                sigma_a_mpa=float(args["sigma_a_mpa"]) if args.get("sigma_a_mpa") is not None else None,
                sigma_m_mpa=float(args["sigma_m_mpa"]) if args.get("sigma_m_mpa") is not None else None,
                material=str(args.get("material") or "40Cr_QT"),
                sut_mpa=float(args["sut_mpa"]) if args.get("sut_mpa") is not None else None,
                sy_mpa=float(args["sy_mpa"]) if args.get("sy_mpa") is not None else None,
                surface_finish=str(args.get("surface_finish") or "machined"),
                diameter_mm=float(args.get("diameter_mm") or 20.0),
                load_type=str(args.get("load_type") or "bending"),
                temp_c=float(args.get("temp_c") or 25.0),
                reliability_pct=float(args.get("reliability_pct") or 95.0),
                kt=float(args.get("kt") or 1.0),
                notch_radius_mm=float(args["notch_radius_mm"]) if args.get("notch_radius_mm") is not None else None,
                min_sf_fatigue=float(args.get("min_sf_fatigue") or 1.5),
            )
        elif mode == "helical_spring":
            res = drivetrain_and_fatigue_calc.calculate_helical_spring(
                wire_d_mm=float(args["wire_d_mm"]),
                mean_d_mm=float(args["mean_d_mm"]),
                active_coils=float(args["active_coils"]),
                free_length_mm=float(args["free_length_mm"]),
                working_force_n=float(args["working_force_n"]) if args.get("working_force_n") is not None else None,
                deflection_mm=float(args["deflection_mm"]) if args.get("deflection_mm") is not None else None,
                material=str(args.get("material") or "65Mn"),
                end_type=str(args.get("end_type") or "squared_ground"),
            )
        else:
            return make_json_result(
                {"ok": False, "error": f"无效 mode={mode!r}，支持 gear_iso6336 / bearing_iso281 / fatigue_goodman / helical_spring"},
                is_error=True,
            )
        res["sw_solver_calls"] = 0
        return make_json_result(res)
    except (KeyError, TypeError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_analyze_wall_thickness(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    step_path = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    if step_path.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{step_path.name}"}, is_error=True)
    out_dir = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/wall_thickness")
    try:
        res = wall_thickness_analyzer.analyze_wall_thickness(
            step_path,
            process=str(args.get("process") or "cnc_machining"),
            min_wall_mm=float(args["min_wall_mm"]) if args.get("min_wall_mm") is not None else None,
            max_wall_mm=float(args["max_wall_mm"]) if args.get("max_wall_mm") is not None else None,
            render_heatmap_png=bool(args.get("render_heatmap_png", True)),
            out_dir=out_dir,
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_run_assembly_fea_c3d10(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_parts = args.get("parts")
    if not isinstance(raw_parts, list) or len(raw_parts) < 2:
        return make_json_result({"ok": False, "error": "run_assembly_fea_c3d10 需要至少 2 个组件（parts 列表）"}, is_error=True)
    safe_parts: list[dict[str, Any]] = []
    for p in raw_parts:
        if not isinstance(p, dict) or not p.get("step_path"):
            return make_json_result({"ok": False, "error": "每个组件必须包含 step_path"}, is_error=True)
        sp = resolve_safe_read_path(p["step_path"], project_root=project_root, must_exist=True)
        if sp.suffix.casefold() not in {".step", ".stp"}:
            return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{sp.name}"}, is_error=True)
        safe_parts.append({**p, "step_path": str(sp)})

    out_dir = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/assembly_fea")
    try:
        res = assembly_fea_engine.run_assembly_fea_c3d10(
            safe_parts,
            fixed_face=str(args["fixed_face"]) if args.get("fixed_face") else None,
            fixed_faces=[str(x) for x in args["fixed_faces"]] if isinstance(args.get("fixed_faces"), list) else None,
            fixed_bores=args.get("fixed_bores") if isinstance(args.get("fixed_bores"), list) else None,
            load_face=str(args.get("load_face") or "x_max"),
            load_vector_n=[float(x) for x in args["load_vector_n"]] if isinstance(args.get("load_vector_n"), list) else None,
            torque_nm=float(args.get("torque_nm") or 0.0),
            torque_axis=str(args["torque_axis"]) if args.get("torque_axis") else None,
            torque_origin=[float(x) for x in args["torque_origin"]] if isinstance(args.get("torque_origin"), list) else None,
            pressure_mpa=float(args.get("pressure_mpa") or 0.0),
            pressure_face=str(args["pressure_face"]) if args.get("pressure_face") else None,
            pressure_region=str(args.get("pressure_region") or "face"),
            delta_temp_c=float(args.get("delta_temp_c") or 0.0),
            n_modes=int(args.get("n_modes") or 0),
            h_max_mm=float(args["h_max_mm"]) if args.get("h_max_mm") is not None else None,
            max_dofs=int(args.get("max_dofs") or 45000),
            render_stress_png=bool(args.get("render_stress_png", False)),
            render_interactive_html=bool(args.get("render_interactive_html", False)),
            deform_scale=float(args["deform_scale"]) if args.get("deform_scale") is not None else None,
            out_dir=out_dir,
            assembly_name=str(args.get("assembly_name") or "AIMR_MultiMaterial_Assembly"),
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_recognize_step_features(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    step_path = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    if step_path.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{step_path.name}"}, is_error=True)
    split_bodies = bool(args.get("split_bodies", False))
    out_dir = (
        resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/step_split")
        if split_bodies
        else None
    )
    try:
        res = step_feature_recognizer.recognize_step_features(
            step_path,
            split_bodies=split_bodies,
            out_dir=out_dir,
            contact_tol_mm=float(args.get("contact_tol_mm") or 0.25),
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_analyze_mass_properties_and_urdf(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    raw_comps = args.get("components")
    safe_comps: list[dict[str, Any]] | None = None
    safe_step: Path | None = None
    if isinstance(raw_comps, list) and len(raw_comps) > 0:
        safe_comps = []
        for item in raw_comps:
            if not isinstance(item, dict) or not item.get("step_path"):
                return make_json_result({"ok": False, "error": "components 中每项必须包含 step_path"}, is_error=True)
            sp = resolve_safe_read_path(item["step_path"], project_root=project_root, must_exist=True)
            if sp.suffix.casefold() not in {".step", ".stp"}:
                return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{sp.name}"}, is_error=True)
            safe_comps.append({**item, "step_path": str(sp)})
    else:
        raw_sp = str(args.get("step_path") or "").strip()
        if not raw_sp:
            return make_json_result({"ok": False, "error": "必须提供 step_path 或 components 参数"}, is_error=True)
        safe_step = resolve_safe_read_path(raw_sp, project_root=project_root, must_exist=True)
        if safe_step.suffix.casefold() not in {".step", ".stp"}:
            return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{safe_step.name}"}, is_error=True)
    try:
        res = mass_properties_urdf.analyze_mass_properties_and_urdf(
            step_path=safe_step,
            material=str(args.get("material")) if args.get("material") is not None else "45",
            density_kg_m3=float(args["density_kg_m3"]) if args.get("density_kg_m3") is not None else None,
            components=safe_comps,
            link_name=str(args["link_name"]) if args.get("link_name") else None,
            scale_to_meters=float(args.get("scale_to_meters") or 0.001),
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


def _tool_annotate_step_pmi_gdt(args: dict[str, Any], *, project_root: Path) -> dict[str, Any]:
    step_path = resolve_safe_read_path(args.get("step_path", ""), project_root=project_root, must_exist=True)
    if step_path.suffix.casefold() not in {".step", ".stp"}:
        return make_json_result({"ok": False, "error": f"仅支持 .STEP/.STP 文件：{step_path.name}"}, is_error=True)
    out_dir = resolve_safe_out_dir(args.get("out_dir"), project_root=project_root, default_subdir="mcp_runs/step_pmi")
    try:
        res = step_pmi_gdt.annotate_step_pmi_gdt(
            step_path,
            datums=args.get("datums") if isinstance(args.get("datums"), list) else None,
            callouts=args.get("callouts") if isinstance(args.get("callouts"), list) else None,
            out_dir=out_dir,
            render_pmi_png=bool(args.get("render_pmi_png", True)),
            part_title=str(args["part_title"]) if args.get("part_title") else None,
        )
        return make_json_result(res)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        return make_json_result({"ok": False, "error": str(exc)}, is_error=True)


_TOOL_HANDLERS = {
    "occ_validate_and_autofix": _tool_occ_validate_and_autofix,
    "occ_build_part": _tool_occ_build_part,
    "occ_measure_and_accept_step": _tool_occ_measure_and_accept_step,
    "occ_assemble_and_check_clash": _tool_occ_assemble_and_check_clash,
    "vector_read_drawing": _tool_vector_read_drawing,
    "render_gb_drawing": _tool_render_gb_drawing,
    "dfm_audit_part": _tool_dfm_audit_part,
    "import_external_step": _tool_import_external_step,
    "generate_cots_standard_part": _tool_generate_cots_standard_part,
    "build_factory_release_pack": _tool_build_factory_release_pack,
    "run_fea_c3d10": _tool_run_fea_c3d10,
    "occ_inspect_step_topology": _tool_occ_inspect_step_topology,
    "occ_direct_edit_step": _tool_occ_direct_edit_step,
    "solve_mechanism_gcs": _tool_solve_mechanism_gcs,
    "build_mechanism_simulation": _tool_build_mechanism_simulation,
    "list_topology_presets": _tool_list_topology_presets,
    "run_topology_optimization_3d": _tool_run_topology_optimization_3d,
    "occ_slice_section": _tool_occ_slice_section,
    "occ_render_step_preview": _tool_occ_render_step_preview,
    "occ_build_and_audit_reconstruction": _tool_occ_build_and_audit_reconstruction,
    "occ_compare_steps": _tool_occ_compare_steps,
    "analyze_tolerance_and_joint": _tool_analyze_tolerance_and_joint,
    "export_interactive_3d_html": _tool_export_interactive_3d_html,
    "estimate_cnc_manufacturing": _tool_estimate_cnc_manufacturing,
    "analyze_drivetrain_and_fatigue": _tool_analyze_drivetrain_and_fatigue,
    "analyze_wall_thickness": _tool_analyze_wall_thickness,
    "run_assembly_fea_c3d10": _tool_run_assembly_fea_c3d10,
    "recognize_step_features": _tool_recognize_step_features,
    "analyze_mass_properties_and_urdf": _tool_analyze_mass_properties_and_urdf,
    "annotate_step_pmi_gdt": _tool_annotate_step_pmi_gdt,
    # Legacy Wave-3 tools
    "check_instruction": _tool_legacy_check_instruction,
    "build_part": _tool_legacy_build_part,
    "edit_model": _tool_legacy_edit_model,
    "ask_gb": _tool_legacy_ask_gb,
}


def dispatch_tool(name: str, args: dict[str, Any], *, project_root: Path | None = None) -> dict[str, Any]:
    """Execute a registered MCP tool by name; raises KeyError if unknown."""
    fn = _TOOL_HANDLERS[name]
    root = Path(project_root or PROJECT_ROOT).resolve()
    return fn(args if isinstance(args, dict) else {}, project_root=root)


def has_tool(name: str) -> bool:
    return name in _TOOL_HANDLERS


# ---------------------------------------------------------------------------
# MCP Resources (`resources/list`, `resources/read`)
# ---------------------------------------------------------------------------

def get_resource_definitions() -> list[dict[str, Any]]:
    return [
        {
            "uri": "aimr://spec/schema-v2",
            "name": "AIMR Schema v2 Parametric CAD Specification",
            "description": "AIMR Schema v2 参数化建模指令规范、特征类型清单、基准面与坐标体系及最小合法示例。",
            "mimeType": "application/json",
        },
        {
            "uri": "aimr://catalog/cots",
            "name": "GB/ISO COTS Standard Hardware Catalog",
            "description": "内置国标/ISO 标准件目录（螺钉、螺栓、螺母、垫圈、平键、轴承、挡圈）及可用规格。",
            "mimeType": "application/json",
        },
        {
            "uri": "aimr://catalog/gdt-fits",
            "name": "GB/T 1800.2 Fits & GD&T Catalog",
            "description": "国标孔轴配合（H7/g6、H7/k6 等）与形位公差规则目录。",
            "mimeType": "application/json",
        },
        {
            "uri": "aimr://catalog/dfm-rules",
            "name": "DFM Manufacturability Rules Catalog",
            "description": "CNC 机加工、钣金、注塑、3D 打印可制造性（DFM）审查规则清单。",
            "mimeType": "application/json",
        },
        {
            "uri": "aimr://catalog/materials",
            "name": "Engineering Materials & FEA Properties Catalog",
            "description": "内置工程材料力学参数（E、nu、屈服强度、密度）及常见中文/牌号别名映射。",
            "mimeType": "application/json",
        },
    ]


def _build_schema_v2_spec() -> dict[str, Any]:
    return {
        "version": "2.0",
        "unit": "mm",
        "coordinate_system": "Right-handed Cartesian (X/Y/Z in mm); planes: 'front' (XY, extrude +Z), 'top' (XZ, extrude +Y), 'right' (YZ, extrude +X).",
        "supported_feature_ops": [
            "extrude",
            "cut",
            "revolve",
            "cut_revolve",
            "hole",
            "fillet",
            "chamfer",
            "sweep",
            "cut_sweep",
            "loft",
            "shell",
            "rib",
            "pattern",
            "mirror",
            "helix",
            "angled",
            "sphere",
            "sheet_metal_base",
            "shaft_undercut",
            "cosmetic_thread",
            "subtract_body",
            "intersect_body",
            "import_step",
            "engrave_text",
        ],
        "reference_modes": [
            "plane: 'front' | 'top' | 'right' (with optional start_offset in mm)",
            "on: {'target': '<feature_id>', 'face': 'top'|'bottom'|'left'|'right'|'front'|'back'}",
        ],
        "profile_types": [
            {"type": "rect", "x": "xmin_mm", "y": "ymin_mm", "w": "width_mm", "h": "height_mm"},
            {"type": "circle", "cx": "center_x_mm", "cy": "center_y_mm", "r": "radius_mm"},
            {"type": "polygon", "points": "[[x1,y1], [x2,y2], ...]"},
            {"type": "path", "segments": "line/arc closed contour"},
        ],
        "minimal_valid_example": {
            "version": "2.0",
            "unit": "mm",
            "name": "AIMR_Demo_Plate",
            "manufacturing": {"material": "6061-T6"},
            "features": [
                {
                    "id": "BODY",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": -60, "y": -40, "w": 120, "h": 80},
                    "depth": 16,
                },
                {
                    "id": "MOUNT_HOLES",
                    "op": "hole",
                    "plane": "front",
                    "start_offset": 16,
                    "diameter": 10,
                    "through": True,
                    "positions": [[-45, -25], [45, -25], [45, 25], [-45, 25]],
                },
            ],
        },
        "workflow_hint": "Call occ_validate_and_autofix -> occ_build_part -> occ_measure_and_accept_step -> dfm_audit_part -> render_gb_drawing.",
    }


def read_resource(uri: str) -> dict[str, Any]:
    if uri == "aimr://spec/schema-v2":
        data = _build_schema_v2_spec()
    elif uri == "aimr://catalog/cots":
        data = cots_standard_parts.get_cots_catalog()
    elif uri == "aimr://catalog/gdt-fits":
        data = gdt_engine.get_gdt_catalog()
    elif uri == "aimr://catalog/dfm-rules":
        data = dfm_audit.get_dfm_rules_catalog()
    elif uri == "aimr://catalog/materials":
        data = {
            "materials": engineering_materials.list_materials(),
            "aliases": _MATERIAL_ALIASES,
        }
    else:
        raise KeyError(f"未知资源 URI：{uri!r}")

    return {
        "contents": [
            {
                "uri": uri,
                "mimeType": "application/json",
                "text": json.dumps(data, ensure_ascii=False, indent=2, default=str),
            }
        ]
    }


# ---------------------------------------------------------------------------
# MCP Prompts (`prompts/list`, `prompts/get`)
# ---------------------------------------------------------------------------

def get_prompt_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "design_and_verify_part",
            "description": "标准单零件零 COM 闭环工作流：规范校验 → 3D OpenCASCADE 建模 → 独立 B-rep 几何验收 → DFM 审查 → 国标 A3 PDF+DXF 出图。",
            "arguments": [
                {"name": "requirement", "description": "零件工程需求描述（尺寸、孔位、材料、公差等）", "required": True},
                {"name": "material", "description": "已明确指定的材料牌号（若未指定请留空，严禁猜测）", "required": False},
            ],
        },
        {
            "name": "drawing_to_verified_cad",
            "description": "矢量图纸读图到 3D 验收工作流：vector_read_drawing → occ_validate_and_autofix → occ_build_part → occ_measure_and_accept_step。",
            "arguments": [
                {"name": "file_path", "description": "受控目录内的 .dxf 或 .pdf 矢量工程图路径", "required": True},
                {"name": "part_name", "description": "目标零件名（可选）", "required": False},
            ],
        },
        {
            "name": "assemble_and_check_clash",
            "description": "多零件装配与干涉/出图工作流：分别建模 → occ_assemble_and_check_clash → 消除干涉 → render_gb_drawing(mode='assembly') → build_factory_release_pack。",
            "arguments": [
                {"name": "assembly_goal", "description": "装配体目标与零件配合关系说明", "required": True},
            ],
        },
    ]


def get_prompt(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    args = arguments if isinstance(arguments, dict) else {}
    if name == "design_and_verify_part":
        req = str(args.get("requirement") or "请根据用户描述设计机械零件").strip()
        mat = str(args.get("material") or "").strip()
        mat_note = f"指定材料：{mat}（material_source='user_explicit'）" if mat else "未指定材料：严禁臆造材料牌号或热处理要求，出图保持待确认状态。"
        text = (
            f"请按以下工业级零 COM 闭环流程完成零件设计与验证：\n"
            f"1. 读取资源 `aimr://spec/schema-v2` 确认 Schema v2 特征语法。\n"
            f"2. 根据需求编写 Schema v2 指令，先调用 `occ_validate_and_autofix` 修复并验证国标合规。\n"
            f"3. 调用 `occ_build_part` 构建 3D STEP/STL，并传入 `requirements_text` 同步执行独立 B-rep 几何验收；"
            f"若验收未通过，根据 `acceptance_feedback` 修改指令重跑直至通过。\n"
            f"4. 调用 `dfm_audit_part` 检查加工工艺风险，必要时调用 `run_fea_c3d10` 验证关键载荷下安全系数。\n"
            f"5. 调用 `render_gb_drawing`（mode='part', export_dxf=true）生成国标 A3 PDF + 8 图层 AutoCAD DXF。\n\n"
            f"【工程需求】{req}\n【材料治理】{mat_note}"
        )
        return {
            "description": "单零件零 COM 建模、验收、DFM 与国标出图工作流",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    if name == "drawing_to_verified_cad":
        fp = str(args.get("file_path") or "").strip()
        pn = str(args.get("part_name") or "").strip()
        text = (
            f"请将矢量工程图 `{fp}` 重建为经过独立几何验收的 3D STEP 实体：\n"
            f"1. 调用 `vector_read_drawing(file_path={fp!r}, reconstruct=true{f', part_name={pn!r}' if pn else ''})` 提取原生几何 IR。\n"
            f"2. 若 `reconstructed.can_reconstruct_offline` 为 true，优先直接将 `reconstructed.instruction` 送入 `occ_validate_and_autofix`；"
            f"否则结合 `planner_text` 与尺寸表补全 Schema v2 指令。\n"
            f"3. 调用 `occ_build_part` 生成 3D STEP，再调用 `occ_measure_and_accept_step` 逐项核对总外形尺寸、孔径与孔心坐标。\n"
            f"4. 汇报最终 STEP 路径、实测包围盒/孔组清单及验收结论。"
        )
        return {
            "description": "矢量图纸读图到 3D STEP 几何验收闭环",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    if name == "assemble_and_check_clash":
        goal = str(args.get("assembly_goal") or "多零件机械装配体").strip()
        text = (
            f"请按以下流程完成多零件纯开源 3D 装配与工厂归档：\n"
            f"1. 如需标准件（螺钉/螺母/轴承/平键等），调用 `generate_cots_standard_part(..., build_step=true)` 获取国标件。\n"
            f"2. 非标零件分别通过 `occ_build_part` 生成并验收 `.STEP`。\n"
            f"3. 调用 `occ_assemble_and_check_clash` 进行配合求解、3D B-rep 布尔干涉检测（必要时加入 `motion_joints` 扫掠检查）；"
            f"若存在非预期干涉，调整尺寸或配合偏移直至零干涉。\n"
            f"4. 调用 `render_gb_drawing(mode='assembly', assembly_id=...)` 输出国标装配图 PDF+DXF。\n"
            f"5. 调用 `build_factory_release_pack` 生成带 SHA-256 清单的完整工厂交付 ZIP 并确认验包通过。\n\n"
            f"【装配目标】{goal}"
        )
        return {
            "description": "多零件装配、3D 干涉检测、国标装配图与工厂交付包工作流",
            "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
        }

    raise KeyError(f"未知 Prompt：{name!r}")


# ---------------------------------------------------------------------------
# Client Config Generator (zero personal paths by default)
# ---------------------------------------------------------------------------

def build_client_config_snippet(
    *,
    python_executable: str = "python",
    server_script_path: str = "<AIMR_ROOT>/tools/mcp_server.py",
) -> dict[str, Any]:
    return {
        "mcpServers": {
            MCP_SERVER_NAME: {
                "command": python_executable,
                "args": ["-X", "utf8", server_script_path],
            }
        }
    }
