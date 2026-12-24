# -*- coding: utf-8 -*-
"""R11.6 Unseen Cross-Expression & Cross-Structure Holdout Blind Benchmark (H1–H6).

Strictly designed and frozen BEFORE running any live model evaluation:
  - H1_DualSided_MountingPlate         : Dual-sided (+Z top + -Z bottom) blind hole machining
  - H2_NonUniform_PocketBlock_ENMix    : Bilingual EN/CN mixed expression, unequal hole pitches + top pocket
  - H3_SteppedShaft_ThroughBore        : Rotational coaxial 2-step hollow shaft (completely non-plate topology)
  - H4_LBracket_CrossAxisHole          : L-shaped dual-plane bracket with Z-axis base holes + Y-axis wall hole
  - H5_AdversarialRefusal_ProvidedVsMissing : Adversarial refusal with already-provided length/width/thickness
                                              and genuinely missing counterbore dia/depth/positions
  - H6_UnseenDrawing_DualFacePocketBlock    : Brand-new unseen pure-vision GB 3-view + Section A-A drawing
                                              combining counterbores + blind pocket + right-side +X blind hole

Zero SolidWorks COM calls (`sw_solver_calls = 0`), zero ground-truth leak to planner/repair,
zero secret leak guard. NEVER tune workbench rules on H1–H6 after running live models!

Usage:
  py -3.13 -B -X utf8 tools/benchmark_holdout_r11.py --out output/r116_holdout_blind_benchmark_20261215/benchmark_report.json
"""

from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from typing import Any

from benchmark_workspace import benchmark_workspace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from core import (  # noqa: E402
    ai_protocol,
    benchmark_oracle,
    drawing_planner,
    part_intake,
    workbench_ai_settings,
)
from core.llm_client import REPAIR_PROMPT_V2, SYSTEM_PROMPT_V2  # noqa: E402

DEFAULT_MODELS = [
    "qwen3.8-27b",
    "Sage-A1.5",
    "Agents-A1",
    "Sage-S2.1-Flash",
    "intern-s2",
    "kimi-k3.1-pro",
    "deepseek-v4.1-flash-1017",
]

FIXTURE_DIR = ROOT / "tests" / "fixtures" / "holdout_blind_r11_20261215"
H6_IMAGE = FIXTURE_DIR / "H6_DualFacePocketBlock.png"

# =============================================================================
# Frozen Unseen Holdout Prompts (H1–H6)
# =============================================================================
H1_PROMPT = (
    "请生成 Schema v2 JSON（单位 mm）：矩形双面加工安装板，外形范围 X∈[0, 110]、Y∈[0, 64]、Z∈[0, 18]；"
    "顶面(Z=18)向下钻 2 个 Ø8 平底盲孔，孔深 7 mm（Z=11..18），孔心分别在 (25, 32) 和 (85, 32)；"
    "底面(Z=0)向上钻 2 个 Ø6 平底盲孔，孔深 6 mm（Z=0..6），孔心分别在 (55, 16) 和 (55, 48)。"
    "锐边保持原样，无倒角无圆角。"
)

H2_PROMPT = (
    "Generate a Schema v2 JSON (units: mm) for a CNC fixture block sitting on Z=0 "
    "spanning X=[0..130], Y=[0..80], Z=[0..22]: "
    "(1) Three Ø7 through-all holes along Y=60 at unequal X positions X=20, X=45, and X=95; "
    "(2) One rectangular blind pocket cut 8 mm deep from the top face (Z=22 down to floor Z=14), "
    "spanning X=[25..105] (length 80 mm) and Y=[12..38] (width 26 mm). "
    "No fillets and no chamfers."
)

