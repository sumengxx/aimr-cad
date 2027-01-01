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
        cots_standard_parts,
        engineering_materials,
        factory_release_pack,
        instruction_autofix,
        occ_acceptance,
        occ_assembly,
        occ_audit_reconstruct,
        occ_builder,
        occ_direct_edit,
        occ_kinematics_gcs,
        occ_mechanism_sim,
        occ_section_slice,
        occ_step_preview,
        occ_topology_opt,
        parametric_equations,
        schema,
        step_importer,
        vector_drawing_parser,
        workbench_fea_engine,
    )
    from drawing import gdt_engine, production_drawing
    from validation import dfm_audit
    from validation.engine import validate_compliance
except ImportError:
    from src.core import (
        app_paths,
        cots_standard_parts,
        engineering_materials,
        factory_release_pack,
        instruction_autofix,
        occ_acceptance,
        occ_assembly,
        occ_audit_reconstruct,
        occ_builder,
        occ_direct_edit,
        occ_kinematics_gcs,
        occ_mechanism_sim,
        occ_section_slice,
        occ_step_preview,
        occ_topology_opt,
        parametric_equations,
        schema,
        step_importer,
        vector_drawing_parser,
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


def _resolve_fea_material(
    material: str | None,
    *,
    e_mpa: float | None = None,
    nu: float | None = None,
    yield_mpa: float | None = None,
    density_kg_m3: float | None = None,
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
        return {
            "material_id": base["id"],
            "name": base["name"],
            "standard": base.get("standard", ""),
            "E_mpa": e_val,
            "nu": nu_val,
            "yield_mpa": y_val,
            "density_kg_m3": rho_val,
            "source": "aimr_handbook_override" if any(v is not None for v in (e_mpa, nu, yield_mpa, density_kg_m3)) else "aimr_handbook",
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
                "按国标/ISO 标准生成 12 类标准与传动件（内六角螺钉、六角螺栓、六角螺母、平垫圈、平键、滚动轴承、轴用挡圈、"
                "渐开线直齿轮、双头螺柱、圆柱定位销、孔用弹性挡圈、O形密封圈）完整工程参数与 Schema v2 指令，"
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
                        ],
                        "description": "标准/传动件类别（12 类国标/ISO 族）",
                    },
                    "spec": {"type": "string", "description": "规格（如 M10 / 6204 / 8x7 / m2z20 / 25x2.65 / 47 等）"},
                    "length_mm": {"type": "number", "description": "螺栓/螺钉/螺柱/销/键/齿宽长度（mm，可选）"},
                    "grade": {"type": "string", "description": "性能等级（如 8.8 / 10.9 / 12.9，可选）"},
                    "key_form": {"type": "string", "description": "平键型式：A / B / C（默认 A）"},
                    "shaft_d_mm": {"type": "number", "description": "平键/挡圈/齿轮配套轴径（mm，可选）"},
                    "module_mm": {"type": "number", "description": "直齿轮模数 m（mm，可选）"},
                    "teeth": {"type": "integer", "description": "直齿轮齿数 z（8..120，可选）"},
                    "face_width_mm": {"type": "number", "description": "直齿轮齿宽 b（mm，可选）"},
                    "bore_d_mm": {"type": "number", "description": "直齿轮中心孔径（mm，可选）"},
                    "pressure_angle_deg": {"type": "number", "description": "直齿轮压力角（默认 20°）"},
                    "keyway": {"type": "boolean", "description": "直齿轮是否自动切配 GB/T 1096 键槽（默认 false）"},
                    "build_step": {"type": "boolean", "description": "是否直接编译生成 3D .STEP 实体（默认 false）"},
                    "out_dir": {"type": "string", "description": "build_step=true 时的输出子目录（output/ 或授权工程工作区）"},
                },
            },
        },
        {
            "name": "build_factory_release_pack",
            "description": (
                "一键打包工厂交付归档 ZIP（STEP + DXF + GB PDF 工程图 + BOM + DFM 审查 + QA 摘要 + SHA-256 清单），"
                "并自动执行 ZIP 完整性与 SHA-256 独立验包。零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["project_name"],
                "properties": {
                    "project_name": {"type": "string", "description": "交付项目名称"},
                    "artifact_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要归档的受控产物路径列表（.step / .dxf / .pdf 等）",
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
                "纯开源 3D 二阶十节点四面体（C3D10，Gmsh + SciPy 稀疏直接求解器 + 一致质量模态特征值）结构有限元分析："
                "对任意 .STEP/.STL 实体施加固定面、集中/分布载荷向量（load_vector_n）及/或精确二次面单元一致法向压力载荷"
                "（pressure_mpa：支持外表面 face、自动识别压力容器/阀体内腔 internal_cavities、指定圆柱孔壁 radial_bore），"
                "返回最大位移、工程 Von Mises 应力（P99.5）、安全系数、力学平衡误差与前 k 阶固有频率（Hz）。纯开源零 COM。"
            ),
            "inputSchema": {
                "type": "object",
                "required": ["step_path"],
                "properties": {
                    "step_path": {"type": "string", "description": "受控目录内的 .STEP/.STP/.STL 几何文件路径"},
                    "fixed_face": {
                        "type": "string",
                        "enum": list(_VALID_FEA_FACES),
                        "description": "固定约束面（默认 x_min）",
                    },
                    "load_face": {
                        "type": "string",
                        "enum": list(_VALID_FEA_FACES),
                        "description": "施加载荷面（施加面载荷时须与 fixed_face 不同，默认 x_max）",
                    },
                    "load_vector_n": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 3,
                        "maxItems": 3,
                        "description": "施加总力向量 [Fx, Fy, Fz]（单位 N；未传 pressure_mpa 时默认 [0, 0, -500]，传了 pressure_mpa 时默认 [0, 0, 0]）",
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
    if not spec and family.lower() in {"spur_gear", "gear"} and args.get("module_mm") is not None and args.get("teeth") is not None:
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

    fixed_face = str(args.get("fixed_face") or "x_min").strip().lower()
    load_face = str(args.get("load_face") or "x_max").strip().lower()
    if fixed_face not in _VALID_FEA_FACES:
        return make_json_result({"ok": False, "error": f"无效 fixed_face：{fixed_face!r}"}, is_error=True)
    if load_face not in _VALID_FEA_FACES:
        return make_json_result({"ok": False, "error": f"无效 load_face：{load_face!r}"}, is_error=True)

    pressure_raw = args.get("pressure_mpa")
    pressure_mpa = float(pressure_raw) if pressure_raw is not None else 0.0
    if not math.isfinite(pressure_mpa):
        return make_json_result({"ok": False, "error": "pressure_mpa 必须为有限数值"}, is_error=True)
    has_pressure = abs(pressure_mpa) > 1e-12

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

    # When caller supplies pressure_mpa without explicit load_vector_n, avoid injecting a hidden -500 N point load.
    if "load_vector_n" in args and args["load_vector_n"] is not None:
        load_raw = args["load_vector_n"]
    else:
        load_raw = [0.0, 0.0, 0.0] if has_pressure else [0.0, 0.0, -500.0]
    if not isinstance(load_raw, (list, tuple)) or len(load_raw) != 3:
        return make_json_result({"ok": False, "error": "load_vector_n 必须是长度为 3 的数值数组 [Fx, Fy, Fz]"}, is_error=True)
    load_vec = np.array([float(load_raw[0]), float(load_raw[1]), float(load_raw[2])], dtype=np.float64)
    if not np.all(np.isfinite(load_vec)):
        return make_json_result({"ok": False, "error": "load_vector_n 包含非有限数值"}, is_error=True)
    has_force_vec = float(np.linalg.norm(load_vec)) > 1e-9

    if (has_force_vec or (not has_pressure)) and fixed_face == load_face:
        return make_json_result({"ok": False, "error": "fixed_face 与 load_face 不能为同一个面"}, is_error=True)
    if has_pressure and pressure_region == "face" and pressure_face == fixed_face:
        return make_json_result({"ok": False, "error": "pressure_face 与 fixed_face 不能为同一个面"}, is_error=True)

    n_modes = max(0, min(5, int(args.get("n_modes", 1))))
    if not has_force_vec and not has_pressure and n_modes == 0:
        return make_json_result(
            {"ok": False, "error": "静力学载荷为零时，请设置非零 load_vector_n、pressure_mpa 或 n_modes >= 1"},
            is_error=True,
        )

    mat = _resolve_fea_material(
        args.get("material"),
        e_mpa=float(args["e_mpa"]) if args.get("e_mpa") is not None else None,
        nu=float(args["nu"]) if args.get("nu") is not None else None,
        yield_mpa=float(args["yield_mpa"]) if args.get("yield_mpa") is not None else None,
        density_kg_m3=float(args["density_kg_m3"]) if args.get("density_kg_m3") is not None else None,
    )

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

    mesh = None
    curvature_schedule = (12, 10, 8, 0)
    last_err: Exception | None = None
    for attempt, curv_pts in enumerate(curvature_schedule):
        try:
            mesh = workbench_fea_engine.mesh_geometry_in_memory(
                geom_path,
                h_max_mm=h_max,
                extract_surface_tris=False,
                curvature_pts=curv_pts,
            )
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            if attempt < len(curvature_schedule) - 1:
                h_max = round(h_max * 1.15, 3)
                continue
            raise
        dofs_est = 3 * int(mesh["nodes"].shape[0])
        if dofs_est <= max_dofs:
            break
        scale = ((dofs_est / float(max_dofs)) ** (1.0 / 3.0)) * 1.18
        h_max = round(h_max * max(scale, 1.25), 3)
        if attempt == len(curvature_schedule) - 1:
            return make_json_result(
                {
                    "ok": False,
                    "engine": "aimr_fea_c3d10_pure_oss",
                    "sw_solver_calls": 0,
                    "error": f"网格自由度 {dofs_est} 仍超出保护上限 {max_dofs}，请增大 h_max_mm 或 max_dofs",
                },
                is_error=True,
            )
    if mesh is None and last_err is not None:
        raise last_err

    assert mesh is not None
    nodes = mesh["nodes"]
    tets = mesh["tets"]
    fixed_nodes = _select_face_nodes(nodes, fixed_face)
    load_nodes = _select_face_nodes(nodes, load_face, exclude_indices=fixed_nodes) if (has_force_vec or not has_pressure) else np.array([], dtype=np.int64)

    force_vec = np.zeros(3 * len(nodes), dtype=np.float64)
    if len(load_nodes) > 0 and has_force_vec:
        f_per_node = load_vec / float(len(load_nodes))
        force_vec[3 * load_nodes] = f_per_node[0]
        force_vec[3 * load_nodes + 1] = f_per_node[1]
        force_vec[3 * load_nodes + 2] = f_per_node[2]

    pressure_meta: dict[str, Any] | None = None
    if has_pressure:
        try:
            p_force_vec, pressure_meta = workbench_fea_engine.apply_surface_pressure(
                nodes,
                tets,
                pressure_mpa,
                pressure_region=pressure_region,
                pressure_face=pressure_face,
                bore_axis=bore_axis,
                bore_center=bore_center,
                bore_radius_mm=bore_radius_mm,
                fixed_nodes=fixed_nodes,
            )
        except ValueError as exc:
            return make_json_result(
                {
                    "ok": False,
                    "engine": "aimr_fea_c3d10_pure_oss",
                    "sw_solver_calls": 0,
                    "error": str(exc),
                },
                is_error=True,
            )
        force_vec = force_vec + p_force_vec

    solved = workbench_fea_engine.solve_tet10_elasticity(
        nodes,
        tets,
        e_mpa=float(mat["E_mpa"]),
        nu=float(mat["nu"]),
        fixed_nodes=fixed_nodes,
        force_vec=force_vec,
        density_kg_m3=float(mat["density_kg_m3"]) if n_modes > 0 else None,
        n_modes=n_modes,
    )

    eng_vm = float(solved.get("engineering_vm_mpa") or 0.0)
    yield_mpa = float(mat["yield_mpa"])
    safety_factor = round(yield_mpa / eng_vm, 3) if eng_vm > 1e-6 else None

    compact = {k: v for k, v in solved.items() if not k.startswith("_")}
    bc_payload: dict[str, Any] = {
        "fixed_face": fixed_face,
        "fixed_node_count": int(len(fixed_nodes)),
        "load_face": load_face if (has_force_vec or not has_pressure) else None,
        "load_node_count": int(len(load_nodes)),
        "load_vector_n": [round(float(x), 3) for x in load_vec],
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
