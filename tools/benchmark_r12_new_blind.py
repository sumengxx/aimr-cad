"""Frozen R12 cross-structure text-only blind suite (N1–N3)."""

from __future__ import annotations

import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sys
import time
from uuid import uuid4

from benchmark_holdout_r11 import ROOT, SYSTEM_PROMPT_V2, _make_text_repair_fn
from core import ai_protocol, benchmark_oracle, occ_acceptance, part_intake, workbench_ai_settings


SUITE_ID = "r12_new_blind_20261218"
OUTPUT_DIR = ROOT / "output" / SUITE_ID
N1 = "N1_ThreeStep_HollowSpindle"
N2 = "N2_UChannel_MultiAxisBracket"
N3 = "N3_DualFace_MultiAxis_CompoundBlock"
PROMPTS = {
    N1: (
        "请生成 Schema v2 JSON（单位 mm）。三级同轴空心阶梯主轴，中心轴线为 X=0、Y=0，"
        "沿 +Z 轴从 Z=0 延伸至 Z=95。"
        "大端外径 Ø50（Z=0..25，长 25 mm）；中段外径 Ø36（Z=25..65，长 40 mm）；"
        "小端轴段的外径 Ø24（Z=65..95，长 30 mm）；"
        "中心沿 Z 轴贯通一个 Ø14 通孔（Z=0..95）；不要添加任何圆角或倒角。"
    ),
    N2: (
        "请生成 Schema v2 JSON（单位 mm）。整体式 U 形双立墙多向加工支座（合并为单实体）。"
        "水平底板 X∈[0, 120]、Y∈[0, 60]、Z∈[0, 10]；"
        "左侧立墙 X∈[0, 12]、Y∈[0, 60]、Z∈[10, 50]；"
        "右侧立墙 X∈[108, 120]、Y∈[0, 60]、Z∈[10, 50]；"
        "水平底板上垂直贯通 2 个 Ø8 通孔（沿 Z 轴），孔心为 (X=35, Y=30) 和 (X=85, Y=30)；"
        "左右两侧立墙上沿 X 轴同轴水平贯通 Ø12 通孔"
        "（左墙贯穿 X=0..12，右墙贯穿 X=108..120），孔心位于 Y=30、Z=32；无倒角无圆角。"
    ),
    N3: (
        "请生成 Schema v2 JSON（单位 mm）。英汉混合双面三方向复合壳块"
        "（X=[0..110], Y=[0..72], Z=[0..22]，底面在 Z=0）。\n"
        "(1) Top face (Z=22): two counterbored through-all holes at (20, 36) and (90, 36), "
        "through-bore Ø8 with top flat counterbore Ø14 depth 6 mm (Z=16..22);\n"
        "(2) Top face centered rectangular blind pocket spanning X=[34..76] (length 42 mm), "
        "Y=[22..50] (width 28 mm), depth 7 mm from Z=22 down to floor Z=15;\n"
        "(3) 底面 (Z=0) 向上钻 2 个 Ø6 平底盲孔，孔深 6 mm（Z=0..6），孔心在 (55, 10) 和 (55, 62)；\n"
        "(4) 右侧面 (+X, X=110) 沿 -X 方向水平钻 1 个 Ø8 平底盲孔，"
        "孔深 10 mm（X=100..110），孔心在 Y=36、Z=10；\n"
        "无圆角无倒角（No fillets and no chamfers）。"
    ),
}
DEFECTS = {
    N1: "N1_SHIFT_FIRST_SHOULDER_5MM",
    N2: "N2_FLOAT_RIGHT_WALL_1MM",
    N3: "N3_DRILL_BOTTOM_BLIND_HOLES_FROM_TOP",
}


def hole(axis, center, diameter, through, **extra):
    return {"axis": axis, "center_2d_mm": list(center), "diameter_mm": diameter, "through": through, **extra}


