# -*- coding: utf-8 -*-
"""1-Click Factory Release 6-Folder Package & Structured EBOM/MBOM Engine (v3.8.0).

Packages native CAD, neutral STEP, 1:1 laser-cutting flat DXF, shop-floor PDF drawings,
ERP-ready structured EBOM/MBOM (UTF-8-BOM CSV + JSON separating custom vs COTS purchased
hardware), OpenCASCADE STEP B-rep DFM receipts, and SHA-256 checksummed manifests into a
standardized Chinese factory release ZIP:

  01_Native_CAD/      (.SLDPRT / .SLDASM)
  02_Neutral_STEP/    (.STEP / .STP)
  03_Laser_DXF/       (.DXF 1:1 flat patterns)
  04_Drawings_PDF/    (.PDF / .SLDDRW)
  05_BOM_ERP/         (EBOM_MBOM_<project>.csv + .json)
  06_DFM_Receipt/     (DFM_AUDIT_SUMMARY.json + RELEASE_MANIFEST.json + README_工厂下发说明.txt)

Zero SolidWorks COM required (`sw_solver_calls = 0`); strict path boundary enforcement keeps
every read strictly inside `output/` or `deliverables/`.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import shutil
from typing import Any
from uuid import uuid4
import zipfile

try:
    from core import app_paths
    from core import cots_standard_parts as cots
    from core import manufacturing_primitives as mfg_prim
    from drawing import gdt_engine
    from validation import dfm_audit
except ImportError:
    from src.core import app_paths
    from src.core import cots_standard_parts as cots
    from src.core import manufacturing_primitives as mfg_prim
    from src.drawing import gdt_engine
    from src.validation import dfm_audit

_UNCONFIRMED_DISPLAY = "待确认（未指定）"


def _is_confirmed_mfg(val: Any) -> bool:
    return gdt_engine.is_confirmed_manufacturing_value(val)


PROJECT_ROOT = Path(__file__).resolve().parents[2]
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_\u4e00-\u9fff.-]+")
_PKG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

_FOLDER_BY_EXT: dict[str, str] = {
    ".sldprt": "01_Native_CAD",
    ".sldasm": "01_Native_CAD",
    ".step": "02_Neutral_STEP",
    ".stp": "02_Neutral_STEP",
    ".dxf": "03_Laser_DXF",
    ".pdf": "04_Drawings_PDF",
    ".slddrw": "04_Drawings_PDF",
}

# v1.7.1: Optional 7th folder for explicitly supplied interactive 3D viewers & visual QA evidence
_VISUAL_QA_FOLDER = "07_Interactive_3D_and_Visual_QA"
_EXPLICIT_FOLDER_BY_EXT: dict[str, str] = {
    **_FOLDER_BY_EXT,
    ".html": _VISUAL_QA_FOLDER,
    ".png": _VISUAL_QA_FOLDER,
    ".glb": _VISUAL_QA_FOLDER,
    ".3mf": _VISUAL_QA_FOLDER,
}

# v1.7.1: Auto-exempt COTS standard hardware & multi-body assembly STEP files from custom single-part CNC DFM blocking
# Precision-scoped so custom machined housings like `Fixed_Bearing_Block` or `Leadscrew_Nut_Flange` are NEVER exempted!
_COTS_STEP_NAME_RE = re.compile(
    r"(?:^|[_\-\s])(?:gb\d|iso\d|din\d|bearing_?\d{4,5}|shcs|hex_?bolt|hex_?nut|flat_?washer|spring_?washer|"
    r"shaft_?circlip|bore_?circlip|circlip|flat_?key|parallel_?key|dowel_?pin|steel_?ball|helical_?spring|"
    r"o_?ring|cots|nema\d{2}|servo_?motor)",
    re.I,
)
_ASM_STEP_NAME_RE = re.compile(r"(?:^|[_\-\s])(?:asm|assembly|\d+inst|full_?asm|complete_?asm)", re.I)
_STEP_SOLID_BREP_RE = re.compile(rb"\bMANIFOLD_SOLID_BREP\s*\(")


def _fast_step_solid_count(step_path: Path) -> int:
    """Count MANIFOLD_SOLID_BREP entities in an ISO 10303-21 STEP file in milliseconds (no Gmsh launch)."""
    try:
        return len(_STEP_SOLID_BREP_RE.findall(step_path.read_bytes()))
    except OSError:
        return 0

_SKIP_SCAN_DIRS = {"_checkpoints", "history", "__pycache__", "release_packages"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_slug(text: str, default: str = "AIMR_Project") -> str:
    s = _SAFE_NAME_RE.sub("_", str(text or "").strip()).strip("._")
    return (s or default)[:64]


def _sha256_bytes(data: bytes) -> str:
    return sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _allowed_roots(project_root: Path) -> tuple[Path, ...]:
    return app_paths.allowed_artifact_roots(project_root)


def resolve_safe_artifact(raw_path: str | Path, *, project_root: Path | None = None, must_exist: bool = True) -> Path:
    """Resolve an artifact path strictly within allowed `output/` or `deliverables/` roots; reject traversal."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    allowed = _allowed_roots(root)
    raw_str = str(raw_path or "").strip()
    if not raw_str:
        raise ValueError("文件路径不能为空")
    p = Path(raw_str)
    candidates: list[Path] = []
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(root / p)
        data_root = app_paths.get_data_root(root)
        if data_root != root:
            candidates.append(data_root / p)
        for aroot in allowed:
            candidates.append(aroot / p)

    chosen: Path | None = None
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        in_bounds = any(resolved.is_relative_to(ar) for ar in allowed)
        if not in_bounds:
            continue
        if not must_exist or resolved.exists():
            chosen = resolved
            break
    if chosen is None:
        raise ValueError(f"路径越界或不存在（仅允许访问项目 output/ 或 deliverables/ 目录内文件）：{raw_str}")
    return chosen


