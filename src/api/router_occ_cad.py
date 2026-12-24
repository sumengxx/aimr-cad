# -*- coding: utf-8 -*-
"""OpenCASCADE 3D CAD, Parametric Equations, Direct Edit, Mechanism GCS & Topology Optimization Router (Breakthrough 5)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from api.runtime_bridge import rw
from core import (
    ai_protocol,
    drawing_planner,
    factory_release_pack,
    occ_acceptance,
    occ_assembly,
    occ_builder,
    occ_direct_edit,
    occ_kinematics_gcs,
    occ_mechanism_sim,
    occ_topology_opt,
    parametric_equations,
    parametric_macros,
    part_intake,
    step_importer,
    workbench_drawings,
)
from core.schema import SchemaError

router = APIRouter()

class OccBuildReq(BaseModel):
    save_version: StrictBool = False
    version_text: str | None = None
    parent_version: StrictInt | None = Field(None, ge=1)
    version_note: str = Field("", max_length=160)
    instruction: dict[str, Any]
    param_overrides: dict[str, Any] | None = None
    project_id: str | None = None
    requirements_text: str | None = None
    geometry_requirements: dict[str, Any] | None = None
    min_wall_mm: float = 0.0
    min_floor_mm: float = 0.0


class OccAcceptReq(BaseModel):
    step_path: str | None = None
    build_id: str | None = None
    requirements_text: str | None = None
    geometry_requirements: dict[str, Any] | None = None
    min_wall_mm: float = 0.0
    min_floor_mm: float = 0.0
    coord_tol_mm: float = 0.05
    depth_tol_mm: float = 0.05
    diameter_tol_mm: float = 0.05


class OccBuildVerifyReq(BaseModel):
    save_version: StrictBool = False
    version_text: str | None = None
    parent_version: StrictInt | None = Field(None, ge=1)
    version_note: str = Field("", max_length=160)
    instruction: dict[str, Any]
    project_id: str | None = None
    requirements_text: str | None = None
    geometry_requirements: dict[str, Any] | None = None
    read_id: str | None = None
    page: StrictInt = 1
    min_wall_mm: float = 0.0
    min_floor_mm: float = 0.0
    auto_repair: bool = True
    max_repair_rounds: StrictInt = 2
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None


class PreviewStepReq(BaseModel):
    step_path: str


class ParamEvaluateReq(BaseModel):
    instruction: dict[str, Any] | None = None
    params: dict[str, Any] | None = None
    overrides: dict[str, Any] | None = None


class OccDirectEditReq(BaseModel):
    step_path: str
    operation: dict[str, Any]
    project_id: str | None = None


class OccAssemblyReq(BaseModel):
    assembly_name: str = "AIMR_OCC_Assembly"
    parts: list[dict[str, Any]] = Field(default_factory=list)
    demo_preset: str | None = None
    check_interference: bool = True
    auto_classify_threads: bool = True
    threaded_mates: list[dict[str, Any]] | None = None
    motion_joints: list[dict[str, Any]] | None = None
    params: dict[str, Any] | None = None
    param_overrides: dict[str, Any] | None = None
    project_id: str | None = None


class MechanismSolveReq(BaseModel):
    bodies: list[dict[str, Any]]
    constraints: list[dict[str, Any]]
    driver: dict[str, Any] | None = None
    pos_tol_mm: float = 0.02
    ang_tol_deg: float = 0.05


class MechanismBuildReq(BaseModel):
    mechanism_name: str = "AIMR_Mechanism"
    demo_preset: str | None = None
    parts: list[dict[str, Any]] = Field(default_factory=list)
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    driver: dict[str, Any] | None = None
    check_collision: bool = True
    collision_samples: int = 12
    ignored_pairs: list[list[str]] | None = None
    project_id: str | None = None


class MacroBuildReq(BaseModel):
    params: dict[str, Any] = Field(default_factory=dict)


class TopologyOptReq(BaseModel):
    preset: str | None = None
    name: str | None = None
    origin_mm: list[float] | None = None
    domain_mm: list[float] | None = None
    grid: list[int] | None = None
    step_path: str | None = None
    material: str | None = None
    E_mpa: float | None = None
    nu: float | None = None
    density_kg_m3: float | None = None
    volume_fraction: float | None = None
    penalty: float = 3.0
    filter_radius_voxels: float = 1.5
    max_iterations: int = 32
    tol_change: float = 0.01
    symmetry: str | None = None
    supports: list[dict[str, Any]] | None = None
    loads: list[dict[str, Any]] | None = None
    passive_boxes: list[list[float]] | None = None
    void_boxes: list[list[float]] | None = None
    export_step: bool = True
    project_id: str | None = None

@router.post("/api/workbench/occ-build")
async def run_workbench_occ_build(req: OccBuildReq, request: Request):
    """纯开源 OpenCASCADE 3D 建模（无需 SolidWorks）：输出 .STEP + .STL + WebGL 网格 + 可选 1:1 钣金 DXF。"""
    rw()._check_version_request(req, request)
    return await _build_occ_response(req)


async def _build_occ_response(req: OccBuildReq, source_task=None):
    rw()._require_resolved_dimensions(req.instruction)

    def _exec():
        try:
            res = occ_builder.build_part_occ(
                req.instruction,
                project_root=rw().PROJECT_ROOT,
                source_task=source_task,
                requirements_text=req.requirements_text,
                geometry_requirements=req.geometry_requirements,
                min_wall_mm=float(req.min_wall_mm or 0.0),
                min_floor_mm=float(req.min_floor_mm or 0.0),
                param_overrides=req.param_overrides,
            )
            meta = {"build_id": res["build_id"], "name": res["name"], "accepted": res["accepted"]}
            if source_task:
                meta["source_task"] = source_task
                res["instruction"] = req.instruction
            rw()._safe_register_artifact(res.get("step"), kind="step", project_id=req.project_id, meta=meta)
            if res.get("flat_dxf"):
                rw()._safe_register_artifact(res.get("flat_dxf"), kind="dxf", project_id=req.project_id, meta={"build_id": res.get("build_id")})
            if res.get("step"):
                rw()._safe_register_artifact(Path(res["step"]).parent, kind="scan_dir", name=f"{res.get('name')} ({res.get('build_id')})", project_id=req.project_id, meta={"build_id": res.get("build_id")})
            rw()._record_occ_version(req, res)
            return res
        except (SchemaError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"OpenCASCADE 建模失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/occ-accept")
async def accept_workbench_occ_step(req: OccAcceptReq):
    """独立重开 STEP 实体，核验坐标方向、孔位、盲孔/盲槽深度与剩余壁厚（零 AI / 零 COM）。"""
    def _exec():
        try:
            if req.build_id:
                sp = occ_builder.get_occ_build_file(req.build_id, "step", project_root=rw().PROJECT_ROOT)
            elif req.step_path:
                sp = factory_release_pack.resolve_safe_artifact(req.step_path, project_root=rw().PROJECT_ROOT)
            else:
                raise ValueError("请提供 build_id 或 step_path。")
            res = occ_acceptance.evaluate_step_acceptance(
                sp,
                requirements_text=req.requirements_text,
                requirements=req.geometry_requirements,
                coord_tol_mm=float(req.coord_tol_mm),
                depth_tol_mm=float(req.depth_tol_mm),
                diameter_tol_mm=float(req.diameter_tol_mm),
                min_wall_mm=float(req.min_wall_mm or 0.0),
                min_floor_mm=float(req.min_floor_mm or 0.0),
            )
            res["ai_feedback"] = (
                occ_acceptance.format_acceptance_feedback_for_ai(res)
                if not res.get("passed")
                else ""
            )
            return res
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/occ-build-verify")
async def build_and_verify_workbench_occ(req: OccBuildVerifyReq, request: Request):
    """建后独立 STEP 几何验收 + 实测偏差驱动的有界 AI 自动修模闭环（保留原始需求、初版失败与修模记录）。"""
    rw()._check_version_request(req, request)
    rw()._require_resolved_dimensions(req.instruction)

    use_ai = bool(
        req.auto_repair
        and (
            request.headers.get("authorization") is not None
            or req.provider is not None
            or req.model is not None
            or req.base_url is not None
            or req.fallback_models is not None
            or request.headers.get(rw()._AI_SETTINGS_HEADER) == "1"
        )
    )
    cfg = rw()._ResolvedAIConfig(req.provider, req.model, request.headers.get("authorization"), req.base_url, req.fallback_models)
    if use_ai:
        rw()._require_local_origin(request, check_peer=True)
        cfg = rw()._resolve_ai_config(req, request)
    provider, model, authorization = cfg.provider, cfg.model, cfg.authorization
    extra_ai_kw = cfg.extra_kwargs()

    drawing_png = None
    if req.read_id:
        try:
            drawing_png = workbench_drawings.preview_page(rw()._TASKS, req.read_id, max(1, int(req.page or 1)))
        except Exception:                             # noqa: BLE001
            drawing_png = None

    repair_fn = None
    if req.auto_repair and authorization is not None and provider and model:
        import time as _time
        from core.llm_client import REPAIR_PROMPT_V2, SYSTEM_PROMPT_V2

        started = _time.monotonic()

        def _acceptance_repair(cur_instr, feedback_text, diag_detail, round_idx):
            if (_time.monotonic() - started) >= 120:
                raise TimeoutError("post-build acceptance repair time budget reached")
            if drawing_png is not None:
                mm_res = drawing_planner.repair_instruction_multimodal(
                    cur_instr,
                    {
                        "stage": "step_acceptance",
                        "step": f"读图建后 STEP 几何实测偏差多模态修模（第 {round_idx} 轮）",
                        "message": feedback_text[:2200],
                        "sw_detail": diag_detail,
                    },
                    provider=provider,
                    model=model,
                    authorization=authorization,
                    drawing_source=drawing_png,
                    max_rounds=1,
                    timeout=part_intake._LLM_TIMEOUT,
                    **extra_ai_kw,
                )
                return mm_res["instruction"]
            user_repair = REPAIR_PROMPT_V2.format(
                stage="step_acceptance",
                step=f"建后 STEP 几何实测偏差定向修模（第 {round_idx} 轮）",
                message=feedback_text[:2200],
                sw_detail=json.dumps(diag_detail, ensure_ascii=False, default=str)[:5000],
                instruction=json.dumps(cur_instr, ensure_ascii=False, indent=2),
            )
            return part_intake.complete_text_json(
                provider, model, authorization, SYSTEM_PROMPT_V2,
                user_repair, timeout=part_intake._LLM_TIMEOUT, temperature=0, **extra_ai_kw,
            )

        repair_fn = _acceptance_repair

    def _exec():
        try:
            res = ai_protocol.build_and_verify_with_repair(
                req.instruction,
                requirements_text=req.requirements_text,
                geometry_requirements=req.geometry_requirements,
                repair_fn=repair_fn,
                max_repair_rounds=int(req.max_repair_rounds),
                min_wall_mm=float(req.min_wall_mm or 0.0),
                min_floor_mm=float(req.min_floor_mm or 0.0),
                project_root=rw().PROJECT_ROOT,
            )
            res["used_vision_repair"] = bool(drawing_png is not None and res.get("repair_rounds", 0) > 0)
            if res.get("step"):
                meta = {
                    "build_id": res.get("build_id"),
                    "name": res.get("name"),
                    "accepted": res.get("accepted"),
                    "repaired": res.get("repaired"),
                }
                rw()._safe_register_artifact(res.get("step"), kind="step", project_id=req.project_id, meta=meta)
                rw()._safe_register_artifact(
                    Path(res["step"]).parent,
                    kind="scan_dir",
                    name=f"{res.get('name')} ({res.get('build_id')})",
                    project_id=req.project_id,
                    meta={"build_id": res.get("build_id")},
                )
            rw()._record_occ_version(req, res)
            return res
        except (SchemaError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except part_intake.ProviderError as exc:
            raise HTTPException(502, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"OpenCASCADE 建后验收或修模失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/occ-builds/{build_id}/file/{kind}")
def download_workbench_occ_build_file(build_id: str, kind: str):
    """安全下载或加载指定 OCC 建模记录的 step / stl / mesh / dxf 文件。"""
    try:
        fp = occ_builder.get_occ_build_file(build_id, kind, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    media = "application/json" if kind.lower() == "mesh" else "application/octet-stream"
    return FileResponse(fp, filename=fp.name, media_type=media, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/preview-step")
async def preview_workbench_step_3d(req: PreviewStepReq):
    """将项目 output/ 内任意 .STEP 实体实时转为 WebGL 三角面 + B-rep 棱边预览数据（零 COM）。"""
    def _exec():
        try:
            sp = factory_release_pack.resolve_safe_artifact(req.step_path, project_root=rw().PROJECT_ROOT)
            return occ_builder.extract_step_preview_mesh(sp)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/import-step")
async def import_workbench_external_step(request: Request, filename: str = ""):
    """导入任意外部 .STEP/.STP 实体至本地工作台（支持原始字节流或 JSON base64/text，零 COM、零 AI 额度）。"""
    import base64

    raw_body = await request.body()
    ctype = (request.headers.get("content-type") or "").lower()
    eff_name = str(filename or request.headers.get("x-aimr-filename") or "").strip()
    step_bytes: bytes
    if "application/json" in ctype:
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise HTTPException(400, f"JSON 请求体无效：{exc}") from exc
        if not isinstance(payload, dict):
            raise HTTPException(400, "JSON 请求体必须为对象。")
        eff_name = str(payload.get("filename") or eff_name or "Imported_Part.step").strip()
        if payload.get("content_base64"):
            try:
                step_bytes = base64.b64decode(str(payload["content_base64"]), validate=True)
            except Exception as exc:
                raise HTTPException(400, f"Base64 STEP 数据无效：{exc}") from exc
        elif isinstance(payload.get("content_text"), str):
            step_bytes = payload["content_text"].encode("utf-8")
        else:
            raise HTTPException(400, "请提供 content_base64 或 content_text 字段。")
    else:
        eff_name = eff_name or "Imported_Part.step"
        step_bytes = raw_body

    def _exec():
        try:
            res = step_importer.import_external_step_bytes(
                eff_name, step_bytes, project_root=rw().PROJECT_ROOT,
            )
            rw()._safe_register_artifact(
                res.get("step_path"),
                kind="step_model",
                meta={"import_id": res.get("import_id"), "part_name": res.get("part_name"), "source": "external_import"},
            )
            return res
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/imported-steps/{import_id}/step")
def download_workbench_imported_step(import_id: str):
    """安全下载已导入的外部 STEP 实体文件。"""
    try:
        sp = step_importer.get_imported_step_path(import_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(sp, filename=sp.name, media_type="application/step", headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/params/evaluate")
async def evaluate_workbench_params(req: ParamEvaluateReq):
    """安全求值全局参数方程与零件指令表达式（AST 沙箱，零 COM、零 AI 额度）。"""
    try:
        if isinstance(req.instruction, dict):
            instr = dict(req.instruction)
            if isinstance(req.params, dict):
                instr["params"] = req.params
            res = parametric_equations.resolve_parametric_instruction(instr, overrides=req.overrides)
            return JSONResponse({"ok": True, "sw_solver_calls": 0, **res}, headers={"Cache-Control": "no-store"})
        solved = parametric_equations.solve_parameter_table(req.params or {}, overrides=req.overrides)
        return JSONResponse({"ok": True, "sw_solver_calls": 0, "resolved_params": solved["values"], **solved}, headers={"Cache-Control": "no-store"})
    except parametric_equations.ParametricEquationError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/api/workbench/step-topology")
async def inspect_workbench_step_topology(req: PreviewStepReq):
    """提取任意受控 .STEP 实体的 B-rep face_id / edge_id 拓扑结构（零 COM）。"""
    def _exec():
        try:
            return occ_direct_edit.inspect_step_topology(req.step_path, project_root=rw().PROJECT_ROOT)
        except (ValueError, PermissionError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/occ-direct-edit")
async def apply_workbench_occ_direct_edit(req: OccDirectEditReq):
    """对任意受控 .STEP 实体执行选面/选边直接 3D 建模（打孔/拉伸/挖槽/圆角/倒角/改孔径，零 COM）。"""
    def _exec():
        try:
            res = occ_direct_edit.apply_direct_step_edit(
                req.step_path,
                req.operation,
                project_root=rw().PROJECT_ROOT,
            )
            rw()._safe_register_artifact(
                res.get("step_path"),
                kind="step_model",
                project_id=req.project_id,
                meta={"edit_id": res.get("edit_id"), "operation": res.get("operation")},
            )
            return res
        except (ValueError, PermissionError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"直接建模执行失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/occ-direct-edits/{edit_id}/file/{kind}")
def download_workbench_direct_edit_file(edit_id: str, kind: str):
    """安全下载直接建模生成的 step / stl / mesh 文件。"""
    try:
        fp = occ_direct_edit.get_direct_edit_file(edit_id, kind, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    media = "application/json" if kind.lower() == "mesh" else "application/octet-stream"
    return FileResponse(fp, filename=fp.name, media_type=media, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/mechanism/solve")
async def solve_workbench_mechanism_gcs(req: MechanismSolveReq):
    """纯开源 SciPy 3D 刚体闭环几何约束求解器（SE(3) 连续分支跟踪，零 COM、零 AI 额度）。"""
    def _exec():
        try:
            return occ_kinematics_gcs.solve_mechanism_trajectory(
                req.bodies,
                req.constraints,
                driver=req.driver,
                pos_tol_mm=float(req.pos_tol_mm),
                ang_tol_deg=float(req.ang_tol_deg),
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"闭环机构 GCS 求解失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/mechanism/build")
async def build_workbench_mechanism(req: MechanismBuildReq):
    """纯开源 OpenCASCADE 闭环机构 3D 装配、全周期耦合碰撞扫掠与 6-DOF 动画网格导出（零 COM）。"""
    def _exec():
        try:
            if req.demo_preset:
                res = occ_mechanism_sim.build_demo_mechanism(
                    req.demo_preset,
                    check_collision=req.check_collision,
                    collision_samples=max(2, min(36, int(req.collision_samples or 12))),
                    project_root=rw().PROJECT_ROOT,
                )
            else:
                res = occ_mechanism_sim.build_occ_mechanism_assembly(
                    req.mechanism_name,
                    req.parts,
                    req.constraints,
                    driver=req.driver,
                    check_collision=req.check_collision,
                    collision_samples=max(2, min(36, int(req.collision_samples or 12))),
                    ignored_pairs=req.ignored_pairs,
                    project_root=rw().PROJECT_ROOT,
                )
            rw()._safe_register_artifact(
                res.get("step"),
                kind="step",
                name=res.get("mechanism_name"),
                project_id=req.project_id,
                meta={"mechanism_id": res.get("mechanism_id"), "overall_status": res.get("overall_status")},
            )
            return res
        except (SchemaError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"闭环机构 3D 仿真构建失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/mechanism/{mech_id}/file/{kind}")
def download_workbench_mechanism_file(mech_id: str, kind: str):
    """安全下载闭环机构仿真的 step / mesh 文件。"""
    try:
        fp = occ_mechanism_sim.get_occ_mechanism_file(mech_id, kind, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    media = "application/json" if kind.lower() == "mesh" else "application/octet-stream"
    return FileResponse(fp, filename=fp.name, media_type=media, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/occ-assembly/build")
async def build_workbench_occ_assembly(req: OccAssemblyReq):
    """纯开源 OpenCASCADE 多零件 3D 装配、爆炸视图网格导出与精确布尔干涉检测（零 SolidWorks COM）。"""
    if not req.demo_preset:
        for component in req.parts or []:
            if isinstance(component.get("instruction"), dict):
                rw()._require_resolved_dimensions(component["instruction"])

    def _exec():
        try:
            if req.demo_preset:
                res = occ_assembly.build_demo_assembly(
                    req.demo_preset, project_root=rw().PROJECT_ROOT,
                    check_interference=req.check_interference,
                    auto_classify_threads=req.auto_classify_threads,
                )
            else:
                res = occ_assembly.build_occ_assembly(
                    req.assembly_name,
                    req.parts,
                    check_interference=req.check_interference,
                    auto_classify_threads=req.auto_classify_threads,
                    threaded_mates=req.threaded_mates,
                    motion_joints=req.motion_joints,
                    params=req.params,
                    param_overrides=req.param_overrides,
                    project_root=rw().PROJECT_ROOT,
                )
            rw()._safe_register_artifact(
                res.get("step"),
                kind="step",
                name=res.get("assembly_name"),
                project_id=req.project_id,
                meta={"assembly_id": res.get("assembly_id"), "part_count": res.get("part_count")},
            )
            return res
        except (SchemaError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"OpenCASCADE 多件装配失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/occ-assembly/{asm_id}/file/{kind}")
def download_workbench_occ_assembly_file(asm_id: str, kind: str):
    """安全下载或加载指定纯开源多件装配记录的 step / mesh 文件。"""
    try:
        fp = occ_assembly.get_occ_assembly_file(asm_id, kind, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    media = "application/json" if kind.lower() == "mesh" else "application/octet-stream"
    return FileResponse(fp, filename=fp.name, media_type=media, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/macros")
def list_workbench_macros():
    """列出可跨结构复用的参数化子装配与 Schema v2 特征宏模板（零 COM）。"""
    return JSONResponse({"macros": parametric_macros.list_macros()}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/macros/{macro_id}/build")
async def build_workbench_macro(macro_id: str, req: MacroBuildReq | None = None):
    """基于纯开源 OpenCASCADE 实建指定参数化宏模板样例（零 COM）。"""
    payload = req or MacroBuildReq()

    def _exec():
        try:
            return parametric_macros.build_macro_demo(macro_id, payload.params, project_root=rw().PROJECT_ROOT)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"参数化宏建模失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/topology/presets")
def list_workbench_topology_presets():
    """列出零额度纯开源 3D SIMP 轻量拓扑优化预设目录（零 COM）。"""
    return JSONResponse({"presets": occ_topology_opt.get_topology_presets_catalog()}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/topology/optimize")
async def run_workbench_topology_optimization(req: TopologyOptReq):
    """纯开源 3D HEX8 SIMP 轻量拓扑优化 + OpenCASCADE 水密 STEP 重构与 0/1 二值物理复核（零 COM）。"""
    def _exec():
        try:
            safe_step = None
            if req.step_path:
                safe_step = rw()._resolve_safe_output_step(req.step_path)
            res = occ_topology_opt.run_topology_optimization_3d(
                preset=req.preset,
                name=req.name,
                origin_mm=req.origin_mm,
                domain_mm=req.domain_mm,
                grid=req.grid,
                step_path=safe_step,
                material=req.material,
                E_mpa=req.E_mpa,
                nu=req.nu,
                density_kg_m3=req.density_kg_m3,
                volume_fraction=req.volume_fraction,
                penalty=req.penalty,
                filter_radius_voxels=req.filter_radius_voxels,
                max_iterations=req.max_iterations,
                tol_change=req.tol_change,
                symmetry=req.symmetry,
                supports=req.supports,
                loads=req.loads,
                passive_boxes=req.passive_boxes,
                void_boxes=req.void_boxes,
                export_step=req.export_step,
                project_root=rw().PROJECT_ROOT,
            )
            rw()._safe_register_artifact(
                res.get("step"),
                kind="step",
                name=res.get("name"),
                project_id=req.project_id,
                meta={
                    "topo_id": res.get("topo_id"),
                    "mass_reduction_pct": res.get("mass_reduction_pct"),
                    "overall_status": res.get("overall_status"),
                },
            )
            return res
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"3D SIMP 拓扑优化失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/topology/{topo_id}/file/{kind}")
def download_workbench_topology_file(topo_id: str, kind: str):
    """安全下载 3D SIMP 拓扑优化产出的 step / mesh 文件。"""
    try:
        fp = occ_topology_opt.get_topology_opt_file(topo_id, kind, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    media = "application/json" if kind.lower() == "mesh" else "application/octet-stream"
    return FileResponse(fp, filename=fp.name, media_type=media, headers={"Cache-Control": "no-store"})