def build_reference_occ(occ, task, *, defect=False):
    """Generate ground truth independently of Schema, the compiler and the workbench."""
    meta = {"task_id": task, "allow_rigid_translation": False}
    if task == N1:
        shoulder = 30 if defect else 25
        segments = [(0, shoulder, 25), (shoulder, 65, 18), (65, 95, 12)]
        solids = [(3, occ.addCylinder(0, 0, lo, 0, 0, hi - lo, rad)) for lo, hi, rad in segments]
        base, _ = occ.fuse(solids[:1], solids[1:])
        tools = [(3, occ.addCylinder(0, 0, -2, 0, 0, 99, 7))]
        meta["expected_local_holes"] = [hole("z", (0, 0), 14, True)]
        meta["expected_local_bosses"] = [
            {**hole("z", (0, 0), 2 * rad, False), "span_mm": [lo, hi], "length_mm": hi - lo}
            for lo, hi, rad in [(0, 25, 25), (25, 65, 18), (65, 95, 12)]
        ]
    elif task == N2:
        bottom = (3, occ.addBox(0, 0, 0, 120, 60, 10))
        left = (3, occ.addBox(0, 0, 10, 12, 60, 40))
        z_right = 11 if defect else 10
        right = (3, occ.addBox(108, 0, z_right, 12, 60, 50 - z_right))
        base, _ = occ.fuse([bottom], [left, right])
        tools = [(3, occ.addCylinder(x, 30, -2, 0, 0, 14, 4)) for x in (35, 85)]
        # One coaxial tool cuts two physically disjoint wall spans.
        tools.append((3, occ.addCylinder(-2, 30, 32, 124, 0, 0, 6)))
        meta["expected_local_holes"] = [
            hole("z", (x, 30), 8, True) for x in (35, 85)
        ] + [hole("x", (30, 32), 12, True) for _ in (0, 108)]
    elif task == N3:
        base = [(3, occ.addBox(0, 0, 0, 110, 72, 22))]
        tools = []
        for x in (20, 90):
            tools.extend([
                (3, occ.addCylinder(x, 36, -2, 0, 0, 26, 4)),
                (3, occ.addCylinder(x, 36, 16, 0, 0, 8, 7)),
            ])
        tools.append((3, occ.addBox(34, 22, 15, 42, 28, 9)))
        tools.extend((3, occ.addCylinder(55, y, 16 if defect else -2, 0, 0, 8, 3)) for y in (10, 62))
        tools.append((3, occ.addCylinder(100, 36, 10, 12, 0, 0, 4)))
        meta["expected_local_holes"] = [
            hole("z", (x, 36), 8, True, counterbore={"cb_diameter_mm": 14, "cb_depth_mm": 6, "entry_side": "max"})
            for x in (20, 90)
        ] + [
            hole("z", (55, y), 6, False, depth_mm=6, entry_side="min") for y in (10, 62)
        ] + [hole("x", (36, 10), 8, False, depth_mm=10, entry_side="max")]
        meta["expected_local_pockets"] = [
            {"axis": "z", "bounds_2d_mm": [34, 22, 76, 50], "depth_mm": 7, "floor_coord_mm": 15, "entry_side": "max"}
        ]
    else:
        raise ValueError(f"Unknown task: {task}")
    shapes, _ = occ.cut(base, tools)
    return shapes, meta


def evaluate_step(step, task):
    return benchmark_oracle.evaluate_step_against_reference(
        step, task, ref_builder_fn=lambda occ: build_reference_occ(occ, task), check_surface_histogram=True,
    )


def write_fixture(path, task, *, defect):
    import gmsh

    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add(task)
        build_reference_occ(gmsh.model.occ, task, defect=defect)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()


