# -*- coding: utf-8 -*-
"""Schema v2 特征树编辑（editor v2 ops）离线测试。

运行: python tests/test_editor_v2.py
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from core.editor import apply_ops                        # noqa: E402
from core.errors import InstructionError                 # noqa: E402
from core.schema import validate_instruction             # noqa: E402

PASS = 0


def ok(cond, msg):
    global PASS
    assert cond, msg
    PASS += 1
    print(f"  ✅ {msg}")


def base_v2():
    return {
        "version": "2.0", "unit": "mm", "name": "edit-v2",
        "features": [
            {"id": "F1", "op": "extrude", "plane": "front", "start_offset": 0,
             "profile": {"type": "rect", "x": 0, "y": 0, "w": 120, "h": 60},
             "depth": 10, "merge": False},
            {"id": "F2", "op": "extrude", "on": "F1.top",
             "profile": {"type": "rect", "x": 35, "y": 5, "w": 50, "h": 50},
             "depth": 12, "merge": True},
            {"id": "H1", "op": "hole", "on": "F2.top", "type": "counterbore",
             "diameter": 13, "cb_diameter": 32, "cb_depth": 3,
             "positions": [[60, 30]], "through": True},
            {"id": "C1", "op": "chamfer", "target": "F1.top_edges",
             "distance": 1, "angle": 45},
            {"id": "P1", "op": "pattern", "type": "linear", "source": "H1",
             "direction": "x", "count": 2, "spacing": 80},
            {"id": "R1", "op": "revolve", "plane": "front",
             "profile": {"type": "rect", "x": 0, "y": 80, "w": 20, "h": 10},
             "axis": "x", "angle": 360},
            {"id": "S1", "op": "sphere", "plane": "front", "center": [0, 100],
             "diameter": 7},
        ],
    }


def expect_error(instr, ops, msg):
    try:
        apply_ops(instr, ops)
    except InstructionError:
        ok(True, msg)
        return
    ok(False, msg)


# ---------- 1. set_feature ----------
new, log = apply_ops(base_v2(), [{"op": "set_feature", "id": "F1",
                                  "values": {"depth": 14}}])
ok(new["features"][0]["depth"] == 14 and log, "set_feature 改拉伸深度")
ok(validate_instruction(new)["features"][0]["depth"] == 14, "改完仍过 Schema")

new, log = apply_ops(base_v2(), [{"op": "set_feature", "id": "F2",
                                  "start_offset": 12}])
ok(new["features"][1]["start_offset"] == 12, "set_feature 平铺字段写法")

# 白名单
expect_error(base_v2(), [{"op": "set_feature", "id": "F1", "values": {"id": "X"}}],
             "set_feature 不允许改 id")
expect_error(base_v2(), [{"op": "set_feature", "id": "H1", "values": {"nope": 1}}],
             "set_feature 拒绝未知字段")
expect_error(base_v2(), [{"op": "set_feature", "id": "H9", "values": {"depth": 1}}],
             "set_feature 找不到 id")

# ---------- 2. set_hole ----------
new, log = apply_ops(base_v2(), [{"op": "set_hole", "id": "H1",
                                  "diameter": 10, "cb_diameter": 24,
                                  "cb_depth": 2, "positions": [[40, 30]]}])
h = new["features"][2]
ok(h["diameter"] == 10 and h["cb_diameter"] == 24 and h["positions"] == [[40, 30]],
   "set_hole 改直径/沉孔/孔位")
ok(validate_instruction(new)["features"][2]["cb_depth"] == 2, "沉孔改完仍过 Schema")

new, log = apply_ops(base_v2(), [{"op": "set_hole", "id": "H1",
                                  "type": "threaded", "spec": "M8",
                                  "cosmetic_thread": False}])
ok(new["features"][2]["type"] == "threaded", "set_hole 改成螺纹孔")

expect_error(base_v2(), [{"op": "set_hole", "id": "C1", "diameter": 5}],
             "set_hole 不能用于非孔特征")

# ---------- 3. set_profile ----------
new, log = apply_ops(base_v2(), [{"op": "set_profile", "id": "F2",
                                  "w": 60, "h": 40}])
ok(new["features"][1]["profile"]["w"] == 60, "set_profile 改 v2 矩形")
expect_error(base_v2(), [{"op": "set_profile", "id": "S1", "w": 5}],
             "set_profile 拒绝没有 rect 轮廓的特征")

# ---------- 4. set_chamfer ----------
new, log = apply_ops(base_v2(), [{"op": "set_chamfer", "id": "C1",
                                  "distance": 2, "angle": 30}])
ok(new["features"][3]["distance"] == 2 and new["features"][3]["angle"] == 30,
   "set_chamfer 改尺寸/角度")
expect_error(base_v2(), [{"op": "set_chamfer", "id": "F1", "distance": 1}],
             "set_chamfer 不能用于非倒角特征")

# ---------- 5. set_pattern ----------
new, log = apply_ops(base_v2(), [{"op": "set_pattern", "id": "P1",
                                  "count": 4, "spacing": 20}])
ok(new["features"][4]["count"] == 4 and new["features"][4]["spacing"] == 20,
   "set_pattern 改数量/间距")

# ---------- 6. set_revolve / set_sphere ----------
new, log = apply_ops(base_v2(), [{"op": "set_revolve", "id": "R1",
                                  "angle": 180, "axis": "y"}])
ok(new["features"][5]["angle"] == 180 and new["features"][5]["axis"] == "y",
   "set_revolve 改角度/轴")
new, log = apply_ops(base_v2(), [{"op": "set_sphere", "id": "S1",
                                  "diameter": 8, "center": [5, 5]}])
ok(new["features"][6]["diameter"] == 8 and new["features"][6]["center"] == [5, 5],
   "set_sphere 改直径/球心")

# ---------- 7. add / remove ----------
new, log = apply_ops(base_v2(), [{"op": "add_feature", "feature": {
    "id": "H9", "op": "hole", "on": "F1.top", "diameter": 5,
    "positions": [[15, 45]], "through": True}}])
ok(len(new["features"]) == 8 and new["features"][-1]["id"] == "H9",
   "add_feature 追加孔")
ok(validate_instruction(new), "追加后仍过 Schema")

new, log = apply_ops(base_v2(), [{"op": "remove_feature", "id": "C1"}])
ok(len(new["features"]) == 6 and all(f["id"] != "C1" for f in new["features"]),
   "remove_feature 删除倒角")

expect_error(base_v2(), [{"op": "add_feature", "feature": {
    "id": "F1", "op": "hole", "diameter": 5, "positions": [[0, 0]]}}],
    "add_feature 拒绝重复 id")

# 删除被引用的特征 → 编辑本身允许，但 schema 会报错
new, _ = apply_ops(base_v2(), [{"op": "remove_feature", "id": "H1"}])
try:
    validate_instruction(new)
    ok(False, "删除被阵列引用的孔应被 Schema 拒绝")
except Exception:
    ok(True, "删除被阵列引用的孔被 Schema 拒绝")

# ---------- 8. 版本隔离 ----------
expect_error(base_v2(), [{"op": "add_hole", "spec": "M6", "pos": [10, 10]}],
             "v2 指令拒绝 v1 op")
v1 = {"version": "1.0", "unit": "mm", "name": "v1",
      "base_feature": {"plane": "front", "profile": {"type": "rect", "x": 0, "y": 0,
                                                    "w": 10, "h": 10}, "depth": 5}}
expect_error(v1, [{"op": "set_feature", "id": "F1", "depth": 6}],
             "v1 指令拒绝 v2 op")

# v2 仍可用 name 的 set
new, log = apply_ops(base_v2(), [{"op": "set", "path": "name", "value": "新名字"}])
ok(new["name"] == "新名字", "v2 指令仍支持 set name")

# ---------- 9. 规范化幂等（编辑链路读回 latest.json 的前提） ----------
norm1 = validate_instruction(base_v2())
norm2 = validate_instruction(norm1)
ok(norm2["features"][1]["on"] == {"target": "F1", "kind": "top"},
   "规范化后的面引用可再次通过 Schema")
ok(norm2["features"][5]["axis"] == {"kind": "x"},
   "规范化后的回转轴可再次通过 Schema")
ok(norm2["features"][4]["source"] == ["H1"],
   "规范化后的阵列 source 可再次通过 Schema")

print(f"\nv2 编辑测试全部通过：{PASS} 项 ✅")