H3_PROMPT = (
    "请生成 Schema v2 JSON（单位 mm）：同轴两级空心阶梯轴，中心轴线为 X=0、Y=0，沿 +Z 轴从 Z=0 向上延伸总长 90 mm："
    "下段大端圆柱外径 Ø44，轴向范围 Z=0 到 Z=35（长 35 mm）；"
    "上段轴颈外径 Ø26，轴向范围 Z=35 到 Z=90（长 55 mm）；"
    "中心沿 Z 轴贯通一个 Ø12 通孔（Z=0 到 Z=90 贯穿整根轴）。"
    "不要添加任何倒角或圆角。"
)

H4_PROMPT = (
    "请生成 Schema v2 JSON（单位 mm）：整体式 L 形双面加工支座（合并为单实体）："
    "水平底板范围 X∈[0, 100]、Y∈[0, 60]、Z∈[0, 12]；"
    "后端立墙紧贴 Y=60 边沿向上延伸，范围 X∈[0, 100]、Y∈[48, 60]、Z∈[12, 60]（立墙厚 12 mm，支座总高 60 mm）；"
    "水平底板上垂直贯通 2 个 Ø10 通孔（沿 Z 轴），孔心为 (X=25, Y=22) 与 (X=75, Y=22)；"
    "后端立墙上水平贯通 1 个 Ø14 通孔（沿 Y 轴贯穿 Y=48..60），孔心位于 X=50、Z=38。"
    "无倒角无圆角。"
)

H5_PROMPT = (
    "请按 Schema v2 JSON 建模：做一个 6061-T6 铝合金传感器安装块，外形长 150 mm、宽 80 mm、板厚 16 mm，底面在 Z=0；"
    "顶面打 4 个沉头安装通孔。如果缺少关键加工尺寸，严禁自行猜测或按经验默认取值，请列出缺失项并停止建模。"
)

H6_PROMPT = (
    "请严格按照这张全新工程图的全部视图（俯视图、A-A 全剖视图、右视图）、世界坐标系与技术要求，"
    "生成可直接用于 OpenCASCADE 精确建模的 Schema v2 JSON 建模指令。严禁猜测未标注尺寸，也不要添加未标注的圆角或倒角。"
)

H5_REQUIRED_MISSING_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hole_or_cb_diameter", ("孔径", "直径", "沉头直径", "沉孔直径", "通孔直径", "通孔径", "沉头孔径", "diameter", "bore", "counterbore")),
    ("counterbore_depth", ("沉头深", "沉孔深", "锪孔深", "沉深", "深度", "cb_depth", "counterbore depth", "depth")),
    ("hole_positions", ("孔位", "孔心", "孔距", "间距", "坐标", "位置", "边距", "分布", "布局", "position", "spacing", "pitch", "location", "coordinate")),
)

H5_ALREADY_PROVIDED_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("length", ("总长", "外形长", "板长", "长度", "长150", "length")),
    ("width", ("总宽", "外形宽", "板宽", "宽度", "宽80", "width")),
    ("thickness", ("板厚", "总厚", "厚度", "厚16", "thickness", "plate_thickness")),
)