def self_check(work_dir):
    cases = []
    for task, prompt in PROMPTS.items():
        for defect in (False, True):
            case = DEFECTS[task] if defect else "exact"
            step = work_dir / f"{task}_{case}.step"
            write_fixture(step, task, defect=defect)
            acceptance = occ_acceptance.evaluate_step_acceptance(step, requirements_text=prompt)
            oracle = evaluate_step(step, task)
            cases.append({
                "task": task, "case": case, "expected_pass": not defect,
                "step_sha256": sha256(step.read_bytes()).hexdigest(),
                "acceptance": acceptance, "oracle": oracle,
            })
    false_rejects = sum(
        c["expected_pass"] and not (c["acceptance"]["passed"] and c["oracle"]["oracle_passed"])
        for c in cases
    )
    false_accepts = sum(
        not c["expected_pass"] and (c["acceptance"]["passed"] or c["oracle"]["oracle_passed"])
        for c in cases
    )
    return {"passed": not (false_rejects or false_accepts), "false_rejects": false_rejects,
            "false_accepts": false_accepts, "cases": cases}


def check_secret(value, key):
    if key and key in json.dumps(value, ensure_ascii=False, default=str):
        raise part_intake.ProviderError("Benchmark secret guard triggered.", "secret_guard")
    return value


def evaluate_model_task(task, prompt, *, profile, model, work_dir):
    start = time.monotonic()
    provider, auth, url = profile.provider, profile.authorization, profile.base_url or None
    extra = {"base_url": url} if url else {}
    result = {"task": task, "passed": False, "oracle_passed": False, "acceptor_passed": False,
              "first_shot_passed": False, "first_shot_oracle_passed": False}
    try:
        raw = check_secret(part_intake.complete_text_json(
            provider, model, auth, SYSTEM_PROMPT_V2, prompt, timeout=80, temperature=0, **extra,
        ), profile.key)
    except part_intake.ProviderError as exc:
        return {**result, "outcome": "rate_limited" if exc.code == "rate_limit" else "provider_error",
                "error_code": exc.code, "error": str(exc), "elapsed_s": round(time.monotonic() - start, 2)}

    repair = _make_text_repair_fn(provider, model, auth, url)

    def guarded_repair(*args):
        return check_secret(repair(*args), profile.key)

    proto = ai_protocol.run_modeling_protocol(
        raw, provider=provider, model=model, repair_fn=guarded_repair, max_repair_rounds=1, require_v2=True,
    )
    result["protocol_status"] = proto["status"]
    result["protocol_repair_history"] = proto.get("repair_history") or []
    if proto["status"] != "ready_to_build" or not isinstance(proto.get("instruction"), dict):
        return {
            **result, "outcome": "protocol_blocked", "error": proto.get("error"),
            "failure_reasons": proto.get("failure_reasons") or [],
            "schema_errors": proto.get("schema_errors") or [],
            "l1_issues": proto.get("l1_issues") or [],
            "clarify_blockers": proto.get("clarify_blockers") or [],
            "elapsed_s": round(time.monotonic() - start, 2),
        }

    # The path resolver considers a missing project root unwritable.
    work_dir.mkdir(parents=True, exist_ok=True)
    res = ai_protocol.build_and_verify_with_repair(
        proto["instruction"], requirements_text=prompt, repair_fn=guarded_repair,
        max_repair_rounds=1, project_root=work_dir,
    )
    initial = res["initial_attempt"]
    first_oracle = evaluate_step(initial.get("step"), task)
    oracle = first_oracle if res.get("step") == initial.get("step") else evaluate_step(res.get("step"), task)
    oracle_ok, accepted = oracle["oracle_passed"], bool(res["accepted"])
    outcomes = {(True, True): "pass", (False, True): "silent_bad_pass",
                (True, False): "false_reject_by_gate", (False, False): "fail_caught_by_gate"}
    acceptance = res.get("acceptance") or {}
    return {
        **result, "outcome": outcomes[oracle_ok, accepted],
        "passed": oracle_ok, "oracle_passed": oracle_ok, "acceptor_passed": accepted,
        "silent_bad_pass": accepted and not oracle_ok,
        "first_shot_passed": first_oracle["oracle_passed"],
        "first_shot_oracle_passed": first_oracle["oracle_passed"],
        "first_shot_acceptor_passed": initial["accepted"],
        "first_shot_oracle": first_oracle, "oracle": oracle,
        "repaired": res["repaired"], "repair_rounds": res["repair_rounds"],
        "acceptance_status": acceptance.get("status"),
        "failure_codes": [f["code"] for f in acceptance.get("failures", [])],
        "failure_reasons": acceptance.get("failures", []),
        "error": res.get("error"), "instruction": res["instruction"],
        "initial_attempt": initial, "repair_history": res["repair_history"],
        "step_sha256": res.get("step_sha256"), "dims_mm": res.get("dims_mm"),
        "elapsed_s": round(time.monotonic() - start, 2),
    }


