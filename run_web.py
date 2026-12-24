# -*- coding: utf-8 -*-
"""AI Modeling Robot 本地 Web 控制台（P2-6 REST 门面）。

启动: python run_web.py    →  http://127.0.0.1:8621 （仅本机监听，不带鉴权，勿暴露公网）
       端口可用环境变量 AIMR_WEB_PORT 覆盖。AutoClaw 自带控制台占用 8620，
       两个 Web 控制台不要同时抢同一端口。

接口：
  GET  /               网页控制台（单页）
  GET  /docs           OpenAPI 交互文档
  POST /api/check      建模指令国标合规校验（离线，不启动 SolidWorks）
  POST /api/llm        自然语言 → 建模指令（工作台 AI 或 .env）
  POST /api/build      Schema v1/v2 指令 → SolidWorks 建模（可带工程图/3D预览）
  GET  /api/previews   已有 3D 预览页清单
  GET  /output/...     产物静态下载（sldprt/pdf/preview.html）

说明：SolidWorks COM 为单线程资源，/api/build 用全局锁串行化。
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import mimetypes
import os
import site
import subprocess
import sys
import threading
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parent
if (PROJECT_ROOT / "site-packages").is_dir():
    site.addsitedir(str(PROJECT_ROOT / "site-packages"))
site.addsitedir(str(PROJECT_ROOT / "output/software_v01_runtime"))
sys.path.insert(0, str(PROJECT_ROOT / "src"))
try:
    from core.console import setup_console
    setup_console()
except Exception:
    pass
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request   # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles           # noqa: E402
from pydantic import BaseModel, Field, StrictBool, StrictInt  # noqa: E402
from starlette.concurrency import run_in_threadpool   # noqa: E402

from ai import assembly_spec                         # noqa: E402
from core.errors import BuildError, InstructionError  # noqa: E402
from core.schema import SchemaError, validate_instruction  # noqa: E402
from core.workbench_ai_settings import AISettings, SettingsError  # noqa: E402
from drawing import gdt_engine, production_drawing       # noqa: E402
from validation import dfm_audit                    # noqa: E402
from validation.engine import validate_compliance     # noqa: E402

from bridge import sw_compat                         # noqa: E402
from core import ai_protocol, app_paths, cots_standard_parts, drawing_catalog, drawing_planner, factory_release_pack, instruction_autofix, manufacturing_primitives, model_adapters, native_session_guard, occ_acceptance, occ_assembly, occ_builder, occ_direct_edit, occ_kinematics_gcs, occ_mechanism_sim, onboarding_demos, parametric_equations, parametric_macros, part_intake, part_task, project_store, standard_parts, step_importer, stl_views, update_checker, workbench_assembly, workbench_assembly_layout, workbench_case_design, workbench_case_library, workbench_drawings, workbench_fea_engine, workbench_language_design, workbench_tasks, workbench_version, workflow_runner  # noqa: E402

_BUILD_LOCK = threading.Lock()
_SERVER_CODE_FINGERPRINT = workbench_version.code_fingerprint(PROJECT_ROOT)
_TASKS = part_task.TaskStore(app_paths.get_tasks_root(PROJECT_ROOT))
_AI_SETTINGS = AISettings()
_AI_SETTINGS_HEADER = "x-aimr-ai-settings"
_DRAWING_HEADER = "x-aimr-drawing"


@asynccontextmanager
async def lifespan(app):
    with workflow_runner.lock(_TASKS.root / "web.lock"):
        _TASKS.instance = uuid4().hex
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="aimr-native") as queue:
            app.state.native_queue = queue
            yield


app = FastAPI(title="AI Modeling Robot", version=update_checker.APP_VERSION, lifespan=lifespan,
              description="开源 3D CAD (OpenCASCADE 全 18 特征 + 螺纹感知多件装配 + 合图多框高清拼图 + 晴空绘境双主题) + SolidWorks 2020–2025 + DFM + GB A3 工程图 + 独立 3D FEA")

_OUTPUT_MOUNT_DIR = app_paths.get_output_root(PROJECT_ROOT)
if _OUTPUT_MOUNT_DIR != (PROJECT_ROOT / "output").resolve():
    _OUTPUT_MOUNT_DIR.mkdir(parents=True, exist_ok=True)
if _OUTPUT_MOUNT_DIR.is_dir():
    app.mount("/output", StaticFiles(directory=_OUTPUT_MOUNT_DIR), name="output")
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("text/css", ".css")
app.mount("/workbench-static", StaticFiles(directory=PROJECT_ROOT / "web/workbench"), name="workbench-static")


@app.middleware("http")
async def _no_stale_workbench_static(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/workbench-static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


class CheckReq(BaseModel):
    instruction: dict
    process: str | None = None
    material: str | None = None


class LlmReq(BaseModel):
    text: str
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None
    # Validate this in the refine route so invalid bases get a Chinese HTTP 400.
    base_instruction: Any = None
    mode: Literal["generate", "refine"] | None = None
    read_id: str | None = None
    page: int = 1
    fast_mode: bool = False
    allow_offline_vector: bool = True


class BuildReq(BaseModel):
    instruction: dict
    draw: bool = False
    preview: bool = True


class RepairReq(BaseModel):
    instruction: dict
    stage: str = "check"
    step: str = ""
    message: str = ""
    detail: Any = None
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None
    read_id: str | None = None
    page: int = 1
    stl: str | None = None


class StandardPartReq(BaseModel):
    kind: str
    params: dict[str, Any] = {}


class VisualAuditReq(BaseModel):
    stl: str
    read_id: str | None = None
    page: int = 1
    instruction: dict | None = None
    notes: str = ""
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None


class FlangeReq(BaseModel):
    text: str
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None


class ConfirmFlangeReq(BaseModel):
    parameters: dict


class AssemblySpecReq(BaseModel):
    template_id: str
    parameters: dict


class AnswerPartReq(BaseModel):
    field: str
    answer: str
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None


class AISettingsReq(BaseModel):
    provider: str
    model: str
    base_url: str = ""
    fallback_models: list[str] = Field(default_factory=list)


class AITestReq(BaseModel):
    provider: str
    model: str
    base_url: str = ""
    timeout_s: StrictInt | None = None
    check_vision: StrictBool = True


class DrawingFilesReq(BaseModel):
    drawing: dict
    reference: dict | None = None


class DrawingScopeReq(BaseModel):
    pages: list[StrictInt] | None = None
    part_number: str | None = None
    crop: dict | None = None


class DrawingVectorPlanReq(BaseModel):
    page: StrictInt = Field(1, ge=1)
    user_text: str = Field("", max_length=4000)
    part_name: str = Field("", max_length=160)


class DrawingModelReq(DrawingScopeReq):
    consent: StrictBool
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None
    timeout_s: StrictInt | None = None


class DrawingReadReq(DrawingFilesReq, DrawingModelReq):
    pass


class DrawingConfirmReq(BaseModel):
    parameters: dict
    reviewed: StrictBool
    trial: StrictBool = False


class DrawingCropReq(BaseModel):
    page: StrictInt = 1
    x: float
    y: float
    w: float
    h: float


class DrawingDetectPartsReq(BaseModel):
    page: StrictInt = 1
    consent: StrictBool = True
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None
    timeout_s: StrictInt | None = None


class DrawingCropBatchItem(BaseModel):
    part_number: str = ""
    name: str = ""
    quantity: StrictInt = 1
    x: float | None = None
    y: float | None = None
    w: float | None = None
    h: float | None = None
    boxes: list[dict[str, float]] | None = None
    upscale: float | None = None


class DrawingCropBatchReq(BaseModel):
    page: StrictInt = 1
    items: list[DrawingCropBatchItem]
    auto_upscale: bool = True


class WholeAutoLayoutReq(BaseModel):
    plan: dict
    mode: str = "geometry"
    read_id: str | None = None
    page: StrictInt = 1
    notes: str = ""
    enable_motion: StrictBool = False
    consent: StrictBool = True
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    fallback_models: list[str] | None = None


class ManualDrawingReq(BaseModel):
    plan: dict
    reviewed: StrictBool


class StartFlangeReq(BaseModel):
    version: StrictInt


def _task_call(action, *args):
    try:
        return action(*args)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (part_task.TaskConflict, workflow_runner.Busy, workflow_runner.IntegrityError) as exc:
        raise HTTPException(409, str(exc)) from exc
    except part_intake.ProviderError as exc:
        raise HTTPException(502, str(exc)) from None
    except SettingsError as exc:
        raise HTTPException(503, str(exc)) from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _require_local_origin(request: Request, *, check_peer=False):
    origin = request.headers.get("origin")
    if (request.url.hostname not in ("127.0.0.1", "localhost", "::1")
        or (origin and origin != f"{request.url.scheme}://{request.url.netloc}")):
        raise HTTPException(403, "请从本机工作台执行此操作。")
    if check_peer:
        try:
            peer = ip_address(request.client.host) if request.client else None
        except ValueError:
            peer = None
        peer = getattr(peer, "ipv4_mapped", None) or peer
        if peer is None or not peer.is_loopback:
            raise HTTPException(403, "请从本机工作台执行此操作。")


def _require_local_action(request: Request, header=_AI_SETTINGS_HEADER):
    _require_local_origin(request)
    if request.headers.get(header) != "1":
        raise HTTPException(403, "请从本机工作台执行此操作。")


_SW_CONTROL_LOCK = threading.Lock()
_SIMULATION_SOLVER_NAMES = frozenset({
    "star", "cwsolver", "swsimulation", "swoffload", "cosmos", "nastran",
})


def _solidworks_pids():
    """Look up SolidWorks by process name. Never connect to the CAD session."""
    if os.name != "nt":
        return set()
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "Get-Process -ErrorAction Stop | Where-Object ProcessName -EQ SLDWORKS | Select-Object -ExpandProperty Id"],
        check=True, capture_output=True, text=True, timeout=4,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return {int(line) for line in result.stdout.splitlines() if line.strip().isdecimal()}


def _simulation_solver_pids():
    """Detect active FEA/simulation solver processes by exact process name (zero COM)."""
    if os.name != "nt":
        return set()
    names = ",".join(f"'{n}'" for n in sorted(_SIMULATION_SOLVER_NAMES))
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         f"$n=@({names}); Get-Process -ErrorAction Stop | Where-Object {{ $n -contains $_.ProcessName.ToLowerInvariant() }} | Select-Object -ExpandProperty Id"],
        check=True, capture_output=True, text=True, timeout=4,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return {int(line) for line in result.stdout.splitlines() if line.strip().isdecimal()}


def _clean_exe_candidate(raw: str):
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        text = text[1:end] if end > 1 else text.strip('"')
    else:
        idx = text.lower().find(".exe")
        if idx != -1:
            text = text[: idx + 4]
    candidate = Path(text)
    if candidate.name.lower() == "sldworks.exe" and candidate.is_file():
        return candidate
    return None


def _find_solidworks_exe():
    """Locate local SLDWORKS.exe via env override, Windows registry, or standard dirs (zero COM)."""
    override = _clean_exe_candidate(os.environ.get("AIMR_SLDWORKS_EXE", ""))
    if override is not None:
        return override
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"SldWorks.Application\CLSID") as key:
                clsid, _ = winreg.QueryValueEx(key, "")
            with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32") as key2:
                raw, _ = winreg.QueryValueEx(key2, "")
            found = _clean_exe_candidate(raw)
            if found is not None:
                return found
        except OSError:
            pass
        try:
            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\SLDWORKS.exe",
            ) as key:
                raw, _ = winreg.QueryValueEx(key, "")
            found = _clean_exe_candidate(raw)
            if found is not None:
                return found
        except OSError:
            pass
    for fallback in (
        Path(r"C:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"),
        Path(r"D:\Program Files\SOLIDWORKS Corp\SOLIDWORKS\SLDWORKS.exe"),
    ):
        if fallback.is_file():
            return fallback
    return None


def _launch_solidworks(exe_path: Path) -> int:
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent), creationflags=flags)
    return int(proc.pid)


def _bound_native_pid():
    raw_pid = os.environ.get("AIMR_NATIVE_PID", "")
    if raw_pid.isdecimal():
        try:
            return int(raw_pid) or None
        except ValueError:
            pass
    return None


@app.post("/api/workbench/solidworks/connect")
def connect_workbench_solidworks(request: Request):
    """Bind the unique running SolidWorks PID, or launch and bind SLDWORKS.exe when none is open."""
    no_cache = {"Cache-Control": "no-store"}
    try:
        _require_local_origin(request, check_peer=True)
        if not any(request.headers.get(name) == "1" for name in (_DRAWING_HEADER, _AI_SETTINGS_HEADER)):
            raise HTTPException(403, "请从本机工作台执行此操作。")
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=no_cache) from None

    with _SW_CONTROL_LOCK:
        guards = native_session_guard.pending_guards(PROJECT_ROOT)
        if guards:
            raise HTTPException(409, "存在待复核的 SolidWorks 守卫，请先复核后再连接。", headers=no_cache)
        try:
            solvers = _simulation_solver_pids()
        except (OSError, subprocess.SubprocessError):
            solvers = set()
        if solvers:
            raise HTTPException(409, "检测到活跃仿真求解进程，暂不启动或接管 SolidWorks。", headers=no_cache)
        try:
            pids = _solidworks_pids()
        except (OSError, subprocess.SubprocessError):
            raise HTTPException(503, "暂时无法读取本机 SolidWorks 进程，请稍后重试。", headers=no_cache) from None
        if len(pids) > 1:
            raise HTTPException(409, "检测到多个 SolidWorks 实例，请只保留一个后再点击绑定。", headers=no_cache)
        if len(pids) == 1:
            pid = next(iter(pids))
            os.environ["AIMR_NATIVE_PID"] = str(pid)
            return JSONResponse({
                "ok": True, "action": "bound", "pid": pid,
                "hint": f"已热绑定当前 SolidWorks（PID {pid}），可直接建模。",
            }, headers=no_cache)
        exe = _find_solidworks_exe()
        if exe is None:
            raise HTTPException(
                404,
                "未找到本机 SLDWORKS.exe，请手动打开 SolidWorks 后再点绑定，或设置 AIMR_SLDWORKS_EXE。",
                headers=no_cache,
            )
        try:
            pid = _launch_solidworks(exe)
        except OSError as exc:
            raise HTTPException(500, f"无法启动 SolidWorks：{exc}", headers=no_cache) from None
        os.environ["AIMR_NATIVE_PID"] = str(pid)
        return JSONResponse({
            "ok": True, "action": "launched", "pid": pid,
            "hint": f"已启动并绑定 SolidWorks（PID {pid}）。首次打开约需 15–40 秒，待主界面出现后即可建模。",
        }, headers=no_cache)


@app.get("/api/workbench/environment")
def get_workbench_environment(request: Request):
    no_cache = {"Cache-Control": "no-store"}
    try:
        _require_local_origin(request, check_peer=True)
        if not any(request.headers.get(name) == "1" for name in (_DRAWING_HEADER, _AI_SETTINGS_HEADER)):
            raise HTTPException(403, "请从本机工作台执行此操作。")
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=no_cache) from None

    bound_pid = _bound_native_pid()
    guards = native_session_guard.pending_guards(PROJECT_ROOT)
    try:
        pids = _solidworks_pids()
    except (OSError, subprocess.SubprocessError):
        pids = None
    running = pids is not None and bound_pid in pids
    ready = running and len(pids) == 1 and not guards
    if guards:
        hint = "存在待复核的 SolidWorks 守卫。执行中的任务请等待，任务结束后仍有守卫时请先复核。"
    elif bound_pid is None:
        hint = "尚未绑定 SolidWorks PID。可点击上方「一键启动 / 绑定 SolidWorks」直接连接。"
    elif pids is None:
        hint = "暂时无法读取 SolidWorks 进程，请刷新状态重试。"
    elif not running:
        hint = f"绑定的 SolidWorks PID {bound_pid} 已退出。可点击上方「一键启动 / 绑定 SolidWorks」重新连接。"
    elif not ready:
        hint = "检测到多个 SolidWorks 实例。请保留已绑定的实例，再刷新状态。"
    else:
        hint = f"SolidWorks 已就绪（PID {bound_pid}）。"

    try:
        profile = _AI_SETTINGS.load()
    except SettingsError:
        profile = None
    ai_info: dict[str, Any] = {
        "configured": profile is not None,
        "provider": profile.provider if profile else "",
        "model": profile.model if profile else "",
    }
    if profile and getattr(profile, "base_url", ""):
        ai_info["base_url"] = profile.base_url
    if profile and getattr(profile, "fallback_models", ()):
        ai_info["fallback_models"] = list(profile.fallback_models)
    return JSONResponse({
        "solidworks": {"bound_pid": bound_pid, "pid_running": running,
                       "sldworks_count": None if pids is None else len(pids),
                       "guards_pending": bool(guards), "guard_files": list(guards),
                       "ready": ready, "hint": hint},
        "ai": ai_info,
    }, headers=no_cache)


@app.get("/api/workbench/runtime")
def workbench_runtime_info(request: Request):
    """Lightweight loopback readiness and identity check for local launchers."""
    _require_local_origin(request, check_peer=True)
    guards = native_session_guard.pending_guards(PROJECT_ROOT)
    return JSONResponse({
        "pid": os.getpid(),
        "workspace_id": workbench_version.workspace_id(PROJECT_ROOT, _TASKS.root),
        "version": app.version,
        "code_fingerprint": _SERVER_CODE_FINGERPRINT,
        "busy": _BUILD_LOCK.locked() or occ_builder._OCC_BUILD_LOCK.locked(),
        "guards_pending": bool(guards),
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/doctor")
def workbench_doctor_info(request: Request):
    """Zero-COM read-only installation & environment self-check endpoint."""
    _require_local_action(request, _AI_SETTINGS_HEADER)
    import importlib.util
    doc_path = PROJECT_ROOT / "tools" / "workbench_doctor.py"
    if not doc_path.is_file():
        raise HTTPException(404, "未找到环境自检模块。")
    spec = importlib.util.spec_from_file_location("aimr_workbench_doctor", doc_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    port = int(os.environ.get("AIMR_WEB_PORT", "8621"))
    return JSONResponse(mod.run_doctor(PROJECT_ROOT, port=port), headers={"Cache-Control": "no-store"})


def _public_ai_settings(profile):
    if not profile:
        return JSONResponse(
            {"provider": "", "model": "", "base_url": "", "fallback_models": [], "has_key": False, "capabilities": None},
            headers={"Cache-Control": "no-store"},
        )
    caps = model_adapters.resolve_model_capabilities(
        profile.provider, profile.model, endpoint=getattr(profile, "base_url", "") or ""
    )
    return JSONResponse(
        {
            "provider": profile.provider,
            "model": profile.model,
            "base_url": getattr(profile, "base_url", "") or "",
            "fallback_models": list(getattr(profile, "fallback_models", ()) or ()),
            "has_key": True,
            "capabilities": {
                "supports_vision": caps["supports_vision"],
                "supports_temperature": caps["supports_temperature"],
                "max_tokens_field": caps["max_tokens_field"],
                "bypass_proxy": caps["bypass_proxy"],
                "requires_api_key": caps["requires_api_key"],
            },
        },
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/workbench/ai-providers")
def list_workbench_ai_providers():
    """R7 多模型适配目录：返回全部内置 AI 服务商、模型快选、接口能力与自定义网关规则（无密钥）。"""
    return JSONResponse(
        {"providers": model_adapters.get_provider_catalog_public()},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/workbench/ai-local-models")
async def discover_workbench_local_models(
    request: Request,
    ollama_url: str = "",
    lmstudio_url: str = "",
):
    """安全探测本机回环 Ollama (/api/tags) 与 LM Studio (/v1/models) 已装免费离线模型（零外网流量）。"""
    _require_local_action(request)
    try:
        res = await run_in_threadpool(
            lambda: model_adapters.discover_local_llm_models(
                ollama_base_url=ollama_url or None,
                lmstudio_base_url=lmstudio_url or None,
            )
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/ai-settings")
def get_workbench_ai_settings(request: Request):
    _require_local_action(request)
    return _public_ai_settings(_task_call(_AI_SETTINGS.load))


@app.put("/api/workbench/ai-settings")
def save_workbench_ai_settings(req: AISettingsReq, request: Request):
    _require_local_action(request)
    profile = _task_call(
        lambda: _AI_SETTINGS.save(
            req.provider,
            req.model,
            request.headers.get("authorization"),
            base_url=req.base_url,
            fallback_models=req.fallback_models,
        )
    )
    return _public_ai_settings(profile)


@app.post("/api/workbench/ai-settings/test")
async def test_workbench_ai_settings(req: AITestReq, request: Request):
    _require_local_action(request)
    authorization = request.headers.get("authorization")
    clean_url = str(req.base_url or "").strip()
    resolved_url = ""
    if clean_url:
        resolved_url = _task_call(lambda: model_adapters.normalize_and_validate_base_url(req.provider, clean_url))
    if not authorization:
        profile = _task_call(_AI_SETTINGS.load)
        if profile is not None and profile.provider == req.provider:
            saved_url = getattr(profile, "base_url", "") or ""
            if req.provider != "custom" or (resolved_url and saved_url == resolved_url) or (not resolved_url and saved_url):
                authorization = profile.authorization
                if not resolved_url and saved_url:
                    resolved_url = saved_url
    timeout = req.timeout_s if req.timeout_s is not None else part_intake._PROBE_TIMEOUT
    result = await run_in_threadpool(
        _task_call,
        lambda: part_intake.probe_provider(
            req.provider, req.model, authorization, timeout=timeout,
            check_vision=req.check_vision, base_url=resolved_url or None,
        ),
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


class _ResolvedAIConfig:
    """Unified resolved AI connection config across all workbench HTTP entrypoints (R8.2)."""

    __slots__ = ("provider", "model", "authorization", "base_url", "fallback_models")

    def __init__(self, provider, model, authorization, base_url=None, fallback_models=None):
        self.provider = provider
        self.model = model
        self.authorization = authorization
        self.base_url = str(base_url or "").strip() or None
        self.fallback_models = list(fallback_models) if fallback_models else None

    def extra_kwargs(self) -> dict[str, Any]:
        kw: dict[str, Any] = {}
        if self.base_url:
            kw["base_url"] = self.base_url
        if self.fallback_models:
            kw["fallback_models"] = self.fallback_models
        return kw


def _resolve_ai_config(
    req,
    request: Request,
    *,
    strict_profile_match: bool = False,
    error_headers: dict[str, str] | None = None,
) -> _ResolvedAIConfig:
    """Single source of truth for resolving provider, model, auth, base_url, and fallback_models."""
    authorization = request.headers.get("authorization")
    provider = getattr(req, "provider", None)
    model = getattr(req, "model", None)
    req_base_url = str(getattr(req, "base_url", None) or "").strip()
    req_fallbacks = list(getattr(req, "fallback_models", None) or [])

    if strict_profile_match:
        if authorization or request.headers.get(_AI_SETTINGS_HEADER) != "1":
            if authorization is None and provider and not model_adapters.provider_requires_key(provider):
                authorization = ""
            return _ResolvedAIConfig(provider, model, authorization, req_base_url or None, req_fallbacks or None)
        _require_local_action(request)
        profile = _task_call(_AI_SETTINGS.load)
        if not profile or (provider, model) != (profile.provider, profile.model):
            raise HTTPException(409, "已保存的 AI 设置已变化，请刷新页面后继续。", headers=error_headers)
        saved_url = getattr(profile, "base_url", "") or ""
        if provider == "custom" and req_base_url:
            norm_req = _task_call(lambda: model_adapters.normalize_and_validate_base_url("custom", req_base_url))
            if saved_url and norm_req != saved_url:
                raise HTTPException(
                    422,
                    "自定义中转站地址已变更，请重新提供目标地址的 API Key，或在顶部保存新地址配置。",
                    headers=error_headers,
                )
        eff_url = req_base_url or saved_url
        eff_fb = req_fallbacks or list(getattr(profile, "fallback_models", ()) or ())
        return _ResolvedAIConfig(profile.provider, profile.model, profile.authorization, eff_url or None, eff_fb or None)

    base_url = req_base_url
    fallback_models = req_fallbacks
    if not (authorization is not None and provider and model):
        profile = _task_call(_AI_SETTINGS.load)
        if profile:
            provider = provider or profile.provider
            if model is None and provider == profile.provider:
                model = profile.model
            saved_url = getattr(profile, "base_url", "") or ""
            if not base_url and provider == profile.provider and saved_url:
                base_url = saved_url
            if not fallback_models and provider == profile.provider and getattr(profile, "fallback_models", ()):
                fallback_models = list(profile.fallback_models)
            if authorization is None:
                if provider and not model_adapters.provider_requires_key(provider):
                    authorization = ""
                elif provider != profile.provider:
                    raise HTTPException(
                        422,
                        "请填写所选 AI 服务的 API Key，或在顶部保存该服务的配置。",
                        headers=error_headers,
                    )
                else:
                    if provider == "custom" and req_base_url:
                        norm_req = _task_call(lambda: model_adapters.normalize_and_validate_base_url("custom", req_base_url))
                        if saved_url and norm_req != saved_url:
                            raise HTTPException(
                                422,
                                "自定义中转站地址已变更，请重新提供目标地址的 API Key，或在顶部保存新地址配置。",
                                headers=error_headers,
                            )
                    authorization = profile.authorization
        elif authorization is None and provider and not model_adapters.provider_requires_key(provider):
            authorization = ""
    return _ResolvedAIConfig(provider, model, authorization, base_url or None, fallback_models or None)


def _ai_credentials(req, request):
    cfg = _resolve_ai_config(req, request, strict_profile_match=True)
    return cfg.provider, cfg.model, cfg.authorization


@app.post("/api/part-tasks")
def create_part_task(req: FlangeReq, request: Request):
    def recommend(text):
        cfg = _resolve_ai_config(req, request, strict_profile_match=True)
        if cfg.provider is not None:
            return part_intake.recommend_family(
                text, cfg.provider, cfg.model, cfg.authorization, **cfg.extra_kwargs()
            )

    use_ai = req.provider or request.headers.get(_AI_SETTINGS_HEADER) == "1"
    task = _task_call(_TASKS.create, req.text, recommend if use_ai else None)
    return dict(task, question=part_task.next_question(task))


@app.post("/api/workbench/intake")
def workbench_intake(req: FlangeReq, request: Request):
    draft = assembly_spec.route_assembly_text(req.text)
    return draft if draft else create_part_task(req, request)


@app.get("/api/assembly-specs/templates")
def list_assembly_templates():
    return assembly_spec.list_templates()


@app.post("/api/assembly-specs/preview")
def preview_assembly(req: AssemblySpecReq):
    return _task_call(assembly_spec.preview_assembly_spec, req.template_id, req.parameters)


@app.post("/api/part-tasks/import")
async def import_part_requirements(request: Request):
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > part_task.MAX_IMPORT_BYTES:
            raise HTTPException(413, "需求 JSON 最大为 16 KB")
        payload.extend(chunk)
    task = _task_call(_TASKS.import_requirements, bytes(payload))
    return dict(task, question=part_task.next_question(task))


async def _drawing_upload(request: Request, schema):
    _require_local_action(request, _DRAWING_HEADER)
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > workbench_drawings.UPLOAD_BYTES:
            raise HTTPException(413, "图纸和参考资料超过上传体积限制。")
        payload.extend(chunk)
    try:
        return schema(**json.loads(payload))
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, "上传内容无效。") from None


def _drawing_ai_config(req, request) -> _ResolvedAIConfig:
    if not req.consent:
        raise HTTPException(422, "请先确认允许当前 AI 服务读取图纸。")
    cfg = _resolve_ai_config(req, request, strict_profile_match=True)
    if not cfg.provider:
        raise HTTPException(422, "请点击顶部「配置 AI」，设置支持图片输入的模型。")
    return cfg


def _drawing_credentials(req, request):
    cfg = _drawing_ai_config(req, request)
    return cfg.provider, cfg.model, cfg.authorization


@app.get("/api/workbench/tasks")
def list_workbench_tasks(request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    return JSONResponse(_task_call(workbench_tasks.recent, _TASKS), headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads")
async def read_workbench_drawing(request: Request):
    req = await _drawing_upload(request, DrawingReadReq)
    return await run_in_threadpool(_inspect_workbench_drawing, request, req)


def _inspect_workbench_drawing(request, req):
    cfg = _drawing_ai_config(req, request)
    return _task_call(
        lambda: workbench_drawings.inspect(
            _TASKS, req.drawing, req.reference,
            cfg.provider, cfg.model, cfg.authorization,
            req.pages, req.part_number, req.crop, req.timeout_s,
            **cfg.extra_kwargs(),
        )
    )


@app.post("/api/workbench/drawing-reads/prepare")
async def prepare_workbench_drawing(request: Request):
    req = await _drawing_upload(request, DrawingFilesReq)
    return await run_in_threadpool(_task_call, workbench_drawings.prepare, _TASKS, req.drawing, req.reference)


@app.get("/api/workbench/drawing-reads/{read_id}")
def get_workbench_drawing(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    record = _task_call(workbench_drawings.saved_read, _TASKS, read_id)
    return JSONResponse(record, headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads/{read_id}/read")
def retry_workbench_drawing(read_id: str, req: DrawingModelReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    cfg = _drawing_ai_config(req, request)
    return _task_call(
        lambda: workbench_drawings.read_saved(
            _TASKS, read_id, cfg.provider, cfg.model, cfg.authorization,
            req.pages, req.part_number, req.crop, req.timeout_s,
            **cfg.extra_kwargs(),
        )
    )


@app.post("/api/workbench/drawing-reads/{read_id}/fork")
def fork_workbench_drawing(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    return _task_call(workbench_drawings.fork, _TASKS, read_id)


@app.post("/api/workbench/drawing-reads/{read_id}/crop")
def crop_workbench_drawing(read_id: str, req: DrawingCropReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    record = _task_call(
        workbench_drawings.crop_to_new_read, _TASKS, read_id, req.page,
        {"x": req.x, "y": req.y, "w": req.w, "h": req.h},
    )
    return JSONResponse(record, headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads/{read_id}/detect-parts")
def detect_workbench_drawing_parts(read_id: str, req: DrawingDetectPartsReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    cfg = _drawing_ai_config(req, request)
    result = _task_call(
        lambda: workbench_drawings.detect_parts(
            _TASKS, read_id, req.page,
            cfg.provider, cfg.model, cfg.authorization, req.timeout_s,
            **cfg.extra_kwargs(),
        )
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads/{read_id}/crop-batch")
def crop_batch_workbench_drawing(read_id: str, req: DrawingCropBatchReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    items = [item.model_dump(exclude_none=True) if hasattr(item, "model_dump") else item.dict(exclude_none=True) for item in req.items]
    result = _task_call(
        lambda: workbench_drawings.crop_batch_to_new_reads(
            _TASKS,
            read_id,
            req.page,
            items,
            auto_upscale=req.auto_upscale,
        )
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/catalogs")
def list_drawing_catalogs(request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    return JSONResponse(_task_call(drawing_catalog.list_catalogs, _TASKS), headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/assembly-sources")
def list_workbench_assembly_sources(request: Request):
    no_cache = {"Cache-Control": "no-store"}
    try:
        _require_local_origin(request, check_peer=True)
        _require_local_action(request, _DRAWING_HEADER)
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=no_cache) from None
    return JSONResponse(_task_call(workbench_assembly.list_assembly_sources, _TASKS), headers=no_cache)


@app.get("/api/workbench/drawing-reads/{read_id}/catalog")
def read_drawing_catalog(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    return JSONResponse(_task_call(drawing_catalog.catalog, _TASKS, read_id), headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/drawing-reads/{read_id}/plan-draft")
def get_whole_assembly_plan_draft(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    state = _task_call(drawing_catalog.catalog, _TASKS, read_id)
    return JSONResponse(drawing_catalog.build_plan_draft(state), headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads/{read_id}/catalog")
def analyze_drawing_catalog(read_id: str, req: DrawingModelReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    provider, model, authorization = _drawing_credentials(req, request)
    return _task_call(lambda: drawing_catalog.catalog(
        _TASKS, read_id, provider=provider, model=model, authorization=authorization, pages=req.pages))


@app.post("/api/workbench/drawing-reads/{read_id}/whole-assembly")
async def prepare_whole_assembly(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > workbench_assembly.MAX_PLAN_BYTES:
            raise HTTPException(413, "整机方案 JSON 超过 512 KB。")
        payload.extend(chunk)
    try:
        body = json.loads(payload, object_pairs_hook=part_task._unique_json_object)
        allowed = {"plan", "reviewed", "draw_assembly", "drawing_paper"}
        if not isinstance(body, dict) or not {"plan", "reviewed"}.issubset(body) or not set(body).issubset(allowed):
            raise ValueError()
        draw_flag = bool(body.get("draw_assembly", False))
        paper = body.get("drawing_paper", "A3")
    except (ValueError, RecursionError):
        raise HTTPException(422, "整机方案 JSON 无效。") from None
    return await run_in_threadpool(
        lambda: _task_call(
            lambda: workbench_assembly.prepare(
                _TASKS, read_id, body["plan"], body["reviewed"] is True,
                draw_assembly=draw_flag, drawing_paper=paper,
            )
        )
    )


@app.post("/api/workbench/whole-assemblies/custom")
async def prepare_custom_whole_assembly(request: Request):
    """不上传 PDF 图册，直接提交由工作台可视化装配工坊编排的自由装配方案。"""
    _require_local_action(request, _DRAWING_HEADER)
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > workbench_assembly.MAX_PLAN_BYTES:
            raise HTTPException(413, "装配方案 JSON 超过 512 KB。")
        payload.extend(chunk)
    try:
        body = json.loads(payload, object_pairs_hook=part_task._unique_json_object)
        allowed = {"plan", "reviewed", "draw_assembly", "drawing_paper"}
        if not isinstance(body, dict) or not {"plan", "reviewed"}.issubset(body) or not set(body).issubset(allowed):
            raise ValueError()
        draw_flag = bool(body.get("draw_assembly", False))
        paper = body.get("drawing_paper", "A3")
    except (ValueError, RecursionError):
        raise HTTPException(422, "装配方案 JSON 无效。") from None
    return await run_in_threadpool(
        lambda: _task_call(
            lambda: workbench_assembly.prepare_custom(
                _TASKS, body["plan"], body["reviewed"] is True,
                draw_assembly=draw_flag, drawing_paper=paper,
            )
        )
    )


@app.post("/api/workbench/whole-assemblies/auto-layout")
def auto_layout_whole_assembly(req: WholeAutoLayoutReq, request: Request):
    """纯几何孔轴同心/跨轴对齐或结合总装图视觉 AI 自动生成空间装配位姿、配合与运动采样。"""
    _require_local_action(request, _DRAWING_HEADER)
    mode = "vision" if str(req.mode).strip().lower() == "vision" else "geometry"
    cfg = _ResolvedAIConfig(None, None, None)
    if mode == "vision":
        if not req.read_id:
            raise HTTPException(422, "请先载入整机图册或从多零件合图批量拆入后再启用视觉 AI 空间装配。")
        cfg = _drawing_ai_config(req, request)
    result = _task_call(
        lambda: workbench_assembly_layout.auto_layout_assembly(
            _TASKS, req.plan,
            mode=mode, read_id=req.read_id, page=req.page,
            provider=cfg.provider, model=cfg.model, authorization=cfg.authorization,
            notes=req.notes, enable_motion=bool(req.enable_motion),
            **cfg.extra_kwargs(),
        )
    )
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/whole-assemblies/{job_id}")
def whole_assembly_status(job_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    return JSONResponse(_task_call(workbench_assembly.get, _TASKS, job_id), headers={"Cache-Control": "no-store"})


def _run_whole_assembly(state, native_pid):
    with _BUILD_LOCK:
        workbench_assembly.run(_TASKS, state, native_pid)


@app.post("/api/workbench/whole-assemblies/{job_id}/run")
def run_whole_assembly(job_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    native_pid = _bound_native_pid()
    if not native_pid:
        raise HTTPException(409, "请在启动工作台时绑定已打开的 SolidWorks。")
    state, created = _task_call(workbench_assembly.claim, _TASKS, job_id)
    if created:
        request.app.state.native_queue.submit(_run_whole_assembly, state.copy(), native_pid)
    return state


@app.get("/api/workbench/whole-assemblies/{job_id}/files/{role}")
def whole_assembly_file(job_id: str, role: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    path = _task_call(workbench_assembly.artifact, _TASKS, job_id, role)
    return FileResponse(path, filename=path.name, headers={"Cache-Control": "no-store"})


def _resolve_safe_output_step(step_path: str) -> Path:
    """Resolve a STEP path strictly within allowed output roots to prevent arbitrary file access."""
    raw = str(step_path or "").strip()
    if not raw:
        raise ValueError("STEP 文件路径不能为空")
    p = Path(raw)
    allowed_out = [r for r in app_paths.allowed_artifact_roots(PROJECT_ROOT) if r.name == "output"]
    candidates: list[Path] = []
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(PROJECT_ROOT / p)
        data_root = app_paths.get_data_root(PROJECT_ROOT)
        if data_root != PROJECT_ROOT:
            candidates.append(data_root / p)
        for ar in allowed_out:
            candidates.append(ar / p)
    resolved: Path | None = None
    for cand in candidates:
        try:
            rp = cand.resolve()
        except OSError:
            continue
        if any(rp.is_relative_to(ar) for ar in allowed_out):
            if rp.is_file():
                resolved = rp
                break
            if resolved is None:
                resolved = rp
    if resolved is None or not any(resolved.is_relative_to(ar) for ar in allowed_out):
        raise ValueError("出于安全隔离，仅允许对项目 output/ 目录内的 .step/.stp 文件执行 B-rep DFM 扫描。")
    if resolved.suffix.lower() not in (".step", ".stp"):
        raise ValueError("仅支持 .step / .stp 实体文件执行 B-rep DFM 扫描。")
    if not resolved.is_file():
        raise FileNotFoundError(f"STEP 文件不存在：{resolved}")
    return resolved


def _run_combined_dfm(
    *,
    instruction: dict[str, Any] | None = None,
    step_path: Path | None = None,
    process: str = "cnc_machining",
    material: str | None = None,
    pull_axis: str = "Z",
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if instruction is None and step_path is None:
        raise ValueError("请提供建模指令（instruction）或 STEP 文件路径（step_path）至少一项。")
    instr_rep = (
        dfm_audit.audit_instruction_dfm(instruction, process=process, material=material, options=options)
        if instruction is not None else None
    )
    brep_rep = (
        dfm_audit.audit_step_brep_dfm(step_path, process=process, material=material, pull_axis=pull_axis, options=options)
        if step_path is not None else None
    )
    if instr_rep and brep_rep:
        merged_findings = list(brep_rep["findings"]) + list(instr_rep["findings"])
        scored = dfm_audit._score_and_grade(merged_findings)
        combined = {
            "mode": "combined_instruction_and_step_brep_dfm",
            "audited_at": brep_rep["audited_at"],
            "process": brep_rep["process"],
            "process_label": brep_rep["process_label"],
            "material": brep_rep["material"],
            "material_family": brep_rep["material_family"],
            "density_kg_m3": brep_rep["density_kg_m3"],
            "step_file": brep_rep["step_file"],
            "geometry_metrics": brep_rep["geometry_metrics"],
            **scored,
            "findings": merged_findings,
            "instruction_report": instr_rep,
            "brep_report": brep_rep,
            "sw_solver_calls": 0,
            "scratch_files_created": 0,
        }
        combined["markdown"] = dfm_audit.format_dfm_markdown(combined)
        return combined
    single = brep_rep or instr_rep
    assert single is not None
    single["markdown"] = dfm_audit.format_dfm_markdown(single)
    return single


def _safe_register_artifact(path_val: str | Path | None, *, kind: str | None = None, name: str | None = None, project_id: str | None = None, meta: dict[str, Any] | None = None) -> None:
    if not path_val:
        return
    try:
        project_store.register_artifact(
            path_val,
            kind=kind,
            name=name,
            project_id=project_id,
            meta=meta,
            project_root=PROJECT_ROOT,
        )
    except Exception:
        pass


def _require_resolved_dimensions(instruction):
    """Check the submitted data itself before dispatching to either CAD engine."""
    blockers = ai_protocol.normalize_instruction_payload(instruction)["clarify_blockers"]
    if blockers:
        raise HTTPException(422, "请先确认建模要求。" + "；".join(b["message"] for b in blockers))


def _record_occ_version(req, result: dict) -> None:
    if not req.save_version or not result.get("step"):
        return
    try:
        result["design_version"] = project_store.save_design_version(
            req.project_id, result.get("instruction") or req.instruction,
            parent=req.parent_version, note=req.version_note,
            requirements_text=req.version_text if req.version_text is not None else (req.requirements_text or ""),
            build=result, project_root=PROJECT_ROOT,
        )
    except (ValueError, FileNotFoundError) as exc:
        result["version_error"] = str(exc)
    except Exception:
        # A completed build remains downloadable even when SQLite or the disk is unavailable.
        result["version_error"] = "项目版本写入失败，请检查存储空间，先下载 STEP。"


def _check_version_request(req, request: Request) -> None:
    if req.save_version:
        _require_local_action(request, "x-aimr-versions")
        if not req.project_id:
            raise HTTPException(422, "请先选择项目。")


@app.get("/api/workbench/drawing-reads/{read_id}/preview/{page}")
def workbench_drawing_preview(read_id: str, page: int, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    data = _task_call(workbench_drawings.preview_page, _TASKS, read_id, page)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/workbench/drawing-reads/{read_id}/original")
def workbench_drawing_original(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    path, name = _task_call(workbench_drawings.original_file, _TASKS, read_id)
    return FileResponse(path, filename=name, headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/part-tasks/{task_id}/drawing-review")
def part_task_drawing_review(task_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    data = _task_call(workbench_tasks.drawing_review, _TASKS, task_id)
    return JSONResponse(data, headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads/{read_id}/confirm")
def confirm_workbench_drawing(read_id: str, req: DrawingConfirmReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    task = _task_call(workbench_drawings.confirm, _TASKS, read_id, req.parameters, req.reviewed, req.trial)
    return dict(task, question=part_task.next_question(task))


@app.post("/api/workbench/drawing-reads/{read_id}/local-text")
def local_drawing_text(read_id: str, req: DrawingScopeReq, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    return _task_call(workbench_drawings.local_text, _TASKS, read_id, req.pages, req.part_number, req.crop)


_VECTOR_DRAWING_SUFFIXES = {".dxf", ".pdf"}
_BITMAP_VECTOR_REASON = "当前文件为位图图片，请上传矢量 PDF / DXF 或使用视觉 AI 读图。"


@app.post("/api/workbench/drawing-reads/{read_id}/vector-plan")
def plan_workbench_vector_drawing(read_id: str, request: Request, req: DrawingVectorPlanReq | None = None):
    _require_local_action(request, _DRAWING_HEADER)
    path, name = _task_call(workbench_drawings.original_file, _TASKS, read_id)
    defaults = {"ok": False, "vector_offline_used": False, "llm_calls": 0,
                "instruction": None, "blueprint": None, "geometry_requirements": None,
                "compliance_ok": False, "compliance_text": "", "l1_ok": False, "l1_issues": [],
                "vector_summary": None, "missing_dimensions": [], "conflicts": []}
    if path.suffix.lower() in _VECTOR_DRAWING_SUFFIXES:
        options = req or DrawingVectorPlanReq()
        plan = _task_call(lambda: drawing_planner.plan_from_vector_drawing(
            path, filename=name, page=options.page, user_text=options.user_text, part_name=options.part_name))
    else:
        plan = {"reason": _BITMAP_VECTOR_REASON}
    return JSONResponse(defaults | plan, headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/drawing-reads/{read_id}/manual-plan")
async def confirm_manual_drawing(read_id: str, request: Request):
    _require_local_action(request, _DRAWING_HEADER)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 256 * 1024:
            raise HTTPException(413, "人工核图方案最大 256 KB。")
    try:
        req = ManualDrawingReq.model_validate(json.loads(body, object_pairs_hook=part_task._unique_json_object))
    except (ValueError, RecursionError):
        raise HTTPException(422, "人工核图方案须为有效的 JSON，且不能有重复字段。") from None
    return await run_in_threadpool(_task_call, workbench_drawings.confirm_manual, _TASKS, read_id, req.plan, req.reviewed)


@app.get("/api/part-tasks/{task_id}")
def get_part_task(task_id: str):
    task = _task_call(_TASKS.get, task_id)
    return dict(task, diagnosis=part_task.diagnose(task), question=part_task.next_question(task))


@app.get("/api/part-tasks/{task_id}/versions")
def part_task_versions(task_id: str):
    return _task_call(_TASKS.versions, task_id)


@app.post("/api/part-tasks/{task_id}/answer")
def answer_part_task(task_id: str, req: AnswerPartReq, request: Request):
    task = _task_call(_TASKS.get, task_id)
    question = part_task.next_question(task)
    if question is None or req.field != question["field"]:
        raise HTTPException(409, "当前追问已变化，请刷新后继续")
    cfg = _resolve_ai_config(req, request, strict_profile_match=True)
    value = _task_call(
        lambda: part_intake.interpret_answer(
            question, req.answer, cfg.provider, cfg.model, cfg.authorization, **cfg.extra_kwargs()
        )
    )
    task = _task_call(_TASKS.answer, task_id, req.field, value)
    return dict(task, question=part_task.next_question(task))


@app.post("/api/part-tasks/{task_id}/confirm")
def confirm_part_task(task_id: str, req: ConfirmFlangeReq):
    return _task_call(_TASKS.confirm, task_id, req.parameters)


@app.post("/api/part-tasks/{task_id}/occ-build")
async def build_confirmed_part_occ(task_id: str, req: StartFlangeReq, request: Request):
    """Use the confirmed, hash-checked recipe. Native acceptance remains independent."""
    _require_local_origin(request, check_peer=True)
    instruction, binding = await run_in_threadpool(_task_call, _TASKS.confirmed_occ_plan, task_id, req.version)
    return await _build_occ_response(OccBuildReq(instruction=instruction), source_task=binding)


@app.post("/api/part-tasks/{task_id}/recover")
def recover_part_task(task_id: str, req: StartFlangeReq):
    return _task_call(_TASKS.recover, task_id, req.version)


@app.get("/api/part-tasks/{task_id}/versions/{version}/diagnostic")
def part_task_diagnostic(task_id: str, version: int):
    return _task_call(_TASKS.diagnostic_record, task_id, version)


def _run_native_task(task, native_pid):
    from core import assembly_task, bracket_assembly_task, part_task_native

    def execute(plan, directory, progress):
        with _BUILD_LOCK:
            runner = {part_task.SHAFT_FIT: assembly_task, part_task.BRACKETS: bracket_assembly_task}.get(
                task.get("family"), part_task_native)
            return runner.execute(plan, directory, progress, native_pid)

    _TASKS.run(task, execute)


@app.post("/api/part-tasks/{task_id}/run")
def run_part_task(task_id: str, req: StartFlangeReq, request: Request):
    native_pid = _bound_native_pid()
    if not native_pid:
        raise HTTPException(409, "请在启动控制台前配置 AIMR_NATIVE_PID，指定已打开的 SolidWorks")
    task, created = _task_call(_TASKS.claim, task_id, req.version)
    if created:
        request.app.state.native_queue.submit(_run_native_task, task.copy(), native_pid)
    return task


@app.get("/api/part-tasks/{task_id}/versions/{version}/files/{role}")
def part_task_file(task_id: str, version: int, role: str):
    path = _task_call(_TASKS.artifact, task_id, version, role)
    return FileResponse(path, filename=path.name)


@app.get("/api/part-tasks/{task_id}/versions/{version}/views/{role}")
def part_task_view(task_id: str, version: int, role: str):
    path = _task_call(_TASKS.preview, task_id, version, role)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, no-cache"})


@app.get("/", response_class=HTMLResponse)
def index():
    return _INDEX_HTML


@app.get("/favicon.ico")
def favicon():
    ico = PROJECT_ROOT / "web" / "workbench" / "favicon.ico"
    if not ico.is_file():
        raise HTTPException(404, "favicon.ico not found")
    return FileResponse(ico, media_type="image/x-icon", headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/check")
def api_check(req: CheckReq):
    """离线国标合规校验（GB/T 5277/6403.4/1800.2/4458.4 + 工艺可行性 + v3.6.0 工业级 DFM）。"""
    try:
        comp = validate_compliance(req.instruction)
    except Exception as exc:                          # noqa: BLE001
        raise HTTPException(400, f"指令无法解析: {type(exc).__name__}: {exc}") from exc
    dfm_res = None
    try:
        dfm_res = dfm_audit.audit_instruction_dfm(
            req.instruction,
            process=req.process or "cnc_machining",
            material=req.material or req.instruction.get("material"),
        )
    except Exception:
        dfm_res = None
    return {"ok": comp.ok, "summary": comp.summary, "text": comp.format_text(),
            "findings": [f.to_dict() for f in comp.findings], "dfm": dfm_res}


def _drawing_llm_response(planned, model):
    offline = planned.get("vector_offline_used", False)
    call_meta = {} if offline else part_intake.get_last_call_meta()
    response = {key: planned.get(key) for key in (
        "instruction", "compliance_ok", "compliance_text", "fixes_applied", "l1_ok", "l1_issues",
        "auto_repaired", "expected_dims_mm", "blueprint", "geometry_requirements",
        "dimension_completeness", "parameter_provenance")}
    response.update(repair_rounds=planned.get("repair_rounds", 0),
                    fast_mode_hit=bool(planned.get("fast_mode_hit")),
                    out_of_scope=bool(planned.get("out_of_scope")),
                    out_of_scope_reason=str(planned.get("out_of_scope_reason") or ""),
                    effective_model="vector_offline_deterministic" if offline else (call_meta.get("effective_model") or model),
                    failover_used=bool(call_meta.get("failover_used")))
    response.update({key: planned[key] for key in (
        "vector_augmented", "vector_offline_used", "vector_summary", "llm_calls") if key in planned})
    return response


@app.post("/api/llm")
def api_llm(req: LlmReq, request: Request):
    """自然语言 → Schema v2 建模指令，保留旧请求的 .env 路线。"""
    from core.llm_client import (
        MissingCredentials, REFINE_PROMPT_V2, SYSTEM_PROMPT_V2,
        refine_instruction, refinement_message, text_to_instruction,
    )

    fields = req.model_fields_set if hasattr(req, "model_fields_set") else req.__fields_set__
    refine = req.mode == "refine" or (req.mode is None and "base_instruction" in fields)
    base = req.base_instruction
    if refine:
        _validate_refine_base(base)
    use_ai_settings = (refine or req.provider is not None or req.model is not None
                       or request.headers.get("authorization") is not None or req.base_url is not None
                       or req.fallback_models is not None or request.headers.get(_AI_SETTINGS_HEADER) == "1")
    if use_ai_settings:
        _require_local_origin(request, check_peer=True)
    drawing_path = vector_plan = None
    vector_options = {}
    page = max(1, req.page or 1)
    if req.read_id and not refine:
        _require_local_origin(request)
        try:
            drawing_path, drawing_name = workbench_drawings.original_file(_TASKS, req.read_id)
        except FileNotFoundError:
            pass  # Preserve the legacy preview/text fallback for unavailable read records.
        except (part_task.TaskConflict, workflow_runner.IntegrityError) as exc:
            raise HTTPException(409, str(exc)) from exc
        if drawing_path and drawing_path.suffix.lower() in _VECTOR_DRAWING_SUFFIXES:
            vector_options = {"vector_source": drawing_path, "vector_filename": drawing_name,
                              "vector_page": page, "allow_offline_vector": req.allow_offline_vector}
            vector_plan = _task_call(lambda: drawing_planner.plan_from_vector_drawing(
                drawing_path, filename=drawing_name, page=page, user_text=req.text))
            if req.allow_offline_vector and vector_plan.get("ok") and vector_plan.get("vector_offline_used"):
                return _drawing_llm_response(vector_plan, None)
    cfg = _ResolvedAIConfig(req.provider, req.model, request.headers.get("authorization"), req.base_url, req.fallback_models)
    if use_ai_settings:
        cfg = _resolve_ai_config(req, request)
    provider, model, authorization = cfg.provider, cfg.model, cfg.authorization
    extra_ai_kw = cfg.extra_kwargs()
    import time as _time
    started = _time.monotonic()
    try:
        if vector_plan and vector_plan.get("dimension_conflicts"):
            detail = "跨视图尺寸或比例冲突：" + "；".join(vector_plan["dimension_conflicts"])
            if authorization is not None:
                raise HTTPException(422, "请先确认建模要求。" + detail)
            raise HTTPException(400, detail)
        if authorization is None and drawing_path:
            if vector_plan:
                reason = ("已关闭离线矢量重建。" if not req.allow_offline_vector else
                          vector_plan.get("reason") or "当前图纸无法唯一确定三维几何。")
                raise HTTPException(400, "未配置 AI 密钥，无法继续视觉读图。" + reason)
            raise MissingCredentials()
        if authorization is not None:
            system = REFINE_PROMPT_V2 if refine else SYSTEM_PROMPT_V2
            message = refinement_message(req.text, base) if refine else req.text
            drawing_png = None
            if req.read_id and not refine:
                try:
                    drawing_png = workbench_drawings.preview_page(_TASKS, req.read_id, page)
                except (part_task.TaskConflict, workflow_runner.IntegrityError) as exc:
                    raise HTTPException(409, str(exc)) from exc
                except (FileNotFoundError, ValueError, OSError) as exc:
                    if drawing_path:
                        raise HTTPException(422, "无法读取所选图纸预览。") from exc
            if drawing_png:
                planned = _task_call(
                    lambda: drawing_planner.plan_from_drawing(
                        drawing_png,
                        user_text=message,
                        provider=provider,
                        model=model,
                        authorization=authorization,
                        fast_mode=bool(req.fast_mode),
                        **vector_options,
                        **extra_ai_kw,
                    )
                )
                _require_resolved_dimensions(planned)
                return _drawing_llm_response(planned, model)
            instr = _task_call(
                lambda: part_intake.complete_text_json(
                    provider, model, authorization, system, message,
                    timeout=part_intake._LLM_TIMEOUT, temperature=0, **extra_ai_kw,
                )
            )
        else:
            instr = refine_instruction(req.text, base) if refine else text_to_instruction(req.text)
    except HTTPException:
        raise
    except MissingCredentials:
        raise HTTPException(400, "未配置 AI 密钥。请点击顶部「配置 AI」保存模型和密钥，也可以选用模板离线校验。") from None
    except RuntimeError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:                          # noqa: BLE001
        raise HTTPException(502, f"LLM 解析失败: {type(exc).__name__}: {exc}") from exc

    repair_fn = None
    if authorization is not None and not refine:
        from core.llm_client import REPAIR_PROMPT_V2

        def _bounded_repair(cur_instr, diag_msg, diag_detail, _round_idx):
            if (_time.monotonic() - started) >= 90:
                raise TimeoutError("auto-repair time budget reached")
            user_repair = REPAIR_PROMPT_V2.format(
                stage="l1_preflight",
                step=f"AI 生成后协议门禁自纠错（第 {_round_idx} 轮）",
                message=diag_msg[:600],
                sw_detail=json.dumps(diag_detail, ensure_ascii=False, default=str)[:4000],
                instruction=json.dumps(cur_instr, ensure_ascii=False, indent=2),
            )
            return part_intake.complete_text_json(
                provider, model, authorization, SYSTEM_PROMPT_V2,
                user_repair, timeout=90, temperature=0, **extra_ai_kw,
            )

        repair_fn = _bounded_repair

    proto = ai_protocol.run_modeling_protocol(
        instr,
        provider=str(provider or "env"),
        model=str(model or "default"),
        repair_fn=repair_fn,
        max_repair_rounds=2 if repair_fn is not None else 0,
        require_v2=bool(authorization is not None or (isinstance(instr, dict) and "features" in instr)),
    )
    if proto["status"] == "invalid_schema_envelope":
        raise HTTPException(502, proto.get("error") or "AI 未返回 Schema v2 特征树。请明确描述零件的特征和尺寸后重试。")
    if proto["status"] == "parse_error":
        raise HTTPException(502, proto.get("error") or "AI 返回内容无法解析。")

    if proto["status"] == "clarify_required":
        # Keep diagnostic data available, but do not hand a runnable tree to legacy clients.
        return {
            "instruction": None,
            "protocol_stage": proto["stage"],
            "protocol_status": proto["status"],
            "clarify_blockers": proto["clarify_blockers"],
            "spec_card": proto.get("spec_card") or {"ready_to_build": False},
            "detail": "请先确认建模要求。" + "；".join(b["message"] for b in proto["clarify_blockers"]),
            "compliance_ok": False,
            "l1_ok": False,
        }

    instr = proto["instruction"]
    if refine and proto["status"] != "clarify_required":
        try:
            _validate_refine_base(instr, limit_size=False)
        except HTTPException as exc:
            raise HTTPException(502, "AI 返回的特征树无效。原方案可继续使用。" + exc.detail) from None
    call_meta = part_intake.get_last_call_meta() if authorization is not None else {}
    return {
        "instruction": instr,
        "compliance_ok": proto["compliance_ok"],
        "compliance_text": proto["compliance_text"],
        "fixes_applied": proto["fixes_applied"],
        "l1_ok": proto["l1_ok"],
        "l1_issues": proto["l1_issues"],
        "auto_repaired": proto["auto_repaired"],
        "repair_rounds": proto["repair_rounds"],
        "protocol_stage": proto["stage"],
        "protocol_status": proto["status"],
        "normalizations": proto["normalizations"],
        "clarify_blockers": proto["clarify_blockers"],
        "spec_card": proto.get("spec_card"),
        "effective_model": call_meta.get("effective_model") or model,
        "failover_used": bool(call_meta.get("failover_used", False)),
    }


class ProtocolNormalizeReq(BaseModel):
    raw_output: Any
    provider: str = "offline_replay"
    model: str = "deterministic"
    require_v2: bool = True


@app.post("/api/workbench/ai-protocol/normalize")
def normalize_ai_protocol_output(req: ProtocolNormalizeReq, request: Request):
    """Deterministic zero-API-quota AI output parser, normalizer, clarify blocker & Spec Confirmation Card."""
    _require_local_action(request, _AI_SETTINGS_HEADER)
    res = ai_protocol.run_modeling_protocol(
        req.raw_output,
        provider=req.provider,
        model=req.model,
        max_repair_rounds=0,
        require_v2=bool(req.require_v2),
    )
    return JSONResponse(res, headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/feature-tree/autofix")
def autofix_feature_tree(req: CheckReq, request: Request):
    """Deterministic zero-COM Schema v2 + L1 self-healing endpoint."""
    _require_local_action(request, _AI_SETTINGS_HEADER)
    return JSONResponse(instruction_autofix.autofix_instruction(req.instruction), headers={"Cache-Control": "no-store"})


def _validate_refine_base(instruction, *, limit_size=True):
    if (not isinstance(instruction, dict) or instruction.get("version") != "2.0"
            or instruction.get("unit") != "mm"):
        raise HTTPException(400, "请提供单位为 mm 的 Schema v2 特征树。")
    try:
        size = len(json.dumps(instruction, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
        if limit_size and size > 64 * 1024:
            raise HTTPException(400, "当前特征树超过 64 KB，无法发送增量修改请求。")
        # Allow non-standard dimensions to be refined. Geometry and references still follow Schema v2.
        features = validate_instruction(instruction, strict=False)["features"]
        ids = {feature["id"] for feature in features}
        seen = set()
        has_solid = False
        for feature in features:
            if feature["op"] == "fillet":
                target = feature["target"].split(".", 1)[0]
                default_target = target == "base" and target not in ids and has_solid
                if target not in seen and not default_target:
                    raise SchemaError([f"{feature['id']} 的圆角目标 {target} 不在前面"])
            seen.add(feature["id"])
            has_solid |= feature["op"] in ("extrude", "revolve", "sphere")
    except SchemaError as exc:
        detail = "，".join(exc.errors[:2])[:300]
        raise HTTPException(400, "特征树结构有误。" + detail) from None
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise HTTPException(400, "特征树包含无法校验的字段或数值。") from None


@app.post("/api/workbench/feature-tree/validate")
def validate_feature_tree(req: CheckReq):
    _validate_refine_base(req.instruction)
    return {"ok": True}


@app.post("/api/workbench/feature-tree/repair")
def repair_feature_tree(req: RepairReq, request: Request):
    """按国标校验或 SolidWorks 报错定向让 AI 修复建模指令，优先使用工作台已保存 AI 配置。"""
    from core.llm_client import (
        MissingCredentials, REPAIR_PROMPT, REPAIR_PROMPT_V2,
        SYSTEM_PROMPT, SYSTEM_PROMPT_V2, fix_instruction,
    )

    no_cache = {"Cache-Control": "no-store"}
    try:
        _require_local_origin(request, check_peer=True)
        if not any(request.headers.get(name) == "1" for name in (_DRAWING_HEADER, _AI_SETTINGS_HEADER)):
            raise HTTPException(403, "请从本机工作台执行此操作。")
    except HTTPException as exc:
        raise HTTPException(exc.status_code, exc.detail, headers=no_cache) from None

    if not isinstance(req.instruction, dict):
        raise HTTPException(400, "请先提供需要修复的建模指令 JSON。", headers=no_cache)
    try:
        size = len(json.dumps(req.instruction, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8"))
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise HTTPException(400, "当前建模指令包含无法序列化的内容。", headers=no_cache) from None
    if size > 64 * 1024:
        raise HTTPException(400, "当前建模指令超过 64 KB，无法发送 AI 修复请求。", headers=no_cache)

    cfg = _resolve_ai_config(req, request, error_headers=no_cache)
    provider, model, authorization = cfg.provider, cfg.model, cfg.authorization
    extra_ai_kw = cfg.extra_kwargs()

    is_v2 = str(req.instruction.get("version")) == "2.0"
    pre_hints: list[str] = []
    if is_v2:
        try:
            pre_auto = instruction_autofix.autofix_instruction(req.instruction)
            pre_hints = list(pre_auto.get("actionable_hints") or [])
        except Exception:                             # noqa: BLE001
            pre_hints = []
    base_msg = (req.message or "").strip()
    if pre_hints:
        extra = "；".join(h for h in pre_hints if h not in base_msg)
        if extra:
            base_msg = f"{base_msg}；诊断提示：{extra}" if base_msg else f"诊断提示：{extra}"
    error_info = {
        "stage": (req.stage or "check")[:40],
        "step": (req.step or "未知")[:80],
        "message": base_msg[:1800],
        "sw_detail": req.detail if req.detail is not None else {},
    }
    detail_json = json.dumps(error_info["sw_detail"], ensure_ascii=False, default=str)[:8000]
    instruction_json = json.dumps(req.instruction, ensure_ascii=False, indent=2)
    tpl = REPAIR_PROMPT_V2 if is_v2 else REPAIR_PROMPT
    user_prompt = tpl.format(
        stage=error_info["stage"],
        step=error_info["step"],
        message=error_info["message"],
        sw_detail=detail_json,
        instruction=instruction_json,
    )
    system_prompt = SYSTEM_PROMPT_V2 if is_v2 else SYSTEM_PROMPT

    drawing_png = None
    if req.read_id:
        try:
            drawing_png = workbench_drawings.preview_page(_TASKS, req.read_id, max(1, int(req.page or 1)))
        except Exception:                             # noqa: BLE001
            drawing_png = None
    views_path = None
    if req.stl:
        try:
            stl_path = _resolve_output_stl(req.stl)
            vp = stl_path.with_name("views_sheet.png")
            if not vp.is_file() or vp.stat().st_mtime < stl_path.stat().st_mtime:
                title = str(req.instruction.get("name") or stl_path.stem)
                stl_views.render_four_view_sheet(stl_path, vp, title=title)
            views_path = vp
        except Exception:                             # noqa: BLE001
            views_path = None

    fixes_applied: list[str] = []
    used_vision = False
    try:
        if authorization is not None and is_v2 and (drawing_png is not None or views_path is not None):
            mm_res = _task_call(
                lambda: drawing_planner.repair_instruction_multimodal(
                    req.instruction,
                    error_info,
                    provider=provider,
                    model=model,
                    authorization=authorization,
                    drawing_source=drawing_png,
                    views_source=views_path,
                    timeout=part_intake._LLM_TIMEOUT,
                    **extra_ai_kw,
                )
            )
            repaired = mm_res["instruction"]
            fixes_applied = list(mm_res.get("fixes_applied") or [])
            used_vision = bool(mm_res.get("used_vision"))
        elif authorization is not None:
            repaired = _task_call(
                lambda: part_intake.complete_text_json(
                    provider, model, authorization, system_prompt, user_prompt,
                    timeout=part_intake._LLM_TIMEOUT, **extra_ai_kw,
                )
            )
        else:
            repaired = fix_instruction(
                req.instruction, error_info, system=system_prompt, user=user_prompt,
            )
    except HTTPException:
        raise
    except MissingCredentials:
        raise HTTPException(
            400,
            "未配置 AI 密钥。请点击顶部「配置 AI」保存模型和密钥后再使用自动修复。",
            headers=no_cache,
        ) from None
    except RuntimeError as exc:
        raise HTTPException(400, str(exc), headers=no_cache) from None
    except Exception as exc:                          # noqa: BLE001
        raise HTTPException(502, f"AI 自动修复失败: {type(exc).__name__}: {exc}", headers=no_cache) from None

    if not isinstance(repaired, dict):
        raise HTTPException(502, "AI 未返回有效的建模指令对象，原方案已保留。", headers=no_cache)
    _require_resolved_dimensions(repaired)
    l1_ok = True
    if is_v2:
        auto = instruction_autofix.autofix_instruction(repaired)
        repaired = auto["instruction"]
        l1_ok = bool(auto["l1_ok"])
        if not fixes_applied:
            fixes_applied = list(auto["fixes"])
        try:
            _validate_refine_base(repaired, limit_size=False)
        except HTTPException as exc:
            raise HTTPException(502, "AI 修复后的特征树结构无效，原方案已保留。" + exc.detail, headers=no_cache) from None
    comp = validate_compliance(repaired)
    return JSONResponse({
        "instruction": repaired,
        "compliance_ok": comp.ok,
        "compliance_text": comp.format_text(),
        "findings": [f.to_dict() for f in comp.findings],
        "l1_ok": l1_ok,
        "fixes_applied": fixes_applied,
        "used_vision": used_vision,
    }, headers=no_cache)


def _resolve_output_stl(raw_stl: str) -> Path:
    from urllib.parse import unquote
    text = str(raw_stl or "").strip()
    if text.startswith("/output/"):
        rel = unquote(text[len("/output/"):])
        candidate = PROJECT_ROOT / "output" / rel
    else:
        p = Path(text)
        candidate = p if p.is_absolute() else (PROJECT_ROOT / p)
    output_root = (PROJECT_ROOT / "output").resolve()
    resolved = candidate.resolve()
    if not resolved.is_relative_to(output_root) or not resolved.is_file() or resolved.suffix.lower() != ".stl":
        raise HTTPException(400, "STL 路径必须在项目 output 目录内且为已有 .stl 文件。")
    return resolved


@app.post("/api/workbench/visual-audit")
def visual_audit_part(req: VisualAuditReq, request: Request):
    """Render 4-view shaded STL sheet and run Vision AI self-check against original drawing."""
    _require_local_action(request, _AI_SETTINGS_HEADER)
    no_cache = {"Cache-Control": "no-store"}
    stl_path = _resolve_output_stl(req.stl)
    views_path = stl_path.with_name("views_sheet.png")
    try:
        if not views_path.is_file() or views_path.stat().st_mtime < stl_path.stat().st_mtime:
            title = str((req.instruction or {}).get("name") or stl_path.stem)
            stl_views.render_four_view_sheet(stl_path, views_path, title=title)
    except Exception as exc:                          # noqa: BLE001
        raise HTTPException(500, f"四视图渲染失败：{type(exc).__name__}: {exc}", headers=no_cache) from exc

    views_pair = _output_url(views_path)
    views_url = views_pair[0] if views_pair else None

    cfg = _resolve_ai_config(req, request, error_headers=no_cache)
    if not (cfg.provider and cfg.model and (cfg.authorization is not None)):
        raise HTTPException(400, "未配置视觉 AI 密钥。请点击顶部「配置 AI」保存模型和密钥。", headers=no_cache)
    if model_adapters.provider_requires_key(cfg.provider) and not str(cfg.authorization).strip():
        raise HTTPException(400, "未配置视觉 AI 密钥。请点击顶部「配置 AI」保存模型和密钥。", headers=no_cache)

    drawing_png = None
    if req.read_id:
        try:
            drawing_png = workbench_drawings.preview_page(_TASKS, req.read_id, max(1, int(req.page or 1)))
        except Exception:                             # noqa: BLE001
            drawing_png = None

    try:
        audit = stl_views.run_visual_audit(
            views_path,
            provider=cfg.provider, model=cfg.model, authorization=cfg.authorization,
            drawing_png=drawing_png, instruction=req.instruction, notes=req.notes,
            **cfg.extra_kwargs(),
        )
    except part_intake.ProviderError as exc:
        raise HTTPException(502, str(exc), headers=no_cache) from None
    except Exception as exc:                          # noqa: BLE001
        raise HTTPException(502, f"视觉自检失败：{type(exc).__name__}: {exc}", headers=no_cache) from exc

    return JSONResponse({**audit, "views_url": views_url}, headers=no_cache)


@app.get("/api/workbench/standard-parts/catalog")
def standard_parts_catalog(request: Request):
    _require_local_origin(request, check_peer=True)
    return JSONResponse(standard_parts.wizard_catalog(), headers={"Cache-Control": "no-store"})


@app.post("/api/workbench/standard-parts/generate")
def standard_parts_generate(req: StandardPartReq, request: Request):
    _require_local_action(request, _AI_SETTINGS_HEADER)
    no_cache = {"Cache-Control": "no-store"}
    try:
        result = standard_parts.generate_wizard_instruction(req.kind, req.params)
    except standard_parts.WizardError as exc:
        raise HTTPException(400, {"message": str(exc), "suggestions": exc.suggestions}, headers=no_cache) from exc
    except (SchemaError, InstructionError) as exc:
        raise HTTPException(400, {"message": str(exc), "suggestions": []}, headers=no_cache) from exc
    return JSONResponse(result, headers=no_cache)


@app.get("/api/workbench/part-history")
def part_history_list(request: Request):
    _require_local_origin(request, check_peer=True)
    return JSONResponse(
        {"parts": standard_parts.list_part_history(PROJECT_ROOT / "output")},
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/workbench/part-history/{part_name}/{version}")
def part_history_item(part_name: str, version: str, request: Request):
    _require_local_origin(request, check_peer=True)
    no_cache = {"Cache-Control": "no-store"}
    try:
        item = standard_parts.load_part_history_version(PROJECT_ROOT / "output", part_name, version)
    except ValueError as exc:
        raise HTTPException(400, str(exc), headers=no_cache) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc), headers=no_cache) from exc
    return JSONResponse(item, headers=no_cache)


def _output_url(path_value) -> tuple[str, str] | None:
    if not path_value:
        return None
    try:
        output_root = (PROJECT_ROOT / "output").resolve()
        candidate = Path(path_value)
        resolved = (candidate if candidate.is_absolute() else (PROJECT_ROOT / candidate)).resolve()
        if not resolved.is_relative_to(output_root) or not resolved.is_file():
            return None
        rel = resolved.relative_to(output_root).as_posix()
        encoded = "/".join(quote(part, safe="") for part in rel.split("/"))
        return f"/output/{encoded}", resolved.name
    except (OSError, ValueError):
        return None


def _build_downloads(report: dict, preview_url: str | None = None, views_url: str | None = None) -> list[dict]:
    items = []
    seen = set()

    def add(role: str, label: str, url: str, filename: str = "", *, primary: bool = False, external: bool = False):
        if not url or url in seen:
            return
        seen.add(url)
        items.append({
            "role": role, "label": label, "url": url,
            "filename": filename, "primary": primary, "external": external,
        })

    saved = _output_url(report.get("saved") or report.get("sldprt"))
    if saved:
        add("sldprt", "下载 SLDPRT 零件", saved[0], saved[1], primary=True)
    if preview_url:
        add("preview", "打开 3D 预览", preview_url, external=True)
    if views_url:
        add("views", "查看四视图对比图", views_url, external=True)
    drawing = report.get("drawing") if isinstance(report.get("drawing"), dict) else {}
    pdf = _output_url(drawing.get("pdf"))
    if pdf:
        add("pdf", "下载工程图 PDF", pdf[0], pdf[1])
    slddrw = _output_url(drawing.get("saved") or drawing.get("slddrw"))
    if slddrw:
        add("slddrw", "下载工程图 SLDDRW", slddrw[0], slddrw[1])
    step = _output_url(report.get("step"))
    if step:
        add("step", "下载 STEP 模型", step[0], step[1])
    stl = _output_url(report.get("stl"))
    if stl:
        add("stl", "下载 STL 网格", stl[0], stl[1])
    return items


@app.post("/api/build")
def api_build(req: BuildReq):
    """Schema v1/v2 指令 → SolidWorks 建模（重操作：本机 SolidWorks，串行执行）。"""
    _require_resolved_dimensions(req.instruction)
    try:
        comp = validate_compliance(req.instruction)
        if not comp.ok:
            from core.builder import _blocked_report
            report = _blocked_report(req.instruction, comp)
            return {"ok": False, "report": report, "preview_url": None, "downloads": []}
        validate_instruction(req.instruction)
    except SchemaError as exc:
        raise HTTPException(400, {"stage": "schema", "errors": exc.errors}) from exc
    except InstructionError as exc:
        raise HTTPException(400, {"stage": "instruction", "message": str(exc)}) from exc

    site.addsitedir(str(PROJECT_ROOT / "output/p1_runtime/pywin32"))
    import pythoncom

    native_pid = _bound_native_pid()
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    build_error = None
    try:
        from core.builder import build
        if native_pid:
            with _BUILD_LOCK, native_session_guard.session(
                native_pid, visible=False, instruction=req.instruction
            ) as (session, receipt):
                try:
                    report = build(req.instruction, session=session, out_dir=PROJECT_ROOT / "output",
                                   visible=False, preview=req.preview)
                    report["native_session_receipt"] = str(receipt)
                    if req.draw and report.get("ok") and report.get("saved"):
                        from drawing.pipeline import draw_from_build_report
                        dres = draw_from_build_report(report, req.instruction,
                                                      paper=(req.instruction.get("drawing") or {}).get("paper", "A3"),
                                                      out_dir=PROJECT_ROOT / "output", visible=False,
                                                      base_session=session)
                        report["drawing"] = dres
                except BuildError as exc:
                    # Predictable geometry failure: close our unsaved temp part so normal retries
                    # don't lock the guard; re-raise into needs_review if any doc remains open.
                    try:
                        session.close_current()
                    except Exception:
                        pass
                    if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                        raise
                    build_error = exc
        else:
            with _BUILD_LOCK, workflow_runner.lock(PROJECT_ROOT / "output/.p6_cad.lock"):
                from core.native_session_guard import GUARDS
                if any((PROJECT_ROOT / name).exists() for name in GUARDS):
                    raise workflow_runner.Busy("共享 SolidWorks 会话待复核")
                report = build(req.instruction, out_dir=PROJECT_ROOT / "output",
                               visible=False, preview=req.preview)
                if req.draw and report.get("ok") and report.get("saved"):
                    from drawing.pipeline import draw_from_build_report
                    dres = draw_from_build_report(report, req.instruction,
                                                  paper=(req.instruction.get("drawing") or {}).get("paper", "A3"),
                                                  out_dir=PROJECT_ROOT / "output", visible=False)
                    report["drawing"] = dres
    except workflow_runner.Busy as exc:
        raise HTTPException(409, str(exc)) from exc
    except SchemaError as exc:
        raise HTTPException(400, {"stage": "schema", "errors": exc.errors}) from exc
    except InstructionError as exc:
        raise HTTPException(400, {"stage": "instruction", "message": str(exc)}) from exc
    except Exception as exc:                          # noqa: BLE001
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc
    finally:
        pythoncom.CoUninitialize()

    if build_error is not None:
        raise HTTPException(400, {"stage": "build", "message": str(build_error)})

    preview_url = None
    views_url = None
    stl = report.get("stl")
    if stl:
        try:
            from tools.make_preview import make_preview
            make_preview(stl)
            preview_url = f"/output/preview/{Path(stl).stem}/preview.html"
        except Exception:                             # noqa: BLE001
            preview_url = None
        try:
            views_path = Path(stl).with_name("views_sheet.png")
            stl_views.render_four_view_sheet(Path(stl), views_path, title=str(report.get("name") or Path(stl).stem))
            views_pair = _output_url(views_path)
            views_url = views_pair[0] if views_pair else None
        except Exception:                             # noqa: BLE001
            views_url = None
    downloads = _build_downloads(report, preview_url, views_url)
    native_binding = None
    saved = report.get("saved")
    if saved:
        try:
            saved_path = Path(saved).resolve()
            if (saved_path.is_file() and saved_path.suffix.lower() == ".sldprt"
                    and saved_path.is_relative_to((PROJECT_ROOT / "output").resolve())):
                native_binding = {
                    "path": saved_path.relative_to(PROJECT_ROOT.resolve()).as_posix(),
                    "sha256": workflow_runner.sha(saved_path),
                    "file": saved_path.name,
                    "name": str(report.get("name") or saved_path.stem),
                    "dims_mm": report.get("dims_mm") or [],
                }
        except Exception:                             # noqa: BLE001
            native_binding = None
    return {
        "ok": report.get("ok"),
        "report": report,
        "preview_url": preview_url,
        "views_url": views_url,
        "downloads": downloads,
        "native_binding": native_binding,
    }


@app.get("/api/previews")
def api_previews():
    out = []
    for p in sorted((PROJECT_ROOT / "output" / "preview").glob("*/preview.html")):
        out.append({"name": p.parent.name, "url": f"/output/preview/{p.parent.name}/preview.html",
                    "mtime": p.stat().st_mtime})
    return out


# ---------------------------------------------------------------------------
# Externalized HTML & Modular FastAPI Routers (Breakthrough 5 Architecture)
# ---------------------------------------------------------------------------

def _load_index_html() -> str:
    return (PROJECT_ROOT / "web" / "workbench" / "index.html").read_text(encoding="utf-8")


_INDEX_HTML = _load_index_html()

from api import (  # noqa: E402
    router_case_language as _router_case_language,
    router_manufacturing as _router_manufacturing,
    router_occ_cad as _router_occ_cad,
    router_workspace as _router_workspace,
)
from api.router_case_language import (  # noqa: E402, F401
    CaseBatchBuildReq,
    CaseCandidateBuildReq,
    CaseCandidateFeaAuditReq,
    CaseCandidateFeaRunReq,
    CaseDesignPlanReq,
    CaseRegisterReq,
    FeaRedesignLoopReq,
    LanguageDesignBuildReq,
    LanguageDesignClarifyReq,
    LanguageDesignCreateReq,
    LanguageDesignOptimizeReq,
    LanguageDesignPromoteReq,
)
from api.router_manufacturing import (  # noqa: E402, F401
    AssemblyDrawingReq,
    CotsFastenerKitReq,
    CotsPartReq,
    DfmAuditReq,
    FactoryReleaseReq,
    GdtFitReq,
    MfgHoleSpecReq,
    MfgShaftReliefReq,
    MfgSheetBlankReq,
    ProductionDrawingReq,
)
from api.router_occ_cad import (  # noqa: E402, F401
    MacroBuildReq,
    MechanismBuildReq,
    MechanismSolveReq,
    OccAcceptReq,
    OccAssemblyReq,
    OccBuildReq,
    OccBuildVerifyReq,
    OccDirectEditReq,
    ParamEvaluateReq,
    PreviewStepReq,
    TopologyOptReq,
    _build_occ_response,
)
from api.router_workspace import (  # noqa: E402, F401
    ArtifactAssignReq,
    DemoLaunchReq,
    DraftVersionReq,
    OnboardingStateReq,
    ProjectCreateReq,
    ProjectUpdateReq,
    VersionDeliveryReq,
)

app.include_router(_router_occ_cad.router)
app.include_router(_router_manufacturing.router)
app.include_router(_router_workspace.router)
app.include_router(_router_case_language.router)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("AIMR_WEB_PORT", "8621"))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