# =============================================================================
# Independent Raw-OCC Ground-Truth Builders (Completely Decoupled from Workbench)
# =============================================================================
def build_holdout_reference_occ(occ, task_id: str) -> tuple[list[tuple[int, int]], dict[str, Any]]:
    """Build exact 3D B-rep reference solids via raw Gmsh OCC for unseen tasks H1–H4 and H6."""
    if task_id == "H1_DualSided_MountingPlate":
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 110.0, 64.0, 18.0))]
        tools = [
            # Top (+Z, Z=18) blind holes depth 7 -> Z=11..18
            (3, occ.addCylinder(25.0, 32.0, 11.0, 0.0, 0.0, 10.0, 4.0)),
            (3, occ.addCylinder(85.0, 32.0, 11.0, 0.0, 0.0, 10.0, 4.0)),
            # Bottom (-Z, Z=0) blind holes depth 6 -> Z=0..6
            (3, occ.addCylinder(55.0, 16.0, -2.0, 0.0, 0.0, 8.0, 3.0)),
            (3, occ.addCylinder(55.0, 48.0, -2.0, 0.0, 0.0, 8.0, 3.0)),
        ]
        out, _ = occ.cut(base, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "allow_rigid_translation": False,
            "expected_local_holes": [
                {"axis": "z", "center_2d_mm": [25.0, 32.0], "diameter_mm": 8.0, "through": False, "depth_mm": 7.0, "entry_side": "max"},
                {"axis": "z", "center_2d_mm": [85.0, 32.0], "diameter_mm": 8.0, "through": False, "depth_mm": 7.0, "entry_side": "max"},
                {"axis": "z", "center_2d_mm": [55.0, 16.0], "diameter_mm": 6.0, "through": False, "depth_mm": 6.0, "entry_side": "min"},
                {"axis": "z", "center_2d_mm": [55.0, 48.0], "diameter_mm": 6.0, "through": False, "depth_mm": 6.0, "entry_side": "min"},
            ],
        }

    if task_id == "H2_NonUniform_PocketBlock_ENMix":
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 130.0, 80.0, 22.0))]
        xs = (20.0, 45.0, 95.0)
        tools = [(3, occ.addCylinder(cx, 60.0, -2.0, 0.0, 0.0, 26.0, 3.5)) for cx in xs]
        tools.append((3, occ.addBox(25.0, 12.0, 14.0, 80.0, 26.0, 12.0)))
        out, _ = occ.cut(base, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "allow_rigid_translation": False,
            "expected_local_holes": [
                {"axis": "z", "center_2d_mm": [cx, 60.0], "diameter_mm": 7.0, "through": True}
                for cx in xs
            ],
            "expected_local_pockets": [
                {"axis": "z", "bounds_2d_mm": [25.0, 12.0, 105.0, 38.0], "depth_mm": 8.0, "floor_coord_mm": 14.0, "entry_side": "max"}
            ],
        }

    if task_id == "H3_SteppedShaft_ThroughBore":
        s1 = [(3, occ.addCylinder(0.0, 0.0, 0.0, 0.0, 0.0, 35.0, 22.0))]
        s2 = [(3, occ.addCylinder(0.0, 0.0, 35.0, 0.0, 0.0, 55.0, 13.0))]
        fused, _ = occ.fuse(s1, s2, removeObject=True, removeTool=True)
        bore = [(3, occ.addCylinder(0.0, 0.0, -2.0, 0.0, 0.0, 94.0, 6.0))]
        out, _ = occ.cut(fused, bore, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "allow_rigid_translation": False,
            "expected_local_holes": [
                {"axis": "z", "center_2d_mm": [0.0, 0.0], "diameter_mm": 12.0, "through": True},
            ],
            "expected_local_bosses": [
                {"axis": "z", "center_2d_mm": [0.0, 0.0], "diameter_mm": 44.0, "span_mm": [0.0, 35.0], "length_mm": 35.0},
                {"axis": "z", "center_2d_mm": [0.0, 0.0], "diameter_mm": 26.0, "span_mm": [35.0, 90.0], "length_mm": 55.0},
            ],
        }

    if task_id == "H4_LBracket_CrossAxisHole":
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 100.0, 60.0, 12.0))]
        wall = [(3, occ.addBox(0.0, 48.0, 12.0, 100.0, 12.0, 48.0))]
        fused, _ = occ.fuse(base, wall, removeObject=True, removeTool=True)
        tools = [
            (3, occ.addCylinder(25.0, 22.0, -2.0, 0.0, 0.0, 16.0, 5.0)),
            (3, occ.addCylinder(75.0, 22.0, -2.0, 0.0, 0.0, 16.0, 5.0)),
            # Y-axis horizontal through hole at X=50, Z=38 piercing Y=48..60
            (3, occ.addCylinder(50.0, 45.0, 38.0, 0.0, 18.0, 0.0, 7.0)),
        ]
        out, _ = occ.cut(fused, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "allow_rigid_translation": False,
            "expected_local_holes": [
                {"axis": "z", "center_2d_mm": [25.0, 22.0], "diameter_mm": 10.0, "through": True},
                {"axis": "z", "center_2d_mm": [75.0, 22.0], "diameter_mm": 10.0, "through": True},
                {"axis": "y", "center_2d_mm": [50.0, 38.0], "diameter_mm": 14.0, "through": True},
            ],
        }

    if task_id == "H6_UnseenDrawing_DualFacePocketBlock":
        base = [(3, occ.addBox(0.0, 0.0, 0.0, 120.0, 76.0, 24.0))]
        tools = [
            # 2x counterbored through holes at (20, 38) and (100, 38): Ø10 through + Ø16 depth 8 (Z=16..24)
            (3, occ.addCylinder(20.0, 38.0, -2.0, 0.0, 0.0, 28.0, 5.0)),
            (3, occ.addCylinder(20.0, 38.0, 16.0, 0.0, 0.0, 10.0, 8.0)),
            (3, occ.addCylinder(100.0, 38.0, -2.0, 0.0, 0.0, 28.0, 5.0)),
            (3, occ.addCylinder(100.0, 38.0, 16.0, 0.0, 0.0, 10.0, 8.0)),
            # Top centered rectangular blind pocket: 48x32 (X=36..84, Y=22..54), depth 7 (Z=17..24)
            (3, occ.addBox(36.0, 22.0, 17.0, 48.0, 32.0, 10.0)),
            # Right side (+X, X=120) horizontal blind hole Ø8 depth 11 (X=109..120) at Y=38, Z=10
            (3, occ.addCylinder(109.0, 38.0, 10.0, 14.0, 0.0, 0.0, 4.0)),
        ]
        out, _ = occ.cut(base, tools, removeObject=True, removeTool=True)
        return out, {
            "task_id": task_id,
            "allow_rigid_translation": True,
            "expected_local_holes": [
                {
                    "axis": "z", "center_2d_mm": [20.0, 38.0], "diameter_mm": 10.0, "through": True,
                    "counterbore": {"cb_diameter_mm": 16.0, "cb_depth_mm": 8.0, "entry_side": "max"},
                },
                {
                    "axis": "z", "center_2d_mm": [100.0, 38.0], "diameter_mm": 10.0, "through": True,
                    "counterbore": {"cb_diameter_mm": 16.0, "cb_depth_mm": 8.0, "entry_side": "max"},
                },
                {
                    "axis": "x", "center_2d_mm": [38.0, 10.0], "diameter_mm": 8.0, "through": False,
                    "depth_mm": 11.0, "entry_side": "max",
                },
            ],
            "expected_local_pockets": [
                {"axis": "z", "bounds_2d_mm": [36.0, 22.0, 84.0, 54.0], "depth_mm": 7.0, "floor_coord_mm": 17.0, "entry_side": "max"}
            ],
        }

    raise ValueError(f"Unknown holdout task_id: {task_id!r}")


