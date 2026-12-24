# -*- coding: utf-8 -*-
"""特征树编译 / 执行日志 / 恢复规划 / 设计意图验证 的离线测试。

运行: python tests/test_intent_compiler.py
不启动 SolidWorks。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core import compiler, execution, intent_ir, recovery          # noqa: E402
from core import validator                                          # noqa: E402
from core.schema import validate_instruction                        # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


# ---------------------------------------------------------------------------
# 1. Design Intent IR
# ---------------------------------------------------------------------------
print("[1] Design Intent IR")
instr = json.loads((ROOT / "examples" / "v2_phase_b.json").read_text(encoding="utf-8"))
norm = validate_instruction(instr)
plan = compiler.compile_plan(norm)
intent = intent_ir.build_intent(norm, plan=plan)

by = {f["id"]: f for f in intent["features"]}
ok(len(intent["features"]) == len(norm["features"]), "IR 覆盖全部特征")
ok(by["F1"]["role"] == "base_body", "F1 语义角色 base_body")
ok(by["F2"]["role"] == "boss", "F2 语义角色 boss")
ok(by["F2"]["depends_on"] == ["F1"], "F2 依赖 F1")
ok(by["H1"]["refs"][0]["type"] == "face", "H1 的面引用写成 face 引用")
ok(by["H1"]["refs"][0]["semantic_role"] == "boss.top", "面引用的语义角色由目标角色派生")
ok("face_resolvable" in by["H1"]["preconditions"], "孔有 face_resolvable 前置条件")
ok("critical_dimensions_unchanged" in by["C1"]["postconditions"],
   "倒角有“关键尺寸不变”后置条件")
ok(intent["acceptance"]["bodies"] == 1, "模型级验收：实体数 1")
ok(intent["acceptance"]["dims_mm"] == [120.0, 60.0, 22.0], "模型级验收：包围盒 120×60×22")
ok(intent["acceptance"]["feature_count"] == len(norm["features"]), "模型级验收：特征数")


# ---------------------------------------------------------------------------
# 2. 编译计划：顺序 / 检查点 / 期望孔轴
# ---------------------------------------------------------------------------
print("\n[2] Feature Graph Compiler")
ok(plan["order"] == ["F1", "F2", "H1", "H2", "H3", "P1", "P2", "C1", "C2"],
   f"执行顺序分层重排正确: {plan['order']}")
labels = [c["label"] for c in plan["checkpoints"]]
ok("body_complete" in labels and "details_complete" in labels,
   f"检查点: {labels}")
ok(plan["checkpoint_by_id"]["F2"]["label"] == "body_complete",
   "body_complete 落在 F2 之后")
ok(not compiler.plan_errors(plan), "合法指令没有 L1 错误")
ok(len(plan["expected_holes"]) == 3, "静态期望孔轴 3 条")
h1 = next(h for h in plan["expected_holes"] if h["feature"] == "H1")
ok(h1["radii_mm"] == [6.5, 16.0], f"沉孔期望半径含内孔与沉孔: {h1['radii_mm']}")
ok(h1["center_mm"] == [60.0, 30.0, 22.0], f"H1 孔心 {h1['center_mm']}")
ok(intent_ir.expected_body_count(norm["features"]) == 1,
   "base + merge:true 凸台仍是 1 个实体")
ok(intent_ir.expected_body_count([
    {"op": "extrude", "merge": False}, {"op": "extrude", "merge": False}]) == 2,
   "两个 merge:false → 2 个实体")

race = dict(id="RACE", op="revolve", plane="right", axis="x",
            profile=dict(type="rect", x=-1, y=7, w=9, h=8))
race_plan = compiler.compile_plan(validate_instruction(dict(name="race", version="2.0", unit="mm", features=[race])))
ok(race_plan["expected_dims_mm"] == [30.0, 30.0, 9.0], "右视回转验收包围盒落在模型坐标")


# ---------------------------------------------------------------------------
# 3. L1 静态检查
# ---------------------------------------------------------------------------
print("\n[3] L1 静态前置检查")
bad = {
    "version": "2.0", "unit": "mm", "name": "bad-hole",
    "features": [
        {"id": "F1", "op": "extrude", "plane": "front",
         "profile": {"type": "rect", "x": 0, "y": 0, "w": 100, "h": 50},
         "depth": 10, "merge": False},
        {"id": "H1", "op": "hole", "on": "F1.top",
         "diameter": 6, "positions": [[200, 20]], "through": True},
    ],
}
p = compiler.compile_plan(validate_instruction(bad))
ok(any(i["code"] == "HOLE_OUTSIDE_FACE" and i["feature"] == "H1"
       for i in p["issues"]), "孔位落在面外 → HOLE_OUTSIDE_FACE")

raw_missing = {"features": [
    {"id": "F2", "op": "extrude", "on": {"target": "F9", "kind": "top"},
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5, "merge": True},
]}
p2 = compiler.compile_plan(raw_missing)
ok(any(i["code"] == "REF_TARGET_MISSING" for i in p2["issues"]),
   "引用不存在的目标 → REF_TARGET_MISSING")

raw_cycle = {"features": [
    {"id": "A", "op": "extrude", "on": {"target": "B", "kind": "top"},
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5, "merge": True},
    {"id": "B", "op": "extrude", "on": {"target": "A", "kind": "top"},
     "profile": {"type": "rect", "x": 0, "y": 0, "w": 10, "h": 10},
     "depth": 5, "merge": True},
]}
p3 = compiler.compile_plan(raw_cycle)
ok(any(i["code"] == "DEP_CYCLE" for i in p3["issues"]),
   "引用成环 → DEP_CYCLE")


# ---------------------------------------------------------------------------
# 4. 恢复规划（L1–L4 + ENV）
# ---------------------------------------------------------------------------
print("\n[4] Recovery Planner")
cases = [
    ("features[2]/H1 孔", "选面失败（孔位 1）", "build", recovery.LAYER_REF, "rebind"),
    ("features[3]/R1 圆角", "圆角无法构造", "build", recovery.LAYER_GEOM, "adjust_parameter"),
    ("", "模型包含 2 个实体（可能有未合并/悬空特征）", "build",
     recovery.LAYER_INTENT, "rebuild"),
    ("连接 SolidWorks", "SldWorks 连接失败", "build", recovery.LAYER_ENV, "abort"),
    ("指令校验", "unit 必须为 mm", "schema", recovery.LAYER_PLAN, "recompile"),
]
for step, msg, stage, layer, action in cases:
    r = recovery.classify_failure(step, msg, stage=stage)
    ok(r["layer"] == layer and r["action"] == action,
       f"{msg[:12]} → {r['layer']}/{r['action']}")

r = recovery.plan_recovery(
    recovery.classify_failure("features[2]/B", "选面失败", op="hole"),
    plan={"seq": {"A": 0, "B": 1, "C": 2}})
ok(r["do_not_modify"] == ["A"], "恢复边界：失败点之前的 A 不允许改")
ok(any("备用点" in s for s in r["steps"]), "恢复步骤给出局部重选面方案")

r = recovery.plan_recovery(
    {"step": "features[2]/B 拉伸", "message": "选面失败", "stage": "build"},
    plan={"seq": {"A": 0, "B": 1}})
ok(r["layer"] == recovery.LAYER_REF and r["do_not_modify"] == ["A"],
   "原始错误 dict 也能生成恢复计划与上游保护清单")

hints = recovery.hints_for_warnings([
    "F2: 圆角目标 F1.top_edges 没有找到边",
    "H1: 螺纹孔按底孔建模，未生成装饰螺纹",
])
ok(len(hints) == 1 and hints[0]["layer"] == recovery.LAYER_REF,
   "只有可行动的 warning 才生成恢复提示")


# ---------------------------------------------------------------------------
# 5. 圆柱分组与孔轴匹配（纯函数）
# ---------------------------------------------------------------------------
print("\n[5] 圆柱碎面 / 孔轴匹配")
groups = validator.group_cylinders([
    {"origin_mm": [0, 0, 0], "axis": (0.0, 0.0, 1.0),
     "radius_mm": 5.0, "area_mm2": 10.0},
    {"origin_mm": [0, 0, 3], "axis": (0.0, 0.0, -1.0),
     "radius_mm": 5.0, "area_mm2": 8.0},
    {"origin_mm": [20, 0, 0], "axis": (0.0, 0.0, 1.0),
     "radius_mm": 5.0, "area_mm2": 40.0},
])
ok(len(groups) == 2, "同轴同半径的两个面归为一个圆柱组")
ok(groups[0]["faces"] == 2, "该组 faces=2（被切成两片）")
g = validator.match_hole(
    {"center_mm": [0.1, 0.0, 3.0], "axis": [0, 0, 1], "radii_mm": [5.0]}, groups)
ok(g is not None and g["faces"] == 2, "孔轴匹配到同轴圆柱组")
g2 = validator.match_hole(
    {"center_mm": [50, 0, 0], "axis": [0, 0, 1], "radii_mm": [5.0]}, groups)
ok(g2 is None, "位置不符的孔不误匹配")


# ---------------------------------------------------------------------------
# 6. ExecutionLog：体积增量 / 重试 / 检查点
# ---------------------------------------------------------------------------
print("\n[6] Execution Log")
state = {"vol": 0.0, "bodies": 1}


def fake_state(model):
    return {"volume_m3": state["vol"], "bodies": state["bodies"],
            "dims_mm": [10.0, 10.0, 10.0]}


log = execution.ExecutionLog("t", state_fn=fake_state)
log.begin_model(None)
rec = log.begin("F1", "extrude", 0, None)
state["vol"] = 1e-9
log.complete(rec, None)
ok(rec["ok"] and rec["delta"]["volume_mm3"] == 1.0, "完成特征记录 +1 mm³ 增量")
ok(log.checkpoint("body_complete", "F1", None)["label"] == "body_complete",
   "检查点记录成功")

rec2 = log.begin("F2", "extrude", 1, None)
log.note_error(None, "F2 拉伸", RuntimeError("选面失败"))
ok(rec2["ok"] is False and rec2["error"]["type"] == "RuntimeError",
   "note_error 把失败记到当前特征")
state["vol"] = 2e-9
log.note_success()                    # 确实重试了特征；重建本身不代表失败特征已恢复
log.complete(rec2, None)
ok(rec2["ok"] is True and rec2.get("retries") == 1,
   "内部重试成功后最终 ok=True，并记录 retries=1")
ok(log.failed_feature() is None, "最终没有失败特征")
summary = log.summary()
ok(summary["feature_count"] == 2 and len(summary["checkpoints"]) == 1,
   "summary 汇总 2 个特征 + 1 个检查点")


print(f"\n编译/执行/验证/恢复测试全部通过：{PASS} 项 ✅")
