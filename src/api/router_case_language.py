# -*- coding: utf-8 -*-
"""Case Library, Case Design, FEA/Redesign Loop & Language Design FastAPI Router (Breakthrough 5)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, StrictBool, StrictInt
from starlette.concurrency import run_in_threadpool

from api.runtime_bridge import rw
from core import workbench_case_design, workbench_case_library, workbench_fea_engine, workbench_language_design

router = APIRouter()

class CaseRegisterReq(BaseModel):
    title: str
    function: str = "custom_part_reuse"
    function_label: str | None = None
    source: str = "用户工作台沉淀"
    material_id: str | None = None
    notes: str = ""
    limitations: list[str] | None = None
    instruction: dict[str, Any]
    native_path: str | None = None
    measured_dims_mm: list[float] | None = None
    measured_volume_mm3: float | None = None


class CaseDesignPlanReq(BaseModel):
    task_name: str | None = None
    case_id: str | None = None
    function: str | None = None
    material_id: str | None = None
    ranking_mode: str = "min_mass"
    interface: dict[str, Any] = {}
    variants: dict[str, Any] = {}
    loads: dict[str, Any] = {}
    limits: dict[str, Any] = {}
    envelope: dict[str, Any] = {}


class CaseCandidateBuildReq(BaseModel):
    draw_part: StrictBool = False
    draw_assembly: StrictBool = False


class CaseBatchBuildReq(BaseModel):
    candidate_ids: list[str] | None = None
    top_k: StrictInt = 2
    draw_part: StrictBool = False
    draw_assembly: StrictBool = True


class CaseCandidateFeaAuditReq(BaseModel):
    evidence: dict[str, Any]


@router.get("/api/workbench/case-library")
def get_workbench_case_library(request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    return JSONResponse(
        workbench_case_library.full_library_snapshot(project_root=rw().PROJECT_ROOT),
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/workbench/case-library/register")
def register_workbench_case(req: CaseRegisterReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    rec = rw()._task_call(
        lambda: workbench_case_library.register_custom_case(
            req.model_dump(),
            project_root=rw().PROJECT_ROOT,
        )
    )
    return JSONResponse(rec, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/case-designs")
def list_workbench_case_designs(request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    rows = workbench_case_design.list_design_plans()
    return JSONResponse({"designs": rows}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/plan")
def create_workbench_case_design_plan(req: CaseDesignPlanReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    plan = rw()._task_call(workbench_case_design.create_design_plan, req.model_dump())
    return JSONResponse(plan, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/case-designs/{design_id}")
def get_workbench_case_design(design_id: str, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    plan = rw()._task_call(workbench_case_design.load_design_plan, design_id)
    return JSONResponse(plan, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/{design_id}/candidates/{candidate_id}/build")
async def build_workbench_case_candidate(
    design_id: str,
    candidate_id: str,
    req: CaseCandidateBuildReq,
    request: Request,
):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    native_pid = rw()._bound_native_pid()
    if not native_pid:
        raise HTTPException(409, "请先点击顶部「一键启动 / 绑定 SolidWorks」绑定 SolidWorks PID 后再执行真机建模。")

    def _run():
        with rw()._BUILD_LOCK:
            try:
                nb = workbench_case_design.build_design_candidate(
                    design_id,
                    candidate_id,
                    draw_part=bool(req.draw_part),
                    draw_assembly=bool(req.draw_assembly),
                )
            except RuntimeError as exc:
                msg = str(exc)
                code = 409 if ("REQUIRES_REVIEW" in msg or "AIMR_NATIVE_PID" in msg or "GUARD" in msg) else 500
                raise HTTPException(code, msg) from exc
            updated = workbench_case_design.load_design_plan(design_id)
            return {"native_build": nb, "plan": updated}

    result = await run_in_threadpool(lambda: rw()._task_call(_run))
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/{design_id}/build-batch")
async def build_workbench_case_batch(
    design_id: str,
    req: CaseBatchBuildReq,
    request: Request,
):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    native_pid = rw()._bound_native_pid()
    if not native_pid:
        raise HTTPException(409, "请先点击顶部「一键启动 / 绑定 SolidWorks」绑定 SolidWorks PID 后再执行批量真机建模。")

    def _run():
        with rw()._BUILD_LOCK:
            return workbench_case_design.build_candidates_batch(
                design_id,
                candidate_ids=req.candidate_ids,
                top_k=int(req.top_k),
                draw_part=bool(req.draw_part),
                draw_assembly=bool(req.draw_assembly),
            )

    result = await run_in_threadpool(lambda: rw()._task_call(_run))
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/case-designs/{design_id}/delivery-zip")
def download_workbench_case_delivery_zip(design_id: str, request: Request):
    zip_path = rw()._task_call(workbench_case_design.build_delivery_zip, design_id)
    return FileResponse(zip_path, filename=zip_path.name, headers={"Cache-Control": "no-store"})


class CaseCandidateFeaRunReq(BaseModel):
    part_key: str | None = None


class FeaRedesignLoopReq(BaseModel):
    start_candidate_id: str | None = None
    max_iterations: StrictInt = 3
    draw_part: StrictBool = False
    draw_assembly: StrictBool = False
    part_key: str | None = None


@router.get("/api/workbench/disk-budget")
def get_workbench_disk_budget(request: Request):
    """Zero-COM disk health & independent FEA runtime budget readout."""
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    return JSONResponse(workbench_fea_engine.get_disk_budget_status(rw().PROJECT_ROOT), headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/{design_id}/candidates/{candidate_id}/run-fea")
async def run_workbench_case_candidate_fea(
    design_id: str,
    candidate_id: str,
    req: CaseCandidateFeaRunReq,
    request: Request,
):
    """Run independent lightweight 3D C3D10 FEA (Gmsh+SciPy, zero SW solver calls) & bind audit."""
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    res = await run_in_threadpool(
        lambda: rw()._task_call(
            lambda: workbench_case_design.run_candidate_independent_fea(
                design_id,
                candidate_id,
                part_key=req.part_key,
            )
        )
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/{design_id}/fea-redesign-loop")
async def run_workbench_case_fea_redesign_loop(
    design_id: str,
    req: FeaRedesignLoopReq,
    request: Request,
):
    """Autonomous 3D FEA-driven closed-loop redesign: Build -> C3D10 Static+Modal FEA -> Escalate -> Verify."""
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)

    def _run():
        with rw()._BUILD_LOCK:
            try:
                return workbench_case_design.run_case_fea_redesign_loop(
                    design_id,
                    start_candidate_id=req.start_candidate_id,
                    max_iterations=int(req.max_iterations),
                    draw_part=bool(req.draw_part),
                    draw_assembly=bool(req.draw_assembly),
                    part_key=req.part_key,
                )
            except RuntimeError as exc:
                msg = str(exc)
                code = 409 if ("REQUIRES_REVIEW" in msg or "AIMR_NATIVE_PID" in msg or "GUARD" in msg) else 500
                raise HTTPException(code, msg) from exc

    res = await run_in_threadpool(lambda: rw()._task_call(_run))
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/case-designs/{design_id}/candidates/{candidate_id}/audit-fea")
def audit_workbench_case_candidate_fea(
    design_id: str,
    candidate_id: str,
    req: CaseCandidateFeaAuditReq,
    request: Request,
):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    audit_res = rw()._task_call(
        workbench_case_design.audit_candidate_external_fea,
        design_id,
        candidate_id,
        req.evidence,
    )
    updated = rw()._task_call(workbench_case_design.load_design_plan, design_id)
    return JSONResponse({"audit": audit_res, "plan": updated}, headers={"Cache-Control": "no-store"})

@router.get("/api/workbench/case-designs/{design_id}/report")
def download_workbench_case_design_report(design_id: str, request: Request, format: str = "md"):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER) if request.headers.get(rw()._AI_SETTINGS_HEADER) else None
    plan = rw()._task_call(workbench_case_design.load_design_plan, design_id)
    if str(format).lower() == "json":
        return JSONResponse(
            plan,
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{design_id}_plan.json"',
            },
        )
    md = workbench_case_design.render_design_report_markdown(plan)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{design_id}_report.md"',
        },
    )


@router.get("/api/workbench/case-designs/{design_id}/candidates/{candidate_id}/files/{role}")
def download_workbench_case_candidate_file(design_id: str, candidate_id: str, role: str, request: Request):
    path = rw()._task_call(workbench_case_design.resolve_candidate_file, design_id, candidate_id, role)
    return FileResponse(path, filename=path.name, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Level 1 (M5): Language-Driven Engineering Design & Multi-Round Optimization
# ---------------------------------------------------------------------------

class LanguageDesignCreateReq(BaseModel):
    prompt: str
    case_id_hint: str | None = None
    route_mode: str = "auto"
    synthesis_mode: str = "auto"


class LanguageDesignClarifyReq(BaseModel):
    answer_text: str = ""
    structured_answers: dict[str, Any] = {}
    confirm_defaults_for_remaining: StrictBool = False


class LanguageDesignOptimizeReq(BaseModel):
    max_rounds: StrictInt = 3
    allow_assumptions: StrictBool = False
    synthesis_mode: str | None = None


class LanguageDesignBuildReq(BaseModel):
    draw_part: StrictBool = True
    draw_assembly: StrictBool = True


class LanguageDesignPromoteReq(BaseModel):
    title: str | None = None


@router.get("/api/workbench/language-designs/examples")
def get_workbench_language_examples(request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    return JSONResponse(
        {
            "examples": workbench_language_design.LEVEL1_EXAMPLES,
            "sessions": workbench_language_design.list_language_sessions(),
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/api/workbench/language-designs")
def list_workbench_language_designs(request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    return JSONResponse(
        {"sessions": workbench_language_design.list_language_sessions()},
        headers={"Cache-Control": "no-store"},
    )


@router.post("/api/workbench/language-designs")
def create_workbench_language_design(req: LanguageDesignCreateReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    session = rw()._task_call(
        lambda: workbench_language_design.create_language_session(
            req.prompt,
            case_id_hint=req.case_id_hint,
            route_mode=req.route_mode,
            synthesis_mode=req.synthesis_mode,
        )
    )
    return JSONResponse({"session": session, "final_plan": None}, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/language-designs/{session_id}")
def get_workbench_language_design(session_id: str, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    session = rw()._task_call(lambda: workbench_language_design.load_language_session(session_id))
    final_plan = None
    did = session.get("final_design_id")
    if did:
        try:
            final_plan = workbench_case_design.load_design_plan(did)
        except FileNotFoundError:
            final_plan = None
    return JSONResponse({"session": session, "final_plan": final_plan}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/clarify")
def clarify_workbench_language_design(session_id: str, req: LanguageDesignClarifyReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    session = rw()._task_call(
        lambda: workbench_language_design.answer_clarification(
            session_id,
            answer_text=req.answer_text,
            structured_answers=req.structured_answers,
            confirm_defaults_for_remaining=bool(req.confirm_defaults_for_remaining),
        )
    )
    return JSONResponse({"session": session}, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/optimize")
async def optimize_workbench_language_design(session_id: str, req: LanguageDesignOptimizeReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    res = await run_in_threadpool(
        lambda: rw()._task_call(
            lambda: workbench_language_design.run_language_optimization(
                session_id,
                max_rounds=int(req.max_rounds),
                allow_assumptions=bool(req.allow_assumptions),
                synthesis_mode=req.synthesis_mode,
            )
        )
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/promote-case")
def promote_workbench_language_design_case(session_id: str, req: LanguageDesignPromoteReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    res = rw()._task_call(
        lambda: workbench_language_design.promote_session_to_case_library(
            session_id,
            title=req.title,
            project_root=rw().PROJECT_ROOT,
        )
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/build")
async def build_workbench_language_design(session_id: str, req: LanguageDesignBuildReq, request: Request):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    # Fail fast with HTTP 422 before checking SolidWorks PID if session is infeasible or unoptimized
    cur = rw()._task_call(lambda: workbench_language_design.load_language_session(session_id))
    if cur.get("status") not in ("optimized", "verified_native"):
        raise HTTPException(422, "当前会话尚未产生可行优化方案（无解方案不得进入真机交付）。")
    native_pid = rw()._bound_native_pid()
    if not native_pid:
        raise HTTPException(409, "请先点击顶部「一键启动 / 绑定 SolidWorks」绑定 SolidWorks PID 后再执行真机建模。")

    def _run():
        with rw()._BUILD_LOCK:
            try:
                return workbench_language_design.build_language_optimal_design(
                    session_id,
                    draw_part=bool(req.draw_part),
                    draw_assembly=bool(req.draw_assembly),
                )
            except RuntimeError as exc:
                msg = str(exc)
                code = 409 if ("REQUIRES_REVIEW" in msg or "AIMR_NATIVE_PID" in msg or "GUARD" in msg) else 500
                raise HTTPException(code, msg) from exc

    result = await run_in_threadpool(lambda: rw()._task_call(_run))
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/run-fea")
async def run_workbench_language_fea(
    session_id: str,
    req: CaseCandidateFeaRunReq,
    request: Request,
):
    """Run independent lightweight 3D C3D10 FEA (Gmsh+SciPy, zero SW solver calls) on winning L1 candidate."""
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    res = await run_in_threadpool(
        lambda: rw()._task_call(
            lambda: workbench_language_design.run_language_independent_fea(
                session_id,
                part_key=req.part_key,
            )
        )
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.post("/api/workbench/language-designs/{session_id}/fea-redesign-loop")
async def run_workbench_language_fea_redesign_loop(
    session_id: str,
    req: FeaRedesignLoopReq,
    request: Request,
):
    """Autonomous 3D FEA-driven closed-loop redesign on a Level 1 session (static + modal)."""
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER)
    cur = rw()._task_call(lambda: workbench_language_design.load_language_session(session_id))
    if cur.get("status") not in ("optimized", "verified_native"):
        raise HTTPException(422, "当前会话尚未产生可行优化方案（无解方案不得进入 3D FEA 自动改模闭环）。")

    def _run():
        with rw()._BUILD_LOCK:
            try:
                return workbench_language_design.run_language_fea_redesign_loop(
                    session_id,
                    max_iterations=int(req.max_iterations),
                    draw_part=bool(req.draw_part),
                    draw_assembly=bool(req.draw_assembly),
                    part_key=req.part_key,
                )
            except RuntimeError as exc:
                msg = str(exc)
                code = 409 if ("REQUIRES_REVIEW" in msg or "AIMR_NATIVE_PID" in msg or "GUARD" in msg) else 500
                raise HTTPException(code, msg) from exc

    res = await run_in_threadpool(lambda: rw()._task_call(_run))
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@router.get("/api/workbench/language-designs/{session_id}/report")
def download_workbench_language_report(session_id: str, request: Request, format: str = "md"):
    rw()._require_local_action(request, rw()._AI_SETTINGS_HEADER) if request.headers.get(rw()._AI_SETTINGS_HEADER) else None
    session = rw()._task_call(lambda: workbench_language_design.load_language_session(session_id))
    if str(format).lower() == "json":
        return JSONResponse(
            session,
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'attachment; filename="{session_id}_m5_session.json"',
            },
        )
    md = workbench_language_design.render_m5_report_markdown(session)
    return Response(
        content=md.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{session_id}_m5_report.md"',
        },
    )


@router.get("/api/workbench/language-designs/{session_id}/delivery-zip")
def download_workbench_language_delivery_zip(session_id: str, request: Request):
    zip_path = rw()._task_call(lambda: workbench_language_design.build_m5_delivery_zip(session_id))
    return FileResponse(zip_path, filename=zip_path.name, headers={"Cache-Control": "no-store"})
