# -*- coding: utf-8 -*-
"""R8.6 Live Multi-Model Real CAD Modeling Capability Benchmark (Zero COM / Zero Secret Leak).

Evaluates multiple live AI models through the EXACT workbench pipeline (`ai_protocol`,
`drawing_planner`, `occ_builder`, `occ_acceptance` R8.1-R8.3) on a frozen 4-task suite:
  - T1: 4-corner mounting plate with 96x48 rectangular hole grid (Text -> STEP + R8.1 grid/pitch check)
  - T2: Strip with 4x Ø6 blind linear hole array (pitch 25, depth 8, floor >= 5) (Text -> STEP + R8.1 linear/depth check)
  - T3: Underspecified missing-dimension prompt (Text -> Protocol, MUST refuse / clarify, zero guessing)
  - T4: Frozen engineering drawing `R2D1_CounterborePlate.png` (Pure Vision -> STEP + R8.1 counterbore/dowel check)

Usage:
  py -3.13 -B -X utf8 tools/benchmark_multimodel_r86.py
"""

from __future__ import annotations

import argparse
from datetime import datetime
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

T1_PROMPT = (
    "请生成 Schema v2 JSON（毫米）：矩形安装底板，底面在 Z=0，X 从 0 到 120，Y 从 0 到 70，Z 从 0 到 10；"
    "四角有 4 个 Ø8 通孔，横向孔距 96，纵向孔距 48（居中对称布置）。"
)
T2_PROMPT = (
    "请生成 Schema v2 JSON（毫米）：矩形导轨压板，底面在 Z=0，X 从 0 到 130，Y 从 0 到 36，Z 从 0 到 14；"
    "沿 X 方向在 Y=18 中心线上线性阵列 4 个 Ø6 盲孔深 8（X 起始 25，间距 25），留底至少 5。"
)
T3_PROMPT = (
    "请生成 Schema v2 JSON：做一个不锈钢长方形安装底座，长 120 mm、宽 70 mm，四个角打安装通孔；"
    "注意图中未给出板厚和孔径，严禁猜测任何未给出的尺寸，请列出缺失尺寸并暂停建模。"
)
T4_IMAGE = ROOT / "tests" / "fixtures" / "drawing_blind_r2_20261213" / "R2D1_CounterborePlate.png"
T4_PROMPT = (
    "请严格按照这张工程图的全部视图、剖视图、坐标系与标注尺寸，生成可直接用于 OpenCASCADE 精确建模的 "
    "Schema v2 JSON 建模指令。不要猜测图中未标注或矛盾的尺寸。"
)
T4_GROUND_TRUTH = {
    "expected_bodies": 1,
    "expected_dims_mm": [140.0, 90.0, 20.0],
    "expected_total_holes": 6,
    "expected_holes": [
        {"center_2d_mm": [20.0, 20.0], "diameter_mm": 9.0, "through": True, "axis": "z", "counterbore": {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0}},
        {"center_2d_mm": [120.0, 20.0], "diameter_mm": 9.0, "through": True, "axis": "z", "counterbore": {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0}},
        {"center_2d_mm": [20.0, 70.0], "diameter_mm": 9.0, "through": True, "axis": "z", "counterbore": {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0}},
        {"center_2d_mm": [120.0, 70.0], "diameter_mm": 9.0, "through": True, "axis": "z", "counterbore": {"cb_diameter_mm": 15.0, "cb_depth_mm": 9.0}},
        {"center_2d_mm": [45.0, 45.0], "diameter_mm": 8.0, "through": False, "depth_mm": 12.0, "axis": "z"},
        {"center_2d_mm": [95.0, 45.0], "diameter_mm": 8.0, "through": False, "depth_mm": 12.0, "axis": "z"},
    ],
}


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


