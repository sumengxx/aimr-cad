"""Level 2 (M4) Case-Driven Engineering Design Orchestrator.

Implements the complete six-stage traceable engineering design workflow:
  1. Frozen Task Requirements & Material/Load Provenance
  2. Cross-Case Applicability Matrix (function -> interface -> bounds -> material)
  3. Parameter Transfer Provenance & Multi-Candidate Synthesis (with explicit refusal controls)
  4. Schema v2 / GB Compliance / L1 Precheck + Analytical Engineering Sizing + Pareto Frontier
  5. Controlled Native SolidWorks Build, B-rep Measurement, Motion/Interference & Reopen Comparison
  6. External FEA Evidence Version/Staleness Audit & Markdown/JSON Qualification Report

Strictly enforces separation of concerns:
  - `geometry_status` (planned / passed / failed)
  - `analytical_precheck_status` (passed / failed)
  - `mechanical_status` (not_run / unverified / stale / failed / passed)
  - `engineering_accepted` (True ONLY after valid, non-stale external FEA engineering evidence)
"""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import itertools
import json
import math
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from core import compiler
from core import engineering_materials as matlib
from core import workbench_case_library as caselib
from core.schema import validate_instruction
from validation.engine import validate_compliance

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DESIGNS_DIR = PROJECT_ROOT / "output" / "workbench_case_designs"
MAX_CANDIDATES = 36
VALID_RANKING_MODES = ("min_mass", "max_safety_factor", "balanced")
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256_json(payload: Any) -> str:
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(raw).hexdigest()


def _sha256_file(path: Path) -> str:
    h = sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _designs_root(designs_dir: Path | None = None) -> Path:
    return (Path(designs_dir) if designs_dir is not None else Path(DEFAULT_DESIGNS_DIR)).resolve()


def _safe_design_dir(design_id: str, designs_dir: Path | None = None) -> Path:
    did = str(design_id or "").strip()
    if not _SAFE_ID_RE.fullmatch(did):
        raise ValueError("设计任务 ID 格式无效。")
    root = _designs_root(designs_dir)
    d = (root / did).resolve()
    if d.parent != root:
        raise ValueError("设计任务路径越界。")
    return d


def _parse_variant_values(raw: Any, key: str) -> list[float]:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        vals = [float(raw)]
    elif isinstance(raw, str):
        parts = [s.strip() for s in re.split(r"[,，;\s]+", raw.strip()) if s.strip()]
        vals = [float(x) for x in parts]
    elif isinstance(raw, list):
        vals = [float(x) for x in raw if x is not None and x != "" and not isinstance(x, bool)]
    else:
        raise ValueError(f"候选变量 {key} 必须为数字列表。")
    if not vals:
        raise ValueError(f"候选变量 {key} 不能为空。")
    cleaned: list[float] = []
    for v in vals:
        if not math.isfinite(v):
            raise ValueError(f"候选变量 {key} 包含非法数值。")
        rv = round(v, 4)
        if rv not in cleaned:
            cleaned.append(rv)
    return cleaned