def _discover_folder_artifacts(scan_root: Path) -> dict[str, Any]:
    """Scan a directory under `output/` cleanly, picking latest files per part stem and reading report.json."""
    if not scan_root.is_dir():
        raise ValueError(f"扫描目录不存在：{scan_root}")

    # Collect files grouped by (folder_bucket, filename_lower) keeping newest mtime
    picked_files: dict[tuple[str, str], Path] = {}
    reports_by_stem: dict[str, tuple[float, Path, dict[str, Any]]] = {}

    for p in scan_root.rglob("*"):
        if not p.is_file() or not p.resolve().is_relative_to(scan_root):
            continue
        rel_parts = set(p.relative_to(scan_root).parts[:-1])
        if rel_parts & _SKIP_SCAN_DIRS:
            continue
        ext = p.suffix.lower()
        if ext in _FOLDER_BY_EXT:
            bucket = _FOLDER_BY_EXT[ext]
            key = (bucket, p.name.lower())
            prev = picked_files.get(key)
            if prev is None or p.stat().st_mtime >= prev.stat().st_mtime:
                picked_files[key] = p
        elif p.name.lower() in ("build_report.json", "report.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("name"):
                    stem = _safe_slug(str(data["name"])).lower()
                    mt = p.stat().st_mtime
                    prev_r = reports_by_stem.get(stem)
                    if prev_r is None or mt >= prev_r[0]:
                        reports_by_stem[stem] = (mt, p, data)
            except Exception:
                pass

    # Build auto-discovered custom BOM items from unique custom part stems
    stems_map: dict[str, dict[str, Any]] = {}
    for (bucket, _fname), fpath in sorted(picked_files.items()):
        ext = fpath.suffix.lower()
        stem_raw = fpath.stem
        if stem_raw.lower().endswith("_flat") and ext == ".dxf":
            stem_raw = stem_raw[:-5]
        skey = _safe_slug(stem_raw).lower()
        entry = stems_map.setdefault(skey, {
            "part_name": stem_raw,
            "files": [],
            "has_dxf": False,
            "has_step": False,
            "has_cad": False,
            "has_pdf": False,
        })
        entry["files"].append(fpath)
        if ext == ".dxf":
            entry["has_dxf"] = True
        elif ext in (".step", ".stp"):
            entry["has_step"] = True
        elif ext in (".sldprt", ".sldasm"):
            entry["has_cad"] = True
        elif ext in (".pdf", ".slddrw"):
            entry["has_pdf"] = True

    custom_rows: list[dict[str, Any]] = []
    for skey, info in stems_map.items():
        rec = reports_by_stem.get(skey)
        rep_path = rec[1] if rec else None
        rep = rec[2] if rec else {}
        mfg = rep.get("manufacturing") if isinstance(rep.get("manufacturing"), dict) else {}
        mat_block = mfg.get("material") if isinstance(mfg.get("material"), dict) else {}
        mass_block = mfg.get("mass_properties") if isinstance(mfg.get("mass_properties"), dict) else {}
        proc_guess = "激光下料 + 数控折弯" if info["has_dxf"] else "CNC 机加工"
        # R10.1: NEVER promote untrusted build_report fallback defaults (e.g. unconfirmed/draft Q235) as confirmed material!
        rep_mat_src = str(mat_block.get("source") or "").strip().lower()
        rep_grade_st = str(mat_block.get("grade_status") or "").strip().lower()
        mat_raw = ""
        mat_source = "unconfirmed"
        confirmed_by = ""
        unk_ack = False
        custom_dens = None
        if rep_mat_src not in ("unconfirmed", "instruction_drawing_draft", "build_report_default", "ai_inferred") and rep_grade_st != "unconfirmed":
            cand_m = mat_block.get("input") or mat_block.get("gb_grade") or ""
            if _is_confirmed_mfg(cand_m):
                mat_raw = str(cand_m).strip()
                mat_source = rep_mat_src or ("build_report_verified" if mat_block.get("confirmed") is not False else "build_report_default")
        unit_mass = float(mass_block.get("mass_kg") or 0.0) if mass_block.get("mass_kg") is not None else 0.0
        drw_no = ""
        heat_t = str(mfg.get("heat_treatment") or "")
        surf_f = str(mfg.get("surface_finish") or "")
        gen_tol = str(mfg.get("general_tolerance") or "")

        # Pull explicit manufacturing metadata from sibling instruction.json (NEVER fabricate unconfirmed specs!)
        inst_candidates = []
        if rep_path is not None:
            inst_candidates.append(rep_path.with_name("instruction.json"))
        for fp in info["files"]:
            inst_candidates.append(fp.with_name("instruction.json"))
        for inst_p in inst_candidates:
            if inst_p.is_file():
                try:
                    inst_data = json.loads(inst_p.read_text(encoding="utf-8"))
                    mcfg = inst_data.get("manufacturing") or {}
                    psign = mcfg.get("process_confirmation") if isinstance(mcfg.get("process_confirmation"), dict) else {}
                    if mcfg.get("drawing_no"):
                        drw_no = str(mcfg["drawing_no"])
                    if _is_confirmed_mfg(mcfg.get("material")):
                        mat_raw = str(mcfg["material"]).strip()
                        mat_source = str(mcfg.get("material_source") or "instruction_manufacturing")
                    if mcfg.get("confirmed_by") or psign.get("confirmed_by"):
                        confirmed_by = str(psign.get("confirmed_by") or mcfg.get("confirmed_by") or "").strip()
                    if mcfg.get("unknown_grade_acknowledged") or psign.get("unknown_grade_acknowledged"):
                        unk_ack = True
                    if isinstance(mcfg.get("density_kg_m3"), (int, float)) and float(mcfg["density_kg_m3"]) > 0:
                        custom_dens = float(mcfg["density_kg_m3"])
                    if _is_confirmed_mfg(mcfg.get("heat_treatment")):
                        heat_t = str(mcfg["heat_treatment"])
                    if _is_confirmed_mfg(mcfg.get("surface_finish")):
                        surf_f = str(mcfg["surface_finish"])
                    if _is_confirmed_mfg(mcfg.get("general_tolerance")):
                        gen_tol = str(mcfg["general_tolerance"])
                    if mcfg.get("process"):
                        proc_guess = str(mcfg["process"])
                    break
                except Exception:
                    pass

        mat_eval = gdt_engine.resolve_material_confirmation(
            mat_raw,
            material_source=mat_source,
            confirmed_by=confirmed_by,
            unknown_grade_acknowledged=unk_ack,
            custom_density_kg_m3=custom_dens,
        )
        mat_display = mat_eval["raw_input"] if mat_eval["grade_status"] == "unknown_grade" else (
            mat_eval["display_material"] if mat_eval["material_confirmed"] else ""
        )

        custom_rows.append({
            "drawing_no": drw_no or f"AIMR-{info['part_name'][:18]}",
            "name": rep.get("name") or info["part_name"],
            "spec_or_standard": "自制零件（按图加工）",
            "category": "自制件",
            "is_purchased": False,
            "qty": 1,
            "material": mat_display,
            "material_source": mat_eval["material_source"],
            "confirmed_by": confirmed_by,
            "unknown_grade_acknowledged": unk_ack,
            "custom_density_kg_m3": custom_dens,
            "heat_treatment": heat_t,
            "surface_finish": surf_f,
            "process": proc_guess,
            "unit_mass_kg": round(unit_mass, 5) if (mat_eval["material_confirmed"] and (mat_eval["known_in_catalog"] or custom_dens is not None)) else 0.0,
            "general_tolerance": gen_tol,
            "notes": "含 1:1 激光展开 DXF" if info["has_dxf"] else ("含 STEP 三维数模" if info["has_step"] else ""),
            "step_files": [p for p in info["files"] if p.suffix.lower() in (".step", ".stp")],
        })

    return {
        "files": sorted(picked_files.values(), key=lambda x: (_FOLDER_BY_EXT[x.suffix.lower()], x.name.lower())),
        "custom_parts": custom_rows,
    }


def _normalize_bom_row(item: dict[str, Any], idx: int) -> dict[str, Any]:
    qty = max(1, int(item.get("qty") or 1))
    unit_mass = round(float(item.get("unit_mass_kg") or 0.0), 5)
    is_cots = bool(item.get("is_purchased", False)) or str(item.get("category") or "") == "外购标准件"
    if is_cots:
        total_mass = round(unit_mass * qty, 5)
        return {
            "item_no": idx,
            "drawing_no": str(item.get("drawing_no") or item.get("sku") or f"ITEM-{idx:02d}"),
            "name": str(item.get("name") or "未命名标准件"),
            "spec_or_standard": str(item.get("spec_or_standard") or item.get("standard") or item.get("designation") or ""),
            "category": "外购标准件",
            "is_purchased": True,
            "qty": qty,
            "material": str(item.get("material") or "按标准件牌号"),
            "heat_treatment": str(item.get("heat_treatment") or "按标准件规范"),
            "surface_finish": str(item.get("surface_finish") or "按标准件规范"),
            "process": str(item.get("process") or "外购标准件"),
            "unit_mass_kg": unit_mass,
            "total_mass_kg": total_mass,
            "general_tolerance": str(item.get("general_tolerance") or "按国标"),
            "manufacturing_confirmed": True,
            "unconfirmed_fields": [],
            "manufacturing_provenance": {
                "material": "cots_standard",
                "heat_treatment": "cots_standard",
                "general_tolerance": "cots_standard",
                "surface_finish": "cots_standard",
            },
            "notes": str(item.get("notes") or item.get("sku") or ""),
        }

    # R9.3 + R10.1 + R11.1: Self-made custom parts manage grade, supply condition, heat treatment, finish & tolerance independently!
    mat_raw = item.get("material")
    cond_raw = item.get("supply_condition")
    ht_raw = item.get("heat_treatment")
    tol_raw = item.get("general_tolerance")
    sf_raw = item.get("surface_finish")
    mat_src = str(item.get("material_source") or ("explicit_bom" if _is_confirmed_mfg(mat_raw) else "unconfirmed"))
    cond_src = str(item.get("supply_condition_source") or ("explicit_bom" if _is_confirmed_mfg(cond_raw) else ""))
    ht_src = str(item.get("heat_treatment_source") or ("explicit_bom" if _is_confirmed_mfg(ht_raw) else ""))
    tol_src = str(item.get("general_tolerance_source") or ("explicit_bom" if _is_confirmed_mfg(tol_raw) else ""))
    sf_src = str(item.get("surface_finish_source") or ("explicit_bom" if _is_confirmed_mfg(sf_raw) else ""))
    conf_by = str(item.get("confirmed_by") or "").strip()
    unk_ack = bool(item.get("unknown_grade_acknowledged", False))
    cust_dens = item.get("custom_density_kg_m3")

    proc_spec = gdt_engine.resolve_manufacturing_process_spec(
        raw_material=mat_raw,
        material_source=mat_src,
        supply_condition=cond_raw,
        supply_condition_source=cond_src,
        heat_treatment=ht_raw,
        heat_treatment_source=ht_src,
        surface_finish=sf_raw,
        surface_finish_source=sf_src,
        general_tolerance=tol_raw,
        general_tolerance_source=tol_src,
        confirmed_by=conf_by,
        unknown_grade_acknowledged=unk_ack,
        custom_density_kg_m3=cust_dens,
    )
    mat_eval = proc_spec["material_eval"]
    pfields = proc_spec["fields"]
    mat_ok = bool(pfields["grade"]["confirmed"])
    ht_ok = bool(pfields["heat_treatment"]["confirmed"])
    tol_ok = bool(pfields["general_tolerance"]["confirmed"])
    sf_ok = bool(pfields["surface_finish"]["confirmed"])
    unconfirmed_fields = list(proc_spec["unconfirmed_fields"])

    mass_allowed = mat_ok and (mat_eval["known_in_catalog"] or mat_eval["density_kg_m3"] is not None)
    eff_unit_mass = unit_mass if mass_allowed else 0.0
    total_mass = round(eff_unit_mass * qty, 5)
    return {
        "item_no": idx,
        "drawing_no": str(item.get("drawing_no") or item.get("sku") or f"ITEM-{idx:02d}"),
        "name": str(item.get("name") or "未命名零件"),
        "spec_or_standard": str(item.get("spec_or_standard") or item.get("standard") or item.get("designation") or ""),
        "category": "自制件",
        "is_purchased": False,
        "qty": qty,
        "material": pfields["grade"]["display"],
        "material_base_grade": pfields["grade"]["value"],
        "supply_condition": pfields["supply_condition"]["display"],
        "supply_condition_confirmed": bool(pfields["supply_condition"]["confirmed"]),
        "material_grade_status": mat_eval["grade_status"],
        "material_known_in_catalog": mat_eval["known_in_catalog"],
        "material_source": pfields["grade"]["source"],
        "unknown_grade_acknowledged": mat_eval["unknown_grade_acknowledged"],
        "confirmed_by": conf_by,
        "density_kg_m3": mat_eval["density_kg_m3"],
        "heat_treatment": pfields["heat_treatment"]["display"] if ht_ok else _UNCONFIRMED_DISPLAY,
        "surface_finish": pfields["surface_finish"]["display"] if sf_ok else _UNCONFIRMED_DISPLAY,
        "process": str(item.get("process") or "CNC 机加工"),
        "unit_mass_kg": eff_unit_mass,
        "total_mass_kg": total_mass,
        "general_tolerance": pfields["general_tolerance"]["display"] if tol_ok else _UNCONFIRMED_DISPLAY,
        "manufacturing_confirmed": len(unconfirmed_fields) == 0,
        "unconfirmed_fields": unconfirmed_fields,
        "process_conflicts": list(proc_spec["conflicts"]),
        "manufacturing_provenance": {
            "material": pfields["grade"]["source"] if mat_ok else mat_eval["grade_status"],
            "supply_condition": pfields["supply_condition"]["source"],
            "heat_treatment": pfields["heat_treatment"]["source"],
            "general_tolerance": pfields["general_tolerance"]["source"],
            "surface_finish": pfields["surface_finish"]["source"],
            "confirmed_by": conf_by,
            "fields": pfields,
        },
        "notes": str(item.get("notes") or item.get("sku") or ""),
    }


def _render_ebom_csv(rows: list[dict[str, Any]]) -> bytes:
    """Render UTF-8 with BOM CSV so Chinese Microsoft Excel opens with zero garbled characters."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "序号", "图号/采购代号", "物料名称", "规格/标准号", "物料类别", "数量",
        "材料", "热处理", "表面处理", "加工工艺", "单重(kg)", "总重(kg)", "未注公差", "备注/SKU",
    ])
    for r in rows:
        writer.writerow([
            r["item_no"], r["drawing_no"], r["name"], r["spec_or_standard"], r["category"], r["qty"],
            r["material"], r["heat_treatment"], r["surface_finish"], r["process"],
            f"{r['unit_mass_kg']:.5f}", f"{r['total_mass_kg']:.5f}", r["general_tolerance"], r["notes"],
        ])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def _render_release_readme(manifest: dict[str, Any], bom: dict[str, Any], dfm_summary: dict[str, Any]) -> str:
    lines = [
        "========================================================================",
        f"  工厂生产下发数据包 — {manifest['project_name']} ({manifest['revision']})",
        "========================================================================",
        f"发布包编号 : {manifest['package_id']}",
        f"生成时间   : {manifest['created_at']}",
        f"设计/引擎  : {manifest['designer']} (AIMR Release Engine v3.8.0)",
        f"发布就绪度 : {manifest['readiness_status']} — {manifest['readiness_label']}",
        "",
        "【目录说明（标准工厂 6 件套）】",
        f"  01_Native_CAD/    — SolidWorks 原生数模 (.SLDPRT/.SLDASM)  [{manifest['folder_counts'].get('01_Native_CAD', 0)} 个]",
        f"  02_Neutral_STEP/  — 通用三维 STEP 数模（供 CNC/CAM 编程）   [{manifest['folder_counts'].get('02_Neutral_STEP', 0)} 个]",
        f"  03_Laser_DXF/     — 1:1 钣金激光下料展开图（含折弯线）      [{manifest['folder_counts'].get('03_Laser_DXF', 0)} 个]",
        f"  04_Drawings_PDF/  — 生产工程图（PDF / SLDDRW）             [{manifest['folder_counts'].get('04_Drawings_PDF', 0)} 个]",
        f"  05_BOM_ERP/       — 结构化 EBOM/MBOM（Excel CSV + ERP JSON）",
        f"  06_DFM_Receipt/   — B-rep DFM 体检回执 + SHA-256 校验清单",
        *(
            [f"  07_Interactive_3D_and_Visual_QA/ — 离线 3D 交互 HTML / 剖视图 / FEA 云图 / GLB [{manifest['folder_counts'].get(_VISUAL_QA_FOLDER, 0)} 个]"]
            if manifest["folder_counts"].get(_VISUAL_QA_FOLDER, 0) > 0
            else []
        ),
        "",
        "【BOM 汇总】",
        f"  自制件种数 : {bom['summary']['custom_part_types']} 种（净重 {bom['summary']['custom_mass_kg']:.4f} kg）",
        f"  外购标准件 : {bom['summary']['cots_part_types']} 种（净重 {bom['summary']['cots_mass_kg']:.4f} kg）",
        f"  零件总件数 : {bom['summary']['total_qty']} 件 · 整套总重 {bom['summary']['total_mass_kg']:.4f} kg",
        "",
        "【DFM 体检汇总（零 SolidWorks Simulation 调用）】",
        f"  已扫描 STEP : {dfm_summary['scanned_step_count']} 个 · FAIL={dfm_summary['total_fail']} / WARN={dfm_summary['total_warn']}",
    ]
    if manifest.get("missing_checklist"):
        lines.append("")
        lines.append("【下发前提醒 / 缺失项核对】")
        for m in manifest["missing_checklist"]:
            lines.append(f"  - {m}")
    lines.append("")
    lines.append("========================================================================")
    return "\n".join(lines) + "\n"


def _assembly_review_issues(report: dict, name: str) -> list[str]:
    """Check the actual station and mate records, including pre-4.4.1 reports."""
    issues = []
    mates = report.get("mate_report", [])
    joints = report.get("motion_joints", [])
    sweeps = report.get("motion_sweeps", [])
    if any(not isinstance(group, list) or any(not isinstance(item, dict) for item in group)
           for group in (mates, joints, sweeps)):
        return [f"{name} 的装配检查记录格式异常，请重新检查。"]
    for mate in mates:
        axial = mate.get("mate_type") in ("axis_align", "bolt_circle_align")
        if mate.get("ok") is not True or (axial and mate.get("axis_verified") is not True):
            issues.append(f"{name} 的配合 {mate.get('part_id')} 与 {mate.get('target')} 未通过或缺少实测轴线，请复核。")
    if any(not isinstance(item.get("id"), str) or not item["id"] for item in joints + sweeps):
        return issues + [f"{name} 的运动副编号缺失或无效，请重新检查。"]
    required = {joint["id"]: joint.get("steps") for joint in joints}
    if len(required) != len(joints) or len(sweeps) != len(joints) or {s.get("id") for s in sweeps} != set(required):
        issues.append(f"{name} 的运动行程检查记录不完整。")
    for sweep in sweeps:
        stations = sweep.get("stations")
        jid = sweep.get("id")
        if (not isinstance(stations, list) or not stations or len(stations) != required.get(jid)
                or any(not isinstance(st, dict) for st in stations)):
            issues.append(f"{name} 的行程 {jid} 缺少采样工位。")
            continue
        bad = [st for i, st in enumerate(stations) if st.get("station") != i or st.get("status") != "CLEARANCE_OK"
               or st.get("failed_pairs") != 0 or st.get("clash_count") != 0 or st.get("clashes") != []
               or st.get("failure_details") or st.get("thread_candidates")]
        if bad or sweep.get("all_clear") is not True:
            position = f"（{bad[0].get('value')}{sweep.get('unit', '')}）" if bad else ""
            issues.append(f"{name} 的行程 {jid}{position} 有干涉或未完成检查，请复核。")
    if not issues and (report.get("overall_status") not in (None, "CLEARANCE_OK")
                       or report.get("motion_status") not in (None, "CLEARANCE_OK")):
        issues.append(f"{name} 的装配综合检查未通过，请复核。")
    return issues


def _step_review_issues(step: Path) -> list[str]:
    """Propagate known build and assembly problems from the matching STEP receipt."""
    issues = []
    for filename in ("build_report.json", "assembly_report.json"):
        report_path = step.parent / filename
        if not report_path.is_file():
            continue
        try:
            data = json.loads(report_path.read_text(encoding="utf-8-sig"))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, OSError):
            issues.append(f"{step.name} 的 {filename} 无法读取，请复核。")
            continue
        if not data.get("step") or Path(str(data["step"])).name.casefold() != step.name.casefold():
            continue
        if data.get("step_sha256") and data["step_sha256"] != _sha256_file(step):
            issues.append(f"{step.name} 与建模回执的 SHA-256 不一致。")
        if data.get("accepted") is False or data.get("warnings"):
            issues.append(f"{step.name} 有未通过或跳过的建模特征，请复核建模回执。")
        acceptance = data.get("acceptance")
        if isinstance(acceptance, dict):
            status = acceptance.get("status")
            pending = acceptance.get("review_items") or []
            if acceptance.get("passed") is False or acceptance.get("failures") or status == "FAIL":
                issues.append(f"{step.name} 的独立 STEP 验收未通过。")
            elif pending or status in {"REVIEW_REQUIRED", "PASS_WITH_REVIEW", "NOT_APPLICABLE"}:
                detail = "；".join(map(str, pending)) or "未能自动核验全部几何需求。"
                issues.append(f"{step.name} 的独立 STEP 验收需人工复核：{detail}")
        if filename == "assembly_report.json":
            issues.extend(_assembly_review_issues(data, step.name))
            # Older reports also marked skipped and failed boolean checks as CLEARANCE_OK.
            if (data.get("interference_status") != "CLEARANCE_OK" or data.get("interference_free") is not True
                    or data.get("interferences")):
                issues.append(f"{step.name} 的装配干涉检查未通过或未完成。")
            elif (not data.get("step_sha256") or data.get("failed_pairs") != []
                  or data.get("thread_candidates") != [] or data.get("interferences") != []):
                issues.append(f"{step.name} 的装配干涉回执缺少完整检查记录，请重新检查。")
    return issues


def build_factory_release_package(
    *,
    project_name: str,
    revision: str = "Rev.A",
    designer: str = "AIMR-v3.8",
    scan_dir: str | Path | None = None,
    custom_parts: list[dict[str, Any]] | None = None,
    cots_items: list[dict[str, Any]] | None = None,
    fastener_kits: list[dict[str, Any]] | None = None,
    artifact_paths: list[str | Path] | None = None,
    dfm_process: str = "cnc_machining",
    run_step_brep_dfm: bool = True,
    auto_generate_drawings: bool = False,
    include_drawing_dxf: bool = False,
    include_assembly_drawing: bool = False,
    extra_receipt_blobs: dict[str, bytes] | None = None,
    traceability: dict[str, Any] | None = None,
    extra_geometry_issues: list[str] | None = None,
    project_root: Path | None = None,
) -> dict[str, Any]:
    """Assemble a complete 6-folder industrial factory release package ZIP with EBOM/MBOM & DFM."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    safe_proj = _safe_slug(project_name, "AIMR_Factory_Release")
    rev = str(revision or "Rev.A").strip()[:24]
    pkg_id = f"REL_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"
    out_root = app_paths.get_output_root(root, create=True)
    pkg_dir = (out_root / "release_packages" / pkg_id).resolve()
    pkg_dir.mkdir(parents=True, exist_ok=True)

    # 1. Gather files & custom BOM items from scan_dir + explicit artifact_paths + explicit custom_parts
    collected_files: dict[tuple[str, str], Path] = {}
    bom_seed_custom: list[dict[str, Any]] = []

    if scan_dir:
        scan_path = resolve_safe_artifact(scan_dir, project_root=root, must_exist=True)
        disc = _discover_folder_artifacts(scan_path)
        for fp in disc["files"]:
            bucket = _FOLDER_BY_EXT[fp.suffix.lower()]
            collected_files[(bucket, fp.name.lower())] = fp
        bom_seed_custom.extend(disc["custom_parts"])

    for raw_p in (artifact_paths or []):
        fp = resolve_safe_artifact(raw_p, project_root=root, must_exist=True)
        if not fp.is_file():
            raise ValueError(f"交付文件必须是文件而非目录：{raw_p}")
        bucket = _EXPLICIT_FOLDER_BY_EXT.get(fp.suffix.lower())
        if not bucket:
            raise ValueError(f"不支持的交付文件类型：{fp.name}")
        collected_files[(bucket, fp.name.lower())] = fp

    for cp in (custom_parts or []):
        if not isinstance(cp, dict):
            continue
        for key in ("cad_path", "step_path", "dxf_path", "pdf_path"):
            if cp.get(key):
                fp = resolve_safe_artifact(cp[key], project_root=root, must_exist=True)
                bucket = _FOLDER_BY_EXT.get(fp.suffix.lower())
                if not fp.is_file() or not bucket:
                    raise ValueError(f"不支持的交付文件类型：{fp.name}")
                collected_files[(bucket, fp.name.lower())] = fp
        bom_seed_custom.append(cp)

    # 1.5 (v3.9.0): Optional zero-COM auto-generation of GB A3 shop-floor PDF drawings into 04_Drawings_PDF
    generated_drawings: list[dict[str, Any]] = []
    if auto_generate_drawings and bom_seed_custom:
        try:
            from drawing import production_drawing as prod_drw
        except ImportError:
            from src.drawing import production_drawing as prod_drw
        existing_pdfs = {fname for (bkt, fname) in collected_files if bkt == "04_Drawings_PDF"}
        dxf_by_stem = {
            _safe_slug(fp.stem[:-5] if fp.stem.lower().endswith("_flat") else fp.stem).lower(): fp
            for (bkt, _), fp in collected_files.items() if bkt == "03_Laser_DXF"
        }
        drw_tmp_dir = pkg_dir / "_auto_drawings"
        for row in bom_seed_custom:
            dno = str(row.get("drawing_no") or row.get("name") or "AIMR_PART")
            expected_pdf = f"{_safe_slug(dno)}.pdf".lower()
            if expected_pdf in existing_pdfs:
                continue
            step_cands = list(row.get("step_files") or [])
            if not step_cands and row.get("step_path"):
                try:
                    step_cands.append(resolve_safe_artifact(row["step_path"], project_root=root, must_exist=True))
                except Exception:
                    pass
            stp = step_cands[0] if step_cands else None
            stem_k = _safe_slug(str(row.get("name") or dno)).lower()
            flat_dxf = dxf_by_stem.get(stem_k)
            inst_data = None
            if stp is not None and stp.with_name("instruction.json").is_file():
                try:
                    inst_data = json.loads(stp.with_name("instruction.json").read_text(encoding="utf-8"))
                except Exception:
                    inst_data = None
            drw_rec = prod_drw.render_production_drawing_pdf(
                part_name=str(row.get("name") or dno),
                drawing_no=dno,
                part_type="sheet_metal" if flat_dxf is not None else "auto",
                material=str(row.get("material") or "") if _is_confirmed_mfg(row.get("material")) else "",
                supply_condition=str(row.get("supply_condition") or "") if _is_confirmed_mfg(row.get("supply_condition")) else "",
                mass_kg=float(row["unit_mass_kg"]) if (_is_confirmed_mfg(row.get("material")) and float(row.get("unit_mass_kg") or 0.0) > 0) else None,
                step_path=stp,
                flat_dxf_path=flat_dxf,
                instruction=inst_data,
                heat_treatment=str(row.get("heat_treatment") or "") if _is_confirmed_mfg(row.get("heat_treatment")) else "",
                surface_finish=str(row.get("surface_finish") or "") if _is_confirmed_mfg(row.get("surface_finish")) else "",
                general_tolerance=str(row.get("general_tolerance") or "") if _is_confirmed_mfg(row.get("general_tolerance")) else "",
                revision=rev,
                designer=designer,
                material_source=str(row.get("material_source") or ""),
                supply_condition_source=str((row.get("manufacturing_provenance") or {}).get("supply_condition") or ""),
                heat_treatment_source=str((row.get("manufacturing_provenance") or {}).get("heat_treatment") or ""),
                surface_finish_source=str((row.get("manufacturing_provenance") or {}).get("surface_finish") or ""),
                general_tolerance_source=str((row.get("manufacturing_provenance") or {}).get("general_tolerance") or ""),
                confirmed_by=str(row.get("confirmed_by") or ""),
                unknown_grade_acknowledged=bool(row.get("unknown_grade_acknowledged", False)),
                custom_density_kg_m3=row.get("custom_density_kg_m3"),
                include_section_view=True,
                export_dxf=bool(include_drawing_dxf),
                out_dir=drw_tmp_dir,
                render_png_preview=False,
                project_root=root,
            )
            pdf_p = Path(drw_rec["pdf_path"])
            collected_files[("04_Drawings_PDF", pdf_p.name.lower())] = pdf_p
            if include_drawing_dxf and drw_rec.get("dxf_path"):
                dxf_p = Path(drw_rec["dxf_path"])
                if dxf_p.is_file():
                    collected_files[("04_Drawings_PDF", dxf_p.name.lower())] = dxf_p
            generated_drawings.append({
                "drawing_no": dno,
                "pdf_name": pdf_p.name,
                "pdf_bytes": drw_rec["pdf_bytes"],
                "dxf_name": Path(drw_rec["dxf_path"]).name if (include_drawing_dxf and drw_rec.get("dxf_path")) else None,
                "section_enabled": bool((drw_rec.get("section_view") or {}).get("enabled")),
                "overlaps": drw_rec["layout"]["overlap_count"],
            })

    # 2. Resolve COTS standard parts & fastener kits into BOM rows
    bom_seed_cots: list[dict[str, Any]] = []
    for ci in (cots_items or []):
        if not isinstance(ci, dict):
            continue
        gen = cots.generate_cots_part(
            ci["family"],
            ci["spec"],
            length_mm=ci.get("length_mm"),
            grade=ci.get("grade"),
            key_form=ci.get("key_form", "A"),
            shaft_d_mm=ci.get("shaft_d_mm"),
        )
        bom_seed_cots.append({
            "drawing_no": gen["sku"],
            "name": gen["name"],
            "spec_or_standard": gen["designation"],
            "category": "外购标准件",
            "is_purchased": True,
            "qty": int(ci.get("qty") or 1),
            "material": gen["material"],
            "heat_treatment": gen["heat_treatment"],
            "surface_finish": gen["surface_finish"],
            "process": "外购标准件",
            "unit_mass_kg": gen["unit_mass_kg"],
            "general_tolerance": gen["standard"],
            "notes": ci.get("notes") or gen["sku"],
        })

    for fk in (fastener_kits or []):
        if not isinstance(fk, dict):
            continue
        kit = cots.match_fastener_kit(
            fk["spec"],
            grip_mm=float(fk["grip_mm"]),
            bolt_family=fk.get("bolt_family", "socket_head_cap_screw"),
            include_nut=bool(fk.get("include_nut", True)),
            washer_count=int(fk.get("washer_count", 2)),
            qty_sets=int(fk.get("qty_sets", 1)),
        )
        for bi in kit["bom_items"]:
            bom_seed_cots.append({
                "drawing_no": bi["sku"],
                "name": bi["name"],
                "spec_or_standard": bi["designation"],
                "category": "外购标准件",
                "is_purchased": True,
                "qty": bi["qty"],
                "material": bi["material"],
                "heat_treatment": bi["heat_treatment"],
                "surface_finish": bi["surface_finish"],
                "process": "外购标准件",
                "unit_mass_kg": bi["unit_mass_kg"],
                "general_tolerance": bi["standard"],
                "notes": f"自动配对(夹紧厚 {kit['grip_mm']:g} mm)",
            })

    # 3. Run OpenCASCADE STEP B-rep DFM audit on every included STEP file (zero COM!)
    step_audits: list[dict[str, Any]] = []
    total_fail = 0
    total_warn = 0
    step_files = [fp for (bucket, _), fp in sorted(collected_files.items()) if bucket == "02_Neutral_STEP"]
    geometry_issues = [issue for stp in step_files for issue in _step_review_issues(stp)]
    for extra_issue in (extra_geometry_issues or []):
        msg = str(extra_issue or "").strip()
        if msg and msg not in geometry_issues:
            geometry_issues.append(msg)
    dfm_issues = []
    if step_files and not run_step_brep_dfm:
        dfm_issues.append("未执行 STEP 工艺检查，请完成检查后再评估。")
    if run_step_brep_dfm and step_files:
        for stp in step_files:
            try:
                matched_row = next(
                    (row for row in bom_seed_custom if _safe_slug(str(row.get("name", ""))).lower() == _safe_slug(stp.stem).lower()),
                    None,
                )
                is_cots_step = bool(
                    (matched_row and bool(matched_row.get("is_purchased", False)))
                    or _COTS_STEP_NAME_RE.search(stp.stem)
                )
                if is_cots_step:
                    step_audits.append({
                        "file": stp.name,
                        "process": "cots_purchased_exempt",
                        "score": 100,
                        "grade": "EXEMPT",
                        "grade_label": "外购标准件豁免自制 DFM 阻断",
                        "exempt_reason": "COTS_PURCHASED_HARDWARE",
                        "fail_count": 0,
                        "warn_count": 0,
                        "material_confirmed": True,
                        "geometry_metrics": None,
                        "findings": [],
                    })
                    continue

                matched_mat = str(matched_row.get("material") or "") if (matched_row and _is_confirmed_mfg(matched_row.get("material"))) else None
                # v1.7.1 fast-path: short-circuit multi-body assembly STEP before launching expensive single-part DFM!
                if _ASM_STEP_NAME_RE.search(stp.stem) or len(step_files) >= 3:
                    fast_solids = _fast_step_solid_count(stp)
                    if fast_solids >= 2:
                        step_audits.append({
                            "file": stp.name,
                            "process": "assembly_multibody_exempt",
                            "score": 100,
                            "grade": "EXEMPT",
                            "grade_label": f"多体总装 STEP（{fast_solids} 实体）豁免单件机加 DFM 阻断",
                            "exempt_reason": "MULTI_BODY_ASSEMBLY_STEP",
                            "fail_count": 0,
                            "warn_count": 0,
                            "material_confirmed": matched_mat is not None,
                            "geometry_metrics": {"volumes": fast_solids},
                            "findings": [],
                        })
                        continue

                res = dfm_audit.audit_step_brep_dfm(stp, process=dfm_process, material=matched_mat)
                gm_metrics = res.get("geometry_metrics") or {}
                b_cnt = int(gm_metrics.get("volumes") or gm_metrics.get("body_count") or 1)
                is_multi_body_asm = bool(b_cnt >= 2 and (_ASM_STEP_NAME_RE.search(stp.stem) or len(step_files) >= 3))
                if is_multi_body_asm:
                    step_audits.append({
                        "file": stp.name,
                        "process": "assembly_multibody_exempt",
                        "score": 100,
                        "grade": "EXEMPT",
                        "grade_label": f"多体总装 STEP（{b_cnt} 实体）豁免单件机加 DFM 阻断",
                        "exempt_reason": "MULTI_BODY_ASSEMBLY_STEP",
                        "fail_count": 0,
                        "warn_count": 0,
                        "material_confirmed": matched_mat is not None,
                        "geometry_metrics": gm_metrics,
                        "findings": [],
                    })
                    continue

                if res.get("manufacturing_ready") is not True:
                    dfm_issues.append(f"{stp.name} 的 DFM 结论为{res.get('grade_label') or '待复核'}。")
                total_fail += int(res.get("fail_count") or 0)
                total_warn += int(res.get("warn_count") or 0)
                step_audits.append({
                    "file": stp.name,
                    "process": res.get("process"),
                    "score": res.get("score"),
                    "grade": res.get("grade"),
                    "grade_label": res.get("grade_label"),
                    "fail_count": res.get("fail_count", 0),
                    "warn_count": res.get("warn_count", 0),
                    "material_confirmed": matched_mat is not None,
                    "geometry_metrics": gm_metrics,
                    "findings": res.get("findings", []),
                })
                # Only fill missing custom mass from B-rep estimate when material IS explicitly confirmed!
                est_m = float(gm_metrics.get("estimated_mass_kg") or 0.0)
                if est_m > 0.0 and matched_row is not None and matched_mat is not None and float(matched_row.get("unit_mass_kg") or 0.0) <= 0.0:
                    matched_row["unit_mass_kg"] = est_m
            except Exception as exc:
                step_audits.append({"file": stp.name, "error": f"{type(exc).__name__}: {exc}"})
                dfm_issues.append(f"{stp.name} 的 DFM 计算失败，请检查模型后重试。")

    dfm_summary = {
        "engine_version": "3.6.0+3.8.0",
        "audited_at": _utc_now(),
        "dfm_process": dfm_process,
        "scanned_step_count": sum("error" not in row for row in step_audits),
        "failed_step_count": sum("error" in row for row in step_audits),
        "requested": run_step_brep_dfm,
        "total_fail": total_fail,
        "total_warn": total_warn,
        "sw_solver_calls": 0,
        "step_reports": step_audits,
    }

    # 4. Normalize structured EBOM/MBOM (custom parts first, then COTS standard parts)
    bom_rows: list[dict[str, Any]] = []
    for raw_item in (*bom_seed_custom, *bom_seed_cots):
        bom_rows.append(_normalize_bom_row(raw_item, len(bom_rows) + 1))

    # 4.5 (v4.6.0): Optional GB A3 Assembly Drawing PDF (+ optional CAD DXF) with balloons & BOM
    if include_assembly_drawing and len(bom_rows) >= 2:
        try:
            from drawing import production_drawing as prod_drw
        except ImportError:
            from src.drawing import production_drawing as prod_drw
        asm_step_cand = step_files[0] if len(step_files) == 1 else next(
            (fp for fp in step_files if "asm" in fp.stem.lower() or "assembly" in fp.stem.lower()),
            step_files[0] if step_files else None,
        )
        asm_drw_rec = prod_drw.render_assembly_drawing_pdf(
            assembly_name=project_name,
            drawing_no=f"{safe_proj}_ASM",
            assembly_step_path=asm_step_cand,
            parts=bom_rows,
            revision=rev,
            designer=designer,
            export_dxf=bool(include_drawing_dxf),
            out_dir=pkg_dir / "_auto_drawings",
            render_png_preview=False,
            project_root=root,
        )
        asm_pdf_p = Path(asm_drw_rec["pdf_path"])
        collected_files[("04_Drawings_PDF", asm_pdf_p.name.lower())] = asm_pdf_p
        if include_drawing_dxf and asm_drw_rec.get("dxf_path"):
            asm_dxf_p = Path(asm_drw_rec["dxf_path"])
            if asm_dxf_p.is_file():
                collected_files[("04_Drawings_PDF", asm_dxf_p.name.lower())] = asm_dxf_p
        generated_drawings.append({
            "drawing_no": asm_drw_rec["drawing_no"],
            "drawing_kind": "assembly",
            "pdf_name": asm_pdf_p.name,
            "pdf_bytes": asm_drw_rec["pdf_bytes"],
            "dxf_name": Path(asm_drw_rec["dxf_path"]).name if (include_drawing_dxf and asm_drw_rec.get("dxf_path")) else None,
            "bom_row_count": asm_drw_rec["bom_row_count"],
            "balloon_count": asm_drw_rec["balloon_count"],
        })

    custom_rows = [r for r in bom_rows if not r["is_purchased"]]
    cots_rows = [r for r in bom_rows if r["is_purchased"]]
    bom_payload = {
        "project_name": project_name,
        "revision": rev,
        "generated_at": _utc_now(),
        "summary": {
            "custom_part_types": len(custom_rows),
            "cots_part_types": len(cots_rows),
            "total_line_items": len(bom_rows),
            "total_qty": sum(r["qty"] for r in bom_rows),
            "custom_mass_kg": round(sum(r["total_mass_kg"] for r in custom_rows), 5),
            "cots_mass_kg": round(sum(r["total_mass_kg"] for r in cots_rows), 5),
            "total_mass_kg": round(sum(r["total_mass_kg"] for r in bom_rows), 5),
        },
        "items": bom_rows,
    }

    # 5. Compute folder counts, missing-artifact checklist, and readiness grade
    clean_extra_receipts: dict[str, bytes] = {}
    for raw_name, raw_blob in (extra_receipt_blobs or {}).items():
        safe_fn = Path(str(raw_name)).name
        if not safe_fn or safe_fn in ("DFM_AUDIT_SUMMARY.json", "RELEASE_MANIFEST.json", "README_工厂下发说明.txt"):
            continue
        clean_extra_receipts[safe_fn] = bytes(raw_blob)

    folder_counts: dict[str, int] = {
        "01_Native_CAD": 0,
        "02_Neutral_STEP": 0,
        "03_Laser_DXF": 0,
        "04_Drawings_PDF": 0,
        "05_BOM_ERP": 2,
        "06_DFM_Receipt": 3 + len(clean_extra_receipts),
    }
    for (bucket, _), _fp in collected_files.items():
        folder_counts[bucket] = folder_counts.get(bucket, 0) + 1

    # R9.3 + R10.1: Collect unconfirmed manufacturing spec blockers on custom parts (material, unknown grade, heat treatment, general tolerance)
    _mfg_field_zh = {
        "material": "材料",
        "material_unknown_grade": "非内置材料库牌号（需工艺签审与密度核实）",
        "heat_treatment": "热处理",
        "general_tolerance": "未注公差",
    }
    unconfirmed_mfg_issues: list[str] = []
    for row in custom_rows:
        u_fields = row.get("unconfirmed_fields") or []
        if u_fields:
            lbls = "、".join(_mfg_field_zh.get(f, f) for f in u_fields)
            unconfirmed_mfg_issues.append(
                f"自制件「{row['name']}」未经确认的制造要求：{lbls}（禁止默认填充作为正式加工依据）"
            )

    missing_checklist = geometry_issues + dfm_issues + unconfirmed_mfg_issues
    if folder_counts["01_Native_CAD"] == 0 and custom_rows:
        missing_checklist.append("缺少原生三维数模（01_Native_CAD/.SLDPRT）")
    if folder_counts["02_Neutral_STEP"] == 0 and custom_rows:
        missing_checklist.append("缺少通用 STEP 数模（02_Neutral_STEP/.STEP），CNC 加工厂无法直接 CAM 编程")
    if custom_rows and not any(p.suffix.lower() == ".pdf" for p in collected_files.values()):
        missing_checklist.append("尚未附带车间生产 PDF 工程图（04_Drawings_PDF/.PDF），外发精加工前请补齐公差与粗糙度标注")
    if not bom_rows:
        missing_checklist.append("BOM 明细表为空，请至少扫描一个零件目录或添加自制件/标准件")

    if total_fail > 0:
        readiness_status = "DFM_BLOCKED"
        readiness_label = f"存在 {total_fail} 项 DFM 不可加工高风险（须先整改再下发）"
    elif not bom_rows or (custom_rows and folder_counts["02_Neutral_STEP"] == 0 and folder_counts["03_Laser_DXF"] == 0):
        readiness_status = "MISSING_ARTIFACTS"
        readiness_label = "缺少关键制造交付文件（STEP/DXF），暂不可直接发厂"
    elif geometry_issues or dfm_issues or unconfirmed_mfg_issues:
        readiness_status = "REVIEW_REQUIRED"
        if unconfirmed_mfg_issues and not (geometry_issues or dfm_issues):
            readiness_label = "存在未经确认的材料、热处理或公差要求，禁止作为正式制造要求下发。"
        else:
            readiness_label = "文件已汇总，建模、工艺检查或制造要求仍需复核，暂不可下发。"
    elif missing_checklist:
        readiness_status = "READY_WITH_ADVISORY"
        readiness_label = "交付资料有缺项，请核对清单后再使用。"
    else:
        readiness_status = "READY_FOR_MANUFACTURING"
        readiness_label = ("交付文件与 STEP 工艺检查已完成，生产前请复核图纸、公差及装配要求。"
                           if step_files else "标准件采购清单已生成，无 STEP 工艺检查。")

    # 6. Write ZIP atomically with exact SHA-256 inventory
    date_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    zip_name = f"{safe_proj}_{_safe_slug(rev, 'RevA')}_FactoryRelease_{date_tag}.zip"
    zip_path = pkg_dir / zip_name

    bom_csv_bytes = _render_ebom_csv(bom_rows)
    bom_json_bytes = json.dumps(bom_payload, ensure_ascii=False, indent=2).encode("utf-8")
    dfm_json_bytes = json.dumps(dfm_summary, ensure_ascii=False, indent=2).encode("utf-8")

    inventory: list[dict[str, Any]] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        # Artifact files
        for (bucket, _fname_low), fp in sorted(collected_files.items()):
            arc = f"{bucket}/{fp.name}"
            zf.write(fp, arcname=arc)
            inventory.append({
                "archive_path": arc,
                "folder": bucket,
                "bytes": fp.stat().st_size,
                "sha256": _sha256_file(fp),
            })

        # Generated BOM, DFM & traceability receipt files
        gen_blobs = [
            (f"05_BOM_ERP/EBOM_MBOM_{safe_proj}.csv", "05_BOM_ERP", bom_csv_bytes),
            (f"05_BOM_ERP/EBOM_MBOM_{safe_proj}.json", "05_BOM_ERP", bom_json_bytes),
            ("06_DFM_Receipt/DFM_AUDIT_SUMMARY.json", "06_DFM_Receipt", dfm_json_bytes),
        ]
        for extra_fn, extra_blob in sorted(clean_extra_receipts.items()):
            gen_blobs.append((f"06_DFM_Receipt/{extra_fn}", "06_DFM_Receipt", extra_blob))
        for arc, folder, blob in gen_blobs:
            zf.writestr(arc, blob)
            inventory.append({
                "archive_path": arc,
                "folder": folder,
                "bytes": len(blob),
                "sha256": _sha256_bytes(blob),
            })

        manifest = {
            "engine_version": "4.5.2-R9",
            "package_id": pkg_id,
            "project_name": project_name,
            "revision": rev,
            "designer": designer,
            "created_at": _utc_now(),
            "readiness_status": readiness_status,
            "readiness_label": readiness_label,
            "manufacturing_spec_confirmed": not unconfirmed_mfg_issues,
            "unconfirmed_manufacturing_issues": unconfirmed_mfg_issues,
            "missing_checklist": missing_checklist,
            "folder_counts": folder_counts,
            "bom_summary": bom_payload["summary"],
            "dfm_summary": {
                "scanned_step_count": dfm_summary["scanned_step_count"],
                "failed_step_count": dfm_summary["failed_step_count"],
                "requested": run_step_brep_dfm,
                "total_fail": total_fail,
                "total_warn": total_warn,
                "sw_solver_calls": 0,
            },
            "zip_filename": zip_name,
            "generated_drawings": generated_drawings,
            **({"traceability": traceability} if isinstance(traceability, dict) else {}),
            "files": inventory,
        }
        readme_bytes = _render_release_readme(manifest, bom_payload, dfm_summary).encode("utf-8")
        zf.writestr("06_DFM_Receipt/README_工厂下发说明.txt", readme_bytes)
        inventory.append({
            "archive_path": "06_DFM_Receipt/README_工厂下发说明.txt",
            "folder": "06_DFM_Receipt",
            "bytes": len(readme_bytes),
            "sha256": _sha256_bytes(readme_bytes),
        })
        manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
        zf.writestr("06_DFM_Receipt/RELEASE_MANIFEST.json", manifest_bytes)

    zip_bytes = zip_path.stat().st_size
    zip_sha256 = _sha256_file(zip_path)
    drw_tmp_dir = pkg_dir / "_auto_drawings"
    if drw_tmp_dir.is_dir():
        shutil.rmtree(drw_tmp_dir, ignore_errors=True)
    verification = verify_release_package_zip(zip_path, project_root=root)
    manifest["zip_path"] = str(zip_path)
    manifest["zip_bytes"] = zip_bytes
    manifest["zip_sha256"] = zip_sha256
    manifest["download_url"] = f"/api/workbench/release-packages/{pkg_id}/download"
    manifest["verify_url"] = f"/api/workbench/release-packages/{pkg_id}/verify"
    manifest["zip_integrity_verified"] = bool(verification["ok"])
    manifest["verification"] = verification
    manifest["bom"] = bom_payload
    manifest["dfm"] = dfm_summary

    # Persist lightweight index manifest alongside ZIP for fast listing
    (pkg_dir / "RELEASE_MANIFEST.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def list_release_packages(*, project_root: Path | None = None, limit: int = 20) -> list[dict[str, Any]]:
    """List previously generated factory release packages (newest first) with live disk integrity status."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    base = app_paths.get_output_root(root) / "release_packages"
    if not base.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for man_p in sorted(base.glob("*/RELEASE_MANIFEST.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            data = json.loads(man_p.read_text(encoding="utf-8"))
            zip_fn = str(data.get("zip_filename") or "")
            zp = man_p.parent / zip_fn if zip_fn else None
            disk_exists = bool(zp and zp.is_file())
            rec_sha = str(data.get("zip_sha256") or "")
            sha_ok = bool(disk_exists and zp is not None and (not rec_sha or _sha256_file(zp) == rec_sha))
            rec_readiness = data.get("readiness_status")
            live_readiness = (
                "INVALID_MISSING_ARCHIVE" if not disk_exists else
                ("TAMPERED" if not sha_ok else rec_readiness)
            )
            out.append({
                "package_id": data.get("package_id"),
                "project_name": data.get("project_name"),
                "revision": data.get("revision"),
                "created_at": data.get("created_at"),
                "readiness_status": live_readiness,
                "recorded_readiness_status": rec_readiness,
                "readiness_label": (
                    "磁盘交付包 ZIP 文件已缺失" if not disk_exists else
                    ("磁盘交付包 SHA-256 与清单不一致（疑似被修改）" if not sha_ok else data.get("readiness_label"))
                ),
                "disk_exists": disk_exists,
                "sha256_matched": sha_ok,
                "zip_integrity_verified": bool(disk_exists and sha_ok and data.get("zip_integrity_verified", True)),
                "zip_filename": zip_fn,
                "zip_bytes": zp.stat().st_size if (disk_exists and zp is not None) else data.get("zip_bytes", 0),
                "zip_sha256": rec_sha,
                "download_url": data.get("download_url"),
                "folder_counts": data.get("folder_counts"),
                "bom_summary": data.get("bom_summary"),
            })
            if len(out) >= limit:
                break
        except Exception:
            continue
    return out


def get_release_package_zip(package_id: str, *, project_root: Path | None = None) -> Path:
    """Safely locate a generated factory release ZIP by strict package_id."""
    pid = str(package_id or "").strip()
    if not _PKG_ID_RE.match(pid):
        raise ValueError(f"非法发布包编号：{package_id!r}")
    root = Path(project_root or PROJECT_ROOT).resolve()
    rel_base = (app_paths.get_output_root(root) / "release_packages").resolve()
    pkg_dir = (rel_base / pid).resolve()
    if not pkg_dir.is_dir() or not pkg_dir.is_relative_to(rel_base):
        raise FileNotFoundError(f"未找到工厂发布包：{pid}")
    zips = sorted(pkg_dir.glob("*.zip"))
    if not zips:
        raise FileNotFoundError(f"发布包 ZIP 文件缺失：{pid}")
    return zips[0]


def verify_release_package_zip(
    target: Path | str,
    *,
    project_root: Path | None = None,
    check_version_consistency: bool = True,
) -> dict[str, Any]:
    """R6/R8.4 Deep Integrity & Version Consistency Verification.

    Re-opens a factory release ZIP and verifies:
      1. Full ZIP CRC-32 (`testzip`) and zero unlisted/injected archive files;
      2. Every manifest entry's byte size, SHA-256, and STEP/PDF/CSV magic headers;
      3. Internal cross-file consistency (folder_counts, BOM JSON vs CSV vs manifest,
         DFM fail count vs readiness_status, DELIVERY_TRACEABILITY step_sha256 & INSTRUCTION_V{n});
      4. External consistency against sidecar RELEASE_MANIFEST.json and SQLite R5 immutable
         design_versions + artifacts registry (detects post-delivery ZIP replacement or version drift).
    """
    zp = target if isinstance(target, Path) else (
        Path(target) if Path(target).is_file() else get_release_package_zip(str(target), project_root=project_root)
    )
    zp = zp.resolve()
    if not zp.is_file():
        raise FileNotFoundError(f"发布包 ZIP 不存在：{zp}")

    issues: list[str] = []
    manifest: dict[str, Any] = {}
    verified_files = 0
    total_manifest_files = 0
    checked_steps = 0
    checked_pdfs = 0
    crc_ok = False
    unlisted_files: list[str] = []
    cross_file_checks: dict[str, Any] = {
        "folder_counts_ok": True,
        "bom_consistent": True,
        "dfm_consistent": True,
        "traceability_step_consistent": True,
    }
    step_blobs_sha: dict[str, str] = {}
    bom_json_obj: dict[str, Any] | None = None
    bom_csv_rows: int | None = None
    dfm_json_obj: dict[str, Any] | None = None
    trace_obj: dict[str, Any] | None = None
    archive_names: set[str] = set()

    try:
        with zipfile.ZipFile(zp, "r") as zf:
            bad_crc = zf.testzip()
            crc_ok = bad_crc is None
            if not crc_ok:
                issues.append(f"ZIP CRC 校验损坏：{bad_crc}")

            names = {n for n in zf.namelist() if not n.endswith("/")}
            archive_names = names
            man_key = "06_DFM_Receipt/RELEASE_MANIFEST.json"
            if man_key not in names:
                issues.append("缺少归档清单 06_DFM_Receipt/RELEASE_MANIFEST.json")
            else:
                try:
                    manifest = json.loads(zf.read(man_key).decode("utf-8"))
                except Exception as exc:
                    issues.append(f"归档清单 JSON 损坏：{exc}")

            files_list = manifest.get("files") if isinstance(manifest.get("files"), list) else []
            total_manifest_files = len(files_list)
            listed_paths = {str(item.get("archive_path") or "") for item in files_list if isinstance(item, dict)}
            unlisted_files = sorted(n for n in names if n != man_key and n not in listed_paths)
            if unlisted_files:
                issues.append(f"压缩包包含未登记文件（{len(unlisted_files)} 项）：{', '.join(unlisted_files[:4])}")

            actual_folder_counts: dict[str, int] = {
                "01_Native_CAD": 0,
                "02_Neutral_STEP": 0,
                "03_Laser_DXF": 0,
                "04_Drawings_PDF": 0,
                "05_BOM_ERP": 0,
                "06_DFM_Receipt": 1 if man_key in names else 0,
            }
            if any(n.startswith(f"{_VISUAL_QA_FOLDER}/") for n in names) or (
                isinstance(manifest.get("folder_counts"), dict) and _VISUAL_QA_FOLDER in manifest["folder_counts"]
            ):
                actual_folder_counts[_VISUAL_QA_FOLDER] = 0
            for item in files_list:
                arc = str(item.get("archive_path") or "")
                if not arc or arc not in names:
                    issues.append(f"清单记录缺失文件：{arc}")
                    continue
                blob = zf.read(arc)
                exp_bytes = item.get("bytes")
                exp_sha = str(item.get("sha256") or "")
                if exp_bytes is not None and len(blob) != int(exp_bytes):
                    issues.append(f"文件字节数不符：{arc} ({len(blob)} != {exp_bytes})")
                    continue
                got_sha = _sha256_bytes(blob)
                if exp_sha and got_sha != exp_sha:
                    issues.append(f"文件 SHA-256 校验不符：{arc}")
                    continue
                top_folder = arc.split("/", 1)[0]
                if top_folder in actual_folder_counts:
                    actual_folder_counts[top_folder] += 1
                low = arc.lower()
                if low.endswith((".step", ".stp")):
                    if not blob.lstrip().startswith(b"ISO-10303-21;"):
                        issues.append(f"STEP 文件头异常：{arc}")
                        continue
                    checked_steps += 1
                    step_blobs_sha[arc] = got_sha
                elif low.endswith(".pdf"):
                    if not blob.startswith(b"%PDF-"):
                        issues.append(f"PDF 文件头异常：{arc}")
                        continue
                    checked_pdfs += 1
                elif low.endswith(".dxf"):
                    dxf_txt = blob.decode("utf-8", errors="ignore")
                    if "SECTION" not in dxf_txt or "ENTITIES" not in dxf_txt or "EOF" not in dxf_txt:
                        issues.append(f"DXF 工程图结构异常：{arc}")
                        continue
                elif low.endswith(".png"):
                    if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
                        issues.append(f"PNG 图像文件头异常：{arc}")
                        continue
                elif low.endswith(".glb"):
                    if not blob.startswith(b"glTF"):
                        issues.append(f"GLB 文件头异常：{arc}")
                        continue
                elif low.endswith(".html"):
                    head_low = blob[:512].decode("utf-8", errors="ignore").lower()
                    if "<html" not in head_low and "<!doctype html" not in head_low:
                        issues.append(f"HTML 交互视图文件头异常：{arc}")
                        continue
                elif low.endswith(".3mf"):
                    if not blob.startswith(b"PK\x03\x04"):
                        issues.append(f"3MF 文件头异常：{arc}")
                        continue
                elif low.endswith(".csv"):
                    if not blob.startswith(b"\xef\xbb\xbf"):
                        issues.append(f"BOM CSV 缺少 UTF-8 BOM 头：{arc}")
                        continue
                    try:
                        csv_text = blob.decode("utf-8-sig")
                        rows = list(csv.reader(io.StringIO(csv_text)))
                        bom_csv_rows = max(0, len(rows) - 1) if rows else 0
                    except Exception as exc:
                        issues.append(f"BOM CSV 解析异常：{exc}")
                        continue
                elif top_folder == "05_BOM_ERP" and low.endswith(".json"):
                    try:
                        bom_json_obj = json.loads(blob.decode("utf-8"))
                    except Exception as exc:
                        issues.append(f"BOM JSON 损坏：{exc}")
                        continue
                elif arc == "06_DFM_Receipt/DFM_AUDIT_SUMMARY.json":
                    try:
                        dfm_json_obj = json.loads(blob.decode("utf-8"))
                    except Exception as exc:
                        issues.append(f"DFM 回执 JSON 损坏：{exc}")
                        continue
                elif arc == "06_DFM_Receipt/DELIVERY_TRACEABILITY.json":
                    try:
                        trace_obj = json.loads(blob.decode("utf-8"))
                    except Exception as exc:
                        issues.append(f"交付溯源回执 JSON 损坏：{exc}")
                        continue
                verified_files += 1

            # Cross-file consistency 1: 6-folder counts match manifest
            man_fc = manifest.get("folder_counts") if isinstance(manifest.get("folder_counts"), dict) else None
            if man_fc is not None:
                for k_f, act_n in actual_folder_counts.items():
                    if k_f in man_fc and int(man_fc[k_f]) != act_n:
                        cross_file_checks["folder_counts_ok"] = False
                        issues.append(f"目录 {k_f} 文件数与清单不符（实测 {act_n} != 清单 {man_fc[k_f]}）")

            # Cross-file consistency 2: BOM JSON vs CSV vs manifest bom_summary
            if isinstance(bom_json_obj, dict):
                bom_sum = bom_json_obj.get("summary") if isinstance(bom_json_obj.get("summary"), dict) else {}
                man_bom = manifest.get("bom_summary") if isinstance(manifest.get("bom_summary"), dict) else {}
                j_items = bom_sum.get("total_line_items")
                m_items = man_bom.get("total_line_items")
                if j_items is not None and m_items is not None and int(j_items) != int(m_items):
                    cross_file_checks["bom_consistent"] = False
                    issues.append(f"BOM 明细行数与归档清单不符（BOM JSON {j_items} != 清单 {m_items}）")
                if j_items is not None and bom_csv_rows is not None and bom_csv_rows != int(j_items):
                    cross_file_checks["bom_consistent"] = False
                    issues.append(f"BOM CSV 数据行数（{bom_csv_rows}）与 BOM JSON（{j_items}）不一致")
                # R9.3 + R10.1: Verify unconfirmed specs, untrusted draft sources, or unacknowledged unknown grades NEVER claim READY_FOR_MANUFACTURING
                bom_items_list = bom_json_obj.get("items") if isinstance(bom_json_obj.get("items"), list) else []
                has_unconfirmed_custom = any(
                    isinstance(bi, dict)
                    and not bi.get("is_purchased", False)
                    and (
                        bi.get("manufacturing_confirmed") is False
                        or bool(bi.get("unconfirmed_fields"))
                        or bi.get("material_source") in ("unconfirmed", "ai_inferred", "build_report_default", "instruction_drawing_draft")
                        or (bi.get("material_grade_status") == "unknown_grade" and not bi.get("unknown_grade_acknowledged"))
                        or any(not _is_confirmed_mfg(bi.get(k)) for k in ("material", "heat_treatment", "general_tolerance"))
                    )
                    for bi in bom_items_list
                )
                if has_unconfirmed_custom and manifest.get("readiness_status") == "READY_FOR_MANUFACTURING":
                    cross_file_checks["manufacturing_spec_honest"] = False
                    issues.append("存在未经确认的材料、未知牌号、草案来源材料、热处理或公差要求，禁止标记为 READY_FOR_MANUFACTURING")

            # Cross-file consistency 3: DFM audit vs manifest dfm_summary & readiness honesty
            if isinstance(dfm_json_obj, dict):
                dfm_fails = int(dfm_json_obj.get("total_fail") or 0)
                man_dfm = manifest.get("dfm_summary") if isinstance(manifest.get("dfm_summary"), dict) else {}
                if "total_fail" in man_dfm and int(man_dfm["total_fail"]) != dfm_fails:
                    cross_file_checks["dfm_consistent"] = False
                    issues.append(f"DFM 失败计数不一致（DFM 回执 {dfm_fails} != 清单 {man_dfm['total_fail']}）")
                if dfm_fails > 0 and manifest.get("readiness_status") == "READY_FOR_MANUFACTURING":
                    cross_file_checks["dfm_consistent"] = False
                    issues.append("DFM 存在高风险失败项，但交付包状态被误标为 READY_FOR_MANUFACTURING")

            # Cross-file consistency 4: DELIVERY_TRACEABILITY vs archived STEP & INSTRUCTION_V{n}
            if isinstance(trace_obj, dict):
                tr_step_sha = str(trace_obj.get("step_sha256") or "").strip()
                if tr_step_sha and step_blobs_sha and tr_step_sha not in step_blobs_sha.values():
                    cross_file_checks["traceability_step_consistent"] = False
                    issues.append("交付包内 STEP 文件哈希与 DELIVERY_TRACEABILITY.json 记录不一致")
                tr_ver = trace_obj.get("version")
                if isinstance(tr_ver, int):
                    instr_arc = f"06_DFM_Receipt/INSTRUCTION_V{tr_ver}.json"
                    if instr_arc not in names:
                        cross_file_checks["traceability_step_consistent"] = False
                        issues.append(f"缺少对应版本的脱敏特征树快照：{instr_arc}")
                tr_status = str(trace_obj.get("version_status") or "")
                if tr_status and tr_status != "PASS" and manifest.get("readiness_status") == "READY_FOR_MANUFACTURING":
                    cross_file_checks["traceability_step_consistent"] = False
                    issues.append(f"未验收通过版本（{tr_status}）禁止标记为 READY_FOR_MANUFACTURING")
    except zipfile.BadZipFile as exc:
        issues.append(f"非法或损坏的 ZIP 压缩包：{exc}")

    zip_bytes_actual = zp.stat().st_size
    zip_sha_actual = _sha256_file(zp)

    # External consistency checks: sidecar manifest + SQLite R5 immutable version & artifact registry
    vc_issues: list[str] = []
    sidecar_matched: bool | None = None
    sqlite_version_matched: bool | None = None
    sqlite_artifact_matched: bool | None = None
    tr_proj_id = str((trace_obj or {}).get("project_id") or "").strip() or None
    tr_ver_num = (trace_obj or {}).get("version") if isinstance((trace_obj or {}).get("version"), int) else None

    sidecar_path = zp.parent / "RELEASE_MANIFEST.json"
    if sidecar_path.is_file():
        try:
            sidecar = json.loads(sidecar_path.read_text(encoding="utf-8"))
            sc_sha = str(sidecar.get("zip_sha256") or "")
            sc_bytes = sidecar.get("zip_bytes")
            sc_pid = sidecar.get("package_id")
            if sc_sha and sc_sha != zip_sha_actual:
                sidecar_matched = False
                vc_issues.append("磁盘 ZIP 哈希与目录索引 RELEASE_MANIFEST.json 不一致（压缩包已被修改或替换）")
            elif sc_bytes is not None and int(sc_bytes) != zip_bytes_actual:
                sidecar_matched = False
                vc_issues.append("磁盘 ZIP 字节数与目录索引 RELEASE_MANIFEST.json 不一致")
            elif sc_pid and manifest.get("package_id") and sc_pid != manifest.get("package_id"):
                sidecar_matched = False
                vc_issues.append("磁盘目录索引 package_id 与压缩包内置清单不一致")
            else:
                sidecar_matched = True
        except Exception as exc:
            sidecar_matched = False
            vc_issues.append(f"目录索引 RELEASE_MANIFEST.json 损坏：{exc}")

    if check_version_consistency and tr_proj_id and tr_ver_num is not None:
        try:
            try:
                from core import project_store
            except ImportError:
                from src.core import project_store

            root_dir = Path(project_root or PROJECT_ROOT).resolve()
            ver_meta = project_store.read_design_version(
                tr_proj_id, int(tr_ver_num), download=False, project_root=root_dir
            )
            v_ok = True
            db_step_sha = str(ver_meta.get("step_sha256") or "")
            tr_step_sha = str((trace_obj or {}).get("step_sha256") or "")
            if db_step_sha and tr_step_sha and db_step_sha != tr_step_sha:
                v_ok = False
                vc_issues.append(f"SQLite 版本 V{tr_ver_num} 的 STEP SHA-256 与交付包溯源记录不一致")
            if db_step_sha and step_blobs_sha and db_step_sha not in step_blobs_sha.values():
                v_ok = False
                vc_issues.append(f"交付包内 STEP 文件与 SQLite 不可变版本 V{tr_ver_num} 不一致")
            db_digest = str(ver_meta.get("digest") or "")
            tr_digest = str((trace_obj or {}).get("version_digest") or "")
            if db_digest and tr_digest and db_digest != tr_digest:
                v_ok = False
                vc_issues.append(f"交付包版本摘要与 SQLite 版本 V{tr_ver_num} digest 不一致")
            db_status = str(ver_meta.get("status") or "")
            tr_status = str((trace_obj or {}).get("version_status") or "")
            if db_status and tr_status and db_status != tr_status:
                v_ok = False
                vc_issues.append(f"交付包记录的版本状态（{tr_status}）与 SQLite 当前状态（{db_status}）不一致")
            sqlite_version_matched = v_ok

            # Verify matching SQLite artifact entry if already registered
            pkg_id_cur = str(manifest.get("package_id") or "")
            if pkg_id_cur:
                arts = project_store.list_artifacts(
                    kind="release_zip",
                    project_id=tr_proj_id,
                    limit=100,
                    auto_sync_if_empty=False,
                    project_root=root_dir,
                )
                matched_art = next(
                    (a for a in arts if isinstance(a.get("meta"), dict) and a["meta"].get("package_id") == pkg_id_cur),
                    None,
                )
                if matched_art is not None:
                    a_ok = True
                    if matched_art.get("sha256") and matched_art["sha256"] != zip_sha_actual:
                        a_ok = False
                        vc_issues.append("磁盘交付包 SHA-256 与 SQLite 项目交付台账记录不一致（疑似落盘后被篡改）")
                    if matched_art.get("size_bytes") is not None and int(matched_art["size_bytes"]) != zip_bytes_actual:
                        a_ok = False
                        vc_issues.append("磁盘交付包大小与 SQLite 项目交付台账记录不一致")
                    sqlite_artifact_matched = a_ok
        except FileNotFoundError:
            sqlite_version_matched = False
            vc_issues.append(f"项目库中未找到对应的源版本记录：{tr_proj_id} V{tr_ver_num}")
        except Exception as exc:
            sqlite_version_matched = False
            vc_issues.append(f"版本一致性核验异常：{exc}")

    issues.extend(vc_issues)
    vc_checked = bool(sidecar_matched is not None or sqlite_version_matched is not None or sqlite_artifact_matched is not None)
    vc_consistent = not vc_issues

    return {
        "ok": crc_ok and not issues and total_manifest_files > 0,
        "package_id": manifest.get("package_id"),
        "zip_filename": zp.name,
        "zip_bytes": zip_bytes_actual,
        "zip_sha256": zip_sha_actual,
        "crc_ok": crc_ok,
        "verified_files": verified_files,
        "total_manifest_files": total_manifest_files,
        "unlisted_files": unlisted_files,
        "checked_step_headers": checked_steps,
        "checked_pdf_headers": checked_pdfs,
        "readiness_status": manifest.get("readiness_status"),
        "cross_file_checks": cross_file_checks,
        "version_consistency": {
            "checked": vc_checked,
            "consistent": vc_consistent,
            "project_id": tr_proj_id,
            "version": tr_ver_num,
            "sidecar_matched": sidecar_matched,
            "sqlite_version_matched": sqlite_version_matched,
            "sqlite_artifact_matched": sqlite_artifact_matched,
            "issues": vc_issues,
        },
        "verified_at": _utc_now(),
        "issues": issues,
    }


def verify_project_delivery_consistency(
    project_id: str,
    *,
    project_root: Path | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    """R8.4 Project-wide Delivery Audit: verify every registered delivery ZIP against SQLite versions."""
    root = Path(project_root or PROJECT_ROOT).resolve()
    deliveries = list_project_deliveries(project_id, project_root=root, limit=limit)
    results: list[dict[str, Any]] = []
    passed = 0
    failed = 0
    for d in deliveries:
        pid = str(d.get("package_id") or "")
        if not pid:
            failed += 1
            results.append({"package_id": "", "version": d.get("version"), "ok": False, "issues": ["交付记录缺少 package_id"]})
            continue
        try:
            ver = verify_release_package_zip(pid, project_root=root, check_version_consistency=True)
            if ver["ok"]:
                passed += 1
            else:
                failed += 1
            results.append({
                "package_id": pid,
                "version": d.get("version"),
                "ok": ver["ok"],
                "zip_sha256": ver["zip_sha256"],
                "version_consistency": ver["version_consistency"],
                "issues": ver["issues"],
            })
        except FileNotFoundError as exc:
            failed += 1
            results.append({"package_id": pid, "version": d.get("version"), "ok": False, "issues": [str(exc)]})
    return {
        "ok": failed == 0,
        "project_id": project_id,
        "total_deliveries": len(deliveries),
        "passed_count": passed,
        "failed_count": failed,
        "results": results,
        "verified_at": _utc_now(),
    }


def build_version_delivery_package(
    project_id: str,
    version: int,
    *,
    revision: str | None = None,
    designer: str = "AIMR-R6",
    material: str | None = None,
    supply_condition: str | None = None,
    heat_treatment: str | None = None,
    surface_finish: str | None = None,
    general_tolerance: str | None = None,
    dfm_process: str | None = None,
    auto_generate_drawings: bool = True,
    run_step_brep_dfm: bool = True,
    cots_items: list[dict[str, Any]] | None = None,
    fastener_kits: list[dict[str, Any]] | None = None,
    strict_gate: bool = False,
    confirmed_by: str = "",
    unknown_grade_acknowledged: bool = False,
    custom_density_kg_m3: float | None = None,
    material_source: str = "",
    supply_condition_source: str = "",
    heat_treatment_source: str = "",
    surface_finish_source: str = "",
    general_tolerance_source: str = "",
    project_root: Path | None = None,
) -> dict[str, Any]:
    """R6/R9.3 Engineering Delivery Closed Loop: turn an immutable R5 project version into a
    verified 6-folder factory delivery ZIP (STEP + GB A3 PDF + B-rep DFM + EBOM/MBOM +
    provenance receipt + ZIP CRC/SHA-256 self-check) without fabricating unconfirmed manufacturing specs."""
    try:
        from core import project_store
    except ImportError:
        from src.core import project_store

    root = Path(project_root or PROJECT_ROOT).resolve()
    proj = project_store.get_project(project_id, project_root=root)
    ver_meta = project_store.read_design_version(project_id, int(version), download=False, project_root=root)
    try:
        step_bytes = project_store.read_design_version(project_id, int(version), download=True, project_root=root)
    except FileNotFoundError as exc:
        raise ValueError("该版本为纯参数草稿，尚未生成 STEP 实体，请先完成开源建模后再执行工程交付。") from exc

    v_status = str(ver_meta.get("status") or "NOT_VERIFIED")
    if strict_gate and v_status != "PASS":
        raise ValueError(
            f"严格交付门禁拦截：V{version} 当前几何验收状态为 {v_status}，须独立 STEP 验收 PASS 后方可正式发厂。"
        )

    extra_geom_issues: list[str] = []
    if v_status == "FAIL":
        extra_geom_issues.append(f"版本 V{version} 独立 STEP 几何验收未通过（FAIL），须修模并复验后再下发加工。")
    elif v_status == "REVIEW_REQUIRED":
        extra_geom_issues.append(f"版本 V{version} 独立 STEP 几何验收存在待人工复核项（REVIEW_REQUIRED）。")
    elif v_status != "PASS":
        extra_geom_issues.append(f"版本 V{version} 尚未完成独立 STEP 几何验收（{v_status}），发厂前请补做验收复核。")

    instr = ver_meta.get("instruction") if isinstance(ver_meta.get("instruction"), dict) else {}
    mcfg = instr.get("manufacturing") if isinstance(instr.get("manufacturing"), dict) else {}
    part_name = str(ver_meta.get("name") or instr.get("name") or proj["name"] or f"Part_V{version}")
    safe_part = _safe_slug(part_name, f"Part_V{version}")
    safe_proj = _safe_slug(proj["name"], "AIMR_Project")
    rev_tag = str(revision or f"V{int(version)}").strip()[:24]
    eff_process = str(dfm_process or mcfg.get("process") or proj.get("process_type") or "cnc_machining").strip()
    if eff_process not in ("cnc_machining", "sheet_metal", "turning", "injection_molding", "3d_printing"):
        eff_process = "cnc_machining"

    # R9.3 + R10.1: Only use explicitly confirmed material (preserving unknown grades verbatim, NEVER silently falling back to Q235!)
    psign = mcfg.get("process_confirmation") if isinstance(mcfg.get("process_confirmation"), dict) else {}
    eff_conf_by = str(confirmed_by or psign.get("confirmed_by") or mcfg.get("confirmed_by") or "").strip()
    eff_unk_ack = bool(unknown_grade_acknowledged or psign.get("unknown_grade_acknowledged") or mcfg.get("unknown_grade_acknowledged"))
    eff_cust_dens = custom_density_kg_m3
    if eff_cust_dens is None and isinstance(mcfg.get("density_kg_m3"), (int, float)) and float(mcfg["density_kg_m3"]) > 0:
        eff_cust_dens = float(mcfg["density_kg_m3"])

    if _is_confirmed_mfg(material):
        raw_mat = material
        eff_mat_src = str(material_source or "explicit_arg").strip()
    elif _is_confirmed_mfg(mcfg.get("material")):
        raw_mat = mcfg.get("material")
        eff_mat_src = str(material_source or mcfg.get("material_source") or "instruction_manufacturing").strip()
    else:
        raw_mat = ""
        eff_mat_src = "unconfirmed"

    raw_cond = supply_condition if _is_confirmed_mfg(supply_condition) else mcfg.get("supply_condition")
    eff_cond_src = str(supply_condition_source or ("explicit_arg" if _is_confirmed_mfg(supply_condition) else (mcfg.get("supply_condition_source") or ("instruction_manufacturing" if _is_confirmed_mfg(mcfg.get("supply_condition")) else "")))).strip()
    raw_ht = heat_treatment if _is_confirmed_mfg(heat_treatment) else mcfg.get("heat_treatment")
    eff_ht_src = str(heat_treatment_source or ("explicit_arg" if _is_confirmed_mfg(heat_treatment) else (mcfg.get("heat_treatment_source") or ("instruction_manufacturing" if _is_confirmed_mfg(mcfg.get("heat_treatment")) else "")))).strip()
    raw_sf = surface_finish if _is_confirmed_mfg(surface_finish) else mcfg.get("surface_finish")
    eff_sf_src = str(surface_finish_source or ("explicit_arg" if _is_confirmed_mfg(surface_finish) else (mcfg.get("surface_finish_source") or ("instruction_manufacturing" if _is_confirmed_mfg(mcfg.get("surface_finish")) else "")))).strip()
    raw_tol = general_tolerance if _is_confirmed_mfg(general_tolerance) else mcfg.get("general_tolerance")
    eff_tol_src = str(general_tolerance_source or ("explicit_arg" if _is_confirmed_mfg(general_tolerance) else (mcfg.get("general_tolerance_source") or ("instruction_manufacturing" if _is_confirmed_mfg(mcfg.get("general_tolerance")) else "")))).strip()

    proc_spec = gdt_engine.resolve_manufacturing_process_spec(
        raw_material=raw_mat,
        material_source=eff_mat_src,
        supply_condition=raw_cond,
        supply_condition_source=eff_cond_src,
        heat_treatment=raw_ht,
        heat_treatment_source=eff_ht_src,
        surface_finish=raw_sf,
        surface_finish_source=eff_sf_src,
        general_tolerance=raw_tol,
        general_tolerance_source=eff_tol_src,
        confirmed_by=eff_conf_by,
        unknown_grade_acknowledged=eff_unk_ack,
        custom_density_kg_m3=eff_cust_dens,
    )
    mat_eval = proc_spec["material_eval"]
    mat_confirmed = bool(mat_eval["material_confirmed"])

    vol_mm3 = ver_meta.get("volume_mm3")
    est_mass_kg = 0.0
    if mat_confirmed and mat_eval.get("density_kg_m3") is not None and isinstance(vol_mm3, (int, float)) and vol_mm3 > 0:
        est_mass_kg = round((float(vol_mm3) * 1e-9) * float(mat_eval["density_kg_m3"]), 5)

    out_root = app_paths.get_output_root(root, create=True)
    stage_dir = (out_root / "release_packages" / f"_r6_stage_{uuid4().hex[:10]}").resolve()
    stage_dir.mkdir(parents=True, exist_ok=True)
    try:
        step_filename = f"{safe_part}_V{int(version)}.step"
        step_file = stage_dir / step_filename
        step_file.write_bytes(step_bytes)
        (stage_dir / "instruction.json").write_text(
            json.dumps(instr, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        # Pick up optional 1:1 sheet-metal flat DXF if the originating OCC build directory still exists
        dxf_stage_file: Path | None = None
        orig_bid = str(ver_meta.get("build_id") or "").strip()
        if orig_bid:
            orig_dir = (out_root / "occ_builds" / orig_bid).resolve()
            if orig_dir.is_dir():
                dxfs = sorted(orig_dir.glob("*_flat.dxf"))
                if dxfs:
                    dxf_stage_file = stage_dir / dxfs[0].name
                    shutil.copy2(dxfs[0], dxf_stage_file)

        # Synthesize clean build_report.json matching the immutable R5 STEP so _step_review_issues validates exact SHA
        synth_report = {
            "build_id": orig_bid or f"VER_{project_id}_V{int(version)}",
            "name": part_name,
            "step": str(step_file),
            "step_sha256": ver_meta.get("step_sha256") or _sha256_bytes(step_bytes),
            "accepted": v_status == "PASS",
            "warnings": [],
            "dims_mm": ver_meta.get("dims_mm"),
            "acceptance": {
                "status": v_status,
                "passed": v_status == "PASS",
                "review_items": ["版本存在待复核项"] if v_status == "REVIEW_REQUIRED" else [],
            },
        }
        (stage_dir / "build_report.json").write_text(
            json.dumps(synth_report, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        drawing_no = str(mcfg.get("drawing_no") or f"{safe_proj[:14]}-V{int(version)}")
        proc_label = {
            "cnc_machining": "CNC 机加工",
            "sheet_metal": "激光下料 + 数控折弯",
            "turning": "数控车磨",
            "injection_molding": "注塑成型",
            "3d_printing": "增材制造 (3D打印)",
        }.get(eff_process, "CNC 机加工")
        custom_entry: dict[str, Any] = {
            "drawing_no": drawing_no,
            "name": part_name,
            "spec_or_standard": f"项目版本 V{int(version)}（按图加工）",
            "category": "自制件",
            "is_purchased": False,
            "qty": 1,
            "material": mat_eval["raw_input"] if mat_eval["grade_status"] == "unknown_grade" else (mat_eval["display_material"] if mat_confirmed else ""),
            "material_source": mat_eval["material_source"],
            "supply_condition": str(raw_cond).strip() if _is_confirmed_mfg(raw_cond) else "",
            "supply_condition_source": eff_cond_src,
            "confirmed_by": eff_conf_by,
            "unknown_grade_acknowledged": eff_unk_ack,
            "custom_density_kg_m3": eff_cust_dens,
            "heat_treatment": str(raw_ht).strip() if _is_confirmed_mfg(raw_ht) else "",
            "heat_treatment_source": eff_ht_src,
            "surface_finish": str(raw_sf).strip() if _is_confirmed_mfg(raw_sf) else "",
            "surface_finish_source": eff_sf_src,
            "process": proc_label,
            "unit_mass_kg": est_mass_kg,
            "general_tolerance": str(raw_tol).strip() if _is_confirmed_mfg(raw_tol) else "",
            "general_tolerance_source": eff_tol_src,
            "notes": ver_meta.get("note") or f"源自 {project_id} V{int(version)}",
            "step_path": str(step_file),
        }
        if dxf_stage_file is not None:
            custom_entry["dxf_path"] = str(dxf_stage_file)

        traceability = {
            "delivery_loop": "R6+R9+R10",
            "project_id": project_id,
            "project_name": proj["name"],
            "project_process_type": proj.get("process_type"),
            "version": int(version),
            "parent_version": ver_meta.get("parent"),
            "version_created_at": ver_meta.get("created_at"),
            "version_note": ver_meta.get("note") or "",
            "version_digest": ver_meta.get("digest"),
            "version_status": v_status,
            "step_sha256": ver_meta.get("step_sha256"),
            "dims_mm": ver_meta.get("dims_mm"),
            "volume_mm3": vol_mm3,
            "requirements_text": ver_meta.get("requirements_text") or "",
            "strict_gate": bool(strict_gate),
            "manufacturing_confirmation": {
                "material_confirmed": mat_confirmed,
                "material_source": mat_eval["material_source"],
                "material_grade_status": mat_eval["grade_status"],
                "material_known_in_catalog": mat_eval["known_in_catalog"],
                "unknown_grade_acknowledged": mat_eval["unknown_grade_acknowledged"],
                "confirmed_by": eff_conf_by,
                "heat_treatment_confirmed": _is_confirmed_mfg(raw_ht),
                "general_tolerance_confirmed": _is_confirmed_mfg(raw_tol),
                "surface_finish_confirmed": _is_confirmed_mfg(raw_sf),
            },
        }
        sanitized_instr, _ = project_store.sanitize_json_obj(instr)
        extra_blobs = {
            "DELIVERY_TRACEABILITY.json": json.dumps(traceability, ensure_ascii=False, indent=2).encode("utf-8"),
            f"INSTRUCTION_V{int(version)}.json": json.dumps(sanitized_instr, ensure_ascii=False, indent=2).encode("utf-8"),
        }

        manifest = build_factory_release_package(
            project_name=proj["name"],
            revision=rev_tag,
            designer=designer,
            custom_parts=[custom_entry],
            cots_items=cots_items,
            fastener_kits=fastener_kits,
            dfm_process=eff_process,
            run_step_brep_dfm=run_step_brep_dfm,
            auto_generate_drawings=auto_generate_drawings,
            extra_receipt_blobs=extra_blobs,
            traceability=traceability,
            extra_geometry_issues=extra_geom_issues,
            project_root=root,
        )
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    # Register delivered ZIP inside SQLite project artifact registry for persistent tracking
    try:
        project_store.register_artifact(
            manifest["zip_path"],
            kind="release_zip",
            name=manifest["zip_filename"],
            project_id=project_id,
            meta={
                "package_id": manifest["package_id"],
                "version": int(version),
                "revision": rev_tag,
                "readiness_status": manifest["readiness_status"],
                "readiness_label": manifest["readiness_label"],
                "manufacturing_spec_confirmed": bool(manifest.get("manufacturing_spec_confirmed", False)),
                "zip_integrity_verified": manifest.get("zip_integrity_verified", False),
                "drawing_count": len(manifest.get("generated_drawings") or []),
                "download_url": manifest["download_url"],
                "verify_url": manifest["verify_url"],
                "disk_exists": True,
            },
            project_root=root,
        )
    except Exception:
        pass
    return manifest


def list_project_deliveries(
    project_id: str,
    *,
    project_root: Path | None = None,
    limit: int = 30,
    refresh_status: bool = True,
) -> list[dict[str, Any]]:
    """List R6/R9.5 delivery packages associated with a specific project_id with live disk & version status."""
    try:
        from core import project_store
    except ImportError:
        from src.core import project_store

    root = Path(project_root or PROJECT_ROOT).resolve()
    artifacts = project_store.list_artifacts(
        kind="release_zip",
        project_id=project_id,
        limit=limit,
        auto_sync_if_empty=False,
        project_root=root,
    )
    out: list[dict[str, Any]] = []
    for art in artifacts:
        meta = dict(art.get("meta") or {}) if isinstance(art.get("meta"), dict) else {}
        zp = Path(str(art.get("abs_path") or "")) if art.get("abs_path") else None
        # Hydrate missing historical metadata from sibling RELEASE_MANIFEST.json if previously wiped
        if zp is not None and not meta.get("package_id"):
            sc_path = zp.parent / "RELEASE_MANIFEST.json"
            if sc_path.is_file():
                try:
                    sc = json.loads(sc_path.read_text(encoding="utf-8"))
                    tr = sc.get("traceability") if isinstance(sc.get("traceability"), dict) else {}
                    meta.setdefault("package_id", sc.get("package_id") or zp.parent.name)
                    meta.setdefault("version", tr.get("version"))
                    meta.setdefault("revision", sc.get("revision"))
                    meta.setdefault("readiness_status", sc.get("readiness_status"))
                    meta.setdefault("readiness_label", sc.get("readiness_label"))
                    meta.setdefault("zip_integrity_verified", sc.get("zip_integrity_verified", True))
                    meta.setdefault("drawing_count", len(sc.get("generated_drawings") or []))
                except Exception:
                    pass
        pkg_id = str(meta.get("package_id") or (zp.parent.name if zp is not None else ""))
        rec_readiness = meta.get("readiness_status")
        rec_label = meta.get("readiness_label")
        rec_verified = bool(meta.get("zip_integrity_verified"))

        disk_exists = bool(zp and zp.is_file())
        sha_matched: bool | None = None
        live_verified = rec_verified
        live_readiness = rec_readiness
        live_label = rec_label
        status_issues: list[str] = []

        if refresh_status:
            if not disk_exists:
                live_verified = False
                sha_matched = False
                live_readiness = "INVALID_MISSING_ARCHIVE"
                live_label = "历史交付包 ZIP 文件已缺失，无法发厂或下载。"
                status_issues.append("磁盘交付包 ZIP 文件已缺失")
            else:
                assert zp is not None
                actual_sha = _sha256_file(zp)
                actual_size = zp.stat().st_size
                rec_sha = str(art.get("sha256") or "")
                rec_size = art.get("size_bytes")
                sha_matched = (not rec_sha or actual_sha == rec_sha) and (rec_size is None or int(rec_size) == actual_size)
                if not sha_matched:
                    live_verified = False
                    live_readiness = "TAMPERED"
                    live_label = "磁盘交付包与历史归档记录 SHA-256/大小不一致（疑似被篡改）。"
                    status_issues.append("磁盘交付包与 SQLite 历史记录不一致（疑似被篡改）")
                # Check sibling sidecar manifest drift
                sc_path = zp.parent / "RELEASE_MANIFEST.json"
                if sc_path.is_file():
                    try:
                        sc = json.loads(sc_path.read_text(encoding="utf-8"))
                        sc_sha = str(sc.get("zip_sha256") or "")
                        if sc_sha and sc_sha != actual_sha:
                            live_verified = False
                            sha_matched = False
                            live_readiness = "TAMPERED"
                            live_label = "磁盘交付包与清单 RELEASE_MANIFEST.json 不一致。"
                            status_issues.append("磁盘交付包与目录清单哈希不一致")
                    except Exception:
                        live_verified = False
                        status_issues.append("目录清单 RELEASE_MANIFEST.json 损坏")
                # Check source design version still exists in SQLite
                ver_num = meta.get("version")
                if isinstance(ver_num, int):
                    try:
                        project_store.read_design_version(project_id, ver_num, download=False, project_root=root)
                    except FileNotFoundError:
                        live_verified = False
                        status_issues.append(f"对应源版本 V{ver_num} 在项目库中不存在")
                    except Exception as exc:
                        live_verified = False
                        status_issues.append(f"源版本 V{ver_num} 校验异常：{exc}")

        if not disk_exists:
            delivery_status = "MISSING_ON_DISK"
        elif sha_matched is False or status_issues:
            delivery_status = "TAMPERED" if sha_matched is False else "DRIFTED"
        elif live_readiness == "READY_FOR_MANUFACTURING" and live_verified:
            delivery_status = "VERIFIED"
        elif live_readiness in ("DFM_BLOCKED", "MISSING_ARTIFACTS"):
            delivery_status = "BLOCKED"
        else:
            delivery_status = "REVIEW_REQUIRED"

        out.append({
            "artifact_id": art["artifact_id"],
            "package_id": pkg_id,
            "project_id": project_id,
            "version": meta.get("version"),
            "revision": meta.get("revision"),
            "zip_filename": art["name"],
            "zip_bytes": art["size_bytes"],
            "zip_sha256": art["sha256"],
            "delivery_status": delivery_status,
            "disk_exists": disk_exists,
            "sha256_matched": sha_matched,
            "readiness_status": live_readiness,
            "recorded_readiness_status": rec_readiness,
            "readiness_label": live_label,
            "zip_integrity_verified": live_verified,
            "status_issues": status_issues,
            "drawing_count": int(meta.get("drawing_count") or 0),
            "created_at": art["created_at"],
            "download_url": meta.get("download_url") or (f"/api/workbench/release-packages/{pkg_id}/download" if pkg_id else None),
            "verify_url": meta.get("verify_url") or (f"/api/workbench/release-packages/{pkg_id}/verify" if pkg_id else None),
        })
    return out