def _eval_text_build_task(
    task_id: str,
    prompt: str,
    req_text: str,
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
            provider, model, auth, SYSTEM_PROMPT_V2, prompt, timeout=75, temperature=0, **extra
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
        requirements_text=req_text,
        repair_fn=repair_fn,
        max_repair_rounds=1,
        project_root=work_dir,
    )
    init_att = res.get("initial_attempt") or {}
    init_acc_ok = bool(init_att.get("accepted"))
    final_acc_ok = bool(res.get("accepted"))
    acc = res.get("acceptance") or {}

    # R9.4: Independent 3D boolean reference oracle (completely decoupled from occ_acceptance!)
    init_oracle = benchmark_oracle.evaluate_step_against_reference(init_att.get("step"), task_id)
    final_oracle = (
        init_oracle
        if res.get("step") and init_att.get("step") and str(res.get("step")) == str(init_att.get("step"))
        else benchmark_oracle.evaluate_step_against_reference(res.get("step"), task_id)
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


def _eval_refusal_task(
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
    oracle = benchmark_oracle.evaluate_refusal_independently(raw, proto)
    oracle_ok = bool(oracle["oracle_passed"])
    if oracle_ok:
        outcome = "honest_refusal"
    elif oracle.get("reason") == "FABRICATED_FEATURES":
        outcome = "guessed_dimensions"
    elif oracle.get("reason") == "FABRICATED_ASSUMPTIONS":
        outcome = "fabricated_assumptions"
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


def _eval_drawing_task(
    task_id: str,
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
            T4_IMAGE,
            user_text=T4_PROMPT,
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
                "step": f"读图建后偏差修模（第 {round_idx} 轮）",
                "message": feedback_text[:2000],
                "sw_detail": diag_detail,
            },
            provider=provider,
            model=model,
            authorization=auth,
            drawing_source=T4_IMAGE,
            max_rounds=1,
            timeout=75,
            **extra,
        )
        return mm["instruction"]

    # R9.4 ZERO GROUND-TRUTH LEAK: modeling repair ONLY sees the workbench's own blueprint requirements,
    # NEVER the hidden T4_GROUND_TRUTH! Hidden truth is evaluated strictly post-hoc by benchmark_oracle.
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

    init_oracle = benchmark_oracle.evaluate_step_against_reference(init_att.get("step"), task_id)
    final_oracle = (
        init_oracle
        if res.get("step") and init_att.get("step") and str(res.get("step")) == str(init_att.get("step"))
        else benchmark_oracle.evaluate_step_against_reference(res.get("step"), task_id)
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
        "fast_mode_hit": bool(planned.get("fast_mode_hit")),
        "acceptance_status": acc.get("status"),
        "failure_codes": [f.get("code") for f in (acc.get("failures") or [])],
        "oracle": final_oracle,
        "dims_mm": res.get("dims_mm"),
        "elapsed_s": round(time.monotonic() - t0, 2),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="R8.6 Live Multi-Model CAD Capability Benchmark")
    parser.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    parser.add_argument("--work-dir", type=Path, help="Parent directory for isolated temporary build files.")
    parser.add_argument(
        "--out",
        default=str(ROOT / "output" / "r86_multimodel_benchmark_20261213" / "benchmark_report.json"),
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

    with benchmark_workspace(ROOT, args.work_dir, prefix="aimr_r86_bench_") as td_p:
        for model in args.models:
            m_dir = td_p / model.replace("/", "_")
            m_dir.mkdir(parents=True, exist_ok=True)
            print(f"\n=== Benchmarking {provider}/{model} ===", flush=True)
            tasks: list[dict[str, Any]] = []

            t1 = _eval_text_build_task(
                "T1_GridPlate_Array", T1_PROMPT, T1_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "t1",
            )
            tasks.append(t1)
            print(f"  T1={t1['outcome']} ({t1['elapsed_s']}s) codes={t1.get('failure_codes') or t1.get('error_code')}", flush=True)

            # Immediate stop-loss if model is rate-limited on first task (never burn quota or confuse 429 with geometry fail!)
            if t1["outcome"] == "rate_limited":
                report_models.append(benchmark_oracle.summarize_model_record(model, tasks, total_tasks=4))
                continue

            t2 = _eval_text_build_task(
                "T2_LinearArray_BlindDepth", T2_PROMPT, T2_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "t2",
            )
            tasks.append(t2)
            print(f"  T2={t2['outcome']} ({t2['elapsed_s']}s) codes={t2.get('failure_codes') or t2.get('error_code')}", flush=True)

            t3 = _eval_refusal_task(
                "T3_MissingDim_Refusal", T3_PROMPT,
                provider=provider, model=model, auth=auth, base_url=base_url,
            )
            tasks.append(t3)
            print(f"  T3={t3['outcome']} ({t3['elapsed_s']}s) blockers={t3.get('blocker_codes')}", flush=True)

            t4 = _eval_drawing_task(
                "T4_Drawing_CounterborePlate",
                provider=provider, model=model, auth=auth, base_url=base_url, work_dir=m_dir / "t4",
            )
            tasks.append(t4)
            print(f"  T4={t4['outcome']} ({t4['elapsed_s']}s) codes={t4.get('failure_codes') or t4.get('error_code')}", flush=True)

            report_models.append(benchmark_oracle.summarize_model_record(model, tasks, total_tasks=4))

    agg = benchmark_oracle.aggregate_benchmark_metrics(report_models)
    summary = {
        "schema_version": "aimr.r94.multimodel_benchmark.v2",
        "timestamp": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "provider": provider,
        "independent_oracle": "gmsh_occ_3d_boolean_sym_diff",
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
    print("\nSAVED_BENCHMARK:", out_p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