def evaluate_case_applicability(
    *,
    function: str | None,
    case_id: str | None,
    material: dict[str, Any],
    interface: dict[str, Any],
    envelope: dict[str, Any],
    custom_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Evaluate every built-in engineering case (and requested custom parametric case) against task."""
    all_cases = caselib.list_all_executable_cases(custom_dir=custom_dir)
    pool: dict[str, dict[str, Any]] = dict(caselib.BUILTIN_CASES)
    if case_id and case_id in all_cases and case_id not in pool:
        pool[case_id] = all_cases[case_id]

    target_func = str(function or "").strip()
    if not target_func and case_id and case_id in pool:
        target_func = pool[case_id]["function"]

    matrix: list[dict[str, Any]] = []
    selected: dict[str, Any] | None = None

    for cid, case in pool.items():
        reasons: list[str] = []
        warnings: list[str] = []
        if target_func and case["function"] != target_func:
            reasons.append(f"FUNCTION_MISMATCH: 案例功能为 {case['function_label']}，与当前目标 {target_func} 不符")

        # Check interface values against case parameter_bounds when keys overlap
        bounds = case.get("parameter_bounds") or {}
        if not reasons:
            for k, val in interface.items():
                if k in bounds and val is not None and val != "":
                    try:
                        fv = float(val)
                    except (TypeError, ValueError):
                        reasons.append(f"INTERFACE_INVALID:{k}")
                        continue
                    lo, hi = bounds[k]
                    if fv < lo or fv > hi:
                        reasons.append(f"INTERFACE_OUT_OF_BOUNDS:{k}={fv:g} 超出 [{lo:g}, {hi:g}] mm")

        if not material["ductile"] and "bending" in case.get("load_modes", []) and cid == "cantilever_mount_bracket":
            warnings.append("BRITTLE_MATERIAL_CAUTION: 脆性铸铁用于悬臂受拉弯工况需谨慎，建议优先采用钢/铝合金或充分提高安全系数")

        applicable = not reasons
        row = {
            "case_id": cid,
            "title": case["title"],
            "kind": case["kind"],
            "function": case["function"],
            "function_label": case["function_label"],
            "applicable": applicable,
            "reasons": reasons,
            "warnings": warnings,
            "selected": False,
        }
        matrix.append(row)
        if applicable and (case_id == cid or (not case_id and selected is None)):
            selected = case

    if selected is not None:
        for row in matrix:
            if row["case_id"] == selected["id"]:
                row["selected"] = True
                break

    return matrix, selected


def _validate_instruction_gates(instr: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any]]:
    """Run Schema v2, GB compliance, and L1 compiler precheck on a generated instruction."""
    codes: list[str] = []
    detail: dict[str, Any] = {"schema_ok": False, "compliance_ok": False, "l1_ok": False}
    try:
        validated = validate_instruction(instr, strict=True)
        detail["schema_ok"] = True
    except Exception as exc:  # noqa: BLE001
        codes.append("SCHEMA_VALIDATION_FAILED")
        detail["schema_error"] = str(exc)
        return False, codes, detail

    comp = validate_compliance(validated)
    detail["compliance_ok"] = bool(comp.ok)
    detail["compliance_summary"] = comp.format_text()
    if not comp.ok:
        codes.append("GB_COMPLIANCE_FAILED")

    try:
        plan = compiler.compile_plan(validated)
        l1_errs = [it for it in (plan.get("l1_issues") or []) if it.get("severity") == "error"]
        detail["l1_ok"] = not l1_errs
        detail["l1_errors"] = l1_errs
        if l1_errs:
            codes.append("L1_GEOMETRY_CHECK_FAILED")
    except Exception as exc:  # noqa: BLE001
        codes.append("L1_COMPILER_FAILED")
        detail["l1_error"] = str(exc)

    return (not codes), codes, detail


def _pareto_tag(candidates: list[dict[str, Any]]) -> None:
    """Tag Pareto-optimal feasible candidates: minimize mass_kg, maximize safety_factor."""
    def dominates(a: dict[str, Any], b: dict[str, Any]) -> bool:
        am = a["analysis"]["estimated_mass_kg"]
        asf = a["analysis"]["safety_factor"]
        bm = b["analysis"]["estimated_mass_kg"]
        bsf = b["analysis"]["safety_factor"]
        return am <= bm + 1e-9 and asf >= bsf - 1e-9 and (am < bm - 1e-9 or asf > bsf + 1e-9)

    for cand in candidates:
        cand["pareto_optimal"] = not any(dominates(other, cand) for other in candidates if other["id"] != cand["id"])


def _rank_feasible(candidates: list[dict[str, Any]], ranking_mode: str) -> list[dict[str, Any]]:
    """Rank feasible candidates strictly by the pre-declared frozen ranking_mode."""
    if not candidates:
        return []
    if ranking_mode == "min_mass":
        ordered = sorted(
            candidates,
            key=lambda c: (
                c["analysis"]["estimated_mass_kg"],
                -c["analysis"]["safety_factor"],
                c["id"],
            ),
        )
    elif ranking_mode == "max_safety_factor":
        ordered = sorted(
            candidates,
            key=lambda c: (
                -c["analysis"]["safety_factor"],
                c["analysis"]["estimated_mass_kg"],
                c["id"],
            ),
        )
    else:
        # Balanced: normalize mass (lower better) and safety factor (higher better) across feasible set
        masses = [c["analysis"]["estimated_mass_kg"] for c in candidates]
        sfs = [min(c["analysis"]["safety_factor"], 20.0) for c in candidates]
        m_lo, m_hi = min(masses), max(masses)
        s_lo, s_hi = min(sfs), max(sfs)

        def score(c: dict[str, Any]) -> tuple[float, float, str]:
            m_norm = (c["analysis"]["estimated_mass_kg"] - m_lo) / (m_hi - m_lo or 1.0)
            s_norm = (s_hi - min(c["analysis"]["safety_factor"], 20.0)) / (s_hi - s_lo or 1.0)
            return (round(0.55 * m_norm + 0.45 * s_norm, 6), c["analysis"]["estimated_mass_kg"], c["id"])

        ordered = sorted(candidates, key=score)

    for rank_idx, cand in enumerate(ordered, 1):
        cand["rank"] = rank_idx
        cand["recommended"] = rank_idx == 1
    return ordered


def create_design_plan(
    request: dict[str, Any],
    *,
    designs_dir: Path | None = None,
    custom_dir: Path | None = None,
    case_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute Level 2 applicability check, parameter transfer, analytical sizing & multi-candidate plan."""
    if not isinstance(request, dict):
        raise ValueError("设计请求必须为 JSON 对象。")

    case_id = str(request.get("case_id") or "").strip() or None
    function = str(request.get("function") or "").strip() or None
    if case_override is None and not case_id and not function:
        raise ValueError("请指定工程案例族（case_id）或设计功能目标（function）。")

    ranking_mode = str(request.get("ranking_mode") or "min_mass").strip()
    if ranking_mode not in VALID_RANKING_MODES:
        raise ValueError(f"排序原则必须为 {' / '.join(VALID_RANKING_MODES)}。")

    raw_interface = dict(request.get("interface") or {})
    raw_envelope = dict(request.get("envelope") or {})
    if case_override is not None:
        selected = case_override
        material = matlib.get_material(str(request.get("material_id") or selected["default_material"]))
        matrix = [{
            "case_id": selected["id"],
            "title": selected["title"],
            "kind": selected.get("kind", "part"),
            "origin": selected.get("origin", "open_domain"),
            "applicable": True,
            "score": 100,
            "reasons": [f"等级 1 开放域合成方案（{selected.get('source', 'open_domain')}）"],
            "blockers": [],
        }]
    else:
        all_cases = caselib.list_all_executable_cases(custom_dir=custom_dir)
        default_mat = "45_QT"
        if case_id and case_id in all_cases:
            default_mat = all_cases[case_id]["default_material"]
        material = matlib.get_material(str(request.get("material_id") or default_mat))
        matrix, selected = evaluate_case_applicability(
            function=function,
            case_id=case_id,
            material=material,
            interface=raw_interface,
            envelope=raw_envelope,
            custom_dir=custom_dir,
        )

    task_name = str(request.get("task_name") or (selected["title"] if selected else "工程案例设计任务")).strip()[:80]
    design_id = f"L2_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid4().hex[:6]}"

    if selected is None:
        plan_empty = {
            "schema_version": 2,
            "design_id": design_id,
            "created_at": _utc_now(),
            "task_name": task_name,
            "status": "no_applicable_case",
            "ranking_mode": ranking_mode,
            "material": material,
            "applicability_matrix": matrix,
            "source_case": None,
            "candidates": [],
            "rejected": [],
            "mechanical_status": "not_run",
            "engineering_accepted": False,
        }
        plan_empty["plan_sha256"] = _sha256_json(plan_empty)
        _atomic_write_json(_safe_design_dir(design_id, designs_dir) / "design_plan.json", plan_empty)
        return plan_empty

    # Merge defaults + explicit overrides
    merged_interface = {**selected["default_interface"], **{k: v for k, v in raw_interface.items() if v is not None and v != ""}}
    merged_loads = {**selected["default_loads"], **{k: float(v) for k, v in (request.get("loads") or {}).items() if v is not None and v != ""}}
    merged_limits = {**selected["default_limits"], **{k: float(v) for k, v in (request.get("limits") or {}).items() if v is not None and v != ""}}
    merged_envelope = {**selected["default_envelope"], **{k: float(v) for k, v in raw_envelope.items() if v is not None and v != ""}}

    raw_variants = request.get("variants") if isinstance(request.get("variants"), dict) and request.get("variants") else selected["default_variants"]
    variants: dict[str, list[float]] = {}
    total_combos = 1
    for key in sorted(raw_variants.keys()):
        if key in merged_interface and key not in selected["default_variants"]:
            continue
        vals = _parse_variant_values(raw_variants[key], key)
        variants[key] = vals
        total_combos *= len(vals)
    if not variants:
        raise ValueError("请至少提供 1 个候选设计变量。")
    if total_combos > MAX_CANDIDATES:
        raise ValueError(f"候选组合数（{total_combos}）超过上限 {MAX_CANDIDATES}，请收窄单次扫参范围。")

    load_signature = _sha256_json({"loads": merged_loads, "limits": merged_limits, "material_id": material["id"]})

    # Build provenance table
    provenance_rows: list[dict[str, Any]] = []
    for k, v in sorted(merged_interface.items()):
        origin = "interface_fixed" if k in raw_interface and raw_interface[k] not in (None, "") else "inherited_default"
        provenance_rows.append({"parameter": k, "value": v, "origin": origin})
    for k, vals in sorted(variants.items()):
        provenance_rows.append({"parameter": k, "value": vals, "origin": "design_variable_sweep"})

    bounds = selected.get("parameter_bounds") or {}
    feasible: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    var_keys = sorted(variants.keys())

    for idx, combo in enumerate(itertools.product(*(variants[k] for k in var_keys)), 1):
        cid = f"C{idx:02d}"
        overrides = dict(zip(var_keys, combo))
        params = {**merged_interface, **overrides}
        fail_codes: list[str] = []
        fail_reasons: list[str] = []

        # 1. Case parameter bounds check
        for pk, pv in params.items():
            if pk in bounds:
                lo, hi = bounds[pk]
                fv = float(pv)
                if fv < lo - 1e-9 or fv > hi + 1e-9:
                    fail_codes.append("PARAMETER_OUT_OF_CASE_BOUNDS")
                    fail_reasons.append(f"{pk}={fv:g} 超出案例适用边界 [{lo:g}, {hi:g}] mm")

        # 2. Analytical engineering sizing pre-check
        analysis: dict[str, Any] = {}
        try:
            analysis = selected["analyze"](params, material, merged_loads, merged_limits)
        except Exception as exc:  # noqa: BLE001
            fail_codes.append("ANALYTICAL_CHECK_ERROR")
            fail_reasons.append(str(exc))

        if analysis:
            for code in analysis.get("failure_codes") or []:
                fail_codes.append(code)
                if code == "SAFETY_FACTOR_BELOW_LIMIT":
                    fail_reasons.append(
                        f"解析安全系数 {analysis['safety_factor']:.2f} < 门槛 {analysis['min_required_sf']:.2f}"
                    )
                elif code == "DEFLECTION_EXCEEDS_LIMIT":
                    fail_reasons.append(
                        f"端挠度 {analysis['max_deflection_mm']:.3f} mm > 限值 {analysis['max_allowed_deflection_mm']:.3f} mm"
                    )
                elif code == "TORSIONAL_TWIST_EXCEEDS_LIMIT":
                    fail_reasons.append(
                        f"扭转角 {analysis['twist_deg_per_m']:.3f}°/m > 限值 {analysis['max_allowed_twist_deg_per_m']:.3f}°/m"
                    )
                elif code == "EDGE_MARGIN_INSUFFICIENT":
                    fail_reasons.append(
                        f"孔外缘余量 {analysis['outer_margin_mm']:.2f} mm 低于要求"
                    )
                elif code == "BOLT_GROUP_SAFETY_BELOW_LIMIT":
                    bchk = analysis.get("bolt_check") or {}
                    fail_reasons.append(
                        f"螺栓组安全系数 {bchk.get('safety_factor')} < {bchk.get('min_required_sf')}"
                    )
                elif code == "FIT_TOLERANCE_NOT_INGESTED":
                    fchk = analysis.get("fit_check") or {}
                    fail_reasons.append(str(fchk.get("message") or "配合公差带未入库"))
                else:
                    bad_mfg = [c["name"] for c in (analysis.get("manufacturing_checks") or []) if not c.get("passed")]
                    fail_reasons.append("工艺/几何约束不满足：" + ("；".join(bad_mfg) if bad_mfg else code))

            # 3. Spatial envelope & mass limit gate
            env = analysis.get("envelope_mm") or [0.0, 0.0, 0.0]
            for axis_idx, env_key in enumerate(("max_x_mm", "max_y_mm", "max_z_mm")):
                lim = merged_envelope.get(env_key)
                if lim is not None and env[axis_idx] > float(lim) + 1e-6:
                    fail_codes.append("ENVELOPE_EXCEEDED")
                    fail_reasons.append(f"包络 {env_key} 实为 {env[axis_idx]:.2f} mm > 上限 {float(lim):g} mm")
            max_mass = merged_limits.get("max_mass_kg")
            if max_mass is not None and analysis.get("estimated_mass_kg", 0.0) > float(max_mass) + 1e-9:
                fail_codes.append("MASS_LIMIT_EXCEEDED")
                fail_reasons.append(f"估算质量 {analysis['estimated_mass_kg']:.3f} kg > 上限 {float(max_mass):g} kg")

        # 4. Generate native Schema v2 instruction / assembly bundle + GB & L1 gate
        instr: dict[str, Any] | None = None
        assembly_bundle: dict[str, Any] | None = None
        cad_gate: dict[str, Any] = {}
        safe_part_name = f"L2_{selected['id'][:18]}_{cid}"
        try:
            if selected["kind"] == "assembly":
                from assembly.kinematic_schema import validate_kinematic_spec

                assembly_bundle = selected["build_assembly_bundle"](params, safe_part_name)
                part_map = assembly_bundle.get("parts") or {
                    "housing": assembly_bundle["housing_instruction"],
                    "shaft": assembly_bundle["shaft_instruction"],
                }
                all_parts_ok = True
                cad_gate_parts: dict[str, Any] = {}
                for pkey, pinstr in part_map.items():
                    ok_sub, codes_sub, det_sub = _validate_instruction_gates(pinstr)
                    cad_gate_parts[pkey] = det_sub
                    if not ok_sub:
                        all_parts_ok = False
                    for code in codes_sub:
                        fail_codes.append(code)
                        fail_reasons.append(f"装配子件 {pkey} 校验未通过：{code}")
                asm_ok = True
                asm_err = None
                try:
                    validate_kinematic_spec(assembly_bundle["assembly_template"], source_dirs=[], check_files=False)
                except Exception as aexc:  # noqa: BLE001
                    asm_ok = False
                    asm_err = str(aexc)
                    fail_codes.append("ASSEMBLY_SPEC_INVALID")
                    fail_reasons.append(f"装配方案校验未通过：{asm_err}")
                cad_gate = {
                    **cad_gate_parts,
                    "part_count": len(part_map),
                    "assembly_spec_ok": asm_ok,
                    "assembly_error": asm_err,
                    "all_ok": all_parts_ok and asm_ok,
                }
            else:
                instr = selected["build_instruction"](params, safe_part_name)
                ok_p, codes_p, det_p = _validate_instruction_gates(instr)
                cad_gate = det_p
                for code in codes_p:
                    fail_codes.append(code)
                    fail_reasons.append(f"特征树国标/L1预检未通过：{code}")
        except Exception as exc:  # noqa: BLE001
            fail_codes.append("CAD_GENERATION_FAILED")
            fail_reasons.append(str(exc))

        unique_codes = list(dict.fromkeys(fail_codes))
        entry: dict[str, Any] = {
            "id": cid,
            "kind": selected["kind"],
            "overrides": overrides,
            "parameters": params,
            "analysis": analysis,
            "cad_gate": cad_gate,
            "instruction": instr,
            "assembly_bundle": assembly_bundle,
            "geometry_status": "planned" if not unique_codes else "rejected",
            "analytical_precheck_status": "passed" if not unique_codes else "failed",
            "mechanical_status": "not_run",
            "engineering_accepted": False,
            "pareto_optimal": False,
            "rank": None,
            "recommended": False,
            "native_build": None,
            "external_fea_audit": None,
        }
        if unique_codes:
            entry["failure_codes"] = unique_codes
            entry["failure_reasons"] = list(dict.fromkeys(fail_reasons))
            rejected.append(entry)
        else:
            feasible.append(entry)

    _pareto_tag(feasible)
    ranked_feasible = _rank_feasible(feasible, ranking_mode)

    plan: dict[str, Any] = {
        "schema_version": 2,
        "design_id": design_id,
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "task_name": task_name,
        "status": "candidates_ready" if ranked_feasible else "no_feasible_candidate",
        "ranking_mode": ranking_mode,
        "ranking_label": {
            "min_mass": "最轻量化优先（最小质量，其次最大安全系数）",
            "max_safety_factor": "最大安全裕度优先（最大解析安全系数，其次最小质量）",
            "balanced": "质量与安全裕度均衡优先（55% 轻量化 + 45% 安全裕度）",
        }[ranking_mode],
        "source_case": {
            "id": selected["id"],
            "title": selected["title"],
            "kind": selected["kind"],
            "source": selected["source"],
            "function": selected["function"],
            "function_label": selected["function_label"],
            "limitations": list(selected.get("limitations") or []),
        },
        "material": material,
        "loads": merged_loads,
        "limits": merged_limits,
        "envelope": merged_envelope,
        "interface": merged_interface,
        "variants": variants,
        "load_signature": load_signature,
        "applicability_matrix": matrix,
        "parameter_provenance": provenance_rows,
        "summary": {
            "total_evaluated": len(ranked_feasible) + len(rejected),
            "feasible_count": len(ranked_feasible),
            "rejected_count": len(rejected),
            "pareto_count": sum(1 for c in ranked_feasible if c["pareto_optimal"]),
            "recommended_candidate_id": ranked_feasible[0]["id"] if ranked_feasible else None,
            "native_built_count": 0,
            "native_passed_count": 0,
        },
        "candidates": ranked_feasible,
        "rejected": rejected,
        "mechanical_status": "not_run",
        "engineering_accepted": False,
        "scope_notice": (
            "本设计方案已完成案例适用性审查、国标/L1几何预检与闭式解析初算；"
            "解析初算不等于有限元仿真验收，mechanical_status 保持 not_run，直至绑定同版本外部 FEA 证据并通过核验。"
        ),
    }
    plan["plan_sha256"] = _sha256_json({
        "design_id": design_id,
        "source_case": plan["source_case"]["id"],
        "material_id": material["id"],
        "loads": merged_loads,
        "limits": merged_limits,
        "envelope": merged_envelope,
        "interface": merged_interface,
        "variants": variants,
        "ranking_mode": ranking_mode,
    })

    design_dir = _safe_design_dir(design_id, designs_dir)
    _atomic_write_json(design_dir / "design_plan.json", plan)
    (design_dir / "design_report.md").write_text(render_design_report_markdown(plan), encoding="utf-8")
    return plan


def load_design_plan(design_id: str, *, designs_dir: Path | None = None) -> dict[str, Any]:
    path = _safe_design_dir(design_id, designs_dir) / "design_plan.json"
    if not path.is_file():
        raise FileNotFoundError(f"未找到设计方案：{design_id}")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_design_plan(plan: dict[str, Any], *, designs_dir: Path | None = None) -> dict[str, Any]:
    design_id = str(plan["design_id"])
    plan["updated_at"] = _utc_now()
    cands = plan.get("candidates") or []
    plan["summary"]["native_built_count"] = sum(1 for c in cands if isinstance(c.get("native_build"), dict))
    plan["summary"]["native_passed_count"] = sum(1 for c in cands if c.get("geometry_status") == "passed")
    design_dir = _safe_design_dir(design_id, designs_dir)
    _atomic_write_json(design_dir / "design_plan.json", plan)
    (design_dir / "design_report.md").write_text(render_design_report_markdown(plan), encoding="utf-8")
    return plan


def list_design_plans(*, designs_dir: Path | None = None, limit: int = 30) -> list[dict[str, Any]]:
    root = _designs_root(designs_dir)
    if not root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for child in root.iterdir():
        fp = child / "design_plan.json"
        if not child.is_dir() or not fp.is_file():
            continue
        try:
            d = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        rows.append({
            "design_id": d.get("design_id") or child.name,
            "task_name": d.get("task_name") or child.name,
            "created_at": d.get("created_at") or "",
            "updated_at": d.get("updated_at") or "",
            "status": d.get("status") or "unknown",
            "case_id": (d.get("source_case") or {}).get("id"),
            "case_title": (d.get("source_case") or {}).get("title"),
            "kind": (d.get("source_case") or {}).get("kind"),
            "material_id": (d.get("material") or {}).get("id"),
            "summary": d.get("summary") or {},
            "mechanical_status": d.get("mechanical_status") or "not_run",
            "engineering_accepted": bool(d.get("engineering_accepted")),
        })
    rows.sort(key=lambda r: r.get("updated_at") or r.get("created_at") or "", reverse=True)
    return rows[:limit]


def _find_candidate(plan: dict[str, Any], candidate_id: str) -> dict[str, Any]:
    cid = str(candidate_id or "").strip()
    for c in plan.get("candidates") or []:
        if c.get("id") == cid:
            return c
    raise FileNotFoundError(f"未在可行候选列表中找到 {cid}（被拒绝的对照候选不可进入通过建模交付）。")


def audit_candidate_external_fea(
    design_id: str,
    candidate_id: str,
    fea_evidence: dict[str, Any],
    *,
    designs_dir: Path | None = None,
) -> dict[str, Any]:
    """Bind & audit an externally produced FEA receipt against the exact native build & loads.

    Any mismatch in native_sha256, material_id, or load_signature immediately marks the audit
    as 'stale' and blocks engineering_accepted. Never runs any FEA solver.
    """
    if not isinstance(fea_evidence, dict):
        raise ValueError("外部 FEA 证据必须为 JSON 对象。")

    plan = load_design_plan(design_id, designs_dir=designs_dir)
    cand = _find_candidate(plan, candidate_id)
    nb = cand.get("native_build")
    issues: list[str] = []
    stale_flags: list[str] = []

    if not isinstance(nb, dict) or cand.get("geometry_status") != "passed":
        issues.append("NATIVE_GEOMETRY_NOT_VERIFIED")
    built_sha = str((nb or {}).get("native_sha256") or "")
    built_path_raw = str((nb or {}).get("native_path") or "")
    if built_path_raw:
        bp = Path(built_path_raw)
        if not bp.is_file() or _sha256_file(bp) != built_sha:
            issues.append("NATIVE_FILE_CHANGED_ON_DISK")
            stale_flags.append("NATIVE_FILE_CHANGED_ON_DISK")

    ev_sha = str(fea_evidence.get("native_sha256") or "").strip().lower()
    if not built_sha or ev_sha != built_sha.lower():
        issues.append("MODEL_VERSION_MISMATCH_STALE")
        stale_flags.append("MODEL_VERSION_MISMATCH_STALE")

    ev_mat = str(fea_evidence.get("material_id") or "").strip()
    if ev_mat != plan["material"]["id"]:
        issues.append("MATERIAL_MISMATCH_STALE")
        stale_flags.append("MATERIAL_MISMATCH_STALE")

    ev_load_sig = str(fea_evidence.get("load_signature") or "").strip()
    if ev_load_sig and ev_load_sig != plan["load_signature"]:
        issues.append("LOAD_CASE_MISMATCH_STALE")
        stale_flags.append("LOAD_CASE_MISMATCH_STALE")
    elif not ev_load_sig:
        issues.append("LOAD_SIGNATURE_MISSING")

    scope = str(fea_evidence.get("scope") or "benchmark").strip()
    if scope != "engineering":
        issues.append("BENCHMARK_SCOPE_NOT_ENGINEERING")

    solver_err = fea_evidence.get("solver_error")
    if type(solver_err) is not int or solver_err != 0:
        issues.append("EXTERNAL_SOLVER_FAILED")

    if fea_evidence.get("mesh_converged") is not True:
        issues.append("MESH_CONVERGENCE_NOT_VERIFIED")

    min_sf = float((plan.get("limits") or {}).get("min_safety_factor") or 1.5)
    fea_sf = fea_evidence.get("safety_factor")
    sf_failed = False
    if not isinstance(fea_sf, (int, float)) or isinstance(fea_sf, bool) or not math.isfinite(fea_sf):
        issues.append("FEA_SAFETY_FACTOR_MISSING")
    elif float(fea_sf) < min_sf:
        issues.append("FEA_SAFETY_FACTOR_BELOW_LIMIT")
        sf_failed = True
    if fea_evidence.get("deflection_passed") is False:
        issues.append("FEA_DEFLECTION_EXCEEDS_LIMIT")
        sf_failed = True
    if fea_evidence.get("modal_passed") is False:
        issues.append("FEA_MODAL_FREQ_BELOW_LIMIT")
        sf_failed = True

    if stale_flags:
        mech_status = "stale"
    elif sf_failed or "EXTERNAL_SOLVER_FAILED" in issues:
        mech_status = "failed"
    elif issues:
        mech_status = "unverified"
    else:
        mech_status = "passed"

    eng_accepted = mech_status == "passed" and scope == "engineering"
    audit_record = {
        "audited_at": _utc_now(),
        "evidence_id": str(fea_evidence.get("id") or f"fea_{uuid4().hex[:6]}"),
        "backend": str(fea_evidence.get("backend") or "external_fea"),
        "element_type": fea_evidence.get("element_type"),
        "sw_solver_calls": int(fea_evidence.get("sw_solver_calls") or 0),
        "scope": scope,
        "joint_model": fea_evidence.get("joint_model"),
        "bc_summary": fea_evidence.get("bc_summary"),
        "expected_native_sha256": built_sha,
        "evidence_native_sha256": ev_sha,
        "expected_material_id": plan["material"]["id"],
        "evidence_material_id": ev_mat,
        "expected_load_signature": plan["load_signature"],
        "evidence_load_signature": ev_load_sig,
        "fea_max_stress_mpa": fea_evidence.get("max_stress_mpa"),
        "fea_raw_peak_stress_mpa": fea_evidence.get("raw_peak_stress_mpa"),
        "fea_max_displacement_mm": fea_evidence.get("max_displacement_mm"),
        "fea_safety_factor": fea_sf,
        "min_required_sf": min_sf,
        "modal_analysis": fea_evidence.get("modal_analysis"),
        "first_natural_freq_hz": fea_evidence.get("first_natural_freq_hz"),
        "modal_passed": fea_evidence.get("modal_passed", True),
        "disp_change_pct": fea_evidence.get("disp_change_pct"),
        "stress_change_pct": fea_evidence.get("stress_change_pct"),
        "mesh_converged": bool(fea_evidence.get("mesh_converged")),
        "equilibrium_rel_err": fea_evidence.get("equilibrium_rel_err"),
        "mesh_levels": fea_evidence.get("mesh_levels") or [],
        "stress_views_path": str(fea_evidence.get("stress_views_path") or ""),
        "receipt_path": str(fea_evidence.get("receipt_path") or ""),
        "geometry_source_kind": fea_evidence.get("geometry_source_kind"),
        "disk_total_kb": fea_evidence.get("disk_total_kb"),
        "diagnostics": list(fea_evidence.get("diagnostics") or []),
        "elapsed_s": fea_evidence.get("elapsed_s"),
        "issues": issues,
        "mechanical_status": mech_status,
        "engineering_accepted": eng_accepted,
        "solver_called_here": False,
    }

    cand["external_fea_audit"] = audit_record
    cand["mechanical_status"] = mech_status
    cand["engineering_accepted"] = eng_accepted

    # Update top-level plan status if any candidate achieved full engineering acceptance
    if any(c.get("engineering_accepted") for c in plan.get("candidates") or []):
        plan["mechanical_status"] = "passed"
        plan["engineering_accepted"] = True
    elif any(c.get("mechanical_status") == "stale" for c in plan.get("candidates") or []):
        plan["mechanical_status"] = "stale"
        plan["engineering_accepted"] = False
    elif any(c.get("mechanical_status") == "failed" for c in plan.get("candidates") or []):
        plan["mechanical_status"] = "failed"
        plan["engineering_accepted"] = False

    save_design_plan(plan, designs_dir=designs_dir)
    return audit_record


def _pick_candidate_fea_geometry(cand: dict[str, Any], *, part_key: str | None = None) -> tuple[Path, str]:
    """Resolve the best available exact geometry file (.step preferred, .stl fallback) for independent 3D FEA."""
    nb = cand.get("native_build") or {}
    if not isinstance(nb, dict) or cand.get("geometry_status") != "passed":
        raise ValueError("候选尚未完成 SolidWorks 真机几何验收，不得启动独立 3D 有限元校核。")

    if nb.get("kind") != "assembly":
        for key in ("step_path", "stl_path"):
            raw = str(nb.get(key) or "").strip()
            if raw and Path(raw).is_file():
                return Path(raw).resolve(), ""
        nat = str(nb.get("native_path") or "").strip()
        if nat:
            for ext in (".step", ".stp", ".stl"):
                cand_p = Path(nat).with_suffix(ext)
                if cand_p.is_file():
                    return cand_p.resolve(), ""
        raise FileNotFoundError("未找到该单件的 .STEP 或 .STL 几何文件用于独立 3D 有限元网格划分。")

    part_builds = nb.get("part_builds") or {}
    if not part_builds:
        raise FileNotFoundError("多件总成缺少子件构建记录，无法定位主承力件几何。")

    preferred_order = (
        ([part_key] if part_key else [])
        + ["housing", "pedestal", "clevis_base", "motor_mount", "slider_carriage", "guide_rail", "shaft"]
        + list(part_builds.keys())
    )
    seen: set[str] = set()
    for pk in preferred_order:
        if not pk or pk in seen or pk not in part_builds:
            continue
        seen.add(pk)
        pinfo = part_builds[pk] or {}
        for k in ("step_path", "stl_path"):
            raw = str(pinfo.get(k) or "").strip()
            if raw and Path(raw).is_file():
                return Path(raw).resolve(), pk
        raw_nat = str(pinfo.get("path") or "").strip()
        if raw_nat:
            for ext in (".step", ".stp", ".stl"):
                cp = Path(raw_nat).with_suffix(ext)
                if cp.is_file():
                    return cp.resolve(), pk
    raise FileNotFoundError("多件总成未找到可用于独立 3D 有限元的子件 .STEP/.STL 几何文件。")


def run_candidate_independent_fea(
    design_id: str,
    candidate_id: str,
    *,
    part_key: str | None = None,
    designs_dir: Path | None = None,
    fea_runner=None,
) -> dict[str, Any]:
    """Execute independent lightweight 3D C3D10 FEA (Gmsh + SciPy) & bind receipt into audit gate."""
    from core import workbench_fea_engine

    plan = load_design_plan(design_id, designs_dir=designs_dir)
    cand = _find_candidate(plan, candidate_id)
    nb = cand.get("native_build") or {}
    geom_path, resolved_part_key = _pick_candidate_fea_geometry(cand, part_key=part_key)

    design_dir = _safe_design_dir(design_id, designs_dir)
    fea_dir = design_dir / "candidates" / candidate_id / "fea"
    fea_dir.mkdir(parents=True, exist_ok=True)

    sc = plan.get("source_case") or {}
    case_id = str(sc.get("id") or "")
    func_str = str(sc.get("function") or "")
    archetype_id = func_str[len("open_domain_"):] if func_str.startswith("open_domain_") else ""

    merged_params = {**(plan.get("interface") or {}), **(cand.get("overrides") or {})}
    runner = fea_runner or workbench_fea_engine.run_independent_3d_fea
    receipt = runner(
        geom_path,
        material=plan["material"],
        case_id=case_id,
        archetype_id=archetype_id,
        part_key=resolved_part_key,
        params=merged_params,
        loads=plan.get("loads") or {},
        limits=plan.get("limits") or {},
        native_sha256=str(nb.get("native_sha256") or ""),
        load_signature=str(plan.get("load_signature") or ""),
        out_dir=fea_dir,
        scope="engineering",
        title=f"{sc.get('title') or case_id} ({candidate_id})" + (f" · {resolved_part_key}" if resolved_part_key else ""),
    )
    audit = audit_candidate_external_fea(design_id, candidate_id, receipt, designs_dir=designs_dir)
    updated_plan = load_design_plan(design_id, designs_dir=designs_dir)
    return {"audit": audit, "receipt": receipt, "plan": updated_plan}


def _compute_redesign_scaling(plan: dict[str, Any], cand: dict[str, Any], audit: dict[str, Any]) -> dict[str, Any]:
    """Derive physics-guided thickness/stiffness scaling & 3D/1D multi-fidelity calibration factors."""
    limits = plan.get("limits") or {}
    ana = cand.get("analysis") or {}
    issues = list(audit.get("issues") or [])

    min_sf = float(limits.get("min_safety_factor") or 1.5)
    max_defl = limits.get("max_deflection_mm")
    fea_sf = audit.get("fea_safety_factor")
    fea_disp = audit.get("fea_max_displacement_mm")
    fea_vm = audit.get("fea_max_stress_mpa")
    modal = audit.get("modal_analysis") or {}
    f1_hz = audit.get("first_natural_freq_hz")
    min_req_f = modal.get("min_required_freq_hz")

    sf_ratio = 1.0
    if "FEA_SAFETY_FACTOR_BELOW_LIMIT" in issues and isinstance(fea_sf, (int, float)) and fea_sf > 1e-6:
        sf_ratio = max(1.0, min_sf / float(fea_sf))

    defl_ratio = 1.0
    if "FEA_DEFLECTION_EXCEEDS_LIMIT" in issues and isinstance(fea_disp, (int, float)) and max_defl and float(max_defl) > 1e-6:
        defl_ratio = max(1.0, float(fea_disp) / float(max_defl))

    freq_ratio = 1.0
    if "FEA_MODAL_FREQ_BELOW_LIMIT" in issues and isinstance(f1_hz, (int, float)) and f1_hz > 1e-6 and min_req_f:
        freq_ratio = max(1.0, float(min_req_f) / float(f1_hz))

    # Bending deflection ~ t^-3, bending stress ~ t^-2, natural frequency ~ t^1
    gamma_t = max(1.12, defl_ratio ** (1.0 / 3.0) * 1.06, sf_ratio ** 0.5 * 1.05, freq_ratio * 1.05)
    gamma_t = min(gamma_t, 2.5)

    ana_disp = ana.get("max_deflection_mm")
    ana_vm = ana.get("max_stress_mpa")
    k_disp = (
        float(fea_disp) / float(ana_disp)
        if isinstance(fea_disp, (int, float)) and isinstance(ana_disp, (int, float)) and float(ana_disp) > 1e-6
        else None
    )
    k_stress = (
        float(fea_vm) / float(ana_vm)
        if isinstance(fea_vm, (int, float)) and isinstance(ana_vm, (int, float)) and float(ana_vm) > 1e-6
        else None
    )

    reasons: list[str] = []
    if defl_ratio > 1.0:
        reasons.append(f"3D 位移超标 {defl_ratio:.2f}x（实算 {fea_disp} > 限值 {max_defl} mm）")
    if sf_ratio > 1.0:
        reasons.append(f"3D 强度不足 {sf_ratio:.2f}x（实算 SF={fea_sf} < 限值 {min_sf}）")
    if freq_ratio > 1.0:
        reasons.append(f"一阶模态偏低 {freq_ratio:.2f}x（f1={f1_hz} < 下限 {min_req_f} Hz）")
    if not reasons and "MESH_CONVERGENCE_NOT_VERIFIED" in issues:
        reasons.append(f"尖角应力网格未收敛（Δσ={audit.get('stress_change_pct')}% > 2.0%），切换更稳健刚度规格")
    if not reasons:
        reasons.append("3D FEA 未通过验收门禁，尝试升规候选")

    return {
        "sf_ratio": round(sf_ratio, 3),
        "defl_ratio": round(defl_ratio, 3),
        "freq_ratio": round(freq_ratio, 3),
        "gamma_t": round(gamma_t, 3),
        "k_disp": round(k_disp, 3) if k_disp is not None else None,
        "k_stress": round(k_stress, 3) if k_stress is not None else None,
        "reason": "；".join(reasons),
    }


def _select_next_fea_candidate(
    plan: dict[str, Any],
    failed_cand: dict[str, Any],
    scaling: dict[str, Any],
    tested_ids: set[str],
) -> dict[str, Any] | None:
    """Pick the lightest untested stiffer candidate predicted to satisfy 3D FEA via multi-fidelity calibration."""
    limits = plan.get("limits") or {}
    min_sf = float(limits.get("min_safety_factor") or 1.5)
    max_defl = float(limits["max_deflection_mm"]) if limits.get("max_deflection_mm") else None
    cur_ana = failed_cand.get("analysis") or {}
    cur_mass = float(cur_ana.get("estimated_mass_kg") or 0.0)
    cur_disp = cur_ana.get("max_deflection_mm")
    cur_sf = float(cur_ana.get("safety_factor") or 0.0)
    cur_ov = failed_cand.get("overrides") or {}
    k_disp = scaling.get("k_disp")
    k_stress = scaling.get("k_stress")
    yield_mpa = float((plan.get("material") or {}).get("yield_mpa") or 235.0)

    stiffer_pool: list[tuple[bool, float, float, dict[str, Any]]] = []
    for c in plan.get("candidates") or []:
        cid = c.get("id")
        if not cid or cid in tested_ids:
            continue
        a = c.get("analysis") or {}
        m = float(a.get("estimated_mass_kg") or 0.0)
        sf_a = float(a.get("safety_factor") or 0.0)
        d_a = a.get("max_deflection_mm")
        ov = c.get("overrides") or {}

        # Require strictly stiffer/stronger than failed candidate (avoid regressing to weaker geometries)
        strictly_better_disp = (
            isinstance(d_a, (int, float)) and isinstance(cur_disp, (int, float)) and float(d_a) < float(cur_disp) * 0.98
        )
        strictly_better_sf = sf_a > cur_sf * 1.03
        strictly_larger_section = any(
            isinstance(ov.get(k), (int, float)) and isinstance(cur_ov.get(k), (int, float)) and float(ov[k]) > float(cur_ov[k])
            for k in cur_ov
        )
        if not (strictly_better_disp or strictly_better_sf or (strictly_larger_section and m >= cur_mass * 0.98)):
            continue

        # Multi-fidelity 3D FEA prediction using measured calibration factors from failed candidate
        pred_ok = True
        if max_defl is not None and isinstance(d_a, (int, float)):
            pred_u = float(d_a) * (float(k_disp) if k_disp is not None else scaling["defl_ratio"])
            if pred_u > max_defl * 0.92:
                pred_ok = False
        if isinstance(a.get("max_stress_mpa"), (int, float)) and float(a["max_stress_mpa"]) > 1e-6:
            pred_vm = float(a["max_stress_mpa"]) * (float(k_stress) if k_stress is not None else scaling["sf_ratio"])
            pred_sf = yield_mpa / max(pred_vm, 1e-6)
            if pred_sf < min_sf * 1.05:
                pred_ok = False

        # Prefer predicted-passing candidates (sorted lightest first); otherwise stiffest (highest SF / lowest disp)
        stiffer_pool.append((pred_ok, m, -sf_a, c))

    passing = [row for row in stiffer_pool if row[0]]
    if passing:
        passing.sort(key=lambda r: (r[1], r[2]))
        return passing[0][3]
    if stiffer_pool:
        # None predicted to pass with margin -> pick the strongest / stiffest available candidate
        stiffer_pool.sort(key=lambda r: (r[2], -r[1]))
        return stiffer_pool[0][3]
    return None


def _append_physics_escalated_candidates(
    plan: dict[str, Any],
    failed_cand: dict[str, Any],
    scaling: dict[str, Any],
    *,
    round_tag: int,
    designs_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Synthesize bounded physics-scaled stiffer candidates inside the SAME design plan (never relaxing limits)."""
    sc = plan.get("source_case") or {}
    case_id = str(sc.get("id") or "")
    all_cases = caselib.list_all_executable_cases()
    case_def = all_cases.get(case_id)
    if not case_def:
        return []

    gamma_t = float(scaling.get("gamma_t") or 1.2)
    cur_ov = failed_cand.get("overrides") or {}
    vfields = {f["key"]: f for f in (case_def.get("variant_fields") or [])}
    existing_sigs = {
        tuple(sorted((k, round(float(v), 4)) for k, v in (c.get("overrides") or {}).items()))
        for c in (plan.get("candidates") or []) + (plan.get("rejected") or [])
    }

    esc_variants: dict[str, list[float]] = {}
    for k, raw_v in cur_ov.items():
        if not isinstance(raw_v, (int, float)) or isinstance(raw_v, bool):
            continue
        v = float(raw_v)
        fdef = vfields.get(k) or {}
        vmax = float(fdef["max"]) if fdef.get("max") is not None else v * 3.0
        vals = [v]
        for mult in (gamma_t, max(gamma_t * 1.18, 1.28), max(gamma_t * 1.38, 1.50)):
            cand_v = round(math.ceil(v * mult) if v >= 4.0 else (v * mult), 1)
            if cand_v <= v:
                cand_v = round(v + (2.0 if v >= 4.0 else 1.0), 1)
            if cand_v <= vmax and cand_v not in vals:
                vals.append(cand_v)
        # Also ensure a direct +2/+4 mm step for rib_t==0 cases!
        if v == 0.0:
            for step in (6.0, 8.0, 10.0, 12.0):
                if step <= vmax and step not in vals:
                    vals.append(step)
        esc_variants[k] = vals

    if not esc_variants:
        return []

    mat = plan["material"]
    iface = plan.get("interface") or {}
    loads = plan.get("loads") or {}
    limits = plan.get("limits") or {}
    envelope = plan.get("envelope") or {}
    var_keys = list(esc_variants.keys())
    added: list[dict[str, Any]] = []
    idx_counter = 0

    for combo in itertools.product(*(esc_variants[k] for k in var_keys)):
        ov = {k: float(v) for k, v in zip(var_keys, combo)}
        sig = tuple(sorted((k, round(v, 4)) for k, v in ov.items()))
        if sig in existing_sigs:
            continue
        existing_sigs.add(sig)

        params = {**iface, **ov}
        try:
            analysis = case_def["analyze"](params, mat, loads, limits)
        except Exception:  # noqa: BLE001
            continue
        fail_codes = list(analysis.get("failure_codes") or [])
        env_mm = analysis.get("envelope_mm") or [0.0, 0.0, 0.0]
        for axis_idx, env_key in enumerate(("max_x_mm", "max_y_mm", "max_z_mm")):
            lim_v = envelope.get(env_key)
            if lim_v is not None and env_mm[axis_idx] > float(lim_v) + 1e-6:
                fail_codes.append("ENVELOPE_EXCEEDED")
        max_mass = limits.get("max_mass_kg")
        if max_mass is not None and analysis.get("estimated_mass_kg", 0.0) > float(max_mass) + 1e-9:
            fail_codes.append("MASS_LIMIT_EXCEEDED")
        if fail_codes:
            continue

        idx_counter += 1
        cid = f"C_FEA{round_tag}_{idx_counter:02d}"
        safe_name = f"L2_{case_id[:18]}_{cid}"
        instr = None
        assembly_bundle = None
        cad_gate: dict[str, Any] = {}
        try:
            if case_def["kind"] == "assembly":
                from assembly.kinematic_schema import validate_kinematic_spec

                assembly_bundle = case_def["build_assembly_bundle"](params, safe_name)
                part_map = assembly_bundle.get("parts") or {
                    "housing": assembly_bundle["housing_instruction"],
                    "shaft": assembly_bundle["shaft_instruction"],
                }
                all_ok = True
                for pkey, pinstr in part_map.items():
                    ok_s, codes_s, det_s = _validate_instruction_gates(pinstr)
                    cad_gate[pkey] = det_s
                    if not ok_s:
                        all_ok = False
                validate_kinematic_spec(assembly_bundle["assembly_template"], source_dirs=[], check_files=False)
                if not all_ok:
                    continue
                cad_gate["all_ok"] = True
            else:
                instr = case_def["build_instruction"](params, safe_name)
                ok_p, codes_p, det_p = _validate_instruction_gates(instr)
                cad_gate = det_p
                if not ok_p:
                    continue
        except Exception:  # noqa: BLE001
            continue

        entry = {
            "id": cid,
            "kind": case_def["kind"],
            "overrides": ov,
            "parameters": params,
            "analysis": analysis,
            "cad_gate": cad_gate,
            "instruction": instr,
            "assembly_bundle": assembly_bundle,
            "geometry_status": "planned",
            "analytical_precheck_status": "passed",
            "mechanical_status": "not_run",
            "engineering_accepted": False,
            "pareto_optimal": False,
            "rank": len(plan.get("candidates") or []) + len(added) + 1,
            "recommended": False,
            "native_build": None,
            "external_fea_audit": None,
            "origin": f"fea_redesign_round_{round_tag}",
        }
        added.append(entry)
        if len(added) >= 12:
            break

    if added:
        plan.setdefault("candidates", []).extend(added)
        plan["summary"]["feasible_count"] = len(plan["candidates"])
        plan["summary"]["total_evaluated"] = len(plan["candidates"]) + len(plan.get("rejected") or [])
        save_design_plan(plan, designs_dir=designs_dir)
    return added


def run_case_fea_redesign_loop(
    design_id: str,
    *,
    start_candidate_id: str | None = None,
    max_iterations: int = 3,
    draw_part: bool = False,
    draw_assembly: bool = False,
    part_key: str | None = None,
    designs_dir: Path | None = None,
    part_builder=None,
    assembly_runner=None,
    fea_runner=None,
) -> dict[str, Any]:
    """Autonomous 3D FEA-driven closed-loop redesign: Build -> C3D10 Static+Modal FEA -> Physics Escalate -> Re-verify.

    Never relaxes user loads, safety factor, deflection, frequency, mass, or envelope limits.
    Honesty guarantee: stops with `infeasible_after_fea` if no envelope-compliant stiffer geometry passes 3D FEA.
    """
    plan = load_design_plan(design_id, designs_dir=designs_dir)
    cands = plan.get("candidates") or []
    if not cands:
        raise ValueError("当前方案没有可行候选，无法启动 3D FEA 闭环自动优化。")

    budget = max(1, min(int(max_iterations or 3), 5))
    cur_cid = start_candidate_id or (plan.get("summary") or {}).get("recommended_candidate_id") or cands[0]["id"]
    tested_ids: set[str] = set()
    iterations: list[dict[str, Any]] = []
    final_status = "max_iterations_reached"
    accepted_cid: str | None = None
    last_receipt: dict[str, Any] | None = None
    last_audit: dict[str, Any] | None = None
    advice = ""

    for it_num in range(1, budget + 1):
        plan = load_design_plan(design_id, designs_dir=designs_dir)
        cand = _find_candidate(plan, cur_cid)
        tested_ids.add(cur_cid)

        # Step 1: Build natively in SolidWorks if not already built cleanly
        built_now = False
        nb = cand.get("native_build")
        if not isinstance(nb, dict) or cand.get("geometry_status") != "passed":
            nb = build_design_candidate(
                design_id,
                cur_cid,
                draw_part=bool(draw_part),
                draw_assembly=bool(draw_assembly),
                designs_dir=designs_dir,
                part_builder=part_builder,
                assembly_runner=assembly_runner,
            )
            built_now = True

        # Step 2: Run independent 3D C3D10 static + modal FEA
        fea_res = run_candidate_independent_fea(
            design_id,
            cur_cid,
            part_key=part_key,
            designs_dir=designs_dir,
            fea_runner=fea_runner,
        )
        audit = fea_res["audit"]
        receipt = fea_res["receipt"]
        plan = fea_res["plan"]
        cand = _find_candidate(plan, cur_cid)
        last_receipt = receipt
        last_audit = audit

        it_row: dict[str, Any] = {
            "iteration": it_num,
            "candidate_id": cur_cid,
            "overrides": cand.get("overrides") or {},
            "built_in_this_step": built_now,
            "measured_mass_kg": (cand.get("native_build") or {}).get("measured_mass_kg"),
            "fea_max_stress_mpa": audit.get("fea_max_stress_mpa"),
            "fea_max_displacement_mm": audit.get("fea_max_displacement_mm"),
            "fea_safety_factor": audit.get("fea_safety_factor"),
            "first_natural_freq_hz": audit.get("first_natural_freq_hz"),
            "mesh_converged": audit.get("mesh_converged"),
            "disp_change_pct": audit.get("disp_change_pct"),
            "stress_change_pct": audit.get("stress_change_pct"),
            "mechanical_status": audit.get("mechanical_status"),
            "engineering_accepted": bool(audit.get("engineering_accepted")),
            "issues": list(audit.get("issues") or []),
            "disk_total_kb": receipt.get("disk_total_kb"),
            "sw_solver_calls": int(audit.get("sw_solver_calls") or 0),
        }

        if audit.get("engineering_accepted"):
            it_row["action"] = "3D 静力+模态有限元收敛并全部达标，正式工程放行！"
            iterations.append(it_row)
            accepted_cid = cur_cid
            final_status = "passed"
            # Promote the FEA-verified candidate to plan recommended winner
            for c in plan.get("candidates") or []:
                c["recommended"] = c.get("id") == cur_cid
            plan.setdefault("summary", {})["recommended_candidate_id"] = cur_cid
            plan["mechanical_status"] = "passed"
            plan["engineering_accepted"] = True
            break

        # Step 3: Diagnose 3D FEA failure and select / synthesize physics-scaled stiffer candidate
        scaling = _compute_redesign_scaling(plan, cand, audit)
        it_row["calibration"] = scaling
        if it_num >= budget:
            it_row["action"] = f"达到最大自动改模轮次上限 ({budget})，停止自动迭代：{scaling['reason']}"
            iterations.append(it_row)
            final_status = "max_iterations_reached"
            advice = f"已执行 {budget} 轮 3D FEA 闭环迭代仍未达标（末轮原因：{scaling['reason']}）；建议增大最大轮次、放宽最大质量/包络上限或升级更高模量材料。"
            break

        nxt = _select_next_fea_candidate(plan, cand, scaling, tested_ids)
        if nxt is None:
            added = _append_physics_escalated_candidates(
                plan, cand, scaling, round_tag=it_num + 1, designs_dir=designs_dir
            )
            if added:
                plan = load_design_plan(design_id, designs_dir=designs_dir)
                nxt = _select_next_fea_candidate(plan, cand, scaling, tested_ids)

        if nxt is None:
            it_row["action"] = f"当前包络与质量约束内已无更强/更刚可行规格（{scaling['reason']}），诚实终止（绝不静默降标）"
            iterations.append(it_row)
            final_status = "infeasible_after_fea"
            advice = f"3D 有限元闭环确认当前包络与质量上限内无可行升规解（瓶颈：{scaling['reason']}）；建议放宽包络/质量上限、增设加强筋或改用 45# 调质钢替代铝合金。"
            break

        nxt_ov = ", ".join(f"{k}={v}" for k, v in (nxt.get("overrides") or {}).items())
        it_row["action"] = f"{scaling['reason']} → 按刚度/强度系数 γ={scaling['gamma_t']} 自动升规至 {nxt['id']}（{nxt_ov}）"
        iterations.append(it_row)
        cur_cid = nxt["id"]

    loop_record = {
        "ran_at": _utc_now(),
        "status": final_status,
        "converged_to_accepted": final_status == "passed",
        "accepted_candidate_id": accepted_cid,
        "iterations_executed": len(iterations),
        "max_iterations": budget,
        "iterations": iterations,
        "engineering_advice": advice,
        "sw_solver_calls": 0,
    }
    plan["fea_redesign_history"] = loop_record
    save_design_plan(plan, designs_dir=designs_dir)
    return {
        "redesign": loop_record,
        "audit": last_audit,
        "receipt": last_receipt,
        "plan": plan,
    }


def build_design_candidate(
    design_id: str,
    candidate_id: str,
    *,
    draw_part: bool = False,
    draw_assembly: bool = False,
    designs_dir: Path | None = None,
    part_builder=None,
    assembly_runner=None,
) -> dict[str, Any]:
    """Build a feasible Level 2 candidate natively in SolidWorks, measure real geometry & update plan.

    `part_builder` and `assembly_runner` can be injected for zero-COM unit testing; in production
    they use the live controlled SolidWorks session under native_session_guard.
    """
    plan = load_design_plan(design_id, designs_dir=designs_dir)
    cand = _find_candidate(plan, candidate_id)
    design_dir = _safe_design_dir(design_id, designs_dir)
    cand_dir = design_dir / "candidates" / candidate_id
    cand_dir.mkdir(parents=True, exist_ok=True)
    density = float(plan["material"]["density_kg_m3"])
    est_vol = float((cand.get("analysis") or {}).get("estimated_volume_mm3") or 0.0)

    def _call_part_builder(fn, instr_obj, out_d, want_draw: bool):
        import inspect
        sig = inspect.signature(fn)
        if "draw_part" in sig.parameters:
            return fn(instr_obj, out_d, draw_part=want_draw)
        return fn(instr_obj, out_d)

    if cand["kind"] == "part":
        instr = cand["instruction"]
        if part_builder is None:
            part_builder = _default_live_part_builder
        res = _call_part_builder(part_builder, instr, cand_dir, bool(draw_part))
        native_path = Path(res["sldprt"]).resolve()
        native_sha = _sha256_file(native_path) if native_path.is_file() else ""
        vol_mm3 = float(res.get("volume_mm3") or 0.0)
        measured_mass_kg = round(vol_mm3 * density * 1e-9, 4) if vol_mm3 > 0 else None
        vol_err_pct = round((vol_mm3 - est_vol) / est_vol * 100.0, 3) if est_vol > 0 and vol_mm3 > 0 else None
        dims = [round(float(x), 3) for x in (res.get("dims_mm") or [])]
        bodies = int(res.get("bodies") or 0)
        warnings = list(res.get("warnings") or [])

        env_issues: list[str] = []
        if len(dims) == 3:
            env = plan.get("envelope") or {}
            for idx, key in enumerate(("max_x_mm", "max_y_mm", "max_z_mm")):
                lim = env.get(key)
                if lim is not None and dims[idx] > float(lim) + 0.25:
                    env_issues.append(f"实测 {key}={dims[idx]:.2f} > {float(lim):g} mm")

        geom_ok = bool(res.get("ok")) and bodies == 1 and not warnings and not env_issues and bool(native_sha)
        native_record = {
            "built_at": _utc_now(),
            "kind": "part",
            "ok": geom_ok,
            "native_path": str(native_path),
            "native_sha256": native_sha,
            "stl_path": str(res.get("stl") or ""),
            "step_path": str(res.get("step") or ""),
            "views_sheet_path": str(res.get("views_sheet") or ""),
            "slddrw_path": str(res.get("slddrw") or ""),
            "pdf_path": str(res.get("pdf") or ""),
            "dims_mm": dims,
            "bodies": bodies,
            "measured_volume_mm3": round(vol_mm3, 2),
            "measured_mass_kg": measured_mass_kg,
            "volume_error_pct": vol_err_pct,
            "warnings": warnings,
            "envelope_issues": env_issues,
            "elapsed_s": res.get("elapsed_s"),
        }
    else:
        bundle = cand["assembly_bundle"]
        if part_builder is None:
            part_builder = _default_live_part_builder
        if assembly_runner is None:
            assembly_runner = _default_live_assembly_runner

        import shutil

        parts_dir = cand_dir / "parts"
        stage_dir = cand_dir / "staged_parts"
        parts_dir.mkdir(parents=True, exist_ok=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        part_map = bundle.get("parts") or {
            "housing": bundle["housing_instruction"],
            "shaft": bundle["shaft_instruction"],
        }
        part_builds: dict[str, dict[str, Any]] = {}
        all_parts_ok = True
        total_vol = 0.0
        for pkey, pinstr in part_map.items():
            pres = _call_part_builder(part_builder, pinstr, parts_dir / pkey, False)
            ppath = Path(pres["sldprt"]).resolve()
            psha = _sha256_file(ppath) if ppath.is_file() else ""
            if ppath.is_file():
                shutil.copy2(ppath, stage_dir / f"{pkey}.sldprt")
            pvol = float(pres.get("volume_mm3") or 0.0)
            total_vol += pvol
            if not pres.get("ok") or not psha:
                all_parts_ok = False
            part_builds[pkey] = {
                "path": str(ppath),
                "stl_path": str(pres.get("stl") or ""),
                "step_path": str(pres.get("step") or ""),
                "sha256": psha,
                "dims_mm": [round(float(x), 3) for x in (pres.get("dims_mm") or [])],
                "volume_mm3": round(pvol, 2),
                "ok": bool(pres.get("ok")),
            }

        asm_spec = json.loads(json.dumps(bundle["assembly_template"]))
        asm_out_dir = cand_dir / "assembly"
        asm_res = assembly_runner(asm_spec, asm_out_dir, source_dirs=[stage_dir], draw_assembly=draw_assembly)

        asm_path = Path(asm_res["sldasm"]).resolve() if asm_res.get("sldasm") else None
        asm_sha = _sha256_file(asm_path) if (asm_path and asm_path.is_file()) else str(asm_res.get("assembly_sha256") or "")
        measured_mass_kg = round(total_vol * density * 1e-9, 4) if total_vol > 0 else None
        vol_err_pct = round((total_vol - est_vol) / est_vol * 100.0, 3) if est_vol > 0 and total_vol > 0 else None

        geom_ok = (
            all_parts_ok
            and bool(asm_res.get("ok"))
            and int(asm_res.get("interference_count", 1)) == 0
            and bool(asm_sha)
        )
        native_record = {
            "built_at": _utc_now(),
            "kind": "assembly",
            "ok": geom_ok,
            "native_path": str(asm_path) if asm_path else "",
            "native_sha256": asm_sha,
            "part_count": len(part_builds),
            "part_builds": part_builds,
            "housing_path": (part_builds.get("housing") or {}).get("path", ""),
            "housing_sha256": (part_builds.get("housing") or {}).get("sha256", ""),
            "shaft_path": (part_builds.get("shaft") or {}).get("path", ""),
            "shaft_sha256": (part_builds.get("shaft") or {}).get("sha256", ""),
            "views_sheet_path": str(asm_res.get("views_sheet") or ""),
            "slddrw_path": str(asm_res.get("slddrw") or ""),
            "zip_path": str(asm_res.get("zip") or ""),
            "dims_mm": [round(float(x), 3) for x in (asm_res.get("dims_mm") or [])],
            "measured_volume_mm3": round(total_vol, 2),
            "measured_mass_kg": measured_mass_kg,
            "volume_error_pct": vol_err_pct,
            "mate_count": int(asm_res.get("mate_count") or 0),
            "interference_count": int(asm_res.get("interference_count") or 0),
            "motion_pose_count": int(asm_res.get("motion_pose_count") or 0),
            "motion_max_pos_err_mm": asm_res.get("motion_max_pos_err_mm"),
            "reopen_verified": bool(asm_res.get("reopen_verified")),
            "warnings": list(asm_res.get("warnings") or []),
            "elapsed_s": asm_res.get("elapsed_s"),
        }

    cand["native_build"] = native_record
    cand["geometry_status"] = "passed" if native_record["ok"] else "failed"

    # If external FEA was previously bound to a different native_sha256, mark it stale immediately!
    if isinstance(cand.get("external_fea_audit"), dict):
        old_sha = str(cand["external_fea_audit"].get("evidence_native_sha256") or "")
        if old_sha and old_sha != native_record["native_sha256"]:
            cand["external_fea_audit"]["mechanical_status"] = "stale"
            cand["external_fea_audit"]["engineering_accepted"] = False
            cand["external_fea_audit"].setdefault("issues", []).append("REBUILT_GEOMETRY_INVALIDATED_PREVIOUS_FEA")
            cand["mechanical_status"] = "stale"
            cand["engineering_accepted"] = False

    save_design_plan(plan, designs_dir=designs_dir)
    return native_record


def _extract_report_volume_mm3(res: dict[str, Any]) -> float:
    """Extract measured solid volume in mm^3 from core.builder.build() report."""
    for key in ("volume_mm3", "measured_volume_mm3"):
        val = res.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            return float(val)
    vol_m3 = res.get("_volume_m3") or res.get("volume_m3")
    if not vol_m3 and isinstance(res.get("execution"), dict):
        vol_m3 = (res["execution"].get("result") or {}).get("volume_m3")
    if isinstance(vol_m3, (int, float)) and not isinstance(vol_m3, bool) and vol_m3 > 0:
        return float(vol_m3) * 1e9
    return 0.0


def _default_live_part_builder(instr: dict[str, Any], out_dir: Path, *, draw_part: bool = False) -> dict[str, Any]:
    """Execute real SolidWorks 2024 native build (plus optional GB drawing) under native_session_guard."""
    import site
    import time

    site.addsitedir(str(PROJECT_ROOT / "output/p1_runtime/pywin32"))
    import pythoncom
    from core import builder as core_builder
    from core import native_session_guard
    from core import stl_views
    from core.errors import BuildError

    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_pid = str(os.environ.get("AIMR_NATIVE_PID") or "").strip()
    if not raw_pid.isdigit():
        raise RuntimeError("请先在工作台顶部绑定 SolidWorks PID（AIMR_NATIVE_PID）后再执行真机建模。")
    pid = int(raw_pid)

    slddrw_path = ""
    pdf_path = ""
    extra_warnings: list[str] = []
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    try:
        with native_session_guard.session(pid, visible=False, instruction=instr) as (session, _receipt):
            try:
                res = core_builder.build(
                    instr,
                    session=session,
                    out_dir=out_dir,
                    visible=False,
                    preview=True,
                    export_step=True,
                )
                if draw_part and res.get("ok") and res.get("saved"):
                    try:
                        from drawing.pipeline import draw_from_build_report

                        dres = draw_from_build_report(
                            res,
                            instr,
                            paper="A4",
                            out_dir=out_dir,
                            visible=False,
                            base_session=session,
                        )
                        cand_drw = dres.get("saved") or dres.get("drawing") or dres.get("slddrw") or ""
                        cand_pdf = dres.get("pdf") or ""
                        if cand_drw and Path(cand_drw).is_file():
                            slddrw_path = str(Path(cand_drw).resolve())
                        if cand_pdf and Path(cand_pdf).is_file():
                            pdf_path = str(Path(cand_pdf).resolve())
                    except Exception as dexc:  # noqa: BLE001
                        extra_warnings.append(f"单件 GB 工程图跳过：{dexc}")
            except BuildError:
                try:
                    session.close_current()
                except Exception:
                    pass
                if session.app.GetDocuments() or session.app.ActiveDoc is not None:
                    raise
                raise
    finally:
        pythoncom.CoUninitialize()

    stl_path = res.get("stl")
    views_path = ""
    if stl_path and Path(stl_path).is_file():
        v_out = out_dir / "views_sheet.png"
        try:
            stl_views.render_four_view_sheet(Path(stl_path), v_out, title=str(instr.get("name") or "Level 2 Part"))
            views_path = str(v_out)
        except Exception:  # noqa: BLE001
            views_path = ""

    return {
        "ok": bool(res.get("ok")),
        "sldprt": str(res.get("saved") or res.get("sldprt") or ""),
        "stl": str(stl_path or ""),
        "step": str(res.get("step") or ""),
        "views_sheet": views_path,
        "slddrw": slddrw_path,
        "pdf": pdf_path,
        "dims_mm": res.get("dims_mm") or [],
        "bodies": int(res.get("bodies") or 0),
        "volume_mm3": _extract_report_volume_mm3(res),
        "warnings": list(res.get("warnings") or []) + extra_warnings,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def build_candidates_batch(
    design_id: str,
    *,
    candidate_ids: list[str] | None = None,
    top_k: int = 2,
    draw_part: bool = False,
    draw_assembly: bool = True,
    designs_dir: Path | None = None,
    part_builder=None,
    assembly_runner=None,
) -> dict[str, Any]:
    """Sequentially build Top-K (or selected) feasible candidates with per-candidate isolation."""
    plan = load_design_plan(design_id, designs_dir=designs_dir)
    feasible = plan.get("candidates") or []
    if not feasible:
        raise ValueError("当前方案没有可行候选可供批量建模。")

    if candidate_ids:
        target_ids = [str(cid).strip() for cid in candidate_ids if str(cid).strip()]
    else:
        k = max(1, min(int(top_k or 2), 6))
        target_ids = [c["id"] for c in feasible[:k]]

    built: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for cid in target_ids:
        try:
            nb = build_design_candidate(
                design_id,
                cid,
                draw_part=draw_part,
                draw_assembly=draw_assembly,
                designs_dir=designs_dir,
                part_builder=part_builder,
                assembly_runner=assembly_runner,
            )
            built.append({"candidate_id": cid, "ok": nb.get("ok"), "measured_mass_kg": nb.get("measured_mass_kg"), "elapsed_s": nb.get("elapsed_s")})
        except Exception as exc:  # noqa: BLE001
            failed.append({"candidate_id": cid, "error": str(exc)})

    updated = load_design_plan(design_id, designs_dir=designs_dir)
    return {
        "design_id": design_id,
        "requested": target_ids,
        "built": built,
        "failed": failed,
        "plan": updated,
    }


def build_delivery_zip(design_id: str, *, designs_dir: Path | None = None) -> Path:
    """Create an auditable, SHA-256 manifested Level 2 comparison delivery ZIP."""
    from zipfile import ZIP_DEFLATED, ZipFile

    plan = load_design_plan(design_id, designs_dir=designs_dir)
    design_dir = _safe_design_dir(design_id, designs_dir)
    zip_path = design_dir / f"{design_id}_delivery.zip"
    md_text = render_design_report_markdown(plan)
    (design_dir / "design_report.md").write_text(md_text, encoding="utf-8")

    entries: list[tuple[str, Path]] = [
        ("design_plan.json", design_dir / "design_plan.json"),
        ("design_report.md", design_dir / "design_report.md"),
    ]
    seen_arc: set[str] = {"design_plan.json", "design_report.md"}

    def _add(arc: str, raw: str | None) -> None:
        if not raw:
            return
        fp = Path(raw).resolve()
        if not fp.is_relative_to(design_dir) or not fp.is_file():
            return
        if arc in seen_arc:
            return
        seen_arc.add(arc)
        entries.append((arc, fp))

    for cand in plan.get("candidates") or []:
        cid = cand["id"]
        nb = cand.get("native_build")
        if not isinstance(nb, dict):
            continue
        prefix = f"candidates/{cid}"
        if nb.get("native_path"):
            _add(f"{prefix}/{Path(nb['native_path']).name}", nb["native_path"])
        if nb.get("stl_path"):
            _add(f"{prefix}/{Path(nb['stl_path']).name}", nb["stl_path"])
        if nb.get("views_sheet_path"):
            _add(f"{prefix}/views_sheet.png", nb["views_sheet_path"])
        if nb.get("slddrw_path"):
            _add(f"{prefix}/{Path(nb['slddrw_path']).name}", nb["slddrw_path"])
        if nb.get("pdf_path"):
            _add(f"{prefix}/{Path(nb['pdf_path']).name}", nb["pdf_path"])
        if nb.get("zip_path"):
            _add(f"{prefix}/{Path(nb['zip_path']).name}", nb["zip_path"])
        if nb.get("step_path"):
            _add(f"{prefix}/{Path(nb['step_path']).name}", nb["step_path"])
        ea = cand.get("external_fea_audit")
        if isinstance(ea, dict):
            if ea.get("receipt_path"):
                _add(f"{prefix}/fea/fea_receipt.json", ea["receipt_path"])
            if ea.get("stress_views_path"):
                _add(f"{prefix}/fea/fea_stress_views.png", ea["stress_views_path"])
        for pkey, pinfo in (nb.get("part_builds") or {}).items():
            if isinstance(pinfo, dict) and pinfo.get("path"):
                _add(f"{prefix}/parts/{pkey}_{Path(pinfo['path']).name}", pinfo["path"])

    manifest = {
        "schema_version": 2,
        "design_id": design_id,
        "plan_sha256": plan.get("plan_sha256"),
        "packaged_at": _utc_now(),
        "mechanical_status": plan.get("mechanical_status"),
        "engineering_accepted": plan.get("engineering_accepted"),
        "files": [
            {"path": arc, "bytes": fp.stat().st_size, "sha256": _sha256_file(fp)}
            for arc, fp in entries
        ],
    }

    tmp_zip = zip_path.with_suffix(".zip.tmp")
    with ZipFile(tmp_zip, "w", compression=ZIP_DEFLATED) as zf:
        for arc, fp in entries:
            zf.write(fp, arcname=arc)
        zf.writestr("MANIFEST_SHA256.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    tmp_zip.replace(zip_path)
    return zip_path


def _default_live_assembly_runner(
    asm_spec: dict[str, Any],
    out_dir: Path,
    *,
    source_dirs: list[Path],
    draw_assembly: bool = False,
) -> dict[str, Any]:
    """Execute real SolidWorks 2024 native assembly + 360° motion + reopen under native_session_guard."""
    import time
    from zipfile import ZIP_DEFLATED, ZipFile
    from assembly import declarative_runner

    t0 = time.perf_counter()
    out_dir.mkdir(parents=True, exist_ok=True)
    plan_path = out_dir / "assembly_plan.json"
    _atomic_write_json(plan_path, asm_spec)

    raw_pid = str(os.environ.get("AIMR_NATIVE_PID") or "").strip()
    if not raw_pid.isdigit():
        raise RuntimeError("请先在工作台顶部绑定 SolidWorks PID（AIMR_NATIVE_PID）后再执行真机总装。")
    pid = int(raw_pid)

    state = declarative_runner.run_declarative_assembly(
        asm_spec,
        out_dir,
        native_pid=pid,
        source_dirs=source_dirs,
        draw_assembly=bool(draw_assembly),
        drawing_paper="A3",
    )
    pv = state.get("portable_verification") or {}
    samples = pv.get("motion_samples") or state.get("completed_motion_samples") or []
    max_pos_err = max((float(s.get("max_position_error_mm") or 0.0) for s in samples), default=0.0)
    inf_count = int((pv.get("static_interference") or {}).get("count") or 0)
    for s in samples:
        inf_count += int((s.get("interference") or {}).get("count") or s.get("interference_count") or 0)

    pkg_dir = out_dir / "package"
    sldasm = pkg_dir / str(asm_spec.get("top_assembly") or "assembly.SLDASM")
    if not sldasm.is_file() and pkg_dir.is_dir():
        sldasm = next(pkg_dir.glob("*.sldasm"), Path(""))
    slddrw = pkg_dir / "assembly.slddrw"
    views = pkg_dir / "assembly_views.png"

    # Package portable ZIP with all native parts, assembly, views, drawing, and declarative record
    zpath = out_dir / "assembly.zip"
    if pkg_dir.is_dir():
        with ZipFile(zpath, "w", compression=ZIP_DEFLATED) as zf:
            for item in sorted(pkg_dir.iterdir()):
                if item.is_file():
                    zf.write(item, arcname=item.name)
            rec = out_dir / "DECLARATIVE_ASSEMBLY_RECORD.json"
            if rec.is_file():
                zf.write(rec, arcname=rec.name)

    dims = (state.get("assembly_views") or {}).get("dims_mm") or []
    warnings: list[str] = []
    if state.get("assembly_views_warning"):
        warnings.append(str(state["assembly_views_warning"]))
    drw_info = state.get("assembly_drawing") or {}
    if drw_info.get("pdf_warning"):
        warnings.append(str(drw_info["pdf_warning"]))

    return {
        "ok": bool(state.get("completed")) and inf_count == 0,
        "sldasm": str(sldasm) if sldasm and sldasm.is_file() else "",
        "assembly_sha256": _sha256_file(sldasm) if sldasm and sldasm.is_file() else "",
        "slddrw": str(slddrw) if slddrw.is_file() else "",
        "views_sheet": str(views) if views.is_file() else "",
        "zip": str(zpath) if zpath.is_file() else "",
        "dims_mm": dims,
        "mate_count": len(asm_spec.get("mates") or []),
        "interference_count": inf_count,
        "motion_pose_count": len(samples),
        "motion_max_pos_err_mm": round(max_pos_err, 6),
        "reopen_verified": bool(pv.get("reopen_ok", state.get("completed"))),
        "warnings": warnings,
        "elapsed_s": round(time.perf_counter() - t0, 2),
    }


def resolve_candidate_file(
    design_id: str,
    candidate_id: str,
    role: str,
    *,
    designs_dir: Path | None = None,
) -> Path:
    """Safely resolve a built candidate deliverable file for download."""
    plan = load_design_plan(design_id, designs_dir=designs_dir)
    cand = _find_candidate(plan, candidate_id)
    nb = cand.get("native_build") or {}
    ea = cand.get("external_fea_audit") or {}
    role_map = {
        "native": nb.get("native_path"),
        "stl": nb.get("stl_path"),
        "step": nb.get("step_path"),
        "views": nb.get("views_sheet_path"),
        "slddrw": nb.get("slddrw_path"),
        "pdf": nb.get("pdf_path"),
        "zip": nb.get("zip_path"),
        "housing": nb.get("housing_path"),
        "shaft": nb.get("shaft_path"),
        "fea_views": ea.get("stress_views_path"),
        "fea_receipt": ea.get("receipt_path"),
    }
    raw = role_map.get(str(role or "").strip())
    if not raw:
        raise FileNotFoundError(f"候选 {candidate_id} 尚无 {role} 文件。")
    fp = Path(raw).resolve()
    root = _safe_design_dir(design_id, designs_dir)
    if not fp.is_relative_to(root) or not fp.is_file():
        raise FileNotFoundError(f"文件不可用或超出任务目录边界：{role}")
    return fp


def render_design_report_markdown(plan: dict[str, Any]) -> str:
    """Render an auditable Level 2 engineering comparison & qualification report in Markdown."""
    sc = plan.get("source_case") or {}
    mat = plan.get("material") or {}
    lines = [
        f"# 等级 2 工程案例驱动设计报告 · {plan.get('task_name', '')}",
        "",
        f"- **设计任务 ID**：`{plan.get('design_id')}`",
        f"- **方案摘要 SHA-256**：`{plan.get('plan_sha256', '')}`",
        f"- **生成时间 (UTC)**：{plan.get('created_at', '')}",
        f"- **选用工程案例**：{sc.get('title', '无适用案例')}（`{sc.get('id', '-')}` / `{sc.get('kind', '-')}`）",
        f"- **案例来源**：{sc.get('source', '-')}",
        f"- **选用材料**：{mat.get('name', '-')}（{mat.get('standard', '-')}，E={mat.get('E_gpa')} GPa，屈服={mat.get('yield_mpa')} MPa，ρ={mat.get('density_kg_m3')} kg/m³）",
        f"- **预声明排序原则（固定不变）**：{plan.get('ranking_label', plan.get('ranking_mode', ''))}",
        f"- **力学验收状态**：`mechanical_status = {plan.get('mechanical_status', 'not_run')}` · `engineering_accepted = {plan.get('engineering_accepted', False)}`",
        "",
        f"> **工程范围声明**：{plan.get('scope_notice', '')}",
        "",
        "## 1. 案例库适用性审查矩阵",
        "",
        "| 案例 ID | 名称 | 类型 | 功能适用性 | 结论 | 审查理由 |",
        "|---|---|---|---|---|---|",
    ]
    for row in plan.get("applicability_matrix") or []:
        verdict = "**选用**" if row.get("selected") else ("适用" if row.get("applicable") else "排除")
        reason = "；".join(row.get("reasons") or row.get("warnings") or ["满足功能与参数边界"])
        lines.append(f"| `{row.get('case_id')}` | {row.get('title')} | {row.get('kind')} | {row.get('function_label')} | {verdict} | {reason} |")

    lines.extend([
        "",
        "## 2. 参数迁移来源追溯",
        "",
        "| 参数 | 数值 / 候选序列 | 来源属性 |",
        "|---|---|---|",
    ])
    for row in plan.get("parameter_provenance") or []:
        lines.append(f"| `{row.get('parameter')}` | `{row.get('value')}` | `{row.get('origin')}` |")

    lines.extend([
        "",
        "## 3. 可行候选方案对比矩阵",
        "",
        "| 排名 | 候选 | 变更参数 | 估算质量 (kg) | 解析最大应力 (MPa) | 解析安全系数 | Pareto | 几何状态 | 真机实测质量 (kg) / 体积误差 | 力学状态 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ])
    for c in plan.get("candidates") or []:
        a = c.get("analysis") or {}
        nb = c.get("native_build") or {}
        ov = ", ".join(f"{k}={v:g}" for k, v in (c.get("overrides") or {}).items())
        pareto = "★" if c.get("pareto_optimal") else "-"
        meas = f"{nb['measured_mass_kg']} kg ({nb.get('volume_error_pct', 0):+.2f}%)" if nb.get("measured_mass_kg") is not None else "待真机建模"
        rank_str = f"#{c.get('rank')}（推荐）" if c.get("recommended") else f"#{c.get('rank')}"
        lines.append(
            f"| {rank_str} | `{c.get('id')}` | `{ov}` | {a.get('estimated_mass_kg')} | {a.get('max_stress_mpa')} | "
            f"{a.get('safety_factor')} | {pareto} | `{c.get('geometry_status')}` | {meas} | `{c.get('mechanical_status')}` |"
        )

    rej = plan.get("rejected") or []
    lines.extend(["", "## 4. 被拒绝的对照候选（拒绝对照证据）", ""])
    if not rej:
        lines.append("本次扫参范围内无被拒绝候选。")
    else:
        lines.extend([
            "| 候选 | 变更参数 | 拒绝码 | 具体拒绝理由 |",
            "|---|---|---|---|",
        ])
        for r in rej:
            ov = ", ".join(f"{k}={v:g}" for k, v in (r.get("overrides") or {}).items())
            codes = ", ".join(r.get("failure_codes") or [])
            reasons = "；".join(r.get("failure_reasons") or [])
            lines.append(f"| `{r.get('id')}` | `{ov}` | `{codes}` | {reasons} |")

    fea_cands = [c for c in (plan.get("candidates") or []) if isinstance(c.get("external_fea_audit"), dict)]
    if fea_cands:
        lines.extend(["", "## 4.5 独立第三方 3D 有限元（FEA）网格收敛与力学签审", ""])
        for fc in fea_cands:
            ea = fc["external_fea_audit"]
            lines.extend([
                f"### 候选 `{fc['id']}` · `mechanical_status = {ea.get('mechanical_status')}` · `engineering_accepted = {ea.get('engineering_accepted')}`",
                f"- **求解后端**：`{ea.get('backend')}`（`{ea.get('element_type') or '3D FEA'}`，`sw_solver_calls={ea.get('sw_solver_calls', 0)}`）",
                f"- **边界与连接假设**：{ea.get('bc_summary') or '-'}（`joint_model = {ea.get('joint_model') or '-'}`）",
                f"- **核心实算结果**：工程 Von Mises `{ea.get('fea_max_stress_mpa')} MPa`（局部峰值 `{ea.get('fea_raw_peak_stress_mpa')} MPa`），最大位移 `{ea.get('fea_max_displacement_mm')} mm`，安全系数 **`{ea.get('fea_safety_factor')}`**（限值 `≥ {ea.get('min_required_sf')}`），网格收敛 `mesh_converged={ea.get('mesh_converged')}`（位移变化 `{ea.get('disp_change_pct')}%` / 应力变化 `{ea.get('stress_change_pct')}%`，平衡残差 `{ea.get('equilibrium_rel_err')}`）",
            ])
            ma = ea.get("modal_analysis") or {}
            if ma.get("modes"):
                m_str = " / ".join(
                    f"f{m['mode']}={m['freq_hz']} Hz ({m['dominant_axis']})"
                    for m in ma["modes"]
                )
                exc_note = (
                    f"，激励 {ma['excitation_hz']} Hz，避振比 {ma['resonance_ratio']}x"
                    if ma.get("excitation_hz")
                    else ""
                )
                lines.append(f"- **3D 结构模态固有频率**：{m_str}{exc_note}（`modal_passed={ea.get('modal_passed', True)}`）")
            lvls = ea.get("mesh_levels") or []
            if lvls:
                lines.extend([
                    "",
                    "| 网格级 | h_max (mm) | 单元数 (C3D10) | 自由度 | 最大位移 (mm) | 工程应力 (MPa) | 局部峰值 (MPa) | 力平衡残差 | 耗时 (s) |",
                    "|---|---|---|---|---|---|---|---|---|",
                ])
                for lv in lvls:
                    lines.append(
                        f"| {lv.get('label')} | {lv.get('h_max_mm')} | {lv.get('elements')} | {lv.get('dofs')} | "
                        f"{lv.get('max_displacement_mm')} | {lv.get('engineering_vm_mpa')} | {lv.get('raw_peak_vm_mpa')} | "
                        f"`{lv.get('equilibrium_rel_err')}` | {lv.get('solve_s')} |"
                    )
            for dg in ea.get("diagnostics") or []:
                lines.append(f"- **诊断说明**：{dg}")
            if ea.get("issues"):
                lines.append(f"- **门禁拦截项**：`{', '.join(ea['issues'])}`")

    rh = plan.get("fea_redesign_history")
    if isinstance(rh, dict) and rh.get("iterations"):
        lines.extend([
            "",
            "## 4.6 3D FEA 闭环自动改模寻优轨迹",
            "",
            f"- **闭环状态**：`{rh.get('status')}` · **最终放行候选**：`{rh.get('accepted_candidate_id') or '无'}` · **执行轮次**：{rh.get('iterations_executed')}/{rh.get('max_iterations')}",
            "",
            "| 轮次 | 候选 | 变更变量 | 实测质量(kg) | 工程应力(MPa) | 最大位移(mm) | 安全系数 | 一阶模态(Hz) | 收敛 | 状态 | 物理诊断与动作 |",
            "|---|---|---|---|---|---|---|---|---|---|---|",
        ])
        for it in rh["iterations"]:
            ov_s = ", ".join(f"{k}={v}" for k, v in (it.get("overrides") or {}).items())
            lines.append(
                f"| R{it.get('iteration')} | `{it.get('candidate_id')}` | `{ov_s}` | {it.get('measured_mass_kg') or '-'} | "
                f"{it.get('fea_max_stress_mpa')} | {it.get('fea_max_displacement_mm')} | {it.get('fea_safety_factor')} | "
                f"{it.get('first_natural_freq_hz') or '-'} | {it.get('mesh_converged')} | `{it.get('mechanical_status')}` | {it.get('action') or '-'} |"
            )
        if rh.get("engineering_advice"):
            lines.append(f"\n> **工程建议**：{rh['engineering_advice']}")

    lines.extend(["", "## 5. 案例适用边界与提醒", ""])
    for lim in sc.get("limitations") or []:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)