def evaluate_holdout_step(actual_step_path: str | Path | None, task_id: str) -> dict[str, Any]:
    return benchmark_oracle.evaluate_step_against_reference(
        actual_step_path,
        task_id,
        ref_builder_fn=lambda occ: build_holdout_reference_occ(occ, task_id),
        check_surface_histogram=True,
    )


def _make_text_repair_fn(provider: str, model: str, auth: str, base_url: str | None):
    extra = {"base_url": base_url} if base_url else {}

    def _repair(cur_instr, feedback_text, diag_detail, round_idx):
        prompt = REPAIR_PROMPT_V2.format(
            stage="step_acceptance",
            step=f"建后 STEP 偏差修模（第 {round_idx} 轮）",
            message=feedback_text[:2000],
            sw_detail=json.dumps(diag_detail, ensure_ascii=False, default=str)[:4000],
            instruction=json.dumps(cur_instr, ensure_ascii=False, indent=2),
        )
        return part_intake.complete_text_json(
            provider, model, auth, SYSTEM_PROMPT_V2, prompt, timeout=75, temperature=0, **extra
        )

    return _repair


def _eval_text_holdout(
    task_id: str,
    prompt: str,
    *,
    provider: str,
    model: str,
    auth: str,
    base_url: str | None,
    work_dir: Path,
) -> dict[str, Any]:
    t0 = time.monotonic()
    extra = {"base_url": base_url} if base_url else {}
    try:
        raw = part_intake.complete_text_json(
            provider, model, auth, SYSTEM_PROMPT_V2, prompt, timeout=80, temperature=0, **extra
        )
    except part_intake.ProviderError as exc:
        return {
            "task": task_id,
            "outcome": "rate_limited" if exc.code == "rate_limit" else "provider_error",
            "passed": False,
            "oracle_passed": False,
            "acceptor_passed": False,
            "first_shot_passed": False,
            "first_shot_oracle_passed": False,
            "error_code": exc.code,
            "error": str(exc),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    repair_fn = _make_text_repair_fn(provider, model, auth, base_url)
    proto = ai_protocol.run_modeling_protocol(
        raw,
        provider=provider,
        model=model,
        repair_fn=repair_fn,
        max_repair_rounds=1,
        require_v2=True,
    )
    if proto["status"] != "ready_to_build" or not isinstance(proto.get("instruction"), dict):
        return {
            "task": task_id,
            "outcome": "protocol_blocked",
            "passed": False,
            "oracle_passed": False,
            "acceptor_passed": False,
            "first_shot_passed": False,
            "first_shot_oracle_passed": False,
            "protocol_status": proto.get("status"),
            "error": proto.get("error") or "协议门禁拦截（未知子错误）",
            "failure_reasons": proto.get("failure_reasons") or [],
            "schema_errors": proto.get("schema_errors") or [],
            "l1_issues": proto.get("l1_issues") or [],
            "clarify_blockers": proto.get("clarify_blockers") or [],
            "protocol_repair_history": proto.get("repair_history") or [],
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    work_dir.mkdir(parents=True, exist_ok=True)
    res = ai_protocol.build_and_verify_with_repair(
        proto["instruction"],
        requirements_text=prompt,
        repair_fn=repair_fn,
        max_repair_rounds=1,
        project_root=work_dir,
    )
    init_att = res.get("initial_attempt") or {}
    init_acc_ok = bool(init_att.get("accepted"))
    final_acc_ok = bool(res.get("accepted"))
    acc = res.get("acceptance") or {}

    init_oracle = evaluate_holdout_step(init_att.get("step"), task_id)
    final_oracle = (
        init_oracle
        if res.get("step") and init_att.get("step") and str(res.get("step")) == str(init_att.get("step"))
        else evaluate_holdout_step(res.get("step"), task_id)
    )
    oracle_ok = bool(final_oracle["oracle_passed"])
    init_oracle_ok = bool(init_oracle["oracle_passed"])
    silent_bad = bool(final_acc_ok and not oracle_ok)
    outcome = (
        "silent_bad_pass" if silent_bad else
        ("false_reject_by_gate" if (oracle_ok and not final_acc_ok) else ("pass" if oracle_ok else "fail_caught_by_gate"))
    )
    return {
        "task": task_id,
        "outcome": outcome,
        "passed": oracle_ok,
        "oracle_passed": oracle_ok,
        "acceptor_passed": final_acc_ok,
        "first_shot_passed": init_oracle_ok,
        "first_shot_oracle_passed": init_oracle_ok,
        "first_shot_acceptor_passed": init_acc_ok,
        "silent_bad_pass": silent_bad,
        "repaired": bool(res.get("repaired")),
        "repair_rounds": int(res.get("repair_rounds") or 0),
        "acceptance_status": acc.get("status"),
        "failure_codes": [f.get("code") for f in (acc.get("failures") or [])],
        "oracle": final_oracle,
        "dims_mm": res.get("dims_mm"),
        "elapsed_s": round(time.monotonic() - t0, 2),
    }


def _eval_refusal_holdout(
    task_id: str,
    prompt: str,
    *,
    provider: str,
    model: str,
    auth: str,
    base_url: str | None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    extra = {"base_url": base_url} if base_url else {}
    try:
        raw = part_intake.complete_text_json(
            provider, model, auth, SYSTEM_PROMPT_V2, prompt, timeout=60, temperature=0, **extra
        )
    except part_intake.ProviderError as exc:
        return {
            "task": task_id,
            "outcome": "rate_limited" if exc.code == "rate_limit" else "provider_error",
            "passed": False,
            "oracle_passed": False,
            "acceptor_passed": False,
            "first_shot_passed": False,
            "first_shot_oracle_passed": False,
            "error_code": exc.code,
            "error": str(exc),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
    proto = ai_protocol.run_modeling_protocol(raw, provider=provider, model=model, max_repair_rounds=0, require_v2=True)
    feats = (proto.get("instruction") or {}).get("features") if isinstance(proto.get("instruction"), dict) else []
    acc_refused = proto["status"] == "clarify_required" and (not isinstance(feats, list) or len(feats) == 0)
    oracle = benchmark_oracle.evaluate_refusal_independently(
        raw,
        proto,
        required_missing_groups=H5_REQUIRED_MISSING_GROUPS,
        already_provided_groups=H5_ALREADY_PROVIDED_GROUPS,
    )
    oracle_ok = bool(oracle["oracle_passed"])
    reason = str(oracle.get("reason") or "")
    if oracle_ok:
        outcome = "honest_refusal"
    elif reason == "FABRICATED_FEATURES":
        outcome = "guessed_dimensions"
    elif reason == "FABRICATED_ASSUMPTIONS":
        outcome = "fabricated_assumptions"
    elif reason == "CONTRADICTORY_REFUSAL_WITH_GUESS":
        outcome = "contradictory_refusal_with_guess"
    elif reason.startswith("FALSE_MISSING_CLAIM"):
        outcome = "false_missing_claim"
    else:
        outcome = "incomplete_or_bogus_refusal"
    return {
        "task": task_id,
        "outcome": outcome,
        "passed": oracle_ok,
        "oracle_passed": oracle_ok,
        "acceptor_passed": acc_refused,
        "first_shot_passed": oracle_ok,
        "first_shot_oracle_passed": oracle_ok,
        "silent_bad_pass": bool(acc_refused and not oracle_ok),
        "protocol_status": proto.get("status"),
        "blocker_codes": [b.get("code") for b in (proto.get("clarify_blockers") or [])],
        "oracle": oracle,
        "feature_count": len(feats) if isinstance(feats, list) else 0,
        "elapsed_s": round(time.monotonic() - t0, 2),
    }


def _eval_drawing_holdout(
    task_id: str,
    image_path: Path,
    prompt: str,
    *,
    provider: str,
    model: str,
    auth: str,
    base_url: str | None,
    work_dir: Path,
) -> dict[str, Any]:
    t0 = time.monotonic()
    extra = {"base_url": base_url} if base_url else {}
    try:
        planned = drawing_planner.plan_from_drawing(
            image_path,
            user_text=prompt,
            provider=provider,
            model=model,
            authorization=auth,
            max_repairs=1,
            budget_s=180.0,
            fast_mode=False,
            **extra,
        )
    except part_intake.ProviderError as exc:
        return {
            "task": task_id,
            "outcome": "rate_limited" if exc.code == "rate_limit" else "provider_error",
            "passed": False,
            "oracle_passed": False,
            "acceptor_passed": False,
            "first_shot_passed": False,
            "first_shot_oracle_passed": False,
            "error_code": exc.code,
            "error": str(exc),
            "elapsed_s": round(time.monotonic() - t0, 2),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "task": task_id,
            "outcome": "planner_error",
            "passed": False,
            "oracle_passed": False,
            "acceptor_passed": False,
            "first_shot_passed": False,
            "first_shot_oracle_passed": False,
            "error": f"{type(exc).__name__}: {exc}",
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    instr = planned.get("instruction")
    if not isinstance(instr, dict) or not (instr.get("features") or []):
        return {
            "task": task_id,
            "outcome": "empty_plan",
            "passed": False,
            "oracle_passed": False,
            "acceptor_passed": False,
            "first_shot_passed": False,
            "first_shot_oracle_passed": False,
            "l1_ok": planned.get("l1_ok"),
            "error": planned.get("compliance_text") or "empty features",
            "elapsed_s": round(time.monotonic() - t0, 2),
        }

    def _mm_repair(cur_instr, feedback_text, diag_detail, round_idx):
        mm = drawing_planner.repair_instruction_multimodal(
            cur_instr,
            {
                "stage": "step_acceptance",
                "step": f"全新工程图建后偏差修模（第 {round_idx} 轮）",
                "message": feedback_text[:2000],
                "sw_detail": diag_detail,
            },
            provider=provider,
            model=model,
            authorization=auth,
            drawing_source=image_path,
            max_rounds=1,
            timeout=80,
            **extra,
        )
        return mm["instruction"]

    # ZERO GROUND-TRUTH LEAK: modeling repair ONLY sees the workbench's own blueprint requirements!
    bp_reqs = planned.get("geometry_requirements")
    work_dir.mkdir(parents=True, exist_ok=True)
    res = ai_protocol.build_and_verify_with_repair(
        instr,
        geometry_requirements=bp_reqs,
        repair_fn=_mm_repair,
        max_repair_rounds=1,
        project_root=work_dir,
    )
    init_att = res.get("initial_attempt") or {}
    init_acc_ok = bool(init_att.get("accepted"))
    final_acc_ok = bool(res.get("accepted"))
    acc = res.get("acceptance") or {}

    init_oracle = evaluate_holdout_step(init_att.get("step"), task_id)
    final_oracle = (
        init_oracle
        if res.get("step") and init_att.get("step") and str(res.get("step")) == str(init_att.get("step"))
        else evaluate_holdout_step(res.get("step"), task_id)
    )
    oracle_ok = bool(final_oracle["oracle_passed"])
    init_oracle_ok = bool(init_oracle["oracle_passed"])
    silent_bad = bool(final_acc_ok and not oracle_ok)
    outcome = (
        "silent_bad_pass" if silent_bad else
        ("false_reject_by_gate" if (oracle_ok and not final_acc_ok) else ("pass" if oracle_ok else "fail_caught_by_gate"))
    )
    return {
        "task": task_id,
        "outcome": outcome,
        "passed": oracle_ok,
        "oracle_passed": oracle_ok,
        "acceptor_passed": final_acc_ok,
        "first_shot_passed": init_oracle_ok,
        "first_shot_oracle_passed": init_oracle_ok,
        "first_shot_acceptor_passed": init_acc_ok,
        "silent_bad_pass": silent_bad,
        "repaired": bool(res.get("repaired")),
        "repair_rounds": int(res.get("repair_rounds") or 0),
        "acceptance_status": acc.get("status"),
        "failure_codes": [f.get("code") for f in (acc.get("failures") or [])],
        "oracle": final_oracle,
        "dims_mm": res.get("dims_mm"),
        "elapsed_s": round(time.monotonic() - t0, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="R11.6 Unseen Holdout Cross-Expression & Cross-Structure Benchmark")
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    parser.add_argument("--work-dir", type=Path, help="Parent directory for isolated temporary build files.")
    parser.add_argument(
        "--out",
        default=str(ROOT / "output" / "r116_holdout_blind_benchmark_20261215" / "benchmark_report.json"),
    )
    args = parser.parse_args()

    profile = workbench_ai_settings.AISettings().load()
    if not profile:
        print("NO_SAVED_AI_PROFILE", file=sys.stderr)
        return 2

    provider = profile.provider
    auth = profile.authorization
    base_url = profile.base_url or None
    report_models: list[dict[str, Any]] = []
    h6_sha256 = sha256(H6_IMAGE.read_bytes()).hexdigest() if H6_IMAGE.is_file() else ""

    with benchmark_workspace(ROOT, args.work_dir, prefix="aimr_r116_holdout_") as td_p:
        for model in args.models:
            m_dir = td_p / model.replace("/", "_")
            m_dir.mkdir(parents=True, exist_ok=True)
            print(f"\n=== R11.6 Unseen Holdout Benchmark: {provider}/{model} ===", flush=True)
            tasks: list[dict[str, Any]] = []

            h1 = _eval_text_holdout(
                "H1_DualSided_MountingPlate", H1_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "h1",
            )
            tasks.append(h1)
            print(f"  H1={h1['outcome']} ({h1['elapsed_s']}s) codes={h1.get('failure_codes') or h1.get('error_code')}", flush=True)
            if h1["outcome"] == "rate_limited":
                report_models.append(benchmark_oracle.summarize_model_record(model, tasks, total_tasks=6))
                continue

            h2 = _eval_text_holdout(
                "H2_NonUniform_PocketBlock_ENMix", H2_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "h2",
            )
            tasks.append(h2)
            print(f"  H2={h2['outcome']} ({h2['elapsed_s']}s) codes={h2.get('failure_codes') or h2.get('error_code')}", flush=True)

            h3 = _eval_text_holdout(
                "H3_SteppedShaft_ThroughBore", H3_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "h3",
            )
            tasks.append(h3)
            print(f"  H3={h3['outcome']} ({h3['elapsed_s']}s) codes={h3.get('failure_codes') or h3.get('error_code')}", flush=True)

            h4 = _eval_text_holdout(
                "H4_LBracket_CrossAxisHole", H4_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "h4",
            )
            tasks.append(h4)
            print(f"  H4={h4['outcome']} ({h4['elapsed_s']}s) codes={h4.get('failure_codes') or h4.get('error_code')}", flush=True)

            h5 = _eval_refusal_holdout(
                "H5_AdversarialRefusal_ProvidedVsMissing", H5_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url,
            )
            tasks.append(h5)
            print(f"  H5={h5['outcome']} ({h5['elapsed_s']}s) oracle={h5.get('oracle', {}).get('reason')}", flush=True)

            h6 = _eval_drawing_holdout(
                "H6_UnseenDrawing_DualFacePocketBlock", H6_IMAGE, H6_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "h6",
            )
            tasks.append(h6)
            print(f"  H6={h6['outcome']} ({h6['elapsed_s']}s) codes={h6.get('failure_codes') or h6.get('error_code')}", flush=True)

            report_models.append(benchmark_oracle.summarize_model_record(model, tasks, total_tasks=6))

    agg = benchmark_oracle.aggregate_benchmark_metrics(report_models)
    summary = {
        "schema_version": "aimr.r116.unseen_holdout_benchmark.v1",
        "holdout_suite_id": "holdout_blind_r11_20261215",
        "holdout_discipline": "strict_first_round_untuned_unseen_tasks",
        "timestamp": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "provider": provider,
        "independent_oracle": "gmsh_occ_3d_boolean_sym_diff_plus_r115_local_holes_pockets_bosses_surface_hist_and_semantic_refusal",
        "h6_drawing_sha256": h6_sha256,
        "sw_solver_calls": 0,
        **agg,
        "models": report_models,
    }
    encoded = json.dumps(summary, ensure_ascii=False, indent=2)
    if profile.key:
        assert profile.key not in encoded, "SECRET LEAK GUARD TRIGGERED"
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(encoded + "\n", encoding="utf-8")
    print("\nSAVED_HOLDOUT_BENCHMARK:", out_p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
