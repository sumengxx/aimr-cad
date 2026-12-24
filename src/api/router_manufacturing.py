# -*- coding: utf-8 -*-
"""GD&T, GB Production/Assembly Drawings, COTS, Factory Release Pack, Mfg Primitives & DFM Router (Breakthrough 5)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from api.runtime_bridge import rw
from core import cots_standard_parts, factory_release_pack, manufacturing_primitives, workbench_case_design, workbench_language_design
from drawing import gdt_engine, production_drawing
from validation import dfm_audit

router = APIRouter()

class DfmAuditReq(BaseModel):
    instruction: dict | None = None
    step_path: str | None = None
    process: str = "cnc_machining"
    material: str | None = None
    pull_axis: str = "Z"
    options: dict[str, Any] = {}

class MfgSheetBlankReq(BaseModel):
    thickness_mm: float
    legs_mm: list[float]
    bend_angles_deg: list[float] | None = None
    bend_radius_mm: float | None = None
    k_factor: float = 0.42
    width_mm: float = 60.0


class MfgShaftReliefReq(BaseModel):
    shaft_d_mm: float
    bearing_code: str | None = None
    z_shoulder_mm: float = 0.0
    journal_side: str = "negative"
    shoulder_d_mm: float | None = None
    undercut_form: str = "F"


class MfgHoleSpecReq(BaseModel):
    spec: str
    hole_kind: str = "tapped"
    thread_depth_mm: float | None = None
    through: bool = False


class CotsPartReq(BaseModel):
    family: str
    spec: str
    length_mm: float | None = None
    grade: str | None = None
    key_form: str = "A"
    shaft_d_mm: float | None = None


class CotsFastenerKitReq(BaseModel):
    spec: str
    grip_mm: float
    bolt_family: str = "socket_head_cap_screw"
    include_nut: bool = True
    washer_count: int = 2
    qty_sets: int = 1


class FactoryReleaseReq(BaseModel):
    project_name: str = "AIMR_Factory_Release"
    revision: str = "Rev.A"
    designer: str = "AIMR-v3.8"
    scan_dir: str | None = None
    custom_parts: list[dict[str, Any]] = Field(default_factory=list)
    cots_items: list[dict[str, Any]] = Field(default_factory=list)
    fastener_kits: list[dict[str, Any]] = Field(default_factory=list)
    confirmed_by: str = Field("", max_length=64)
    unknown_grade_acknowledged: bool = False
    custom_density_kg_m3: float | None = None
    material_source: str = Field("", max_length=48)
    artifact_paths: list[str] = Field(default_factory=list)
    dfm_process: str = "cnc_machining"
    run_step_brep_dfm: bool = True
    auto_generate_drawings: bool = False
    include_drawing_dxf: bool = False
    include_assembly_drawing: bool = False


class GdtFitReq(BaseModel):
    nominal_mm: float
    fit_code: str | None = None
    hole_fit: str | None = None
    shaft_fit: str | None = None


class ProductionDrawingReq(BaseModel):
    part_name: str = "AIMR_Part"
    drawing_no: str = ""
    part_type: str = "auto"
    material: str = ""
    supply_condition: str = ""
    mass_kg: float | None = None
    step_path: str | None = None
    flat_dxf_path: str | None = None
    instruction: dict[str, Any] | None = None
    heat_treatment: str = ""
    surface_finish: str = ""
    general_tolerance: str = ""
    revision: str = "Rev.A"
    designer: str = "AIMR-v3.9"
    custom_fits: list[dict[str, Any]] = Field(default_factory=list)
    dimension_tolerances: list[dict[str, Any]] = Field(default_factory=list)
    confirm_handbook_defaults: bool = False
    material_source: str = ""
    supply_condition_source: str = ""
    heat_treatment_source: str = ""
    surface_finish_source: str = ""
    general_tolerance_source: str = ""
    confirmed_by: str = ""
    unknown_grade_acknowledged: bool = False
    custom_density_kg_m3: float | None = None
    include_section_view: bool | str = True
    section_plane: str = "auto"
    section_offset_mm: float | None = None
    export_dxf: bool = True


class AssemblyDrawingReq(BaseModel):
    assembly_id: str | None = None
    assembly_name: str = "AIMR_Assembly"
    drawing_no: str = ""
    assembly_step_path: str | None = None
    parts: list[dict[str, Any]] = Field(default_factory=list)
    mate_report: list[dict[str, Any]] = Field(default_factory=list)
    interference_summary: dict[str, Any] = Field(default_factory=dict)
    revision: str = "Rev.A"
    designer: str = "AIMR-v4.6"
    explosion_factor: float = 0.45
    export_dxf: bool = True

@router.get("/api/workbench/gdt-catalog")
def get_workbench_gdt_catalog():
    """返回 v3.9.0 国标 GB/T 1800.2 公差配合、ISO 1101 形位公差与表面粗糙度规则目录（零 COM）。"""
    return JSONResponse(gdt_engine.get_gdt_catalog(), headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/gdt-fit")
def calc_workbench_gdt_fit(req: GdtFitReq):
    """按 GB/T 1800.2 / ISO 286-2 精确查表单个公差带或孔/轴配合间隙过盈量（零 COM）。"""
    try:
        if req.hole_fit and req.shaft_fit:
            res = gdt_engine.evaluate_gb1800_fit_pair(req.nominal_mm, req.hole_fit, req.shaft_fit)
        elif req.fit_code:
            res = gdt_engine.lookup_gb1800_limit(req.nominal_mm, req.fit_code)
        else:
            raise ValueError("请提供 fit_code（如 m6）或同时提供 hole_fit + shaft_fit（如 H7 + m6）")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/production-drawing")
async def create_workbench_production_drawing(req: ProductionDrawingReq):
    """生成车间级 GB/T A3 矢量 PDF 生产工程图（含 STEP 三视图投影、GB/T 1800 配合、GD&T 框格与技术要求，零 COM）。"""
    def _exec():
        try:
            sp = factory_release_pack.resolve_safe_artifact(req.step_path, project_root=rw().PROJECT_ROOT) if req.step_path else None
            dp = factory_release_pack.resolve_safe_artifact(req.flat_dxf_path, project_root=rw().PROJECT_ROOT) if req.flat_dxf_path else None
            res = production_drawing.render_production_drawing_pdf(
                part_name=req.part_name,
                drawing_no=req.drawing_no,
                part_type=req.part_type,
                material=req.material,
                supply_condition=req.supply_condition,
                mass_kg=req.mass_kg,
                step_path=sp,
                flat_dxf_path=dp,
                instruction=req.instruction,
                heat_treatment=req.heat_treatment,
                surface_finish=req.surface_finish,
                general_tolerance=req.general_tolerance,
                revision=req.revision,
                designer=req.designer,
                custom_fits=req.custom_fits,
                dimension_tolerances=req.dimension_tolerances,
                confirm_handbook_defaults=req.confirm_handbook_defaults,
                material_source=req.material_source,
                supply_condition_source=req.supply_condition_source,
                heat_treatment_source=req.heat_treatment_source,
                surface_finish_source=req.surface_finish_source,
                general_tolerance_source=req.general_tolerance_source,
                confirmed_by=req.confirmed_by,
                unknown_grade_acknowledged=req.unknown_grade_acknowledged,
                custom_density_kg_m3=req.custom_density_kg_m3,
                include_section_view=req.include_section_view,
                section_plane=req.section_plane,
                section_offset_mm=req.section_offset_mm,
                export_dxf=req.export_dxf,
                project_root=rw().PROJECT_ROOT,
            )
            rw()._safe_register_artifact(res.get("pdf_path"), kind="pdf_drawing", meta={"drawing_id": res.get("drawing_id"), "part_name": req.part_name})
            if res.get("dxf_path"):
                rw()._safe_register_artifact(res.get("dxf_path"), kind="dxf_drawing", meta={"drawing_id": res.get("drawing_id"), "part_name": req.part_name})
            return res
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/assembly-drawing")
async def create_workbench_assembly_drawing(req: AssemblyDrawingReq):
    """生成 GB/T A3 装配工程图 PDF + 可编辑分层 CAD DXF（含爆炸序号引出与 GB/T 10609.2 明细栏，零 COM）。"""
    def _exec():
        try:
            sp = factory_release_pack.resolve_safe_artifact(req.assembly_step_path, project_root=rw().PROJECT_ROOT) if req.assembly_step_path else None
            res = production_drawing.render_assembly_drawing_pdf(
                assembly_name=req.assembly_name,
                drawing_no=req.drawing_no,
                assembly_id=req.assembly_id,
                assembly_step_path=sp,
                parts=req.parts or None,
                mate_report=req.mate_report or None,
                interference_summary=req.interference_summary or None,
                revision=req.revision,
                designer=req.designer,
                explosion_factor=req.explosion_factor,
                export_dxf=req.export_dxf,
                project_root=rw().PROJECT_ROOT,
            )
            rw()._safe_register_artifact(res.get("pdf_path"), kind="pdf_drawing", meta={"drawing_id": res.get("drawing_id"), "assembly_name": res.get("assembly_name")})
            if res.get("dxf_path"):
                rw()._safe_register_artifact(res.get("dxf_path"), kind="dxf_drawing", meta={"drawing_id": res.get("drawing_id"), "assembly_name": res.get("assembly_name")})
            return res
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/production-drawings/{drawing_id}/pdf")
def download_workbench_production_drawing_pdf(drawing_id: str):
    """安全下载指定编号的车间级 GB A3 矢量 PDF 生产工程图。"""
    try:
        pp = production_drawing.get_production_drawing_pdf(drawing_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(pp, filename=pp.name, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/production-drawings/{drawing_id}/dxf")
def download_workbench_production_drawing_dxf(drawing_id: str):
    """安全下载指定编号的可编辑分层 AutoCAD 2D 工程图 (.dxf)。"""
    try:
        dp = production_drawing.get_production_drawing_dxf(drawing_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(dp, filename=dp.name, media_type="application/dxf", headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/cots-catalog")
def get_workbench_cots_catalog():
    """返回 v3.8.0 国标 COTS 标准件全库目录（GB/T 70.1 / 5782 / 6170 / 97.1 / 1096 / 276 / 297 / 894）。"""
    return JSONResponse(cots_standard_parts.get_cots_catalog(), headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/cots-part")
def generate_workbench_cots_part(req: CotsPartReq):
    """生成真实国标 COTS 标准件规格、采购 SKU、精确单重及 Schema v2 建模指令（零 COM）。"""
    try:
        res = cots_standard_parts.generate_cots_part(
            req.family,
            req.spec,
            length_mm=req.length_mm,
            grade=req.grade,
            key_form=req.key_form,
            shaft_d_mm=req.shaft_d_mm,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/cots-fastener-kit")
def match_workbench_cots_fastener_kit(req: CotsFastenerKitReq):
    """按被连接件夹紧厚度自动配对国标螺栓长度、配套螺母与平垫圈 BOM 套装（零 COM）。"""
    try:
        res = cots_standard_parts.match_fastener_kit(
            req.spec,
            grip_mm=req.grip_mm,
            bolt_family=req.bolt_family,
            include_nut=req.include_nut,
            washer_count=req.washer_count,
            qty_sets=req.qty_sets,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/release-package")
async def create_workbench_release_package(req: FactoryReleaseReq):
    """一键打包标准中国工厂下发 6 件套 ZIP（Native CAD + STEP + 1:1 DXF + PDF + EBOM/MBOM + DFM 回执）。"""
    def _exec():
        try:
            res = factory_release_pack.build_factory_release_package(
                project_name=req.project_name,
                revision=req.revision,
                designer=req.designer,
                scan_dir=req.scan_dir,
                custom_parts=req.custom_parts,
                cots_items=req.cots_items,
                fastener_kits=req.fastener_kits,
                artifact_paths=req.artifact_paths,
                dfm_process=req.dfm_process,
                run_step_brep_dfm=req.run_step_brep_dfm,
                auto_generate_drawings=req.auto_generate_drawings,
                include_drawing_dxf=req.include_drawing_dxf,
                include_assembly_drawing=req.include_assembly_drawing,
                project_root=rw().PROJECT_ROOT,
            )
            rw()._safe_register_artifact(res.get("zip_path"), kind="release_zip", meta={"package_id": res.get("package_id"), "project_name": req.project_name})
            return res
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    res = await run_in_threadpool(_exec)
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/release-packages")
def list_workbench_release_packages():
    """列出已生成的工厂下发 6 件套发布包（按最新倒序）。"""
    return JSONResponse(
        {"packages": factory_release_pack.list_release_packages(project_root=rw().PROJECT_ROOT)},
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/workbench/release-packages/{package_id}/download")
def download_workbench_release_package(package_id: str):
    """安全下载指定编号的工厂下发 6 件套 ZIP。"""
    try:
        zp = factory_release_pack.get_release_package_zip(package_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return FileResponse(zp, filename=zp.name, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/release-packages/{package_id}/verify")
def verify_workbench_release_package(package_id: str):
    """R6 归档自校验：重开工厂交付包 ZIP 并逐文件核验 CRC-32、SHA-256、STEP/PDF 文件头与 BOM 编码。"""
    try:
        res = factory_release_pack.verify_release_package_zip(package_id, project_root=rw().PROJECT_ROOT)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/mfg-catalog")
def get_workbench_mfg_catalog():
    """返回 v3.7.0 工艺原语真源目录（SolidWorks 材质映射 / GB 攻丝底孔 / GB 6403.5 越程槽 / 标准板厚）。"""
    return JSONResponse(manufacturing_primitives.get_mfg_primitives_catalog(), headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/mfg-sheet-blank")
def calc_workbench_sheet_blank(req: MfgSheetBlankReq):
    """按 K 因子中性层公式计算钣金展开尺寸、折弯扣除与 DFM 孔距下限（零 COM）。"""
    try:
        res = manufacturing_primitives.compute_sheet_metal_flat_blank(
            thickness_mm=req.thickness_mm,
            legs_mm=req.legs_mm,
            bend_angles_deg=req.bend_angles_deg,
            bend_radius_mm=req.bend_radius_mm,
            k_factor=req.k_factor,
            width_mm=req.width_mm,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/mfg-shaft-relief")
def calc_workbench_shaft_relief(req: MfgShaftReliefReq):
    """按 SKF / GB/T 6403.5 计算轴肩磨削越程槽轮廓、最大合规圆角与轴/孔配合基线（零 COM）。"""
    try:
        res = manufacturing_primitives.skf_shaft_shoulder_spec(
            shaft_d_mm=req.shaft_d_mm,
            bearing_code=req.bearing_code,
            z_shoulder_mm=req.z_shoulder_mm,
            journal_side=req.journal_side,
            shoulder_d_mm=req.shoulder_d_mm,
            undercut_form=req.undercut_form,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/mfg-hole-spec")
def calc_workbench_hole_spec(req: MfgHoleSpecReq):
    """按 GB/T 196 / GB/T 5277 计算攻丝底孔、3.5P 丝锥余量、内六角沉孔与 HoleWizard5 映射（零 COM）。"""
    try:
        res = manufacturing_primitives.resolve_gb_hole_wizard_spec(
            req.spec,
            hole_kind=req.hole_kind,
            thread_depth_mm=req.thread_depth_mm,
            through=req.through,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/dfm-rules")
def get_workbench_dfm_rules():
    """返回工业级 5 大工艺 DFM 规则库与 SKF/GB 轴承安装速查表（零 COM）。"""
    return JSONResponse(dfm_audit.get_dfm_rules_catalog(), headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/dfm-audit")
async def run_workbench_dfm_audit(req: DfmAuditReq, request: Request):
    """工业级多工艺 DFM 体检（支持指令预审 + OpenCASCADE STEP B-rep 实测，零 COM / 零临时文件）。"""
    def _exec():
        sp = rw()._resolve_safe_output_step(req.step_path) if req.step_path else None
        return rw()._run_combined_dfm(
            instruction=req.instruction,
            step_path=sp,
            process=req.process,
            material=req.material,
            pull_axis=req.pull_axis,
            options=req.options,
        )

    try:
        res = await run_in_threadpool(_exec)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"DFM 体检执行失败: {type(exc).__name__}: {exc}") from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/{design_id}/candidates/{candidate_id}/dfm-audit")
async def run_workbench_case_candidate_dfm(design_id: str, candidate_id: str, req: DfmAuditReq, request: Request):
    """对等级 2 案例候选件执行一键工业级 DFM 体检（自动融合指令预审 + 已建 STEP B-rep 实测）。"""
    def _exec():
        plan = workbench_case_design.load_design_plan(design_id)
        cand = next((c for c in (plan.get("candidates") or []) if c.get("id") == candidate_id), None)
        if cand is None:
            raise ValueError(f"未找到候选方案：{candidate_id}")
        mat = req.material or (plan.get("task") or {}).get("material") or "Q235"
        instr = cand.get("instruction")
        step_p = None
        try:
            cand_step = workbench_case_design.resolve_candidate_file(design_id, candidate_id, "step")
            if cand_step and Path(cand_step).is_file():
                step_p = Path(cand_step)
        except Exception:
            step_p = None
        if instr is None and step_p is None:
            # Assembly candidate without single instruction: audit basic parametric metadata
            instr = {"name": f"{design_id}_{candidate_id}", "material": mat, "features": []}
        res = rw()._run_combined_dfm(
            instruction=instr,
            step_path=step_p,
            process=req.process,
            material=mat,
            pull_axis=req.pull_axis,
            options=req.options,
        )
        res["design_id"] = design_id
        res["candidate_id"] = candidate_id
        return res

    try:
        res = await run_in_threadpool(lambda: rw()._task_call(_exec))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/dfm-audit")
async def run_workbench_language_dfm(session_id: str, req: DfmAuditReq, request: Request):
    """对等级 1 自然语言设计会话的当前方案执行一键工业级 DFM 体检。"""
    def _exec():
        session = workbench_language_design.load_language_session(session_id)
        did = session.get("promoted_design_id")
        cid = session.get("selected_candidate_id") or session.get("recommended_candidate_id")
        mat = req.material or (session.get("spec") or {}).get("material") or "Q235"
        instr = None
        step_p = None
        if did and cid:
            plan = workbench_case_design.load_design_plan(did)
            cand = next((c for c in (plan.get("candidates") or []) if c.get("id") == cid), None)
            if cand:
                instr = cand.get("instruction")
            try:
                cand_step = workbench_case_design.resolve_candidate_file(did, cid, "step")
                if cand_step and Path(cand_step).is_file():
                    step_p = Path(cand_step)
            except Exception:
                step_p = None
        if instr is None:
            instr = session.get("instruction") or {"name": session_id, "material": mat, "features": []}
        res = rw()._run_combined_dfm(
            instruction=instr,
            step_path=step_p,
            process=req.process,
            material=mat,
            pull_axis=req.pull_axis,
            options=req.options,
        )
        res["session_id"] = session_id
        return res

    try:
        res = await run_in_threadpool(lambda: rw()._task_call(_exec))
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})
