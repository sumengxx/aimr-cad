# -*- coding: utf-8 -*-
"""Built-In Open-Source Demo Projects & First-Run Onboarding State Manager (v4.0-M3).

Provides zero-dependency, 100% SolidWorks-free onboarding for first-time public users:
  1. Three production-grade built-in demo projects covering turning, sheet metal, and CNC:
       - `demo_shaft_45_30211`         : 45# steel stepped shaft + GB/T 6403.5 Form F undercut
       - `demo_sheet_metal_l_bracket`  : Q235 2 mm bent L-bracket + 1:1 K=0.42 laser DXF
       - `demo_cnc_servo_plate_6061`   : 6061 aluminum CNC servo mounting plate (bore + 4×Ø6.6)
  2. 1-Click `launch_demo_project()` that builds real 3D STEP/STL/WebGL mesh via OpenCASCADE,
     registers the project & artifacts in SQLite, runs zero-COM DFM, and generates a GB A3 PDF.
  3. Per-user persistent onboarding wizard state in `<tasks_root>/onboarding_state.json`.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import importlib.util
import json
from pathlib import Path
from typing import Any

try:
    from core import app_paths, occ_builder, project_store
    from drawing import production_drawing
    from validation import dfm_audit
except ImportError:
    from src.core import app_paths, occ_builder, project_store
    from src.drawing import production_drawing
    from src.validation import dfm_audit


PROJECT_ROOT = Path(__file__).resolve().parents[2]
ALLOWED_MODES = ("opensource_local", "ai_assisted", "solidworks_native")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ===========================================================================
# 1. Built-In Zero-Dependency Open-Source Engineering Demo Catalog
# ===========================================================================
_DEMO_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "demo_id": "demo_shaft_45_30211",
        "title": "45# 钢车磨阶梯轴（SKF 30211 + 退刀槽）",
        "short_label": "车磨阶梯轴 · 45#钢",
        "category": "回转体车磨",
        "process_type": "turning",
        "dfm_process": "cnc_machining",
        "drawing_part_type": "shaft",
        "material": "45 钢 (GB/T 699)",
        "drawing_no": "AIMR-DEMO-SH01",
        "tags": ["内置示例", "45钢", "阶梯轴", "退刀槽"],
        "summary": "Ø55 轴承轴颈 + Ø68 轴肩 + GB/T 6403.5 Form F 砂轮越程槽，纯开源建模与 SolidWorks 2024 质量精确一致（2.925 kg）。",
        "highlights": [
            "OpenCASCADE 3D 实体体积 372,593 mm³ / 2.925 kg",
            "自动含 GB/T 6403.5 Form F (SKF 30211) 磨削退刀槽",
            "一键生成 Ø55 m6 配合 + 5:1 越程槽局部放大 GB A3 PDF",
        ],
        "instruction": {
            "version": "2.0",
            "unit": "mm",
            "name": "Demo_Stepped_Shaft_45_30211",
            "manufacturing": {
                "material": "45钢",
                "drawing_no": "AIMR-DEMO-SH01",
                "heat_treatment": "调质 HB220~250，轴承位局部高频淬火 HRC48~52",
                "surface_finish": "轴颈精磨 Ra0.8，非配合面发黑防锈",
                "general_tolerance": "GB/T 1804-m",
            },
            "features": [
                {
                    "id": "J1",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 0,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 27.5},
                    "depth": 50,
                },
                {
                    "id": "S1",
                    "op": "extrude",
                    "plane": "front",
                    "start_offset": 50,
                    "profile": {"type": "circle", "cx": 0, "cy": 0, "r": 34.0},
                    "depth": 70,
                },
                {
                    "id": "UC1",
                    "op": "shaft_undercut",
                    "shaft_axis": "z",
                    "shaft_diameter": 55.0,
                    "shoulder_diameter": 68.0,
                    "z_shoulder": 50.0,
                    "journal_side": "negative",
                    "form": "F",
                    "bearing_code": "30211",
                },
            ],
        },
    },
    {
        "demo_id": "demo_sheet_metal_l_bracket",
        "title": "Q235 2mm 折弯钣金 L 型支架（1:1 激光 DXF）",
        "short_label": "钣金折弯件 · Q235",
        "category": "激光下料 + 折弯",
        "process_type": "sheet_metal",
        "dfm_process": "sheet_metal",
        "drawing_part_type": "sheet_metal",
        "material": "Q235-A (GB/T 700)",
        "drawing_no": "AIMR-DEMO-SM01",
        "tags": ["内置示例", "Q235", "钣金折弯", "1:1 DXF"],
        "summary": "60×40×50 mm 厚 2 mm L 型折弯支架，按 K=0.42 精确计算中性层展开（100.461 mm）并同步导出 1:1 激光切割展开 DXF。",
        "highlights": [
            "真实 3D 折弯圆角 R2 实体（62×42×50 mm）",
            "同步生成可直接下激光机的 1:1 展开 `_flat.dxf`（含折弯中心线）",
            "GB A3 生产工程图自带 1:1 展开示意图与折弯表",
        ],
        "instruction": {
            "version": "2.0",
            "unit": "mm",
            "name": "Demo_SM_L_Bracket_Q235",
            "manufacturing": {
                "material": "Q235",
                "drawing_no": "AIMR-DEMO-SM01",
                "heat_treatment": "去应力退火（如折弯回弹超差）",
                "surface_finish": "喷塑哑光灰 RAL7035，膜厚 60~80 μm",
                "general_tolerance": "GB/T 1804-m",
            },
            "features": [
                {
                    "id": "SM1",
                    "op": "sheet_metal_base",
                    "plane": "front",
                    "bend_points": [[0, 40], [0, 0], [60, 0]],
                    "width": 50.0,
                    "thickness": 2.0,
                    "bend_radius": 2.0,
                    "k_factor": 0.42,
                    "export_flat_dxf": True,
                },
            ],
        },
    },
    {
        "demo_id": "demo_cnc_servo_plate_6061",
        "title": "6061 铝合金 CNC 伺服电机安装板",
        "short_label": "CNC 安装板 · 6061",
        "category": "三轴 CNC 铣削",
        "process_type": "cnc_machining",
        "dfm_process": "cnc_machining",
        "drawing_part_type": "housing_plate",
        "material": "6061-T6 (GB/T 3190)",
        "drawing_no": "AIMR-DEMO-PL01",
        "tags": ["内置示例", "6061", "CNC铣削", "伺服安装板"],
        "summary": "100×80×12 mm 铝合金伺服法兰安装板，含 Ø38 定位止口中心孔与四角 4-Ø6.6（适配 M6）安装通孔，开箱即检 CNC 工艺 DFM。",
        "highlights": [
            "完整 B-rep 实体验证与 6061-T6 铝合金精确算重",
            "零 COM OpenCASCADE B-rep DFM 自动核验壁厚与孔边距",
            "可直接打包 6 件套工厂下发 ZIP 与 EBOM/MBOM",
        ],
        "instruction": {
            "version": "2.0",
            "unit": "mm",
            "name": "Demo_Servo_Plate_6061",
            "manufacturing": {
                "material": "6061",
                "drawing_no": "AIMR-DEMO-PL01",
                "heat_treatment": "T6 固溶时效态（来料保证）",
                "surface_finish": "本色阳极氧化（喷砂 120#），膜厚 10~15 μm",
                "general_tolerance": "GB/T 1804-m",
            },
            "features": [
                {
                    "id": "B1",
                    "op": "extrude",
                    "plane": "front",
                    "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 80},
                    "depth": 12,
                },
                {
                    "id": "H_BORE",
                    "op": "hole",
                    "on": "B1.top",
                    "positions": [[50, 40]],
                    "diameter": 38.0,
                    "through": True,
                },
                {
                    "id": "H_MOUNT",
                    "op": "hole",
                    "on": "B1.top",
                    "positions": [[14, 14], [86, 14], [14, 66], [86, 66]],
                    "diameter": 6.6,
                    "through": True,
                },
            ],
        },
    },
)

_DEMO_BY_ID: dict[str, dict[str, Any]] = {d["demo_id"]: d for d in _DEMO_CATALOG}


def list_demo_projects() -> list[dict[str, Any]]:
    """Return all built-in zero-dependency open-source demo project definitions."""
    return [deepcopy(d) for d in _DEMO_CATALOG]


def get_demo_project(demo_id: str) -> dict[str, Any]:
    """Fetch a single built-in demo definition by ID."""
    did = str(demo_id or "").strip()
    if did not in _DEMO_BY_ID:
        valid = ", ".join(sorted(_DEMO_BY_ID))
        raise ValueError(f"未知的内置示例编号：{demo_id!r}（可选：{valid}）")
    return deepcopy(_DEMO_BY_ID[did])


def launch_demo_project(
    demo_id: str,
    *,
    generate_drawing: bool = True,
    run_dfm: bool = True,
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    """Run a complete zero-COM showcase build for a built-in demo project.

    Builds real 3D STEP/STL/WebGL mesh (+ 1:1 DXF for sheet metal) via OpenCASCADE,
    creates/reuses a SQLite project archive entry, runs B-rep DFM audit, optionally
    renders a GB A3 shop-floor PDF, and records onboarding progress.
    """
    demo = get_demo_project(demo_id)
    root = app_paths.get_app_root(project_root)
    instr = demo["instruction"]

    # 1. Pure OpenCASCADE 3D build (zero SolidWorks COM!)
    occ_res = occ_builder.build_part_occ(instr, project_root=root)

    # 2. Create or reuse SQLite project archive entry and attach all generated artifacts
    existing_projs = project_store.list_projects(query=demo["title"], limit=20, project_root=root)
    proj = next((p for p in existing_projs if p["name"] == demo["title"]), None)
    if proj is None:
        proj = project_store.create_project(
            demo["title"],
            description=demo["summary"],
            tags=demo["tags"],
            process_type=demo["process_type"],
            project_root=root,
        )
    pid = proj["project_id"]

    step_path = Path(occ_res["step"])
    project_store.register_artifact(
        step_path,
        kind="step",
        project_id=pid,
        meta={"demo_id": demo["demo_id"], "build_id": occ_res["build_id"]},
        project_root=root,
    )
    if occ_res.get("flat_dxf"):
        project_store.register_artifact(
            occ_res["flat_dxf"],
            kind="dxf",
            project_id=pid,
            meta={"demo_id": demo["demo_id"], "build_id": occ_res["build_id"]},
            project_root=root,
        )
    project_store.register_artifact(
        step_path.parent,
        kind="scan_dir",
        name=f"{demo['short_label']} ({occ_res['build_id']})",
        project_id=pid,
        meta={"demo_id": demo["demo_id"], "build_id": occ_res["build_id"]},
        project_root=root,
    )

    # 3. Optional zero-COM DFM audit (instruction + real STEP B-rep)
    dfm_res: dict[str, Any] | None = None
    if run_dfm:
        try:
            dfm_res = dfm_audit.audit_step_brep_dfm(
                step_path,
                process=demo["dfm_process"],
                material=demo["material"],
            )
        except Exception:
            dfm_res = dfm_audit.audit_instruction_dfm(
                instr,
                process=demo["dfm_process"],
                material=demo["material"],
            )

    # 4. Optional zero-COM GB A3 shop-floor production PDF drawing
    drw_res: dict[str, Any] | None = None
    if generate_drawing:
        mfg = instr.get("manufacturing") or {}
        mass_kg = (occ_res.get("manufacturing") or {}).get("mass_properties", {}).get("mass_kg")
        drw_res = production_drawing.render_production_drawing_pdf(
            part_name=instr["name"],
            drawing_no=demo["drawing_no"],
            part_type=demo["drawing_part_type"],
            material=demo["material"],
            mass_kg=mass_kg,
            step_path=step_path,
            flat_dxf_path=occ_res.get("flat_dxf"),
            instruction=instr,
            heat_treatment=str(mfg.get("heat_treatment") or ""),
            surface_finish=str(mfg.get("surface_finish") or ""),
            general_tolerance=str(mfg.get("general_tolerance") or "GB/T 1804-m"),
            revision="Rev.A",
            designer="AIMR-v4.0",
            render_png_preview=False,
            project_root=root,
        )
        project_store.register_artifact(
            drw_res["pdf_path"],
            kind="pdf_drawing",
            project_id=pid,
            meta={"demo_id": demo["demo_id"], "drawing_id": drw_res["drawing_id"]},
            project_root=root,
        )

    # Refresh project artifact count and update onboarding last_demo_id
    proj_full = project_store.get_project(pid, project_root=root)
    update_onboarding_state(last_demo_id=demo["demo_id"], project_root=root)

    return {
        "ok": True,
        "sw_solver_calls": 0,
        "demo": {k: v for k, v in demo.items() if k != "instruction"},
        "instruction": instr,
        "project": proj_full,
        "occ_build": occ_res,
        "dfm": dfm_res,
        "drawing": drw_res,
    }


# ===========================================================================
# 2. Persistent First-Run Onboarding State (`onboarding_state.json`)
# ===========================================================================
def _state_file(project_root: Path | str | None = None) -> Path:
    tasks_root = app_paths.get_tasks_root(project_root, create=True)
    return tasks_root / "onboarding_state.json"


def _default_state() -> dict[str, Any]:
    return {
        "completed": False,
        "dismissed": False,
        "preferred_mode": "opensource_local",
        "last_demo_id": None,
        "completed_at": None,
        "updated_at": _utc_now(),
        "version": "4.6.1",
    }


def _quick_readiness(project_root: Path | str | None = None) -> dict[str, Any]:
    """Fast zero-COM readiness probe for Onboarding Step 1."""
    occ_ok = importlib.util.find_spec("gmsh") is not None
    pywebview_ok = importlib.util.find_spec("webview") is not None
    storage = app_paths.describe_storage_layout(project_root)
    return {
        "opencascade_ready": occ_ok,
        "pywebview_ready": pywebview_ok,
        "storage_mode": storage["mode"],
        "data_root": storage["data_root"],
        "disk_free_gb": storage["disk_free_gb"],
        "demo_count": len(_DEMO_CATALOG),
        "sw_solver_calls": 0,
    }


def get_onboarding_state(*, project_root: Path | str | None = None) -> dict[str, Any]:
    """Read current user's onboarding state together with readiness probe."""
    sf = _state_file(project_root)
    state = _default_state()
    if sf.is_file():
        try:
            loaded = json.loads(sf.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update({k: loaded[k] for k in state if k in loaded})
        except Exception:
            pass
    state["should_show_wizard"] = not bool(state["completed"]) and not bool(state["dismissed"])
    state["readiness"] = _quick_readiness(project_root)
    return state


def update_onboarding_state(
    *,
    completed: bool | None = None,
    dismissed: bool | None = None,
    preferred_mode: str | None = None,
    last_demo_id: str | None = None,
    reset: bool = False,
    project_root: Path | str | None = None,
) -> dict[str, Any]:
    """Persist onboarding progress updates atomically under `<tasks_root>`."""
    sf = _state_file(project_root)
    state = _default_state()
    if not reset and sf.is_file():
        try:
            loaded = json.loads(sf.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                state.update({k: loaded[k] for k in state if k in loaded})
        except Exception:
            pass

    now = _utc_now()
    if completed is not None:
        state["completed"] = bool(completed)
        if state["completed"] and not state.get("completed_at"):
            state["completed_at"] = now
        if not state["completed"]:
            state["completed_at"] = None
    if dismissed is not None:
        state["dismissed"] = bool(dismissed)
    if preferred_mode is not None:
        mode = str(preferred_mode).strip().lower()
        if mode not in ALLOWED_MODES:
            raise ValueError(f"不支持的引导模式：{preferred_mode!r}（可选：{', '.join(ALLOWED_MODES)}）")
        state["preferred_mode"] = mode
    if last_demo_id is not None:
        did = str(last_demo_id).strip()
        if did and did not in _DEMO_BY_ID:
            raise ValueError(f"未知的示例编号：{last_demo_id!r}")
        state["last_demo_id"] = did or None
    state["updated_at"] = now

    tmp = sf.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(sf)
    return get_onboarding_state(project_root=project_root)
