# -*- coding: utf-8 -*-
"""Projects, Immutable Versions, Deliveries, Artifacts, Diagnostics, Onboarding & Demos Router (Breakthrough 5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field, StrictInt
from starlette.concurrency import run_in_threadpool

from api.runtime_bridge import rw
from bridge import sw_compat
from core import app_paths, factory_release_pack, onboarding_demos, project_store, update_checker
from core.schema import SchemaError

router = APIRouter()

class ProjectCreateReq(BaseModel):
    name: str
    description: str = ""
    tags: list[str] | str = Field(default_factory=list)
    process_type: str = "cnc_machining"


class ProjectUpdateReq(BaseModel):
    name: str | None = None
    description: str | None = None
    tags: list[str] | str | None = None
    process_type: str | None = None
    status: str | None = None


class ArtifactAssignReq(BaseModel):
    project_id: str | None = None


class OnboardingStateReq(BaseModel):
    completed: bool | None = None
    dismissed: bool | None = None
    preferred_mode: str | None = None
    last_demo_id: str | None = None
    reset: bool = False


class DemoLaunchReq(BaseModel):
    generate_drawing: bool = True
    run_dfm: bool = True

class DraftVersionReq(BaseModel):
    instruction: dict[str, Any]
    requirements_text: str = ""
    parent_version: StrictInt | None = Field(None, ge=1)
    version_note: str = Field("", max_length=160)


class VersionDeliveryReq(BaseModel):
    revision: str | None = Field(None, max_length=24)
    designer: str = Field("AIMR-R6", max_length=64)
    material: str | None = Field(None, max_length=48)
    supply_condition: str | None = Field(None, max_length=32)
    heat_treatment: str | None = Field(None, max_length=64)
    surface_finish: str | None = Field(None, max_length=64)
    general_tolerance: str | None = Field(None, max_length=48)
    dfm_process: str | None = Field(None, max_length=32)
    auto_generate_drawings: bool = True
    run_step_brep_dfm: bool = True
    strict_gate: bool = False
    cots_items: list[dict[str, Any]] = Field(default_factory=list)
    fastener_kits: list[dict[str, Any]] = Field(default_factory=list)
    confirmed_by: str = Field("", max_length=64)
    unknown_grade_acknowledged: bool = False
    custom_density_kg_m3: float | None = None
    material_source: str = Field("", max_length=48)
    supply_condition_source: str = Field("", max_length=48)
    heat_treatment_source: str = Field("", max_length=48)
    surface_finish_source: str = Field("", max_length=48)
    general_tolerance_source: str = Field("", max_length=48)

@router.post("/api/workbench/projects/{project_id}/versions")
def save_workshop_draft(project_id: str, req: DraftVersionReq, request: Request):
    rw()._require_local_action(request, "x-aimr-versions")
    try:
        rw().validate_instruction(req.instruction)
    except (ValueError, SchemaError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return rw()._task_call(lambda: project_store.save_design_version(
        project_id, req.instruction, parent=req.parent_version, note=req.version_note,
        requirements_text=req.requirements_text, project_root=rw().PROJECT_ROOT,
    ))


@router.get("/api/workbench/projects/{project_id}/versions")
def list_workshop_versions(project_id: str, request: Request, before: int | None = None):
    rw()._require_local_origin(request)
    versions = project_store.list_design_versions(project_id, before=before, project_root=rw().PROJECT_ROOT)
    return JSONResponse({"versions": versions}, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/projects/{project_id}/versions/{version}")
def load_workshop_version(project_id: str, version: int, request: Request):
    rw()._require_local_origin(request)
    data = rw()._task_call(lambda: project_store.read_design_version(project_id, version, project_root=rw().PROJECT_ROOT))
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/projects/{project_id}/versions/{version}/step")
def download_workshop_version(project_id: str, version: int, request: Request):
    rw()._require_local_origin(request)
    data = rw()._task_call(lambda: project_store.read_design_version(
        project_id, version, download=True, project_root=rw().PROJECT_ROOT))
    return Response(data, media_type="application/step", headers={
        "Cache-Control": "no-store", "Content-Disposition": f'attachment; filename="AIMR-V{version}.step"',
    })


@router.post("/api/workbench/projects/{project_id}/versions/{version}/deliver")
async def deliver_workshop_version(project_id: str, version: int, req: VersionDeliveryReq, request: Request):
    """R6 工程交付闭环：从不可变项目版本一键产出 STEP + GB A3 生产 PDF + B-rep DFM + EBOM/MBOM + 溯源校验 6 件套 ZIP。"""
    rw()._require_local_action(request, "x-aimr-versions")

    def _exec():
        try:
            return factory_release_pack.build_version_delivery_package(
                project_id,
                version,
                revision=req.revision,
                designer=req.designer,
                material=req.material,
                supply_condition=req.supply_condition,
                heat_treatment=req.heat_treatment,
                surface_finish=req.surface_finish,
                general_tolerance=req.general_tolerance,
                dfm_process=req.dfm_process,
                auto_generate_drawings=req.auto_generate_drawings,
                run_step_brep_dfm=req.run_step_brep_dfm,
                cots_items=req.cots_items,
                fastener_kits=req.fastener_kits,
                strict_gate=req.strict_gate,
                confirmed_by=req.confirmed_by,
                unknown_grade_acknowledged=req.unknown_grade_acknowledged,
                custom_density_kg_m3=req.custom_density_kg_m3,
                material_source=req.material_source,
                supply_condition_source=req.supply_condition_source,
                heat_treatment_source=req.heat_treatment_source,
                surface_finish_source=req.surface_finish_source,
                general_tolerance_source=req.general_tolerance_source,
                project_root=rw().PROJECT_ROOT,
            )
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/projects/{project_id}/deliveries")
def list_workshop_project_deliveries(project_id: str, request: Request, limit: int = 30):
    """列出指定项目关联的 R6 工程交付包记录（按最新倒序）。"""
    rw()._require_local_origin(request)
    items = factory_release_pack.list_project_deliveries(project_id, project_root=rw().PROJECT_ROOT, limit=limit)
    return JSONResponse({"project_id": project_id, "deliveries": items}, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/projects/{project_id}/deliveries/verify")
def verify_workshop_project_deliveries(project_id: str, request: Request, limit: int = 30):
    """R8.4 项目级交付包完整性与不可变版本一致性批量复核。"""
    rw()._require_local_origin(request)
    report = factory_release_pack.verify_project_delivery_consistency(project_id, project_root=rw().PROJECT_ROOT, limit=limit)
    return JSONResponse(report, headers={"Cache-Control": "no-store"})

@router.get("/api/workbench/storage-info")
def get_workbench_storage_info():
    """返回应用安装目录与用户数据目录分离布局及 SQLite 项目库统计（零 COM）。"""
    layout = app_paths.describe_storage_layout(rw().PROJECT_ROOT)
    layout["db_stats"] = project_store.get_db_stats(project_root=rw().PROJECT_ROOT)
    return JSONResponse(layout, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/projects")
def list_workbench_projects(q: str = "", tag: str = "", status: str = "active", limit: int = 100):
    """列出本地 SQLite 项目库中的工程项目（支持关键词、标签与状态筛选）。"""
    items = project_store.list_projects(
        query=q,
        tag=tag,
        status=status,
        limit=limit,
        project_root=rw().PROJECT_ROOT,
    )
    return JSONResponse({"projects": items}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/projects")
def create_workbench_project(req: ProjectCreateReq):
    """在本地 SQLite 项目库中新建工程项目档案。"""
    try:
        rec = project_store.create_project(
            req.name,
            description=req.description,
            tags=req.tags,
            process_type=req.process_type,
            project_root=rw().PROJECT_ROOT,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(rec, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/projects/{project_id}")
def get_workbench_project(project_id: str):
    """查看指定工程项目档案及其关联的全部 CAD/图纸/发布包产物。"""
    try:
        rec = project_store.get_project(project_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(rec, headers={"Cache-Control": "no-store"})


@router.patch("/api/workbench/projects/{project_id}")
def update_workbench_project(project_id: str, req: ProjectUpdateReq):
    """更新工程项目名称、工艺、标签、说明或归档状态。"""
    try:
        rec = project_store.update_project(
            project_id,
            name=req.name,
            description=req.description,
            tags=req.tags,
            process_type=req.process_type,
            status=req.status,
            project_root=rw().PROJECT_ROOT,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(rec, headers={"Cache-Control": "no-store"})


@router.delete("/api/workbench/projects/{project_id}")
def delete_workbench_project(project_id: str):
    """删除本地 SQLite 项目档案记录（安全：绝不删除磁盘上的 CAD 文件）。"""
    try:
        res = project_store.delete_project(project_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/projects/sync-artifacts")
async def sync_workbench_project_artifacts():
    """扫描 output/ 目录中的 STEP/DXF/PDF/SLDPRT/ZIP 与项目子目录并同步至 SQLite 索引。"""
    res = await run_in_threadpool(lambda: project_store.sync_output_artifacts(project_root=rw().PROJECT_ROOT))
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/artifacts")
def list_workbench_artifacts(kind: str | None = None, project_id: str | None = None, q: str = "", limit: int = 150):
    """列出可供下拉选择器点选的本地已索引产物（STEP/DXF/PDF/SLDPRT/scan_dir/release_zip）。"""
    items = project_store.list_artifacts(
        kind=kind,
        project_id=project_id,
        query=q,
        limit=limit,
        project_root=rw().PROJECT_ROOT,
    )
    return JSONResponse({"artifacts": items}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/artifacts/{artifact_id}/assign")
def assign_workbench_artifact(artifact_id: str, req: ArtifactAssignReq):
    """将指定已索引产物归属到某个项目档案（project_id=null 则解除归属）。"""
    try:
        rec = project_store.assign_artifact_to_project(artifact_id, req.project_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(rec, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/diagnostics/export")
async def export_workbench_diagnostics():
    """一键导出严格脱敏的排错诊断 ZIP（含零 COM 自检、存储布局、库统计与脱敏日志，绝不含密钥/CAD）。"""
    res = await run_in_threadpool(lambda: project_store.export_diagnostic_bundle(project_root=rw().PROJECT_ROOT))
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/diagnostics/{diag_id}/download")
def download_workbench_diagnostics(diag_id: str):
    """安全下载指定编号的脱敏诊断包 ZIP。"""
    try:
        zp = project_store.get_diagnostic_bundle_zip(diag_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(zp, filename=zp.name, media_type="application/zip", headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/onboarding/state")
def get_workbench_onboarding_state():
    """读取首次启动 3 步新手引导状态与零 COM 本地就绪摘要。"""
    return JSONResponse(
        onboarding_demos.get_onboarding_state(project_root=rw().PROJECT_ROOT),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/workbench/onboarding/state")
def update_workbench_onboarding_state(req: OnboardingStateReq):
    """更新用户首次引导完成/跳过状态及首选使用模式。"""
    try:
        st = onboarding_demos.update_onboarding_state(
            completed=req.completed,
            dismissed=req.dismissed,
            preferred_mode=req.preferred_mode,
            last_demo_id=req.last_demo_id,
            reset=req.reset,
            project_root=rw().PROJECT_ROOT,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(st, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/demos")
def list_workbench_demos():
    """返回 3 个零 SolidWorks / 零 AI 密钥即可运行的内置开源工程示例。"""
    return JSONResponse(
        {"demos": onboarding_demos.list_demo_projects()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/workbench/demos/{demo_id}/launch")
async def launch_workbench_demo(demo_id: str, req: DemoLaunchReq | None = None):
    """一键运行内置开源示例：OpenCASCADE 3D 建模 + SQLite 归档 + DFM 体检 + GB A3 生产工程图 PDF。"""
    payload = req or DemoLaunchReq()

    def _exec():
        try:
            return onboarding_demos.launch_demo_project(
                demo_id,
                generate_drawing=payload.generate_drawing,
                run_dfm=payload.run_dfm,
                project_root=rw().PROJECT_ROOT,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"内置示例运行失败：{exc}") from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/sw-compat")
def get_workbench_sw_compat():
    """零 COM 探测本机 SolidWorks 2020–2025 中英文多版本兼容矩阵与模板状态。"""
    return JSONResponse(
        sw_compat.inspect_solidworks_compatibility(rw().PROJECT_ROOT),
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/workbench/updates/check")
async def check_workbench_updates(force: bool = False):
    """按需检查 GitHub Releases 最新版本（隐私安全、支持离线开关，永不自动下载）。"""
    res = await run_in_threadpool(
        lambda: update_checker.check_for_updates(force_refresh=bool(force), project_root=rw().PROJECT_ROOT)
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})