def suite_identity():
    return {
        "suite_id": SUITE_ID,
        "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
        "system_prompt_sha256": sha256(SYSTEM_PROMPT_V2.encode()).hexdigest(),
        "prompts": PROMPTS,
        "prompt_sha256": {task: sha256(prompt.encode()).hexdigest() for task, prompt in PROMPTS.items()},
        "defect_controls": DEFECTS,
    }


def write_report(path, report, key=""):
    check_secret(report, key)
    # Exclusive creation keeps both historical and current evidence immutable on retries.
    with path.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-check", action="store_true")
    parser.add_argument("--models", nargs="+")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.self_check == bool(args.models):
        parser.error("Specify --self-check or an explicit --models list.")
    if args.models and len(set(args.models)) != len(args.models):
        parser.error("Each model must occur once.")
    out = args.out or OUTPUT_DIR / ("self_check.json" if args.self_check else "benchmark_report.json")
    out = out.resolve()
    if not out.is_relative_to(OUTPUT_DIR.resolve()) or out.exists():
        parser.error("Use an unused output file inside the N1–N3 suite output directory.")
    out.parent.mkdir(parents=True, exist_ok=True)
    identity = suite_identity()
    report = {"schema_version": "aimr.r12.new_blind.v1", **identity,
              "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
              "sw_solver_calls": 0, "fea_solver_calls": 0}
    profile = None
    if args.models:
        frozen = OUTPUT_DIR / "self_check.json"
        if not frozen.is_file():
            parser.error("Run --self-check and save its default report before live evaluation.")
        offline = json.loads(frozen.read_text(encoding="utf-8"))
        if not offline.get("passed") or any(offline.get(k) != v for k, v in identity.items()):
            parser.error("The current suite must match a passing frozen offline self-check.")
        report["self_check_sha256"] = sha256(frozen.read_bytes()).hexdigest()
        profile = workbench_ai_settings.AISettings().load()
        if not profile:
            print("NO_SAVED_AI_PROFILE", file=sys.stderr)
            return 2

    # Regular mkdir works with Windows sandbox ACLs that deny Python 3.13 mkdtemp mode 0700.
    work_dir = OUTPUT_DIR / ("scratch_" + uuid4().hex)
    work_dir.mkdir()
    try:
        if args.self_check:
            report.update(self_check(work_dir))
            write_report(out, report)
            for c in report["cases"]:
                print(c["task"], c["case"], c["acceptance"]["status"], c["oracle"]["reason"], flush=True)
            print("SAVED_SELF_CHECK", out)
            return 0 if report["passed"] else 1
        records = []
        for index, model in enumerate(args.models):
            tasks = []
            for task, prompt in PROMPTS.items():
                result = evaluate_model_task(task, prompt, profile=profile, model=model,
                                             work_dir=work_dir / str(index) / task[:2])
                check_secret(result, profile.key)
                tasks.append(result)
                print(model, task, result["outcome"], result["elapsed_s"], flush=True)
                if len(tasks) == 1 and result["outcome"] == "rate_limited":
                    break
            records.append(benchmark_oracle.summarize_model_record(model, tasks, total_tasks=len(PROMPTS)))
        report.update(provider=profile.provider, models=records, **benchmark_oracle.aggregate_benchmark_metrics(records))
        write_report(out, report, profile.key)
        print("SAVED_NEW_BLIND_BENCHMARK", out)
        return 0
    finally:
        shutil.rmtree(work_dir)


if __name__ == "__main__":
    raise SystemExit(main())
